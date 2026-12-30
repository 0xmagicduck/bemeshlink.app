# Calcul : plusieurs cœurs, GPU et machines distantes

Ce guide explique comment raccourcir l’analyse : répartir le calcul sur les cœurs du processeur, installer un moteur plus rapide (NumPy, Numba ou une carte NVIDIA), ou envoyer des étapes à une autre machine. Il s’adresse à qui fait tourner `analyze` sur une grande région. Pour une ville, les réglages par défaut suffisent.

Le cœur reste en Python standard : sans dépendance, tout fonctionne. Chaque accélération est facultative et reprend les mêmes modèles, avec les mêmes résultats aux arrondis près. Quand un moteur ou une machine distante manque, le calcul se fait sur place.

| Vous avez… | Faites | Effet |
|---|---|---|
| plusieurs cœurs | rien : jusqu’à 4 processus par défaut | chemins, planificateur et carte répartis |
| le droit d’installer des paquets | `pip install -e '.[fast,radio-fast]'` | calcul sur tableaux et code compilé, carte plus fine |
| une carte NVIDIA | `pip install -e '.[gpu,radio-fast]'` | cartes, planificateur et couche apprise sur la carte graphique |
| une autre machine | [workers de confiance ou Modal](#calcul-communautaire-workers-de-confiance-et-administration) | étapes lourdes hors du serveur |

Pour savoir où passe le temps, lisez `meta.timings` dans `report.json` (durée de chaque étape) et `meta.compute` (moteur utilisé), ou lancez l’analyse avec `MESHINSIGHT_LOG_TIMINGS=1`.

## Calcul sur plusieurs cœurs

```sh
python3 -m meshinsight analyze --out site --workers 4
python3 -m meshinsight run --out site --workers 2
python3 -m meshinsight analyze --out site --workers 1  # mode séquentiel
```

La priorité est `--workers`, puis la clé JSON `"workers"`, puis `MESHINSIGHT_WORKERS`. Par défaut (`0`), le nombre est automatique : affinité CPU et quota Linux du conteneur, avec un maximum de quatre processus. Une valeur positive impose le nombre voulu.

L’analyse répartit entre des processus Python indépendants :

- les deux passes de résolution des chemins ;
- l’évaluation des sites du planificateur, à chaque choix successif ;
- la grille de couverture, quand elle se calcule sur CPU ;
- la recherche de la position des répéteurs par leurs liaisons. Cette étape fait exception : elle prend jusqu’à huit processus, quel que soit `--workers`.

Les calculs gardent leur ordre et les mêmes modèles. SQLite et la publication restent dans le processus principal, et la collecte réseau reste inchangée. Les petits lots restent séquentiels pour éviter le coût de démarrage.

Chaque processus possède une copie des modèles et du relief : réduisez ce nombre si la mémoire est limitée ou si plusieurs analyses tournent simultanément. Le gain total dépend du temps passé dans les étapes parallélisées et doit se mesurer sur une base représentative (`meta.timings`).

En production, le lanceur donne à l’analyse nationale tous les processeurs du VPS (`BRUMESH_HOME_WORKERS` pour en décider autrement).

## Calcul compilé sur CPU (`radio-fast`)

Avec l’extra `radio-fast` (Numba), deux calculs passent en code compilé, répartis entre les fils CPU :

- les postérieurs des liaisons du modèle radio (`radiofast.py`) ;
- la forêt de la couche apprise dans la carte de couverture (`forestfast.py`), avec les mêmes sommes bit pour bit. Sur une tuile nationale et un cœur, la carte passe de 7 à 74 cellules par seconde ; la prédiction des arbres prenait 97 % du temps.

## Calcul sur GPU (et sur NumPy)

Quand NumPy est installé (extra `fast`), et mieux encore CuPy avec une carte NVIDIA (extra `gpu`), les calculs lourds passent sur des tableaux. `meshinsight/accel.py` choisit le moteur, que `MESHINSIGHT_ACCEL` peut imposer :

| Valeur | Moteur |
|---|---|
| `auto` (défaut) | La carte graphique, sinon NumPy, sinon Python |
| `gpu` | La carte graphique ; si elle est inutilisable, NumPy, avec un message |
| `cpu` | NumPy sur le processeur |
| `off` | Python pur |

Les résultats sont ceux du chemin Python, aux arrondis près : les tests `test_fastgrid.py` et `test_learnfast.py` comparent les deux.

### La finesse de la carte dépend du moteur

| Moteur | Cases au plus | Maille la plus fine | Belgique | Quadrature |
|---|---|---|---|---|
| Carte graphique | 1 500 000 | 100 m | 250 m | 5 nœuds |
| NumPy sur CPU | 400 000 | 250 m | 500 m | 3 nœuds |
| Python pur | 20 000 | `coverage.grid_km` | 5 km | 3 nœuds |

`coverage.map_cells` et `coverage.map_step_km` remplacent les deux premières limites. Avec NumPy ou une carte graphique, la part d’habitants couverts est lue au point de population de chacun, pas dans la case.

Le GPU calcule la grille dans un seul processus ; NumPy la répartit par lots entre les processus. Au-delà de 20 000 cases, la grille du rapport est compressée (`"encoding": "zlib-up"`) et décompressée dans le navigateur.

### Ce qui est accéléré

- **Cartes de couverture** (`meshinsight/fastgrid.py`) : visibilité et dégagement radio de chaque répéteur vers chaque case, à partir de la grille de relief belge. Sur le GPU, chaque profil de relief est un fil CUDA qui parcourt le terrain en registres (en simple précision, coordonnées en indices de grille : moins de 0,002 dB d'écart), les arbres de la couche apprise sont évalués pour tous les liens à la fois, et le meilleur lien par secteur est un maximum réparti. La carte devient bien plus fine et plus juste : mailles de 250 m (100 m pour Bruxelles) au lieu de 1 à 5 km, relief à 250 m au lieu de 500 m, profils de 320 échantillons (un tous les 125 m jusqu'à 40 km) au lieu de 160, quadrature à 5 nœuds comme le contrôle d'un point.
- **Planificateur** : les profils des sites candidats sont calculés en lot, en double précision, si bien que les sites choisis sont identiques à l'octet près.
- **Contrôle par le wardriving** (`meshinsight/wardrive.py`) : les pertes de lien de tous les relevés (relief en double précision, arbres de la couche apprise) sont calculées d'un coup avant de noter les relevés, au lieu d'un profil et d'un passage des arbres par paire. Sur la Flandre-Orientale (1 236 relevés, 900 arbres), l'étape passe de 140 s à 8 s.
- **Couche apprise** (`meshinsight/learnfast.py`) : la vraisemblance censurée de tous les liens est évaluée d'un coup, et les arbres sont entraînés par XGBoost (`device="cuda"` sur une carte graphique) sur les mêmes pas de Newton, avec arrêt précoce sur la même vraisemblance mise de côté. Ils reviennent au format de `ml.py` : le tableau de bord et l'API les lisent sans changement. Plus d'arbres et plus profonds (jusqu'à 1 500, profondeur 4, pas 0,03, `learnfast.XGB_DEFAULTS`).
- **Position des répéteurs par leurs liaisons** (`meshinsight/placement.py`) : sans NumPy, l'étape est sautée au-delà de 200 points d'ancrage, et le journal le dit.

