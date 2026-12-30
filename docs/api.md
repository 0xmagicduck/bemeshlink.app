# API, serveur MCP et agents IA

```bash
python3 -m meshinsight analyze --out site
python3 -m meshinsight serve
```

Ouvrez `http://127.0.0.1:8081/` et cliquez sur **API**. La page `/api.html` permet d’explorer les paramètres et d’ouvrir les réponses JSON. La spécification OpenAPI 3.1 est disponible sous `/api/v1/openapi.json`. L’index `/api/v1` liste les sections, dont le score, le graphe, les horloges, la radio et le planificateur. Les collections se paginent avec `limit` et `offset`, et leur résultat fournit `next_offset`. Exemple de recherche de répéteurs régionaux en service.

```bash
curl 'http://127.0.0.1:8081/api/v1/nodes?region=true&status=up&limit=10'
```

La route `/api/v1/prefixes/suggest?lat=50.84&lon=4.36&prefix=a1b2` propose des préfixes libres pour un nouveau répéteur à cet endroit (le centre de la région par défaut) et évalue un préfixe ou une clé donnés.

Les routes `/api/v1/packets?node=<clé ou préfixe>&type=ADVERT` et `/api/v1/packets/<hash>` listent les derniers paquets passés par la région et détaillent chacun : transmissions avec le répéteur retenu, sa confiance et le second candidat, réceptions avec délai, SNR et RSSI. Les mêmes données sont publiées dans `packets.json`.

La route `/api/v1/history/<clé>` renvoie l’historique de disponibilité d’un répéteur (30 jours, 168 heures, pannes et grille jour × heure), publié aussi dans `history.json`. L’historique vient de la base du collecteur du serveur maison (PostgreSQL auto-hébergé depuis la 2.56.1).

La route `/api/v1/incidents?area=be-vbr&open=true` liste les pannes : celles en cours d’abord, puis les plus importantes des 7 derniers jours, avec le dernier signe de vie, les répéteurs coupés du réseau, ce qui a été observé à ce moment (`cause.code`, `unknown` le plus souvent) et ce qu’il faut vérifier. `/api/v1/area_reach` donne la part des messages envoyés d’une province qu’un observateur d’une autre a entendus ; une province sans observateur en état d’écouter est « non mesurée », jamais zéro.

Le serveur de l’API rend aussi des pages à partager, en trois langues : `/relais/<clé>` (`/repeater/`, `/relay/`) pour un répéteur, `/statut` (`/toestand`, `/status`) pour le réseau, `/badge/<clé>.svg?lang=nl` pour afficher un état sur un autre site. La clé peut se limiter à ses 8 premiers caractères si un seul répéteur commence ainsi. Le flux Atom `/api/v1/incidents.atom?area=be-vbr&lang=fr` annonce les pannes importantes et les groupes de répéteurs tombés dans la même heure.

La route `/api/v1/reach?lat=50.84&lon=4.36&device=street` (appareils `street`, `window` ou `roof`) indique la probabilité qu’une radio à cet endroit joigne le maillage principal, les répéteurs les plus susceptibles de répondre et un conseil. Le serveur ne journalise jamais les paramètres de requête. Le tableau de bord fait le même calcul dans le navigateur, sans envoyer la position.

Les dates du JSON sont des secondes Unix. `last_reception` indique la dernière réception réelle et `computed_at` l’heure de calcul. La carte Belgique publie le rapport `report.json`, la page API et la spécification `openapi.json`.

La section **Installer le MCP** propose un lien prérempli pour Claude, des liens d’installation pour VS Code et Cursor, et un accès à la configuration de ChatGPT. L’URL du serveur et un prompt de configuration sont copiables depuis la page. Pour le serveur public, sélectionnez **Aucune authentification** dans ChatGPT. ChatGPT et Claude ont besoin d’une URL HTTPS publique.

Pour un client MCP, déclarez la commande suivante avec un chemin absolu vers le rapport. Le processus expose en lecture seule des outils de consultation, de liste, de recherche, d’historique (`get_node_history`), de pannes (`list_incidents`), de vérification de couverture (`check_reach`), de choix de préfixe (`suggest_prefixes`) et d’exploration des paquets (`list_packets`, `get_packet`) ainsi que des ressources `brumesh://report/…` et quatre prompts guidés (`diagnose_mesh_health`, `diagnose_repeater`, `check_reach_here`, `plan_new_repeater`). Chaque outil déclare un schéma de sortie et renvoie son résultat en `structuredContent` dès la version 2025-06-18 ; les résultats et les ressources sont plafonnés à 1 Mo, avec un message invitant à resserrer la requête (pagination, filtres, identifiant exact).

```json
{
  "mcpServers": {
    "brumesh": {
      "command": "python3",
      "args": ["-m", "meshinsight", "mcp", "--report", "/chemin/absolu/site/report.json"]
    }
  }
}
```

Le module `meshinsight` doit être installé dans cet interpréteur ou importable depuis le répertoire de travail du client. L’API et le serveur MCP relisent le rapport lorsque le collecteur remplace le fichier.

Les clients distants peuvent utiliser `https://<hôte>/api/v1/mcp` en transport **Streamable HTTP** sur une instance servie par Python. Si `MESHINSIGHT_MCP_TOKEN` est défini, le client doit envoyer `Authorization: Bearer <jeton>`. Pour un client qui envoie un en-tête `Origin`, configurez son origine avec `serve --mcp-origin https://client.example.org`. Le serveur est sans état : la réponse à `initialize` porte un en-tête `Mcp-Session-Id` que le client peut renvoyer sans y être tenu, et la version négociée dans `MCP-Protocol-Version`. Les POST MCP sont limités par client (`MESHINSIGHT_MCP_RATE_PER_MINUTE`, 180 par minute par défaut).

### Être trouvé par les agents IA

Le site national se décrit aux agents, à des adresses convenues que `meshinsight/discovery.py` écrit à partir des constantes de l’API et du MCP :

| Adresse | Contenu |
|---|---|
| `/.well-known/api-catalog` | Catalogue d’API (RFC 9727) : l’API et le serveur MCP, leur spécification, leur documentation et leur état |
| `/.well-known/ai-catalog.json` | Catalogue IA (ARD) : la fiche du serveur MCP, l’API et le guide pour agents |
| `/api/v1/mcp/server-card` | Fiche du serveur MCP (SEP-2127) |
| `/.well-known/agent-skills/index.json` | Index des guides pour agents, avec l’empreinte de chacun. Un guide est un dossier de `meshinsight/web/skills/` |

L’accueil y mène par un en-tête `Link`, et `robots.txt` par une ligne `Agentmap`. `robots.txt` porte aussi les [Content Signals](https://contentsignals.org/) du site : la recherche et les réponses d’IA sont permises, l’entraînement ne l’est pas. Une instance à une autre adresse ne sert aucun de ces documents.

Le tableau de bord offre aussi quatre outils [WebMCP](https://webmachinelearning.github.io/webmcp/) à l’agent du navigateur (`frontend/src/app/webmcp.ts`) : `get_mesh_status`, `find_repeaters`, `check_reach` et `open_view`. Ils lisent le rapport déjà dans la page. La plupart de ces formats sont des brouillons : relisez leur texte avant de les changer.

### Home Assistant

L’intégration `custom_components/bemeshlink` amène dans Home Assistant la santé du réseau, vos répéteurs, les pannes et la prévision tropo, à partir de cette même API. Elle s’installe par HACS : ajoutez ce dépôt comme dépôt personnalisé de type **Intégration**. Voir [docs/home-assistant.md](home-assistant.md).
