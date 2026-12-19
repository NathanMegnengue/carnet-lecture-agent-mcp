"""Garde-fous appliqués en code : aucun appel au modèle, aucune requête, donc aucun quota consommé."""
import json
import re

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

MAX_APPELS_OUTILS = 6  # appels d'outils autorisés par question

MESSAGE_LIMITE = (
    "Je n'ai pas réussi à répondre de façon fiable : j'ai dépassé la limite d'appels "
    "d'outils pour cette question. Reformule-la ou précise le titre."
)
MESSAGE_APPEL_INVALIDE = (
    "Je n'ai pas réussi à utiliser mes outils correctement pour cette question. "
    "Peux-tu la reformuler ?"
)
CONSIGNE_APPEL_REPETE = (
    "Appel déjà effectué avec les mêmes arguments pendant cette question : "
    "n'appelle plus cet outil. Réponds avec les informations déjà obtenues, "
    "ou explique que tu n'as pas pu les obtenir."
)
CONSIGNE_REFUS_DEFINITIF = (
    "Un refus d'accès a déjà été renvoyé par cet outil pendant cette question : "
    "ne réessaie pas, même avec un autre titre. Explique simplement le refus à l'utilisateur."
)
NOTE_SOURCE = "\n\nSource : Wikipédia (CC BY-SA 4.0)."


def tour_courant(messages):
    """Messages échangés depuis la dernière question de l'utilisateur."""
    for i in range(len(messages) - 1, -1, -1):
        if isinstance(messages[i], HumanMessage):
            return list(messages[i + 1:])
    return list(messages)


def appels_du_tour(messages):
    return [a for m in tour_courant(messages) if isinstance(m, AIMessage) for a in m.tool_calls]


def limite_atteinte(messages):
    return len(appels_du_tour(messages)) >= MAX_APPELS_OUTILS


def signature(appel):
    return (appel["name"], json.dumps(appel["args"], sort_keys=True, ensure_ascii=False))


def refus_deja_constate(nom_outil, messages):
    """Cet outil a-t-il déjà refusé l'accès pendant ce tour ?"""
    return any(
        isinstance(m, ToolMessage)
        and m.name == nom_outil
        and re.search(r'"acces"\s*:\s*"refuse"', str(m.content))
        for m in tour_courant(messages)
    )


def appel_outil_invalide(erreur):
    """Le fournisseur a-t-il rejeté un appel d'outil mal formé produit par le modèle ?"""
    texte = str(erreur).lower()
    return "tool call validation failed" in texte or "tool_use_failed" in texte or "failed_generation" in texte


def doit_citer_wikipedia(messages, reponse):
    """Si l'intrigue vient de Wikipédia (licence CC BY-SA), la source doit figurer dans la réponse."""
    utilisee = any(
        isinstance(m, ToolMessage)
        and m.name == "lire_resume_detaille"
        and re.search(r'"acces"\s*:\s*"autorise"', str(m.content))
        and re.search(r'"intrigue"\s*:\s*"', str(m.content))
        for m in tour_courant(messages)
    )
    return utilisee and "wikip" not in reponse.lower()
