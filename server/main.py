import sqlite3
from pathlib import Path

from mcp.server.fastmcp import FastMCP

DB_PATH = Path(__file__).parent.parent / "data" / "lectures.db"
MAX_LIGNES = 50

mcp = FastMCP("carnet-de-lecture")


@mcp.tool()
def requete_sql(requete: str) -> list[dict]:
    """Interroge la liste de lecture de l'utilisateur (livres et mangas) avec une requête SQL SELECT.

    Utilise cet outil pour toute question sur ce que l'utilisateur a lu, aimé,
    noté ou est en train de lire. Ne l'utilise PAS pour chercher le contenu
    ou l'intrigue d'une œuvre.

    La table s'appelle `lectures` et ses colonnes sont :
    - id (entier)
    - titre (texte)
    - auteur (texte)
    - type (texte : 'livre' ou 'manga')
    - genre (texte : par exemple 'polar', 'thriller', 'shonen')
    - note (nombre de 0 à 5, vide si l'œuvre n'est pas terminée)
    - statut (texte : 'lu', 'en_cours' ou 'a_lire')

    Exemple : SELECT titre, note FROM lectures WHERE type = 'livre' AND note >= 4
    Seules les requêtes SELECT sont acceptées. Maximum 50 lignes renvoyées.
    """
    texte = requete.strip().rstrip(";")

    if not texte.lower().startswith("select"):
        raise ValueError("Seules les requêtes SELECT sont autorisées.")
    if ";" in texte:
        raise ValueError("Une seule requête à la fois.")

    conn = sqlite3.connect(f"{DB_PATH.as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        lignes = conn.execute(texte).fetchmany(MAX_LIGNES)
        return [dict(ligne) for ligne in lignes]
    finally:
        conn.close()


if __name__ == "__main__":
    mcp.run()
