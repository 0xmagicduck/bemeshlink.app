# API, serveur MCP et agents IA

Ce guide décrit comment lire les données de BeMeshLink depuis un programme : l’API JSON, le flux en direct, les pages et badges à partager, le serveur MCP pour les assistants IA et ce que le site publie pour les agents. Il s’adresse aux développeurs et aux propriétaires de répéteurs qui veulent afficher un état ailleurs.

Les routes de la spécification sont en lecture seule et sans compte, sauf celles qui envoient ou effacent des relevés de [wardriving](wardriving.md). Le site public répond à `https://bemeshlink.app/api/v1` ; votre propre instance sert la même API.

## Commencer

```bash
python3 -m meshinsight analyze --out site
python3 -m meshinsight serve
```

Ouvrez `http://127.0.0.1:8081/` et cliquez sur **API**. La page `/api.html` (`/api.nl.html`, `/api.en.html`) permet d’explorer les paramètres et d’ouvrir les réponses JSON. La spécification OpenAPI 3.1 est sous `/api/v1/openapi.json` (et `/openapi.json`), et l’index `/api/v1` liste les sections. Exemple : les répéteurs de la région en service.

```bash
curl 'http://127.0.0.1:8081/api/v1/nodes?region=true&status=up&limit=10'
```

`serve` écoute sur `127.0.0.1:8081` (`--host`, `--port`) et lit `site/report.json` (`--report`). L’API et le serveur MCP relisent le rapport lorsque le collecteur remplace le fichier.

## Forme des réponses

