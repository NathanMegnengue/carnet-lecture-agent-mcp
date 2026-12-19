"""Teste les garde-fous avec un faux modèle : aucune requête Groq, aucun quota consommé.

Usage (depuis la racine du projet) : python -m tests.test_garde_fous
"""
import asyncio
import contextlib
import io
import sys

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from agent import guardrails as G
from agent.graph import construire_graphe


def appel(nom, args, i):
    return {"name": nom, "args": args, "id": f"c{i}"}


class FauxModele:
    """Joue un scénario : une liste de réponses (AIMessage) ou d'erreurs à lever."""

    def __init__(self, scenario):
        self.scenario = list(scenario)
        self.n = 0

    def bind_tools(self, schemas):
        return self

    async def ainvoke(self, messages):
        etape = self.scenario[min(self.n, len(self.scenario) - 1)]
        self.n += 1
        if isinstance(etape, Exception):
            raise etape
        return AIMessage(content=etape.content, tool_calls=etape.tool_calls)


async def lancer(llm):
    params = StdioServerParameters(command=sys.executable, args=["server/main.py"])
    async with stdio_client(params, errlog=open("/dev/null", "w")) as (lecture, ecriture):
        async with ClientSession(lecture, ecriture) as session:
            await session.initialize()
            outils = (await session.list_tools()).tools
            graphe = construire_graphe(llm, session, outils)
            with contextlib.redirect_stdout(io.StringIO()):
                resultat = await graphe.ainvoke(
                    {"messages": [("user", "question")]}, {"recursion_limit": 20}
                )
            return resultat["messages"]


async def main():
    # 1. Boucle d'appels identiques : un seul appel réel, les autres bloqués, fin propre.
    boucle = AIMessage(content="", tool_calls=[appel("requete_sql", {"requete": "SELECT titre FROM lectures"}, 1)])
    msgs = await lancer(FauxModele([boucle]))
    tools = [m for m in msgs if isinstance(m, ToolMessage)]
    repetes = [m for m in tools if m.content.startswith("Appel déjà effectué")]
    assert len(tools) - len(repetes) == 1 and len(repetes) == G.MAX_APPELS_OUTILS - 1
    assert msgs[-1].content == G.MESSAGE_LIMITE
    print("OK  boucle : 1 appel réel, répétitions bloquées, arrêt propre")

    # 2. Appel d'outil invalide : un réessai, puis message clair.
    invalide = Exception("Error code: 400 - Tool call validation failed")
    msgs = await lancer(FauxModele([invalide, AIMessage(content="Réponse correcte.")]))
    assert msgs[-1].content == "Réponse correcte."
    msgs = await lancer(FauxModele([invalide]))
    assert msgs[-1].content == G.MESSAGE_APPEL_INVALIDE
    print("OK  appel invalide : un réessai, puis message clair")

    # 3. Une autre erreur (quota) n'est pas avalée.
    try:
        await lancer(FauxModele([Exception("Error code: 429 - Rate limit")]))
        raise AssertionError("l'erreur 429 aurait dû remonter")
    except AssertionError:
        raise
    except BaseException:
        print("OK  erreur de quota : remonte au programme appelant")

    # 4. Refus d'accès : pas de nouvel essai avec un autre titre.
    c1 = AIMessage(content="", tool_calls=[appel("lire_resume_detaille", {"titre": "La Vérité sur l'affaire Harry Quebert"}, 1)])
    c2 = AIMessage(content="", tool_calls=[appel("lire_resume_detaille", {"titre": "Harry Quebert"}, 2)])
    msgs = await lancer(FauxModele([c1, c2, AIMessage(content="fin")]))
    tools = [m for m in msgs if isinstance(m, ToolMessage)]
    assert '"acces": "refuse"' in tools[0].content
    assert tools[1].content == G.CONSIGNE_REFUS_DEFINITIF
    print("OK  refus d'accès : définitif pour la question, même avec un autre titre")

    # 5. Citation de Wikipédia ajoutée par le code.
    h = HumanMessage(content="q")
    t = ToolMessage(content='{"acces": "autorise", "intrigue": "Light..."}', tool_call_id="x", name="lire_resume_detaille")
    assert G.doit_citer_wikipedia([h, t], "Voici la fin.")
    assert not G.doit_citer_wikipedia([h, t], "D'après Wikipédia, voici la fin.")
    refus = ToolMessage(content='{"acces": "refuse"}', tool_call_id="y", name="lire_resume_detaille")
    assert not G.doit_citer_wikipedia([h, refus], "Non.")
    print("OK  citation : ajoutée seulement quand l'intrigue vient de Wikipédia")


asyncio.run(main())
print("\nTous les garde-fous fonctionnent.")
