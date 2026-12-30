# Le tableau de bord et ses pages

## Tableau de bord, API et MCP

Le tableau de bord s’ouvre en français, en mode **Simple** et en thème sombre. L’accueil réunit la disponibilité des répéteurs, la couverture estimée, les relais de la dernière heure et les alertes ; en mode Simple, les trois chiffres clés (disponibilité, couverture, évolution horaire des messages relayés) précèdent la carte depuis la 2.55.1. Le relief radio interactif (2.56.0) permet de zoomer, de retrouver le cadrage initial et de suspendre l’animation. Sélectionnez un répéteur sur la carte pour ouvrir sa fiche. Le mode **Expert** donne accès aux mesures et à la topologie. Les boutons **FR / NL / EN** et de thème permettent de changer de langue et de passer au thème clair. Après la génération, le serveur local sert le tableau de bord et l’API avec la même URL.

**Langues.** Le tableau de bord existe en français (`index.html`), en néerlandais (`index.nl.html`, servi aussi sous `/nl`) et en anglais (`index.en.html`, sous `/en`). Les traductions sont dans `meshinsight/web/fr.json` et `meshinsight/web/nl.json` ; `tests/test_i18n.py` vérifie qu’il n’en manque aucune.

**« Suis-je entendu ? »** Pour un nœud donné, la page suit en direct les réceptions de ses annonces par les observateurs. La route `/api/v1/heard?node=<8 à 64 caractères hexadécimaux de la clé>` renvoie ces réceptions sur 7 jours (200 au plus), depuis le flux en direct de l’origine.

**Contrôle #BEmesh.** `meshinsight/bemesh.py` compare chaque répéteur belge aux réglages convenus par la communauté (#BEmesh, NodeNet.be, Radio-Actief) à partir de ses propres paquets : taille du hachage de chemin, intervalle des annonces, portée, position, préfixe, horloge. La fiche du répéteur donne la commande à taper pour corriger. Le résultat est publié dans la section `bemesh` du rapport et sous `/api/v1/bemesh`.

