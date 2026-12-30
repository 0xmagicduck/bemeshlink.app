# Wardriving : mesurer la couverture sur le terrain

Le wardriving consiste à se déplacer avec sa radio MeshCore pour noter où un répéteur répond. La carte de couverture de BeMeshLink est calculée à partir de liaisons entre répéteurs : ce que reçoit un portable dans la rue y est une hypothèse, que ces mesures vérifient et corrigent.

Ce guide s'adresse d'abord à qui veut contribuer, puis à qui héberge un serveur ou lit les chiffres :

- [Contribuer](#contribuer) : depuis le navigateur, avec MeshMapper ou depuis un T-Deck, et ce que deviennent vos mesures ;
- [Lire la vue Mesurer](#lire-la-vue-mesurer) ;
- [Recevoir les mesures sur son serveur](#recevoir-les-mesures-sur-son-serveur) : points d'entrée, clés, import, demandes d'accès et d'effacement ;
- [Comment les mesures corrigent la carte](#comment-les-mesures-corrigent-la-carte) ;
- [Exporter le dataset privé](#exporter-le-dataset-privé).

## Contribuer

| | Navigateur | MeshMapper |
|---|---|---|
| À installer | rien | l'application (Android, iPhone) |
| Région meshmapper.net active | inutile | obligatoire |
| Fonctionne en arrière-plan | non : page ouverte, écran allumé | selon l'application |
| Mesures envoyées | pings `TX`, réceptions `RX` | pings `TX`, réceptions `RX`, découvertes `DISC`, `TRACE` |

Dans les deux cas, il faut une radio compagnon MeshCore réglée sur le réseau de la région. Un simple portable suffit et reste le plus utile : la carte prédit ce que reçoit un portable sans antenne externe.

### Depuis le navigateur, sans MeshMapper

La vue *Mesurer* (*Wardriving* en mode Expert) mesure directement depuis la page, sans application ni compte. Elle demande Chrome ou Edge, sur Android ou sur ordinateur. Safari ne gère pas le Web Bluetooth : sur iPhone, il faut le navigateur Bluefy.

1. Ouvrez [la vue Mesurer](https://bemeshlink.app/#wardrive), activez le Bluetooth de la radio, puis touchez **Connecter la radio** et autorisez l'accès à la position.
2. Touchez **Commencer les mesures** et déplacez-vous. **Pinger maintenant** envoie un ping à la main.
3. Gardez la page au premier plan, écran allumé : en arrière-plan, une page cesse de lire la radio et le GPS. La page demande au téléphone de ne pas s'éteindre (Wake Lock). Vous pouvez changer de vue sans arrêter la session.
4. Touchez **Arrêter** à la fin. Les résultats partent au fil de l'eau ; ceux qu'une perte de réseau a retenus attendent dans le navigateur (2 000 au plus) et repartent seuls, ou avec **Envoyer les résultats en attente**.

**Quand un ping part.** Au plus un toutes les 30 secondes, avec une position précise à 50 m et vieille de 15 secondes au plus. Ces deux règles valent aussi pour « Pinger maintenant ».

**Ping intelligent** (activé par défaut, case à cocher sur la carte). Un ping automatique attend :

- dans un carré de 100 m déjà pingé aujourd'hui (jour UTC) depuis ce téléphone, sur le même découpage que le serveur ;
- dans une maille de la carte publiée qui compte déjà 10 pings sur 30 jours.

Le temps d'antenne va ainsi aux endroits que le modèle ne connaît pas encore : chaque ping est relayé par tous les répéteurs qui l'entendent, et le contrôle du modèle compte de toute façon un carré de 100 m une seule fois par jour. « Pinger maintenant » ignore cette attente. Case décochée, la page envoie un ping tous les 100 m parcourus.

**Ce que fait la page** (`frontend/src/lib/logic/wardrive-live.js`) :

- Elle se connecte en Web Bluetooth au service UART Nordic de la radio (`6e400001-…`).
- Elle ajoute le canal `#brumesh-wardrive` dans un emplacement libre, sans jamais en écraser un autre. Si la radio n'a plus d'emplacement, la page le dit : retirez un canal, puis reconnectez-vous.
- Un ping est un message `bm <jeton>` sur ce canal. Il ne contient aucune position, mais il porte le nom de votre radio, et toute personne à portée peut le lire.
- Pendant 8 secondes, elle lit le journal de réception brut de la radio (`PUSH_CODE_LOG_RX_DATA`), déchiffre chaque écho (AES-128-ECB, émulé avec AES-CBC de Web Crypto) et le compare au jeton.
- Le premier saut du chemin de l'écho désigne le répéteur qui a entendu le portable. Son SNR n'est retenu que s'il a été entendu directement (chemin d'un saut), sinon il vaut `null`.
- Les paquets entendus au passage donnent des éléments `RX` : dernier saut d'un flood, ou annonce d'un répéteur sans saut. Elle garde la meilleure réception de chaque répéteur et l'enregistre après une minute ou 100 m.
- Un répéteur embarqué, trop fort (RSSI ≥ −30 dBm), est ignoré.

### Avec l'application MeshMapper

[MeshMapper](https://github.com/MeshMapper) (licence MIT) envoie une copie de ses relevés à BeMeshLink. L'application officielle fonctionne telle quelle, et tout le monde peut contribuer.

1. Dans MeshMapper, ouvrez **Settings > API Endpoints** et activez le *Custom API Endpoint*.
2. Copiez `meshmapper://custom-api?url=bemeshlink.app/api/v1/wardrive&key=mesh`, puis touchez **Import from Clipboard**. Vous pouvez aussi saisir l'adresse `https://bemeshlink.app/api/v1/wardrive` et la clé publique `mesh`.
3. Laissez **Include Contact Key** activé : c'est ce qui distingue votre radio de celle des autres contributeurs.
4. Cartographiez comme d'habitude.

L'application ne transmet un envoi qu'une fois que meshmapper.net l'a accepté : vous devez donc vous trouver dans une région MeshMapper active. Une session hors ligne exportée en JSON peut être [importée par l'hébergeur du site](#importer-une-session-hors-ligne).

**Ping ou découverte ?** Un ping `TX` part sur le canal `#wardriving`, et l'application note pendant 5 secondes les répéteurs qui le répètent. Une découverte (*discovery*) est une requête sans saut : chaque répéteur qui l'entend répond avec sa clé publique complète, et le SNR est connu dans les deux sens. Les découvertes désignent le répéteur sans ambiguïté ; les pings mesurent exactement l'événement que prédit la carte. Le mieux est d'activer les deux.

### Depuis un T-Deck

Le firmware BeMeshLink pour T-Deck peut envoyer les mêmes mesures avec sa clé d'envoi, une fois en Wi-Fi et si vous le réglez pour cela. Il s'installe depuis [flash.html](https://bemeshlink.app/flash.html).

### Bien mesurer : où aller et quoi éviter

- **Suivre la liste « Où mesurer en priorité »** de la vue. Elle donne les carrés de 1 km où une mesure apprendrait le plus.
- **Varier les carrés.** Le contrôle du modèle met de côté des carrés de 1,5 km : dix passages dans le même carré valent moins qu'un passage dans dix carrés.
- **Aller aussi là où ça ne passe pas.** Les zones mortes sont celles où la physique se trompe le plus, et rien ne les apprend si personne n'y mesure.
- **Envoyer aussi les échecs.** Certaines installations de MeshMapper n'envoient jamais les découvertes restées sans réponse. La journée se lit alors comme 100 % de réussite et ne compte pas ([détail](#ce-qui-compte-comme-un-ping-réussi)).
- **Déclarer l'antenne externe.** Une antenne de voiture a son propre niveau ; non déclarée, elle fausse celui des portables.
- **Repasser régulièrement.** Le poids d'une mesure diminue de moitié tous les 30 jours dans l'apprentissage : une zone mesurée une fois en septembre ne pèse presque plus en décembre.

### Vie privée des contributeurs

**Ce que reçoit le serveur** : la position (latitude, longitude, altitude, précision) et l'heure de chaque mesure, les répéteurs entendus avec leur signal, les réglages radio, les 8 premiers caractères de la clé publique de la radio et la clé d'envoi utilisée. Mises bout à bout, ces mesures forment un trajet : elles restent sur le serveur, dans une base à part (`wardrive.db`).

**Ce que le rapport publie** : des agrégats seulement (cases de 300 m, compteurs, écarts par répéteur), jamais une trace, une heure ou un contributeur. Le [classement](#classement-des-contributeurs) est une page à part.

- Un ping entre dans le rapport le lendemain matin : l'analyse lit des jours UTC entiers, à partir de 6 h le lendemain.
- Une case publiée ne compte jamais plus de 10 pings.
- La date de la dernière mesure (`last_ts`) est arrondie au jour.

**Reprendre ou effacer ses mesures.** La section « Vos mesures » de la vue permet de télécharger tout ce que vous avez envoyé, de l'effacer et de quitter le classement ou d'y choisir un pseudo. Elle demande une **clé d'envoi individuelle**, remise par l'hébergeur du serveur, qui prouve de qui viennent les mesures. La carte oublie des mesures effacées en un jour ou deux, quand son modèle est réentraîné.

La clé publique `mesh`, qu'utilisent aussi les mesures faites depuis le navigateur, est partagée par tous et ne prouve rien. Dans ce cas, écrivez à support@bemeshlink.app avec la clé publique de votre radio.

### Classement des contributeurs

La page [/classement-wardriving](https://bemeshlink.app/classement-wardriving) classe les contributeurs par semaine ou par mois, sous un alias tiré au hasard ou un pseudo choisi. Seules les découvertes (`DISC`) comptent, avec ou sans réponse : les mesures faites depuis le navigateur n'y entrent donc pas.

Chaque maille belge d'environ 1 km vaut, une fois par période, 3 points si personne ne l'a mesurée dans les 90 jours précédents, 2 si elle l'a été un seul jour, puis 1. Un score apparaît à partir de trois mailles. Avec une clé individuelle, on quitte le classement soi-même ; avec la clé partagée, il faut écrire à support@bemeshlink.app en donnant son alias.

## Lire la vue Mesurer

La vue montre, en mode Simple comme en mode Expert :

- la **carte prédiction et réalité** : le remplissage donne la part de réponses, vert à partir d'une sur deux ; le contour donne la chance prédite ;
- **où mesurer en priorité** (`wardrive.survey`) ;
- les façons de contribuer et la section « Vos mesures ».

Le mode Expert ajoute la courbe de calibrage, les scores (log loss, Brier), les corrections en service, leur évolution heure par heure (`wardrive.history`) et le tableau des répéteurs entendus.

**Où mesurer en priorité.** La vue donne la part des habitants qui vivent dans un carré de 1 km déjà mesuré, et trente carrés non mesurés où un ping apprendrait le plus : d'abord deux par province, puis les meilleurs du pays. Ils sont classés par habitants × p (1 − p), p étant la chance prédite dans la rue, et espacés de 3 km. Le rapport détaille chaque province (`by_province`).

La liste ne repose que sur la carte de couverture et la grille de population. Elle est publiée dès qu'une instance reçoit des envois, avant le premier ping. Le 30 décembre 2026, 4,5 % des habitants vivaient dans un carré mesuré (102 carrés habités sur 27 083), contre 5,1 % le 18 décembre (107 sur 27 572) : la fenêtre ne garde que 30 jours.

## Recevoir les mesures sur son serveur

Tout ce qui suit concerne qui héberge une instance. En production, l'origine lance déjà ces points d'entrée ([deploy/home](../deploy/home/README.md)).

### Les portes du serveur

Le serveur Python les ouvre avec `--wardrive-db` ; sans cette option, elles répondent 404 :

```bash
python3 -m meshinsight serve --report site/report.json --wardrive-db data/wardrive.db
```

**`POST /api/v1/wardrive`** suit le format du *Custom API Endpoint* de MeshMapper : un corps `{"data": [...]}` et l'en-tête `X-API-Key`. Le client du navigateur utilise la même porte.

- Un envoi contient de 1 à 50 éléments (`TX`, `RX`, `DISC`, `TRACE`, `DEFER` ou `SCOPES`) et 256 Kio au plus.
- La réponse compte les éléments acceptés, déjà connus (`duplicates`) et refusés, avec la raison. Un élément refusé n'annule pas les autres.
- Un horodatage doit se situer entre 2020 et dix minutes après l'heure du serveur, et une position doit être valable.
- Au-delà de la limite de débit, la réponse est 429 avec `Retry-After`.

**`/wardrive-api.php/{status,auth,wardrive}`** est l'API propre de l'application, pour une version de l'application pointée vers ce serveur. Elle fournit la vérification de zone, des sessions `BRU-AAAAMMJJ-NNNN` avec une clé de *wire tag* par session, les battements de cœur et les envois, avec les réponses que l'application lit. Une session expire après 5 minutes sans nouvelle. La vérification de zone refuse une position imprécise à plus de 50 m ou vieille de plus de 60 secondes.

Sa zone se règle dans la configuration ; `code` compte trois lettres majuscules, et le rayon vaut 200 km par défaut :

```json
"wardrive": {"zone": {"code": "BRU", "name": "Bruxelles", "lat": 50.85, "lon": 4.35, "radius_km": 200}}
```

Les éléments reçus vont dans `wardrive.db`, à côté de la base de paquets, ou dans le schéma `wardrive` de PostgreSQL en production. `analyze` cherche la base dans cet ordre : `--wardrive-db`, la clé `wardrive_db` de la configuration, à côté de `--db`, puis à côté de `--observations-db` pour une instance régionale.

`GET /api/v1/wardrive` renvoie la section correspondante du rapport publié (voir [l'API](api.md)).

### Clés publiques et clés individuelles

MeshMapper refuse une clé vide. Chaque tableau de bord affiche donc sa propre **clé publique**, qui ne prouve pas l'identité de l'expéditeur :

- par défaut, le nom d'hôte de son instance belge : `mesh` pour la carte nationale, `brumesh` sans code de région. Les anciennes clés régionales (`brumesh`, `lggmesh`, `vlimesh`…) restent acceptées ;
- `"wardrive": {"public_key": …}` la remplace ; `null` n'en affiche et n'en accepte aucune ;
- `"wardrive": {"public_keys": […]}` fixe la liste des clés acceptées.

Tous les envois vont dans la même base, et chaque instance en lit ce qui tombe dans sa zone. La clé utilisée est enregistrée comme contributeur, ce qui indique de quel tableau de bord vient un envoi. La clé de contact de la radio distingue les appareils.

Des **clés individuelles** s'ajoutent dans la variable d'environnement `MESHINSIGHT_WARDRIVE_KEYS` (`nom=clé,nom2=clé2`, au moins 16 caractères). Le contributeur peut alors reprendre ou effacer ses mesures lui-même.

| Clé | Envois par minute et par client | Réglage |
|---|---|---|
| Publique | 30 | `wardrive.public_rate_per_minute` |
| Individuelle | 120 | `wardrive.rate_per_minute` |

### Importer une session hors ligne

```bash
python3 -m meshinsight wardrive-import export-meshmapper.json --contributor moi
```

La commande lit un export MeshMapper (`{"pings": [...]}`), un corps du *Custom API* (`{"data": [...]}`), une liste JSON ou des lignes JSON. `--contributor` donne le nom des éléments sans clé de contact (`import` par défaut) ; `--wardrive-db` choisit une autre base que le `wardrive.db` voisin de `--db`.

### Répondre à une demande d'accès ou d'effacement

Avec une clé individuelle, chacun se sert seul, depuis la vue ou par l'API : `GET` (copie) et `DELETE` (effacement et retrait du classement) sur `/api/v1/wardrive/mine`, avec l'en-tête `X-API-Key`. Une clé partagée y reçoit 403. Le propriétaire répond alors en ligne de commande, d'après la clé de contact de la radio :

```bash
python3 -m meshinsight wardrive-mine --contact <clé publique de la radio>          # copie JSON
python3 -m meshinsight wardrive-erase --contact <clé publique de la radio> --yes   # sans --yes : compte seulement
```

`--contributor <nom>` remplace `--contact` pour une clé individuelle.

Une clé de contact ne garde que 8 caractères, que n'importe qui peut imiter. `node erase` et la page « Mon nœud » n'effacent donc que les sessions ouvertes avec la clé complète. Pour retirer du classement une radio qui envoie avec la clé partagée, voir `ranking-hide` dans [le guide du calcul](performances.md).

### Durée de conservation

`"wardrive": {"retention_days": 125}` efface chaque heure les envois plus anciens, et les sessions une semaine après leur fin. Le minimum est de 121 jours : l'apprentissage lit jusqu'à 90 jours, et le classement d'un mois regarde les 90 jours qui le précèdent. Une valeur plus basse désactive les envois au démarrage, avec un message dans le journal. Par défaut (`null`), rien n'est effacé.

### Tests du client du navigateur

`tests/js/wardrive_live.mjs` vérifie le client face à une radio simulée, puis `tests/test_wardrive_live.py` fait passer ses envois par le serveur. Ces tests sont ignorés sans Node.js.

## Comment les mesures corrigent la carte

Le modèle de couverture est ajusté sur des liaisons entre répéteurs. L'écart d'un portable dans la rue (−20 dB par rapport à un nœud moyen, sur un toit) est une hypothèse. À chaque analyse, `meshinsight/wardrive.py` compare chaque ping de la région, sur 30 jours, à ce que « Puis-je me connecter ici ? » prédisait à cet endroit pour un portable dans la rue.

Trois corrections peuvent en sortir : la couche apprise, le calibrage de l'écart et la correction locale. Chacune ne s'applique que si elle prédit mieux des carrés de 1,5 km mis de côté. Le tableau « Corrections appliquées à la carte publiée » de la vue *Validation du modèle* dit lesquelles sont en service, depuis quand et avec quel gain (`wardrive.served`).

Une correction ne change d'état que lorsque l'écart apparié entre les deux scores dépasse son erreur type : en deçà, le dernier choix reste. La carte ne bascule donc pas d'une analyse à l'autre sans raison.

### Ce qui compte comme un ping réussi

Un ping `TX` réussit quand un répéteur l'a répété et que la radio a entendu cette répétition directement. C'est l'événement du modèle : une liaison qui fonctionne dans les deux sens avec un répéteur du maillage principal.

Une découverte mesure le même événement. MeshMapper téléverse un élément `DISC` par répéteur qui a répondu, ou un seul sans répéteur si personne n'a répondu. Les éléments d'une même découverte (même contact, à moins de 4 s et 150 m) comptent pour un ping, réussi si un répéteur a répondu. Avant la version 2.16.1, seuls les `TX` comptaient, si bien qu'une session MeshMapper en découverte n'apparaissait pas sur la carte de la vue Mesurer.

Certaines mesures sont écartées ou lues autrement :

- **Journées « succès seulement »** (`wardrive.success_only`, depuis la 2.60.2). Une journée d'un contributeur sans aucune découverte ratée, mais avec au moins trois pauses anormales et plus de 10 % de pauses de ce genre, vient d'une installation qui n'envoie pas les échecs. Ses découvertes ne comptent pas (`wardrive.counts.success_only`). Au 18 décembre 2026, 475 découvertes sur 1 530 étaient dans ce cas, et le taux de réussite réel était de 50 % au lieu de 72 %.
- **Répéteur disparu** (`wardrive.tx.answer_gone`). Un ping auquel seuls des répéteurs disparus depuis ont répondu compte comme un échec : la carte est tracée sans eux. Les cases publiées gardent la réponse mesurée.
- **Autre profil radio** (`other_profile`) : fréquence, bande passante ou SF différents de ceux de la région.
- **Zones ayant servi à placer un répéteur** (`location_training_excluded`) : elles ne peuvent pas juger la carte.

Les pings d'un même contributeur dans un même carré de 100 m le même jour partagent un poids de 1, et le poids cumulé d'un contributeur est plafonné à 40 par jour (`max_per_day`). L'effectif de Kish est calculé sur les poids totaux des groupes contributeur–jour–case. Répéter une mesure au même endroit ne permet donc pas de franchir seul un seuil.

### Calibrage de l'écart du portable

L'écart est ajusté par maximum de vraisemblance, avec un a priori N(0, 10²) sur la correction. L'effet propre de l'appareil et les secteurs sont intégrés comme dans `coverage.py`.

Le calibrage (±15 dB au maximum) s'applique à la couverture et à la planification à partir de `min_pings` mesures effectives de portables (50 par défaut, 200 dans la configuration d'exemple), si le log loss diminue sur les carrés géographiques mis de côté. Les antennes externes ont leur propre écart, publié à titre d'information.

### Couche apprise pour les portables

Chaque ping est prédit deux fois, avec la physique seule et avec la couche apprise. Quand la couche s'est entraînée sur les découvertes et les échos des pings (étage rue, avec un effet de rue par répéteur), chaque ping est prédit par les arbres ajustés sans les relevés de son carré de 1,5 km : liens rue et pings partagent les mêmes carrés (`wardrive.fold_of`), sinon la couche se jugerait sur ses propres données.

La couche passe sur la carte des portables si toutes ces conditions sont réunies :

- elle donne un meilleur log loss hors échantillon ;
- l'étage rue, s'il a été retenu à l'entraînement, gagne aussi sur ses carrés mis de côté ;
- il y a au moins `min_learned_pings` (150) mesures effectives de portables ;
- chaque groupe de carrés a son modèle de validation ;
- le verdict prospectif ne donne pas la physique gagnante.

La comparaison utilise les seules mesures sans antenne externe, avec le décalage que chaque modèle peut appliquer. La vue affiche aussi le score en échantillon, pour référence.

**Verdict prospectif.** Chaque ping postérieur aux données du dernier entraînement est enregistré une fois, avec ce que prédisaient la physique et la couche apprise. Les deux sont comparées sur les mêmes pings, sur 30 jours (`wardrive.prospective`). Si la physique gagne nettement, la couche ne sert plus les portables (`prospective-regression`) jusqu'à ce que les pings suivants disent l'inverse. [Le modèle de production](modele-production.md) décrit l'entraînement, ce verdict et l'état du 30 décembre 2026.

### Correction locale

Ce que les pings disent encore une fois l'écart ajusté devient une correction en logit sur une grille de 200 m, lissée par un noyau gaussien de 400 m et rétrécie vers zéro (`field_prior`). Elle ne touche la carte que là où des gens ont mesuré.

Elle ne s'applique qu'avec au moins `min_field_pings` (100) mesures effectives de portables et un meilleur log loss sur les portables des carrés mis de côté. `field: false` la désactive.

### SNR entendu par répéteur

Le SNR entendu est comparé au SNR attendu par répéteur, dans les deux sens. Une écoute n'est envoyée que décodée : le biais est donc estimé sur une loi normale tronquée au seuil de décodage, et non par une simple moyenne qui pencherait vers le haut. Quand les écoutes ne donnent qu'une limite, elle est publiée comme telle (`bound`, affichée ≤ ou ≥), sans marge d'erreur.

Un préfixe entendu qui peut désigner plusieurs répéteurs n'est attribué que si le deuxième candidat obtient moins de 25 % de la probabilité du premier. Sinon l'écoute est comptée comme ambiguë.

### Localisation des répéteurs

Les découvertes `DISC` avec une clé publique complète et les réceptions `RX` avec un préfixe long unique contribuent aussi à la [localisation des répéteurs](architecture.md#localisation-des-répéteurs). Les mesures GPS peuvent compléter les stations fixes ou suffire lorsque plusieurs zones entourent le répéteur. Le rapport indique la méthode et le rayon de stabilité de la position proposée.

### Réglages de l'analyse

Clés de la section `"wardrive"` de la configuration (`wardrive.DEFAULTS`). Celles de l'étage rue et du verdict prospectif sont dans [le modèle de production](modele-production.md#configuration).

| Clé | Défaut | Rôle |
|---|---|---|
| `days` | `30` | Jours de pings comparés à la carte |
| `margin_km` | `2` | Distance au-delà du bord de la région où un ping compte encore |
| `cell_m` | `300` | Côté des cases publiées |
| `dedupe_m` | `100` | Côté du carré où les pings d'un contributeur et d'un jour partagent un poids de 1 |
| `max_per_day` | `40` | Poids maximal d'un contributeur par jour |
| `max_pings` | `4000` | Pings gardés pour l'ajustement ; au-delà, un échantillon régulier |
| `probe_gap_s`, `probe_near_m` | `4`, `150` | Écart de temps et de distance entre les réponses d'une même découverte |
| `folds`, `fold_block_m` | `5`, `1500` | Nombre de groupes mis de côté et côté de leurs carrés |
| `min_pings` | `50` | Mesures effectives de portables avant d'appliquer l'écart |
| `prior_db`, `max_shift_db` | `10`, `15` | A priori et limite de la correction de l'écart |
| `apply` | `true` | `false` : l'écart est calculé sans être appliqué |
| `min_learned_pings` | `150` | Mesures effectives avant la couche apprise |
| `field` | `true` | Correction locale |
| `min_field_pings` | `100` | Mesures effectives avant la correction locale |
| `field_step_m`, `field_bandwidth_m` | `200`, `400` | Pas de la grille et largeur du noyau |
| `field_prior`, `field_max_logit` | `2`, `3` | Rétrécissement et limite de la correction, en logit |

Cette étape de l'analyse peut tourner sur un worker de confiance (voir [deploy/compute](../deploy/compute/README.md)), avec les mêmes chiffres. Le serveur la calcule lui-même quand aucun ne répond.

## Exporter le dataset privé

La base `wardrive.db` reçoit les relevés envoyés par MeshMapper et par la page de mesure BeMeshLink. Pour en tirer un fichier d'entraînement :

```bash
python3 -m meshinsight wardrive-export --out data/training/wardrive-v1.jsonl.gz
```

`--wardrive-db` choisit une autre base. `--since` (inclus) et `--until` (exclu) délimitent la période en ISO 8601 UTC ; sans eux, l'export couvre tout l'historique. Le même export fonctionne sur PostgreSQL dans l'environnement de l'origine. Le résumé affiche la période, le nombre de succès et d'échecs, et les volumes par type et par groupe spatial.

Chaque ligne décrit une tentative `TX` ou `DISC` :

- `type`, `ts` (secondes Unix), `lat`, `lon`, `altitude`, `altitude_ref` et `via` ;
- les paramètres radio disponibles : `power_w`, `external_antenna`, `radio_freq`, `noisefloor` ;
- `answered`, la cible à prédire ;
- `hears`, les réponses observées et leurs mesures ;
- `spatial_fold`, le groupe géographique (0 à 4), et `schema_version`, qui permet de vérifier le format au chargement.

Les réponses d'une même découverte sont regroupées, et les journées « succès seulement » sont écartées. Les réceptions `RX` et le contributeur ne sont pas exportés.

Pour prédire `answered`, gardez `hears` hors des variables d'entrée et réservez des valeurs entières de `spatial_fold` à l'évaluation. Vérifiez aussi le profil radio avant de combiner les campagnes.

Le fichier est privé : il contient des positions GPS précises avec leur heure. Conservez-le dans `data/` ou un stockage d'entraînement privé.
