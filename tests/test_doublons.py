"""Teste la détection des doublons et la recherche par autre titre (aucune requête réseau, aucun quota).

Prérequis : python data/init_db.py
Usage (depuis la racine du projet) : python -m tests.test_doublons
"""
import sys

sys.path.insert(0, "server")
import main as serveur  # noqa: E402


def titre_du_doublon(*titres):
    doublon = serveur._chercher_doublon(*titres)
    return doublon["titre"] if doublon else None


# Même livre sous son titre anglais (le défaut observé sur T009)
assert titre_du_doublon("And Then There Were None") == "Ils étaient dix"
assert titre_du_doublon("And Then There Were None (graphic novel)") == "Ils étaient dix"
assert titre_du_doublon("Black Water Lilies") == "Nymphéas noirs"
assert titre_du_doublon("Attack on Titan", "Shingeki no Kyojin") == "Shingeki no Kyojin"
# Œuvre très proche : signalée aussi
assert titre_du_doublon("Death Note: Taro Kagami") == "Death Note"
# Œuvres inconnues : pas de fausse alerte
assert titre_du_doublon("Murder on the Orient Express") is None
assert titre_du_doublon("Le Mystère de la Chambre Jaune") is None
assert titre_du_doublon("Dix") is None
print("OK  doublons : titres alternatifs reconnus, pas de fausse alerte")

# La recherche dans la liste accepte aussi l'autre titre (anglais)
assert serveur._trouver_dans_la_liste("And Then There Were None")["titre"] == "Ils étaient dix"
assert serveur._trouver_dans_la_liste("roger ackroyd")["titre"] == "Le Meurtre de Roger Ackroyd"
assert serveur._trouver_dans_la_liste("Le Crime de l'Orient-Express") is None
assert serveur._trouver_dans_la_liste("") is None
print("OK  recherche dans la liste : autre titre et titre abrégé acceptés")

print("\nTous les tests de doublons passent.")
