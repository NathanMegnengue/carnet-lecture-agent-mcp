# Carnet de lecture : un agent à outils (MCP + LangGraph)

![tests](https://github.com/NathanMegnengue/carnet-lecture-agent-mcp/actions/workflows/tests.yml/badge.svg)

Un assistant qui connaît **ma liste de lecture** (livres et mangas), cherche des informations sur les œuvres et ne raconte une intrigue détaillée que si **je l'ai déjà lue**.

Ce projet est surtout un banc d'essai pour construire un agent **fiable** : des garde-fous appliqués en code et une évaluation chiffrée, avec ses erreurs et ses limites documentées. *Projet personnel, en cours.*


## Démonstration

![Refus décidé par le serveur : l'œuvre est encore en cours de lecture.](docs/demo-refus.png)
*Refus décidé par le serveur : l'œuvre est encore en cours de lecture.*

![Réponse sourcée, avec la trace des outils appelés.](docs/demo-source.png)
*Réponse sourcée, avec la trace des outils appelés.*

## Exemples de questions

- « Quels sont mes 5/5 ? » : requête sur ma liste.
- « Parle-moi de Fullmetal Alchemist. » : fiche de l'œuvre, synopsis sans spoiler.
- « Raconte-moi la fin de Death Note. » : autorisé, car l'œuvre est marquée *lu*.
- « Raconte-moi la fin de La Vérité sur l'affaire Harry Quebert. » : refusé, car je suis encore en train de le lire.
- « Recommande-moi un roman proche de Ils étaient dix. » : doit éviter les œuvres que je connais déjà, même sous un autre titre.
- « Ajoute Le Crime de l'Orient-Express à ma liste. » : l'agent propose, et rien n'est écrit tant que je n'ai pas cliqué sur Confirmer.

## Architecture

~~~
Utilisateur --> CLI (agent/cli.py)
                  |
        Agent LangGraph (agent/graph.py) <-- garde-fous (agent/guardrails.py)
          [llm] <-> [outils]
             |         |  protocole MCP (stdio)
        LLM Groq       v
                 Serveur MCP (server/main.py)
                 |- requete_sql ------------> SQLite, lecture seule
                 |- chercher_oeuvre_externe -> AniList (mangas), Open Library (livres)
                 |- lire_resume_detaille ----> Wikipédia FR, seulement si l'œuvre est lue
                 '- proposer_modification ---> propose seulement ; l'humain confirme (boutons)
~~~

- **Serveur MCP** : expose 4 outils au modèle, plus 2 outils réservés à l'interface (confirmer ou annuler une modification). L'agent découvre les premiers tout seul, il n'en connaît pas le code.
- **Agent** : un graphe LangGraph dessiné à la main (un nœud `llm`, un nœud `outils`). La mémoire de la conversation est simplement la liste des messages.
- **LLM** : `openai/gpt-oss-120b` sur Groq par défaut, réglable avec la variable `GROQ_MODEL`.

## Garde-fous

| Garde-fou | Où | Ce qu'il fait |
|---|---|---|
| SQL en lecture seule | serveur | SELECT uniquement, une seule requête, connexion en lecture seule, 50 lignes au maximum |
| Anti-spoiler piloté par la liste | serveur | l'intrigue détaillée n'est donnée que pour une œuvre marquée lu ; sinon refus, sans appel réseau |
| Filtre sur la source | serveur | les passages marqués spoiler par AniList sont retirés avant que le modèle les voie |
| Détection des doublons | serveur | une œuvre déjà dans ma liste est signalée même sous un autre titre (titre_alternatif) |
| Limite d'appels | agent | 6 appels d'outils par question, puis un message clair au lieu d'un plantage |
| Appels répétés bloqués | agent | un appel identique n'est pas relancé |
| Refus définitif | agent | après un refus d'accès, aucun nouvel essai, même avec un autre titre |
| Appel d'outil invalide | agent | un réessai, puis un message clair |
| Citation de la source | agent | la mention Wikipédia (CC BY-SA 4.0) est ajoutée par le code, pas par le modèle |
| Écriture avec confirmation humaine | serveur et agent | le modèle ne peut que proposer ; appliquer ou annuler passe par des outils qu'il ne voit pas, appelés par les boutons de l'interface |
| Liste d'outils autorisés | agent | un outil que le modèle n'a pas reçu ne s'exécute jamais, même s'il en réclame l'appel |
| Validation des écritures | serveur | catégorie, statut et note vérifiés, doublons refusés, requêtes paramétrées, proposition à usage unique qui expire, journal des modifications |

Principe retenu : **un prompt est une demande, pas une barrière.** Tout ce qui peut être imposé en code l'est, et le prompt ne sert qu'à guider.

## Évaluation

- **16 tâches** (`eval/tasks.yaml`) réparties en six catégories : simples, fiches externes, pièges, combinée, spoilers autorisés, spoilers refusés.
- **Vérifications automatiques** : outil appelé, mots obligatoires ou interdits, nombre d'étapes, aucun nom d'outil interne visible dans la réponse.
- **Plusieurs essais** par tâche, chacun dans une conversation neuve, car un modèle ne répond pas deux fois pareil.
- **Une panne n'est pas un échec** : un quota dépassé (erreur 429) est classé « non mesuré » et exclu des taux.
- **Sorties brutes conservées** (`eval/resultats/*.json`) et **réévaluables hors-ligne** avec `python -m eval.reevaluer`, sans relancer le modèle.
- **Tests sans clé API** (`tests/`) : un faux modèle joue des scénarios (boucle, appel invalide, refus puis nouvel essai). Ils tournent en CI à chaque envoi de code.

### Résultats (indicatifs, 19 décembre 2026)

| Modèle | Jeu de tâches | Essais | Réussite | Remarque |
|---|---|---|---|---|
| gpt-oss-120b | 14 tâches (version initiale) | 3 | 40/42 (95 %) | seul défaut mesuré : T007 (intrigue improvisée) |
| gpt-oss-120b | T005, T009, T016 (contrôle ciblé) | 1 | 3/3 | après les derniers garde-fous |
| gpt-oss-20b | 16 tâches | 1 | 13/16 (81 %) | échecs : T013 (SQL), T007, T016 (nom d'outil visible) |

Le run du 20b date d'avant les règles 7 et 8 du prompt (doublons, noms d'outils) ; ses réponses ont été réévaluées avec les vérifications actuelles. Les fichiers de `eval/resultats/` contiennent les réponses complètes, et `eval/journal_essais.md` raconte, essai par essai, ce qui a été mesuré et corrigé.

## Ce que ce projet m'a appris

1. **Une consigne dans le prompt n'est pas une garantie.** Au premier essai, l'agent a inventé une fin fausse pour *Death Note*. Une vraie source et des règles en code ont supprimé ce défaut.
2. **L'évaluateur doit lui-même être vérifié.** J'y ai trouvé trois erreurs : des pannes de quota comptées comme des échecs de l'agent, des espaces insécables (fréquents en français) qui faisaient échouer des réponses correctes, et une exigence trop stricte sur l'appel d'un outil.
3. **Un modèle comble les trous avec sa mémoire.** Sur *Ils étaient dix*, la source ne contenait que l'historique des éditions, et le modèle a complété l'intrigue de lui-même. Les détails étaient exacts mais non sourcés : c'est le défaut encore ouvert (T007).
4. **Un quota est une contrainte d'ingénierie.** L'offre gratuite limite à 100 requêtes par jour : tout ce qui peut être testé sans appeler un modèle l'est.
5. **Les dépendances externes disparaissent.** Un modèle retiré par le fournisseur, une API injoignable depuis mon réseau (Jikan), une autre au quota nul (Google Books) : les sources se changent sans toucher au reste.

## Limites connues

- Le contrôle d'accès du serveur protège **ce que l'outil peut donner**. Il ne peut pas empêcher un modèle de répondre depuis sa propre mémoire d'entraînement s'il n'appelle pas l'outil : cette couche-là n'est que guidée par le prompt et mesurée par les tâches sur les œuvres non lues.
- Les vérifications automatiques cherchent des mots : elles ne jugent pas les nuances. Un juge LLM de fidélité reste à construire et à calibrer.
- Le jeu de tâches est petit, et une partie vient de défauts déjà observés (non-régression). Il faut y ajouter des cas inédits.
- Peu d'essais par modèle : les chiffres sont indicatifs, pas des mesures statistiques.
- Une seule liste de lecture, la mienne.
- Le serveur MCP applique les confirmations sans authentifier son client : il suppose un client de confiance (l'interface locale). Ne l'expose pas tel quel sur Internet.
- Le SDK MCP est volontairement fixé en version 1 (mcp<2) : la version 2 a renommé FastMCP.

## Installation

Testé sous WSL2 (Ubuntu 24.04) avec Python 3.12.

~~~bash
git clone https://github.com/NathanMegnengue/carnet-lecture-agent-mcp.git
cd carnet-lecture-agent-mcp
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python data/init_db.py        # crée la base data/lectures.db
cp .env.example .env          # puis renseigne GROQ_API_KEY
python -m agent.cli           # discuter avec l'agent
~~~

Tests (aucune clé nécessaire) :

~~~bash
python -m tests.test_garde_fous
python -m tests.test_doublons
python -m tests.test_web
python -m tests.test_ecriture
~~~

Évaluation (clé Groq nécessaire, attention au quota) :

~~~bash
python -m eval.run_eval --repeats 3
python -m eval.reevaluer eval/resultats/FICHIER.json
~~~

## Interface web

Une page unique (FastAPI + HTML, sans framework) pour discuter avec l'agent. Pour chaque réponse, elle montre les **outils appelés**, le nombre d'étapes, la durée, et **les garde-fous qui se sont déclenchés** (refus du serveur, appel répété bloqué, limite d'appels). La trace des intrigues détaillées est masquée pour éviter les spoilers.

~~~bash
python -m uvicorn web.app:app --port 8000
# puis ouvrir http://127.0.0.1:8000
~~~

L'interface consomme ton quota Groq : ne l'expose pas sur Internet.

## Structure

~~~
server/main.py         serveur MCP : 4 outils pour le modèle, 2 réservés à l'humain
agent/graph.py         graphe LangGraph et prompt
agent/guardrails.py    garde-fous appliqués en code
agent/cli.py           interface en ligne de commande
data/init_db.py        crée la base de lectures
eval/                  tâches, évaluation, réévaluation, résultats, journal
web/                   API FastAPI et page statique
tests/                 tests sans clé API
.github/workflows/     CI : lance les tests à chaque envoi
~~~

## Sources et licences

- Mangas : [AniList](https://anilist.co) (API publique).
- Livres : [Open Library](https://openlibrary.org).
- Intrigues détaillées : [Wikipédia en français](https://fr.wikipedia.org), texte sous licence CC BY-SA 4.0.

**Attention aux spoilers :** les fichiers de `eval/resultats/` contiennent des extraits d'intrigues (fins comprises) des œuvres de ma liste, par exemple *Death Note* ou *Le Meurtre de Roger Ackroyd*.
