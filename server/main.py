import sqlite3
from pathlib import Path

import httpx
from mcp.server.fastmcp import FastMCP

DB_PATH = Path(__file__).parent.parent / "data" / "lectures.db"
MAX_LIGNES = 50
DELAI_HTTP = 10.0
MAX_SYNOPSIS = 700
ENTETES = {"User-Agent": "carnet-de-lecture-agent/0.1 (projet personnel)"}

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


def _couper(texte, limite=MAX_SYNOPSIS):
    """Nettoie les espaces et tronque un texte trop long."""
    texte = " ".join((texte or "").split())
    return texte if len(texte) <= limite else texte[:limite].rstrip() + "…"


async def _chercher_manga(client, titre):
    reponse = await client.get(
        "https://api.jikan.moe/v4/manga", params={"q": titre, "limit": 3}
    )
    reponse.raise_for_status()
    resultats = []
    for m in reponse.json().get("data", []):
        resultats.append(
            {
                "titre": m.get("title_english") or m.get("title"),
                "titre_original": m.get("title"),
                "auteurs": [a.get("name") for a in m.get("authors", [])],
                "genres": [g.get("name") for g in m.get("genres", [])],
                "statut_publication": m.get("status"),
                "volumes": m.get("volumes"),
                "note_communaute": m.get("score"),
                "synopsis": _couper(m.get("synopsis")) or "Pas de synopsis disponible.",
            }
        )
    return resultats


async def _chercher_livre(client, titre):
    reponse = await client.get(
        "https://openlibrary.org/search.json",
        params={
            "q": titre,
            "limit": 3,
            "fields": "key,title,author_name,first_publish_year,subject",
        },
    )
    reponse.raise_for_status()
    resultats = []
    for doc in reponse.json().get("docs", []):
        description = ""
        cle = doc.get("key")
        if cle:
            try:
                fiche = await client.get(f"https://openlibrary.org{cle}.json")
                fiche.raise_for_status()
                description = fiche.json().get("description", "")
                if isinstance(description, dict):
                    description = description.get("value", "")
            except httpx.HTTPError:
                description = ""
        resultats.append(
            {
                "titre": doc.get("title"),
                "auteurs": doc.get("author_name", []),
                "annee_premiere_publication": doc.get("first_publish_year"),
                "sujets": doc.get("subject", [])[:6],
                "synopsis": _couper(description) or "Pas de synopsis disponible.",
            }
        )
    return resultats


@mcp.tool()
async def chercher_oeuvre_externe(titre: str, categorie: str) -> list[dict]:
    """Cherche sur Internet la fiche d'une œuvre : auteurs, genres, année et synopsis sans spoiler.

    Utilise cet outil quand l'utilisateur veut des informations générales sur une
    œuvre (de quoi ça parle, qui l'a écrite, quels genres), qu'elle soit dans sa
    liste ou non. Ne l'utilise PAS pour savoir ce que l'utilisateur a lu ou noté
    (utilise requete_sql pour cela).

    Arguments :
    - titre : le titre à chercher. Pour un livre, le titre original (souvent
      anglais) donne de meilleurs résultats. Réessaie avec un autre titre si
      rien n'est trouvé.
    - categorie : 'livre' ou 'manga'.

    Renvoie jusqu'à 3 œuvres. Le synopsis est court et ne contient pas la fin de
    l'histoire : cet outil ne permet PAS de raconter une intrigue en détail.
    """
    if categorie not in ("livre", "manga"):
        raise ValueError("categorie doit valoir 'livre' ou 'manga'.")
    titre = titre.strip()
    if not titre or len(titre) > 200:
        raise ValueError("Le titre doit faire entre 1 et 200 caractères.")

    async with httpx.AsyncClient(
        timeout=DELAI_HTTP, headers=ENTETES, follow_redirects=True
    ) as client:
        try:
            if categorie == "manga":
                resultats = await _chercher_manga(client, titre)
            else:
                resultats = await _chercher_livre(client, titre)
        except httpx.HTTPError as erreur:
            raise ValueError(
                f"Le service externe est indisponible ({erreur.__class__.__name__}). "
                "Réessaie plus tard ou dis à l'utilisateur que tu ne peux pas vérifier."
            )

    if not resultats:
        return [{"info": f"Aucune œuvre trouvée pour « {titre} ». Essaie un autre titre."}]
    return resultats


if __name__ == "__main__":
    mcp.run()
