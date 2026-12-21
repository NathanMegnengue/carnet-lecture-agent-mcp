"""Interface web de l'agent : API FastAPI + page statique (même principe que le projet RAG)."""
import asyncio
import json
import os
import re
import sqlite3
import sys
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi import Path as ParametreChemin
from fastapi.responses import FileResponse, Response
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import BaseModel, Field

from agent import guardrails as G
from agent.graph import construire_graphe

RACINE = Path(__file__).parent.parent
load_dotenv(RACINE / ".env")

MODELE = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
DB_PATH = Path(os.getenv("LECTURES_DB") or RACINE / "data" / "lectures.db")
PAGE = Path(__file__).parent / "static" / "index.html"

MAX_QUESTION = 1000
MAX_MESSAGES = 60  # taille maximale de l'historique gardé par conversation
MAX_CONVERSATIONS = 20


def creer_llm():
    if not os.getenv("GROQ_API_KEY"):
        raise RuntimeError("GROQ_API_KEY est absente : renseigne-la dans le fichier .env")
    from langchain_groq import ChatGroq

    return ChatGroq(model=MODELE, temperature=0, max_retries=3)


@asynccontextmanager
async def lifespan(app):
    env = {k: os.environ[k] for k in ("LECTURES_DB",) if k in os.environ} or None
    params = StdioServerParameters(
        command=sys.executable, args=[str(RACINE / "server" / "main.py")], env=env
    )
    with open(os.devnull, "w") as poubelle:  # on masque les journaux du serveur MCP
        async with stdio_client(params, errlog=poubelle) as (lecture, ecriture):
            async with ClientSession(lecture, ecriture) as session:
                await session.initialize()
                outils = (await session.list_tools()).tools
                app.state.graphe = construire_graphe(creer_llm(), session, outils)
                app.state.session = session
                app.state.conversations = {}
                app.state.verrou = asyncio.Lock()  # une question à la fois : protège le quota
                yield


app = FastAPI(title="Carnet de lecture : agent MCP", lifespan=lifespan)


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION)
    session_id: str | None = Field(default=None, max_length=64)


def tronquer(messages):
    """Garde les derniers messages, en repartant toujours d'une question de l'utilisateur."""
    if len(messages) <= MAX_MESSAGES:
        return messages
    reste = messages[-MAX_MESSAGES:]
    for i, m in enumerate(reste):
        if isinstance(m, HumanMessage):
            return reste[i:]
    return []


def construire_reponse(messages, duree_ms, session_id):
    """Résume le tour : réponse, outils appelés, garde-fous déclenchés."""
    tour = G.tour_courant(messages)
    resultats = {m.tool_call_id: m for m in tour if isinstance(m, ToolMessage)}
    outils, garde_fous = [], []

    def signaler(nom):
        if nom not in garde_fous:
            garde_fous.append(nom)

    for m in tour:
        if not isinstance(m, AIMessage):
            continue
        for appel in m.tool_calls:
            retour = resultats.get(appel["id"])
            contenu = str(retour.content) if retour else ""
            statut = "ok"
            if contenu == G.CONSIGNE_APPEL_REPETE:
                statut = "bloque_repete"
                signaler("appel_repete")
            elif contenu == G.CONSIGNE_REFUS_DEFINITIF:
                statut = "bloque_refus"
                signaler("refus_definitif")
            elif contenu.startswith("ERREUR"):
                statut = "erreur"
            elif re.search(r'"statut"\s*:\s*"confirmation_requise"', contenu):
                statut = "en_attente"
                signaler("confirmation_requise")
            elif re.search(r'"statut"\s*:\s*"refuse"', contenu):
                statut = "refuse_ecriture"
                signaler("ecriture_refusee")
            elif re.search(r'"acces"\s*:\s*"refuse"', contenu):
                statut = "refuse"
                signaler("spoiler_refuse")
            apercu = " ".join(contenu.split())[:300]
            if appel["name"] == "lire_resume_detaille" and statut == "ok":
                apercu = "[intrigue masquée dans la trace pour éviter les spoilers]"
            outils.append({"nom": appel["name"], "args": appel["args"],
                           "statut": statut, "apercu": apercu})

    reponse = str(messages[-1].content)
    if reponse == G.MESSAGE_LIMITE:
        signaler("limite_appels")
    if reponse == G.MESSAGE_APPEL_INVALIDE:
        signaler("appel_invalide")
    if reponse.endswith(G.NOTE_SOURCE):
        signaler("source_ajoutee")

    return {
        "session_id": session_id,
        "answer": reponse,
        "steps": sum(isinstance(m, AIMessage) for m in tour),
        "latency_ms": duree_ms,
        "tools": outils,
        "guardrails": garde_fous,
        "propositions": G.propositions_du_tour(messages),
    }