**Idées et bugs.** `serve --feedback-db <base>` ouvre un tableau public d’idées et de bugs (`/idees`, `/ideeen`, `/ideas`) : chacun propose, vote et commente sans compte, et le propriétaire répond avec son jeton. Sur l’origine maison, l’option `BEMESH_FEEDBACK=1` l’active (voir [deploy/home/README.md](../deploy/home/README.md#page--idées-et-bugs-)).

**Partager une image.** `serve --images-db <base>` ouvre une page (`/partage`, `/delen`, `/share`) où chacun dépose une image JPEG, PNG ou WebP, choisit combien de temps elle reste et reçoit un lien. Le serveur retire les métadonnées avant de l’enregistrer dans un bucket S3 privé (`BEMESH_IMAGES_S3_*`), et l’efface à l’heure dite. Sur l’origine maison, l’option `BEMESH_IMAGES=1` l’active (voir [deploy/home/README.md](../deploy/home/README.md#page--partager-une-image-)).

**Décrire son répéteur.** Avec `"repeaters": { "enabled": true }` dans la configuration et `serve --live-db data/mesh.db --repeaters-db data/repeaters.db`, la page `/mon-repeteur` (`/mijn-repeater`, `/my-repeater`) laisse le propriétaire d’un répéteur ou d’un salon indiquer son matériel, son antenne, sa hauteur, sa puissance et son alimentation. Il n’y a pas de compte : la preuve est celle de la page « Mon nœud », une annonce signée qui porte un code à usage unique (`privacy.self_service` doit rester actif). Ce qu’il écrit paraît dans la fiche, sur la page du répéteur et sous `/api/v1/repeaters/<clé>?lang=fr`, jamais dans `report.json` ni dans l’analyse. Il faut aussi la clé de l’éditeur, `BEMESH_FEEDBACK_ADMIN_TOKEN` (24 caractères au moins), pour vérifier les descriptions signalées (voir [deploy/home/README.md](../deploy/home/README.md#page--mon-répéteur-)).

**Scanner son répéteur en 3D.** Avec `"scans": true` à côté de `"enabled": true`, la même page guide le propriétaire tout autour de son répéteur avec la caméra du téléphone, ou reprend des photos ou une vidéo déjà faites. Le reste est automatique. La commande `scans`, lancée chaque minute, place les photos (COLMAP) et découpe le répéteur (BiRefNet), ce qui demande l’extra `scan` (`pip install '.[scan]'` dans le dépôt), le fichier du réseau (`MESHINSIGHT_SCAN_NETWORK`) et environ 4 Go de mémoire ; une machine à vous peut le faire plus vite ([worker équipé](../deploy/compute/README.md#préparer-les-photos-des-scans)). Un worker communautaire reçoit des silhouettes en noir et blanc, jamais une photo, et cherche la forme sur son processeur, sans carte graphique. Le site la vérifie, y pose les couleurs, compare le modèle à des photos mises de côté, et le publie ou dit au propriétaire ce qu’il faut reprendre. Sans worker au bout de deux heures, le site le construit lui-même. Photos et modèles sont dans un bucket S3 privé (`BEMESH_SCAN_S3_*`). Le modèle prend la place de l’équipement commun sur la carte 3D et se tourne à la main sur la page du répéteur ; `/api/v1/repeaters/models` donne la liste (voir [deploy/home/README.md](../deploy/home/README.md#scans-3d)).

## PWA et alertes

Installez BeMeshLink depuis un navigateur compatible sous HTTPS ou sur localhost. Après la première visite, le dernier tableau de bord reste accessible hors ligne, avec les données et le relief mis en cache. Les tuiles OpenStreetMap se chargent avec une connexion.

Le bouton **Alertes** demande l’autorisation d’afficher des notifications. Les alertes signalent la panne récente (moins de 24 h) d’un répéteur clé dont le silence se mesure, une seule fois par panne, une baisse de l’état du réseau ou d’une zone, une province dont le trafic tombe sous 35 % de son niveau habituel, un score inférieur à 55 ou deux heures sans réception. Sur un hébergement statique, les vérifications s’exécutent pendant que le tableau de bord est ouvert. La fiche d’un répéteur propose aussi **Me prévenir en cas de panne** : chaque nouvelle panne de ce répéteur envoie alors sa propre notification, qui ouvre sa fiche au toucher.

Pour recevoir les alertes quand l’application est fermée, installez l’option `push`, configurez une paire de clés VAPID et servez le tableau de bord et l’API sur la même origine HTTPS.

```bash
python3 -m pip install '.[push]'
python3 -m meshinsight push-keys data/vapid.pem
python3 -m meshinsight serve --push-origin https://mesh.example.org
```

Exportez les trois variables avant de démarrer le serveur. Il lit `MESHINSIGHT_VAPID_PUBLIC` (clé publique P-256 non compressée en base64url), `MESHINSIGHT_VAPID_PRIVATE` (chemin du fichier PEM ou clé encodée), et `MESHINSIGHT_VAPID_SUBJECT` (adresse `mailto:` de contact). Conservez la clé privée côté serveur. Un proxy HTTPS peut transmettre les requêtes à `127.0.0.1:8081`. Les abonnements sont enregistrés dans `data/push.db`, indépendamment du rapport publié.

## Soleil d'un nœud solaire

La page `solar.html` aide à placer le panneau d'un nœud solaire. Elle montre la course du soleil pour un lieu de Belgique et un jour, puis la dessine sur l'image de la caméra du téléphone pour voir si un toit, un arbre ou une colline le cachera. Tout est calculé dans le navigateur (`meshinsight/web/solar.js`) : rien n'est envoyé ni enregistré.

La position suit les équations de la NOAA, à 0,011° près de JPL Horizons. Sur place, c'est la boussole du téléphone qui limite : la page affiche son incertitude, tient les réponses de la boussole seule pour provisoires, et demande de régler le nord sur le soleil ou sur un repère. La déclinaison magnétique vient d'un ajustement du World Magnetic Model 2025, valable jusqu'en 2030.

## Canaux

La page Canaux (`/canaux`, `/kanalen`, `/channels`) permet de lire le canal Public et les canaux `#nom`, et de suivre un canal privé dont on a la clé. Elle ne fait que lire. Le serveur donne à tout le monde le même lot de messages de canal, encore chiffrés (`/api/v1/channels`) ; le navigateur ouvre ceux dont il a la clé. La clé d'un canal privé reste sur l'appareil, sous une forme que la page peut utiliser mais plus relire, jusqu'à ce qu'on oublie le canal.

La page est désactivée par défaut, car elle rend lisibles des messages que personne n'avait publiés sur un site. Avant de l'activer, lisez la section « Canaux » qu'elle ajoute à la page Vie privée :

```json
"channels": { "enabled": true, "days": 7, "hidden_names": [] }
```

Relancez ensuite `analyze`, puis `python3 -m meshinsight serve --live-db data/mesh.db` : sans `--live-db`, la page reste fermée.

- `days` : ancienneté des messages donnés, 31 jours au plus.
- `hidden_names` : noms que la page n'affiche pas sur les canaux publics. La liste est lue au démarrage de `serve` : relancez-le après un changement. Un nom n'est pas vérifié et peut changer : c'est une aide, pas une garantie. Chaque navigateur reçoit l'empreinte de ces noms : qui connaît déjà un nom peut voir qu'il y figure.
- Pour retirer un message, prenez la référence affichée à côté de lui : `python3 -m meshinsight --db data/mesh.db channel withdraw 0123456789abcdef`. Son contenu est effacé de la base, et de celle des observateurs privés s'il y en a une. Le serveur cesse de le donner en cinq minutes au plus ; une page déjà ouverte le perd dans l'heure, ou à sa prochaine ouverture. Sur un canal privé, les appareils qui l'ont déjà reçu le gardent tant que le canal est suivi. Le journal MQTT séparé, s'il tourne, s'efface de lui-même en un jour.

La page n'envoie pas de notification : elle suit les canaux tant qu'elle est ouverte et rattrape son retard à l'ouverture. Avec Web Push, le serveur devrait savoir quels canaux vous suivez, ou réveiller votre téléphone à chaque message de tous les canaux, ce que les navigateurs interdisent.

## Ciel de la carte en 3D

`meshinsight/sky.py` donne à la carte en 3D la météo et les avions du moment (`/api/v1/sky`). La météo vient d'[Open-Meteo](https://open-meteo.com/) (CC BY 4.0, gratuit pour un usage non commercial) : 60 points tous les 0,5°, renouvelés toutes les 30 minutes au plus. De près (à partir du zoom 10), la carte demande en plus la météo de l'endroit affiché, au dixième de degré (environ 10 km) : `/api/v1/sky?near=50.8,4.4`. Le serveur interroge au plus 90 endroits par heure pour tous les visiteurs, et 5 par minute pour un même réseau ; au-delà, les 60 points suffisent. Les avions viennent d'[adsb.lol](https://adsb.lol/) (ODbL 1.0) : un relevé par minute au plus, moins souvent si le quota de 500 requêtes par jour l'exige.

Le ciel est désactivé par défaut. Pour l'activer, ajoutez `"sky": { "enabled": true }` à la configuration, relancez `analyze`, puis `serve`. Le serveur n'interroge les deux services que lorsque quelqu'un regarde la carte, garde leur dernière réponse en mémoire et ne leur transmet rien sur les visiteurs. Une météo de plus de trois heures ou des avions de plus de cinq minutes ne sont plus donnés.

Un avion n'a de nom que s'il vole sous le numéro de vol d'un opérateur (compagnie, charter, aviation d'affaires). Le serveur ne publie ni immatriculation ni identifiant OACI, et il écarte les avions signalés comme militaires ou dont le propriétaire a demandé la discrétion.

## Prévision tropo

`meshinsight/tropo.py` prévoit sur trois jours où l'air peut porter les ondes plus loin que d'habitude, sur la page `tropo.html`. L'indice est la plus forte baisse de la réfractivité avec l'altitude dans les 1 600 premiers mètres (unités N par km), calculée tous les 0,5° à partir des données d'[Open-Meteo](https://open-meteo.com/) (CC BY 4.0, gratuit pour un usage non commercial). À partir de 157, l'onde peut suivre la courbure de la Terre.

La prévision est désactivée par défaut. Pour l'activer, ajoutez `"tropo": { "enabled": true }` à la configuration : `analyze` interroge alors Open-Meteo environ toutes les six heures. Les seuils 80 et 100 viennent de 27 jours de réceptions, avec peu d'épisodes forts : c'est une tendance.

Tout est conservé dans la table `hourly`, portée `tropo` : l'indice de chaque heure pour la Belgique (`belgium`) et pour chaque point de la grille (`50.5,4.5`), et, pour chaque heure complète, le nombre de paires entendues dont l'émetteur est certain (`links`) et celui des liens inhabituels de plus de 60 km (`far_links`). Chaque renouvellement redemande les deux derniers jours : il comble une panne et remplace une prévision par une valeur plus proche de ce qui s'est passé. Aucun nœud n'y est nommé.

Merle répond aux questions sur la tropo avec l'outil `tropo` : il lit `tropo.json`, qui publie aussi la dernière semaine de l'archive (indice belge et liens inhabituels, heure par heure), et il cherche dans le texte de la page.

La couverture et le modèle radio n'utilisent pas l'indice : essayé sur 27 jours, il n'améliore pas leurs prévisions de façon prouvée ([étude](etude-modele-radio.md), section 11).

## Pilotes désactivés par défaut

Un pilote expérimental reste éteint tant qu’on ne l’allume pas :

- **Observateurs privés** (`privobs.py`, [docs/observateurs-prives.md](observateurs-prives.md)) : un broker MQTT privé alimente une base séparée (`private-ingest`), puis `private-compare` mesure ce que ces observateurs changent face à ON8AR seul, sur des blocs mis de côté.

## Assistant et support

Merle, l’assistant du site, répond aux questions sur le réseau avec Claude Opus (API d’Anthropic), à partir des chiffres publiés, et l’accueil peut montrer un résumé écrit par IA. Il est allumé par défaut mais n’appelle rien sans une clé sur le serveur, et un budget maximal par jour et par mois le borne : voir [docs/assistant.md](assistant.md). Avec la même clé, cinq agents IA répondent aux demandes de la page `/support` et, si on leur donne une boîte, aux e-mails ; ils lisent les documents du site et ceux de MeshCore, et deux d’entre eux peuvent poser une question à internet (`"team": {"web": false}` l’empêche) ; ce qu’ils ne doivent pas régler va à l’éditeur, dans `/admin`. Sans eux, c’est lui qui répond à tout : voir [docs/support.md](support.md).

### Ligne téléphonique

L’équipe peut aussi répondre au téléphone. La ligne est fermée par défaut ; il lui faut `serve --support-phone`, un numéro dans `team.phone.number` et une clé dans le fichier que nomme `MESHINSIGHT_PHONE_KEY_FILE` (`/etc/brumesh/phone.key` par défaut). Ce qu’elle dit, décide et garde : [docs/support.md](support.md#le-téléphone). Fournisseurs, réglages et essais : [deploy/phone/README.md](../deploy/phone/README.md).

### Agenda, notes et registre dans Google Workspace

L’équipe peut lire des notes et un agenda que l’éditeur écrit dans Google Workspace, tenir un registre des demandes, et prendre un rendez-vous avec l’éditeur. C’est éteint par défaut ; il lui faut `serve --support-google`, `"team": {"google": {"enabled": true}}` et le fichier que nomme `MESHINSIGHT_GOOGLE_KEY_FILE` (`/etc/brumesh/google.key` par défaut). Ce que les agents en font : [docs/support.md](support.md#google-workspace). Mise en service : [deploy/google/README.md](../deploy/google/README.md).

### Bot Telegram de l’éditeur

Un bot peut écrire à l’éditeur sur Telegram quand une demande a besoin d’une personne, et envoyer la réponse qu’il écrit là. Il est éteint par défaut ; il lui faut `serve --support-telegram`, `"support": {"telegram": true}` et la clé du bot dans le fichier que nomme `MESHINSIGHT_TELEGRAM_KEY_FILE` (`/etc/brumesh/telegram.key` par défaut). Ce que Telegram voit, et comment répondre : [docs/support.md](support.md#telegram). Mise en service : [deploy/home/README.md](../deploy/home/README.md#le-bot-telegram).

### Secrétariat de l’éditeur dans Telegram

Avec `"support": {"telegram": true, "secretary": true}`, ce bot est aussi le secrétariat de l’éditeur : il répond à ses questions sur le réseau, les demandes, son agenda et ses lettres, et ne fait rien sans qu’il touche un bouton. Éteint par défaut : voir [Le secrétariat](support.md#le-secrétariat).

## BBS : tableau d’affichage MeshCore

Le BBS (2.55.0, dossier `bbs/`) est un service séparé de l’analyse : un tableau d’affichage en texte, lisible sur le web (terminal rétro en français, clavier et mobile) et par message direct MeshCore depuis une radio Heltec V3 dédiée en firmware Companion USB. Il ne partage avec BeMeshLink ni base, ni cookies, ni identifiants, et il tourne dans son propre conteneur Docker avec sa base SQLite, ses secrets et ses sauvegardes vérifiées (voir [deploy/bbs/README.md](../deploy/bbs/README.md)).

Par radio, en message direct seulement, les commandes `MENU`, `NEWS`, `READ` et `POST` lisent et publient des messages ; `POST` demande une confirmation explicite, puis une modération si `BBS_MODERATION` est activée. `METEO [ville]` donne la météo de 13 villes belges et `RSS [source] [page]` les titres de flux (RTBF Info, VRT NWS, titres MeshCore). Les réponses radio sont limitées en taille, avec limites de débit et anti-doublons. La clé `"bbs_url"` de la configuration ajoute un lien « BBS » au menu du tableau de bord ; sans elle, rien ne change.
