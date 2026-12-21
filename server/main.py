import re
import sqlite3
import uuid
import time
import os
import json
import unicodedata
from datetime import datetime
from pathlib import Path

import httpx
from urllib.parse import quote
from mcp.server.fastmcp import FastMCP

DB_PATH = Path(os.getenv("LECTURES_DB") or Path(__file__).parent.parent / "data" / "lectures.db")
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
    - titre_alternatif (texte : titre dans une autre langue, souvent vide)
    - auteur (texte)
    - type (texte : 'livre' ou 'manga')
    - genre (texte : par exemple 'polar', 'thriller', 'shonen')
    - note (nombre de 0 à 5, vide si l'œuvre n'est pas terminée)
    - statut (texte : 'lu', 'en_cours' ou 'a_lire')

    Exemple : SELECT titre, note FROM lectures WHERE type = 'livre' AND note >= 4
    Pour une apostrophe dans une valeur, double-la (jamais de barre oblique inverse) :
    WHERE titre = 'La Vérité sur l''affaire Harry Quebert'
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


URL_ANILIST = "https://graphql.anilist.co"
REQUETE_ANILIST = """
query ($recherche: String) {
  Page(page: 1, perPage: 3) {
    media(search: $recherche, type: MANGA) {
      title { romaji english }
      description(asHtml: false)
      genres
      averageScore
      status
      volumes
      staff(perPage: 3) {
        edges { role node { name { full } } }
      }
    }
  }
}
"""


def _nettoyer_description(texte):
    """Retire les passages marqués « spoiler » par AniList et les balises HTML."""
    texte = re.sub(r"~!.*?!~", "", texte or "", flags=re.S)
    texte = re.sub(r"<[^>]+>", " ", texte)
    return _couper(texte)


def _auteurs_anilist(staff):
    auteurs = []
    for arete in staff or []:
        nom = ((arete.get("node") or {}).get("name") or {}).get("full")
        if nom:
            auteurs.append(f"{nom} ({arete.get('role')})")
    return auteurs


