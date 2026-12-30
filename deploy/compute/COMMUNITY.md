# Workers bénévoles et classements

Toute machine avec Docker peut prêter son temps libre à BeMeshLink. Elle calcule des morceaux de la carte de couverture nationale et des modèles 3D de répéteurs, et ses points apparaissent dans un classement public. La première partie de ce guide s’adresse aux personnes qui prêtent une machine, la seconde à l’exploitant du site.

Le coordinateur et les tâches privées des machines de confiance sont décrits dans [README.md](README.md), la location d’une carte graphique dans [vastai/README.md](vastai/README.md).

## Installer un worker bénévole

```sh
curl -fsSL https://bemeshlink.app/worker-install | sh
```

Tant que le mode bénévole est ouvert, la machine s’inscrit seule et ne reçoit que des tâches publiques et des [modèles 3D](#les-modèles-3d-des-répéteurs) sans photo. Elle apparaît sur `/workers` sous un alias tiré au hasard. Il n’y a ni compte ni invitation.

- **Lire avant d’exécuter** : le site sert le script en texte brut sur `https://bemeshlink.app/worker-install`, lisible dans un navigateur.
- **Systèmes** : Linux x86-64 et ARM 64 bits, macOS avec Docker Desktop, Windows dans WSL. Docker Engine 28 ou plus récent est requis.
- **Docker absent** : sous Linux, `get.docker.com` l’installe (avec sudo). Un utilisateur hors du groupe `docker` passe par sudo.
- **Isolation** : le worker n’ouvre aucun port. Il tourne sans privilèges, avec une racine en lecture seule, dans un réseau interne à passerelle isolée ; un relais de sortie ne laisse passer que l’API des workers et l’hôte des objets.
- **Mettre à jour** : relancer la commande. Le jeton, donc l’alias et les points, est conservé.
- **Retirer** : `curl -fsSL https://bemeshlink.app/worker-install | sh -s -- --uninstall`.
- **Plusieurs machines** : `curl -fsSL https://bemeshlink.app/worker-install | sh -s -- --fleet machines.txt` installe par SSH, avec une ligne `utilisateur@hôte [auto|cpu|gpu]` par machine. Chacune s’inscrit seule.

### Ce que l’installateur règle seul

Le script lit ce que Docker peut utiliser (`docker info` : la machine sous Linux, la VM de Docker Desktop ailleurs) :

| Ressource | Réglage |
| --- | --- |
| CPU | tous les cœurs (`BEMESH_WORKER_CPUS` pour en garder), au poids CPU le plus bas (`--cpu-shares 2`, processus en `SCHED_IDLE`) : le worker ne prend que le temps libre ; un cœur est laissé au GPU s’il y en a un |
| RAM | 65 % au plus (`BEMESH_WORKER_MEMORY_MB`), un slot par cœur à raison de 320 Mio + 320 Mio par slot ; 700 Mio minimum |
| GPU | une carte NVIDIA que Docker sait passer au conteneur (NVIDIA Container Toolkit, ou Docker Desktop sous WSL) reçoit un second worker GPU, avec son propre jeton, 2 cœurs et 3 072 Mio (`BEMESH_WORKER_GPU_CPUS`, `BEMESH_WORKER_GPU_MEMORY_MB`) |
| Architecture | amd64 ou arm64 ; un système 32 bits est refusé avec la marche à suivre (NumPy n’y a pas de paquets) |

`BEMESH_WORKER_RESOURCE=cpu` ou `gpu` n’installe qu’un des deux workers. Un worker GPU garde 4 tuiles en cours qui se partagent la carte : l’une calcule pendant que les autres parlent au coordinateur.

### Raspberry Pi

Pi 3, 4, 5 ou Zero 2 W sous un système 64 bits (Raspberry Pi OS 64 bits, Ubuntu arm64) : la même commande suffit. L’image embarque NumPy, Numba et SciPy (paquets arm64), soit environ 30 cellules de la carte nationale (pas de 250 m) par seconde et par cœur rapide d’ordinateur portable, moins sur un Pi. Un Pi de 1 Go fait tourner un slot, un Pi de 4 ou 8 Go quatre. La première construction de l’image prend quelques minutes.

### Mises à jour

Les tuiles de la carte ne vont qu’aux workers construits à partir du même code de propagation que le coordinateur (empreinte du noyau). Quand le coordinateur change de noyau, le worker le signale. Une vérification horaire (minuteur systemd, sinon crontab ; `BEMESH_WORKER_UPDATES=0` pour s’en passer) relance alors l’installateur.

L’installateur reconstruit seulement la couche du code : les dépendances, dont les 1,9 Go de CuPy, sont dans des étapes à part de l’image et ne se téléchargent de nouveau que si elles changent. Le cache des blobs (`bemeshlink-worker-cache`) survit aux mises à jour.

## Les classements

Les deux classements se font **par défaut, avec retrait possible** : il n’y a pas d’inscription. Ils se lisent par semaine ou par mois, en temps UTC, et montrent 500 lignes au plus.

### Choisir un pseudo ou se retirer

Le formulaire de chaque page de classement remplace l’alias par un pseudo de 3 à 24 caractères, ou retire du classement (`{"withdraw": true}`). Les préfixes `worker-` et `wardriver-` sont réservés aux alias. Un worker retiré quitte aussi la page Workers, continue de calculer et revient en choisissant un pseudo. Révoquer un worker ou retirer une clé individuelle le sort du classement.

### Classement calcul

Chaque worker non révoqué y figure sous son alias aléatoire `worker-…`, de confiance ou non. Le classement (`/classement-calcul`) sépare CPU et GPU. Les points suivent le travail fourni, comme sur Folding@home, et comptent dans la semaine et le mois de validation.

| Travail validé | Points |
| --- | --- |
| Tuile de la carte de couverture | 1 par centaine de cellules, environ 15 par tuile |
| Modèle 3D d’un répéteur accepté par le site | 100 |
| Tâche privée d’une machine de confiance | 1 par tranche de 10 s de calcul |
| Tuile de contrôle (histogramme) | 1 |

### Classement wardriving

Le classement (`/classement-wardriving`) compte les mailles belges d’environ un kilomètre où une découverte directe `DISC` valide a été faite pendant la période, avec ou sans réponse. Une seule suffit par maille.

| La maille, pendant les 90 jours précédant la période | Points |
| --- | ---: |
| n’a pas été documentée | 3 |
| a été documentée un jour | 2 |
| a été documentée plusieurs jours | 1 |

Seuls les scores à partir de trois mailles sont affichés. Le classement publie le pseudo et les points. Le lien avec les relevés sous-jacents est une pseudonymisation. Les relevés restent soumis à la politique existante de conservation de l’ingestion.

**À qui vont les points.**

- **Clé individuelle** : les relevés sont crédités à la clé, sous un alias `wardriver-…` dérivé de l’empreinte de provenance, jamais du nom de la clé. Pour l’API native, le contributeur de la session doit correspondre à cette clé. La provenance est enregistrée pour toutes les découvertes directes acceptées. Au démarrage, l’API rattache aussi les découvertes antérieures de chaque clé individuelle (même règle d’attribution, opération idempotente).
- **Clé publique partagée** : elle n’identifie pas à elle seule un participant. Les relevés sont donc crédités à la radio déclarée (champ `contact`, préfixe de sa clé publique), sous un alias `wardriver-…` dérivé d’une empreinte secrète. Ce champ étant déclaratif, n’importe qui peut l’imiter, et ces scores ne peuvent pas être renommés.

## Les modèles 3D des répéteurs

Quand le propriétaire d’un répéteur le scanne, un worker cherche la forme du modèle 3D (`repeater-mesh-v1`). Il reçoit les silhouettes du répéteur, en noir et blanc, et la position des caméras autour de lui. Il ne reçoit aucune photo, ni la clé, le nom ou le lieu du répéteur. C’est le site qui vérifie la forme, la lisse et pose les couleurs.

- **Machine** : 1,5 Go de mémoire pour le worker et aucune carte graphique. L’installateur prête cette mémoire à partir de quatre cœurs et de 2,5 Go de mémoire vive : un Raspberry Pi 4 ou 5 de 4 Go convient, un Pi 3 ou un Pi de 2 Go n’en reçoit pas.
- **Durée** : moins d’une minute sur un cœur rapide, plusieurs sur un Raspberry Pi, et environ 200 Ko à télécharger.
- **File** : une machine en fait un à la fois, après la carte. Pendant ce calcul, une machine qui a juste cette mémoire met ses tuiles en attente.
- **Contrôle** : le site refait le calcul près de la surface, puis accorde 100 points si tout concorde, même quand les photos sont trop pauvres pour un bon modèle. Si une seule case diffère, un autre worker essaie.

Le détail du protocole est dans [README.md](README.md#modèles-3d-des-répéteurs).

## La carte nationale calculée par la communauté

Depuis la 2.49, les workers calculent pour de bon une partie de la carte de couverture nationale (`coverage-tile-v1`). C’était l’étape la plus lourde de l’analyse : 320 s sur 640 s en décembre 2026, avec la carte graphique du serveur maison qui portait alors le site.

### Le parcours d’une carte

1. **Le découpage.** L’analyse nationale coupe la carte en tuiles de lignes entières, d’environ 1 500 cellules. Il faut `BEMESH_COMPUTE_ENABLED=1`, `BEMESH_COMPUTE_COVERAGE=1` et assez de workers du même noyau vus dans les 10 dernières minutes ([seuil plus bas](#quand-la-carte-est-partagée)).
2. **Les entrées.** Elles sont publiées une fois dans le bucket, en blobs gzip adressés par SHA-256 : terrain, clutter (presque toujours déjà en cache chez les workers) et le modèle de la passe (modèle radio, répéteurs, forêt apprise, champ wardriving, ~270 Ko). Chaque tuile ne porte que ses lignes.
3. **Le calcul.** Les workers prennent les tuiles par le nord, le site par le sud. Une tuile porte une échéance : elle ne va qu’à un worker assez rapide pour la rendre avant la fin de la carte.
4. **La fin.** Quand plus rien n’attend, le site calcule aussi ce que les workers détiennent encore (d’abord les tuiles abandonnées, puis les plus récemment prises) : la carte n’est jamais plus tardive que sans communauté.
5. **Le bilan.** `report.json` → `coverage.grid.community` indique la part de la communauté (tuiles, cellules, workers, rejets, cellules contrôlées), ou la raison pour laquelle le site a calculé seul (`skipped`, `reason`).

Un incident (file, bucket, worker) ne bloque jamais la publication : l’analyse calcule seule ce qui manque.

### Quand la carte est partagée

Le partage a un coût : chaque tuile passe par la base du coordinateur, qui réutilise ses connexions et règle les verdicts par lots. La carte n’est donc partagée que si la capacité des workers actifs atteint `BEMESH_COMPUTE_MIN_SHARE` (0,3 par défaut) de la vitesse du site.

- **Capacité d’un worker** : son nombre de slots multiplié par la vitesse médiane de ses tuiles validées de la dernière heure. Avant sa première tuile, un slot GPU compte pour 1 000 cellules/s et un worker CPU pour rien, car les processeurs vont du Raspberry Pi au serveur.
- **Vitesse du site** : 3 600 cellules/s avec une carte graphique, 400 par processus sans elle. Sur un serveur de 8 cœurs sans carte graphique, comme le VPS de production, le seuil est donc d’environ 960 cellules/s. Il était d’environ 1 100 avec la carte graphique du serveur maison.
- **Sous le seuil** : le site calcule d’un bloc, et `coverage.grid.community.skipped` le signale.

Repères mesurés : une Droplet 4 vCPU fait environ 32 cellules/s, un cœur rapide d’ordinateur portable environ 32.

### Comment une tuile est vérifiée

Le site recalcule des cellules de chaque tuile reçue, à 0,005 près (le GPU calcule les profils de terrain en FP32). `/admin` montre l’état de chaque worker :

| État | Quand | Ce que le site recalcule |
| --- | --- | --- |
| nouveau | ses trois premières tuiles | toutes les cellules |
| suspect | deux rejets ou plus parmi ses 20 derniers contrôles, ou un écart de plus de 0,05 | toutes les cellules, jusqu’à dix contrôles complets sans faute d’affilée |
| fiable | sinon | 24 cellules tirées au hasard après réception |

- **Tuile fausse** : elle est mise en quarantaine, recalculée et compte une faute, visible dans `/admin`. Les fautes ne suspendent plus le worker : un GPU honnête dépasse parfois la tolérance de quelques ulps FP32. Suspendre reste une décision prise dans `/admin`.
- **Second avis** : une tuile validée sur dix est aussi calculée par un autre worker avant de rapporter ses points. En cas de désaccord, elle n’en rapporte pas.

La tâche `compute` de l’origine (toutes les 15 min) ne fait que l’entretien de la file (`python -m meshinsight.compute maintain` : baux expirés, oubli après deux jours des tuiles sans crédit). Les tuiles validées restent pour les classements.

## Ouvrir les pages publiques

Mettre d’abord le [coordinateur en service](README.md#mettre-le-coordinateur-en-service). Le classement calcul est actif dès qu’il l’est (`BEMESH_COMPUTE_ENABLED=1`). Les deux options suivantes sont désactivées par défaut et pilotent les autres pages, les liens du tableau de bord national et les réponses de l’API.

| Option | Page |
| --- | --- |
| `BEMESH_PUBLIC_WORKERS=1` | `/workers` |
| `BEMESH_WARDRIVE_RANKING=1` | `/classement-wardriving` |

1. **Créer les tables** : `python -m meshinsight.compute migrate-community`, après `migrate`. Pour le classement wardriving, ajouter `--wardrive-db /srv/brumesh/data/wardrive.db`. Utiliser le même DSN et la même variable `MESHINSIGHT_POSTGRES_ROOT` que l’origine.
2. **Donner un secret au classement wardriving** : définir `BEMESH_WARDRIVE_SCORE_SECRET` avec un secret distinct, généré par `secrets.token_urlsafe(32)`. Changer ce secret, ou une clé d’ingestion individuelle, change l’identifiant de classement correspondant.
3. **Informer** les détenteurs de clés individuelles que leurs découvertes sont classées sous pseudonyme. Ces clés se délivrent avec la configuration existante des clés nommées, indépendamment des clés du service MeshMapper.
4. **Activer les options**, recréer le conteneur de l’origine (un `docker restart` ne relit pas `runtime.env`) et ouvrir le mode bénévole dans `/admin`.

Le classement wardriving peut fonctionner sans ouvrir le mode bénévole.

La page Workers interroge le serveur toutes les 15 s. Les workers non révoqués vus depuis moins de 30 jours y figurent, sauf ceux qui se sont retirés. Les états sont calculés dans des tranches d’une minute puis publiés avec une tranche de retard. La page affiche la fin de la tranche visible et les totaux de tâches par catégorie et état.

### Garder la main

- **Fermer le mode bénévole** dans `/admin` refuse les nouvelles inscriptions et libère les baux en cours.
- **Mettre une file en pause**, suspendre ou révoquer un worker : aussi dans `/admin`.
- **Oublier les absents** : `compute.retention_days` dans la configuration (30 au moins, désactivé par défaut) efface la description, le pseudo et l’accès des workers qui ne se sont plus montrés depuis ce délai. Leurs tuiles validées restent comptées.
- **Retirer quelqu’un à sa demande** : une radio classée derrière la clé publique partagée n’a pas de secret à présenter. Lancer, avec les secrets de l’origine dans l’environnement :

  ```sh
  python -m meshinsight.compute ranking-hide wardriver-xxxxxxxx \
    --config /etc/brumesh/config.json --wardrive-db /srv/brumesh/data/wardrive.db
  ```

  `--show` annule. Un alias `worker-…` ou un pseudo se passe de `--wardrive-db`.

Les quotas et les limites de la file sont dans [README.md](README.md#baux-reprises-et-limites).

### Vérifier après l’ouverture

Sur une origine de répétition, vérifier :

- les URLs et les états décalés d’une minute ;
- l’absence de champs privés, avec et sans authentification ;
- le classement CPU/GPU ;
- le classement wardriving avec une clé nommée et une clé partagée ;
- le retrait dans les deux classements.

Examiner ensuite le résultat du tunnel depuis l’extérieur et vérifier les liens du tableau de bord après le rendu national. En cas de problème sur les tâches communautaires, fermer le mode bénévole depuis `/admin`.

### Revenir en arrière

Pour retirer les pages ou le classement wardriving, remettre les options correspondantes à `0` et recréer le conteneur de l’origine. Le rendu suivant retire leurs liens. Pour une purge, après export et décision : la migration communautaire a ajouté `bemesh_compute.profiles`, `wardrive.wardrive_score_samples` et l’index `wardrive.wardrive_score_discoveries`. Le reste du schéma de wardriving appartient à l’ingestion existante.

## Workers sur DigitalOcean

`sh deploy/compute/digitalocean-workers.sh 2`, avec seulement `DIGITALOCEAN_ACCESS_TOKEN` dans l’environnement, crée deux Droplets Ubuntu 24.04 (`s-1vcpu-1gb` en `ams3` par défaut, tag `bemeshlink-worker`). `BEMESH_DO_SIZE`, `BEMESH_DO_REGION`, `BEMESH_DO_PREFIX` et `BEMESH_DO_SSH_KEYS` changent la taille, la région, le nom et les clés SSH.

Au premier démarrage, chaque Droplet ferme les ports entrants sauf SSH, installe Docker puis le worker, qui s’inscrit seul. Pour en retirer un, le révoquer dans `/admin` puis détruire son Droplet.

À environ 32 cellules/s chacune pour 4 vCPU, ces machines n’atteignent pas seules le [seuil de partage](#quand-la-carte-est-partagée) de la carte. Pour cela, préférer une [carte graphique louée](vastai/README.md).
