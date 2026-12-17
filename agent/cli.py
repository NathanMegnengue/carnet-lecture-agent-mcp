import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from langchain_groq import ChatGroq
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from agent.graph import construire_graphe

RACINE = Path(__file__).parent.parent
load_dotenv(RACINE / ".env")

MODELE = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
QUITTER = {"quit", "exit", "q", "quitter"}


async def main():
    llm = ChatGroq(model=MODELE, temperature=0)
    params = StdioServerParameters(
        command=sys.executable, args=[str(RACINE / "server" / "main.py")]
    )

    async with stdio_client(params) as (lecture, ecriture):
        async with ClientSession(lecture, ecriture) as session:
            await session.initialize()
            outils_mcp = (await session.list_tools()).tools
            print("Outils découverts :", [o.name for o in outils_mcp])

            graphe = construire_graphe(llm, session, outils_mcp)
            historique = []
            print("Pose tes questions (tape 'q' pour quitter).")

            while True:
                question = (await asyncio.to_thread(input, "\nToi > ")).strip()
                if question.lower() in QUITTER:
                    break
                if not question:
                    continue

                historique.append(("user", question))
                try:
                    resultat = await graphe.ainvoke(
                        {"messages": historique}, {"recursion_limit": 12}
                    )
                except Exception as erreur:
                    print(f"\n[erreur] {type(erreur).__name__}: {erreur}")
                    historique.pop()
                    continue

                historique = resultat["messages"]
                print(f"\nAgent > {historique[-1].content}")


if __name__ == "__main__":
    asyncio.run(main())
