# Étape 2 — Workers et classements communautaires

Effectuer les vérifications du [pilote privé](README.md) avant l’ouverture. Le classement calcul (`/classement-calcul`) est actif dès que le pilote l’est (`BEMESH_COMPUTE_ENABLED=1`). Les deux options suivantes sont désactivées par défaut et pilotent les autres pages, les liens du tableau de bord national et les réponses de l’API.

| Option | Page |
| --- | --- |
| `BEMESH_PUBLIC_WORKERS=1` | `/workers` |
| `BEMESH_WARDRIVE_RANKING=1` | `/classement-wardriving` |

Exécuter `python -m meshinsight.compute migrate-community` après la migration du pilote. Pour le classement wardriving, ajouter `--wardrive-db /srv/brumesh/data/wardrive.db` et définir `BEMESH_WARDRIVE_SCORE_SECRET` avec un secret distinct généré par `secrets.token_urlsafe(32)`. Utiliser le même DSN et la même variable `MESHINSIGHT_POSTGRES_ROOT` que l’origine. Le classement wardriving peut fonctionner sans ouvrir le pilote bénévole. Une rotation de la clé d’ingestion individuelle ou du secret de provenance change l’identifiant de classement correspondant.

La page Workers interroge le serveur toutes les 15 s. Tous les workers non révoqués y figurent sous leur alias aléatoire. Les états sont calculés dans des tranches d’une minute puis publiés avec une tranche de retard. La page affiche la fin de la tranche visible et les totaux de tâches par catégorie et état.

Les deux classements sont **obligatoires** : il n’y a ni inscription ni retrait. Chaque worker non révoqué figure au classement calcul sous son alias aléatoire `worker-…`, et chaque clé d’ingestion individuelle au classement wardriving sous un alias `wardriver-…` dérivé de l’empreinte de provenance (jamais du nom de la clé). Le formulaire de la page sert seulement à remplacer cet alias par un pseudo ; les préfixes `worker-` et `wardriver-` sont réservés. Révoquer un worker ou retirer une clé individuelle le sort du classement. Informer les détenteurs de clés individuelles que leurs découvertes sont classées sous pseudonyme.

Le classement calcul sépare CPU et GPU. Une unité validée vaut un point dans la semaine UTC et le mois UTC de validation.

Pour le classement wardriving, les relevés envoyés avec une clé individuelle BeMeshLink sont crédités à cette clé. Ceux envoyés avec une clé publique partagée sont crédités à la radio déclarée dans le relevé (champ `contact`, préfixe de sa clé publique), sous un alias `wardriver-…` dérivé d’une empreinte secrète ; ce champ étant déclaratif, n’importe qui peut l’imiter, et ces scores ne peuvent pas être renommés. Pour l’API native, le contributeur de la session doit correspondre à cette clé. Une clé publique partagée n’identifie pas à elle seule un participant, d’où le recours à la radio. Un propriétaire peut délivrer des clés individuelles avec la configuration existante des clés nommées, indépendamment des clés du service MeshMapper. La provenance de classement est enregistrée pour toutes les découvertes directes acceptées d’une clé individuelle. Au démarrage, l’API rattache aussi les découvertes antérieures de chaque clé individuelle (même règle d’attribution, opération idempotente).

Une seule découverte directe `DISC` valide suffit par maille belge d’environ un kilomètre et par période, avec ou sans réponse. Une maille vaut trois points si elle n’a pas été documentée pendant les 90 jours précédant la période, deux si elle a été documentée un jour et un point au-delà. Seuls les scores à partir de trois mailles sont affichés. Le classement publie le pseudo et les points. Le lien avec les relevés sous-jacents est une pseudonymisation. Les relevés restent soumis à la politique existante de conservation de l’ingestion.

### Vérification et retour arrière

Vérifier sur une origine de répétition les URLs, les états décalés, l’absence de champs privés avec et sans authentification, le classement CPU/GPU, un test avec une clé nommée et une clé partagée, et le retrait dans les deux classements. Examiner le résultat du tunnel à partir de l’extérieur et vérifier les liens du tableau de bord après le rendu national. Fermer le mode bénévole depuis `/admin` en cas de problème sur les tâches communautaires.

Pour retirer les pages ou le scoring, remettre les options correspondantes à `0` et redémarrer l’origine. Le rendu suivant retire leurs liens. Après export et décision de purge, la migration communautaire a ajouté `bemesh_compute.profiles`, `wardrive.wardrive_score_samples` et l’index `wardrive.wardrive_score_discoveries`. Le reste du schéma de wardriving appartient à l’ingestion existante.

### Installer un worker bénévole

Il n'y a plus d'invitation : la route `/admin/invite` a disparu et l'inscription (`POST /api/compute/v1/enroll`, CPU ou GPU) est le seul moyen de rejoindre. Tant que le mode bénévole est ouvert dans `/admin`, une machine avec Docker rejoint seule avec une seule commande et ne reçoit que des tâches publiques. Chaque worker inscrit apparaît sur `/workers` sous son alias aléatoire. Le propriétaire garde la fermeture du mode bénévole, les pauses de file et la suspension ou la révocation de chaque worker. Le quota est de 600 prises par heure et par worker bénévole.

```sh
curl -fsSL https://bemeshlink.app/worker-install | sh
```

Le site sert le script en texte brut sur `https://bemeshlink.app/worker-install` (lisible dans un navigateur avant exécution). Il fonctionne sous Linux (x86 et ARM, Raspberry Pi compris), sous macOS avec Docker Desktop et sous Windows dans WSL. Sous Linux, un Docker absent est installé par `get.docker.com` (avec sudo) ; un utilisateur hors du groupe `docker` passe par sudo. `curl -fsSL https://bemeshlink.app/worker-install | sh -s -- --fleet machines.txt` (une ligne `utilisateur@hôte [cpu|gpu]` par machine, chacune s'inscrit seule) l'installe par SSH. Relancer la commande met le worker à jour en gardant son jeton ; `sh -s -- --uninstall` le retire. Docker Engine 28 ou plus récent est requis : le script n'utilise pas Compose et reproduit l'isolation de `compose.yaml` (réseau interne à passerelle isolée, relais de sortie, racine en lecture seule, au plus 2 CPU et 512 Mio, contrôle de santé). Fermer le mode bénévole dans `/admin` refuse les nouvelles inscriptions et libère les baux en cours.

### Workers sur DigitalOcean

`sh deploy/compute/digitalocean-workers.sh 2`, avec seulement `DIGITALOCEAN_ACCESS_TOKEN` dans l'environnement, crée deux Droplets Ubuntu 24.04 (`s-1vcpu-1gb` en `ams3` par défaut, tag `bemeshlink-worker`). Au premier démarrage, chaque Droplet ferme les ports entrants sauf SSH, installe Docker puis le worker, qui s'inscrit seul. Pour en retirer un, le révoquer dans `/admin` puis détruire son Droplet.

### Alimentation de la file

Avec `BEMESH_COMPUTE_ENABLED=1`, le serveur maison lance `python -m meshinsight.compute cycle` toutes les 15 min : la grille nationale publiée est découpée en tuiles publiques, les workers les calculent, puis le coordinateur vérifie la parité avec son propre calcul. Les tuiles encore en attente d'une grille remplacée depuis plus d'une heure sont retirées. Le résultat (`verified`, `incomplete` ou `rejected`) apparaît dans le journal du runtime ; seul `rejected` signale un problème d'intégrité.
