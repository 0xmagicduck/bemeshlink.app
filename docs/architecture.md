# Architecture de meshinsight

Ce document sert de carte pour s'orienter dans le code. Les choix de modélisation (pourquoi tel modèle, avec quelles hypothèses) sont expliqués dans le [README](../README.md). Les conventions de contribution se trouvent dans [CONTRIBUTING.md](../CONTRIBUTING.md).

## Vue d'ensemble

```
 sources/                 store.py                analysis.py               cli.py: cmd_analyze
┌───────────────┐       ┌─────────────┐        ┌──────────────────┐       ┌────────────────────────┐
│ CoreScope     │       │ SQLite      │        │ Analyzer.run()   │       │ report.json            │
│ MQTT          │ hex → │ packets     │ ─────→ │  modèles         │ ────→ │ index.html (fr)        │
│ compagnon     │       │ observations│        │  spécialisés     │ dict  │ index.nl.html, .en.html│
│ JSONL         │       │ nodes …     │ ←───── │  persist()       │       │ api*.html, openapi.json│
└───────────────┘       └─────────────┘ mémoire└──────────────────┘       │ history/packets/alerts │
       decoder.py (hachage vérifié)            (scores, liens, séries)    └───────────┬────────────┘
                                                                                      │
                                                                       api.py (HTTP) · mcp.py (stdio/HTTP)
```

1. **Ingestion.** Chaque source fournit des paquets bruts en hexadécimal. `decoder.py` les décode et recalcule le hachage MeshCore : un paquet dont le hachage ne correspond pas est rejeté. Une transmission devient **un paquet** plus **N observations** (une par observateur, avec SNR, RSSI et chemin). Une réception apportée par deux sources (même paquet, observateur, chemin et sens) n'est stockée qu'une fois ; chaque source garde son curseur.
2. **Magasin.** `store.py` conserve la preuve radio brute dans SQLite. Tables principales : `packets`, `observations`, `observers`, `nodes`, `adverts`, `cursors`, et pour les droits sur un nœud `blocked` (clés masquées) et `privacy_requests`. L'état accumulé d'une analyse à l'autre est dans `runs`, `node_history`, `hourly`, `model_state`, `link_memory`, `link_days` et `ingest_stats`. `observer_sources` retient quelle source a fourni quel observateur.
3. **Analyse.** `parallel.py` répartit les résolutions par paquet, les évaluations des candidats du planificateur et les lots de couverture CPU dans des processus `spawn` ; seuls les modèles nécessaires y sont copiés, jamais le magasin SQLite. Les résultats reviennent dans leur ordre initial. `workers`/`--workers`/`MESHINSIGHT_WORKERS` règlent le nombre de processus (`0` automatique, `1` séquentiel).

    `Analyzer.run()` enchaîne les étapes, chacune chronométrée dans `report["meta"]["timings"]` : `load → localization → resolve → evidence → liveness → topology → signal → radio → link_history → learned → wardrive → planner → coverage → report_observers → report → history → health → prefixes → packets → assurance` (quand une étape tourne sur une autre machine, celle-ci avance la suivante : sa part de `localization`, `report_observers`, les diagnostics « sans cet observateur », pendant `wardrive`, et `coverage` pendant `planner` ; sur PostgreSQL, `history` se calcule dans un processus à part dès les positions connues, et sa durée ne compte que l’attente). Ensuite, `persist()` réécrit dans le magasin les scores, les références horaires, la mémoire des liens du résolveur, l'état de la couche apprise, son registre d'entraînements (`model_registry`) et les pings prospectifs (`wardrive_prospective`) : **les résultats dépendent de l'historique accumulé, pas seulement de la fenêtre courante.**
4. **Sortie.** `cmd_analyze` prépare tous les fichiers dans un dossier temporaire, puis les échange atomiquement avec `--out`. Un lecteur ne voit jamais un site à moitié écrit.
5. **Service.** `api.py` et `mcp.py` sont des vues en lecture seule sur un `report.json` publié. Ils le relisent quand le collecteur le remplace. Seule exception : l'API reçoit les envois de wardriving dans une base séparée, `wardrive.db`, que `analyze` lit ensuite à côté de `mesh.db`.

## Principes transversaux

- **Bibliothèque standard uniquement** pour le cœur. Les extras (`mqtt`, `companion`, `push`) sont importés paresseusement.
- **Le temps est une entrée.** L'analyseur reçoit `now`. Pour rejouer un magasin hors ligne, passez `now = max(observations.ts)`.
- **La vivacité se mesure en exposition des observateurs**, pas en heures murales : un répéteur n'est pas « en panne » parce que l'observateur qui l'entendait s'est tu.
- **Le rapport est un contrat.** `schema_version` (actuellement 2) change seulement en cas d'incompatibilité. Le tableau de bord, l'API et le MCP lisent tous le même dictionnaire.
- **Le tableau de bord ne dépend d'aucun tiers** : une page HTML avec le rapport, et ses scripts dans `vendor/`, utilisable hors ligne (PWA).