### Plusieurs analyses sur une carte graphique

Un verrou (`MESHINSIGHT_GPU_LOCK`, par défaut `/tmp/meshinsight-gpu.lock`) fait passer les calculs GPU de plusieurs processus l'un après l'autre, par exemple des analyses régionales lancées en parallèle.

### Mesures

Mesures de décembre 2026 sur le serveur maison (i7 12 fils, RTX 2070 SUPER), instance nationale `be` sur l'instantané du 4 décembre et la grille de relief :

| Calcul | Sans carte graphique | Avec |
|---|---|---|
| Analyse nationale | 1 040 s en Python pur, dont 818 s pour centrer la couche apprise et 96 s pour une carte à 5 km | **131 s**, pour une carte à 250 m de 1,48 million de cases |
| Couche apprise, liens bruxellois | 84 s | 11 s |
| Planificateur du Brabant flamand | 65 s | 24 s |

La couche apprise garde le même gain hors échantillon (0,020 à 0,021 nat par lien) : sur un seul jour de liens, ajouter des arbres n'apporte presque rien, c'est l'historique qui compte.

## Entraînement déporté sur Modal

La couche apprise peut s'entraîner sur [Modal](https://modal.com), dans un conteneur facturé à la seconde, au lieu d'occuper le serveur.

