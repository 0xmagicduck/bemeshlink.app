# Pilote de calcul BeMeshLink

## Étape 1 — Admin privé et deux workers de confiance

Le serveur maison conserve la collecte, l’analyse, l’entraînement, le calcul de la couverture, l’assemblage et la publication nationale. Le pilote distribue le contrôle d’intégrité d’une grille nationale par histogrammes de tuiles. Le coordinateur recalcule chaque histogramme et vérifie l’agrégat contre le même instantané. Le contrôle se fait après la publication du rapport local et son échec laisse ce rapport disponible.

Procrastinate fournit les files, les verrous, la concurrence et les signaux de vie. Sa reprise des tâches abandonnées demande une tâche périodique, et son worker standard passe par PostgreSQL. Une passerelle resterait nécessaire pour les jetons, les baux par tentative et la vérification des résultats. Le pilote réutilise le connecteur PostgreSQL et une transaction à verrou consultatif avec un schéma indépendant. SQLite sert aux répétitions mono-hôte. Les transactions de réservation et de validation sont courtes, et les transferts HTTP ont lieu hors transaction. [Documentation Procrastinate sur les reprises](https://github.com/procrastinate-org/procrastinate/blob/main/docs/howto/production/retry_stalled_jobs.md)

### Préparer le coordinateur maison

- Utiliser la base PostgreSQL locale de l’origine (`MESHINSIGHT_POSTGRES_DSN`, `127.0.0.1`, `sslmode=disable`). Les workers ne reçoivent aucun DSN. Employer un bucket **privé dédié** avec une clé limitée à ce Space, puis renseigner les variables de [coordinator.env.example](coordinator.env.example) dans le `runtime.env` de l’origine.
- Créer le schéma avec `python -m meshinsight.compute migrate` dans l’image de l’origine. Pour le faire avant activation, lancer l’image ponctuellement avec le même `runtime.env` et le réseau de l’hôte. L’option `BEMESH_COMPUTE_SQLITE` accepte un fichier sur une partition persistante pour une répétition locale.
- Générer le secret propriétaire avec `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`. Activer `BEMESH_COMPUTE_ENABLED=1` et indiquer le domaine dédié dans `BEMESH_COMPUTE_WORKER_HOST`. Le serveur refuse le démarrage du pilote si son API écoute hors boucle locale.
- Ajouter le domaine dédié au tunnel Cloudflare de l’origine et le faire pointer sur `http://127.0.0.1:8780`, avec le nom public conservé dans `Host`. Caddy ne sert que `/api/compute/v1/*` sur ce domaine. Sur le domaine du site, `/admin` demande le login HTTP Basic `owner` et le secret configuré. Si le propriétaire utilise Cloudflare Access, limiter aussi `/admin` et `/admin/*` à son identité. Vérifier la redirection HTTP vers HTTPS et le contournement du cache sur les routes privées.
- Depuis la 2.47, il n’y a plus d’invitation : ouvrir le mode bénévole dans `/admin`, puis installer les workers avec `curl -fsSL https://bemeshlink.app/worker-install | sh`, qui s’inscrit seul (voir [COMMUNITY.md](COMMUNITY.md)). Le mode bénévole s’ouvre et se ferme uniquement par action du propriétaire.

### Exécuter le worker local et le worker VPS

Sur les deux machines, utiliser le même tag ou digest de l’image, avec Docker Engine 28 ou plus récent et Compose. [Notes de version Docker Engine 28](https://docs.docker.com/engine/release-notes/28/) Construire depuis le dépôt à la racine, ou transférer l’image déjà construite au VPS existant. Aucun provisionnement n’est automatisé.

```sh
docker build --target cpu -f deploy/compute/Dockerfile -t bemeshlink-worker:pilot .
export BEMESH_WORKER_ORIGIN=https://workers.bemeshlink.app
export BEMESH_WORKER_SPACE_HOST=s3.bemeshlink.app
export BEMESH_WORKER_TOKEN_FILE=/chemin/prive/jeton-worker
export BEMESH_WORKER_UID="$(id -u)" BEMESH_WORKER_GID="$(id -g)"
chmod 0400 "$BEMESH_WORKER_TOKEN_FILE"
docker compose -f deploy/compute/compose.yaml up -d
```

Le worker n’ouvre aucun port et tourne sans privilèges, avec 2 CPU, 512 Mio de RAM et une racine en lecture seule. Le relais de sortie est sans jeton et autorise uniquement les tunnels TLS vers le domaine de l’API dédiée et l’hôte exact du Space. Tester l’isolation sur les deux hôtes, notamment l’absence d’accès à la passerelle Docker, aux services privés et au port PostgreSQL. Garder les réseaux d’administration accessibles seulement aux hôtes autorisés. Arrêter le client et son relais avec `docker compose -f deploy/compute/compose.yaml down`.

Le profil GPU expérimental utilise le même lot de contrôle avec CuPy. Construire la cible `gpu` sous le tag `bemeshlink-worker-gpu:pilot`, installer le worker avec `BEMESH_WORKER_RESOURCE=gpu` ou ajouter `-f deploy/compute/compose.gpu.yaml` aux commandes Compose. Le pilote initial utilise les deux workers CPU.

### Soumettre un instantané et contrôler le résultat

Lancer dans le conteneur de l’origine (`docker exec -it brumesh-origin sh`), qui porte les variables du coordinateur et le rapport national publié.

```sh
report=/srv/brumesh/regions/be/site/report.json
python -m meshinsight.compute enqueue "$report" --public-input > /tmp/compute-manifest.json
python -m meshinsight.compute assemble "$report" /tmp/compute-manifest.json
```

Pour une mesure reproductible, conserver une copie du rapport pendant tout l’essai. `--public-input` est une attestation du propriétaire que la **grille** est déjà publique. L’outil extrait uniquement les octets de la grille quantifiée. Sans ce drapeau, seuls les workers de confiance peuvent prendre la tâche. La file déduplique chaque unité par empreinte de la grille, indice de tuile et contenu. La première soumission fixe le niveau d’accès et la ressource pour cette unité. Les tâches exécutent une catégorie et un schéma versionné définis dans le code.

Un worker a un seul bail à la fois. Seize tâches CPU et quatre tâches GPU peuvent tourner simultanément (2.47). Le bail initial est de 45 s, renouvelé toutes les 15 s, avec un plafond de 5 min par tentative. Il y a trois tentatives par cycle et neuf au total, relances manuelles comprises. Le quota horaire des bénévoles est de 600 prises. Les objets d’entrée sont servis par des URL GET privées, signées pour l’objet et pour le temps restant du bail initial. Un lien déjà remis reste utilisable au plus jusqu’à son expiration. La révocation coupe immédiatement l’API du worker et libère son bail. Le client transmet le résultat à l’API avec son bail et le serveur le valide avant de l’écrire dans Spaces. Un état en quarantaine exige une relance explicite du propriétaire. La vérification finale contrôle aussi les empreintes des objets Spaces.

Un échec de Spaces ou du calcul distribué laisse le dernier rapport local en service. Les objets de résultats restés sans référence après une interruption peuvent être expirés avec les entrées de ce Space dédié, après la fenêtre d’évaluation choisie par le propriétaire. Conserver le manifeste pour faire le lien entre un instantané et son lot.

### Mesurer le découpage de la couverture

`analyze --region-code be --coverage-experiment /chemin/prive/couverture.json` crée un instantané versionné local, en permissions `0600`. L’allocation de grille, le maillage, la référence d’encombrement et le centrage des corrections apprises sont calculés sur l’ensemble de la région. Toutes les bandes de lignes partagent ensuite le même modèle, le même réseau principal et les mêmes reliefs, corrections et paramètres de quadrature. Les métriques nationales et les seuils sont réduits à partir des probabilités brutes dans l’ordre global. Les octets arrondis de la carte ne suffisent pas à recalculer ces métriques.

```sh
python -m meshinsight.compute compare-tiles /chemin/prive/couverture.json --rows 7 --processes 2
```

L’instantané privé sert à l’expérimentation sur une machine de confiance. Le banc local refuse la parité si les cellules, y compris les bordures, ou les métriques du calcul monolithique diffèrent.

| Mesure locale | Résultat |
| --- | ---: |
| Analyse nationale sur la copie du 4 décembre, 19 858 paquets et 188 673 observations | 607,11 s |
| Étape du modèle appris | 58,37 s |
| Analyse et calibration du wardriving | 432,04 s |
| Planificateur local | 24,73 s |
| Calcul de couverture et statistiques nationales | 5,57 s |
| Construction du rapport | 31,73 s |
| Total jusqu’aux fichiers du site | 607,81 s |
| Compression de l’archive de publication, 3 995 040 octets | 0,097 s |
| Rejeu monolithique de la couverture, deux processus CPU | 5,23 s |
| Neuf bandes, deux processus CPU, 2 893 cellules actives | 5,17 s |
| Différences de cellules, de bordures ou de métriques | 0 |

Ce profil utilisait le moteur Python et un pas de 5 km. Le rejeu du rapport a retrouvé les octets, les seuils, l’aire et l’espérance monolithiques. Les entrées faisaient 171 703 octets dans le fichier de comparaison. Les indices et valeurs des neuf bandes représentaient 76 754 octets en JSON. Il fallait encore transférer les données et attendre la file sur un VPS. La marge de 0,06 s ne justifie pas de placer la publication sur ce chemin. Le profil de production avec relief fin, modèle appris et GPU reste à mesurer.

Sur la même grille, le contrôle d’histogramme donnait le même résultat en local et via deux clients HTTP sur la boucle locale avec un stockage simulé. Le calcul seul prenait 0,28 ms. Les quatre jobs, leurs téléchargements et l’assemblage prenaient 25,8 ms au total, avec 10,0 ms d’attente médiane. Le corps des entrées totalisait 5 208 octets. Les résultats totalisaient 2 193 octets à l’écriture et autant à la lecture par le coordinateur. Ces mesures excluent la latence et la facturation d’un VPS et de Spaces.

En répétition sur la machine maison et le VPS existant, relever l’attente médiane et maximale, le temps de calcul, les octets de chaque direction et le délai jusqu’à l’assemblage. Le coût marginal observé s’obtient en additionnant les heures facturées du VPS, les opérations et les octets facturables de Spaces selon le contrat existant. Le test local n’a engagé aucune dépense et ne mesure pas un coût VPS.

### Retour arrière

Fermer le pilote communautaire, mettre les files en pause et arrêter les workers. Mettre `BEMESH_COMPUTE_ENABLED=0`, redémarrer l’origine avec sa configuration ordinaire et retirer la route du tunnel dédiée aux workers. Les tables et les objets restent disponibles pour vérification ou réactivation. Après export et décision de purge, le schéma PostgreSQL à retirer est `bemesh_compute`, les objets sont sous `compute/v1/` dans le Space dédié. Les chemins de rapport et de collecte suivent leur cycle habituel.

## Workers de confiance : training et planner

Un worker marqué « de confiance » dans `/admin` reçoit aussi les tâches privées, dont les entrées restent dans le Space privé du pilote : historique des liens et positions (`learned-fit-v1`, `plan-sites-v1`), et mesures de wardriving avec leur position, leur heure et le début de la clé de la radio ou, à défaut, le nom lié à la clé d'envoi (`analysis-stage-v1`). À réserver aux machines que vous possédez ou louez vous-même. Les photos des scans demandent en plus une option à l'installation ([plus bas](#préparer-les-photos-des-scans)).

- **Training et planner** : tout worker avec NumPy et XGBoost (dans les images depuis la 2.53.2) annonce `learned-fit-v1`, un worker GPU aussi `plan-sites-v1`. Activer côté site avec `learned.remote: "worker,modal"` dans la configuration et `MESHINSIGHT_PLANNER_REMOTE=worker,modal`.
- **Étapes de l'analyse** (`analysis-stage-v1`, depuis la 2.97.0) : la vérification des positions (`localization`), le modèle radio (`radio`) et celle du wardriving (`wardrive`). Tout worker CPU de confiance qui prête au moins 5 120 Mio et 4 cœurs les reçoit. Un worker GPU, non : ses calculs en simple précision changeraient un peu les chiffres. Activer côté site avec `MESHINSIGHT_STAGES_REMOTE=worker` (le lanceur de production le fait). La vérification des positions se partage, depuis la 2.98.0, entre tous ces workers et le site, une part chacun. Sans worker, après un échec ou une réponse mal formée, le site calcule l'étape ou la part lui-même, avec le même résultat.
- **Nettoyage** : le site supprime l'entrée et le résultat d'une tâche privée dès qu'il les a lus. Un site arrêté en pleine attente, ou un worker qui termine après la fin de son bail, laisse des objets sous `compute/v1/private/` : ajouter au Space du pilote une règle de cycle de vie qui y efface les objets après 2 jours. Les modèles 3D ci-dessous passent par le même dossier : un scan qui attend plus longtemps y perdrait son entrée.

### Louer un VPS pour soulager le site

Un VPS sans carte graphique peut prendre les étapes de l'analyse et l'entraînement de la couche apprise. Le site prend sa part des positions et avance d'autres calculs pendant ce temps. **Une seule machine donne presque tout le gain** : par estimation, une deuxième retire une dizaine de secondes, une troisième cinq. Les cartes et le planificateur, eux, demandent toujours une carte graphique.

1. **Choisir.** Au moins 4 vCPU et 8 Go de mémoire, sur Linux x86-64 avec Docker, dans l'Union européenne. Huit cœurs dédiés valent mieux que des cœurs partagés. Une machine de 4 Go ne ferait que des tuiles de carte. La page « Vie privée » nomme Contabo, Vast.ai et DigitalOcean : pour un autre hébergeur, l'ajouter d'abord dans `privacy.fr.html`, `privacy.nl.html` et `privacy.en.html`.
2. **Installer**, sur ce VPS neuf et jamais sur celui du site :

   ```sh
   curl -fsSL https://bemeshlink.app/worker-install | BEMESH_WORKER_DEDICATED=1 sh
   ```

   `BEMESH_WORKER_DEDICATED=1` prête toute la machine sauf 1 Gio de mémoire, donne tous les cœurs à une tâche privée et cherche une mise à jour toutes les 5 minutes : après une publication, un worker de confiance ne reçoit rien tant qu'il n'a pas la version du site.
3. **Marquer de confiance** dans `/admin`. Avant ce clic, la machine n'a que le travail d'un bénévole.
4. **Vérifier** à l'analyse suivante : `/admin` montre des tâches « Étape de l'analyse », et `meta.compute.stages` dans `report.json` nomme les étapes faites ailleurs. Comparer `meta.timings` avant et après : si l'analyse s'allonge, la machine est trop lente. La repasser en bénévole suffit pour revenir en arrière.
5. **Rendre la machine** : `curl -fsSL https://bemeshlink.app/worker-install | sh -s -- --uninstall`, puis « Révoquer » dans `/admin`, puis effacer le disque chez l'hébergeur.

Le site attend les réponses de cette machine et les vérifie dans leur forme, pas dans leurs chiffres : une machine de confiance qui mentirait avec des valeurs plausibles ne serait pas démasquée.

### Préparer les photos des scans

Placer les photos d'un scan et découper le répéteur (`repeater-photos-v1`) prend un quart d'heure au VPS. Une machine à vous peut le faire plus vite. Ce sont les photos de quelqu'un : **n'équipez qu'un ordinateur à vous, chez vous**, jamais une machine louée ni celle d'un bénévole. La page « Vie privée » le promet.

1. Sur cette machine (Linux x86-64), relancez l'installateur avec l'option. La première ligne reprend les options déjà choisies, sinon l'installateur repart de ses valeurs par défaut :

   ```sh
   (set -a; [ -r ~/.bemeshlink-worker/install.env ] && . ~/.bemeshlink-worker/install.env
    BEMESH_WORKER_PHOTOS=1; curl -fsSL https://bemeshlink.app/worker-install | sh)
   ```

   Les mises à jour gardent l'option. Pour l'enlever, refaites les deux lignes avec `BEMESH_WORKER_PHOTOS=0`.
2. Dans `/admin`, vérifiez que le worker est « de confiance », ou marquez-le : sa ligne dit aussi « équipé pour les photos ». Il faut les deux : une machine de confiance qui n'est pas équipée ne reçoit pas de photos, une machine équipée qui n'est pas de confiance non plus.

- **Ce que l'option change** : 0,5 Go de plus dans l'image (COLMAP, ONNX Runtime et le réseau de découpe), 6 144 Mo de mémoire au moins pour le worker (12 Go conseillés, pour un entraînement en même temps), un `/tmp` de 1 Go en mémoire, ni fichier d'échange ni copie de la mémoire après un plantage : aucune photo ne va sur le disque. Le calcul se fait sur le processeur, avec huit cœurs au plus (`BEMESH_WORKER_GPU_CPUS` pour un worker GPU) ; la carte graphique continue les tuiles.
- **Ce qui part** : les photos sans leurs métadonnées, numérotées, sans la clé, le nom ni le lieu du répéteur. Le dossier de travail est effacé à la fin.
- **Ce qui reste** : rien. Le site supprime les photos et la réponse du bucket de calcul dès qu'il a lu celle-ci, dès qu'un déploiement l'arrête, ou quelques secondes après que le propriétaire a effacé son scan. S'il meurt sans avoir pu le faire, il les supprime dans l'heure. Une machine qui a perdu son bail s'arrête et n'envoie plus rien, et la tâche n'est pas confiée une deuxième fois : le site la fait.
- **Vérifier** : `/admin` montre la tâche « Photos d'un scan 3D », et le journal du worker la durée.

## Modèles 3D des répéteurs

Le modèle 3D d'un répéteur scanné par son propriétaire (`repeater-mesh-v1`) est la seule tâche à objets privés que reçoivent aussi les bénévoles. `meshinsight/compute/mesh.py` en est le côté site, `meshinsight/repeatermesh.py` le calcul.

- **Ce qui part** : les silhouettes du répéteur, en noir et blanc, et la position des caméras autour de lui, environ 200 Ko (8 Mo au plus). Aucune photo, ni la clé, le nom, le lieu ou la date, et rien ne dit que des photos ont été gardées pour le contrôle. L'identifiant de la tâche est tiré au hasard.
- **Qui la prend** : tout worker, avec carte graphique ou non, où Numba, NumPy et SciPy s'importent et qui déclare au moins 1 536 Mo de mémoire, ce que l'installateur prête à partir de quatre cœurs et de 2,5 Go de mémoire vive. Le calcul se fait sur le processeur, en moins d'une minute sur un cœur rapide et avec 0,9 Go de mémoire au plus, sans prendre le verrou de la carte graphique. Un worker en fait un à la fois, après les tuiles, le planner et le training.
- **Mémoire** : le worker compte la place en slots. Un modèle attend la fin des tuiles qui lui prendraient la mémoire, et les suivantes attendent la fin du modèle.
- **Bail** : 300 s au lieu de 45, pour survivre au redémarrage du site à chaque déploiement, et 15 min en tout. Le worker insiste pour rendre son résultat pendant ce temps.
- **Résultat** : le worker l'envoie par une URL signée pour sa taille exacte (`POST /api/compute/v1/upload`, 2 Mo au plus). Il dit seulement quelles cases d'une grille fine sont dans le répéteur (60 Ko en pratique). La tâche reste « à vérifier » jusqu'au verdict du site, qui recalcule chaque case dont la surface dépend, environ un tiers du travail, et refuse la réponse si une seule diffère. Le site fabrique ensuite les triangles et les couleurs lui-même : rien de ce que publie la carte ne vient du worker. Le calcul donne les mêmes octets sur ARM et sur x86. Accepté, il rapporte 100 points, quel que soit le temps passé et même si le modèle ne ressemble pas assez aux photos mises de côté : c'est alors au propriétaire d'en reprendre. Refusé, il va à un autre worker, sans faute pour le premier ; après deux échecs, la tâche s'arrête.
- **Mises à jour** : le noyau est l'empreinte de `repeatermesh.py`, pas le numéro de version. Une tâche en attente passe au nouveau code quand le site relève la file.