## Carte des modules

### Ingestion et stockage

| Module | Rôle |
|---|---|
| `decoder.py` | Format filaire MeshCore : en-tête, transport, chemins de 1 à 3 octets, ADVERT, TRACE, CONTROL, hachage de paquet |
| `ed25519.py` | Vérification Ed25519 (RFC 8032) en Python pur, pour les signatures des annonces |
| `store.py` | Magasin SQLite (WAL), dédoublonnage, curseurs, rétention |
| `sources/corescope.py` | Une instance CoreScope (par ex. ON8AR) comme flux de paquets bruts, avec rattrapage par tranches |
| `sources/mqtt.py` | Broker `meshcoretomqtt` (extra `mqtt`), en commande `mqtt` ou comme source lue par `live` |
| `sources/meshcore_map.py` | Répéteurs belges annoncés sur la carte publique MeshCore (`map-sync`, une fois par jour, désactivé par défaut), pour la section `unheard` du rapport |
| `sources/companion.py` | Votre radio compagnon comme observateur (extra `companion`) ; avec `--publish`, vers le broker privé du pilote « Observateurs privés » |
| `sources/jsonl.py` | Journaux JSON ligne par ligne, de n'importe quel outil de capture |
| `sources/common.py` | Fonctions partagées par les collecteurs de flux |
| `archive.py` | Instantanés SQLite cohérents, avec somme de contrôle et restauration testée |
| `database.py` | PostgreSQL pour les bases applicatives, sous une racine configurée explicitement ; `Pool` garde quelques connexions ouvertes pour une base que beaucoup de pages interrogent à la fois (support) |

### Modèles