1. Installez l'extra : `pip install -e '.[remote]'`, puis créez un jeton avec `modal token new`.
2. Déployez la fonction : `modal deploy deploy/digitalocean/modal_learned.py`. Refaites-le à chaque version : une fonction d'une autre version refuse la tâche.
3. Ajoutez `"learned": {"remote": "modal"}` à la configuration.

`meshinsight/remote.py` envoie chaque entraînement (environ 3 Mo compressés : modèle radio, historique des liens, positions, grilles, liens de rue) et relit le résultat en JSON. Si le paquet `modal` ou son jeton manque, si l'appel échoue ou si la fonction déployée porte une autre version, l'entraînement se fait sur place, comme avant. Le rapport indique le moteur utilisé (`learned.remote`).

Le planificateur peut suivre le même chemin avec `MESHINSIGHT_PLANNER_REMOTE=modal` : le serveur trace la carte pendant ce temps, et planifie lui-même sans réponse après 180 s. Les deux appels visent l'application `brumesh-learned`, ou celle que nomme `BRUMESH_MODAL_APP`.

Mesuré sur 17 jours bruxellois (10 000 liens) :

| Machine Modal | Durée | Coût par entraînement |
|---|---|---|
| 8 cœurs (défaut) | 69 s, avec les mêmes nombres qu'en local | environ 0,0075 $ |
| T4 et 4 cœurs | 80 s | environ 0,0175 $ |

Avec si peu de données, la carte passe son temps à lancer des noyaux, d'où les 8 cœurs par défaut. Ce déport a été ajouté quand douze instances régionales réentraînaient leur couche dans la même heure : à douze sur une carte et douze cœurs, un entraînement prenait de 750 à 1 000 s au lieu de 85 s seul.

## Calcul communautaire, workers de confiance et administration

Le calcul lourd peut sortir de la machine du site (`meshinsight/compute/`). En production, le site tourne sur un VPS sans carte graphique ; le planificateur, l'entraînement et une grande part de la carte vont à des workers. Cette section dit ce que chacun peut faire. L'installation est dans [deploy/compute/README.md](../deploy/compute/README.md) (coordinateur et workers de confiance) et dans [COMMUNITY.md](../deploy/compute/COMMUNITY.md) (bénévoles et classements).

Sans worker ni Modal, tout se calcule sur place, et un échec du calcul distribué laisse le dernier rapport local en service.

### Tuiles de couverture bénévoles

La carte nationale est découpée en tuiles (`coverage-tile-v1`) que des workers bénévoles calculent dans un conteneur isolé.

- **Installation** : une commande, `curl -fsSL https://bemeshlink.app/worker-install | sh`. Le worker s’inscrit seul, sans secret du propriétaire, sur Linux, macOS ou WSL.
- **Contrôle** : le site recalcule 24 cases de chaque tuile, tirées au hasard après réception, et toutes les cases tant que le worker n’est pas jugé fiable (trois premières tuiles au moins). Une tuile sur dix est aussi calculée par un second worker. Une tuile fausse part en quarantaine et compte une faute.
- **Points** : un par centaine de cellules validées, comme sur Folding@home.
- **Choix de la tâche** : depuis la 2.51, chaque machine reçoit la tâche la plus prioritaire qu’elle peut tenir (mémoire, mémoire GPU, cœurs déclarés) avant l’échéance de la tuile.

