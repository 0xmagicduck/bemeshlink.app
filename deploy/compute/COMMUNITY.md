# Étape 2 — Workers et classements communautaires

Effectuer les vérifications du [pilote privé](README.md) avant l’ouverture. Le classement calcul (`/classement-calcul`) est actif dès que le pilote l’est (`BEMESH_COMPUTE_ENABLED=1`). Les deux options suivantes sont désactivées par défaut et pilotent les autres pages, les liens du tableau de bord national et les réponses de l’API.

| Option | Page |
| --- | --- |
| `BEMESH_PUBLIC_WORKERS=1` | `/workers` |
| `BEMESH_WARDRIVE_RANKING=1` | `/classement-wardriving` |

Exécuter `python -m meshinsight.compute migrate-community` après la migration du pilote. Pour le classement wardriving, ajouter `--wardrive-db /srv/brumesh/data/wardrive.db` et définir `BEMESH_WARDRIVE_SCORE_SECRET` avec un secret distinct généré par `secrets.token_urlsafe(32)`. Utiliser le même DSN et la même variable `MESHINSIGHT_POSTGRES_ROOT` que l’origine. Le classement wardriving peut fonctionner sans ouvrir le pilote bénévole. Une rotation de la clé d’ingestion individuelle ou du secret de provenance change l’identifiant de classement correspondant.

La page Workers interroge le serveur toutes les 15 s. Les workers non révoqués vus depuis moins de 30 jours y figurent sous leur alias aléatoire, sauf ceux qui se sont retirés. Les états sont calculés dans des tranches d’une minute puis publiés avec une tranche de retard. La page affiche la fin de la tranche visible et les totaux de tâches par catégorie et état.

Les deux classements se font **par défaut, avec retrait possible** : il n’y a pas d’inscription. Chaque worker non révoqué figure au classement calcul sous son alias aléatoire `worker-…`, et chaque clé d’ingestion individuelle au classement wardriving sous un alias `wardriver-…` dérivé de l’empreinte de provenance (jamais du nom de la clé). Le formulaire de la page sert à remplacer cet alias par un pseudo ou à se retirer (`{"withdraw": true}`) ; un worker retiré quitte aussi la page Workers, continue de calculer et revient en choisissant un pseudo. Une radio classée derrière la clé publique partagée n’a pas de secret à présenter : à sa demande, le propriétaire lance `python -m meshinsight.compute ranking-hide wardriver-xxxxxxxx --config /etc/brumesh/config.json --wardrive-db /srv/brumesh/data/wardrive.db`, avec les secrets de l’origine dans l’environnement (`--show` annule ; un alias `worker-…` ou un pseudo se passe de `--wardrive-db`). Les préfixes `worker-` et `wardriver-` sont réservés. Révoquer un worker ou retirer une clé individuelle le sort du classement. Informer les détenteurs de clés individuelles que leurs découvertes sont classées sous pseudonyme.

Le classement calcul sépare CPU et GPU. Les points suivent le travail fourni, comme sur Folding@home : une tuile de la carte de couverture validée vaut un point par centaine de cellules (environ 15 par tuile), une tuile de contrôle (histogramme) un point, le modèle 3D d’un répéteur accepté par le site 100 points. Ils comptent dans la semaine UTC et le mois UTC de validation.

Pour le classement wardriving, les relevés envoyés avec une clé individuelle BeMeshLink sont crédités à cette clé. Ceux envoyés avec une clé publique partagée sont crédités à la radio déclarée dans le relevé (champ `contact`, préfixe de sa clé publique), sous un alias `wardriver-…` dérivé d’une empreinte secrète ; ce champ étant déclaratif, n’importe qui peut l’imiter, et ces scores ne peuvent pas être renommés. Pour l’API native, le contributeur de la session doit correspondre à cette clé. Une clé publique partagée n’identifie pas à elle seule un participant, d’où le recours à la radio. Un propriétaire peut délivrer des clés individuelles avec la configuration existante des clés nommées, indépendamment des clés du service MeshMapper. La provenance de classement est enregistrée pour toutes les découvertes directes acceptées d’une clé individuelle. Au démarrage, l’API rattache aussi les découvertes antérieures de chaque clé individuelle (même règle d’attribution, opération idempotente).

Une seule découverte directe `DISC` valide suffit par maille belge d’environ un kilomètre et par période, avec ou sans réponse. Une maille vaut trois points si elle n’a pas été documentée pendant les 90 jours précédant la période, deux si elle a été documentée un jour et un point au-delà. Seuls les scores à partir de trois mailles sont affichés. Le classement publie le pseudo et les points. Le lien avec les relevés sous-jacents est une pseudonymisation. Les relevés restent soumis à la politique existante de conservation de l’ingestion.

### Vérification et retour arrière

