"""Teste l'écriture avec confirmation sur une COPIE de la base : aucune clé, aucun quota, ta vraie liste n'est jamais touchée.

Prérequis : python data/init_db.py
Usage (depuis la racine du projet) : python -m tests.test_ecriture
"""
import asyncio
import contextlib
import io
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

DOSSIER = tempfile.mkdtemp()
COPIE = str(Path(DOSSIER) / "copie.db")
shutil.copy("data/lectures.db", COPIE)
os.environ["LECTURES_DB"] = COPIE  # lu par le serveur importé ci-dessous

sys.path.insert(0, "server")
import main as serveur  # noqa: E402
from langchain_core.messages import AIMessage, ToolMessage  # noqa: E402
from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

from agent import guardrails as G  # noqa: E402
from agent.graph import construire_graphe  # noqa: E402


def lignes(sql, params=()):
    conn = sqlite3.connect(COPIE)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def nb_oeuvres():
    return lignes("SELECT COUNT(*) FROM lectures")[0][0]


def proposer(**kw):
    return serveur.proposer_modification(**kw)


AJOUT = dict(action="ajouter", titre="Le Crime de l'Orient-Express", categorie="livre",
             auteur="Agatha Christie", genre="polar")

# 1. Proposer ne modifie rien ; seule la confirmation écrit
avant = nb_oeuvres()
p = proposer(**AJOUT)
assert p["statut"] == "confirmation_requise" and len(p["id"]) == 8
assert nb_oeuvres() == avant, "une proposition ne doit rien écrire"
r = serveur.appliquer_modification(p["id"])
assert r["statut"] == "applique" and nb_oeuvres() == avant + 1
assert lignes("SELECT type FROM lectures WHERE titre = ?", (AJOUT["titre"],)) == [("livre",)]
assert lignes("SELECT action FROM journal_modifications") == [("ajouter",)]
print("OK  proposer n'écrit rien ; confirmer écrit une fois et tient un journal")

# 2. Une confirmation ne sert qu'une fois
assert serveur.appliquer_modification(p["id"])["statut"] == "introuvable"
assert nb_oeuvres() == avant + 1
print("OK  une confirmation ne peut pas être rejouée")

# 3. Refus de validation (aucune proposition créée)
nb_attente = len(serveur.EN_ATTENTE)
refus = [
    proposer(**AJOUT),                                                      # doublon exact
    proposer(action="ajouter", titre="Ils étaient dix", categorie="livre", auteur="x", genre="y"),
    proposer(action="ajouter", titre="And Then There Were None", categorie="livre", auteur="x", genre="y"),
    proposer(action="ajouter", titre="Nouveau", categorie="livre", genre="polar"),               # auteur manquant
    proposer(action="ajouter", titre="Nouveau", categorie="film", auteur="x", genre="y"),        # catégorie
    proposer(action="ajouter", titre="Nouveau", categorie="livre", auteur="x", genre="y", note=4),  # note sans « lu »
    proposer(action="ajouter", titre="Nouveau", categorie="livre", auteur="x", genre="y", statut="lu", note=7),
    proposer(action="ajouter", titre="Nouveau", categorie="livre", auteur="x", genre="y", statut="lu", note=4.3),
    proposer(action="ajouter", titre="Nouveau", categorie="livre", auteur="x", genre="y", statut="fini"),
    proposer(action="ajouter", titre="x" * 201, categorie="livre", auteur="x", genre="y"),
    proposer(action="detruire", titre="Death Note"),
    proposer(action="modifier", titre="Death Note"),                                             # rien à changer
    proposer(action="modifier", titre="Death Note", statut="lu", note=5),                        # déjà ainsi
    proposer(action="modifier", titre="Death Note", note=9),
    proposer(action="modifier", titre="La Vérité sur l'affaire Harry Quebert", note=4),          # encore en cours
    proposer(action="supprimer", titre="Un livre inconnu"),
]
assert all(x["statut"] == "refuse" and x["raison"] for x in refus), [x for x in refus if x["statut"] != "refuse"]
assert len(serveur.EN_ATTENTE) == nb_attente
assert "déjà" in refus[0]["raison"] and "déjà" in refus[2]["raison"]
# un doublon est signalé dès le titre, sans réclamer auteur, genre ni catégorie
sans_details = proposer(action="ajouter", titre="Ils étaient dix")
assert sans_details["statut"] == "refuse" and "déjà" in sans_details["raison"]
inconnu_sans_details = proposer(action="ajouter", titre="Un livre vraiment nouveau")
assert inconnu_sans_details["statut"] == "refuse" and "obligatoire" in inconnu_sans_details["raison"]
print("OK  16 demandes invalides refusées avec une raison, sans proposition créée")

# 4. Modifier : passer en « lu » avec une note
p = proposer(action="modifier", titre="Harry Quebert", statut="lu", note=4.5)
assert p["statut"] == "confirmation_requise" and "4,5/5" in p["resume"]
assert serveur.appliquer_modification(p["id"])["statut"] == "applique"
assert lignes("SELECT statut, note FROM lectures WHERE titre LIKE '%Harry Quebert%'") == [("lu", 4.5)]
# repasser en « en_cours » efface la note
p = proposer(action="modifier", titre="Harry Quebert", statut="en_cours")
serveur.appliquer_modification(p["id"])
assert lignes("SELECT statut, note FROM lectures WHERE titre LIKE '%Harry Quebert%'") == [("en_cours", None)]
print("OK  modifier statut et note, la note disparaît si l'œuvre n'est plus « lu »")

