"""Teste l'API web avec un faux modèle sur une COPIE de la base : aucune clé, aucun quota, ta vraie liste n'est jamais touchée.

Usage (depuis la racine du projet) : python -m tests.test_web
Prérequis : python data/init_db.py
"""
import os
import shutil
import tempfile
from pathlib import Path

DOSSIER = tempfile.mkdtemp()
os.environ["LECTURES_DB"] = str(Path(DOSSIER) / "copie.db")  # lu par l'API et par le serveur MCP
shutil.copy("data/lectures.db", os.environ["LECTURES_DB"])

from fastapi.testclient import TestClient  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

from web import app as web_app  # noqa: E402

HUMAIN = {"X-Action": "humain"}


def appel(nom, args, i):
    return {"name": nom, "args": args, "id": f"c{i}"}


class FauxModele:
    """Réponses scénarisées selon la question posée."""

    def bind_tools(self, schemas):
        return self

    async def ainvoke(self, messages):
        question = [m for m in messages if getattr(m, "type", "") == "human"][-1].content
        dernier = messages[-1]
        if getattr(dernier, "type", "") == "tool":
            return AIMessage(content="Voici ta **réponse**.\n- premier point\n- second point")
        if "5/5" in question:
            return AIMessage(content="", tool_calls=[appel("requete_sql", {"requete": "SELECT titre FROM lectures WHERE note = 5"}, 1)])
        if "Quebert" in question:
            return AIMessage(content="", tool_calls=[appel("lire_resume_detaille", {"titre": "La Vérité sur l'affaire Harry Quebert"}, 2)])
        if "Ajoute" in question:
            return AIMessage(content="", tool_calls=[appel("proposer_modification", {
                "action": "ajouter", "titre": "Le Crime de l'Orient-Express", "categorie": "livre",
                "auteur": "Agatha Christie", "genre": "polar"}, 3)])
        if "doublon" in question:
            return AIMessage(content="", tool_calls=[appel("proposer_modification", {
                "action": "ajouter", "titre": "Ils étaient dix", "categorie": "livre",
                "auteur": "Agatha Christie", "genre": "polar"}, 4)])
        if "Supprime" in question:
            return AIMessage(content="", tool_calls=[appel("proposer_modification", {"action": "supprimer", "titre": "Bakuman"}, 5)])
        return AIMessage(content="Bonjour !")


web_app.creer_llm = lambda: FauxModele()


def nb_lectures(client):
    return len(client.get("/lectures").json())


with TestClient(web_app.app) as client:
    assert client.get("/health").json() == {"status": "ok"}
    assert "Carnet de lecture" in client.get("/").text
    lectures = client.get("/lectures").json()
    assert len(lectures) == 12 and {"titre", "type", "genre", "note", "statut"} <= set(lectures[0])
    print("OK  page, santé et liste de lecture")

    r = client.post("/ask", json={"question": "Quels sont mes 5/5 ?"}).json()
    assert r["tools"][0]["nom"] == "requete_sql" and r["tools"][0]["statut"] == "ok"
    assert r["steps"] == 2 and r["guardrails"] == [] and r["propositions"] == [] and "réponse" in r["answer"]
    print("OK  question simple : outil, étapes, réponse")

    r2 = client.post("/ask", json={"question": "Raconte la fin de Harry Quebert", "session_id": r["session_id"]}).json()
    assert r2["session_id"] == r["session_id"]
    assert r2["tools"][0]["statut"] == "refuse" and r2["guardrails"] == ["spoiler_refuse"]
    print("OK  refus du serveur visible dans la trace et dans les garde-fous")

    assert len(client.app.state.conversations[r["session_id"]]) > 4
    assert client.delete(f"/conversations/{r['session_id']}").status_code == 204
    assert r["session_id"] not in client.app.state.conversations
    assert client.post("/ask", json={"question": ""}).status_code == 422
    assert client.post("/ask", json={"question": "x" * 1001}).status_code == 422
    print("OK  mémoire de conversation effacée ; questions vides ou trop longues refusées")

    # --- écriture : le modèle propose, seul l'humain confirme ---
    avant = nb_lectures(client)
    a = client.post("/ask", json={"question": "Ajoute ce livre"}).json()
    assert a["tools"][0]["statut"] == "en_attente" and a["guardrails"] == ["confirmation_requise"]
    assert len(a["propositions"]) == 1 and "Orient-Express" in a["propositions"][0]["resume"]
    assert nb_lectures(client) == avant, "la proposition ne doit rien écrire"
    pid = a["propositions"][0]["id"]
    print("OK  l'ajout est proposé, pas écrit")

    assert client.post(f"/confirmer/{pid}").status_code == 403              # sans l'en-tête humain
    assert client.post("/confirmer/pas-un-identifiant", headers=HUMAIN).status_code == 422
    assert client.post("/confirmer/deadbeef", headers=HUMAIN).status_code == 404
    assert nb_lectures(client) == avant
    print("OK  confirmation refusée sans en-tête humain, avec un identifiant invalide ou inconnu")

    ok = client.post(f"/confirmer/{pid}", headers=HUMAIN)
    assert ok.status_code == 200 and "ajouté" in ok.json()["message"]
    assert nb_lectures(client) == avant + 1
    assert any(o["titre"] == "Le Crime de l'Orient-Express" and o["statut"] == "a_lire" for o in client.get("/lectures").json())
    assert client.post(f"/confirmer/{pid}", headers=HUMAIN).status_code == 404   # pas de rejeu
    print("OK  confirmer écrit une seule fois")

    d = client.post("/ask", json={"question": "Ajoute un doublon"}).json()
    assert d["tools"][0]["statut"] == "refuse_ecriture" and d["guardrails"] == ["ecriture_refusee"] and d["propositions"] == []
    print("OK  doublon : refusé par le serveur, aucun bouton affiché")

    s = client.post("/ask", json={"question": "Supprime Bakuman"}).json()
    sid = s["propositions"][0]["id"]
    assert client.post(f"/annuler/{sid}", headers=HUMAIN).status_code == 200
    assert client.post(f"/confirmer/{sid}", headers=HUMAIN).status_code == 404
    assert nb_lectures(client) == avant + 1
    print("OK  annuler : rien n'est supprimé, la proposition disparaît")

# erreur du modèle : message propre, pas de fuite technique
class ModeleEnPanne(FauxModele):
    async def ainvoke(self, messages):
        raise Exception("Error code: 429 - Rate limit reached ... on requests per day (RPD)")

web_app.creer_llm = lambda: ModeleEnPanne()
with TestClient(web_app.app) as client:
    r = client.post("/ask", json={"question": "bonjour"})
    assert r.status_code == 429 and "Quota quotidien" in r.json()["detail"]
    assert "RPD" not in r.text
    print("OK  quota atteint : message clair, sans détail technique")

shutil.rmtree(DOSSIER, ignore_errors=True)
print("\nTous les tests de l'API web passent (sur une copie : ta liste n'a pas bougé).")