Vérifier sur une origine de répétition les URLs, les états décalés, l’absence de champs privés avec et sans authentification, le classement CPU/GPU, un test avec une clé nommée et une clé partagée, et le retrait dans les deux classements. Examiner le résultat du tunnel à partir de l’extérieur et vérifier les liens du tableau de bord après le rendu national. Fermer le mode bénévole depuis `/admin` en cas de problème sur les tâches communautaires.

Pour retirer les pages ou le scoring, remettre les options correspondantes à `0` et redémarrer l’origine. Le rendu suivant retire leurs liens. Après export et décision de purge, la migration communautaire a ajouté `bemesh_compute.profiles`, `wardrive.wardrive_score_samples` et l’index `wardrive.wardrive_score_discoveries`. Le reste du schéma de wardriving appartient à l’ingestion existante.

### Installer un worker bénévole

Il n'y a plus d'invitation : la route `/admin/invite` a disparu et l'inscription (`POST /api/compute/v1/enroll`, CPU ou GPU) est le seul moyen de rejoindre. Tant que le mode bénévole est ouvert dans `/admin`, une machine avec Docker rejoint seule avec une seule commande et ne reçoit que des tâches publiques. Chaque worker inscrit apparaît sur `/workers` sous son alias aléatoire. Le propriétaire garde la fermeture du mode bénévole, les pauses de file et la suspension ou la révocation de chaque worker. Le quota est de 6 000 prises par heure et par worker bénévole, la flotte tient 8 192 baux CPU et 2 048 GPU simultanés, et un worker au plus 32 slots. Un worker GPU garde 4 tuiles en cours qui se partagent la carte : l'une calcule pendant que les autres parlent au coordinateur.

```sh
curl -fsSL https://bemeshlink.app/worker-install | sh
```