| Module | Rôle |
|---|---|
| `analysis.py` | Orchestrateur : vivacité, topologie, temps d'antenne, collisions, piliers du score, constats, assemblage du rapport |
| `resolve.py` | Résolution probabiliste des sauts sur l'arbre de propagation de chaque flood (marginales, paires, chemin conjoint, mémoire des liens) |
| `signal.py` | Modèle SNR à effets fixes émetteur + récepteur + distance, débiaisé des observateurs |
| `localization.py` | Estimation des coordonnées des répéteurs à partir des stations fixes et du wardriving |
| `placement.py` | Zone où se trouve un répéteur, à partir des liens entre répéteurs, des observateurs et du wardriving |
| `radio.py` | Calibration des récepteurs, tentatives entre répéteurs lues dans les arbres de diffusion, modèle de lien censuré et hiérarchique |
| `learn.py`, `ml.py` | Couche apprise : arbres boostés en Python pur sur la vraisemblance des liens (ombrage Student-t des liens entendus, `scale_nodes`), puis un second étage sur les liens rue des discoveries et des échos `TX` MeshMapper (`street_stage`), avec un effet de rue par répéteur (`street_levels`). Voir [le modèle de production](modele-production.md) |
| `remote.py` | Entraînement de la couche apprise dans un conteneur Modal (`"learned": {"remote": "modal"}`, application `deploy/digitalocean/modal_learned.py`), sur place si l'appel échoue. Trois étapes de l'analyse (`STAGES` : positions, modèle radio, wardriving) sur un worker de confiance, avec le même repli (`stage()`) |
| `graph.py` | Brandes, Tarjan (articulations, ponts et composantes biconnexes), connectivité et redondance entre relais, k-core et impact d’isolement |
| `clock.py` | Santé des horloges, à partir des horodatages signés des annonces (dérive, redémarrages) |
| `history.py` | Disponibilité par répéteur sur 7 et 30 jours, pannes, MTBF, MTTR |
| `forecast.py` | Chance que chaque répéteur soit entendu dans les 24 h (`p_heard_24h`) : régression logistique réajustée chaque jour en Python pur, une prévision par jour figée puis notée |
| `coverage.py` | « Puis-je me connecter ici ? » : probabilité de joindre le maillage principal |
| `planner.py`, `population.py` | Où placer un répéteur ou un observateur, pondéré par les habitants atteints |
| `tropo.py` | Prévision de la propagation troposphérique sur trois jours (Open-Meteo, `"tropo": {"enabled": true}`) et liens inhabituels de plus de 60 km, archivés heure par heure dans `hourly` (portée `tropo`) ; aucun modèle ne la lit |
| `sky.py` | Ciel de la carte en 3D (`"sky": {"enabled": true}`) : météo (Open-Meteo ; de près, celle de l'endroit affiché) et avions (adsb.lol) du moment, demandés seulement quand quelqu'un regarde et gardés en mémoire (`/api/v1/sky`) |
| `channels.py` | Page Canaux (`"channels": {"enabled": true}`) : les messages de canal des derniers jours, encore chiffrés et les mêmes pour tous, lus dans le stockage ; le navigateur les déchiffre |
| `prefixes.py` | Préfixes de hachage de chemin libres pour un nouveau répéteur |
| `packets.py` | Explorateur des derniers paquets régionaux et de leur arbre résolu (`packets.json`) |
| `wardrive.py` | Envois compatibles MeshMapper, liens rue pour la couche apprise (`device_links`), confrontation du modèle de couverture au terrain et verdict prospectif entre la physique et la couche apprise (`prospective_rows`) |
| `accel.py`, `fastgrid.py`, `learnfast.py`, `forestfast.py`, `radiofast.py` | Moteurs de tableaux facultatifs (NumPy, CuPy, XGBoost, Numba) des chemins chauds ; `forestfast.py` compile sur CPU la forêt de la couche apprise, avec les sommes de `ml.GBDT.predict` bit pour bit, et `radiofast.py` les postérieurs de liens indépendants du modèle physique. `accel.backend()` renvoie `None` sans les extras et chaque appelant garde son chemin en Python pur, qui reste la référence : un moteur de tableaux doit reproduire ses chiffres (le noyau de terrain est compilé sans contraction FMA pour cette raison). `meta.compute` indique le moteur utilisé |
| `compute/` | Pilote de calcul communautaire : file et baux (`store.py`), routes des workers et de `/admin` (`service.py`), worker multi-slots (`worker.py`), classements (`community.py`), et la carte nationale partagée en tuiles vérifiées par échantillonnage (`grid.py` pour le calcul d'une tuile, dont le code fait l'empreinte du noyau, `coordinator.py` pour le partage et les contrôles côté site ; `mesh.py` pour les modèles 3D des répéteurs, voir [COMMUNITY.md](../deploy/compute/COMMUNITY.md)) |
| `feedback.py` | Page « Idées et bugs » (`/idees`, `/ideeen`, `/ideas`, `serve --feedback-db`), désactivée par défaut : messages, votes et commentaires sans compte dans `feedback.db` (schéma PostgreSQL `feedback`), réponses, étapes et masquage réservés au propriétaire (`BEMESH_FEEDBACK_ADMIN_TOKEN`), limites par visiteur et par jour |
| `images.py` | Page « Partager une image » (`/partage`, `/delen`, `/share`, liens `/i/<id>`, `serve --images-db`), désactivée par défaut : une fiche par image dans `images.db` (schéma PostgreSQL `images`), l’image dans un bucket privé, servie par l’API sans cache et refusée dès l’heure de fin ; `sweep()` efface l’objet puis la fiche toutes les 30 secondes et recommence si le bucket ne répond pas ; signalement, jeton de suppression, limites par réseau |
| `imageclean.py` | Réécrit un fichier JPEG, PNG ou WebP en ne recopiant que ce qui sert à dessiner l’image (liste blanche) : plus d’EXIF sauf l’orientation, ni XMP, IPTC, commentaire, vignette, ni données après la fin ; refuse le reste |
| `summary.py` | Synthèse en langage clair et action suggérée pour chaque constat |
| `health.py` | Score de santé de chaque zone : piliers par zone, emprunt des provinces à leur région (Fay–Herriot), moyenne géométrique pondérée, alerte de baisse |
| `alerts.py` | Règles d'alerte partagées, suivis individuels par répéteur et Web Push facultatif (`alerts.json`) |
| `assurance.py` | Calibration publique, livraison conditionnelle et coût observé des floods : seules des sondes futures notent les grilles de couverture figées |
| `bemesh.py` | Contrôle #BEmesh : à quel point un répéteur suit les réglages de la communauté belge, lu dans ses propres paquets (`ok`, `warn` ou `unknown` par contrôle) |
| `incidents.py` | Pannes en cours et de la semaine avec leur cause observée (« inconnue » le plus souvent), pannes groupées, goulots d'étranglement, 168 heures du réseau, relais par province et par heure |
| `areareach.py` | D'une province à l'autre : part des envois entendus par un observateur, messages à part, avec ou sans portée régionale ; une province sans observateur est « non mesurée », jamais zéro |
| `wardrive_dataset.py` | Instantanés d'entraînement privés et versionnés des pings de wardriving tentés |
| `privacy.py`, `mynode.py` | Droits sur un nœud : liste des clés masquées appliquée à la collecte, à l'analyse, à l'API et au direct, export et effacement d'une clé (commande `node`), et page « Mon nœud » (`/noeud`, `/mijn-node`, `/node`) où une annonce signée portant un code à usage unique prouve la clé. `privacy.erase_queue` est désactivé par défaut : rien n'est supprimé tout seul. La table `owners` garde, à côté des paquets, qui a prouvé en dernier qu'un répéteur est à lui (action `claim`) : la clé, l'empreinte du jeton et la date |
| `repeaters.py` | Page « Mon répéteur » (`/mon-repeteur`, `/mijn-repeater`, `/my-repeater`, `serve --repeaters-db`), désactivée par défaut (`"repeaters": {"enabled": true}`) : une description par clé dans `repeaters.db` (schéma PostgreSQL `repeaters`), que seul le jeton de `owners` modifie. La liste des propriétaires et celle des nœuds masqués sont lues à chaque requête ; `sweep()` efface toutes les 30 secondes la description d'une clé masquée ou sans propriétaire. Un signalement masque tout de suite, l'éditeur peut remettre. `pages.py` et la fiche du tableau de bord affichent `rows()` ; rien n'entre dans `report.json` ni dans l'analyse |
| `scans.py` | Le scan 3D d'un répéteur (`"repeaters": {"scans": true}`, désactivé par défaut) : états, photos et modèles dans la même base que `repeaters.py`, objets dans un bucket privé à part. `Scans` tient l'état (`open`, `sent`, `preparing`, `building`, `live`, `redo`), `Maker` est la tâche `scans` lancée chaque minute (`cli.py`, `deploy/home/run.py`). Un objet est inscrit dans `trash` avant d'exister et n'en sort que dans la transaction qui le rattache à quelque chose : un arrêt n'importe où ne laisse rien derrière lui |
| `scanprep.py` | Les étapes du scan qui ont besoin de paquets (extra `scan` : pycolmap, ONNX Runtime, Pillow), chacune dans un processus à part, sans les secrets de l'environnement : `prepare` (sur le serveur, ou sur une machine de confiance équipée pour cela, `scans.prepare_job()` ; poses des photos, découpage du répéteur, accord entre les découpes, qui rend à chacune ce qu'elle a oublié, photos mises de côté), `build` (le noyau, quand aucun worker ne vient) et `accept` (`repeatermesh.shape` refait la surface à partir de la réponse du worker, `scanpaint.py` la peint avec les découpes, le modèle rendu depuis les photos mises de côté doit leur ressembler, puis il est écrit au format que lit `scanned.js`) |
| `repeatermesh.py` | Le noyau `repeater-mesh-v1` des workers communautaires : il dit quelles cases d'une grille fine sont dans le répéteur, d'après ses silhouettes, sur le processeur, avec NumPy, SciPy et Numba (`run_job()`). Un worker ne reçoit aucune photo. Le site ne lui fait pas confiance : `shape()` recalcule chaque case dont la surface dépend, refuse la réponse si une seule diffère, puis fabrique lui-même les triangles. C'est rapide une fois qu'on sait où regarder, et personne ne peut écrire sur le répéteur d'un autre. `compute/mesh.py` est le côté du site : mise en file, reprise du résultat, verdict |
| `scanpaint.py` | Les couleurs du modèle, posées par le site seul : dépliage de la surface, choix des photos qui voient chaque endroit, fusion, texture |
| `privobs.py` | Pilote « Observateurs privés », désactivé par défaut : publication MQTT du collecteur Companion ou du firmware observateur MQTT, `private.db` séparée, rapprochement paquet / émission / réception, comparaison avec ON8AR sur des blocs mis de côté (voir [observateurs-prives.md](observateurs-prives.md)) |
| `s3.py` | Client S3 en bibliothèque standard (signature V4, URL présignées), pour les images partagées et le calcul communautaire |

