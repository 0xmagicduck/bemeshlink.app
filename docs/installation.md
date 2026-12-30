# Installer et utiliser BeMeshLink

Ce guide mène d'une machine vide à un tableau de bord à jour : installation, première collecte, configuration, sources de paquets, exécution régulière. Il s'adresse à qui veut faire tourner sa propre instance, sur un ordinateur ou un petit serveur. Il liste aussi toutes les commandes et les variables d'environnement utiles.

Le produit s'appelle BeMeshLink. Le paquet Python et la commande s'appellent `meshinsight` ; une fois le paquet installé, `bemeshlink` est un second nom de la même commande.

Pour consulter le réseau belge, rien à installer : ouvrez [bemeshlink.app](https://bemeshlink.app).

## Ce qu'il faut

- **Python 3.10 ou plus récent.** Le cœur n'utilise que la bibliothèque standard, sans NumPy : aucune dépendance à installer.
- **Git**, pour récupérer le dépôt.
- **Un accès internet**, pour la source de paquets et le fond de carte.
- **Un navigateur récent.** Node.js n'est utile que pour modifier le tableau de bord (voir [CONTRIBUTING.md](../CONTRIBUTING.md)).

Une carte graphique, PostgreSQL ou Docker ne sont pas nécessaires. La base locale est un fichier SQLite.

## Première exécution

```bash
git clone https://github.com/0xmagicduck/bemeshlink.app.git
cd bemeshlink.app
python3 -m meshinsight run --out site      # collecte + analyse + rendu
```

Sans configuration, l'instance suit Bruxelles (18 km autour du centre) et lit les paquets bruts d'[ON8AR](https://analyzer.on8ar.eu), une instance CoreScope. **Il faut une clé de son opérateur**, dans la variable `MESHINSIGHT_ON8AR_KEY` : sans elle, rien ne lui est demandé. Voir [Sources de paquets](#sources-de-paquets) pour lire autre chose. La première collecte remonte 24 h de paquets et 72 h d'annonces (`--backfill-hours`, `--advert-backfill-hours`). Les suivantes ne récupèrent que la nouveauté.

Deux dossiers apparaissent, ignorés par git :

| Dossier | Contenu |
|---|---|
| `data/` | `mesh.db`, le magasin SQLite : paquets, réceptions, nœuds et historique des analyses. Gardez-le : les résultats s'appuient sur l'historique accumulé, pas seulement sur la dernière fenêtre |
| `site/` | Le site publié : `index.html` (français), `index.nl.html`, `index.en.html`, `report.json`, `alerts.json`, `history.json`, `packets.json`, `openapi.json`, la page API, la page de confidentialité et `vendor/`. `analyze` le réécrit à chaque passage |

## Voir le résultat

```bash
python3 -m http.server -d site 8000        # puis http://localhost:8000
```

Ouvrez la page en http(s). Ouverte directement depuis le disque (`file://`), elle affiche les chiffres, mais la carte ne se charge pas (« La carte n'a pas pu être chargée »).

Pour avoir en plus l'API, le serveur MCP et le flux en direct :

```bash
python3 -m meshinsight serve --live-db data/mesh.db     # http://127.0.0.1:8081
```

Sans `--live-db`, `serve` publie le tableau de bord, l'API et le MCP, mais ni le flux en direct ni la page « Mon nœud » (`/noeud`). Le flux n'avance que si un collecteur tourne (`live` ou des `collect` réguliers). `serve` relit le rapport dès qu'une analyse le remplace. Voir [api.md](api.md).

`serve` n'écoute que sur la machine locale. Pour publier l'instance, placez devant lui un proxy HTTPS comme Caddy ou nginx plutôt que de changer `--host`.

### Ce que contient la page

Le tableau de bord est une application React compilée (`frontend/`). La page embarque ses styles et les données. L'application et ses traductions, les polices, les grilles lourdes, MapLibre GL JS et PMTiles sont dans `vendor/`, à côté d'elle : copiez toujours le dossier `site/` entier.

La seule ressource externe est le fond de carte. Sans fond local, la carte charge les tuiles OpenStreetMap en ligne, et le navigateur du visiteur leur envoie son adresse IP. Pour l'éviter, construisez le fond vectoriel belge :

```bash
scripts/build_basemap.sh /srv/basemap      # CLI pmtiles et curl, 100 à 200 Mo
```

Le script écrit `belgium.pmtiles` (extrait [Protomaps](https://protomaps.com), données OpenStreetMap) et les polices des noms de lieux. Servez ce dossier sous `/tiles/`, à côté de la page, par un serveur qui accepte les requêtes partielles (`Range`), comme Caddy. `python3 -m http.server` ne les accepte pas, et `meshinsight serve` ne sert pas `/tiles/`.

## Au quotidien

```bash
python3 -m meshinsight run --out site                # toutes les 10 à 15 minutes : seulement la nouveauté
python3 -m meshinsight analyze --out site            # réanalyse sans collecter
python3 -m meshinsight analyze --window-hours 6      # fenêtre plus courte que les 24 h habituelles
python3 -m meshinsight status                        # état du magasin
python3 -m meshinsight locate "bru"                  # position probable des répéteurs, dans ce terminal seulement
python3 -m meshinsight live                          # collecte continue, pour le flux en direct
```

Une analyse dont la fenêtre n'est pas de 24 h n'ajoute rien à l'historique des liens dont se nourrit la couche apprise : gardez les autres durées pour des essais.

### Automatisation

Trois façons de lancer `run` régulièrement sur votre machine :

- **cron** : `*/15 * * * * /chemin/bemeshlink.app/scripts/run.sh`. Le script prend `config.json` s'il existe, saute un passage si le précédent tourne encore et écrit son journal dans `data/run.log` (2 000 dernières lignes).
- **systemd** : copiez `deploy/meshinsight.service` et `deploy/meshinsight.timer` dans `~/.config/systemd/user/`, adaptez `WorkingDirectory` et `ExecStart`, puis lancez `systemctl --user enable --now meshinsight.timer`. L'analyse passe toutes les 15 minutes.
- **collecte continue** : `scripts/live.sh`, ou l'unité `deploy/meshinsight-live.service` à adapter de même. Lancez alors `analyze` au lieu de `run` à intervalle régulier : les deux collecteurs partageraient le même curseur.

Une installation locale a son propre magasin, indépendant de celui de production.

Le site national [bemeshlink.app](https://bemeshlink.app) tourne autrement : un VPS porte le site, la collecte et le calcul national, la base PostgreSQL est chez PlanetScale à Francfort, les fichiers et les sauvegardes sont dans R2, l'entrée publique passe par Cloudflare Tunnel, et un worker GPU reste à la maison. Voir le [guide du VPS](../deploy/vps/README.md) et celui du [lanceur et de la configuration](../deploy/home/README.md). Les anciennes adresses GitHub Pages redirigent vers la carte Belgique.

### Sauvegarder et restaurer le magasin

```bash
python3 -m meshinsight snapshot data/snapshots/2026-12-30                        # un dossier neuf par archive
python3 -m meshinsight --db data/relu.db restore data/snapshots/2026-12-30       # vers un fichier qui n'existe pas encore
```

L'archive est une copie SQLite cohérente, compressée, avec un manifeste (empreinte SHA-256, taille, nombre de lignes). `restore` vérifie tout avant d'écrire et refuse de remplacer une base existante. `snapshot` ne lit que SQLite : pour PostgreSQL, utilisez `pg_dump`.

### Reprendre l'historique

```bash
python3 -m meshinsight backfill --since 2026-12-01T00:00:00Z --until 2026-12-02T00:00:00Z
python3 -m meshinsight memory-rebuild --days 7       # recompte la mémoire des liens du résolveur
python3 -m meshinsight learn-history                 # rejoue les jours stockés pour la couche apprise
```

`backfill` lit une instance CoreScope (`--url`, ON8AR par défaut) par tranches de 6 h, et reprend où il s'était arrêté si vous relancez la même commande. La collecte suivante efface ce qui dépasse `retention_days` (7 jours par défaut) : augmentez cette valeur, ou mettez `null`, **avant** de reprendre un historique plus ancien.

## Configurer

Partez de l'exemple, ignoré par git une fois renommé :

```bash
cp config.example.json config.json
python3 -m meshinsight --config config.json run --out site
```

**Les options globales se placent avant la sous-commande** : `python3 -m meshinsight --config config.json --db data/mesh.db analyze --out site`.

| Option globale | Défaut | Rôle |
|---|---|---|
| `--config` | aucune | Fichier JSON qui remplace les valeurs par défaut de `meshinsight/config.py` |
| `--db` | `data/mesh.db` | Magasin de paquets. Le dossier est créé au besoin |
| `--quiet` | non | Moins de messages |

N'écrivez que ce que vous changez. Un objet (`{…}`) complète les valeurs par défaut ; une liste, comme `sources`, les remplace en entier. Un fichier `--config` introuvable arrête la commande.

### Les réglages principaux

| Clé | Défaut | Rôle |
|---|---|---|
| `region` | Bruxelles, 18 km | Zone analysée : `name`, `lat`, `lon`, `radius_km`. Un nœud sans position est rattaché par son nom (`name_tokens`) ; `exclude_prefixes` écarte des noms. Hors de Bruxelles, remplacez aussi `name_tokens`, dont la liste par défaut est bruxelloise |
| `sources` | ON8AR | D'où viennent les paquets, voir [Sources de paquets](#sources-de-paquets) |
| `window_hours` | 24 | Fenêtre d'analyse |
| `retention_days` | 7 | Durée de garde des paquets et réceptions, `null` pour tout garder. Les annonces signées restent 60 jours |
| `ciphertext_days` | `null` | Durée de garde du contenu des paquets chiffrés ; `null` : aussi longtemps que le paquet |
| `radio` | SF 8, 62,5 kHz, CR 8 | Réglage LoRa du réseau. Les réceptions faites sur un autre réglage sont écartées |
| `workers` | automatique | Processus de calcul, voir [performances.md](performances.md) |
| `weights` | somme 100 | Poids des piliers du score, voir [score.md](score.md) |
| `radio_model`, `localization`, `liveness` | voir `config.py` | Modèles, voir [methode.md](methode.md) et [architecture.md](architecture.md) |
| `learned` | active | Couche apprise (`enabled`, `remote`…), voir [modele-production.md](modele-production.md) |
| `planner` | voir `config.py` | Planificateur : pas de la grille, seuil de lien, hypothèses d'antenne |
| `terrain_file`, `clutter_file`, `landscape_file` | automatique | Grilles de relief et de bâti, voir [terrain.md](terrain.md) |
| `wardrive` | zone de 200 km | Relevés de terrain, voir [wardriving.md](wardriving.md) |
| `tropo`, `sky`, `channels`, `repeaters` | désactivés | Pages facultatives, voir [tableau-de-bord.md](tableau-de-bord.md) |
| `private_observers` | désactivé | Pilote à part (`private-observers.example.json`), voir [observateurs-prives.md](observateurs-prives.md) |
| `privacy`, `legal` | voir `config.py` | Droits des nœuds et mentions légales. Remplissez `legal` avant d'ouvrir un site au public : une valeur vide laisse un repère « à compléter » sur la page de confidentialité |
| `assistant`, `support`, `team` | actifs, sans effet au départ | Merle attend une clé Anthropic, les demandes des visiteurs attendent `/admin` : voir [assistant.md](assistant.md) et [support.md](support.md) |

### Analyser une zone belge

`analyze --region-code be` prend la Belgique entière, sans écrire de zone à la main. Les régions et les provinces ont chacune leur code :

- **Régions** : `be-bru` (Bruxelles), `be-vlg` (Flandre), `be-wal` (Wallonie).
- **Provinces flamandes** : `be-van` (Anvers), `be-vbr` (Brabant flamand), `be-vov` (Flandre orientale), `be-vwv` (Flandre occidentale), `be-vli` (Limbourg).
- **Provinces wallonnes** : `be-wbr` (Brabant wallon), `be-wht` (Hainaut), `be-wlg` (Liège), `be-wlx` (Luxembourg), `be-wna` (Namur).

`run` n'a pas cette option : lancez `collect`, puis `analyze --region-code be --out site`. Pour plusieurs zones à partir d'une seule collecte, donnez à chacune sa base d'état et la base commune en lecture : `--db data/be-vbr.db analyze --region-code be-vbr --observations-db data/mesh.db --out site-vbr`.

## Extras facultatifs

Chaque extra ajoute une fonction ou de la vitesse. Sans lui, la commande concernée le dit ou garde le calcul en Python pur. Installez-les dans un environnement virtuel, depuis le dépôt :

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[mqtt,fast]'
```

| Extra | Installe | Sert à |
|---|---|---|
| `mqtt` | paho-mqtt | Lire un broker `meshcoretomqtt` (`mqtt`, sources `mqtt` de `live`), pilote « Observateurs privés » |
| `companion` | meshcore | Faire de votre radio compagnon un observateur |
| `push` | pywebpush | Notifications Web Push de `serve`, et `push-keys` |
| `fast` | NumPy, SciPy, XGBoost | Calcul sur tableaux, sur le processeur |
| `gpu` | le même, plus CuPy (CUDA 12) | Calcul sur une carte NVIDIA |
| `radio-fast` | Numba | Modèle radio et forêt de la couche apprise compilés, sur le processeur |
| `postgres` | psycopg | PostgreSQL au lieu de SQLite |
| `scan` | pycolmap, ONNX Runtime, Pillow, NumPy, SciPy, Numba | Fabriquer le modèle 3D d'un répéteur à partir de photos (`scans`) |
| `assistant` | anthropic, fastembed (Python 3.11 ou plus récent) | Merle, l'assistant du site |

Dès que NumPy est présent, quel que soit l'extra qui l'apporte, les calculs lourds passent sur tableaux et la carte de couverture devient plus fine. Voir [performances.md](performances.md).

## Sources de paquets

Toutes les sources alimentent le même magasin et se complètent. Une réception que deux sources apportent (même paquet, même observateur, même chemin, même sens) n'est comptée qu'une fois : la seconde copie remplit seulement ce qui manquait à la première (SNR, RSSI, radio). `observer_sources` garde qui a fourni quel observateur, et `meta.sources` du rapport le résume.

### Dépendre moins d'ON8AR

```bash
# 1. sans l'annuaire ON8AR : les identités viennent uniquement des annonces signées
python3 -m meshinsight collect --no-seed

# 2. un broker MQTT meshcoretomqtt (extra mqtt)
MESHINSIGHT_MQTT_PASSWORD=… python3 -m meshinsight mqtt --host broker.example --user moi --tls --port 8883

# 3. votre propre radio compagnon comme observateur (extra companion)
python3 -m meshinsight companion --port /dev/ttyUSB0 --lat 50.85 --lon 4.35

# 4. n'importe quel journal brut, une ligne JSON par réception
python3 -m meshinsight import capture.jsonl --observer mon-noeud
```

- **`mqtt`** : sans `--host`, la commande vise le broker de BeMeshLink (`mqtt.bemeshlink.app`, WebSocket sur TLS), qui demande un compte. Avec `--host`, le port vaut 1883 si vous ne le donnez pas, même avec `--tls` ; il vaut 443 avec `--tls` et `--websocket-path`.
- **`companion`** : `--port` pour l'USB, `--host` pour une radio en Wi-Fi (port 5000), `--ble` pour le Bluetooth.
- **`import`** : le paquet se lit dans `raw`, `raw_hex`, `hex` ou `payload` ; l'heure dans `timestamp`, `ts` ou `time` ; l'observateur dans `observer`, `observer_id` ou `origin_id`. `snr`, `rssi`, `lat`, `lon`, `observer_name`, `iata`, `radio` et `direction` sont facultatifs. Une heure sans fuseau est lue comme l'heure locale, une heure absente ou illisible devient l'heure de l'import. L'analyse porte sur les dernières 24 h : une capture plus ancienne entre dans le magasin sans apparaître dans le rapport.

Un observateur placé là où le tableau de bord signale un « observateur le plus sollicité », ou des répéteurs entendus par un seul observateur, améliore directement la vivacité et le modèle de signal.

### Les conditions d'ON8AR

L'opérateur d'ON8AR paie seul son serveur. bemeshlink.app le lit à ses conditions :

- une clé personnelle, et un seul serveur qui collecte ;
- une requête par minute au plus, uniquement pour les nouveaux paquets ;
- « Données : ON8AR », avec le lien, sur la carte et l'accueil ;
- le prévenir avant toute nouvelle utilisation importante de ses données.

Le code impose le rythme, la clé et l'absence d'annuaires, même si `config.json` dit autre chose. Le repos d'une minute se compte par processus : ne lancez pas `run`, `collect` ou `backfill` à côté de `live`. La clé vaut pour bemeshlink.app seulement. Pour votre propre instance, demandez-lui la vôtre. `backfill` relit de l'historique : ce n'est pas un nouveau paquet, demandez-lui d'abord.

### Déclarer ses sources dans la configuration

Pour ajouter une source ou désactiver ON8AR, modifiez `sources`. L'ordre est celui de la confiance : quand deux sources décrivent le même observateur ou le même nœud, la première l'emporte. `config.example.json` donne les entrées connues, toutes désactivées (`"enabled": false`) sauf ON8AR.

- **`corescope`** : une instance CoreScope (`url`, `page_size`, `api_key_env`, `gap_s`, `interval_s`, `timeout_s`, `observers`, `seed_nodes`), lue par `collect`, `run` et `live`. Pendant la collecte continue, chaque source a son propre rythme (5 minutes par défaut) et attend de plus en plus longtemps après une panne (15 minutes au plus, 2 minutes pour la première source), sans ralentir les autres. `gap_s` est le repos minimal entre deux requêtes (60 s par défaut, à baisser seulement pour votre propre serveur). `api_key_env` nomme la variable d'environnement qui contient la clé, envoyée dans l'en-tête `Authorization: Bearer`. `observers` et `seed_nodes` à `false` se passent des deux annuaires. Après un refus (401 ou 403), rien n'est demandé pendant une heure.
- **`mqtt`** : un broker `meshcoretomqtt`, lu par `live` seulement (`host`, `port`, `tls`, `websocket_path`, `topics`, `username` ou `username_env`, `password_env`). Le mot de passe vient toujours d'une variable d'environnement ; si elle est vide, la source est laissée de côté et le journal le dit. La clé publique du sujet dit qui a entendu le paquet, jamais le contenu du message. Une horloge d'observateur fausse est remplacée par l'heure d'arrivée. Les radios du pilote « Observateurs privés » sont écartées.
- **`meshcore_map`** : la carte publique MeshCore, lue par `map-sync`. Lancez cette commande une fois par jour, pas plus : le fichier pèse 20 Mo. Seules les annonces signées et valides de répéteurs et de salons situés en Belgique sont gardées. Le rapport liste alors dans `unheard` ceux qu'aucun observateur n'a identifiés. Un répéteur qui ne relaie qu'avec des hachages d'un octet peut y figurer alors qu'il fonctionne.

Demandez l'accord de l'opérateur avant d'activer sa source : la page « Vie privée » la nomme alors d'elle-même (`label`, `link`, `controller`). LetsMesh ne se lit qu'avec un compte d'abonné et un accord écrit.

## Toutes les commandes

`python3 -m meshinsight <commande> --help` donne les options de chacune.

### Collecter

| Commande | Rôle |
|---|---|
| `run` | `collect` puis `analyze` : le point d'entrée de cron et de systemd |
| `collect` | Lit une fois les sources CoreScope. `--no-seed` se passe de leur annuaire, `--no-verify` saute la vérification des signatures Ed25519 |
| `live` | Collecte en continu les sources `corescope` et `mqtt`. `--interval`, `--duration` |
| `backfill` | Rattrape l'historique d'une instance CoreScope par tranches de 6 h (`--since` et `--until` obligatoires) |
| `mqtt` | Écoute un seul broker `meshcoretomqtt` |
| `companion` | Écoute votre radio compagnon. `--publish` l'envoie au broker du pilote privé |
| `import` | Importe un journal JSONL |
| `map-sync` | Lit une fois la carte publique MeshCore |

### Analyser

| Commande | Rôle |
|---|---|
| `analyze` | Analyse le magasin et écrit le site. `--out`, `--window-hours`, `--workers`, `--region-code`, `--observations-db`, `--terrain`, `--clutter`, `--wardrive-db` |
| `locate` | Affiche la position estimée des répéteurs, ici seulement : le rapport ne contient jamais ces coordonnées |
| `memory-rebuild` | Recompte la mémoire des liens du résolveur (`--days`, 1 à 30) |
| `learn-history` | Rejoue les jours stockés pour l'historique des liens de la couche apprise |
| `terrain`, `clutter` | Mettent en cache le relief et le bâti d'une région, voir [terrain.md](terrain.md) |
| `scans` | Fabrique les modèles 3D en attente (`--repeaters-db` obligatoire), voir le [guide du lanceur](../deploy/home/README.md#scans-3d) |

### Servir

| Commande | Rôle |
|---|---|
| `serve` | Tableau de bord, API JSON, OpenAPI et MCP sur `http://127.0.0.1:8081`. Chaque page facultative a son option `--…-db` |
| `mcp` | Serveur MCP sur l'entrée standard (`--report`), voir [api.md](api.md) |
| `push-keys` | Crée la paire de clés VAPID des notifications : écrit la clé privée dans un fichier neuf, affiche la publique |
| `assistant` | Gère Merle : `status`, `index`, `insights`, `eval`, `pause`, `resume`, voir [assistant.md](assistant.md) |

### Entretenir le magasin et les données personnelles

| Commande | Rôle |
|---|---|
| `status` | Compte les paquets, réceptions, observateurs, nœuds et analyses |
| `snapshot`, `restore` | Archivent et relisent le magasin SQLite |
| `node` | Droits d'un nœud : `block`, `unblock`, `erase`, `export`, `list`, `run-queue`. Sans `--yes`, `block`, `unblock` et `erase` disent seulement ce qu'ils feraient |
| `channel` | Retire des messages de canal, par la référence que montre la page Canaux (`withdraw`) |
| `wardrive-import` | Importe des relevés MeshMapper |
| `wardrive-export` | Exporte le jeu de données privé (`--out` obligatoire), voir [wardriving.md](wardriving.md) |
| `wardrive-mine`, `wardrive-erase` | Donnent ou effacent tout ce qu'une personne a envoyé (`--contributor` ou `--contact`). `wardrive-erase` ne fait que compter sans `--yes` |

### Pilote « Observateurs privés »

| Commande | Rôle |
|---|---|
| `private-ingest` | Range les messages du broker privé dans `private.db` |
| `private-compare` | Compare ON8AR seul à ON8AR et aux observateurs privés |

Les deux refusent de tourner tant que `private_observers.enabled` vaut `false`. Voir [observateurs-prives.md](observateurs-prives.md).

### Calcul communautaire : `python3 -m meshinsight.compute`

Ces commandes ne servent qu'à une instance qui ouvre le [calcul communautaire](../deploy/compute/README.md). Sa file vit dans PostgreSQL (`MESHINSIGHT_POSTGRES_DSN`) ou, pour un essai, dans le fichier SQLite de `BEMESH_COMPUTE_SQLITE`.

| Commande | Rôle |
|---|---|
| `migrate` | Crée ou met à jour les tables de la file |
| `migrate-community` | Prépare les classements (`--wardrive-db` pour celui du wardriving) |
| `maintain` | Expire les baux et oublie les vieilles tuiles que personne n'a créditées. Avec `--config`, applique aussi `compute.retention_days` |
| `ranking-hide` | Retire quelqu'un des classements publics, à sa demande (`--show` pour annuler) |
| `cycle` | Contrôle qualité : envoie la grille nationale publiée, attend les workers et vérifie leurs réponses |
| `enqueue`, `assemble` | Les deux moitiés du même contrôle, à lancer séparément |
| `compare-tiles` | Compare la carte découpée en tuiles à la carte d'un seul bloc, sur un fichier de `analyze --coverage-experiment` |

`python3 -m meshinsight.landscape` construit la grille de relief et de bâti belge, voir [terrain.md](terrain.md).

## Variables d'environnement

Aucune n'est obligatoire. Les mots de passe et les jetons passent par ces variables ou par des fichiers, jamais par la configuration.

| Variable | Défaut | Rôle |
|---|---|---|
| `MESHINSIGHT_WORKERS` | 0 (automatique) | Processus de calcul, après `--workers` et la clé `workers` |
| `MESHINSIGHT_ACCEL` | `auto` | Moteur de calcul : `auto`, `gpu`, `cpu` ou `off` |
| `MESHINSIGHT_GPU_LOCK` | `/tmp/meshinsight-gpu.lock` | Verrou qui fait passer les cartes de plusieurs processus l'une après l'autre |
| `MESHINSIGHT_LOG_TIMINGS` | non | `1` : écrit la durée de chaque étape dans le journal |
| `MESHINSIGHT_PLANNER_REMOTE`, `MESHINSIGHT_STAGES_REMOTE` | calcul sur place | Envoient des étapes à d'autres machines, voir [performances.md](performances.md) |
| `MESHINSIGHT_MQTT_USER`, `MESHINSIGHT_MQTT_PASSWORD` | aucun | Compte de la commande `mqtt`. Une source `mqtt` nomme ses propres variables (`username_env`, `password_env`) |
| `MESHINSIGHT_PRIVATE_MQTT_PASSWORD` | aucun | Mot de passe du broker du pilote privé, sauf autre nom dans `broker.password_env` |
| `MESHINSIGHT_MCP_TOKEN` | aucun | Jeton exigé des clients MCP distants |
| `MESHINSIGHT_MCP_RATE_PER_MINUTE` | 180 | Requêtes MCP par client et par minute |
| `MESHINSIGHT_LIVE_POLL_SECONDS` | 1 | Fréquence de lecture du flux en direct, 60 au plus |
| `MESHINSIGHT_LIVE_MAX_STREAMS` | 200 | Flux en direct ouverts en même temps |
| `MESHINSIGHT_REGIONAL_HEALTH_MAX_AGE_SECONDS` | 3600 | Âge du rapport au-delà duquel `/healthz` répond 503. Cette route demande `serve --public-origin` |
| `MESHINSIGHT_WARDRIVE_KEYS` | aucune | Clés individuelles d'envoi, `nom=clé` séparées par des virgules, 16 caractères au moins par clé |
| `MESHINSIGHT_VAPID_PUBLIC`, `MESHINSIGHT_VAPID_PRIVATE`, `MESHINSIGHT_VAPID_SUBJECT` | aucun | Obligatoires toutes les trois avec `serve --push-origin` |
| `MESHINSIGHT_POSTGRES_DSN`, `MESHINSIGHT_POSTGRES_ROOT` | SQLite | PostgreSQL pour les bases rangées sous ce dossier (`<dossier>/data/mesh.db`…) |
| `MESHINSIGHT_ANTHROPIC_KEY_FILE` | `/etc/brumesh/anthropic.key` | Fichier de la clé de Merle. `ANTHROPIC_API_KEY` ne compte que si la configuration contient `"assistant": {"enabled": true}` |
| `MESHINSIGHT_EMBED_CACHE` | cache de fastembed | Dossier du modèle de recherche de Merle |
| `BEMESH_FEEDBACK`, `BEMESH_IMAGES` | non | `1` : `analyze --region-code be` ajoute au menu les pages « Idées et bugs » et « Partager une image », que `serve` publie avec `--feedback-db` et `--images-db` (sans effet sur le menu d'une autre zone) |
| `BEMESH_FEEDBACK_ADMIN_TOKEN` | aucun | Jeton du propriétaire pour ces pages et celle des répéteurs, 24 caractères au moins. Sans lui (ou, à défaut, `BEMESH_COMPUTE_ADMIN_SECRET`), « Idées et bugs » et « Partager une image » restent fermées |

Les autres variables sont décrites avec ce qu'elles règlent :

- `BEMESH_IMAGES_S3_*`, `BEMESH_SCAN_S3_*`, `MESHINSIGHT_SCAN_NETWORK` et les fichiers de clés des demandes de visiteurs : [guide du lanceur](../deploy/home/README.md) ;
- `BEMESH_COMPUTE_*`, `BEMESH_PUBLIC_WORKERS`, `BEMESH_WARDRIVE_*` : [calcul communautaire](../deploy/compute/README.md) et [ses classements](../deploy/compute/COMMUNITY.md) ;
- `BEMESH_WORKER_*` : [installer un worker](../deploy/compute/COMMUNITY.md#installer-un-worker-bénévole).

## En cas de problème

| Ce que vous voyez | Cause probable |
|---|---|
| « All enabled packet feeds failed » | Aucune source `corescope` active n'a répondu |
| La carte ne se charge pas | La page est ouverte depuis le disque (`file://`), ou `vendor/` manque à côté d'elle |
| Un rapport vide | Aucune réception dans les dernières 24 h (`status` le dit), une zone dont `region` ne contient aucun nœud, ou des sources `mqtt` seules, que `run` ne lit pas : utilisez `live`, puis `analyze` |
| « --config: No such file or directory » | Le chemin donné n'existe pas. `--config` se place avant la sous-commande |
| `restore` ou `snapshot` échoue sur un fichier existant | Les deux refusent d'écraser : donnez un nouveau chemin |

La version installée et l'historique des versions sont dans [CHANGELOG.md](../CHANGELOG.md). Pour signaler un problème, voir [CONTRIBUTING.md](../CONTRIBUTING.md).
