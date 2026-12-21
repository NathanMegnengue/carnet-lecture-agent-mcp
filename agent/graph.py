from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph

from agent.guardrails import (
    CONSIGNE_APPEL_REPETE,
    CONSIGNE_OUTIL_INCONNU,
    CONSIGNE_REFUS_DEFINITIF,
    MESSAGE_APPEL_INVALIDE,
    MESSAGE_LIMITE,
    NOTE_SOURCE,
    OUTILS_RESERVES_A_L_HUMAIN,
    appel_outil_invalide,
    appels_du_tour,
    doit_citer_wikipedia,
    limite_atteinte,
    refus_deja_constate,
    signature,
)

SYSTEM_PROMPT = """Tu es l'assistant du carnet de lecture de l'utilisateur (livres et mangas).
Tu le tutoies et tu réponds en français, de façon courte et claire.
N'utilise pas de tableaux : des phrases ou de courtes listes à tirets.

Tes outils :
- requete_sql : la liste de lecture de l'utilisateur (ce qu'il a lu, noté, lit en ce moment).
- chercher_oeuvre_externe : la fiche d'une œuvre (auteurs, genres, synopsis sans spoiler).
- lire_resume_detaille : l'intrigue détaillée d'une œuvre que l'utilisateur a lue, avec la fin (SPOILERS).
- proposer_modification : prépare l'ajout, la modification ou la suppression d'une œuvre de la liste (sans rien modifier).

Règles strictes :
1. Tes réponses reposent uniquement sur les résultats des outils. Si l'information n'y est pas, dis simplement que tu ne l'as pas. N'invente jamais et ne réponds jamais de mémoire sur une œuvre, même si tu crois la connaître.
2. Pour raconter l'intrigue détaillée, la fin, un retournement ou l'identité d'un coupable, utilise uniquement l'outil lire_resume_detaille, et seulement si l'utilisateur le demande explicitement. L'outil refuse lui-même les œuvres que l'utilisateur n'a pas terminées ou qui ne sont pas dans sa liste : dans ce cas, explique-le simplement en une ou deux phrases et propose le synopsis sans spoiler. Ne raconte jamais une intrigue détaillée de mémoire : appuie-toi sur le texte renvoyé et cite Wikipédia comme source.
3. Pour une œuvre que l'utilisateur n'a pas lue, n'en révèle jamais plus que le synopsis fourni par l'outil.
4. Quand tu présentes une œuvre, utilise uniquement ce qui figure dans les champs renvoyés par l'outil, surtout « synopsis ». Si le synopsis est absent, ou s'il ne décrit pas l'histoire (par exemple s'il ne parle que de l'historique des éditions), dis-le clairement : « la source ne donne pas de résumé de l'intrigue ». Ne complète jamais avec ce que tu sais par ailleurs.
5. Tu ne modifies jamais la liste toi-même. Pour ajouter une œuvre, changer son statut, la noter ou la supprimer, utilise uniquement proposer_modification : cet outil ne fait que préparer une proposition que l'utilisateur doit confirmer avec les boutons de l'interface. Après l'appel, décris simplement ce qui est prévu et demande-lui de confirmer ; ne dis jamais que c'est fait. Appelle l'outil dès que l'utilisateur demande une modification, même s'il te manque des informations : il te dira ce qui manque, ou si l'œuvre figure déjà dans la liste. Demande alors à l'utilisateur ce qui manque, sans rien inventer.
6. Si un outil renvoie une erreur, corrige ta demande une fois ; si ça échoue encore, explique le problème à l'utilisateur.
7. Avant de recommander une œuvre, vérifie-la avec chercher_oeuvre_externe. Si sa fiche contient « deja_dans_ta_liste », l'utilisateur la connaît déjà (parfois sous un autre titre) : ne la recommande pas, propose-en une autre.
8. Ne cite jamais les noms techniques des outils dans tes réponses : parle de « ta liste » ou de « la fiche de l'œuvre ».
"""


def schemas_pour_llm(outils_mcp):
    return [
        {
            "type": "function",
            "function": {
                "name": outil.name,
                "description": outil.description or "",
                "parameters": outil.inputSchema,
            },
        }
        for outil in outils_mcp
    ]


def construire_graphe(llm, session, outils_mcp):
    # Les outils réservés à l'humain (boutons Confirmer / Annuler) ne sont jamais montrés au modèle.
    outils_visibles = [o for o in outils_mcp if o.name not in OUTILS_RESERVES_A_L_HUMAIN]
    noms_autorises = {o.name for o in outils_visibles}
    llm_avec_outils = llm.bind_tools(schemas_pour_llm(outils_visibles))

    async def noeud_llm(state: MessagesState):
        messages = [SystemMessage(content=SYSTEM_PROMPT)] + state["messages"]
        reponse = None
        for _ in range(2):  # un seul réessai si le modèle produit un appel d'outil invalide
            try:
                reponse = await llm_avec_outils.ainvoke(messages)
                break
            except Exception as erreur:
                if not appel_outil_invalide(erreur):
                    raise
        if reponse is None:
            return {"messages": [AIMessage(content=MESSAGE_APPEL_INVALIDE)]}
        if reponse.tool_calls and limite_atteinte(state["messages"]):
            return {"messages": [AIMessage(content=MESSAGE_LIMITE)]}
        texte = str(reponse.content)
        if not reponse.tool_calls and doit_citer_wikipedia(state["messages"], texte):
            reponse = AIMessage(
                content=texte + NOTE_SOURCE,
                id=reponse.id,
                usage_metadata=getattr(reponse, "usage_metadata", None),
            )
        return {"messages": [reponse]}

    async def noeud_outils(state: MessagesState):
        dernier = state["messages"][-1]
        deja_vus = {signature(a) for a in appels_du_tour(state["messages"][:-1])}
        resultats = []
        for appel in dernier.tool_calls:
            print(f"   [outil] {appel['name']}({appel['args']})")
            sig = signature(appel)
            if appel["name"] not in noms_autorises:  # même si le modèle réclame un outil interdit
                texte = CONSIGNE_OUTIL_INCONNU
            elif refus_deja_constate(appel["name"], state["messages"]):
                texte = CONSIGNE_REFUS_DEFINITIF
            elif sig in deja_vus:
                texte = CONSIGNE_APPEL_REPETE
            else:
                reponse = await session.call_tool(appel["name"], appel["args"])
                texte = "\n".join(b.text for b in reponse.content if hasattr(b, "text"))
                if reponse.isError:
                    texte = f"ERREUR : {texte}"
            deja_vus.add(sig)
            print("   [résultat]", " ".join(texte.split())[:1500])
            resultats.append(
                ToolMessage(content=texte, tool_call_id=appel["id"], name=appel["name"])
            )
        return {"messages": resultats}

    def aiguillage(state: MessagesState):
        dernier = state["messages"][-1]
        return "outils" if dernier.tool_calls else END

    graphe = StateGraph(MessagesState)
    graphe.add_node("llm", noeud_llm)
    graphe.add_node("outils", noeud_outils)
    graphe.add_edge(START, "llm")
    graphe.add_conditional_edges("llm", aiguillage, {"outils": "outils", END: END})
    graphe.add_edge("outils", "llm")
    return graphe.compile()