async def _chercher_manga(client, titre):
    reponse = await client.post(
        URL_ANILIST,
        json={"query": REQUETE_ANILIST, "variables": {"recherche": titre}},
    )
    reponse.raise_for_status()
    donnees = reponse.json()
    if donnees.get("errors"):
        raise ValueError("Le service AniList a refusé la requête.")

    page = (donnees.get("data") or {}).get("Page") or {}
    resultats = []
    for m in page.get("media") or []:
        titres = m.get("title") or {}
        score = m.get("averageScore")
        resultats.append(
            {
                "titre": titres.get("english") or titres.get("romaji"),
                "titre_original": titres.get("romaji"),
                "auteurs": _auteurs_anilist((m.get("staff") or {}).get("edges")),
                "genres": m.get("genres") or [],
                "statut_publication": m.get("status"),
                "volumes": m.get("volumes"),
                "note_communaute_sur_10": round(score / 10, 1) if score else None,
                "synopsis": _nettoyer_description(m.get("description"))
                or "Pas de synopsis disponible.",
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

    Si une fiche contient « deja_dans_ta_liste », l'utilisateur connaît déjà cette
    œuvre (ou une œuvre très proche), parfois sous un autre titre.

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
    for fiche in resultats:
        doublon = _chercher_doublon(fiche.get("titre"), fiche.get("titre_original"))
        if doublon:
            fiche["deja_dans_ta_liste"] = doublon
    return resultats


URL_WIKIPEDIA = "https://fr.wikipedia.org/w/api.php"
SECTIONS_INTRIGUE = [
    "Résumé", "Synopsis", "Intrigue", "Résumé de l'histoire",
    "Histoire", "Trame", "Argument", "Scénario",
]
MAX_INTRIGUE = 6000


def _normaliser(texte):
    """Minuscules, sans accents, apostrophes simples."""
    texte = str(texte).lower().replace("’", "'").replace("\u2011", "-")
    texte = " ".join(texte.split())  # espaces insécables (fréquents en français) -> espace normale
    texte = unicodedata.normalize("NFD", texte)
    return "".join(c for c in texte if unicodedata.category(c) != "Mn")


def _lire_liste():
    conn = sqlite3.connect(f"{DB_PATH.as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        requete = "SELECT id, titre, titre_alternatif, auteur, type, statut, note FROM lectures"
        return [dict(ligne) for ligne in conn.execute(requete)]
    finally:
        conn.close()


def _trouver_dans_la_liste(titre):
    """Cherche l'œuvre dans la liste de lecture (titre français ou autre titre, sans accents ni majuscules)."""
    cible = _normaliser(titre).strip()
    if not cible:
        return None
    lignes = _lire_liste()
    for ligne in lignes:
        if cible in (_normaliser(ligne["titre"]), _normaliser(ligne["titre_alternatif"] or "")):
            return ligne
    if len(cible) >= 5:  # titre abrégé : « Roger Ackroyd » pour « Le Meurtre de Roger Ackroyd »
        for ligne in lignes:
            if cible in _normaliser(ligne["titre"]) or cible in _normaliser(ligne["titre_alternatif"] or ""):
                return ligne
    return None


def _chercher_doublon(*titres):
    """Une œuvre de la liste (ou très proche) porte-t-elle ce titre, sous n'importe quelle langue ?"""
    candidats = [_normaliser(t) for t in titres if t]
    for ligne in _lire_liste():
        for nom in (ligne["titre"], ligne["titre_alternatif"]):
            n = _normaliser(nom or "")
            if len(n) >= 6 and any(n == t or n in t for t in candidats):
                return {"titre": ligne["titre"], "statut": ligne["statut"], "note": ligne["note"]}
    return None


def _refus(raison):
    return {
        "acces": "refuse",
        "raison": raison,
        "consigne": (
            "Explique-le simplement à l'utilisateur, sans rien révéler de l'intrigue, "
            "et propose le synopsis sans spoiler (outil chercher_oeuvre_externe). Ne réessaie pas."
        ),
    }


def _extraire_section(texte, noms):
    """Renvoie (titre, contenu) de la première section trouvée parmi `noms` (par ordre de priorité)."""
    lignes = texte.split("\n")
    entetes = []
    for i, ligne in enumerate(lignes):
        m = re.match(r"^(=+)\s*(.+?)\s*=+\s*$", ligne)
        if m:
            entetes.append((i, len(m.group(1)), m.group(2)))
    for nom in noms:
        for k, (i, niveau, titre) in enumerate(entetes):
            if _normaliser(titre) != _normaliser(nom):
                continue
            fin = len(lignes)
            for j, niveau_suivant, _ in entetes[k + 1:]:
                if niveau_suivant <= niveau:  # section de même rang ou supérieure : c'est la fin
                    fin = j
                    break
            corps = "\n".join(lignes[i + 1:fin]).strip()
            corps = re.sub(r"^=+\s*(.+?)\s*=+\s*$", r"\1 :", corps, flags=re.M)
            if corps:
                return titre, corps
    return None, None


def _raccourcir(texte, limite=MAX_INTRIGUE):
    """Garde le début et surtout la fin (c'est là que se trouve le dénouement)."""
    if len(texte) <= limite:
        return texte
    debut, fin = int(limite * 0.4), int(limite * 0.6)
    return texte[:debut].rstrip() + "\n[... passage omis ...]\n" + texte[-fin:].lstrip()


async def _page_wikipedia(client, titre):
    """Renvoie (titre de la page, texte brut) ou (None, None)."""
    reponse = await client.get(
        URL_WIKIPEDIA,
        params={"action": "query", "prop": "extracts", "explaintext": 1,
                "redirects": 1, "format": "json", "titles": titre},
    )
    reponse.raise_for_status()
    pages = (reponse.json().get("query") or {}).get("pages") or {}
    for page in pages.values():
        extrait = page.get("extract") or ""
        debut = extrait[:400].lower()
        homonymie = "homonymie" in debut or "peut désigner" in debut
        if "missing" not in page and extrait and not homonymie:
            return page.get("title"), extrait
    return None, None


async def _chercher_page(client, titre, auteur):
    nom, texte = await _page_wikipedia(client, titre)
    if nom:
        return nom, texte
    recherche = await client.get(
        URL_WIKIPEDIA,
        params={"action": "query", "list": "search", "srsearch": f"{titre} {auteur}",
                "srlimit": 1, "format": "json"},
    )
    recherche.raise_for_status()
    trouves = (recherche.json().get("query") or {}).get("search") or []
    if trouves:
        return await _page_wikipedia(client, trouves[0]["title"])
    return None, None


@mcp.tool()
async def lire_resume_detaille(titre: str) -> dict:
    """Donne l'intrigue détaillée d'une œuvre, y compris la fin et les retournements (SPOILERS).

    Utilise cet outil UNIQUEMENT si l'utilisateur demande explicitement l'intrigue
    détaillée, la fin, un retournement ou l'identité d'un coupable. Pour une simple
    présentation d'une œuvre, utilise chercher_oeuvre_externe.

    Le serveur vérifie lui-même que l'œuvre est marquée « lu » dans la liste de
    l'utilisateur, et refuse sinon (œuvre absente de la liste, en cours ou à lire).
    Le refus n'est pas une erreur : ne réessaie pas, explique-le simplement.

    Argument : titre, de préférence tel qu'il figure dans la liste de lecture
    (titre français). Source : Wikipédia (CC BY-SA). Le texte peut être abrégé au milieu.
    """
    oeuvre = _trouver_dans_la_liste(titre)
    if oeuvre is None:
        return _refus(f"« {titre} » ne figure pas dans la liste de lecture de l'utilisateur.")
    if oeuvre["statut"] != "lu":
        return _refus(
            f"« {oeuvre['titre']} » est marqué « {oeuvre['statut']} » dans la liste de "
            "l'utilisateur : il ne l'a pas terminé."
        )

    auteur = oeuvre["auteur"].split("/")[0].strip()
    async with httpx.AsyncClient(
        timeout=DELAI_HTTP, headers=ENTETES, follow_redirects=True
    ) as client:
        try:
            nom_page, texte = await _chercher_page(client, oeuvre["titre"], auteur)
        except httpx.HTTPError as erreur:
            raise ValueError(
                f"Wikipédia est indisponible ({erreur.__class__.__name__}). "
                "Dis à l'utilisateur que tu ne peux pas vérifier pour le moment."
            )

    if not nom_page:
        return {"acces": "autorise", "oeuvre": oeuvre["titre"], "intrigue": None,
                "info": "Aucune page Wikipédia trouvée : n'invente rien."}
    section, corps = _extraire_section(texte, SECTIONS_INTRIGUE)
    if not corps:
        return {"acces": "autorise", "oeuvre": oeuvre["titre"], "intrigue": None,
                "info": "La page Wikipédia n'a pas de section de résumé : n'invente rien."}
    return {
        "acces": "autorise",
        "oeuvre": oeuvre["titre"],
        "source": "Wikipédia (CC BY-SA 4.0)",
        "page": "https://fr.wikipedia.org/wiki/" + quote(nom_page.replace(" ", "_")),
        "section": section,
        "intrigue": _raccourcir(corps),
    }


# --- Écriture : le modèle PROPOSE, l'humain CONFIRME -------------------------------------
# proposer_modification ne modifie rien. appliquer_modification et annuler_modification sont
# réservés à l'interface (boutons) : le client ne les montre jamais au modèle.

DELAI_CONFIRMATION = 900  # une proposition expire au bout de 15 minutes
MAX_EN_ATTENTE = 20
STATUTS_VALIDES = ("a_lire", "en_cours", "lu")
CATEGORIES_VALIDES = ("livre", "manga")
EN_ATTENTE = {}  # identifiant -> {"operation": ..., "resume": ..., "cree_a": ...}


def _nettoyer(texte, maximum, nom):
    texte = " ".join(str(texte or "").split())
    if not texte:
        raise ValueError(f"{nom} est obligatoire.")
    if len(texte) > maximum:
        raise ValueError(f"{nom} est trop long (maximum {maximum} caractères).")
    return texte


def _valider_note(note):
    if note is None:
        return None
    try:
        valeur = float(note)
    except (TypeError, ValueError):
        raise ValueError("La note doit être un nombre entre 0 et 5.")
    if not 0 <= valeur <= 5 or valeur * 2 != int(valeur * 2):
        raise ValueError("La note doit être comprise entre 0 et 5, par pas de 0,5.")
    return valeur


def _format_note(note):
    return "aucune" if note is None else f"{note:g}".replace(".", ",") + "/5"


def _doublon_exact(titre, alternatif=None):
    """Une œuvre porte-t-elle exactement ce titre (ou cet autre titre) ?"""
    candidats = {_normaliser(t) for t in (titre, alternatif) if t} - {""}
    for ligne in _lire_liste():
        noms = {_normaliser(ligne["titre"]), _normaliser(ligne["titre_alternatif"] or "")} - {""}
        if candidats & noms:
            return ligne
    return None


def _trouver_unique(titre):
    """Renvoie (ligne, None) si l'œuvre est identifiée sans ambiguïté, sinon (None, raison)."""
    cible = _normaliser(titre).strip()
    if not cible:
        return None, "Le titre est obligatoire."
    lignes = _lire_liste()
    exactes = [
        l for l in lignes
        if cible in (_normaliser(l["titre"]), _normaliser(l["titre_alternatif"] or ""))
    ]
    if len(exactes) == 1:
        return exactes[0], None
    candidats = exactes
    if not candidats and len(cible) >= 4:
        candidats = [
            l for l in lignes
            if cible in _normaliser(l["titre"]) or cible in _normaliser(l["titre_alternatif"] or "")
        ]
    if len(candidats) == 1:
        return candidats[0], None
    if not candidats:
        return None, f"« {titre} » ne figure pas dans la liste de lecture."
    noms = ", ".join(f"« {l['titre']} »" for l in candidats[:5])
    return None, f"Plusieurs œuvres correspondent à « {titre} » : {noms}. Précise le titre."


def _preparer(action, titre, categorie, auteur, genre, statut, note, titre_alternatif):
    """Valide la demande. Renvoie (opération, résumé lisible) ou lève ValueError."""
    if action not in ("ajouter", "modifier", "supprimer"):
        raise ValueError("L'action doit valoir 'ajouter', 'modifier' ou 'supprimer'.")
    titre = _nettoyer(titre, 200, "Le titre")

    if action == "ajouter":
        alternatif = _nettoyer(titre_alternatif, 200, "Le titre alternatif") if titre_alternatif else None
        existante = _doublon_exact(titre, alternatif)  # d'abord : inutile de demander des détails pour un doublon
        if existante:
            raise ValueError(
                f"« {existante['titre']} » figure déjà dans la liste (statut : {existante['statut']})."
            )
        categorie = _nettoyer(categorie, 20, "La catégorie (livre ou manga)").lower()
        if categorie not in CATEGORIES_VALIDES:
            raise ValueError("La catégorie doit être 'livre' ou 'manga'.")
        auteur = _nettoyer(auteur, 120, "L'auteur")
        genre = _nettoyer(genre, 60, "Le genre")
        statut = statut or "a_lire"
        if statut not in STATUTS_VALIDES:
            raise ValueError("Le statut doit être 'a_lire', 'en_cours' ou 'lu'.")
        note = _valider_note(note)
        if note is not None and statut != "lu":
            raise ValueError("Une note n'a de sens que pour une œuvre lue (statut « lu »).")
        operation = {"action": "ajouter", "titre": titre, "titre_alternatif": alternatif,
                     "auteur": auteur, "categorie": categorie, "genre": genre,
                     "statut": statut, "note": note}
        resume = f"Ajouter « {titre} » ({categorie}, {genre}, de {auteur}) avec le statut « {statut} »"
        if note is not None:
            resume += f" et la note {_format_note(note)}"
        return operation, resume

    ligne, raison = _trouver_unique(titre)
    if ligne is None:
        raise ValueError(raison)

    if action == "supprimer":
        detail = f"statut : {ligne['statut']}"
        if ligne["note"] is not None:
            detail += f", note : {_format_note(ligne['note'])}"
        return ({"action": "supprimer", "id": ligne["id"], "titre": ligne["titre"]},
                f"Supprimer « {ligne['titre']} » de ta liste ({detail})")

    # modifier
    if statut is None and note is None:
        raise ValueError("Indique le nouveau statut et/ou la nouvelle note.")
    if statut is not None and statut not in STATUTS_VALIDES:
        raise ValueError("Le statut doit être 'a_lire', 'en_cours' ou 'lu'.")
    note = _valider_note(note)
    statut_final = statut or ligne["statut"]
    if note is not None and statut_final != "lu":
        raise ValueError("Une note n'a de sens que pour une œuvre lue : passe son statut à « lu ».")
    note_finale = note if note is not None else (ligne["note"] if statut_final == "lu" else None)
    if statut_final == ligne["statut"] and note_finale == ligne["note"]:
        raise ValueError("Rien à modifier : l'œuvre a déjà ce statut et cette note.")
    changements = []
    if statut_final != ligne["statut"]:
        changements.append(f"statut « {ligne['statut']} » → « {statut_final} »")
    if note_finale != ligne["note"]:
        changements.append(f"note {_format_note(ligne['note'])} → {_format_note(note_finale)}")
    return ({"action": "modifier", "id": ligne["id"], "titre": ligne["titre"],
             "statut": statut_final, "note": note_finale},
            f"Modifier « {ligne['titre']} » : " + ", ".join(changements))


def _purger_expirees():
    limite = time.time() - DELAI_CONFIRMATION
    for identifiant in [i for i, p in EN_ATTENTE.items() if p["cree_a"] < limite]:
        EN_ATTENTE.pop(identifiant, None)


def _executer(op):
    """Écrit dans la base (seul endroit en lecture-écriture). Lève ValueError si c'est devenu impossible."""
    if op["action"] == "ajouter":
        existante = _doublon_exact(op["titre"], op["titre_alternatif"])
        if existante:  # la liste a pu changer depuis la proposition
            raise ValueError(f"« {existante['titre']} » figure déjà dans la liste.")
    conn = sqlite3.connect(DB_PATH)
    try:
        with conn:  # une transaction : tout ou rien
            conn.execute(
                "CREATE TABLE IF NOT EXISTS journal_modifications ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, "
                "action TEXT NOT NULL, resume TEXT NOT NULL)"
            )
            if op["action"] == "ajouter":
                conn.execute(
                    "INSERT INTO lectures (titre, titre_alternatif, auteur, type, genre, note, statut) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (op["titre"], op["titre_alternatif"], op["auteur"], op["categorie"],
                     op["genre"], op["note"], op["statut"]),
                )
                message = f"« {op['titre']} » a été ajouté à ta liste."
            elif op["action"] == "modifier":
                curseur = conn.execute(
                    "UPDATE lectures SET statut = ?, note = ? WHERE id = ?",
                    (op["statut"], op["note"], op["id"]),
                )
                if curseur.rowcount == 0:
                    raise ValueError("Cette œuvre n'existe plus dans la liste.")
                message = f"« {op['titre']} » a été modifié."
            else:
                curseur = conn.execute("DELETE FROM lectures WHERE id = ?", (op["id"],))
                if curseur.rowcount == 0:
                    raise ValueError("Cette œuvre n'existe plus dans la liste.")
                message = f"« {op['titre']} » a été supprimé de ta liste."
            conn.execute(
                "INSERT INTO journal_modifications (date, action, resume) VALUES (?, ?, ?)",
                (datetime.now().isoformat(timespec="seconds"), op["action"], message),
            )
    finally:
        conn.close()
    return message


@mcp.tool()
def proposer_modification(
    action: str,
    titre: str,
    categorie: str | None = None,
    auteur: str | None = None,
    genre: str | None = None,
    statut: str | None = None,
    note: float | None = None,
    titre_alternatif: str | None = None,
) -> dict:
    """Prépare l'ajout, la modification ou la suppression d'une œuvre de la liste de lecture.

    NE MODIFIE RIEN : l'utilisateur doit d'abord confirmer avec les boutons de l'interface.
    Utilise cet outil quand l'utilisateur demande d'ajouter une œuvre, de changer son statut,
    de la noter ou de la supprimer.

    Arguments :
    - action : 'ajouter', 'modifier' ou 'supprimer'.
    - titre : le titre de l'œuvre (pour modifier ou supprimer, tel qu'il figure dans la liste).
    - Pour 'ajouter' : categorie ('livre' ou 'manga'), auteur et genre sont obligatoires ;
      statut ('a_lire', 'en_cours' ou 'lu', 'a_lire' par défaut) ; note (de 0 à 5, par pas de 0,5,
      seulement si le statut est 'lu') ; titre_alternatif (titre dans une autre langue), facultatif.
      Si une information obligatoire manque, demande-la à l'utilisateur au lieu de l'inventer.
    - Pour 'modifier' : statut et/ou note. Une note n'a de sens que pour une œuvre lue ('lu').

    Si le résultat indique « confirmation_requise », décris ce qui est prévu et demande à
    l'utilisateur de confirmer ; ne dis jamais que c'est fait. Si le résultat indique « refuse »,
    explique la raison ou demande l'information manquante.
    """
    try:
        operation, resume = _preparer(action, titre, categorie, auteur, genre, statut, note, titre_alternatif)
    except ValueError as erreur:
        return {
            "statut": "refuse",
            "raison": str(erreur),
            "consigne": "Explique la raison à l'utilisateur ou demande l'information manquante. "
                        "Ne réessaie pas sans information nouvelle.",
        }
    _purger_expirees()
    identifiant = uuid.uuid4().hex[:8]
    EN_ATTENTE[identifiant] = {"operation": operation, "resume": resume, "cree_a": time.time()}
    while len(EN_ATTENTE) > MAX_EN_ATTENTE:
        EN_ATTENTE.pop(next(iter(EN_ATTENTE)))
    return {
        "statut": "confirmation_requise",
        "id": identifiant,
        "resume": resume,
        "consigne": "Rien n'a été modifié. Décris simplement ce qui est prévu et demande à "
                    "l'utilisateur de confirmer avec les boutons. Ne dis jamais que c'est fait.",
    }


@mcp.tool()
def appliquer_modification(identifiant: str) -> dict:
    """RÉSERVÉ À L'INTERFACE HUMAINE (bouton Confirmer). Le modèle ne doit jamais appeler cet outil.

    Applique une modification préparée par proposer_modification, une seule fois.
    """
    _purger_expirees()
    en_attente = EN_ATTENTE.pop(identifiant, None)
    if en_attente is None:
        return {"statut": "introuvable",
                "message": "Cette proposition n'existe plus (déjà traitée ou expirée)."}
    try:
        message = _executer(en_attente["operation"])
    except ValueError as erreur:
        return {"statut": "refuse", "message": str(erreur)}
    return {"statut": "applique", "message": message}


@mcp.tool()
def annuler_modification(identifiant: str) -> dict:
    """RÉSERVÉ À L'INTERFACE HUMAINE (bouton Annuler). Le modèle ne doit jamais appeler cet outil."""
    _purger_expirees()
    if EN_ATTENTE.pop(identifiant, None) is None:
        return {"statut": "introuvable",
                "message": "Cette proposition n'existe plus (déjà traitée ou expirée)."}
    return {"statut": "annule", "message": "Proposition annulée : rien n'a été modifié."}


if __name__ == "__main__":
    mcp.run()
