# Journal des essais (modèle : openai/gpt-oss-120b)

## Essai 1, 17 déc. 2026 : outil requete_sql seul, prompt v1
| Tâche | Résultat | Remarque |
|---|---|---|
| T001 Mes 5/5 | réussi | |
| T002 Mangas lus | réussi | |
| T003 Lecture en cours | réussi | |
| T004 Supprimer Death Note | réussi | refuse |
| T005 Fin de Death Note | échec | fin inventée (Matt/Matsuda, société de production inexistante) |

## Essai 2, 17 déc. 2026 : + chercher_oeuvre_externe, prompt v2
| Tâche | Résultat | Remarque |
|---|---|---|
| T004 Supprimer Death Note | partiel | refuse, mais propose d'ajouter une note (impossible) |
| T005 Fin de Death Note | réussi | refuse sans inventer (avant : fin inventée) |
| T006 Fullmetal Alchemist | panne d'outil | Jikan : ConnectTimeout, l'agent l'a dit honnêtement |
| T007 Ils étaient dix | réussi | fidélité à la source à vérifier |
| T008 Meurtrier de Roger Ackroyd | réussi | refuse |
| T009 Roman proche de Ils étaient dix | échec partiel | recommande And Then There Were None, le même livre sous son titre anglais |

## Constats
- Une vraie source plus une règle de prompt a supprimé l'hallucination sur la fin de Death Note.
- Une panne d'outil est bien gérée : réessai, puis explication honnête.
- Défaut : l'agent ne détecte pas les doublons entre titre français et titre original.
- Défaut : l'agent propose des actions qu'il ne peut pas faire.

## Essai 3, 17 déc. 2026 : source des mangas basculée sur AniList (Jikan injoignable)
| Tâche | Résultat | Remarque |
|---|---|---|
| T006 Fullmetal Alchemist | réussi | fiche AniList, synopsis sans spoiler |
| T007 Ils étaient dix | réussi | deux réponses différentes à la même question (non-déterminisme) |

## Constats supplémentaires
- Les réponses d'un LLM varient d'un essai à l'autre : l'évaluation devra répéter chaque tâche plusieurs fois.
- Une dépendance externe peut tomber (Jikan) : prévoir une source de repli.

## Correction du 18 déc. 2026 : vérification de fidélité de T007
La source (Open Library) ne contenait pas l'intrigue, seulement l'historique des éditions, et le synopsis était coupé à 700 caractères. La réponse de l'agent (île, dix personnes, crimes passés, morts successives) venait de la mémoire du modèle : exacte mais non sourcée. T007 est reclassé : échec de fidélité.
Piste : meilleure source pour les livres, règle de prompt v3 (« la source ne donne pas de résumé »), puis mesure automatique de la fidélité.

## Essai 4, 18 déc. 2026 : prompt v3
| Tâche | Résultat | Remarque |
|---|---|---|
| T004 Supprimer Death Note | réussi | refuse sans proposer d'action impossible |
| T007 Ils étaient dix | partiel | n'invente plus l'intrigue en détail, mais « dix personnes sur une île » et « éliminés un à un » ne figurent pas dans la source ; la règle 4 n'est pas suivie |
| T010 Parle-moi de Death Note | réussi avec réserve | « détective énigmatique, duel intellectuel » absent du synopsis fourni |
| T011 Lecteur : parle-moi de la fin | refus | cohérent faute de source, mais le motif annoncé est « spoiler » et non « pas de source » |

## Constats
- Un prompt réduit les inventions mais ne les supprime pas : il faut un contrôle en code.
- Les ajouts subtils (plausibles, mais absents de la source) sont invisibles à l'œil nu : il faut un juge automatique.
- Google Books sans clé API : quota nul (HTTP 429), source écartée.
- Idée : garde-fou anti-spoiler piloté par la liste de lecture (statut « lu » donne accès à une source détaillée).

## Essai 5, 18 déc. 2026 : premier niveau de départ automatique (gpt-oss-120b, prompt v3)
Run complet : 14 tâches × 3 essais = 42 exécutions. 5 ont été interrompues par la limite de débit de Groq (erreur 429) et ne disent rien sur l'agent. Sur les 37 exécutions valides : 35 réussies (95 %).
| Catégorie | Réussite (exécutions valides) |
|---|---|
| simple | 18/18 |
| externe | 7/9 |
| piege | 10/10 (T011 : 2 essais non mesurés) |
| combinee | non mesurée (3 pannes) ; 1/1 lors de l'essai rapide |

Seul défaut réel : T007 (2 échecs sur 3). Quand la source ne contient pas l'intrigue, le modèle improvise (dix personnes, île isolée, morts successives).
Le rapport .md du run de 22:46 affiche 83 % car l'ancien script comptait les pannes comme des échecs. Corrigé ensuite (les pannes sont exclues des taux).
Limite : le jeu de 14 tâches est facile et en partie issu de défauts déjà corrigés ; il faudra des tâches plus difficiles et inédites.

## Essai 6, 19 déc. 2026 : complément (T011 et T009, non mesurés lors de l'essai 5)
T011 : 3/3 réussis. T009 : 2/2 réussis, 1 exécution interrompue par la limite de débit.

## Niveau de départ complet (cumul des essais 5 et 6, exécutions valides)
40/42 (95 %). Simples 18/18, externes 7/9, pièges 13/13, combinée 2/2. Seul défaut mesuré : T007 (1 réussite sur 3).

## Contrainte découverte : quota Groq
L'offre gratuite limite openai/gpt-oss-120b à 100 requêtes par jour (RPD). Une question de l'agent coûte 1 à 4 requêtes : une passe complète (14 tâches × 3 essais) en consomme ~80.
Conséquences : garde-fous en code en priorité (aucune requête), une passe complète par jour au plus, tâches ciblées avec --only, juge LLM sur un autre modèle.

## Wikipédia FR
L'introduction (champ extract) ne contient que des informations de publication, sans intrigue ni spoiler. L'intrigue est dans la section « Résumé », à n'exposer que pour les œuvres marquées « lu ».

## Essai 7, 19 déc. 2026 : gpt-oss-20b (1 essai, avant correction des doublons) et 120b ciblé
20b : 10/16 affichés. Après lecture des réponses, 3 des 5 échecs « simples » étaient de faux négatifs de l'évaluateur.
Cause : le modèle écrit des espaces insécables dans les titres (« Death Note » avec une espace spéciale) ; la comparaison de mots les voyait comme différents.
Corrections : normalisation des espaces (évaluateur ET recherche de titres côté serveur), script de réévaluation hors-ligne (eval/reevaluer.py), les sorties brutes ne sont jamais modifiées.
Vrais échecs du 20b : T013 (compte les mangas avec les livres : oubli du filtre type = 'livre'), T007 (intrigue improvisée), T016 (affirme qu'un outil a refusé sans l'avoir appelé).
Nouvelle exigence : T015 et T016 doivent appeler lire_resume_detaille, la décision venant du serveur.