### Géographie et terrain

| Module | Rôle |
|---|---|
| `geo.py` | Distances (haversine) et temps d'antenne LoRa (formule Semtech) |
| `terrain.py` | Grille d'altitude Copernicus en cache et diffraction sur arête unique |
| `clutter.py` | Bâtiments et arbres autour d'un appareil (LiDAR), perte au niveau de la rue |
| `landscape.py` | Grille de 250 m sur toute la Belgique : sol, hauteur des obstacles, couverture |
| `belgium.py` | Zones administratives belges : le site national (code `be`) note chaque région et province ; `analyze --region-code` analyse une seule zone |

### Sortie et service

| Module | Rôle |
|---|---|
| `cli.py` | Toutes les sous-commandes (`collect`, `backfill`, `analyze`, `run`, `serve`, `mcp`, `status`, `snapshot`, `restore`, `terrain`, `clutter`, `memory-rebuild`, `locate`, `learn-history`, `wardrive-import`, `wardrive-export`, `push-keys`, `mqtt`, `live`, `companion`, `import`, `private-ingest`, `private-compare`) |
| `config.py` | Valeurs par défaut (Bruxelles), surchargées par `--config` |
| `render.py` | Page HTML : remplace `__DATA__`, `__TITLE__`… dans la page compilée `web/app/index.html`. `dashboard_view(report)` réduit le rapport à ce que lit le tableau de bord, `pack()` en retire les répétitions (table des clés publiques, listes d'objets en colonnes ; `frontend/src/lib/logic/pack.js` fait l'inverse) et `split_view()` le coupe en deux : `__DATA__` (`FIRST_SECTIONS`, avant l'application) et `__LATE_DATA__` (le reste, après elle). `render()` écrit aussi dans `vendor/`, à côté de la page, l'application avec ses traductions, les polices, le moteur 3D de la carte (`depth.js`) et les grilles lourdes (`PARTS` : la carte de couverture ; le relief, le bâti et le champ de « Puis-je me connecter ici ? » et du planificateur), chargées à la demande par `usePart()` (`frontend/src/lib/page.ts`). Leur nom suit leur contenu : le navigateur et Cloudflare les gardent un an, `publish_vendor()` retire celles de plus de deux jours. Publié aussi en `dashboard.v2.json` (compact) et `dashboard.json` (tel quel, pour les onglets ouverts avant ce format) |
| `directory.py` | Annuaire belge (`belgium.*`), construit à partir du registre des zones ; la production ne le sert plus depuis le site national unique |
| `api.py` | API JSON versionnée `/api/v1`, OpenAPI 3.1, MCP en HTTP, envois de wardriving |
| `pages.py` | Pages à partager rendues par l'API : un répéteur (`/relais/<clé>`), l'état du réseau (`/statut`), badge SVG, aperçu social PNG (`/badge/<clé>.png`, `/badge/network.png`), flux Atom des pannes |
| `preview.py` | L'aperçu social en 1200 × 630, dessiné avec la seule bibliothèque standard sur un fond préparé par `scripts/build_preview.py` |
| `mcp.py` | Serveur MCP en lecture seule (JSON-RPC sur stdio et HTTP Streamable sans état : outils, ressources, prompts) |
| `discovery.py` | Ce que lisent les agents IA pour trouver l'API et le MCP : catalogues (`/.well-known/api-catalog`, `ai-catalog.json`), fiche du serveur MCP, index des guides de `web/skills/`, en-tête `Link` de l'accueil et `robots.txt` (écrits par `deploy/doks/runtime.py`) |
| `assistant/` | Questions en langage courant (`POST /api/v1/ask`, Merle, vue « Demander à Merle ») et résumés par IA (`insights-ai.json`), allumés par défaut et muets sans clé : outils sur le `Snapshot`, recherche dans la documentation du site et dans celle de MeshCore (`meshcore/`, copies), cache de prompt, budget. Voir [assistant.md](assistant.md) |
| `support.py` | Demandes des visiteurs : page `/support`, `/api/v1/support`, boîte de réception de `/admin` (`web/support-admin.js`), base à part. Sans l'équipe, l'éditeur répond à tout. Voir [support.md](support.md) |
| `telegram.py` | Le bot Telegram de l'éditeur (`serve --support-telegram`, `support.telegram`), avec l'équipe ou sans : il annonce les demandes qui attendent une personne, d'après la base de `support.py`, et envoie la réponse comme `/admin`. Le serveur interroge Telegram (`getUpdates`), rien n'est ouvert. Un sujet sensible n'y est qu'un numéro et un lien. Ce que l'éditeur écrit hors d'une demande va à `team/secretary.py`. Voir [support.md](support.md#telegram) |
| `team/` | L'équipe IA qui répond à ces demandes (`serve --support-team`, `--support-mail`, `--support-phone`). `cast.py` : les agents, leurs consignes et les textes fixes ; `office.py` : le trajet d'une demande, ses limites, le flux en direct ; `mind.py` : l'appel au modèle, et l'appel à part qui cherche sur internet ; `guard.py` : ce qu'on retire avant le modèle, ce qu'on refuse d'envoyer ou de chercher ; `store.py` : le travail et ses étapes, dans la base de `support.py` ; `mail.py` : la boîte (IMAP, SMTP, chez Hostinger ou Gmail), qui n'envoie jamais deux fois ; `phone.py` : la ligne téléphonique, fermée sans numéro (le menu à touches en TeXML pour Telnyx, puis chaque phrase pour ElevenLabs, dont ce serveur est le modèle), dans la même base et avec les mêmes contrôles ; `google.py` : les notes, l'agenda et le registre de l'éditeur dans Google Workspace (`--support-google`), que le code seul écrit, avec les droits que `deploy/google/setup.py` a demandés ; `secretary.py` : le secrétariat de l'éditeur dans Telegram (`support.secretary`), que les agents des visiteurs ne connaissent pas : le modèle prépare, l'éditeur touche un bouton, le code exécute, dans la table `desk` ; `evals.py` : l'essai payant des consignes |

### Données embarquées

| Fichier | Contenu |
|---|---|
| `brussels-eudem.json` | Relief de Bruxelles, 49 × 49 points à 1 km (Copernicus EU-DEM v1.1) |
| `brussels-clutter.json` | Bâti et végétation de Bruxelles |
| `belgium-boundaries.json`, `belgium-regions.json` | Limites administratives et définition des zones belges (régions, provinces) |
| `belgium-population.json.gz` | Habitants par hexagone H3 (Kontur Population, CC BY 4.0), produit par `scripts/build_population.py` |

`cmd_analyze` choisit les grilles dans cet ordre : un chemin explicite (`--terrain` / `--clutter` ou la configuration), `terrain.json` / `clutter.json` à côté de la base, la grille belge (`landscape.py`, `belgium-landscape.json.gz` à côté de la base ou de celle du collecteur, construite sur le serveur et non commitée), puis les grilles bruxelloises embarquées, seulement si la région configurée a la taille de Bruxelles et y est centrée.

### Localisation des répéteurs

Pour les stations fixes, l’estimateur regroupe les annonces signées reçues directement et les floods dont le dernier préfixe de deux ou trois octets est unique dans le répertoire. Le calcul utilise le SNR médian après correction de la saturation par RSSI. La pente distance–signal et les effets des stations sont calibrés sans les liaisons du répéteur étudié. Une estimation fondée uniquement sur les stations exige cinq stations calibrées, distantes d’au moins 500 m entre elles et réparties autour de la position proposée.

Les relevés mobiles proviennent des réponses directes de découverte (`DISC`) avec une clé publique complète et des réceptions `RX` dont le préfixe de deux à quatre octets identifie un seul répéteur dans le répertoire. Les mesures sur le profil radio de la région sont regroupées par récepteur, type d’antenne et case de 500 m. Chaque récepteur mobile doit couvrir au moins cinq cases dans trois zones de 1,5 km. Une recherche sur grille ajuste la position et des niveaux radio distincts pour les stations et chaque récepteur mobile. Le wardriving peut fournir sa propre estimation lorsqu’il couvre suffisamment de directions autour du répéteur. La durée des relevés est celle de `wardrive.days` (30 jours par défaut).

La validation retire tour à tour une station ou une zone entière de relevés mobiles. Le rayon couvre les positions qui ajustent presque aussi bien les mesures, les variations hors zone et la sensibilité à deux autres pentes de propagation à hauteur de rue. Une correction des coordonnées annoncées exige un déplacement supérieur à ce rayon et un gain d’au moins 2 dB sur les mesures mises de côté. Des zones sont réservées à l’évaluation de la couverture, qui écarte les zones d’entraînement des coordonnées appliquées (`wardrive.counts.location_training_excluded`).

Le rapport `nodes[].location_estimate` donne le statut et, selon les données disponibles, la méthode (`fixed`, `wardrive` ou `hybrid`), le nombre de stations, le nombre de cases par récepteur mobile retenues, le rayon de stabilité et l’erreur sur les mesures mises de côté. Les coordonnées estimées ne quittent jamais l’analyseur : elles servent aux distances et aux modèles en aval (radio, planificateur), tandis que la carte de couverture part de la position publiée et que le rapport donne la position annoncée (arrondie à environ 1 km pour un compagnon ou un capteur) et, dans `location_estimate`, l’incertitude et l’écart, sans coordonnées. Un nœud qui n’annonce pas de position n’est jamais placé (`reason: "undeclared"`). Le bloc `localization` propose `max_radius_km` (3 km par défaut), `apply: false` pour le mode diagnostic, `wardrive: false` pour revenir aux seules stations et `enabled: false` pour désactiver le calcul.

#### Liens entre répéteurs (`placement.py`)

L’estimateur ci-dessus demande cinq stations autour du répéteur : il ne se prononce que sur une quinzaine d’entre eux. `placement.py` lit les liens dans les chemins de flood des `links_days` derniers jours (7 par défaut). Ses ancres sont les répéteurs de position annoncée, les observateurs et les cases de 500 m du wardriving. Un saut ne compte que si son préfixe de deux à quatre octets désigne un seul répéteur ; le résolveur, qui s’appuie sur les positions annoncées, n’intervient pas.

- **Vraisemblance** : probabilité d’un lien selon la distance et l’activité des deux nœuds, silences compris jusqu’à 60 km, puis nombre de paquets des liens observés. Le niveau de chaque répéteur (hauteur, antenne, puissance) est inconnu : il est intégré, pas estimé. Le relief n’est pas calculé : ce que les autres répéteurs du voisinage montrent de leurs propres liens corrige la loi de distance.
- **Sortie** : un point, une zone à 50 % et une zone à 80 %, dont le rayon est celui du disque de même surface. Une zone en plusieurs morceaux est signalée (`modes`).
- **Fuites** : les paramètres utilisés pour un répéteur sont ajustés sans ses liens, et sa position annoncée n’est lue qu’à la fin, pour la comparer.
- **Verdict** : `accepted` demande une position annoncée hors de la zone à 80 %, à plus de deux rayons, et un gain de 8 nats sur des ancres mises de côté. Il reste un **diagnostic** : `links_apply` vaut `false`, et rien n’est déplacé dans les modèles. Quand les deux estimateurs se prononcent, celui des stations garde son verdict, sauf si la zone à 80 % contient la position annoncée : elle est alors conservée.

`scripts/bench_placement.py` cache la position de répéteurs et la recherche. Pli final, ouvert une seule fois, sur l’export du 23 décembre 2026 (7 jours, 279 répéteurs localisés sur 413, dont 281 actifs) :

| Méthode | Répéteurs | Médiane | P75 | P90 | `placement.py`, mêmes répéteurs |
|---|---:|---:|---:|---:|---:|
| `localization.py` | 2 | 0,18 km | 0,20 | 0,21 | 0,51 km |
| Observateur au meilleur SNR | 31 | 5,09 km | 9,47 | 19,06 | 1,51 km |
| Centroïde pondéré par le SNR | 31 | 5,09 km | 9,47 | 18,73 | 1,51 km |
| Médiane des relais liés | 279 | 5,12 km | 10,96 | 21,10 | 2,31 km |
| `placement.py` | 279 | 2,31 km | 4,23 | 10,44 | |

Les zones à 50 % et 80 % contiennent 56 % et 80 % des positions annoncées. Avec une seule ancre, l’estimation ne vaut rien (médiane de 38 km sur 7 répéteurs, zone à 80 % juste dans 43 % des cas) ; avec deux, 4,4 km.

L’étape prend environ 45 s sur l’export national avec huit fils. Sans NumPy, elle est sautée au-delà de 200 ancres. Champs ajoutés à `location_estimate` : `sources`, `anchors`, `radius50_km`, `radius80_km`, `modes`, `declared_rank` (part de la distribution plus probable que la position annoncée) et la méthode `links`. Un répéteur `undeclared` n’a que `sources` et `anchors`.

`python3 -m meshinsight --db data/mesh.db locate [clé ou nom]` affiche les estimations dans le terminal de l’opérateur, seul endroit où leurs coordonnées apparaissent ; celles d’un répéteur `undeclared` ne sont pas calculées.

## Le tableau de bord

```
frontend/                   application React (package.json, vite.config.ts, tsconfig, index.html)
  src/app/                  coquille (Shell.tsx), routeur hash (route.tsx), registre des vues (views.tsx),
                            direct (live.ts), alertes PWA (pwa.ts)
  src/design/               jetons Chirp (tokens.css), composants restylés (ui/), graphiques (charts/),
                            tableaux virtualisés (DataTable), chiffres animés (Figure)
  src/views/<vue>/          une vue par dossier, avec ses tests Vitest
  src/lib/                  données du rapport (page.ts), tr() (i18n.ts), moteurs de carte, à plat et en 3D (engines/)
  src/lib/logic/            calculs en JavaScript pur, chargés aussi par Node depuis tests/js/ :
                            modèles, direct, « Suis-je entendu ? », surveillance PWA, client de wardriving
meshinsight/web/app/index.html   page compilée et versionnée, gabarit à jetons (__DATA__, __LATE_DATA__, __TRANSLATIONS__, __TITLE__…)
meshinsight/web/app/depth.js     moteur de la carte en 3D (`engines/raised.js` : relief et répéteurs dans `depth.js`, répéteurs scannés par leur propriétaire dans `scanned.js`, décor vivant dans `living.js`, `sky.js` et `tiles.js`), compilé à part et chargé quand la carte se soulève
meshinsight/web/fr.json     traductions françaises (langue par défaut)
meshinsight/web/nl.json     traductions néerlandaises (index.nl.html), mêmes clés que fr.json
meshinsight/web/vendor/     MapLibre GL JS, PMTiles, sol, répéteur, décor, fêtes et monuments de la carte en 3D, film « Le voyage d’un message », polices ; Leaflet pour le répertoire belge (`directory.py`)
meshinsight/web/sw.js, manifest*   PWA hors ligne
meshinsight/web/theme.*     thème partagé des pages secondaires
meshinsight/web/api.*       page API
meshinsight/web/belgium.*   ancien annuaire belge (directory.py), plus servi en production
meshinsight/web/feedback.*  page « Idées et bugs » (servie par l’API)
meshinsight/web/image*.*    page « Partager une image » et page d’un lien (servies par l’API)
meshinsight/web/flash.*     installateur web du T-Deck (flash.html, .nl, .en), avec vendor/esptool-js-*.js
meshinsight/web/solar.*     soleil d’un nœud solaire (solar.html, .nl, .en) : calcul, diagramme et vue par la caméra, tout dans le navigateur
meshinsight/web/tropo.*     prévision tropo (tropo.html, .nl, .en), qui lit tropo.json
meshinsight/web/channels.*  page Canaux ; channels.js est compilé depuis frontend/src/pages/channels.js
meshinsight/web/model.js    un répéteur scanné, seul dans une page (`MODEL.viewer`), compilé depuis frontend/src/pages/model.js
meshinsight/web/method.*.html   page méthodologie
meshinsight/web/page.*      coquille et pièces communes des pages hors tableau de bord (render.page, DESIGN.md)
meshinsight/web/support*.*  page « Support » (servie par l’API) : `support.*` ; `support-phone.*` y ajoute le téléphone, seulement avec un numéro ; `support-admin.js` est la boîte de réception de `/admin` ; `vendor/phone-*.mp3` sont les messages enregistrés de la ligne téléphonique, faits par deploy/phone/record.py
meshinsight/web/app/office.js   le bureau en 3D de cette page (`OFFICE.open`), compilé avec three.js depuis frontend/src/pages/office.js et office/ : `room.js` (pièce, lumière), `person.js` (corps, gestes, regard), `story.js` (les étapes jouées), `camera.js`, `film.js` (rendu) ; ses fichiers sont `vendor/office-*`, faits par scripts/blender/office/
meshinsight/web/privacy.*   vie privée et mentions légales (privacy.html, .nl, .en ; /privacy), valeurs du propriétaire dans `legal` de la configuration
meshinsight/web/node.*      page « Mon nœud » (servie par l’API)
meshinsight/web/repeater.*  page « Mon répéteur » (servie par l’API)
```

Vite compile `frontend/` en un seul fichier HTML (JavaScript et CSS en ligne) : `meshinsight/web/app/index.html`, et le moteur 3D de la carte dans un script à part, `meshinsight/web/app/depth.js`. Ces deux fichiers sont versionnés, si bien que pip et les tests Python n'ont pas besoin de Node.js. `render.py: render()` lit la page, en sort le script vers `vendor/` et remplace ses jetons en une passe ; il y publie aussi `depth.js`, sous un nom qui suit son contenu. La tâche CI `frontend` recompile la page et échoue si un fichier versionné diffère du résultat. `frontend/src/lib/logic/` reste en JavaScript pur (ni JSX, ni TypeScript, ni React) parce que les tests Python l'exécutent sous Node.

Pour ajouter une vue :

1. créez `frontend/src/views/ma-vue/` avec le composant et son test Vitest (`MaVue.test.tsx`) ;
2. ajoutez son identifiant à `VIEW_IDS` dans `src/app/route.tsx` (et à `EXPERT_ONLY` si elle n'existe qu'en mode Expert), puis enregistrez-la dans `VIEWS` (libellé, icône), `VIEW_COMPONENTS` et, pour une vue Expert, une famille de `EXPERT_FAMILIES` dans `src/app/views.tsx` ;
3. lisez le rapport par `useReport()` (`src/lib/page.ts`). Une vue attend par défaut le rapport entier : si elle ne lit que des sections de `FIRST_SECTIONS` (`render.py`), ajoutez-la à `waitsForSections` (`views.tsx`) pour qu'elle s'affiche sans attendre, sinon ne changez rien. Un texte écrit par le serveur en trois langues se lit par `local(objet, "title")` ; une série horaire, par `hourly(report)` (`src/lib/hours.ts`), qui écarte les heures incomplètes ;
4. passez chaque chaîne visible dans `tr(...)` et ajoutez sa traduction dans `meshinsight/web/fr.json` et `meshinsight/web/nl.json` ;
5. lancez `npm --prefix frontend test`, `npm --prefix frontend run build` (puis versionnez `meshinsight/web/app/`, `meshinsight/web/channels.js` et `meshinsight/web/model.js`), `npm --prefix frontend run size` (350 Ko gzip au plus) et `python3 -m unittest tests.test_i18n tests.test_dashboard_view` ;
6. vérifiez la page dans un navigateur (`analyze --out site`, puis `python3 -m http.server -d site`), en thème clair et sombre, à 1 440 et 390 px.

## Déploiements

La production tourne sur un VPS (`deploy/vps/`, voir [son guide](../deploy/vps/README.md)), avec le lanceur de `deploy/home/`. Chaque push sur `main` lance `.github/workflows/deploy.yml`, qui rejoue les tests, reconstruit l'image, redémarre l'origine et vérifie le site. L'historique vit dans PostgreSQL chez PlanetScale et dans R2 (Cloudflare), avec une sauvegarde chaque nuit dans un bucket R2 verrouillé.

L'accès de l'équipe à Google Workspace se fait depuis l'ordinateur du propriétaire par `deploy/google/` (voir [son guide](../deploy/google/README.md)).

La ligne téléphonique du support passe par deux fournisseurs, Telnyx et ElevenLabs, réglés depuis l'ordinateur du propriétaire par `deploy/phone/` (voir [son guide](../deploy/phone/README.md)) : rien de ce dossier ne tourne sur le serveur ni n'entre dans l'image.

GitHub Pages ne publie plus qu'une redirection vers la carte nationale (`.github/workflows/pages.yml`, `deploy/doks/pages/`).

Le BBS MeshCore (`bbs/`, déployé par `deploy/bbs/`) est un service à part sur le serveur maison : son conteneur, sa base SQLite et ses secrets ne dépendent pas de `meshinsight`. Le tableau de bord ne fait qu'afficher un lien vers lui quand la clé `bbs_url` est configurée (voir [deploy/bbs/README.md](../deploy/bbs/README.md)).

## Tests

`tests/` contient un fichier par domaine (`test_resolve.py`, `test_liveness.py`, `test_radio.py`…). Il contient aussi des scénarios de bout en bout (`test_scenarios.py` : vraie panne contre panne d'observateur), les contrôles de déploiement (`test_deploy.py`) et de traduction (`test_i18n.py`). Les paquets réels servant aux tests sont dans `tests/fixtures/`. `tests/js/` exécute sous Node.js les modules de `frontend/src/lib/logic/` (client de wardriving, direct, surveillance PWA) et le service worker `web/sw.js`. Une partie de `test_office_people.py` et de `test_office_scene.py` demande three.js (`npm ci` dans `frontend/`) : la CI les lance dans son job `frontend`. Les tests du tableau de bord lui-même sont des tests Vitest, à côté de chaque composant (`npm --prefix frontend test`).
