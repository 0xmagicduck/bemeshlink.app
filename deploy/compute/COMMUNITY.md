# Étape 2 — Workers et classements communautaires

Effectuer les vérifications du [pilote privé](README.md) avant l’ouverture. Les trois options suivantes sont désactivées par défaut et pilotent les pages, les liens du tableau de bord national et les réponses de l’API.

| Option | Page |
| --- | --- |
| `BEMESH_PUBLIC_WORKERS=1` | `/workers` |
| `BEMESH_COMPUTE_RANKING=1` | `/classement-calcul` |
| `BEMESH_WARDRIVE_RANKING=1` | `/classement-wardriving` |

Exécuter `python -m meshinsight.compute migrate-community` après la migration du pilote. Pour le classement wardriving, ajouter `--wardrive-db /srv/brumesh/data/wardrive.db` et définir `BEMESH_WARDRIVE_SCORE_SECRET` avec un secret distinct généré par `secrets.token_urlsafe(32)`. Utiliser le même DSN et la même variable `MESHINSIGHT_POSTGRES_ROOT` que l’origine. Le classement wardriving peut fonctionner sans ouvrir le pilote bénévole. Une rotation de la clé d’ingestion individuelle ou du secret de provenance change l’identifiant de classement correspondant.

La page Workers interroge le serveur toutes les 15 s. Les alias aléatoires sont activés par le propriétaire à l’invitation. Les états sont calculés dans des tranches d’une minute puis publiés avec une tranche de retard. La page affiche la fin de la tranche visible et les totaux de tâches par catégorie et état.

Le classement calcul sépare CPU et GPU. Une unité validée vaut un point dans la semaine UTC et le mois UTC de validation. Le worker choisit un pseudo et peut se retirer avec son jeton individuel. La réinscription repart à la date du nouveau consentement.

Pour le classement wardriving, seuls les relevés envoyés par l’ingestion BeMeshLink avec une clé individuelle BeMeshLink peuvent être crédités. Pour l’API native, le contributeur de la session doit correspondre à cette clé. Les clés publiques partagées n’identifient aucun participant. Un propriétaire peut délivrer des clés individuelles avec la configuration existante des clés nommées, indépendamment des clés du service MeshMapper. La provenance de classement est enregistrée pour les découvertes directes acceptées de participants ayant donné leur accord. Les observations antérieures au consentement fournissent le contexte de documentation, sans donner de points au participant.

Une seule découverte directe `DISC` valide suffit par maille belge d’environ un kilomètre et par période, avec ou sans réponse. Une maille vaut trois points si elle n’a pas été documentée pendant les 90 jours précédant la période, deux si elle a été documentée un jour et un point au-delà. Seuls les scores à partir de trois mailles sont affichés. Le classement publie le pseudo et les points. Le lien avec les relevés sous-jacents est une pseudonymisation. Le retrait enlève les scores de l’affichage et les relevés restent soumis à la politique existante de conservation de l’ingestion.

### Vérification et retour arrière

Vérifier sur une origine de répétition les URLs, les états décalés, l’absence de champs privés avec et sans authentification, le classement CPU/GPU, un test avec une clé nommée et une clé partagée, et le retrait dans les deux classements. Examiner le résultat du tunnel à partir de l’extérieur et vérifier les liens du tableau de bord après le rendu national. Fermer le mode bénévole depuis `/admin` en cas de problème sur les tâches communautaires.

Pour retirer les pages ou le scoring, remettre les options correspondantes à `0` et redémarrer l’origine. Le rendu suivant retire leurs liens. Après export et décision de purge, la migration communautaire a ajouté `bemesh_compute.profiles`, `wardrive.wardrive_score_samples` et l’index `wardrive.wardrive_score_discoveries`. Le reste du schéma de wardriving appartient à l’ingestion existante.

### Installer un worker bénévole

Une fois le mode bénévole ouvert dans `/admin`, une machine avec Docker rejoint avec une seule commande. Le script s'inscrit seul, sans invitation, et ne reçoit que des tâches publiques.

```sh
curl -fsSL https://raw.githubusercontent.com/0xmagicduck/bemeshlink.app/main/deploy/compute/install-worker.sh | sh
```

`sh install-worker.sh --fleet machines.txt` (une ligne `utilisateur@hôte` par machine) l'installe par SSH. `--uninstall` retire le worker. Fermer le mode bénévole dans `/admin` refuse les nouvelles inscriptions et libère les baux en cours.