Le site sert le script en texte brut sur `https://bemeshlink.app/worker-install` (lisible dans un navigateur avant exécution). Il fonctionne sous Linux x86-64 et ARM 64 bits, sous macOS avec Docker Desktop et sous Windows dans WSL. Sous Linux, un Docker absent est installé par `get.docker.com` (avec sudo) ; un utilisateur hors du groupe `docker` passe par sudo. `curl -fsSL https://bemeshlink.app/worker-install | sh -s -- --fleet machines.txt` (une ligne `utilisateur@hôte [auto|cpu|gpu]` par machine, chacune s'inscrit seule) l'installe par SSH. Relancer la commande met le worker à jour en gardant son jeton ; `sh -s -- --uninstall` le retire. Docker Engine 28 ou plus récent est requis : le script n'utilise pas Compose et reproduit l'isolation de `compose.yaml` (réseau interne à passerelle isolée, relais de sortie, racine en lecture seule, contrôle de santé). Fermer le mode bénévole dans `/admin` refuse les nouvelles inscriptions et libère les baux en cours.

**Réglage automatique de la machine.** Le script lit ce que Docker peut utiliser (`docker info` : la machine sous Linux, la VM de Docker Desktop ailleurs) :

| Ressource | Réglage |
| --- | --- |
| CPU | tous les cœurs (`BEMESH_WORKER_CPUS` pour en garder), au poids CPU le plus bas (`--cpu-shares 2`, processus en `SCHED_IDLE`) : le worker ne prend que le temps libre ; un cœur est laissé au GPU s'il y en a un |
| RAM | 65 % au plus (`BEMESH_WORKER_MEMORY_MB`), un slot par cœur à raison de 320 Mio + 320 Mio par slot ; 700 Mio minimum |
| GPU | une carte NVIDIA que Docker sait passer au conteneur (NVIDIA Container Toolkit, ou Docker Desktop sous WSL) reçoit un second worker GPU, avec son propre jeton |
| Architecture | amd64 ou arm64 ; un système 32 bits est refusé avec la marche à suivre (NumPy n'y a pas de paquets) |

**Raspberry Pi.** Pi 3, 4, 5 ou Zero 2 W sous un système 64 bits (Raspberry Pi OS 64 bits, Ubuntu arm64) : la même commande suffit. L'image embarque NumPy, Numba et SciPy (paquets arm64), soit environ 30 cellules de la carte nationale (pas de 250 m) par seconde et par cœur rapide d'ordinateur portable, moins sur un Pi. Un Pi de 1 Go fait tourner un slot, un Pi de 4 ou 8 Go quatre. La première construction de l'image prend quelques minutes.

**Mises à jour.** Les tuiles de la carte ne vont qu'aux workers construits à partir du même code de propagation que le coordinateur (empreinte du noyau). Quand le coordinateur change de noyau, le worker le signale, et une vérification horaire (minuteur systemd, sinon crontab ; `BEMESH_WORKER_UPDATES=0` pour s'en passer) relance l'installateur, qui reconstruit seulement la couche du code : les dépendances, dont les 1,9 Go de CuPy, sont dans des étapes à part de l'image et ne se téléchargent de nouveau que si elles changent. Le cache des blobs (`bemeshlink-worker-cache`) survit aux mises à jour.

### Les modèles 3D des répéteurs

Quand le propriétaire d'un répéteur le scanne, un worker cherche la forme du modèle 3D (`repeater-mesh-v1`). Il reçoit les silhouettes du répéteur, en noir et blanc, et la position des caméras autour de lui. Il ne reçoit aucune photo, ni la clé, le nom ou le lieu du répéteur. C'est le site qui vérifie la forme, la lisse et pose les couleurs.

Il faut 1,5 Go de mémoire pour le worker et aucune carte graphique. L'installateur prête cette mémoire à partir de quatre cœurs et de 2,5 Go de mémoire vive : un Raspberry Pi 4 ou 5 de 4 Go convient, un Pi 3 ou un Pi de 2 Go n'en reçoit pas. Le calcul demande moins d'une minute sur un cœur rapide, plusieurs sur un Raspberry Pi, et environ 200 Ko à télécharger. Une machine en fait un à la fois, après la carte. Pendant ce calcul, une machine qui a juste cette mémoire met ses tuiles en attente. Le site refait le calcul près de la surface, puis accorde 100 points si tout concorde, même quand les photos sont trop pauvres pour un bon modèle. Si une seule case diffère, un autre worker essaie. Voir [README.md](README.md), « Modèles 3D des répéteurs ».

### Workers sur DigitalOcean

`sh deploy/compute/digitalocean-workers.sh 2`, avec seulement `DIGITALOCEAN_ACCESS_TOKEN` dans l'environnement, crée deux Droplets Ubuntu 24.04 (`s-1vcpu-1gb` en `ams3` par défaut, tag `bemeshlink-worker`). Au premier démarrage, chaque Droplet ferme les ports entrants sauf SSH, installe Docker puis le worker, qui s'inscrit seul. Pour en retirer un, le révoquer dans `/admin` puis détruire son Droplet.

### La carte nationale calculée par la communauté

Depuis la 2.49, les workers calculent pour de bon une partie de la carte de couverture nationale, l'étape la plus lourde de l'analyse (320 s sur 640 s au GPU de la maison) : `python -m meshinsight.compute cycle` (histogrammes que le coordinateur recalculait lui-même) n'est plus lancé en production et reste disponible comme contrôle manuel.

1. Avec `BEMESH_COMPUTE_ENABLED=1` et `BEMESH_COMPUTE_COVERAGE=1`, et au moins un worker du même noyau vu dans les 10 dernières minutes, l'analyse nationale découpe la carte en tuiles de lignes entières (~1 500 cellules, `coverage-tile-v1`) au lieu de la calculer d'un bloc. Le partage a un coût pour l'analyse : chaque tuile passe par la base du coordinateur, qui réutilise ses connexions et règle les verdicts par lots. La carte n'est partagée que si la capacité des workers actifs atteint `BEMESH_COMPUTE_MIN_SHARE` (0,3 par défaut) de celle du site, soit environ 1 100 cellules/s face au GPU de la maison (3 600 cellules/s). Cette capacité est le nombre de slots de chaque worker multiplié par la vitesse médiane de ses tuiles validées de la dernière heure (10 cellules/s par slot CPU et 1 000 par slot GPU avant sa première tuile). En dessous, le site calcule seul, d'un bloc, et `coverage.grid.community.skipped` le signale. Repères mesurés : une Droplet 4 vCPU fait environ 32 cellules/s, un cœur rapide d'ordinateur portable environ 32.
2. Les entrées sont publiées une fois dans le Space, en blobs gzip adressés par SHA-256 : terrain, clutter (presque toujours déjà en cache chez les workers) et le modèle de la passe (modèle radio, répéteurs, forêt apprise, champ wardriving, ~270 Ko). Chaque tuile ne porte que ses lignes.
3. Les workers prennent les tuiles par le nord, le GPU de la maison par le sud. Quand plus rien n'attend, le coordinateur calcule aussi ce que les workers détiennent encore (d'abord les tuiles abandonnées, puis les plus récemment prises) : la carte n'est jamais plus tardive que sans communauté.
4. Une tuile reçue est vérifiée par le coordinateur sur 24 cellules tirées au hasard après réception (toutes les cellules des trois premières tuiles d'un worker), à 0,005 près (le GPU calcule les profils de terrain en FP32). Une tuile fausse est mise en quarantaine, recalculée et compte une faute, visible dans `/admin`. Les fautes ne suspendent plus le worker : un GPU honnête dépasse parfois la tolérance de quelques ulps FP32. Suspendre reste une décision prise dans `/admin`.
5. Un incident (base, Space, worker) ne bloque jamais la publication : l'analyse calcule seule ce qui manque. `report.json` → `coverage.grid.community` indique la part de la communauté (tuiles, cellules, workers, rejets).

La tâche `compute` du serveur maison (toutes les 15 min) ne fait plus que l'entretien de la file (`python -m meshinsight.compute maintain` : baux expirés, oubli après deux jours des tuiles sans crédit). Les tuiles validées restent pour les classements.
