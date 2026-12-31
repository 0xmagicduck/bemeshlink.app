# Architecture de BeMeshLink

Ce guide est la carte du code. Il s'adresse à qui veut corriger, étendre ou relire BeMeshLink : il dit où passe un paquet radio, de sa collecte à la page publiée, à quoi sert chaque module et ce que les tests vérifient. Le paquet Python s'appelle `meshinsight` ; les commandes `meshinsight` et `bemeshlink` sont les mêmes.

| Vous cherchez… | Lisez |
|---|---|
| pourquoi tel modèle, avec quelles hypothèses | [methode.md](methode.md), [score.md](score.md), [modele-production.md](modele-production.md) |
| comment contribuer (conventions, branches, versions) | [CONTRIBUTING.md](../CONTRIBUTING.md) |
| comment installer et lancer les commandes | [installation.md](installation.md) |
| tous les autres guides | [l'index](README.md) |

## Vue d'ensemble

```mermaid
flowchart LR
    subgraph src["Sources (sources/)"]
        cs["CoreScope"]
        mq["Broker MQTT"]
        co["Radio compagnon"]
        js["Journaux JSONL"]
        mm["Carte MeshCore"]
    end
    dec["decoder.py<br/>décodage et hachage vérifié"]
    store[("Magasin (store.py)<br/>SQLite ou PostgreSQL")]
    wd[("wardrive.db")]
    an["Analyzer.run()<br/>analysis.py et les modèles"]
    work["Worker de confiance<br/>(facultatif)"]
    out["Site publié (cmd_analyze)<br/>report.json, pages, JSON"]
    api["api.py<br/>API, MCP, pages et envois"]
    stdio["mcp.py<br/>MCP sur stdio"]
    own[("Bases des services<br/>support, idées, images…")]
    who["Navigateur, Home Assistant,<br/>agents IA, applications"]

    cs --> dec
    mq --> dec
    co --> dec
    js --> dec
    mm --> dec
    dec --> store
    store --> an
    wd --> an
    an -- "persist() : scores, liens, séries" --> store
    an <-- "étapes lourdes" --> work
    an --> out
    out --> api
    out --> stdio
    store -- "flux en direct" --> api
    api --> wd
    api <--> own
    api <--> who
    stdio --> who
```

1. **Ingestion.** Chaque source fournit des paquets bruts en hexadécimal. `decoder.py` les décode et recalcule le hachage MeshCore : un paquet dont le hachage ne correspond pas est rejeté. Une transmission devient **un paquet** plus **N observations** (une par observateur, avec SNR, RSSI et chemin). Une réception apportée par deux sources (même paquet, observateur, chemin et sens) n'est stockée qu'une fois ; chaque source garde son curseur.
2. **Magasin.** `store.py` conserve la preuve radio brute, dans SQLite par défaut et dans PostgreSQL en production ([bases de données](#bases-de-données)).
3. **Analyse.** `Analyzer.run()` lit la fenêtre, enchaîne les modèles et assemble un grand dictionnaire, le rapport ([ordre des étapes](#ordre-des-étapes-de-lanalyse)).
4. **Mémoire.** `persist()` réécrit ensuite dans le magasin ce que l'analyse a appris : **les résultats dépendent de l'historique accumulé, pas seulement de la fenêtre courante.**
5. **Sortie.** `cmd_analyze` prépare tous les fichiers dans un dossier temporaire, refuse de publier si l'un d'eux nomme encore un nœud masqué, puis met chaque fichier en place d'un seul coup dans `--out`, `index.html` après les données qu'il lit (seuls les fichiers de la prévision tropo, quand elle est activée, le suivent). Aucun fichier n'est jamais lu à moitié écrit.
6. **Service.** `api.py` sert le `report.json` publié et le relit quand l'analyse le remplace. `mcp.py` donne la même lecture aux agents IA, sur stdio ou par l'API. Les écritures (wardriving, support, idées, images…) vont chacune dans une base à part, jamais dans le rapport.

## Principes transversaux

- **Bibliothèque standard uniquement** pour le cœur. Les dépendances tierces sont des extras de `pyproject.toml`, importés paresseusement, et le cœur fonctionne sans eux ([la liste](../CONTRIBUTING.md#extras-facultatifs)).
- **Le temps est une entrée.** L'analyseur reçoit `now`. Pour rejouer un magasin hors ligne, passez `now = max(observations.ts)`.
- **La vivacité se mesure en exposition des observateurs**, pas en heures murales : un répéteur n'est pas « en panne » parce que l'observateur qui l'entendait s'est tu.
- **Le chemin en Python pur est la référence.** Un moteur de tableaux (NumPy, CuPy, XGBoost, Numba) ou une machine distante doit rendre les mêmes chiffres, et l'analyse se fait sur place quand ils manquent.
- **Le rapport est un contrat.** `schema_version` (actuellement 2) change seulement en cas d'incompatibilité. Le tableau de bord, l'API, le MCP et l'intégration Home Assistant lisent tous le même dictionnaire.
- **Le tableau de bord ne dépend d'aucun tiers** : une page HTML avec le rapport, et ses scripts dans `vendor/`, utilisable hors ligne (PWA). Seules les tuiles de carte peuvent venir d'ailleurs.
- **Un nœud masqué ne sort nulle part.** La liste de `privacy.py` s'applique à la collecte, à l'analyse, à l'API, au MCP et au flux en direct.

## Ordre des étapes de l'analyse

Chaque étape est chronométrée dans `report["meta"]["timings"]`, sous ce nom :

| Étape | Ce qu'elle fait | Code |
|---|---|---|
| `load` | Lit la fenêtre, garde le profil radio de la région, écarte les nœuds masqués, charge relief et bâti | `store.py`, `terrain.py`, `clutter.py`, `landscape.py` |
| `localization` | Cherche où sont les répéteurs | `localization.py`, `placement.py` |
| `resolve` | Dit quel répéteur a relayé quoi | `resolve.py` |
| `evidence` | Tire des paquets les relais, les émissions, les liens et leurs mesures de SNR | `analysis.py` |
| `liveness` | Probabilité que chaque nœud soit en service | `analysis.py`, `history.py` |
| `topology` | Graphe des relais vivants, points de coupure, redondance | `graph.py` |
| `positions` | Repère les positions annoncées mobiles ou douteuses, que le modèle radio n'utilise pas | `analysis.py` |
| `signal` | SNR débiaisé des observateurs | `signal.py` |
| `radio` | Calibration des récepteurs et modèle de lien censuré | `radio.py` |
| `link_history` | Garde les liens du jour dans l'historique, une fois par 24 h | `store.py` (`link_days`) |
| `learned` | Couche apprise, réentraînée ou relue | `learn.py`, `remote.py` |
| `wardrive` | Confronte la couverture aux relevés de terrain | `wardrive.py` |
| `planner`, `coverage` | Emplacements utiles, puis carte « Puis-je me connecter ici ? » | `planner.py`, `coverage.py` |
| `report_observers` | Diagnostics « sans cet observateur » | `analysis.py` |
| `report` | Assemble le rapport, avec les horloges | `analysis.py`, `clock.py` |
| `history` | Disponibilité sur 7 et 30 jours | `history.py` |
| `health` | Score de chaque zone | `health.py` |
| `prefixes`, `packets` | Préfixes libres, explorateur de paquets | `prefixes.py`, `packets.py` |
| `assurance` | Calibration publique, livraison, coût des floods | `assurance.py` |
| `forecast` | Chance d'être entendu dans les 24 h | `forecast.py` |
| `area_reach` | D'une province à l'autre | `areareach.py` |
| `incidents` | Pannes, goulots d'étranglement, 168 dernières heures | `incidents.py` |

La liste des répéteurs inconnus de nos observateurs (`unheard`) et la synthèse en langage clair (`summary.py`) ferment le rapport.

**Ce qui se chevauche.** L'ordre reste celui du tableau, mais une étape partie sur une autre machine laisse avancer la suivante :

- le site calcule sa part de `localization` ;
- `report_observers` se fait pendant `wardrive` ;
- `coverage` se fait pendant `planner` ;
- sur PostgreSQL, `history` se calcule dans un processus à part dès les positions connues, et sa durée ne compte que l'attente.

**Plusieurs processus.** `parallel.py` répartit les résolutions par paquet, les évaluations des candidats du planificateur et les lots de couverture CPU dans des processus `spawn` ; seuls les modèles nécessaires y sont copiés, jamais le magasin. Les résultats reviennent dans leur ordre initial. `--workers`, puis `workers` dans la configuration, puis `MESHINSIGHT_WORKERS` règlent le nombre de processus (`0` automatique, quatre au plus ; `1` séquentiel). Voir [performances.md](performances.md).

**Ce que `persist()` écrit.** Les scores (`runs`), l'état de chaque répéteur (`node_history`), les séries horaires (`hourly`), la mémoire des liens du résolveur (`link_memory`), un jour de liens (`link_days`) et, dans `model_state`, l'état des modèles : résolveur, point de départ du modèle radio, couche apprise et son registre d'entraînements (`model_registry`), prévisions figées, pings prospectifs (`wardrive_prospective`).

## Carte des modules

Tous les chemins partent de `meshinsight/`.

### Ingestion et stockage

| Module | Rôle |
|---|---|
| `decoder.py` | Format filaire MeshCore : en-tête, transport, chemins de 1 à 3 octets, ADVERT, TRACE, CONTROL, hachage de paquet |
| `ed25519.py` | Vérification Ed25519 (RFC 8032) en Python pur, pour les signatures des annonces |
| `store.py` | Magasin des paquets : SQLite (WAL) ou PostgreSQL, dédoublonnage, curseurs, rétention, historique des liens |
| `database.py` | PostgreSQL pour les bases applicatives, sous une racine configurée explicitement (`MESHINSIGHT_POSTGRES_ROOT`, `MESHINSIGHT_POSTGRES_DSN`) ; `Pool` garde quelques connexions ouvertes pour une base que beaucoup de pages interrogent à la fois (support) |
| `archive.py` | Instantanés SQLite cohérents, avec somme de contrôle et restauration testée |
| `sources/corescope.py` | Une instance CoreScope (par ex. ON8AR) comme flux de paquets bruts, avec rattrapage par tranches |
| `sources/mqtt.py` | Broker `meshcoretomqtt` (extra `mqtt`), en commande `mqtt` ou comme source lue par `live` |
| `sources/meshcore_map.py` | Répéteurs belges annoncés sur la carte publique MeshCore (`map-sync`, une fois par jour, désactivé par défaut), pour la section `unheard` du rapport |
| `sources/companion.py` | Votre radio compagnon comme observateur (extra `companion`) ; avec `--publish`, vers le broker privé du pilote « Observateurs privés » |
| `sources/jsonl.py` | Journaux JSON ligne par ligne, de n'importe quel outil de capture |
| `sources/common.py` | Fonctions partagées par les collecteurs de flux |
| `privobs.py` | Pilote « Observateurs privés », désactivé par défaut : publication MQTT du collecteur Companion ou du firmware observateur MQTT, `private.db` séparée, rapprochement paquet / émission / réception, comparaison avec ON8AR sur des blocs mis de côté (voir [observateurs-prives.md](observateurs-prives.md)) |

### Résolution, vivacité et réseau

| Module | Rôle |
|---|---|
| `analysis.py` | Orchestrateur : vivacité, topologie, temps d'antenne, collisions, piliers du score, constats, assemblage du rapport |
| `resolve.py` | Résolution probabiliste des sauts sur l'arbre de propagation de chaque flood (marginales, paires, chemin conjoint, mémoire des liens) |
| `graph.py` | Brandes, Tarjan (articulations, ponts et composantes biconnexes), connectivité et redondance entre relais, k-core et impact d’isolement |
| `clock.py` | Santé des horloges, à partir des horodatages signés des annonces (dérive, redémarrages) |
| `history.py` | Disponibilité par répéteur sur 7 et 30 jours, pannes, MTBF, MTTR |
| `forecast.py` | Chance que chaque répéteur soit entendu dans les 24 h (`p_heard_24h`) : régression logistique réajustée chaque jour en Python pur, une prévision par jour figée puis notée |
| `incidents.py` | Pannes en cours et de la semaine avec leur cause observée (« inconnue » le plus souvent), pannes groupées, goulots d'étranglement, 168 heures du réseau, relais par province et par heure |
| `areareach.py` | D'une province à l'autre : part des envois entendus par un observateur, messages à part, avec ou sans portée régionale ; une province sans observateur est « non mesurée », jamais zéro |
| `bemesh.py` | Contrôle #BEmesh : à quel point un répéteur suit les réglages de la communauté belge, lu dans ses propres paquets (`ok`, `warn` ou `unknown` par contrôle) |
| `prefixes.py` | Préfixes de hachage de chemin libres pour un nouveau répéteur |
| `packets.py` | Explorateur des derniers paquets régionaux et de leur arbre résolu (`packets.json`) |
| `health.py` | Score de santé de chaque zone : piliers par zone, emprunt des provinces à leur région (Fay–Herriot), moyenne géométrique pondérée, alerte de baisse |
| `summary.py` | Synthèse en langage clair et action suggérée pour chaque constat |
| `alerts.py` | Règles d'alerte partagées, suivis individuels par répéteur et Web Push facultatif (`alerts.json`) |
| `assurance.py` | Calibration publique, livraison conditionnelle et coût observé des floods : seules des sondes futures notent les grilles de couverture figées |

### Radio, couverture et wardriving

| Module | Rôle |
|---|---|
| `signal.py` | Modèle SNR à effets fixes émetteur + récepteur + distance, débiaisé des observateurs |
| `radio.py` | Calibration des récepteurs, tentatives entre répéteurs lues dans les arbres de diffusion, modèle de lien censuré et hiérarchique |
| `learn.py`, `ml.py` | Couche apprise : arbres boostés en Python pur sur la vraisemblance des liens (ombrage Student-t des liens entendus, `scale_nodes`), puis un second étage sur les liens rue des discoveries et des échos `TX` MeshMapper (`street_stage`), avec un effet de rue par répéteur (`street_levels`). Voir [le modèle de production](modele-production.md) |
| `localization.py` | Estimation des coordonnées des répéteurs à partir des stations fixes et du wardriving ([détail](#localisation-des-répéteurs)) |
| `placement.py` | Zone où se trouve un répéteur, à partir des liens entre répéteurs, des observateurs et du wardriving |
| `coverage.py` | « Puis-je me connecter ici ? » : probabilité de joindre le maillage principal |
| `planner.py`, `population.py` | Où placer un répéteur ou un observateur, pondéré par les habitants atteints |
| `wardrive.py` | Envois compatibles MeshMapper, liens rue pour la couche apprise (`device_links`), confrontation du modèle de couverture au terrain et verdict prospectif entre la physique et la couche apprise (`prospective_rows`) |
| `wardrive_dataset.py` | Instantanés d'entraînement privés et versionnés des pings de wardriving tentés |
| `tropo.py` | Prévision de la propagation troposphérique sur trois jours (Open-Meteo, `"tropo": {"enabled": true}`) et liens inhabituels de plus de 60 km, archivés heure par heure dans `hourly` (portée `tropo`) ; aucun modèle ne la lit |

### Géographie et terrain

| Module | Rôle |
|---|---|
| `geo.py` | Distances (haversine) et temps d'antenne LoRa (formule Semtech) |
| `terrain.py` | Grille d'altitude Copernicus en cache et diffraction sur arête unique |
| `clutter.py` | Bâtiments et arbres autour d'un appareil (LiDAR), perte au niveau de la rue |
| `landscape.py` | Grille de 250 m sur toute la Belgique : sol, hauteur des obstacles, couverture |
| `belgium.py` | Zones administratives belges : le site national (code `be`) note chaque région et province ; `analyze --region-code` analyse une seule zone |

`cmd_analyze` choisit les grilles de relief et de bâti dans cet ordre :

1. un chemin explicite : `--terrain` / `--clutter`, ou `terrain_file` / `clutter_file` dans la configuration ;
2. `terrain.json` / `clutter.json` à côté de la base ;
3. la grille belge `belgium-landscape.json.gz`, à côté de la base, puis de celle du collecteur, puis dans le paquet, ou le chemin `landscape_file` de la configuration. Elle est construite par `python3 -m meshinsight.landscape` et n'est pas dans le dépôt ;
4. les grilles bruxelloises embarquées, seulement sans grille belge et quand la région est centrée sur Bruxelles (relief : le centre et le rayon de 18 km par défaut ; bâti : un centre à 5 km au plus et un rayon de 20 km au plus).

Quand la grille belge existe, les liens radio et la couche apprise la lisent en entier, même si une grille régionale est donnée pour la carte et le planificateur. Voir [terrain.md](terrain.md).

### Moteurs de calcul et machines distantes

| Module | Rôle |
|---|---|
| `parallel.py` | Processus `spawn` bornés et ordonnés, pour le calcul en Python pur |
| `accel.py` | Choix du moteur : CuPy, NumPy ou rien (`MESHINSIGHT_ACCEL`). `backend()` renvoie `None` sans les extras |
| `fastgrid.py` | Carte de couverture, planificateur et contrôle du wardriving sur des tableaux |
| `learnfast.py` | Couche apprise : postérieurs de tous les liens à la fois, arbres par XGBoost |
| `forestfast.py` | Forêt de la couche apprise compilée sur CPU (Numba), avec les sommes de `ml.GBDT.predict` bit pour bit |
| `radiofast.py` | Postérieurs de liens indépendants du modèle physique, compilés sur CPU (Numba) |
| `remote.py` | Entraînement de la couche apprise (`"learned": {"remote": "worker"}`), planificateur et trois étapes de l'analyse (`STAGES` : positions, modèle radio, wardriving) sur un worker de confiance, sur place si l'appel échoue |
| `compute/` | Calcul communautaire et de confiance, [détaillé plus bas](#calcul-communautaire-compute) |

Chaque appelant garde son chemin en Python pur, qui reste la référence : un moteur de tableaux doit reproduire ses chiffres (le noyau de terrain est compilé sans contraction FMA pour cette raison). `meta.compute` indique le moteur utilisé et les étapes parties ailleurs.

### Commande, rendu et API

| Module | Rôle |
|---|---|
| `cli.py`, `__main__.py` | Toutes les [sous-commandes](#sous-commandes) |
| `config.py` | Valeurs par défaut (Bruxelles), surchargées par `--config` |
| `render.py` | Pages HTML : le tableau de bord ([détail](#du-rapport-à-la-page)) et les pages secondaires |
| `api.py` | API JSON versionnée `/api/v1`, OpenAPI 3.1, MCP en HTTP, flux en direct (Server-Sent Events), abonnements Web Push, envois de wardriving. Il passe la main aux services ci-dessous. Voir [api.md](api.md) |
| `mcp.py` | Serveur MCP en lecture seule (JSON-RPC sur stdio et HTTP Streamable sans état : outils, ressources, prompts) |
| `discovery.py` | Ce que lisent les agents IA pour trouver l'API et le MCP : catalogues (`/.well-known/api-catalog`, `ai-catalog.json`), fiche du serveur MCP, index des guides de `web/skills/`, en-tête `Link` de l'accueil et `robots.txt` (écrits par `deploy/doks/runtime.py`) |
| `pages.py` | Pages à partager rendues par l'API : un répéteur (`/relais/<clé>`), l'état du réseau (`/statut`), comment le rejoindre (`/rejoindre`), badge SVG, aperçu social PNG (`/badge/<clé>.png`, `/badge/network.png`), flux Atom des pannes |
| `preview.py` | L'aperçu social en 1200 × 630, dessiné avec la seule bibliothèque standard sur un fond préparé par `scripts/build_preview.py` |
| `directory.py` | Annuaire belge (`belgium.*`), construit à partir du registre des zones ; la production ne le sert plus depuis le site national unique |
| `s3.py` | Client S3 en bibliothèque standard (signature V4, URL présignées), pour les images partagées, les scans 3D et le calcul communautaire |

### Être trouvé par les moteurs de recherche

Un moteur ne voit pas les vues du tableau de bord : leur adresse est derrière un `#`, donc c'est toujours l'accueil. Ce qui doit se trouver par une recherche a sa propre page, rendue par le serveur dans les trois langues.

- **Accueil.** `render.py` écrit dans le HTML une phrase qui dit ce qu'est le site et des liens vers ses pages (`_about_links`, `_home_about`) ; la vue React redessine les mêmes (`frontend/src/views/home/Home.tsx: About`). Le titre national met ce que les gens cherchent avant le nom du site.
- **Pages à côté.** La première ligne de `web/<nom>.html` est la description. Un `<title>` facultatif la suit : il donne le titre des résultats de recherche sans changer celui de la page (`render.py: _content`).
- **Plan du site.** `deploy/doks/runtime.py: write_caddy` écrit `sitemap.xml` ; une nouvelle page publique s'y ajoute.
- **Noms de nœuds.** Les pages des répéteurs, les canaux et le support demandent à ne pas être indexés. Sur l'accueil et `/statut`, les listes de pannes portent `data-nosnippet`, qui garde les noms hors des extraits, pas hors de l'index. Les données brutes portent `X-Robots-Tag: noindex` (`mesh.caddy`).

### Services servis par l'API

Chaque service a ses routes, ses limites et sa base ; `serve` ne l'ouvre que si son option ou son réglage est présent.

| Module | Page et routes | Allumé par | Rôle |
|---|---|---|---|
| `privacy.py`, `mynode.py` | `/noeud`, `/mijn-node`, `/node`, `/api/v1/privacy` | `privacy.self_service` (vrai par défaut), avec `--live-db` | Droits sur un nœud : masquer, montrer, exporter, effacer, réclamer |
| `repeaters.py` | `/mon-repeteur`, `/mijn-repeater`, `/my-repeater`, `/api/v1/repeaters` | `--repeaters-db` et `"repeaters": {"enabled": true}` | Description d'un répéteur par son propriétaire |
| `scans.py`, `scanprep.py`, `scanpaint.py`, `repeatermesh.py` | `/api/v1/repeaters/<clé>/scan`, `/api/v1/repeaters/models` | en plus, `"repeaters": {"scans": true}` | [Scan 3D](#scans-3d-des-répéteurs) d'un répéteur |
| `feedback.py` | `/idees`, `/ideeen`, `/ideas`, `/api/v1/feedback` | `--feedback-db` | Idées et bugs : messages, votes et commentaires sans compte ; réponses, étapes et masquage réservés au propriétaire (`BEMESH_FEEDBACK_ADMIN_TOKEN`), limites par visiteur et par jour |
| `images.py`, `imageclean.py` | `/partage`, `/delen`, `/share`, `/i/<id>`, `/api/v1/images` | `--images-db` | Image partagée par un lien qui expire |
| `channels.py` | `/canaux`, `/kanalen`, `/channels`, `/api/v1/channels` | `"channels": {"enabled": true}`, avec `--live-db` | Messages de canal des derniers jours, encore chiffrés et les mêmes pour tous, lus dans le stockage ; le navigateur les déchiffre |
| `sky.py` | `/api/v1/sky` | `"sky": {"enabled": true}` | Ciel de la carte en 3D : météo (Open-Meteo ; de près, celle de l'endroit affiché) et avions (adsb.lol) du moment, demandés seulement quand quelqu'un regarde et gardés en mémoire |
| `assistant/` | `/api/v1/ask` | `--assistant-db`, une clé et l'extra `assistant` | [Merle](#assistant-assistant) |
| `support.py` | `/support`, `/api/v1/support`, boîte de réception dans `/admin` | `--support-db`, avec la salle de contrôle | Demandes des visiteurs. Sans l'équipe, l'éditeur répond à tout. Voir [support.md](support.md) |
| `team/` | les mêmes, et `/api/v1/support/phone` | `--support-team`, puis `--support-mail`, `--support-phone`, `--support-google` | [Équipe IA](#équipe-du-support-team) qui répond à ces demandes |
| `telegram.py` | aucune : le serveur interroge Telegram | `--support-telegram` et `support.telegram` | Bot Telegram de l'éditeur |
| `compute/` | `/admin`, `/api/compute/v1`, `/worker-install`, `/workers`, classements, `/api/community/v1` | `BEMESH_COMPUTE_ENABLED=1` ; `BEMESH_PUBLIC_WORKERS=1` et `BEMESH_WARDRIVE_RANKING=1` pour la page des workers et le classement wardriving | [Workers](#calcul-communautaire-compute) et salle de contrôle |

- **Droits sur un nœud.** `privacy.py` tient la liste des clés masquées et l'applique à la collecte, à l'analyse, à l'API et au direct ; il exporte et efface une clé (commande `node`). Sur la page « Mon nœud », une annonce signée portant un code à usage unique prouve la clé. `privacy.erase_queue` est désactivé par défaut : rien n'est supprimé tout seul. La table `owners` garde, à côté des paquets, qui a prouvé en dernier qu'un répéteur est à lui (action `claim`) : la clé, l'empreinte du jeton et la date.
- **« Mon répéteur ».** Une description par clé dans `repeaters.db`, que seul le jeton de `owners` modifie. La liste des propriétaires et celle des nœuds masqués sont lues à chaque requête ; `sweep()` efface toutes les 30 secondes la description d'une clé masquée ou sans propriétaire. Un signalement masque tout de suite, l'éditeur peut remettre. `pages.py` et la fiche du tableau de bord affichent `rows()` ; rien n'entre dans `report.json` ni dans l'analyse.
- **Images.** Une fiche par image dans `images.db`, l'image dans un bucket privé, servie par l'API sans cache et refusée dès l'heure de fin. `sweep()` efface l'objet puis la fiche toutes les 30 secondes et recommence si le bucket ne répond pas. Signalement, jeton de suppression, limites par réseau. `imageclean.py` réécrit le fichier JPEG, PNG ou WebP en ne recopiant que ce qui sert à dessiner l'image (liste blanche) : plus d'EXIF sauf l'orientation, ni XMP, IPTC, commentaire, vignette, ni données après la fin ; il refuse le reste.
- **Telegram.** Le bot Telegram de l'éditeur (`serve --support-telegram`, `support.telegram`), avec l'équipe ou sans : il annonce les demandes qui attendent une personne, d'après la base de `support.py`, et envoie la réponse comme `/admin`. Le serveur interroge Telegram (`getUpdates`), rien n'est ouvert. Un sujet sensible n'y est qu'un numéro et un lien. Ce que l'éditeur écrit hors d'une demande va à `team/secretary.py`. Voir [support.md](support.md#telegram).

### Scans 3D des répéteurs

Le propriétaire d'un répéteur le photographie tout autour ; son modèle remplace le modèle commun sur la carte. Mise en service : [guide du lanceur](../deploy/home/README.md#scans-3d).

- **`scans.py`** : états, photos et modèles dans la même base que `repeaters.py`, objets dans un bucket privé à part. `Scans` tient l'état (`open`, `sent`, `preparing`, `building`, `live`, `redo`), `Maker` est la tâche `scans` lancée chaque minute (`cli.py`, `deploy/home/run.py`). Un objet est inscrit dans `trash` avant d'exister et n'en sort que dans la transaction qui le rattache à quelque chose : un arrêt n'importe où ne laisse rien derrière lui.
- **`scanprep.py`** : les étapes qui ont besoin de paquets (extra `scan` : pycolmap, ONNX Runtime, Pillow), chacune dans un processus à part, sans les secrets de l'environnement :
  - `prepare`, sur le serveur ou sur une machine de confiance équipée pour cela (`scans.prepare_job()`) : poses des photos, découpage du répéteur, accord entre les découpes, qui rend à chacune ce qu'elle a oublié, photos mises de côté ;
  - `build` : le noyau, quand aucun worker ne vient ;
  - `accept` : `repeatermesh.shape` refait la surface à partir de la réponse du worker, `scanpaint.py` la peint avec les découpes, le modèle rendu depuis les photos mises de côté doit leur ressembler, puis il est écrit au format que lit `scanned.js`.
- **`repeatermesh.py`** : le noyau `repeater-mesh-v1` des workers communautaires. Il dit quelles cases d'une grille fine sont dans le répéteur, d'après ses silhouettes, sur le processeur, avec NumPy, SciPy et Numba (`run_job()`). Un worker ne reçoit aucune photo. Le site ne lui fait pas confiance : `shape()` recalcule chaque case dont la surface dépend, refuse la réponse si une seule diffère, puis fabrique lui-même les triangles. C'est rapide une fois qu'on sait où regarder, et personne ne peut écrire sur le répéteur d'un autre. `compute/mesh.py` est le côté du site : mise en file, reprise du résultat, verdict.
- **`scanpaint.py`** : les couleurs du modèle, posées par le site seul : dépliage de la surface, choix des photos qui voient chaque endroit, fusion, texture.

### Assistant (`assistant/`)

Questions en langage courant (`POST /api/v1/ask`, Merle, vue « Demander à Merle ») et résumés par IA (`insights-ai.json`), allumés par défaut et muets sans clé. Guide : [assistant.md](assistant.md).

| Module | Rôle |
|---|---|
| `__init__.py` | Réglages par défaut, recherche de la clé, `active()` |
| `service.py` | La route : boucle avec le modèle, limites, réservation du budget avant chaque appel |
| `prompt.py` | Consignes et résumé du rapport, disposés pour le cache de prompt |
| `tools.py` | Outils en lecture seule sur le `Snapshot` publié |
| `docs.py` | Recherche (BM25 et vecteurs) dans la documentation du site, y compris les guides de `docs/` listés dans `GUIDES`, et dans celle de MeshCore (`meshcore/`, copies) |
| `live.py` | Données du site en courtes fiches, pour l'index de vecteurs |
| `models.py` | Modèle suivi (dernier Opus), prix, options acceptées |
| `insights.py` | Résumé du jour et analyse d'incident |
| `store.py` | Totaux, réservations de budget, états et vecteurs ; ni question, ni réponse, ni adresse |
| `cli.py`, `evals.py` | Commande `assistant` et évaluation payante (`eval.json`) |

`pages.json` et `views.json` sont les textes que Merle cherche, `places.json` les communes belges.

### Équipe du support (`team/`)

L'équipe IA qui répond aux demandes de `support.py`. Guide : [support.md](support.md).

| Module | Rôle |
|---|---|
| `cast.py` | Les agents, leurs consignes et les textes fixes |
| `office.py` | Le trajet d'une demande, ses limites, le flux en direct |
| `mind.py` | L'appel au modèle, et l'appel à part qui cherche sur internet |
| `guard.py` | Ce qu'on retire avant le modèle, ce qu'on refuse d'envoyer ou de chercher |
| `store.py` | Le travail et ses étapes, dans la base de `support.py` |
| `mail.py` | La boîte (IMAP, SMTP, chez Hostinger ou Gmail), qui n'envoie jamais deux fois |
| `phone.py` | La ligne téléphonique, fermée sans numéro : le menu à touches, que joue la passerelle de `deploy/phone/` (Asterisk, ligne OVH), puis chaque phrase pour ElevenLabs, dont ce serveur est le modèle ; même base et mêmes contrôles |
| `google.py` | Les notes, l'agenda et le registre de l'éditeur dans Google Workspace, que le code seul écrit, avec les droits que `deploy/google/setup.py` a demandés |
| `secretary.py` | Le secrétariat de l'éditeur dans Telegram (`support.secretary`), que les agents des visiteurs ne connaissent pas : le modèle prépare, l'éditeur touche un bouton, le code exécute, dans la table `desk` |
| `evals.py` | L'essai payant des consignes (`python3 -m meshinsight.team.evals`, `eval.json`) |

### Calcul communautaire (`compute/`)

La carte nationale est partagée en tuiles vérifiées par échantillonnage ; les workers de confiance prennent aussi des tâches privées. Guides : [COMMUNITY.md](../deploy/compute/COMMUNITY.md) et [le pilote](../deploy/compute/README.md).

| Module | Rôle |
|---|---|
| `service.py` | Routes des workers, `/admin` et `/worker-install` |
| `store.py` | File, baux, contrôles, inscription des workers |
| `coordinator.py` | Côté site de la carte : partage des tuiles, contrôles, verdicts |
| `grid.py` | Calcul d'une tuile (`coverage-tile-v1`) ; son code fait l'empreinte du noyau |
| `mesh.py` | Côté site des modèles 3D des répéteurs (`repeater-mesh-v1`) |
| `offload.py` | Côté site des tâches réservées aux workers de confiance : entraînement, planificateur, étapes de l'analyse, photos |
| `worker.py` | Le worker : plusieurs slots, connexions sortantes seulement, cache des entrées |
| `egress.py` | Relais HTTPS du worker isolé, limité à deux hôtes publics |
| `community.py` | Page des workers, classements et retrait |
| `tasks.py`, `experiment.py` | Contrôle qualité des tuiles publiées ; expérience privée de découpage |
| `__main__.py` | `python3 -m meshinsight.compute` : `migrate`, `migrate-community`, `enqueue`, `assemble`, `maintain`, `ranking-hide`, `cycle`, `compare-tiles` |

### Données embarquées

| Fichier | Contenu |
|---|---|
| `brussels-eudem.json` | Relief de Bruxelles, 49 × 49 points à 1 km (Copernicus EU-DEM v1.1) |
| `brussels-clutter.json` | Bâti et végétation de Bruxelles, 201 × 201 points à 200 m |
| `belgium-boundaries.json`, `belgium-regions.json` | Limites administratives et définition des zones belges (régions, provinces) |
| `belgium-population.json.gz` | Habitants par hexagone H3 (Kontur Population, CC BY 4.0), produit par `scripts/build_population.py` |
| `web/skills/` | Guide pour agents IA (Agent Skills), publié par `discovery.py` |

Les attributions sont dans [licences-tierces.md](licences-tierces.md).

### Sous-commandes

Les options globales (`--config`, `--db`, `--quiet`) se placent **avant** la sous-commande ; `python3 -m meshinsight <commande> --help` donne le reste. Des exemples sont dans [installation.md](installation.md).

| Besoin | Sous-commandes |
|---|---|
| Collecter | `collect`, `backfill`, `live`, `mqtt`, `companion`, `import`, `map-sync` |
| Analyser et publier | `run` (collecte puis analyse), `analyze`, `locate`, `memory-rebuild`, `learn-history` |
| Servir | `serve` (API et tableau de bord, port 8081), `mcp` (stdio), `push-keys` |
| Entretenir la base | `status`, `snapshot`, `restore` |
| Préparer les grilles | `terrain`, `clutter` |
| Wardriving | `wardrive-import`, `wardrive-export`, `wardrive-mine`, `wardrive-erase` |
| Droits des personnes | `node` (masquer, exporter, effacer), `channel` (retirer un message de la page Canaux) |
| Services | `assistant` (`status`, `index`, `insights`, `eval`, `pause`, `resume`), `scans` |
| Pilote « Observateurs privés » | `private-ingest`, `private-compare` |

### Bases de données

En local, chaque base est un fichier SQLite. En production, `database.py` remplace chacune par un schéma PostgreSQL du même serveur.

| Fichier | Schéma | Contenu |
|---|---|---|
| `mesh.db` | `mesh` | La preuve radio et l'état de l'analyse (tables ci-dessous) |
| `regions/<code>/data/state.db` | `state_<code>` | L'état d'une analyse qui lit les paquets d'une autre base (`--observations-db`) : c'est le cas du calcul national en production, `state_be` |
| `wardrive.db` | `wardrive` | Relevés de wardriving |
| `push.db` | `push` | Abonnements Web Push |
| `private.db` | `private_obs` | Pilote « Observateurs privés » |
| `feedback.db`, `images.db`, `repeaters.db` | `feedback`, `images`, `repeaters` | Idées et bugs, fiches des images, descriptions et scans |
| `support.db` | `support` | Demandes, travail de l'équipe, lettres, appels, bot Telegram |
| `assistant.db` | `assistant` | Budget, totaux et vecteurs de Merle |
| `BEMESH_COMPUTE_SQLITE`, sinon PostgreSQL | `bemesh_compute` | File de calcul et workers |

Dans `mesh.db` : `packets`, `observations`, `observers`, `observer_sources` (quelle source a fourni quel observateur), `nodes`, `adverts`, `cursors` et `ingest_stats` viennent de la collecte ; `runs`, `node_history`, `hourly`, `model_state`, `link_memory` et `link_days` sont l'état accumulé d'une analyse à l'autre ; `blocked` (clés masquées), `privacy_requests` et `owners` portent les droits sur un nœud.

### Localisation des répéteurs

Un répéteur annonce parfois une position fausse, ce qui fausse les distances et donc les modèles radio. L'étape `localization` cherche où il est vraiment, par deux voies : les mesures de signal (`localization.py`) et les liens entre répéteurs (`placement.py`).

#### Stations fixes et wardriving (`localization.py`)

**Stations fixes.** L’estimateur regroupe les annonces signées reçues directement et les floods dont le dernier préfixe de deux ou trois octets est unique dans le répertoire. Le calcul utilise le SNR médian après correction de la saturation par RSSI. La pente distance–signal et les effets des stations sont calibrés sans les liaisons du répéteur étudié. Une estimation fondée uniquement sur les stations exige cinq stations calibrées, distantes d’au moins 500 m entre elles et réparties autour de la position proposée.

**Relevés mobiles.** Ils proviennent des réponses directes de découverte (`DISC`) avec une clé publique complète et des réceptions `RX` dont le préfixe de deux à quatre octets identifie un seul répéteur dans le répertoire. Les mesures sur le profil radio de la région sont regroupées par récepteur, type d’antenne et case de 500 m. Chaque récepteur mobile doit couvrir au moins cinq cases dans trois zones de 1,5 km. Une recherche sur grille ajuste la position et des niveaux radio distincts pour les stations et chaque récepteur mobile. Le wardriving peut fournir sa propre estimation lorsqu’il couvre suffisamment de directions autour du répéteur. La durée des relevés est celle de `wardrive.days` (30 jours par défaut).

**Validation.** Elle retire tour à tour une station ou une zone entière de relevés mobiles. Le rayon couvre les positions qui ajustent presque aussi bien les mesures, les variations hors zone et la sensibilité à deux autres pentes de propagation à hauteur de rue. Une correction des coordonnées annoncées exige un déplacement supérieur à ce rayon et un gain d’au moins 2 dB sur les mesures mises de côté.

Des zones sont réservées à l’évaluation de la couverture, qui écarte les zones d’entraînement des coordonnées appliquées (`wardrive.counts.location_training_excluded`).

**Ce que publie le rapport.** `nodes[].location_estimate` donne le statut et, selon les données disponibles, la méthode (`fixed`, `wardrive` ou `hybrid`), le nombre de stations, le nombre de cases par récepteur mobile retenues, le rayon de stabilité et l’erreur sur les mesures mises de côté.

**Les coordonnées estimées ne quittent jamais l’analyseur.** Elles servent aux distances et aux modèles en aval (radio, planificateur). La carte de couverture part de la position publiée. Le rapport donne la position annoncée (arrondie à environ 1 km pour un compagnon ou un capteur) et, dans `location_estimate`, l’incertitude et l’écart, sans coordonnées. Un nœud qui n’annonce pas de position n’est jamais placé (`reason: "undeclared"`).

**Réglages**, dans le bloc `localization` de la configuration :

| Clé | Défaut | Effet |
|---|---|---|
| `enabled` | `true` | `false` désactive le calcul |
| `apply` | `true` | `false` : diagnostic seulement, aucune position n'est corrigée dans les modèles |
| `max_radius_km` | 3 | Rayon au-delà duquel une estimation est refusée |
| `wardrive` | `true` | `false` revient aux seules stations |
| `links` | `true` | `false` coupe `placement.py` |
| `links_days` | 7 | Jours de liens lus |
| `links_apply` | `false` | `true` laisse les liens corriger une position dans les modèles |

#### Liens entre répéteurs (`placement.py`)

L’estimateur ci-dessus demande cinq stations autour du répéteur : il ne se prononce que sur une quinzaine d’entre eux. `placement.py` lit les liens dans les chemins de flood des `links_days` derniers jours (7 par défaut). Ses ancres sont les répéteurs de position annoncée, les observateurs et les cases de 500 m du wardriving. Un saut ne compte que si son préfixe de deux à quatre octets désigne un seul répéteur ; le résolveur, qui s’appuie sur les positions annoncées, n’intervient pas.

- **Vraisemblance** : probabilité d’un lien selon la distance et l’activité des deux nœuds, silences compris jusqu’à 60 km, puis nombre de paquets des liens observés. Le niveau de chaque répéteur (hauteur, antenne, puissance) est inconnu : il est intégré, pas estimé. Le relief n’est pas calculé : ce que les autres répéteurs du voisinage montrent de leurs propres liens corrige la loi de distance.
- **Sortie** : un point, une zone à 50 % et une zone à 80 %, dont le rayon est celui du disque de même surface. Une zone en plusieurs morceaux est signalée (`modes`).
- **Fuites** : les paramètres utilisés pour un répéteur sont ajustés sans ses liens, et sa position annoncée n’est lue qu’à la fin, pour la comparer.
- **Verdict** : `accepted` demande une position annoncée hors de la zone à 80 %, à plus de deux rayons, et un gain de 8 nats sur des ancres mises de côté. Par défaut, il reste un **diagnostic** : `links_apply` vaut `false`, et rien n’est déplacé dans les modèles. Quand les deux estimateurs se prononcent, celui des stations garde son verdict, sauf si la zone à 80 % contient la position annoncée : elle est alors conservée.

`scripts/bench_placement.py` cache la position de répéteurs et la recherche. Pli final, ouvert une seule fois, sur l’export du 23 décembre 2026 (7 jours, 279 répéteurs localisés sur 413, dont 281 actifs) :

| Méthode | Répéteurs | Médiane | P75 | P90 | `placement.py`, mêmes répéteurs |
|---|---:|---:|---:|---:|---:|
| `localization.py` | 2 | 0,18 km | 0,20 | 0,21 | 0,51 km |
| Observateur au meilleur SNR | 31 | 5,09 km | 9,47 | 19,06 | 1,51 km |
| Centroïde pondéré par le SNR | 31 | 5,09 km | 9,47 | 18,73 | 1,51 km |
| Médiane des relais liés | 279 | 5,12 km | 10,96 | 21,10 | 2,31 km |
| `placement.py` | 279 | 2,31 km | 4,23 | 10,44 | |

Les zones à 50 % et 80 % contiennent 56 % et 80 % des positions annoncées. Avec une seule ancre, l’estimation ne vaut rien (médiane de 38 km sur 7 répéteurs, zone à 80 % juste dans 43 % des cas) ; avec deux, 4,4 km.

L’étape prend environ 45 s sur l’export national avec huit fils. Sans NumPy, elle est sautée au-delà de 200 ancres.

Champs ajoutés à `location_estimate` : `sources`, `anchors`, `radius50_km`, `radius80_km`, `modes`, `declared_rank` (part de la distribution plus probable que la position annoncée) et la méthode `links`. Un répéteur `undeclared` n’a que `sources` et `anchors`.

`python3 -m meshinsight --db data/mesh.db locate [clé ou nom]` affiche les estimations dans le terminal de l’opérateur, seul endroit où leurs coordonnées apparaissent ; celles d’un répéteur `undeclared` ne sont pas calculées.

### À côté du paquet Python

| Dossier | Contenu |
|---|---|
| `frontend/` | Sources du [tableau de bord](#le-tableau-de-bord) |
| `custom_components/bemeshlink/`, `blueprints/` | Intégration Home Assistant : elle ne lit que l'API publique et a sa propre version. Voir [home-assistant.md](home-assistant.md) |
| `bbs/` | BBS MeshCore, service séparé (`deploy/bbs/`) |
| `status/` | page de statut des services, service séparé (`deploy/status/`) |
| `deploy/` | Mise en production, voir [Déploiements](#déploiements) |
| `scripts/` | Suite de tests (`run_tests.py`), lancement périodique (`run.sh`, `live.sh`), fabrication des données embarquées, du fond de carte et des modèles 3D (`blender/`), bancs d'essai (`bench_placement.py`, `compare_original.py`) |
| `tests/` | Voir [Tests et intégration continue](#tests-et-intégration-continue) |

## Le tableau de bord

```
frontend/                   application React (package.json, un vite.*.config.ts par fichier compilé)
  src/app/                  coquille (Shell.tsx), routeur hash (route.tsx), registre des vues (views.tsx),
                            direct (live.ts), alertes PWA (pwa.ts), outils pour les agents du navigateur (webmcp.ts)
  src/design/               jetons Chirp (tokens.css), composants restylés (ui/), graphiques (charts/),
                            tableaux virtualisés (DataTable), chiffres animés (Figure)
  src/views/<vue>/          une vue par dossier, avec ses tests Vitest
  src/lib/                  données du rapport (page.ts), tr() (i18n.ts), moteurs de carte, à plat et en 3D (engines/)
  src/lib/logic/            calculs en JavaScript pur, chargés aussi par Node depuis tests/js/ :
                            modèles, direct, « Suis-je entendu ? », surveillance PWA, client de wardriving
  src/pages/                scripts compilés pour des pages hors tableau de bord : canaux, modèle 3D, bureau du support
```

Vite en tire cinq fichiers, tous versionnés, si bien que pip et les tests Python n'ont pas besoin de Node.js :

| Fichier compilé (`meshinsight/web/`) | Contenu |
|---|---|
| `app/index.html` | La page, en un seul fichier (JavaScript et CSS en ligne), gabarit à jetons (`__DATA__`, `__LATE_DATA__`, `__TRANSLATIONS__`, `__TITLE__`…) |
| `app/depth.js` | Moteur de la carte en 3D, chargé quand la carte se soulève (`engines/raised.js` : relief et répéteurs dans `depth.js`, répéteurs scannés par leur propriétaire dans `scanned.js`, décor vivant dans `living.js`, `sky.js` et `tiles.js`) |
| `app/office.js` | Bureau en 3D de la page Support (`OFFICE.open`), avec three.js, depuis `pages/office/` : `room.js` (pièce, lumière), `person.js` (corps, gestes, regard), `story.js` (les étapes jouées), `camera.js`, `film.js` (rendu) ; ses fichiers sont `vendor/office-*`, faits par `scripts/blender/office/` |
| `channels.js` | Page Canaux : lecture et déchiffrement dans le navigateur |
| `model.js` | Un répéteur scanné, seul dans une page (`MODEL.viewer`) |

La tâche CI `frontend` recompile ces fichiers et échoue si l'un d'eux diffère du résultat. `frontend/src/lib/logic/` reste en JavaScript pur (ni JSX, ni TypeScript, ni React) parce que les tests Python l'exécutent sous Node.

### Du rapport à la page

`render.py` remplit la page compilée en une passe :

1. `dashboard_view(report)` réduit le rapport à ce que lit le tableau de bord.
2. `pack()` en retire les répétitions (table des clés publiques, listes d'objets en colonnes) ; `frontend/src/lib/logic/pack.js` fait l'inverse.
3. `split_view()` le coupe en deux : `__DATA__` (`FIRST_SECTIONS`, avant l'application) et `__LATE_DATA__` (le reste, après elle).
4. `render()` écrit dans `vendor/`, à côté de la page, l'application avec ses traductions, les polices, le moteur 3D de la carte (`depth.js`) et les grilles lourdes (`PARTS` : la carte de couverture ; le relief, le bâti et le champ de « Puis-je me connecter ici ? » et du planificateur), chargées à la demande par `usePart()` (`frontend/src/lib/page.ts`).

Le nom de ces fichiers suit leur contenu : le navigateur et Cloudflare les gardent un an, `publish_vendor()` retire ceux de plus de deux jours. La même vue est publiée en `dashboard.v2.json` (compact) et `dashboard.json` (tel quel, pour les onglets ouverts avant ce format).

### Ajouter une vue

1. créez `frontend/src/views/ma-vue/` avec le composant et son test Vitest (`MaVue.test.tsx`) ;
2. ajoutez son identifiant à `VIEW_IDS` dans `src/app/route.tsx` (et à `EXPERT_ONLY` si elle n'existe qu'en mode Expert), puis enregistrez-la dans `VIEWS` (libellé, icône), `VIEW_COMPONENTS` et le menu de chaque mode où elle paraît (`SIMPLE_NAV`, une famille de `EXPERT_FAMILIES`) dans `src/app/views.tsx` ;
3. lisez le rapport par `useReport()` (`src/lib/page.ts`). Une vue attend par défaut le rapport entier : si elle ne lit que des sections de `FIRST_SECTIONS` (`render.py`), ajoutez-la à `waitsForSections` (`views.tsx`) pour qu'elle s'affiche sans attendre, sinon ne changez rien. Un texte écrit par le serveur en trois langues se lit par `local(objet, "title")` ; une série horaire, par `hourly(report)` (`src/lib/hours.ts`), qui écarte les heures incomplètes ;
4. passez chaque chaîne visible dans `tr(...)` et ajoutez sa traduction dans `meshinsight/web/fr.json` et `meshinsight/web/nl.json` ;
5. faites connaître ses textes à Merle : ajoutez son dossier à `FOLDERS` dans `scripts/build_site_texts.py`, puis lancez ce script, qui réécrit `meshinsight/assistant/views.json` ;
6. lancez `npm --prefix frontend test`, `npm --prefix frontend run build` (puis versionnez `meshinsight/web/app/`, `meshinsight/web/channels.js` et `meshinsight/web/model.js`), `npm --prefix frontend run size` (350 Ko gzip au plus) et `python3 -m unittest tests.test_i18n tests.test_dashboard_view tests.test_assistant` ;
7. vérifiez la page dans un navigateur (`analyze --out site`, puis `python3 -m http.server -d site`), en thème clair et sombre, à 1 440 et 390 px.

### Les autres pages et fichiers de `web/`

| Fichiers | Page |
|---|---|
| `fr.json`, `nl.json` | Traductions du tableau de bord : français (langue par défaut) et néerlandais (`index.nl.html`), mêmes clés |
| `vendor/` | MapLibre GL JS, PMTiles, sol, répéteur, décor, fêtes et monuments de la carte en 3D, film « Le voyage d'un message », bureau du support, polices ; Leaflet pour l'annuaire belge |
| `sw.js`, `manifest*`, `app-*.png` | PWA hors ligne |
| `page.*`, `theme.*` | Coquille, pièces et thème communs des pages hors tableau de bord (`render.page`, [DESIGN.md](../DESIGN.md)) |
| `method.*.html` | Méthodologie |
| `api.*` | Page API |
| `privacy.*`, `privacy-*.json` | Vie privée et mentions légales (`/privacy`), valeurs du propriétaire dans `legal` de la configuration ; un `privacy-*.json` par service, montré seulement s'il est allumé |
| `flash.*` | Installateur web du T-Deck, avec `vendor/esptool-js-*.js` |
| `solar.*` | Soleil d'un nœud solaire : calcul, diagramme et vue par la caméra, tout dans le navigateur |
| `tropo.*` | Prévision tropo, qui lit `tropo.json` |
| `channels.*` | Canaux |
| `node.*`, `repeater.*`, `scanner.*` | « Mon nœud », « Mon répéteur » et son scan 3D |
| `feedback.*`, `image.html`, `images.*` | « Idées et bugs », « Partager une image » et page d'un lien |
| `support.*`, `support-phone.*`, `support-admin.js`, `office.json` | Support ; le téléphone s'y ajoute seulement avec un numéro ; `support-admin.js` est la boîte de réception de `/admin` |
| `community.*`, `compute-admin.*`, `install-worker.sh` | Workers et classements, salle de contrôle `/admin`, installateur servi à `/worker-install` |
| `relay.*`, `preview.png`, `preview-glyphs.*` | Pages d'un répéteur et du réseau (`pages.py`), aperçu social |
| `belgium.*` | Ancien annuaire belge (`directory.py`), plus servi en production |

## Déploiements

| Quoi | Où | Guide |
|---|---|---|
| Production : site, API, collecte, calcul national | VPS, conteneur `brumesh-origin` | [deploy/vps/README.md](../deploy/vps/README.md) |
| Lanceur, configuration et pages optionnelles de cette production | `deploy/home/` (`start.sh`, `run.py`, `lease.py`) | [deploy/home/README.md](../deploy/home/README.md) |
| Worker GPU | serveur maison | [deploy/vps/README.md](../deploy/vps/README.md#worker-gpu-à-la-maison) |
| BBS MeshCore | serveur maison | [deploy/bbs/README.md](../deploy/bbs/README.md) |
| Page de statut des services | second VPS | [deploy/status/README.md](../deploy/status/README.md) |
| Workers bénévoles et de confiance | n'importe quelle machine avec Docker | [deploy/compute/README.md](../deploy/compute/README.md) |
| Accès de l'équipe IA à Google Workspace | réglé depuis l'ordinateur du propriétaire ; rien de ce dossier ne tourne sur le serveur ni n'entre dans l'image | [deploy/google/README.md](../deploy/google/README.md) |
| Passerelle de la ligne téléphonique | serveur maison, dans son propre conteneur (Asterisk), lancé à la main ; ElevenLabs se règle depuis l'ordinateur du propriétaire | [deploy/phone/README.md](../deploy/phone/README.md) |

Chaque push sur `main` lance `.github/workflows/deploy.yml`, qui rejoue les tests, reconstruit l'image, redémarre l'origine et vérifie le site, avec retour à l'image précédente en cas d'échec. L'historique vit dans PostgreSQL chez PlanetScale et dans R2 (Cloudflare), avec une sauvegarde chaque nuit dans un bucket R2 verrouillé.

`deploy/home/run.py` lance l'API, Caddy, le broker Mosquitto et la collecte continue (`live`), puis les tâches périodiques : calcul national toutes les 30 minutes, entretien de la file de calcul toutes les 15 minutes, `map-sync` une fois par jour et `scans` chaque minute quand ils sont activés. Un bail dans la base (`lease.py`) garantit qu'une seule machine porte le site.

Le BBS (`bbs/`) est un service à part : son conteneur, sa base SQLite et ses secrets ne dépendent pas de `meshinsight`. Le tableau de bord ne fait qu'afficher un lien vers lui quand la clé `bbs_url` est configurée.

`deploy/digitalocean/` et `deploy/doks/` décrivent d'anciennes productions. L'image et les workflows y prennent encore quelques fichiers : `Dockerfile`, `runtime.py`, `smoke.py`, `mesh.caddy`, `spaces.py`, `mosquitto.conf` et la redirection de GitHub Pages.

## Tests et intégration continue

`tests/` contient un fichier par domaine (`test_resolve.py`, `test_liveness.py`, `test_radio.py`…), des scénarios de bout en bout (`test_scenarios.py` : vraie panne contre panne d'observateur), les contrôles de déploiement (`test_deploy.py`), de traduction (`test_i18n.py`) et de documentation (`test_docs.py` : liens, ancres, index des guides). Les paquets réels servant aux tests sont dans `tests/fixtures/`. Les commandes sont dans [CONTRIBUTING.md](../CONTRIBUTING.md#tests).

- **Node.js.** `tests/js/` exécute sous Node.js les modules de `frontend/src/lib/logic/`, le service worker `web/sw.js` et les scripts de plusieurs pages. Sans Node.js, ces tests sont sautés.
- **Vitest.** Les tests du tableau de bord sont à côté de chaque composant (`npm --prefix frontend test`).
- **Home Assistant.** `tests/home_assistant/` tourne à part, dans un vrai cœur Home Assistant.

### Ce que vérifie chaque job

`.github/workflows/ci.yml` tourne sur chaque pull request. Les jobs marqués « oui » sont obligatoires pour fusionner.

| Job | Ce qu'il vérifie | Obligatoire |
|---|---|---|
| `tests (Python 3.10)` à `tests (Python 3.13)` | Compilation des fichiers Python de `meshinsight/`, `scripts/`, `tests/` et `deploy/digitalocean/`, puis la suite entière, sans aucun extra. En 3.12, il installe aussi `radio-fast` et compare les postérieurs compilés au modèle de référence | oui |
| `package` | Le paquet installé par pip démarre et trouve ses fichiers hors du dépôt ; `__init__.py` et `pyproject.toml` portent la même version | oui |
| `lint` | `ruff check` (règles pyflakes) | non |
| `3D models of the repeaters` | Noyau des modèles 3D et son côté site, avec l'extra `scan` (`test_repeatermesh`, `test_compute_mesh`) | non |
| `frontend` | Vitest, tests du bureau du support qui demandent three.js, types et compilation, puis égalité avec les fichiers versionnés. Le poids de la page est affiché : au-delà de 350 Ko gzip, c'est un avertissement, pas un échec | non |
| `Home Assistant 2026.8.0` et `2026.10.4` | L'intégration dans la plus ancienne version acceptée et dans une récente | non |
| `hassfest` | Contrôle officiel du manifeste, des traductions et des actions de l'intégration | non |
| `DOKS chart and image` | Chart Helm historique, construction de l'image `runtime`, démarrage sans droits, configuration Caddy valide | non |

La CI n'installe ni l'extra `fast`, ni l'extra `gpu`, ni l'extra `assistant` : `test_fastgrid.py`, `test_learnfast.py` et les tests qui demandent le SDK d'Anthropic y sont sautés. Lancez-les chez vous quand vous touchez à ce code. Les essais dans un vrai navigateur demandent `MESHINSIGHT_BROWSER_TESTS=1`, Node.js et Chromium.

### Autres workflows

| Workflow | Déclenché par | Effet |
|---|---|---|
| `deploy.yml` | push sur `main`, à la demande | Tests en Python 3.12, puis déploiement sur le VPS par un runner auto-hébergé, une machine après l'autre s'il y en a plusieurs |
| `pages.yml` | changement de `deploy/doks/pages/` ou du workflow | Publie sur GitHub Pages la redirection vers la carte nationale |
| `huggingface.yml` | chaque nuit, changement de `deploy/huggingface/` | Publie l'instantané de validation du modèle sur Hugging Face, si `HF_TOKEN` existe |
| `home-assistant-release.yml` | nouvelle version du manifeste de l'intégration | Crée la version GitHub que HACS propose |
