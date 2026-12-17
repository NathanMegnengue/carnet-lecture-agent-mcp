import asyncio
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    params = StdioServerParameters(command=sys.executable, args=["server/main.py"])

    async with stdio_client(params) as (lecture, ecriture):
        async with ClientSession(lecture, ecriture) as session:
            await session.initialize()

            outils = await session.list_tools()
            print("Outils disponibles :", [o.name for o in outils.tools])

            bon = await session.call_tool(
                "requete_sql",
                {"requete": "SELECT titre, note FROM lectures WHERE note >= 5"},
            )
            print("Mes 5/5 :", bon.content)

            mauvais = await session.call_tool(
                "requete_sql", {"requete": "DROP TABLE lectures"}
            )
            print("Requête dangereuse -> erreur ?", mauvais.isError, mauvais.content)


asyncio.run(main())