@app.get("/")
def accueil():
    return FileResponse(PAGE)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/config")
def config():
    return {"modele": MODELE}


@app.get("/lectures")
def lectures():
    if not DB_PATH.exists():
        raise HTTPException(500, "Base introuvable : lance python data/init_db.py")
    conn = sqlite3.connect(f"{DB_PATH.as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        lignes = conn.execute(
            "SELECT titre, type, genre, note, statut FROM lectures ORDER BY titre"
        ).fetchall()
    finally:
        conn.close()
    return [dict(ligne) for ligne in lignes]


@app.post("/ask")
async def ask(corps: Question, request: Request):
    question = corps.question.strip()
    if not question:
        raise HTTPException(400, "La question est vide.")
    etat = request.app.state
    session_id = corps.session_id or uuid.uuid4().hex

    async with etat.verrou:
        historique = etat.conversations.get(session_id, [])
        debut = time.perf_counter()
        try:
            resultat = await etat.graphe.ainvoke(
                {"messages": historique + [("user", question)]}, {"recursion_limit": 20}
            )
        except Exception as erreur:
            texte = f"{type(erreur).__name__}: {erreur}"
            if "per day" in texte:
                raise HTTPException(429, "Quota quotidien du modèle atteint : réessaie plus tard.")
            if "429" in texte or "RateLimit" in texte:
                raise HTTPException(429, "Trop de requêtes pour le moment : réessaie dans une minute.")
            # le détail reste dans le terminal (sans identifiant d'organisation), pas à l'écran
            print("[erreur modèle]", re.sub(r"org_\w+", "org_***", texte)[:400], flush=True)
            raise HTTPException(502, f"Le modèle n'a pas pu répondre ({type(erreur).__name__}).")
        duree_ms = round((time.perf_counter() - debut) * 1000)
        messages = resultat["messages"]
        etat.conversations[session_id] = tronquer(messages)
        while len(etat.conversations) > MAX_CONVERSATIONS:
            etat.conversations.pop(next(iter(etat.conversations)))

    return construire_reponse(messages, duree_ms, session_id)


@app.delete("/conversations/{session_id}", status_code=204)
async def oublier(session_id: str, request: Request):
    request.app.state.conversations.pop(session_id, None)
    return Response(status_code=204)


# --- Confirmation humaine : seuls ces deux points d'entrée peuvent écrire dans la liste ---

ID_PROPOSITION = r"^[0-9a-f]{8}$"


def exiger_humain(request: Request):
    # En-tête personnalisé : une page web tierce ne peut pas l'envoyer sans l'accord du navigateur.
    if request.headers.get("x-action") != "humain":
        raise HTTPException(403, "Action réservée à l'interface.")


async def decider(request: Request, outil: str, identifiant: str):
    etat = request.app.state
    async with etat.verrou:
        reponse = await etat.session.call_tool(outil, {"identifiant": identifiant})
    try:
        if reponse.isError:
            raise ValueError
        return json.loads(reponse.content[0].text)
    except ValueError:
        raise HTTPException(500, "Le serveur n'a pas pu traiter la demande.")


@app.post("/confirmer/{identifiant}")
async def confirmer(request: Request, identifiant: str = ParametreChemin(pattern=ID_PROPOSITION)):
    exiger_humain(request)
    resultat = await decider(request, "appliquer_modification", identifiant)
    if resultat.get("statut") == "introuvable":
        raise HTTPException(404, resultat["message"])
    if resultat.get("statut") != "applique":
        raise HTTPException(409, resultat.get("message", "Modification refusée."))
    return resultat


@app.post("/annuler/{identifiant}")
async def annuler(request: Request, identifiant: str = ParametreChemin(pattern=ID_PROPOSITION)):
    exiger_humain(request)
    resultat = await decider(request, "annuler_modification", identifiant)
    if resultat.get("statut") == "introuvable":
        raise HTTPException(404, resultat["message"])
    return resultat
