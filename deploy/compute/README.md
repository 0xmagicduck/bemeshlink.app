# Calcul distribué de BeMeshLink

BeMeshLink confie une partie de ses calculs à d’autres machines : les ordinateurs prêtés par des bénévoles et les machines que vous possédez ou louez. Ce guide s’adresse à la personne qui exploite le site. Il explique comment ouvrir le coordinateur, confier des tâches privées à une machine de confiance et revenir en arrière.

- Pour ouvrir le calcul aux bénévoles, installer un worker et comprendre les classements : [COMMUNITY.md](COMMUNITY.md).
- Pour louer une carte graphique : [vastai/README.md](vastai/README.md).
- Pour la machine de production elle-même : [deploy/vps/README.md](../vps/README.md) et [deploy/home/README.md](../home/README.md).

## Ce qui tourne aujourd’hui

Le **coordinateur** fait partie de l’origine du site, sur le VPS. Il tient la file des tâches dans PostgreSQL (schéma `bemesh_compute`), garde les objets dans un bucket S3 privé et sert deux choses : la page d’administration `/admin` et l’API des workers. Un **worker** ouvre seulement des connexions HTTPS sortantes. Il prend une tâche, la calcule et rend le résultat. Il ne reçoit jamais l’accès à la base.

Chaque machine s’inscrit seule comme bénévole. Le propriétaire peut ensuite la marquer « de confiance » dans `/admin`, ce qui lui ouvre les tâches privées.

