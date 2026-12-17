from langchain_core.messages import SystemMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph

SYSTEM_PROMPT = """Tu es l'assistant du carnet de lecture de l'utilisateur (livres et mangas).
Réponds toujours en français, de façon courte et claire.
Pour toute question sur ce que l'utilisateur a lu, noté ou lit en ce moment, utilise l'outil requete_sql.
Base tes réponses uniquement sur les résultats des outils : si tu ne trouves pas l'information, dis-le, n'invente rien.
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
    llm_avec_outils = llm.bind_tools(schemas_pour_llm(outils_mcp))

    async def noeud_llm(state: MessagesState):
        messages = [SystemMessage(content=SYSTEM_PROMPT)] + state["messages"]
        reponse = await llm_avec_outils.ainvoke(messages)
        return {"messages": [reponse]}

    async def noeud_outils(state: MessagesState):
        dernier = state["messages"][-1]
        resultats = []
        for appel in dernier.tool_calls:
            print(f"   [outil] {appel['name']}({appel['args']})")
            reponse = await session.call_tool(appel["name"], appel["args"])
            texte = "\n".join(b.text for b in reponse.content if hasattr(b, "text"))
            if reponse.isError:
                texte = f"ERREUR : {texte}"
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
