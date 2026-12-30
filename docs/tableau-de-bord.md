# Le tableau de bord et ses pages

Ce guide décrit ce que montre le site BeMeshLink : les vues du tableau de bord, les langues, les alertes, puis les pages facultatives et la façon de les allumer. Il s’adresse à qui lit le site et à qui fait tourner sa propre instance.

Pour produire et servir le tableau de bord, commencez par [Installer et utiliser BeMeshLink](installation.md). Les données brutes sont dans [API, serveur MCP et agents IA](api.md), le sens des chiffres dans [Méthode](methode.md), le code de l’interface dans [Architecture](architecture.md#le-tableau-de-bord).

## Ouvrir le tableau de bord

```bash
python3 -m meshinsight run --out site
python3 -m meshinsight serve
```

`serve` donne le tableau de bord et l’API à la même adresse, `http://127.0.0.1:8081/`. Les fichiers de `site/` se posent aussi tels quels sur un hébergement statique ; il y manque alors ce qui demande un serveur : le flux en direct, « Suis-je entendu ? », Merle, les notifications quand la page est fermée et les pages facultatives qui enregistrent quelque chose.

La page s’ouvre en français, en mode **Simple** et en thème sombre. Trois réglages sont en haut de l’écran ; le navigateur se souvient du thème et du mode :

- **FR / NL / EN** change de langue ;
- le bouton de thème passe au thème clair ;
- **Simple / Expert** change ce qui est montré.

Le mode Simple répond aux questions d’un habitant ou du propriétaire d’un répéteur. Le mode **Expert** ajoute les mesures, les modèles et la topologie. Un lien vers une vue réservée au mode Expert y fait passer, avec un avis et un lien pour revenir.

Sur téléphone, une barre en bas de l’écran porte Accueil, Incidents, Carte et Répéteurs ; **Plus** ouvre le reste.

## Les vues du mode Simple

| Vue | Adresse | Ce qu’elle montre |
|---|---|---|
| Accueil | `#overview` | Une phrase sur l’état du réseau, les pannes les plus importantes, là où ça coince, les pannes par province et la semaine heure par heure |
| Incidents | `#incidents` | Les pannes, avec trois onglets : Pannes, Où ça coince, Entre provinces |
| Carte | `#map` | La carte des répéteurs et de la couverture, à plat ou en 3D |
| Répéteurs | `#repeaters` | Le tableau des répéteurs, problèmes en tête |
| Provinces | `#regions` | La carte des provinces. Seulement avec un rapport national |
| Suis-je entendu ? | `#heard` | [Les réceptions de vos annonces](#suis-je-entendu-), en direct |
| Demander à Merle | `#ask` | L’assistant du site. Seulement si le serveur l’a allumé |
| Rejoindre | `#join` | Ce qu’est MeshCore, le film « Le voyage d’un message », les réglages radio et les commandes #BEmesh |
| Mesurer | `#wardrive` | Le [wardriving](wardriving.md) : envoyer des relevés depuis le navigateur et voir ceux des autres |
| Aide | `#help` | Trois questions courantes, les six états d’un répéteur et un glossaire |

### L’accueil

L’accueil commence par une phrase qui dit comment va le réseau, puis les pannes les plus importantes (quatre au plus) et deux boutons : « Puis-je me connecter ici ? » et « Suis-je entendu ? ».

La bande de la semaine rejoue les 168 dernières heures : choisissez une heure, et la carte montre le réseau tel qu’il était. Trois chiffres l’accompagnent :

- **Répéteurs suivis en service** ;
- **Habitants couverts** : dans la rue, d’après le modèle radio ;
- **Trafic relayé** : comparé au niveau habituel à ces heures-là.

### Les incidents

- **Pannes** : quel répéteur ne répond plus, depuis quand, qui a perdu son seul chemin et ce qu’il faut vérifier. Plus bas, « Cette semaine et la précédente » compare les deux sur les mêmes répéteurs.
- **Où ça coince** : les répéteurs proches de la limite légale de temps d’antenne et les points de passage uniques.
- **Entre provinces** : la part des messages d’une province qu’une autre a entendus.

### Les provinces

La carte colore chaque province selon ses pannes. Une province de moins de cinq répéteurs suivis est hachurée : trop peu pour conclure. En mode Expert, la carte peut montrer le [score de santé](score.md) à la place.

## Les vues du mode Expert

Les vues se rangent en quatre familles, dans une colonne latérale. « Accueil » y devient « Vue d’ensemble ». Les vues marquées d’un astérisque n’existent qu’en mode Expert.

| Famille | Vues |
|---|---|
| Réseau | Vue d’ensemble, Incidents, Carte, Répéteurs, Provinces, Suis-je entendu ?, Demander à Merle |
| Trafic | Paquets* (`#packets`), Trafic et temps d’antenne* (`#traffic`), Observateurs* (`#observers`) |
| Modèles | Radio et signal* (`#radio`), Validation du modèle* (`#validation`), Planification* (`#planner`), Wardriving (`#wardrive`) |
| Données | Qualité des données* (`#quality`), Aide et méthode (`#help`) |

- **Paquets** : les derniers paquets passés par la région, avec le chemin retenu, sa confiance et le second candidat.
- **Observateurs** : les stations qui écoutent et ce que chacune apporte.
- **Validation du modèle** : les prévisions de couverture comparées aux mesures faites ensuite ([Validation](validation.md)).
- **Planification** : où ajouter un répéteur, et ce qu’il apporterait aux habitants.
- **Qualité des données** : à quel point les chemins des paquets sont reconstitués avec certitude.

## La carte

La carte occupe tout l’écran. Elle répond à trois questions, à choisir en haut :

| Question | Adresse directe |
|---|---|
| **État** : qui fonctionne, qui est en panne ? | `#map` |
| **Se connecter** : une radio joint-elle le réseau ici ? | `#map?reach=1` |
| **Points faibles** : quels répéteurs en coupent d’autres ? | `#map?fragile=1` |

Des calques s’ajoutent : couverture prédite, liens entre répéteurs, liens et répéteurs fragiles, observateurs, mesures de terrain, relief. « Se connecter » calcule dans le navigateur : la position n’est pas envoyée.

Le choix **Plan / 3D** (2.74.0) couche ou dresse la carte. À la première visite, elle s’ouvre en 3D sur un grand écran assez puissant et à plat ailleurs ; le navigateur retient ensuite votre choix. En 3D, le sol suit l’altitude mesurée, la hauteur d’une colonne donne les relais des dernières 24 heures, et les paquets relayés circulent d’un répéteur à l’autre.

Les boutons de la carte permettent de zoomer, de retrouver le cadrage initial, de tourner la vue et de suspendre l’animation.

**Décor vivant** (2.85.0) ajoute la lumière du soleil à cette heure, la saison et le décor des fêtes. Il se coupe d’un bouton, et le navigateur retient ce choix. Sur un appareil réglé pour réduire les animations, la carte s’ouvre à plat et rien ne bouge. La météo et les avions du moment demandent en plus [le ciel](#ciel-de-la-carte-en-3d).

## La fiche d’un répéteur

Touchez un répéteur sur la carte, dans une liste ou dans la recherche : sa fiche s’ouvre par-dessus la vue. Son adresse est `#node=<clé>`. Elle donne :

- la panne en cours, ce qui a été observé à ce moment et ce qu’il faut faire ;
- la disponibilité sur 7 et 30 jours ;
- les voisins et les derniers paquets ;
- le [contrôle #BEmesh](#réglages-bemesh-dun-répéteur) ;
- **Me prévenir en cas de panne** ;
- les liens à partager et le badge ([API](api.md#pages-et-badges-à-partager)).

## Rechercher et partager une vue

`Ctrl` + `K` (`⌘` + `K` sur Mac), la touche `/` ou le bouton de recherche ouvrent la même fenêtre. Elle trouve un répéteur par des mots de son nom ou le début de sa clé, une vue, une province, un observateur, un paquet ou une page du site.

L’adresse suit ce que vous regardez : copiez-la pour partager une vue avec ses filtres, par exemple `#incidents?area=be-vbr&tab=between`. Les anciennes adresses `#signal`, `#method`, `#home` et `#relays` mènent toujours au bon endroit.

## Données en direct

Avec `serve --live-db` ou `--live-mqtt-db`, la page reçoit les réceptions au fil de l’eau ([flux en direct](api.md#flux-en-direct)). L’en-tête affiche l’heure du dernier paquet et signale un retard.

Quand une nouvelle analyse est publiée, la page la prend sans se recharger si personne n’a touché à la vue. Sinon, un bandeau « Nouvelle analyse » laisse choisir le moment.

## Suis-je entendu ?

Pour un nœud donné, la page suit en direct les réceptions de ses annonces par les observateurs. Envoyez une annonce depuis votre radio : la page guette pendant dix minutes, car la collecte demande les nouveaux paquets toutes les cinq minutes. Si le flux est coupé, elle redemande la liste toutes les 15 secondes, sinon une fois par minute.

La route `/api/v1/heard?node=<8 à 64 caractères hexadécimaux de la clé>` renvoie ces réceptions sur 7 jours (200 au plus). Il faut une base lue en direct : `serve --live-db data/mesh.db` ou `--live-mqtt-db`.

## Réglages #BEmesh d’un répéteur

`meshinsight/bemesh.py` compare chaque répéteur belge aux réglages convenus par la communauté (#BEmesh, NodeNet.be, Radio-Actief), à partir de ses propres paquets :

- la taille du hachage de chemin ;
- l’intervalle de ses annonces ;
- la portée (scope) ;
- la position ;
- le préfixe ;
- l’horloge et le nombre maximal de sauts sans portée, montrés à titre d’information : ils ne comptent pas dans le verdict.

La puissance d’émission, le rapport cyclique et la détection de boucle ne se voient pas dans les paquets : ils ne sont pas contrôlés.

La fiche du répéteur donne la commande à taper pour corriger. Le résultat est publié dans la section `bemesh` du rapport et sous `/api/v1/bemesh`.

## Langues

| Langue | Fichier | Adresse courte du site public |
|---|---|---|
| Français | `index.html` | `/` |
| Néerlandais | `index.nl.html` | `/nl` |
| Anglais | `index.en.html` | `/en` |

Les adresses courtes viennent du serveur web de production (Caddy) ; `serve` seul donne les fichiers. Les autres pages suivent la même règle (`solar.nl.html`, `tropo.en.html`) ou ont une adresse par langue, donnée plus bas.

Les traductions sont dans `meshinsight/web/fr.json` et `meshinsight/web/nl.json` ; les textes d’origine sont en anglais. `tests/test_i18n.py` vérifie qu’il n’en manque aucune.

## PWA et alertes

### Installer l’application

Installez BeMeshLink depuis un navigateur compatible, sous HTTPS ou sur `localhost`. Sur iPhone et iPad : **Partager**, puis **Sur l’écran d’accueil**.

Après la première visite, le dernier tableau de bord reste accessible hors ligne, avec les données et le relief mis en cache. Les tuiles du fond de carte demandent une connexion.

### Ce que les alertes signalent

Le bouton **Alertes** demande l’autorisation d’afficher des notifications. Elles signalent :

- la panne d’un répéteur clé (dans le quart le plus important, et dont le silence se mesure). Elle doit se voir sur deux analyses de suite et dater de moins de 24 heures ; elle n’est annoncée qu’une fois ;
- une baisse de l’état du réseau ou d’une zone par rapport à l’habitude ;
- une province dont le trafic tombe sous 35 % de son niveau habituel aux mêmes heures, sur deux analyses de suite ;
- un score inférieur à 55 ;
- deux heures sans aucune réception. Cette alerte remplace alors les autres.

Une notification donne trois alertes au plus, puis le nombre de celles qui restent (« et 2 de plus »).

La fiche d’un répéteur propose aussi **Me prévenir en cas de panne** : chaque nouvelle panne de ce répéteur, puis son retour, envoie sa propre notification, qui ouvre sa fiche au toucher. On peut en suivre 40 ; **Mes alertes**, dans le menu, en donne la liste.

### Quand elles arrivent

Sans réglage du serveur, et sur un hébergement statique, la page vérifie `alerts.json` chaque minute tant qu’elle est ouverte. Pour recevoir les alertes application fermée, le serveur doit offrir Web Push. Sur iPhone et iPad, les notifications n’existent que dans l’application installée.

### Allumer Web Push sur son serveur

Installez l’extra `push`, créez une paire de clés VAPID et servez le tableau de bord et l’API sur la même origine HTTPS.

```bash
python3 -m pip install '.[push]'
python3 -m meshinsight push-keys data/vapid.pem
export MESHINSIGHT_VAPID_PUBLIC=<clé affichée par push-keys>
export MESHINSIGHT_VAPID_PRIVATE=data/vapid.pem
export MESHINSIGHT_VAPID_SUBJECT=mailto:vous@example.org
python3 -m meshinsight serve --push-origin https://mesh.example.org
```

| Variable | Valeur |
|---|---|
| `MESHINSIGHT_VAPID_PUBLIC` | Clé publique P-256 non compressée, en base64url |
| `MESHINSIGHT_VAPID_PRIVATE` | Chemin du fichier PEM, ou clé encodée |
| `MESHINSIGHT_VAPID_SUBJECT` | Adresse `mailto:` de contact |

Avec `--push-origin`, les trois sont obligatoires : s’il en manque une, `serve` refuse de démarrer. L’option peut se répéter pour plusieurs origines. Conservez la clé privée côté serveur. Un proxy HTTPS peut transmettre les requêtes à `127.0.0.1:8081`.

Les abonnements sont enregistrés dans `data/push.db` (`--push-db` pour un autre chemin), indépendamment du rapport publié.

## Pages facultatives : ce qui est allumé, et comment

Le menu du tableau de bord ne montre que les pages allumées sur le serveur, et seulement dans un rapport national (`analyze --region-code be`) : ailleurs, seul le lien « BBS » s’y affiche, et les autres pages s’ouvrent par leur adresse. Les options de `config.json` se lisent au rendu et au démarrage : relancez `analyze`, puis `serve`, après un changement.

| Page | Adresse (FR, NL, EN) | Par défaut | Pour l’allumer |
|---|---|---|---|
| [Canaux](#canaux) | `/canaux`, `/kanalen`, `/channels` | Éteinte | `"channels": {"enabled": true}` et `serve --live-db` |
| [Prévision tropo](#prévision-tropo) | `tropo.html`, `.nl`, `.en` | Éteinte | `"tropo": {"enabled": true}` |
| [Ciel de la carte en 3D](#ciel-de-la-carte-en-3d) | sur la carte | Éteint | `"sky": {"enabled": true}` |
| [Soleil d’un nœud solaire](#soleil-dun-nœud-solaire) | `solar.html`, `.nl`, `.en` | Allumée | Rien |
| [Installer sur un T-Deck](#installer-le-firmware-sur-un-t-deck) | `flash.html`, `.nl`, `.en` | Allumée | Publier un firmware |
| [Mon nœud](#mon-nœud--masquer-exporter-ou-effacer) | `/noeud`, `/mijn-node`, `/node` | Allumée | `serve --live-db` ; `"privacy": {"self_service": false}` l’éteint |
| [Mon répéteur](#mon-répéteur--décrire-son-installation) | `/mon-repeteur`, `/mijn-repeater`, `/my-repeater` | Éteinte | `"repeaters": {"enabled": true}` et `serve --repeaters-db` |
| [Idées et bugs](#idées-et-bugs) | `/idees`, `/ideeen`, `/ideas` | Éteinte | `serve --feedback-db` et `BEMESH_FEEDBACK_ADMIN_TOKEN` |
| [Partager une image](#partager-une-image) | `/partage`, `/delen`, `/share` | Éteinte | `serve --images-db`, un bucket S3 et `BEMESH_FEEDBACK_ADMIN_TOKEN` |
| [Pages communautaires](#pages-communautaires--calculateurs-et-classements) | `/workers`, `/classement-calcul`, `/classement-wardriving` | Éteintes | Trois variables d’environnement |
| [Vie privée](#vie-privée) | `privacy.html`, `.nl`, `.en` | Allumée | Remplir `legal` |
| [Support](#assistant-et-support) | `/support` | Allumée là où `/admin` a un mot de passe | `serve --support-db` |
| [BBS](#bbs--tableau-daffichage-meshcore) | site séparé | Éteint | `"bbs_url": "https://…"` |

En production, le lanceur de `deploy/home` passe les options de `serve` d’après `runtime.env` et `config.json` : la mise en service de chaque page y est décrite ([deploy/home/README.md](../deploy/home/README.md)). Une page à laquelle il manque un réglage reste éteinte, avec la raison dans le journal ; le reste du site démarre. Exceptions : les pages communautaires et Web Push, dont un réglage manquant empêche `serve` de démarrer.

## Canaux

La page Canaux (`/canaux`, `/kanalen`, `/channels`) permet de lire le canal Public et les canaux `#nom`, et de suivre un canal privé dont on a la clé. Elle ne fait que lire.

Le serveur donne à tout le monde le même lot de messages de canal, encore chiffrés (`/api/v1/channels`) ; le navigateur ouvre ceux dont il a la clé. La clé d’un canal privé reste sur l’appareil, sous une forme que la page peut utiliser mais plus relire, jusqu’à ce qu’on oublie le canal.

La page n’envoie pas de notification : elle suit les canaux tant qu’elle est ouverte et rattrape son retard à l’ouverture. Avec Web Push, le serveur devrait savoir quels canaux vous suivez, ou réveiller votre téléphone à chaque message de tous les canaux, ce que les navigateurs interdisent.

### Allumer et régler la page Canaux

La page est désactivée par défaut, car elle rend lisibles des messages que personne n’avait publiés sur un site. Avant de l’activer, lisez la section « Canaux » qu’elle ajoute à la page Vie privée :

```json
"channels": { "enabled": true, "days": 7, "hidden_names": [] }
```

Relancez ensuite `analyze`, puis `python3 -m meshinsight serve --live-db data/mesh.db` : sans `--live-db`, la page reste fermée.

- `days` : ancienneté des messages donnés, 31 jours au plus.
- `hidden_names` : noms que la page n’affiche pas sur les canaux publics. La liste est lue au démarrage de `serve` : relancez-le après un changement. Un nom n’est pas vérifié et peut changer : c’est une aide, pas une garantie. Chaque navigateur reçoit l’empreinte de ces noms : qui connaît déjà un nom peut voir qu’il y figure.

### Retirer un message de canal

Prenez la référence affichée à côté de lui :

```bash
python3 -m meshinsight --db data/mesh.db channel withdraw 0123456789abcdef
```

Son contenu est effacé de la base, et de celle des observateurs privés s’il y en a une. Le serveur cesse de le donner en cinq minutes au plus ; une page déjà ouverte le perd dans l’heure, ou à sa prochaine ouverture. Sur un canal privé, les appareils qui l’ont déjà reçu le gardent tant que le canal est suivi. Le journal MQTT séparé, s’il tourne, s’efface de lui-même en un jour.

## Ciel de la carte en 3D

`meshinsight/sky.py` donne à la carte en 3D la météo et les avions du moment (`/api/v1/sky`).

Le ciel est désactivé par défaut. Pour l’activer, ajoutez `"sky": { "enabled": true }` à la configuration, relancez `analyze`, puis `serve`. Le serveur n’interroge les deux services que lorsque quelqu’un regarde la carte, garde leur dernière réponse en mémoire et ne leur transmet rien sur les visiteurs.

**Météo.** Elle vient d’[Open-Meteo](https://open-meteo.com/) (CC BY 4.0, gratuit pour un usage non commercial) : 60 points tous les 0,5°, renouvelés toutes les 30 minutes au plus. De près (à partir du zoom 10), la carte demande en plus la météo de l’endroit affiché, au dixième de degré (environ 10 km) : `/api/v1/sky?near=50.8,4.4`. Le serveur interroge au plus 90 endroits par heure pour tous les visiteurs, et 5 par minute pour un même réseau ; au-delà, les 60 points suffisent. Une météo de plus de trois heures n’est plus donnée ; celle d’un endroit précis, plus d’une heure.

**Avions.** Ils viennent d’[adsb.lol](https://adsb.lol/) (ODbL 1.0) : un relevé par minute au plus, moins souvent si le quota de 500 requêtes par jour l’exige. Des avions de plus de cinq minutes ne sont plus donnés. Un avion n’a de nom que s’il vole sous le numéro de vol d’un opérateur (compagnie, charter, aviation d’affaires). Le serveur ne publie ni immatriculation ni identifiant OACI, et il écarte les avions signalés comme militaires ou dont le propriétaire a demandé la discrétion.

La marche à suivre en production est dans [deploy/home/README.md](../deploy/home/README.md#ciel-de-la-carte-en-3d).

## Prévision tropo

`meshinsight/tropo.py` prévoit sur trois jours où l’air peut porter les ondes plus loin que d’habitude, sur la page `tropo.html`.

La prévision est désactivée par défaut. Pour l’activer, ajoutez `"tropo": { "enabled": true }` à la configuration : `analyze` interroge alors [Open-Meteo](https://open-meteo.com/) (CC BY 4.0, gratuit pour un usage non commercial) environ toutes les six heures.

**Lire l’indice.** C’est la plus forte baisse de la réfractivité avec l’altitude dans les 1 600 premiers mètres (unités N par km), calculée tous les 0,5°. À partir de 157, l’onde peut suivre la courbure de la Terre. Les seuils 80 et 100 viennent de 27 jours de réceptions, avec peu d’épisodes forts : c’est une tendance.

**Ce qui est conservé.** Tout va dans la table `hourly`, portée `tropo` :

- l’indice de chaque heure pour la Belgique (`belgium`) et pour chaque point de la grille (`50.5,4.5`) ;
- pour chaque heure complète, le nombre de paires entendues dont l’émetteur est certain (`links`) et celui des liens inhabituels de plus de 60 km (`far_links`).

Chaque renouvellement redemande les deux derniers jours : il comble une panne et remplace une prévision par une valeur plus proche de ce qui s’est passé. Aucun nœud n’y est nommé.

**Poser une question.** Merle répond aux questions sur la tropo avec l’outil `tropo` : il lit `tropo.json`, qui publie aussi la dernière semaine de l’archive (indice belge et liens inhabituels, heure par heure), et il cherche dans le texte de la page.

La couverture et le modèle radio n’utilisent pas l’indice : essayé sur 27 jours, il n’améliore pas leurs prévisions de façon prouvée ([étude](etude-modele-radio.md), section 11).

## Soleil d’un nœud solaire

La page `solar.html` aide à placer le panneau d’un nœud solaire. Elle montre la course du soleil pour un lieu de Belgique et un jour, puis la dessine sur l’image de la caméra du téléphone pour voir si un toit, un arbre ou une colline le cachera. Elle est toujours présente. Tout est calculé dans le navigateur (`meshinsight/web/solar.js`) : rien n’est envoyé ni enregistré.

La position suit les équations de la NOAA, à 0,011° près de JPL Horizons. Sur place, c’est la boussole du téléphone qui limite : la page affiche son incertitude, tient les réponses de la boussole seule pour provisoires, et demande de régler le nord sur le soleil ou sur un repère. La déclinaison magnétique vient d’un ajustement du World Magnetic Model 2025, valable jusqu’en 2030.

## Installer le firmware sur un T-Deck

La page `flash.html` écrit le firmware BeMeshLink sur un T-Deck branché en USB, sans rien installer. Il faut Chrome, Edge ou Opera sur un ordinateur (Web Serial).

Elle lit la dernière version du canal `stable` sous `/firmware/`, vérifie la taille et l’empreinte SHA-256 de l’image, puis l’écrit avec esptool-js 0.7.1. Les réglages de l’appareil restent, sauf si l’on coche « Tout effacer ». Sans firmware publié sur le serveur, la page n’a rien à installer : voir [Firmware du T-Deck](../deploy/home/README.md#firmware-du-t-deck).

## Mon nœud : masquer, exporter ou effacer

La page `/noeud` (`/mijn-node`, `/node`) laisse le propriétaire d’une radio décider de ce que le site montre d’elle. Il n’y a pas de compte : il prouve que la clé est la sienne en envoyant une annonce signée dont le nom porte un code à usage unique. Il peut alors :

- masquer son nœud, partout et tout de suite, ou le montrer à nouveau ;
- exporter ses données (50 000 lignes par liste au plus) ;
- demander leur effacement.

La page est allumée par défaut (`"privacy": {"self_service": true}`) et demande `serve --live-db`. Une demande d’effacement masque le nœud tout de suite ; la suppression elle-même attend `erase_delay_days` (7 jours) et n’est automatique que si `erase_queue` vaut `true`. Par défaut, l’éditeur la lance lui-même : voir [Masquer, exporter ou effacer un nœud](../deploy/home/README.md#masquer-exporter-ou-effacer-un-nœud).

## Mon répéteur : décrire son installation

La page `/mon-repeteur` (`/mijn-repeater`, `/my-repeater`) laisse le propriétaire d’un répéteur ou d’un salon indiquer son matériel, son antenne et son gain, sa hauteur, sa puissance, son alimentation et des remarques. La preuve est celle de la page « Mon nœud ».

Ce qu’il écrit paraît dans la fiche, sur la page du répéteur et sous `/api/v1/repeaters/<clé>?lang=fr`, jamais dans `report.json` ni dans l’analyse. Un signalement masque la description tout de suite, en attendant l’éditeur.

La page est éteinte par défaut. Il faut :

1. `"repeaters": { "enabled": true }` dans la configuration, avec `privacy.self_service` resté actif ;
2. la clé de l’éditeur, pour vérifier les descriptions signalées : `BEMESH_FEEDBACK_ADMIN_TOKEN` (24 caractères au moins) ou, à défaut, `BEMESH_COMPUTE_ADMIN_SECRET` ;
3. `serve --live-db data/mesh.db --repeaters-db data/repeaters.db`.

Voir [Page « Mon répéteur »](../deploy/home/README.md#page--mon-répéteur-).

### Scanner son répéteur en 3D

Avec `"scans": true` à côté de `"enabled": true`, la même page guide le propriétaire tout autour de son répéteur avec la caméra du téléphone, ou reprend des photos ou une vidéo déjà faites : de 24 à 90 photos de 4 Mo au plus, 6 envois par jour et par répéteur. Le reste est automatique :

1. La commande `scans`, lancée chaque minute, place les photos (COLMAP) et découpe le répéteur (BiRefNet).
2. Un worker communautaire reçoit des silhouettes en noir et blanc, jamais une photo, et cherche la forme sur son processeur, sans carte graphique. Sans worker au bout de deux heures, le site construit la forme lui-même.
3. Le site vérifie la forme, y pose les couleurs, compare le modèle à des photos mises de côté, et le publie ou dit au propriétaire ce qu’il faut reprendre.

Le modèle prend la place de l’équipement commun sur la carte 3D et se tourne à la main sur la page du répéteur ; `/api/v1/repeaters/models` donne la liste.

Côté serveur, la première étape demande l’extra `scan` (`pip install '.[scan]'` dans le dépôt), le fichier du réseau (`MESHINSIGHT_SCAN_NETWORK`) et environ 4 Go de mémoire ; une machine à vous peut la faire plus vite ([worker équipé](../deploy/compute/README.md#préparer-les-photos-des-scans)). Photos et modèles sont dans un bucket S3 privé (`BEMESH_SCAN_S3_*`), 6 Go en tout, et les photos d’un scan auquel plus personne ne touche s’effacent après 48 heures. Mise en service : [Scans 3D](../deploy/home/README.md#scans-3d).

## Idées et bugs

`serve --feedback-db <base>` ouvre un tableau public d’idées et de bugs (`/idees`, `/ideeen`, `/ideas`) : chacun propose, vote et commente sans compte, et le propriétaire répond avec son jeton (`BEMESH_FEEDBACK_ADMIN_TOKEN`, 24 caractères au moins, ou, à défaut, `BEMESH_COMPUTE_ADMIN_SECRET`). Sans ce jeton, la page reste fermée.

Un titre compte 4 à 120 caractères, un texte 4 000 au plus. Un visiteur peut écrire 30 messages par jour, et le tableau en accepte 400 par jour en tout.

En production, `BEMESH_FEEDBACK=1` dans `runtime.env` l’active : voir [Page « Idées et bugs »](../deploy/home/README.md#page--idées-et-bugs-).

## Partager une image

`serve --images-db <base>` ouvre une page (`/partage`, `/delen`, `/share`) où chacun dépose une image JPEG, PNG ou WebP de 15 Mo au plus, choisit combien de temps elle reste (une heure, un jour, 7 ou 30 jours) et reçoit un lien `/i/…`.

Le serveur retire les métadonnées avant de l’enregistrer dans un bucket S3 privé (`BEMESH_IMAGES_S3_ENDPOINT`, `_BUCKET`, `_KEY`, `_SECRET`), et l’efface dans la minute qui suit l’heure dite. La page reste fermée sans la clé de l’éditeur : `BEMESH_FEEDBACK_ADMIN_TOKEN` (24 caractères au moins) ou, à défaut, `BEMESH_COMPUTE_ADMIN_SECRET`. Un signalement masque l’image tout de suite. Limites : 6 envois par minute et 40 images présentes par réseau, 5 Go en tout.

En production, `BEMESH_IMAGES=1` dans `runtime.env` l’active : voir [Page « Partager une image »](../deploy/home/README.md#page--partager-une-image-).

## Pages communautaires : calculateurs et classements

| Page | Ce qu’elle montre | Variable |
|---|---|---|
| `/workers` | Les machines bénévoles qui calculent la carte de couverture | `BEMESH_PUBLIC_WORKERS=1`, avec `BEMESH_COMPUTE_ENABLED=1` |
| `/classement-calcul` | Le classement de ces machines, par semaine et par mois | `BEMESH_COMPUTE_ENABLED=1`, avec `BEMESH_COMPUTE_WORKER_HOST` et `BEMESH_COMPUTE_ADMIN_SECRET` |
| `/classement-wardriving` | Le classement des relevés de terrain, par semaine et par mois | `BEMESH_WARDRIVE_RANKING=1`, avec `serve --wardrive-db`, `BEMESH_WARDRIVE_SCORE_SECRET` (43 caractères au moins) et la base du calcul communautaire (PostgreSQL ou `BEMESH_COMPUTE_SQLITE`) |

Ajoutez `?lang=nl` ou `?lang=en` pour changer de langue. Chacun y figure sous un alias, jamais sous le nom de sa clé. Pour prêter une machine, la page `/workers` donne une commande à copier ; le fonctionnement est décrit dans [Calcul communautaire](performances.md#calcul-communautaire-workers-de-confiance-et-administration), l’ouverture des pages, les points, le changement d’alias et le retrait dans [COMMUNITY.md](../deploy/compute/COMMUNITY.md).

## Vie privée

`privacy.html` (`privacy.nl.html`, `privacy.en.html`, et `/privacy` sur le site public) dit ce que le site garde, pourquoi et combien de temps. Elle est écrite à chaque analyse à partir de la configuration : une page facultative allumée y ajoute sa section, et une durée non réglée y est dite comme telle.

Le responsable et ses coordonnées se remplissent dans la clé `legal` : tant qu’une valeur manque, la page affiche « à compléter ». Voir [Vie privée et mentions légales](../deploy/home/README.md#vie-privée-et-mentions-légales).

## Assistant et support

**Merle**, l’assistant du site, répond aux questions sur le réseau avec Claude Opus (API d’Anthropic), à partir des chiffres publiés, et l’accueil peut montrer un résumé écrit par IA. Il est allumé par défaut mais n’appelle rien sans une clé sur le serveur, et un budget maximal par jour et par mois le borne : voir [docs/assistant.md](assistant.md).

**Le support.** La page `/support` reçoit les demandes des visiteurs. Elle n’existe que là où `/admin` a son mot de passe. Avec la clé de Merle, cinq agents IA y répondent et, si on leur donne une boîte, répondent aussi aux e-mails (`support@bemeshlink.app` sur le site public). Ils lisent les documents du site et ceux de MeshCore, et deux d’entre eux peuvent poser une question à internet (`"team": {"web": false}` l’empêche).

Ce qu’ils ne doivent pas régler va à l’éditeur, dans `/admin`. Sans eux, c’est lui qui répond à tout : voir [docs/support.md](support.md).

### Ligne téléphonique

L’équipe peut aussi répondre au téléphone. La ligne téléphonique est fermée par défaut ; il lui faut `serve --support-phone`, un numéro dans `team.phone.number` et une clé dans le fichier que nomme `MESHINSIGHT_PHONE_KEY_FILE` (`/etc/brumesh/phone.key` par défaut). Ce qu’elle dit, décide et garde : [docs/support.md](support.md#le-téléphone). Fournisseurs, réglages et essais : [deploy/phone/README.md](../deploy/phone/README.md).

### Équipe IA dans Google Workspace : agenda, notes et registre

L’équipe peut lire des notes et un agenda que l’éditeur écrit dans Google Workspace, tenir un registre des demandes, et prendre un rendez-vous avec l’éditeur. C’est éteint par défaut ; il lui faut `serve --support-google`, `"team": {"google": {"enabled": true}}` et le fichier que nomme `MESHINSIGHT_GOOGLE_KEY_FILE` (`/etc/brumesh/google.key` par défaut). Ce que les agents en font : [docs/support.md](support.md#google-workspace). Mise en service : [deploy/google/README.md](../deploy/google/README.md).

### Bot Telegram de l’éditeur

Un bot peut écrire à l’éditeur sur Telegram quand une demande a besoin d’une personne, et envoyer la réponse qu’il écrit là. Il est éteint par défaut ; il lui faut `serve --support-telegram`, `"support": {"telegram": true}` et la clé du bot dans le fichier que nomme `MESHINSIGHT_TELEGRAM_KEY_FILE` (`/etc/brumesh/telegram.key` par défaut). Ce que Telegram voit, et comment répondre : [docs/support.md](support.md#telegram). Mise en service : [deploy/home/README.md](../deploy/home/README.md#le-bot-telegram).

### Secrétariat de l’éditeur dans Telegram

Avec `"support": {"telegram": true, "secretary": true}`, ce bot est aussi le secrétariat de l’éditeur : il répond à ses questions sur le réseau, les demandes, son agenda et ses lettres, et ne fait rien sans qu’il touche un bouton. Éteint par défaut : voir [Le secrétariat](support.md#le-secrétariat).

## BBS : tableau d’affichage MeshCore

Le BBS (2.55.0, dossier `bbs/`) est un service séparé de l’analyse : un tableau d’affichage en texte, lisible sur le web (terminal rétro en français, clavier et mobile) et par message direct MeshCore depuis une radio Heltec V3 dédiée en firmware Companion USB. Il ne partage avec le tableau de bord ni base, ni cookies, ni identifiants. Il tourne sur le serveur maison, où la radio est branchée, dans son propre conteneur Docker avec sa base SQLite, ses secrets et ses sauvegardes vérifiées.

Par radio, en message direct seulement :

| Commande | Effet |
|---|---|
| `MENU` | Rappelle les commandes |
| `NEWS [page]` | Liste les derniers messages |
| `READ <n> [partie]` | Lit un message |
| `POST` | Publie un message, après une confirmation (`OUI` ou `NON`) |
| `METEO [ville]` | La météo de 13 villes belges, Bruxelles par défaut |
| `RSS [source] [page]` | Les titres de RTBF Info, VRT NWS et MeshCore |

Une réponse radio tient en 150 octets, avec des limites de débit et un anti-doublons. Un message publié passe par une modération, sauf si `BBS_MODERATION=off`.

La clé `"bbs_url"` de la configuration, une adresse `https://`, ajoute un lien « BBS » au menu du tableau de bord ; sans elle, rien ne change. Installation et exploitation : [deploy/bbs/README.md](../deploy/bbs/README.md).

## Pilotes désactivés par défaut

Un pilote expérimental reste éteint tant qu’on ne l’allume pas :

- **Observateurs privés** (`privobs.py`, [docs/observateurs-prives.md](observateurs-prives.md)) : un broker MQTT privé alimente une base séparée (`private-ingest`), puis `private-compare` mesure ce que ces observateurs changent face à ON8AR seul, sur des blocs mis de côté.
