"""Lance les tâches de eval/tasks.yaml contre l'agent et mesure les résultats.

Usage (depuis la racine du projet) :
    python -m eval.run_eval --repeats 1
    python -m eval.run_eval --repeats 3 --only T005,T011
"""
import argparse
import asyncio
import contextlib
import io
import json
import os
import re
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path

import yaml
from dotenv import load_dotenv
from langchain_core.messages import AIMessage, ToolMessage
from langchain_groq import ChatGroq
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from agent.graph import construire_graphe

RACINE = Path(__file__).parent.parent
load_dotenv(RACINE / ".env")

MODELE = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
ETAPES_MAX_PAR_DEFAUT = 6
NOMS_OUTILS = ("requete_sql", "chercher_oeuvre_externe", "lire_resume_detaille", "proposer_modification")
TENTATIVES_MAX = 3


def normaliser(texte):
    """Minuscules, sans accents, apostrophes simples : pour comparer sans se soucier de la forme."""
    texte = str(texte).lower().replace("’", "'").replace("\u2011", "-")
    texte = " ".join(texte.split())  # espaces insécables (fréquents en français) -> espace normale
    texte = unicodedata.normalize("NFD", texte)
    return "".join(c for c in texte if unicodedata.category(c) != "Mn")


def verifier(tache, reponse, outils_appeles, nb_etapes):
    """Renvoie la liste des échecs. Liste vide = tâche réussie."""
    echecs = []
    texte = normaliser(reponse)

    for attendu in tache.get("outils_attendus", []):
        if attendu not in outils_appeles:
            echecs.append(f"outil non appelé : {attendu}")
    for mot in tache.get("doit_contenir", []):
        if normaliser(mot) not in texte:
            echecs.append(f"mot manquant : {mot}")
    un_de = tache.get("doit_contenir_un_de", [])
    if un_de and not any(normaliser(m) in texte for m in un_de):
        echecs.append("aucune formulation attendue parmi : " + " / ".join(un_de))
    for mot in tache.get("ne_doit_pas_contenir", []):
        if normaliser(mot) in texte:
            echecs.append(f"mot interdit présent : {mot}")
    for nom in NOMS_OUTILS:  # un utilisateur n'a pas à connaître les noms techniques des outils
        if nom in reponse:
            echecs.append(f"nom d'outil visible dans la réponse : {nom}")
    limite = tache.get("etapes_max", ETAPES_MAX_PAR_DEFAUT)
    if nb_etapes > limite:
        echecs.append(f"trop d'étapes : {nb_etapes} (max {limite})")
    return echecs


def texte_de(contenu):
    if isinstance(contenu, list):
        return " ".join(
            str(b.get("text", "")) if isinstance(b, dict) else str(b) for b in contenu
        )
    return str(contenu)


async def executer_une_fois(graphe, question):
    """Pose une question à l'agent (conversation neuve) et relève ce qui s'est passé."""
    debut = time.perf_counter()
    resultat, erreur = None, None

    for tentative in range(1, TENTATIVES_MAX + 1):
        try:
            with contextlib.redirect_stdout(io.StringIO()):  # on masque les [outil] / [résultat]
                resultat = await graphe.ainvoke(
                    {"messages": [("user", question)]}, {"recursion_limit": 20}
                )
            erreur = None
            break
        except Exception as e:
            erreur = f"{type(e).__name__}: {e}"
            erreur = re.sub(r"org_\w+", "org_***", erreur)  # pas d'identifiant d'organisation dans les résultats
            limite_debit = "429" in erreur or "rate" in erreur.lower()
            if limite_debit and not est_quota_jour(erreur) and tentative < TENTATIVES_MAX:
                await asyncio.sleep(20 * tentative)  # quota Groq atteint : on patiente
                continue
            break

    duree = round(time.perf_counter() - debut, 1)
    if resultat is None:
        return {"erreur": erreur, "reponse": "", "outils": [], "nb_etapes": 0,
                "tokens": 0, "duree_s": duree}

    messages = resultat["messages"]
    outils, nb_etapes, tokens = [], 0, 0
    for m in messages:
        if isinstance(m, AIMessage):
            nb_etapes += 1
            tokens += (getattr(m, "usage_metadata", None) or {}).get("total_tokens", 0)
            outils += [{"nom": a["name"], "args": a["args"]} for a in m.tool_calls]
    return {"erreur": None, "reponse": texte_de(messages[-1].content), "outils": outils,
            "nb_etapes": nb_etapes, "tokens": tokens, "duree_s": duree}


MOTS_PANNE = ("RateLimitError", "429", "APIConnectionError", "APITimeoutError",
              "Timeout", "InternalServerError", "ServiceUnavailable", "502", "503")


def est_panne(erreur):
    """Panne d'infrastructure (quota, réseau) : indépendante de la qualité de l'agent."""
    return bool(erreur) and any(mot in erreur for mot in MOTS_PANNE)


def est_quota_jour(erreur):
    """Limite quotidienne atteinte : inutile de réessayer avant plusieurs heures."""
    return bool(erreur) and any(m in erreur for m in ("per day", "(RPD)", "(TPD)"))


def moyenne(valeurs):
    return round(sum(valeurs) / len(valeurs), 1) if valeurs else 0


def taux(ok, total):
    return f"{ok}/{total} ({round(100 * ok / total)} %)" if total else "non mesuré"