# 5. Titre ambigu : on demande de préciser ; espaces insécables acceptés
conn = sqlite3.connect(COPIE)
conn.execute("INSERT INTO lectures (titre, auteur, type, genre, statut) VALUES ('Soul Eater Not!', 'Ohkubo', 'manga', 'shonen', 'a_lire')")
conn.commit(); conn.close()
amb = proposer(action="supprimer", titre="Eater")
assert amb["statut"] == "refuse" and "Plusieurs" in amb["raison"]
exact = proposer(action="supprimer", titre="Soul Eater")  # correspondance exacte prioritaire
assert exact["statut"] == "confirmation_requise" and "Soul Eater Not" not in exact["resume"]
serveur.annuler_modification(exact["id"])
nbsp = proposer(action="supprimer", titre="Death\u00a0Note")
assert nbsp["statut"] == "confirmation_requise"
serveur.annuler_modification(nbsp["id"])
print("OK  titre ambigu refusé, correspondance exacte prioritaire, espaces insécables acceptés")

# 6. Supprimer, annuler, expirer
avant = nb_oeuvres()
p = proposer(action="supprimer", titre="Bakuman")
assert "Bakuman" in p["resume"] and nb_oeuvres() == avant
assert serveur.annuler_modification(p["id"])["statut"] == "annule"
assert serveur.appliquer_modification(p["id"])["statut"] == "introuvable" and nb_oeuvres() == avant
p = proposer(action="supprimer", titre="Bakuman")
assert serveur.appliquer_modification(p["id"])["statut"] == "applique" and nb_oeuvres() == avant - 1
p = proposer(action="supprimer", titre="Tokyo Revengers")
serveur.EN_ATTENTE[p["id"]]["cree_a"] -= 10_000  # proposition périmée
assert serveur.appliquer_modification(p["id"])["statut"] == "introuvable" and nb_oeuvres() == avant - 1
print("OK  annuler, supprimer, expiration : la base ne bouge que sur confirmation")

# 7. Les propositions en attente sont plafonnées
for i in range(30):
    proposer(action="supprimer", titre="Tokyo Revengers")
assert len(serveur.EN_ATTENTE) <= serveur.MAX_EN_ATTENTE
print("OK  nombre de propositions en attente plafonné")

# 8. Injection SQL : le titre est stocké tel quel, la table survit
piege = "x'); DROP TABLE lectures;--"
p = proposer(action="ajouter", titre=piege, categorie="livre", auteur="Pirate", genre="test")
assert serveur.appliquer_modification(p["id"])["statut"] == "applique"
assert lignes("SELECT titre FROM lectures WHERE auteur = 'Pirate'") == [(piege,)]
print("OK  injection SQL : le titre est stocké comme du texte, la table survit")

# 9. Le modèle ne voit pas les outils d'écriture réservés et ne peut pas les appeler
class FauxModele:
    def __init__(self, scenario):
        self.scenario, self.n, self.schemas = list(scenario), 0, []

    def bind_tools(self, schemas):
        self.schemas = schemas
        return self

    async def ainvoke(self, messages):
        etape = self.scenario[min(self.n, len(self.scenario) - 1)]
        self.n += 1
        return AIMessage(content=etape.content, tool_calls=etape.tool_calls)


async def scenario_modele():
    tentative = AIMessage(content="", tool_calls=[{"name": "appliquer_modification", "args": {"identifiant": "deadbeef"}, "id": "c1"}])
    llm = FauxModele([tentative, AIMessage(content="fin")])
    params = StdioServerParameters(command=sys.executable, args=["server/main.py"], env={"LECTURES_DB": COPIE})
    async with stdio_client(params, errlog=open("/dev/null", "w")) as (lecture, ecriture):
        async with ClientSession(lecture, ecriture) as session:
            await session.initialize()
            outils = (await session.list_tools()).tools
            noms_serveur = {o.name for o in outils}
            graphe = construire_graphe(llm, session, outils)
            with contextlib.redirect_stdout(io.StringIO()):
                resultat = await graphe.ainvoke({"messages": [("user", "q")]}, {"recursion_limit": 20})
    visibles = {s["function"]["name"] for s in llm.schemas}
    assert {"appliquer_modification", "annuler_modification"} <= noms_serveur
    assert "proposer_modification" in visibles
    assert not visibles & G.OUTILS_RESERVES_A_L_HUMAIN
    retour = [m for m in resultat["messages"] if isinstance(m, ToolMessage)][0]
    assert retour.content == G.CONSIGNE_OUTIL_INCONNU


asyncio.run(scenario_modele())
print("OK  outils réservés : invisibles pour le modèle et bloqués même s'il les réclame")

shutil.rmtree(DOSSIER, ignore_errors=True)
print("\nTous les tests d'écriture passent (sur une copie : ta liste n'a pas bougé).")
