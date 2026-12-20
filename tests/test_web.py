"""Teste l'API web avec un faux modèle : aucune clé, aucun quota, aucun réseau.

Usage (depuis la racine du projet) : python -m tests.test_web
Prérequis : python data/init_db.py
"""
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from web import app as web_app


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
        return AIMessage(content="Bonjour !")


web_app.creer_llm = lambda: FauxModele()

with TestClient(web_app.app) as client:
    assert client.get("/health").json() == {"status": "ok"}
    assert "Carnet de lecture" in client.get("/").text

    lectures = client.get("/lectures").json()
    assert len(lectures) == 12 and {"titre", "type", "genre", "note", "statut"} <= set(lectures[0])
    print("OK  page, santé et liste de lecture")

    r = client.post("/ask", json={"question": "Quels sont mes 5/5 ?"}).json()
    assert r["tools"][0]["nom"] == "requete_sql" and r["tools"][0]["statut"] == "ok"
    assert r["steps"] == 2 and r["guardrails"] == [] and "réponse" in r["answer"]
    print("OK  question simple : outil, étapes, réponse")

    r2 = client.post("/ask", json={"question": "Raconte la fin de Harry Quebert", "session_id": r["session_id"]}).json()
    assert r2["session_id"] == r["session_id"]
    assert r2["tools"][0]["statut"] == "refuse" and r2["guardrails"] == ["spoiler_refuse"]
    print("OK  refus du serveur visible dans la trace et dans les garde-fous")

    conversation = client.app.state.conversations[r["session_id"]]
    assert len(conversation) > 4
    assert client.delete(f"/conversations/{r['session_id']}").status_code == 204
    assert r["session_id"] not in client.app.state.conversations
    print("OK  mémoire de conversation conservée puis effacée")

    assert client.post("/ask", json={"question": ""}).status_code == 422
    assert client.post("/ask", json={"question": "x" * 1001}).status_code == 422
    print("OK  questions vides ou trop longues refusées")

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

print("\nTous les tests de l'API web passent.")