| Tâche | Ce qu’elle calcule | Qui la reçoit | Priorité |
| --- | --- | --- | ---: |
| `repeater-photos-v1` | les photos d’un scan 3D | worker de confiance équipé pour les photos | 40 |
| `plan-sites-v1` | le planificateur de répéteurs | worker GPU de confiance | 35 |
| `coverage-tile-v1` | une tuile de la carte de couverture nationale | tout worker au même noyau de calcul que le site | 30 |
| `analysis-stage-v1` | une étape de l’analyse, ou une part de cette étape | worker CPU de confiance | 25 |
| `learned-fit-v1` | l’entraînement de la couche apprise | worker de confiance | 10 |
| `repeater-mesh-v1` | la forme 3D d’un répéteur scanné | tout worker assez équipé | 5 |
| `coverage-histogram-v1` | un contrôle d’intégrité de la carte publiée | le worker choisi au lancement, [à la main](#contrôler-une-carte-publiée-avec-des-histogrammes) | 0 |

La file sert d’abord la priorité la plus haute.

Le site ne dépend d’aucun worker : quand personne ne prend une tâche, quand elle échoue ou quand la file, le bucket ou un worker tombe en panne, l’analyse calcule elle-même ce qui manque et publie. Pour une tâche privée, le site attend 60 s qu’un worker la prenne avant de s’en charger.

## Mettre le coordinateur en service

1. **Préparer la base.** Le coordinateur utilise la base de l’origine (`MESHINSIGHT_POSTGRES_DSN`). En production, c’est la base PostgreSQL gérée décrite dans [deploy/vps/README.md](../vps/README.md), en TLS vérifié. Les workers ne reçoivent aucun DSN. Pour une répétition locale, `BEMESH_COMPUTE_SQLITE` accepte un fichier SQLite sur une partition persistante.
2. **Préparer le bucket.** Il faut un bucket S3 **privé et réservé au calcul**, avec une clé limitée à ce bucket. En production, c’est `bemeshlink-compute`, sur R2.
3. **Renseigner les variables** de [coordinator.env.example](coordinator.env.example) dans le `runtime.env` de l’origine. L’adresse, le bucket et la région du fichier d’exemple sont à remplacer par les vôtres.

   | Variable | Rôle |
   | --- | --- |
   | `BEMESH_COMPUTE_ENABLED` | `1` ouvre le coordinateur |
   | `BEMESH_COMPUTE_WORKER_HOST` | domaine réservé aux workers, différent de celui du site |
   | `BEMESH_COMPUTE_ADMIN_SECRET` | secret du propriétaire pour `/admin`, 43 à 128 caractères |
   | `BEMESH_COMPUTE_S3_ENDPOINT`, `_BUCKET`, `_REGION`, `_KEY`, `_SECRET` | accès au bucket |
   | `BEMESH_COMPUTE_S3_ADDRESSING` | `virtual` par défaut (`bucket.hôte`), ou `path` (un seul nom d’hôte pour tous les buckets) |
   | `BEMESH_COMPUTE_COVERAGE` | `1` partage la carte nationale ([COMMUNITY.md](COMMUNITY.md#la-carte-nationale-calculée-par-la-communauté)) |
   | `BEMESH_COMPUTE_MIN_SHARE` | seuil de ce partage, 0,3 par défaut |
   | `BEMESH_COMPUTE_DB_CONNECTIONS` | connexions à la base par processus, 6 par défaut |

   Le secret se génère avec `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`.
4. **Créer le schéma** avec `python -m meshinsight.compute migrate` dans l’image de l’origine. Pour le faire avant l’activation, lancer l’image ponctuellement avec le même `runtime.env` et le réseau de l’hôte.
5. **Router le domaine des workers.** Ajouter le domaine au tunnel Cloudflare de l’origine et le faire pointer sur `http://127.0.0.1:8780`, avec le nom public conservé dans `Host`. Caddy ne sert que `/api/compute/v1/*` sur ce domaine. Vérifier la redirection de HTTP vers HTTPS et le contournement du cache sur les routes privées.
6. **Protéger `/admin`.** Sur le domaine du site, `/admin` demande le login HTTP Basic `owner` et le secret configuré. Sur le site national, Cloudflare Access demande d’abord une connexion au compte de l’éditeur, sur `/admin` et `/admin/*` ([réglages](../vps/README.md#réglages-cloudflare)).
7. **Recréer le conteneur de l’origine**, avec `start.sh` ou en relançant le déploiement : un simple `docker restart` ne relit pas `runtime.env`. Puis ouvrir `/admin`. Le serveur refuse de démarrer avec le coordinateur si son API écoute hors de la boucle locale.
8. **Laisser les machines s’inscrire.** Il n’y a plus d’invitation depuis la 2.47 : ouvrir le mode bénévole dans `/admin`, puis [installer les workers](COMMUNITY.md#installer-un-worker-bénévole). Seul le propriétaire ouvre et ferme ce mode.

L’origine entretient ensuite la file toutes les 15 minutes (`python -m meshinsight.compute maintain`) : baux expirés, tuiles sans crédit de plus de deux jours et, si `compute.retention_days` est réglé dans la configuration (30 jours au moins, aucun oubli par défaut), bénévoles qui ne se sont plus montrés depuis ce délai.

## Confier des tâches privées à une machine de confiance

Un worker marqué « de confiance » dans `/admin` reçoit aussi les tâches privées. Leurs entrées restent dans le bucket privé du calcul :

- l’historique des liens et les positions (`learned-fit-v1`, `plan-sites-v1`) ;
- les mesures de wardriving, avec leur position, leur heure et le début de la clé de la radio ou, à défaut, le nom lié à la clé d’envoi (`analysis-stage-v1`).

**Réservez cette marque aux machines que vous possédez ou louez vous-même.** Le site vérifie les réponses d’une machine de confiance dans leur forme, pas dans leurs chiffres : une machine qui mentirait avec des valeurs plausibles ne serait pas démasquée. Les photos des scans demandent en plus une option à l’installation ([plus bas](#préparer-les-photos-des-scans)).

| Tâche | Ce que le worker doit avoir | Durée maximale | Ce qui l’active côté site |
| --- | --- | ---: | --- |
| Entraînement de la couche apprise | NumPy et XGBoost (dans les images depuis la 2.53.2), 4 096 Mio | 20 min | `"learned": {"remote": "worker"}` dans la configuration |
| Planificateur | une carte graphique | 5 min | `MESHINSIGHT_PLANNER_REMOTE=worker` |
| Étapes de l’analyse, depuis la 2.97.0 | processeur seul, 5 120 Mio et 4 cœurs prêtés | 10 min | `MESHINSIGHT_STAGES_REMOTE=worker` |

Le lanceur de production (`deploy/home/start.sh`) met les deux variables à `worker`. `BRUMESH_HOME_PLANNER_REMOTE` et `BRUMESH_HOME_STAGES_REMOTE` les remplacent.

- **Étapes de l’analyse** : la vérification des positions (`localization`), le modèle radio (`radio`) et celle du wardriving (`wardrive`). Un worker GPU ne les reçoit pas : ses calculs en simple précision changeraient un peu les chiffres. Depuis la 2.98.0, la vérification des positions se partage entre tous ces workers et le site, une part chacun ; une machine n’en prend qu’une à la fois. Sans worker, après un échec ou une réponse mal formée, le site calcule l’étape ou la part lui-même, avec le même résultat.
- **Version** : une tâche privée ne va qu’à un worker à la même version que le site. Après une publication, une machine de confiance attend donc sa mise à jour avant d’en recevoir.
- **Taille** : l’entrée et le résultat d’une tâche privée font 512 Mio au plus chacun.
- **Nettoyage** : le site supprime l’entrée et le résultat d’une tâche privée dès qu’il les a lus. Un site arrêté en pleine attente, ou un worker qui termine après la fin de son bail, laisse des objets sous `compute/v1/private/` : ajouter au bucket une règle de cycle de vie qui y efface les objets après 2 jours. Les [modèles 3D](#modèles-3d-des-répéteurs) passent par le même dossier : un scan qui attend plus longtemps y perdrait son entrée.

### Louer un VPS pour soulager le site

Un VPS sans carte graphique peut prendre les étapes de l’analyse et l’entraînement de la couche apprise. Le site prend sa part des positions et avance d’autres calculs pendant ce temps. **Une seule machine donne presque tout le gain** : par estimation, une deuxième retire une dizaine de secondes, une troisième cinq. Le planificateur, lui, exige une carte graphique, et la carte de couverture n’avance vraiment qu’avec elle.

1. **Choisir.** Au moins 4 vCPU et 8 Go de mémoire, sur Linux x86-64 avec Docker, dans l’Union européenne. Huit cœurs dédiés valent mieux que des cœurs partagés. Une machine de 4 Go ne ferait que des tuiles de carte et des modèles 3D. La page « Vie privée » nomme Contabo, Vast.ai et DigitalOcean : pour un autre hébergeur, l’ajouter d’abord dans `privacy.fr.html`, `privacy.nl.html` et `privacy.en.html`.
2. **Installer**, sur ce VPS neuf et jamais avec cette commande sur celui du site :

   ```sh
   curl -fsSL https://bemeshlink.app/worker-install | BEMESH_WORKER_DEDICATED=1 sh
   ```

   `BEMESH_WORKER_DEDICATED=1` prête toute la machine sauf 1 Gio de mémoire, donne tous les cœurs à une tâche privée et cherche une mise à jour toutes les 5 minutes, au lieu d’une fois par heure. La machine de secours du site peut aussi calculer, avec une limite de mémoire écrite à la main : voir [deploy/vps/README.md](../vps/README.md).
3. **Marquer de confiance** dans `/admin`. Avant ce clic, la machine n’a que le travail d’un bénévole.
4. **Vérifier** à l’analyse suivante : `/admin` montre des tâches « Étape de l’analyse », et `meta.compute.stages` dans `report.json` nomme les étapes faites ailleurs. Comparer `meta.timings` avant et après : si l’analyse s’allonge, la machine est trop lente. La repasser en bénévole suffit pour revenir en arrière.
5. **Rendre la machine** : `curl -fsSL https://bemeshlink.app/worker-install | sh -s -- --uninstall`, puis « Révoquer » dans `/admin`, puis effacer le disque chez l’hébergeur.

### Préparer les photos des scans

Placer les photos d’un scan et découper le répéteur (`repeater-photos-v1`) prend un quart d’heure au VPS. Une machine à vous peut le faire plus vite. Ce sont les photos de quelqu’un : **n’équipez qu’un ordinateur à vous, chez vous**, jamais une machine louée ni celle d’un bénévole. La page « Vie privée » le promet.

1. Sur cette machine (Linux x86-64), relancez l’installateur avec l’option. La première ligne reprend les options déjà choisies, sinon l’installateur repart de ses valeurs par défaut :

   ```sh
   (set -a; [ -r ~/.bemeshlink-worker/install.env ] && . ~/.bemeshlink-worker/install.env
    BEMESH_WORKER_PHOTOS=1; curl -fsSL https://bemeshlink.app/worker-install | sh)
   ```

   Les mises à jour gardent l’option. Pour l’enlever, refaites les deux lignes avec `BEMESH_WORKER_PHOTOS=0`. L’installateur la refuse avec `BEMESH_WORKER_DEDICATED=1`, prévu pour une machine louée.
2. Dans `/admin`, vérifiez que le worker est « de confiance », ou marquez-le : sa ligne dit aussi « équipé pour les photos ». Il faut les deux : une machine de confiance qui n’est pas équipée ne reçoit pas de photos, une machine équipée qui n’est pas de confiance non plus.
3. Au scan suivant, `/admin` montre la tâche « Photos d’un scan 3D », et le journal du worker sa durée.

**Ce que l’option change.** L’image grossit de 0,5 Go (COLMAP, ONNX Runtime et le réseau de découpe). Le worker doit avoir 6 144 Mo de mémoire au moins ; 12 Go sont conseillés pour un entraînement en même temps. Il reçoit un `/tmp` de 1 Go en mémoire, sans fichier d’échange ni copie de la mémoire après un plantage : aucune photo ne va sur le disque. Le calcul se fait sur le processeur, avec huit cœurs au plus (`BEMESH_WORKER_GPU_CPUS` pour un worker GPU) ; la carte graphique continue les tuiles.

**Ce qui part.** Les photos sans leurs métadonnées, numérotées, sans la clé, le nom ni le lieu du répéteur. Le dossier de travail est effacé à la fin.

**Ce qui reste.** Rien. Le site supprime les photos et la réponse du bucket de calcul dès qu’il a lu celle-ci, dès qu’un déploiement l’arrête, ou quelques secondes après que le propriétaire a effacé son scan. S’il meurt sans avoir pu le faire, il les supprime dans l’heure. Une machine qui a perdu son bail s’arrête et n’envoie plus rien, et la tâche n’est pas confiée une deuxième fois : le site la fait.

## Modèles 3D des répéteurs

Le modèle 3D d’un répéteur scanné par son propriétaire (`repeater-mesh-v1`) est la seule tâche à objets privés que reçoivent aussi les bénévoles. `meshinsight/compute/mesh.py` en est le côté site, `meshinsight/repeatermesh.py` le calcul.

- **Ce qui part** : les silhouettes du répéteur, en noir et blanc, et la position des caméras autour de lui, environ 200 Ko (8 Mo au plus). Aucune photo, ni la clé, le nom, le lieu ou la date, et rien ne dit que des photos ont été gardées pour le contrôle. L’identifiant de la tâche est tiré au hasard.
- **Qui la prend** : tout worker, avec carte graphique ou non, où Numba, NumPy et SciPy s’importent et qui déclare au moins 1 536 Mo de mémoire, ce que l’installateur prête à partir de quatre cœurs et de 2,5 Go de mémoire vive. Le calcul se fait sur le processeur, en moins d’une minute sur un cœur rapide et avec 0,9 Go de mémoire au plus, sans prendre le verrou de la carte graphique. Un worker en fait un à la fois, après toutes les autres tâches.
- **Mémoire** : le worker compte la place en slots. Un modèle attend la fin des tuiles qui lui prendraient la mémoire, et les suivantes attendent la fin du modèle.
- **Bail** : 300 s au lieu de 45, pour survivre au redémarrage du site à chaque déploiement, et 15 min en tout. Le worker insiste pour rendre son résultat pendant ce temps.
- **Sans worker** : le site attend deux heures, puis fabrique le modèle lui-même.
- **Mises à jour** : le noyau est l’empreinte de `repeatermesh.py`, pas le numéro de version. Une tâche en attente passe au nouveau code quand le site relève la file.

**Comment le site vérifie le résultat.** Le worker l’envoie par une URL signée pour sa taille exacte (`POST /api/compute/v1/upload`, 2 Mo au plus). Il dit seulement quelles cases d’une grille fine sont dans le répéteur (60 Ko en pratique). La tâche reste « à vérifier » jusqu’au verdict du site, qui recalcule chaque case dont la surface dépend, environ un tiers du travail, et refuse la réponse si une seule diffère. Le site fabrique ensuite les triangles et les couleurs lui-même : rien de ce que publie la carte ne vient du worker. Le calcul donne les mêmes octets sur ARM et sur x86.

**Ce que la tâche rapporte.** Acceptée, 100 points, quel que soit le temps passé et même si le modèle ne ressemble pas assez aux photos mises de côté : c’est alors au propriétaire d’en reprendre. Refusée, elle va à un autre worker, sans faute pour le premier ; après deux échecs, elle s’arrête.

## Faire tourner un worker avec Compose

`worker-install` est la voie normale : il n’utilise pas Compose et reproduit la même isolation. Les fichiers Compose servent aux machines où l’on construit et choisit l’image soi-même, sans provisionnement automatique. Il faut Docker Engine 28 ou plus récent ([notes de version](https://docs.docker.com/engine/release-notes/28/)) et Compose. Un worker doit porter le même code de calcul que le site pour recevoir des tuiles.

Le mode bénévole étant ouvert dans `/admin`, inscrire la machine et lire l’hôte du bucket, puis lancer :

```sh
export BEMESH_WORKER_ORIGIN=https://workers.bemeshlink.app
export BEMESH_WORKER_TOKEN_FILE=/chemin/prive/jeton-worker
umask 077
curl -fsS -X POST -H 'Content-Type: application/json' -d '{"resource":"cpu"}' \
  "$BEMESH_WORKER_ORIGIN/api/compute/v1/enroll" \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["token"])' > "$BEMESH_WORKER_TOKEN_FILE"
chmod 0400 "$BEMESH_WORKER_TOKEN_FILE"
export BEMESH_WORKER_SPACE_HOST="$(curl -fsS "$BEMESH_WORKER_ORIGIN/api/compute/v1/bootstrap" \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["space_host"])')"
export BEMESH_WORKER_UID="$(id -u)" BEMESH_WORKER_GID="$(id -g)"
docker build --target cpu -f deploy/compute/Dockerfile -t bemeshlink-worker:pilot .
docker compose -f deploy/compute/compose.yaml up -d
```

- **Ressources** : 2 CPU au poids le plus bas, 1 088 Mio et 2 slots par défaut (`BEMESH_WORKER_CPUS`, `BEMESH_WORKER_MEMORY`, `BEMESH_WORKER_SLOTS`).
- **Isolation** : le worker n’ouvre aucun port et tourne sans privilèges, avec une racine en lecture seule, sur un réseau interne. Le relais de sortie n’a pas de jeton et autorise uniquement les tunnels TLS vers le domaine des workers et l’hôte exact du bucket. Tester l’isolation sur chaque hôte, notamment l’absence d’accès à la passerelle Docker, aux services privés et au port PostgreSQL. Garder les réseaux d’administration accessibles seulement aux hôtes autorisés.
- **Carte graphique** : construire aussi la cible `gpu` sous le tag `bemeshlink-worker-gpu:pilot`, s’inscrire avec `{"resource":"gpu"}` et ajouter `-f deploy/compute/compose.gpu.yaml` aux commandes Compose (3 Gio de mémoire, 2 slots).
- **Arrêt** : `docker compose -f deploy/compute/compose.yaml down` arrête le worker et son relais.

## Baux, reprises et limites

Un worker a un bail par slot, 32 slots au plus. S’il ne donne plus signe de vie, le bail expire et la tâche retourne dans la file.

| Limite | Valeur |
| --- | --- |
| Tâches simultanées sur la flotte | 8 192 sur processeur, 2 048 sur carte graphique |
| Durée d’un bail | 45 s, renouvelé tous les tiers (15 s) ; 300 s pour un modèle 3D |
| Durée maximale d’une tentative | 5 min pour un histogramme, 15 min pour une tuile ou un modèle 3D, 20 min pour les photos d’un scan ; les autres tâches privées sont [plus haut](#confier-des-tâches-privées-à-une-machine-de-confiance) |
| Tentatives | 3 par cycle, 9 au total, relances manuelles comprises |
| Tâches jamais retentées par un worker | les étapes de l’analyse et les photos : le site les reprend |
| Prises par heure et par worker | 6 000 pour un bénévole, 20 000 pour une machine de confiance |
| Requêtes par minute et par adresse | 240 pour les workers, 90 pour `/admin`, 5 inscriptions |
| Inscriptions par heure, toutes adresses | 60 |

- **Liens signés.** Les entrées sont servies par des URL GET privées, signées pour un objet et pour le temps restant du bail initial. Un lien déjà remis reste utilisable au plus jusqu’à son expiration.
- **Révocation.** Elle coupe immédiatement l’API du worker et libère ses baux.
- **Quarantaine.** Un résultat faux est mis en quarantaine et ne sert pas. Une tâche d’histogramme en quarantaine demande une relance explicite du propriétaire ; une tuile est recalculée par le site.
- **Tâches figées dans le code.** Un worker n’exécute que des catégories et des schémas versionnés définis dans le code, jamais du code reçu.

## Contrôler une carte publiée avec des histogrammes

C’était la première tâche du calcul distribué. Depuis la 2.49, les workers calculent la carte elle-même et ce contrôle n’est plus lancé en production ; il reste disponible à la main. Il découpe la grille publiée en tuiles et fait compter un histogramme par tuile. Le coordinateur recalcule chaque histogramme et vérifie l’agrégat contre le même instantané. Le contrôle se fait après la publication : son échec laisse le rapport en service.

Lancer dans le conteneur de l’origine (`docker exec -it brumesh-origin sh`), qui porte les variables du coordinateur et le rapport national publié :

```sh
report=/srv/brumesh/regions/be/site/report.json
python -m meshinsight.compute enqueue "$report" --public-input > /tmp/compute-manifest.json
python -m meshinsight.compute assemble "$report" /tmp/compute-manifest.json
```

`python -m meshinsight.compute cycle "$report"` fait les deux d’un coup et attend les workers (`--wait`, 1 200 s par défaut). Pour une mesure reproductible, conserver une copie du rapport pendant tout l’essai.

`--public-input` est une attestation du propriétaire que la **grille** est déjà publique. L’outil extrait uniquement les octets de la grille quantifiée. Sans ce drapeau, seuls les workers de confiance peuvent prendre la tâche. La file déduplique chaque unité par empreinte de la grille, indice de tuile et contenu. La première soumission fixe le niveau d’accès et la ressource pour cette unité.

Le client transmet le résultat à l’API avec son bail et le serveur le valide avant de l’écrire dans le bucket. La vérification finale contrôle aussi les empreintes des objets du bucket. Les objets de résultats restés sans référence après une interruption peuvent être expirés avec les entrées, après la fenêtre d’évaluation choisie par le propriétaire. Conserver le manifeste pour faire le lien entre un instantané et son lot.

## Mesurer le découpage de la couverture

`analyze --region-code be --coverage-experiment /chemin/prive/couverture.json` crée un instantané versionné local, en permissions `0600`. Il sert à vérifier, sur une machine de confiance, que la carte découpée est identique à la carte calculée d’un bloc :

```sh
python -m meshinsight.compute compare-tiles /chemin/prive/couverture.json --rows 7 --processes 2
```

Le banc refuse la parité si les cellules, y compris les bordures, ou les métriques du calcul monolithique diffèrent. L’allocation de grille, le maillage, la référence d’encombrement et le centrage des corrections apprises sont calculés sur l’ensemble de la région. Toutes les bandes de lignes partagent ensuite le même modèle, le même réseau principal et les mêmes reliefs, corrections et paramètres de quadrature. Les métriques nationales et les seuils sont réduits à partir des probabilités brutes dans l’ordre global. Les octets arrondis de la carte ne suffisent pas à recalculer ces métriques.

### Mesures du 4 décembre 2026, moteur Python

Ces chiffres datent d’avant le partage de la carte (2.49). Ils ont été relevés sur une copie du 4 décembre, avec le moteur Python et un pas de 5 km.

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

Le rejeu du rapport a retrouvé les octets, les seuils, l’aire et l’espérance monolithiques. Les entrées faisaient 171 703 octets dans le fichier de comparaison. Les indices et valeurs des neuf bandes représentaient 76 754 octets en JSON. Il fallait encore transférer les données et attendre la file sur un VPS : à ce pas de 5 km, la marge de 0,06 s ne justifiait pas de placer la publication sur ce chemin. La carte à pas fin, bien plus lourde, l’a justifié ensuite ([COMMUNITY.md](COMMUNITY.md#la-carte-nationale-calculée-par-la-communauté)).

Sur la même grille, le contrôle d’histogramme donnait le même résultat en local et via deux clients HTTP sur la boucle locale avec un stockage simulé. Le calcul seul prenait 0,28 ms. Les quatre jobs, leurs téléchargements et l’assemblage prenaient 25,8 ms au total, avec 10,0 ms d’attente médiane. Le corps des entrées totalisait 5 208 octets. Les résultats totalisaient 2 193 octets à l’écriture et autant à la lecture par le coordinateur. Ces mesures excluent la latence et la facturation d’un VPS et du stockage : le test local n’a engagé aucune dépense et ne mesure pas un coût.

Pour mesurer entre deux vraies machines, relever l’attente médiane et maximale, le temps de calcul, les octets de chaque direction et le délai jusqu’à l’assemblage. Le coût marginal observé s’obtient en additionnant les heures facturées du VPS, les opérations et les octets facturables du stockage selon le contrat existant.

## Retour arrière

**Tout calculer sur le site, en gardant `/admin`.** Fermer le mode bénévole et mettre les deux files en pause dans `/admin` suffit : l’analyse se passe alors des workers, après une minute d’attente au plus pour chaque tâche privée. `BEMESH_COMPUTE_COVERAGE=0` arrête le seul partage de la carte.

**Retirer le coordinateur.** Attention : `/admin` disparaît avec lui, donc aussi les demandes du support et celles de « Mon nœud » que l’éditeur y traite.

1. Dans `/admin`, fermer le mode bénévole et mettre les files en pause, puis arrêter les workers.
2. Mettre `BEMESH_COMPUTE_ENABLED=0` et recréer le conteneur de l’origine. Les chemins de rapport et de collecte suivent leur cycle habituel.
3. Retirer la route du tunnel réservée aux workers.

Les tables et les objets restent disponibles pour vérification ou réactivation. Après export et décision de purge, le schéma PostgreSQL à retirer est `bemesh_compute` et les objets sont sous `compute/v1/` dans le bucket du calcul.

## Pourquoi une file maison plutôt que Procrastinate

Procrastinate fournit les files, les verrous, la concurrence et les signaux de vie. Sa reprise des tâches abandonnées demande une tâche périodique ([documentation](https://github.com/procrastinate-org/procrastinate/blob/main/docs/howto/production/retry_stalled_jobs.md)), et son worker standard passe par PostgreSQL. Une passerelle resterait nécessaire pour les jetons, les baux par tentative et la vérification des résultats.

Le coordinateur réutilise donc le connecteur PostgreSQL du projet et une transaction à verrou consultatif, avec un schéma indépendant. SQLite sert aux répétitions sur une seule machine. Les transactions de réservation et de validation sont courtes, et les transferts HTTP ont lieu hors transaction.