| Sujet | Règle |
|---|---|
| Enveloppe | `{"generated": …, "computed_at": …, "data": …}`. `/api/v1/report` rend le rapport tel quel |
| Dates | Secondes Unix, UTC. `computed_at` est l’heure de calcul ; `last_reception`, dans `meta`, la dernière réception réelle |
| Cache | Un `ETag` par réponse : renvoyez-le dans `If-None-Match` pour recevoir `304` si rien n’a changé. Sur le site public, demandez aussi `Accept-Encoding: gzip` : sans lui, l’`ETag` revient sous une forme affaiblie (`W/…`) que le serveur ne reconnaît pas |
| Méthodes | `GET` et `HEAD` |
| Autres sites | Les réponses en lecture n’ont pas d’en-tête CORS : le script d’une autre page web ne peut pas les lire. Passez par votre serveur, ou affichez un [badge](#pages-et-badges-à-partager) |
| Vie privée | Le serveur ne journalise jamais les paramètres de requête. Un nœud masqué par son propriétaire ne sort nulle part |

### Pagination et filtres

Les collections (`nodes`, `edges`, `observers`, `insights`), les pannes et les paquets se paginent avec `limit` (1 à 200, 25 par défaut) et `offset`. Le résultat contient `items`, `total`, `limit`, `offset` et `next_offset`, qui vaut `null` à la fin.

| Route | Filtres |
|---|---|
| `nodes` | `q` (morceau du nom ou début de la clé, 256 caractères au plus), `region=true\|false`, `status` : `up`, `uncertain`, `likely-down`, `down`, `idle`, `retired` |
| `observers` | `q`, `region` |
| `incidents` | `area` (par exemple `be-vbr`), `open=true\|false` |
| `packets` | `node` (clé ou préfixe, 2 à 64 caractères hexadécimaux), `type` |

Un filtre inconnu ou répété donne une erreur `400` : une faute de frappe ne passe pas inaperçue. Une requête porte 12 paramètres au plus.

### Erreurs et limites de débit

Une erreur a la forme `{"error": "…"}`.

| Code | Sens |
|---|---|
| `400` | Paramètre inconnu, répété ou hors limites |
| `404` | Route, nœud ou paquet inconnu, ou fonction éteinte sur ce serveur |
| `405` | Méthode refusée |
| `429` | Trop de requêtes : attendez le nombre de secondes de `Retry-After` |
| `503` | Rapport ou stockage indisponible pour l’instant |

| Routes | Limite par client |
|---|---|
| `/reach`, `/prefixes/suggest`, `/heard`, ensemble (et leurs équivalents MCP) | 60 par minute |
| `/api/v1/mcp` | 180 par minute (`MESHINSIGHT_MCP_RATE_PER_MINUTE`) ; chaque élément d’un lot compte |
| `/api/v1/live` | 10 flux ouverts par adresse, 200 en tout (`MESHINSIGHT_LIVE_MAX_STREAMS`) |
| Envoi de wardriving | 30 par minute avec une clé publique, 120 avec une clé individuelle |

Un client IPv6 est compté par réseau `/56`.

## Routes de l’API

Toutes commencent par `/api/v1`. La spécification OpenAPI les décrit une à une, avec leurs paramètres.

### État du réseau et pannes

| Route | Contenu |
|---|---|
| `/report` | Le rapport complet, tel que publié dans `report.json` |
| `/meta` | Fenêtre d’analyse, fraîcheur des données, nombres de paquets |
| `/summary` | L’état en mots simples : niveau, phrase, chiffres clés, problèmes en cours |
| `/score` | [Score de santé](score.md), poids des piliers et historique |
| `/areas` | Score de chaque zone belge, part empruntée à la zone parente, alertes de baisse |
| `/insights` | Constats sur le réseau (paginé) |
| `/incidents` | Pannes des répéteurs (paginé) |
| `/incidents.atom` | Les pannes importantes en [flux Atom](#flux-atom-des-pannes) |
| `/bottlenecks` | Là où ça coince : répéteurs proches de la limite légale de temps d’antenne, points de passage uniques, charge du canal par province, heures les plus chargées |
| `/hours` | Les 168 dernières heures : paquets, relais, temps d’antenne, répéteurs en panne |
| `/uptime` | Disponibilité : profondeur de l’historique, moyenne, incidents, MTBF, MTTR |
| `/history/{id}` | Disponibilité d’un répéteur |

`/api/v1/incidents?area=be-vbr&open=true` liste les pannes en cours d’abord, puis les plus importantes des 7 derniers jours, avec le dernier signe de vie, les répéteurs coupés du réseau, ce qui a été observé à ce moment (`cause.code`, `unknown` le plus souvent) et ce qu’il faut vérifier. `total` suit le filtre, `counts` reste national.

`/api/v1/history/<clé>` renvoie 30 jours, 168 heures, les pannes et une grille jour × heure ; les mêmes données sont dans `history.json`. L’historique vient de la base du collecteur : un fichier SQLite sur votre machine, PostgreSQL chez PlanetScale pour le site public depuis le 25 décembre 2026.

### Répéteurs, liens et observateurs

| Route | Contenu |
|---|---|
| `/nodes` | État, mesures et voisins des répéteurs (paginé) |
| `/nodes/{id}` | Un répéteur, avec 25 voisins au plus et son horloge |
| `/edges` | Liens radio déduits des paquets (paginé) |
| `/observers`, `/observers/{id}` | Sources d’observation et ce que chacune apporte |
| `/bemesh` | [Contrôle #BEmesh](tableau-de-bord.md#réglages-bemesh-dun-répéteur) : écart de chaque répéteur belge aux réglages de la communauté, avec la commande qui corrige |
| `/clock` | Décalage des horloges et redémarrages |
| `/collisions` | Collisions de préfixes de clé |
| `/prefixes` | Porteurs de chaque préfixe autour de la région, pondérés par leur activité |
| `/prefixes/suggest` | Préfixes libres pour un nouveau répéteur |
| `/unheard` | Répéteurs annoncés sur la carte MeshCore qu’aucun observateur n’a identifiés (seulement si cette source est allumée) |
| `/resilience` | Résistance de la topologie, points de défaillance uniques |

`/api/v1/prefixes/suggest?lat=50.84&lon=4.36&prefix=a1b2` propose des préfixes libres à cet endroit (le centre de la région par défaut) et évalue un préfixe ou une clé donnés. `lat` et `lon` vont ensemble ; `limit` va de 1 à 32 (8 par défaut) ; `prefix` compte 2 à 64 caractères hexadécimaux, en nombre pair.

### Paquets, trafic et réceptions

| Route | Contenu |
|---|---|
| `/packets` | Les derniers paquets passés par la région (paginé) |
| `/packets/{hash}` | Un paquet en détail |
| `/heard` | Où une radio a été entendue |
| `/traffic` | Trafic et temps d’antenne par heure |
| `/airtime_accounting` | Temps d’antenne des messages diffusés, surcoût des relais, rapport cyclique par bande |
| `/area_reach` | Part des messages d’une province entendue dans une autre |
| `/quality` | Qualité de la reconstitution des chemins |

`/api/v1/packets?node=<clé ou préfixe>&type=ADVERT` liste les paquets, `/api/v1/packets/<hash>` détaille chacun : transmissions avec le répéteur retenu, sa confiance et le second candidat, réceptions avec délai, SNR et RSSI. Types acceptés : `REQ`, `RESPONSE`, `TXT_MSG`, `ACK`, `ADVERT`, `GRP_TXT`, `GRP_DATA`, `ANON_REQ`, `PATH`, `TRACE`, `MULTIPART`, `CONTROL`, `RAW_CUSTOM`. Les mêmes données sont dans `packets.json` : 250 paquets au plus, dont 30 `TRACE`, et 150 transmissions par paquet.

`/api/v1/heard?node=<8 à 64 caractères hexadécimaux de la clé>` renvoie les réceptions des 7 derniers jours (200 au plus). La route demande `serve --live-db` ou `--live-mqtt-db`.

`/api/v1/area_reach` compte une province sans observateur en état d’écouter comme « non mesurée », jamais comme zéro.

### Couverture, signal et modèles

| Route | Contenu |
|---|---|
| `/reach` | Chance de joindre le réseau depuis un point |
| `/coverage` | La même probabilité sur toute la région, par type d’appareil |
| `/radio` | Modèle radio censuré, estimations par récepteur, calibrage |
| `/learned` | Couche apprise : scores hors échantillon face au modèle physique |
| `/validation` | Prévisions de couverture face aux campagnes de wardriving suivantes ([Validation](validation.md)) |
| `/planner` | Couverture, sites candidats, améliorations prévues |
| `/signal` | Mesures de signal corrigées de l’observateur |
| `/delivery` | Taux de livraison des liens et des émetteurs, avec intervalles |
| `/link_margins` | Marge SNR médiane et décile bas de chaque lien |
| `/evidence_layers` | Données de carte déclarées, mesurées et prédites, tenues séparées |
| `/models` | Paramètres appris du résolveur de sauts |

`/api/v1/reach?lat=50.84&lon=4.36&device=street` (appareils `street`, `window` ou `roof` ; `street` par défaut) indique la probabilité qu’une radio à cet endroit joigne le maillage principal, les répéteurs les plus susceptibles de répondre et un conseil. Le tableau de bord fait le même calcul dans le navigateur, sans envoyer la position.

### Wardriving

| Route | Contenu |
|---|---|
| `GET /wardrive` | Les relevés face au modèle de couverture : scores, calibrage, cellules de carte |
| `POST /wardrive` | Envoie 1 à 50 relevés, avec une clé dans `X-API-Key` |
| `GET /wardrive/mine` | Vos relevés. Demande une clé individuelle |
| `DELETE /wardrive/mine` | Efface vos relevés. Demande une clé individuelle |

`POST` répond `{success, accepted, duplicates, rejected}`. Une clé absente ou fausse donne `401`, une clé partagée sur `mine` donne `403`. Le format des relevés, les clés et les portes de MeshMapper sont dans [Wardriving](wardriving.md#les-portes-du-serveur).

## Flux en direct

`/api/v1/live` envoie chaque réception dès son arrivée, en *Server-Sent Events*. Il demande `serve --live-db` ou `--live-mqtt-db` ; sinon il répond `404`.

```bash
curl -N 'https://bemeshlink.app/api/v1/live'
```

| Événement | Contenu |
|---|---|
| `hello` | À la connexion : `generated`, `last_id`, `reset` et les 50 derniers paquets de chaque base |
| `packets` | Les nouvelles réceptions, dans `packets` |
| `report` | Une nouvelle analyse est publiée : son heure, dans `generated` |

Un commentaire `: ping` part toutes les 15 secondes. Chaque réception porte `id`, `hash`, `ts`, `observer`, `observer_name`, `snr`, `rssi`, `hops`, `path`, `direction`, `source`, `type`, `origin` et `feed`.

Pour reprendre après une coupure, renvoyez `Last-Event-ID` : le serveur rend ce qui manque s’il y a 500 réceptions de retard au plus et s’il n’a pas redémarré ; sinon `reset` vaut `true`. Au-delà du nombre de flux permis, la réponse est `503` avec `Retry-After: 5`. Le serveur relit la base toutes les secondes (`MESHINSIGHT_LIVE_POLL_SECONDS`, 60 au plus).

## Pages et badges à partager

Le serveur de l’API rend aussi des pages courtes, en trois langues, à envoyer dans une conversation ou à lier depuis un autre site.

| Adresse | Contenu |
|---|---|
| `/relais/<clé>` (`/repeater/` en néerlandais, `/relay/` en anglais) | Un répéteur |
| `/statut` (`/toestand`, `/status`) | L’état du réseau : pannes en cours, répéteurs et chance de joindre le réseau par province |
| `/rejoindre` (`/meedoen`, `/join`) | Comment rejoindre le réseau, avec les réglages radio mesurés par la dernière analyse |
| `/badge/<clé>.svg?lang=fr` | L’état d’un répéteur, en image, pour un autre site (`fr`, `nl` ou `en`) |
| `/badge/<clé>.png`, `/badge/network.png` | L’image d’aperçu d’un lien partagé |

La clé peut se limiter à ses 8 premiers caractères si un seul répéteur de la région commence ainsi ; sinon la réponse est `404`. Un nœud masqué n’a pas de page. Ces pages se gardent une minute en cache, et celles des répéteurs demandent aux moteurs de recherche de ne pas les indexer. Les données brutes (`report.json`, `/api/v1/…`) portent la même demande dans l’en-tête `X-Robots-Tag`, posé par le proxy : elles nomment des nœuds.

```html
<a href="https://bemeshlink.app/relais/<clé>"><img src="https://bemeshlink.app/badge/<clé>.svg?lang=fr" alt="État du répéteur"></a>
```

### Flux Atom des pannes

`/api/v1/incidents.atom?area=be-vbr&lang=fr` annonce les pannes importantes et les groupes de répéteurs tombés dans la même heure, dans tout lecteur de flux. Une panne y entre si le répéteur est dans le quart le plus important ou s’il en coupe d’autres du réseau. Le flux compte 50 entrées au plus.

## Fichiers publiés sans serveur

`analyze` écrit les mêmes données dans `--out`. Un hébergement statique suffit pour les donner :

| Fichier | Contenu |
|---|---|
| `report.json` | Le rapport complet |
| `dashboard.json`, `dashboard.v2.json` | Ce que lit le tableau de bord. Leur forme peut changer sans prévenir |
| `history.json` | L’historique de disponibilité |
| `packets.json` | Les derniers paquets |
| `alerts.json` | Les alertes en cours |
| `tropo.json` | La [prévision tropo](tableau-de-bord.md#prévision-tropo), si elle est allumée |
| `openapi.json` | La spécification de l’API |

## Routes hors spécification

Celles-ci servent aux pages du site. Elles n’existent que si la fonction est allumée, ne figurent pas dans OpenAPI et peuvent changer.

| Route | Page |
|---|---|
| `/api/v1/channels` | [Canaux](tableau-de-bord.md#canaux) |
| `/api/v1/sky` | [Ciel de la carte en 3D](tableau-de-bord.md#ciel-de-la-carte-en-3d) |
| `/api/v1/repeaters/<clé>`, `/api/v1/repeaters/models` | [Descriptions et modèles 3D des répéteurs](tableau-de-bord.md#mon-répéteur--décrire-son-installation) |
| `/api/v1/feedback` | [Idées et bugs](tableau-de-bord.md#idées-et-bugs) |
| `/api/v1/images` | [Partager une image](tableau-de-bord.md#partager-une-image) |
| `/api/v1/privacy/requests` | [Mon nœud](tableau-de-bord.md#mon-nœud--masquer-exporter-ou-effacer) |
| `/api/v1/ask` | [Merle](assistant.md) |
| `/api/v1/support` | [Support](support.md) |
| `/api/v1/push`, `/api/v1/push/subscriptions` | [Notifications](tableau-de-bord.md#allumer-web-push-sur-son-serveur) |
| `/api/community/v1/…` | [Pages communautaires](tableau-de-bord.md#pages-communautaires--calculateurs-et-classements) |
| `/wardrive-api.php/…` | [Portes de MeshMapper](wardriving.md#les-portes-du-serveur) |

### Surveiller une instance

Avec `serve --public-origin`, `/healthz` dit si l’instance est à jour : `status` vaut `ok`, ou `stale` avec un code `503` quand l’analyse a plus d’une heure (`MESHINSIGHT_REGIONAL_HEALTH_MAX_AGE_SECONDS`, 3600 par défaut). La réponse donne aussi l’âge de l’analyse (`analysis_age_seconds`) et `reception`, qui passe à `stale` après deux heures sans réception.

## Serveur MCP

Le serveur MCP donne les mêmes données, en lecture seule, à un assistant IA.

### Relier Claude, ChatGPT, VS Code ou Cursor

Le serveur public est à `https://bemeshlink.app/api/v1/mcp`, sans authentification. Sur la [page de l’API](https://bemeshlink.app/api.html), la section **Installer le MCP** propose un lien prérempli pour Claude, des liens d’installation pour VS Code et Cursor, et un accès à la configuration de ChatGPT, où il faut choisir **Aucune authentification**. L’adresse du serveur et un prompt de configuration sont copiables depuis la page.

ChatGPT et Claude ont besoin d’une URL HTTPS publique : une instance sur `localhost` ne leur est pas accessible. Pour elle, prenez un client local.

### Lancer le serveur sur sa machine

Pour un client MCP local, déclarez la commande suivante, avec un chemin absolu vers le rapport :

```json
{
  "mcpServers": {
    "bemeshlink": {
      "command": "python3",
      "args": ["-m", "meshinsight", "mcp", "--report", "/chemin/absolu/site/report.json"]
    }
  }
}
```

Le module `meshinsight` doit être installé dans cet interpréteur ou importable depuis le répertoire de travail du client.

### Servir le MCP par HTTP

`serve` offre le MCP sous `https://<hôte>/api/v1/mcp`, en transport **Streamable HTTP**. Un hébergement statique ne le peut pas.

| Réglage | Effet |
|---|---|
| `MESHINSIGHT_MCP_TOKEN` | Le client doit envoyer `Authorization: Bearer <jeton>` |
| `serve --mcp-origin https://client.example.org` | Accepte un client qui envoie cet en-tête `Origin` ; tout autre `Origin` reçoit `403` |
| `MESHINSIGHT_MCP_RATE_PER_MINUTE` | Requêtes par minute et par client, 180 par défaut |

Le serveur est sans état : la réponse à `initialize` porte un en-tête `Mcp-Session-Id` que le client peut renvoyer sans y être tenu, et la version négociée dans `MCP-Protocol-Version`. `GET` et `DELETE` répondent `405`. Un corps compte 65 536 octets au plus et un lot 20 requêtes au plus.

Versions du protocole : `2025-11-25`, `2025-06-18`, `2025-03-26` et `2024-11-05`.

### Outils MCP

| Outil | Paramètres | Résultat |
|---|---|---|
| `get_mesh_section` | `section`, `path`, `offset` | Une section du rapport qui n’est pas une collection |
| `list_mesh_items` | `section`, `limit`, `offset`, `q`, `region`, `status` | Une page de `nodes`, `edges`, `observers` ou `insights` |
| `get_mesh_item` | `section` (`nodes` ou `observers`), `id` | Un répéteur ou un observateur |
| `get_node_history` | `id` | La disponibilité d’un répéteur |
| `list_incidents` | `area`, `open`, `limit`, `offset` | Les pannes |
| `check_reach` | `lat`, `lon`, `device` | La chance de joindre le réseau depuis un point |
| `list_packets` | `node`, `type`, `limit`, `offset` | Les derniers paquets |
| `get_packet` | `hash` | Un paquet en détail |
| `suggest_prefixes` | `lat`, `lon`, `limit`, `prefix` | Des préfixes libres, ou l’avis sur un préfixe |

Chaque outil déclare un schéma de sortie et renvoie son résultat en `structuredContent` dès la version `2025-06-18`.

Le résultat d’un outil compte 40 000 octets au plus (60 000 pour un paquet), environ 17 000 jetons, pour tenir dans la conversation d’un assistant. Il voyage deux fois, en texte et en `structuredContent`, comme le protocole le recommande.

- Une page peut contenir moins d’éléments que `limit` : suivez `next_offset`.
- Dans une section, les longues listes sont coupées. `shortened` donne leur chemin et leur longueur complète, par exemple `{"nodes": 520}`. Une liste coupée garde son début, un historique garde sa fin.
- Une grille encodée est remplacée par `null`, dans la section comme dans `shortened` : seule l’API HTTP la donne.
- Pour lire une liste en entier, donnez son chemin dans `path`, puis avancez avec `offset` : `get_mesh_section(section="coverage", path="main", offset=0)`. Un `*` dans un chemin tient la place d’une position ou d’une clé : `provinces.*.links` se lit par `provinces.0.links`.

`tools/list` et `resources/list` n’annoncent que les sections présentes dans la dernière analyse. L’API HTTP, elle, n’est pas coupée.

### Ressources MCP

Chaque section qui n’est pas une collection est aussi une ressource, `brumesh://report/<section>`, par exemple `brumesh://report/score`. `brumesh://report/report` est le rapport complet. Une ressource se lit entière, jusqu’à 1 Mo : le rapport d’un grand réseau dépasse ce plafond, prenez plutôt une section.

### Prompts MCP

| Prompt | Paramètres | Ce qu’il guide |
|---|---|---|
| `diagnose_mesh_health` | aucun | L’état du réseau et ses causes |
| `diagnose_repeater` | `repeater` (nom, clé ou début de clé) | Ce qui arrive à un répéteur |
| `check_reach_here` | `lat`, `lon`, `device` (facultatif) | Peut-on se connecter à cet endroit |
| `plan_new_repeater` | `lat`, `lon`, `prefix` (tous facultatifs) | Où placer un répéteur et quel préfixe lui donner |

## Être trouvé par les agents IA

Le site national se décrit aux agents, à des adresses convenues que `meshinsight/discovery.py` écrit à partir des constantes de l’API et du MCP :

| Adresse | Contenu |
|---|---|
| `/.well-known/api-catalog` | Catalogue d’API (RFC 9727) : l’API et le serveur MCP, leur spécification, leur documentation et leur état |
| `/.well-known/ai-catalog.json` | Catalogue IA (ARD) : la fiche du serveur MCP, l’API et le guide pour agents |
| `/api/v1/mcp/server-card` | Fiche du serveur MCP (SEP-2127) |
| `/.well-known/agent-skills/index.json` | Index des guides pour agents, avec l’empreinte de chacun |
| `/.well-known/agent-skills/belgian-meshcore-health/SKILL.md` | Le guide lui-même. Un guide est un dossier de `meshinsight/web/skills/` |

Ces documents se lisent depuis n’importe quel site (CORS ouvert) et se gardent une heure en cache. Une instance à une autre adresse que `https://bemeshlink.app` (`serve --public-origin`) n’en sert aucun.

L’accueil y mène par un en-tête `Link`, et `robots.txt` par une ligne `Agentmap`. `robots.txt` porte aussi les [Content Signals](https://contentsignals.org/) du site : la recherche et les réponses d’IA sont permises, l’entraînement ne l’est pas. Les enregistrements DNS qui complètent ces adresses sont dans [deploy/home/README.md](../deploy/home/README.md#être-trouvé-par-les-agents-dns).

### WebMCP dans le tableau de bord

Le tableau de bord offre aussi quatre outils [WebMCP](https://webmachinelearning.github.io/webmcp/) à l’agent du navigateur (`frontend/src/app/webmcp.ts`). Ils lisent le rapport déjà dans la page.

| Outil | Effet |
|---|---|
| `get_mesh_status` | L’état du réseau |
| `find_repeaters` | Cherche des répéteurs, 20 au plus |
| `check_reach` | La chance de joindre le réseau depuis un point |
| `open_view` | Ouvre une vue du tableau de bord |

La plupart de ces formats sont des brouillons : relisez leur texte avant de les changer.

## Home Assistant

L’intégration `custom_components/bemeshlink` amène dans Home Assistant la santé du réseau, vos répéteurs, les pannes et la prévision tropo, à partir de cette même API. Elle s’installe par HACS : ajoutez ce dépôt comme dépôt personnalisé de type **Intégration**. Voir [docs/home-assistant.md](home-assistant.md).