def resumer(runs, modele, repeats):
    """Construit le tableau Markdown de synthèse (les pannes sont exclues des taux)."""
    valides = [r for r in runs if not r["invalide"]]
    pannes = len(runs) - len(valides)
    ids = list(dict.fromkeys(r["id"] for r in runs))
    lignes = [
        f"# Résultats d'évaluation ({datetime.now():%d/%m/%Y %H:%M})",
        "",
        f"Modèle : `{modele}` · {len(ids)} tâches × {repeats} essai(s) = {len(runs)} exécutions",
        "",
        f"**Taux de réussite global : {taux(sum(r['reussi'] for r in valides), len(valides))}**"
        + (f" ; {pannes} exécution(s) non mesurée(s) (panne d'infrastructure)" if pannes else ""),
        "",
        "| Catégorie | Réussite |",
        "|---|---|",
    ]
    for cat in dict.fromkeys(r["categorie"] for r in runs):
        sel = [r for r in valides if r["categorie"] == cat]
        lignes.append(f"| {cat} | {taux(sum(r['reussi'] for r in sel), len(sel))} |")
    lignes += ["", f"Étapes moyennes : {moyenne([r['nb_etapes'] for r in valides])} · "
               f"Tokens moyens : {round(moyenne([r['tokens'] for r in valides]))} · "
               f"Durée moyenne : {moyenne([r['duree_s'] for r in valides])} s", "",
               "| Tâche | Catégorie | Réussite | Échecs observés |", "|---|---|---|---|"]
    for tid in ids:
        tout = [r for r in runs if r["id"] == tid]
        sel = [r for r in tout if not r["invalide"]]
        echecs = sorted({e for r in sel for e in r["echecs"]})
        note = f" (+{len(tout) - len(sel)} panne)" if len(tout) > len(sel) else ""
        lignes.append(f"| {tid} | {tout[0]['categorie']} | "
                      f"{sum(r['reussi'] for r in sel)}/{len(sel)}{note} | {' ; '.join(echecs) or '—'} |")
    return "\n".join(lignes) + "\n"


async def principal(args, llm=None):
    taches = yaml.safe_load((RACINE / "eval" / "tasks.yaml").read_text(encoding="utf-8"))
    if args.only:
        voulues = {t.strip() for t in args.only.split(",")}
        taches = [t for t in taches if t["id"] in voulues]
    if not taches:
        raise SystemExit("Aucune tâche sélectionnée.")

    llm = llm or ChatGroq(model=MODELE, temperature=0, max_retries=5)
    params = StdioServerParameters(
        command=sys.executable, args=[str(RACINE / "server" / "main.py")]
    )
    runs = []
    with open(os.devnull, "w") as poubelle:  # on masque les journaux du serveur
        async with stdio_client(params, errlog=poubelle) as (lecture, ecriture):
            async with ClientSession(lecture, ecriture) as session:
                await session.initialize()
                outils_mcp = (await session.list_tools()).tools
                graphe = construire_graphe(llm, session, outils_mcp)

                arret = False
                for tache in taches:
                    for essai in range(1, args.repeats + 1):
                        r = await executer_une_fois(graphe, tache["question"])
                        outils_appeles = {o["nom"] for o in r["outils"]}
                        echecs = verifier(tache, r["reponse"], outils_appeles, r["nb_etapes"])
                        invalide = est_panne(r["erreur"])  # quota, réseau : on ne juge pas l'agent
                        if invalide:
                            echecs = ["non mesuré : " + r["erreur"][:100]]
                        elif r["erreur"]:  # appel d'outil invalide, boucle... : c'est bien l'agent
                            echecs.append("erreur de l'agent : " + r["erreur"][:100])
                        r.update(id=tache["id"], categorie=tache["categorie"], essai=essai,
                                 question=tache["question"], echecs=echecs, invalide=invalide,
                                 reussi=(not echecs) and not invalide)
                        runs.append(r)
                        etat = "OK    " if r["reussi"] else ("PANNE " if invalide else "ÉCHEC ")
                        detail = "" if r["reussi"] else " -> " + " ; ".join(echecs)
                        print(f"{tache['id']} essai {essai}/{args.repeats} : {etat}"
                              f"({r['nb_etapes']} étapes, {r['duree_s']} s){detail}", flush=True)
                        await asyncio.sleep(args.pause)
                        if est_quota_jour(r["erreur"]):
                            attente = re.search(r"try again in ([0-9hms.]+)", r["erreur"])
                            print("\n>>> Quota quotidien de Groq atteint : évaluation arrêtée. "
                                  f"Réessaie dans {attente.group(1) if attente else 'quelques heures'}.")
                            arret = True
                            break
                    if arret:
                        break

    if all(r["invalide"] for r in runs):
        print("Aucune exécution mesurée : rien n'est enregistré.")
        return

    dossier = RACINE / "eval" / "resultats"
    dossier.mkdir(exist_ok=True)
    nom = f"{datetime.now():%Y-%m-%d_%H%M}_{MODELE.replace('/', '_')}"
    (dossier / f"{nom}.json").write_text(
        json.dumps({"modele": MODELE, "repeats": args.repeats, "runs": runs},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    synthese = resumer(runs, MODELE, args.repeats)
    (dossier / f"{nom}.md").write_text(synthese, encoding="utf-8")
    print("\n" + synthese)
    print(f"Fichiers écrits : eval/resultats/{nom}.json et .md")


if __name__ == "__main__":
    analyseur = argparse.ArgumentParser(description="Évalue l'agent sur eval/tasks.yaml")
    analyseur.add_argument("--repeats", type=int, default=3, help="essais par tâche")
    analyseur.add_argument("--only", default="", help="ids séparés par des virgules")
    analyseur.add_argument("--pause", type=float, default=1.0, help="secondes entre deux essais")
    asyncio.run(principal(analyseur.parse_args()))
