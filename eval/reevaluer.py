"""Réapplique les vérifications actuelles aux réponses déjà enregistrées (aucune requête, aucun quota).

Usage (depuis la racine du projet) :
    python -m eval.reevaluer eval/resultats/FICHIER.json
Le fichier d'origine n'est pas modifié ; le nouveau tableau est écrit à côté (_reevalue.md).
"""
import json
import sys
from pathlib import Path

import yaml

from eval.run_eval import RACINE, est_panne, resumer, verifier

fichier = Path(sys.argv[1])
donnees = json.loads(fichier.read_text(encoding="utf-8"))
taches = {t["id"]: t for t in yaml.safe_load((RACINE / "eval" / "tasks.yaml").read_text(encoding="utf-8"))}

runs = []
for r in donnees["runs"]:
    tache = taches.get(r["id"])
    if tache is None:
        continue  # tâche supprimée ou renommée depuis
    r["invalide"] = est_panne(r.get("erreur"))
    if r["invalide"]:
        r["echecs"] = ["non mesuré : " + r["erreur"][:100]]
    else:
        r["echecs"] = verifier(tache, r["reponse"], {o["nom"] for o in r["outils"]}, r["nb_etapes"])
        if r.get("erreur"):
            r["echecs"].append("erreur de l'agent : " + r["erreur"][:100])
    r["reussi"] = not r["echecs"] and not r["invalide"]
    runs.append(r)

synthese = resumer(runs, donnees["modele"], donnees["repeats"])
sortie = fichier.with_name(fichier.stem + "_reevalue.md")
sortie.write_text(synthese, encoding="utf-8")
print(synthese)
print(f"Écrit : {sortie}")