### Modèles 3D des répéteurs

Un worker bénévole reçoit les silhouettes en noir et blanc d’un répéteur photographié par son propriétaire, sans photo, nom ni lieu, et dit quelles cases d’une grille fine sont dans le répéteur (`repeater-mesh-v1`, sur le processeur). Le site recalcule celles dont la surface dépend, fabrique et peint le modèle, puis le compare à des photos mises de côté avant de le publier. Sans worker, il le construit lui-même (voir [deploy/home/README.md](../deploy/home/README.md#scans-3d)).

### Workers de confiance

Un worker marqué « de confiance » dans `/admin` reçoit aussi les tâches privées, dont les entrées passent par un bucket privé. Réservez ce rôle à des machines à vous. Ces tâches ne vont jamais aux bénévoles.

| Tâche | Ce qui part | Pour l’activer | Le site reprend la main après |
|---|---|---|---|
| `learned-fit-v1` | L’entraînement de la couche apprise | `"learned": {"remote": "worker"}` dans la configuration | 20 minutes |
| `plan-sites-v1` | Les sites du planificateur, sur un worker GPU | `MESHINSIGHT_PLANNER_REMOTE=worker` | 5 minutes |
| `analysis-stage-v1` | La vérification des positions, le modèle radio et le contrôle par le wardriving, sur un worker CPU d’au moins 4 cœurs et 5 120 Mio | `MESHINSIGHT_STAGES_REMOTE=worker` | 10 minutes |
| `repeater-photos-v1` | La préparation des photos d’un scan 3D | Une option de l’installateur, en plus de la confiance | |

- **Sans preneur** : une tâche que personne ne prend en 60 s revient au site.
- **Chaîne de repli** : l’entraînement et le planificateur acceptent plusieurs fournisseurs dans l’ordre, par exemple `"worker,modal"` : worker de confiance d’abord, puis Modal, puis la machine du site.
- **Même version** : un worker de confiance ne reçoit rien tant qu’il n’a pas la version du site.
- **Partage** : la vérification des positions se partage entre tous les workers CPU de confiance et le site. Un [VPS loué](../deploy/compute/README.md#louer-un-vps-pour-soulager-le-site) sans carte graphique suffit pour ces étapes.
- **Contrôle et nettoyage** : le site vérifie l’empreinte SHA-256 du résultat, refuse tout écart et supprime l’entrée et le résultat dès lecture. Repasser un worker en bénévole renvoie ses tâches privées en file.
- **Trace** : `meta.compute.stages` et `meta.compute.planner` disent dans le rapport ce qui a été calculé ailleurs.

### Classements, avec retrait

Chaque worker et chaque radio de wardriving figurent par défaut au classement de leur domaine (calcul ou wardriving), sous un alias aléatoire ou un pseudo choisi. Le détenteur d’un jeton de worker ou d’une clé individuelle en sort lui-même. Pour une radio qui envoie avec la clé publique partagée, le propriétaire lance `python3 -m meshinsight.compute ranking-hide wardriver-… --wardrive-db …` (`--show` pour annuler).

### Salle de contrôle

La page privée `/admin` (depuis la 2.50) dit en une ligne si tout fonctionne ou liste les points à vérifier (service en retard, worker silencieux, tâches en échec ou en quarantaine). Elle montre chaque worker en unité de rack avec ses slots, et pilote les files CPU/GPU et les inscriptions par interrupteurs.

Le coordinateur se pilote aussi en ligne de commande : `python3 -m meshinsight.compute`, dont les huit commandes sont dans [installation.md](installation.md#calcul-communautaire--python3--m-meshinsightcompute).
