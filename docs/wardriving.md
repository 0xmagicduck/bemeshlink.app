# Wardriving

## Wardriving : le modèle face au terrain

Le modèle de couverture est ajusté sur des liaisons entre répéteurs. L'écart d'un portable dans la rue (−20 dB) reste une hypothèse. Les pings de wardriving la vérifient et la corrigent. `meshinsight/wardrive.py` reçoit les envois de [MeshMapper](https://github.com/MeshMapper) (application MeshCore sous licence MIT). Un ping TX est émis sur le canal `#wardriving`, et l'application note les répéteurs qui le répètent directement dans les 5 secondes. Les éléments RX, DISC et TRACE donnent en plus le SNR mesuré aux deux bouts.

Les découvertes `DISC` avec une clé publique complète et les réceptions `RX` avec un préfixe long unique contribuent aussi à la [localisation des répéteurs](architecture.md#localisation-des-répéteurs). Les mesures GPS peuvent compléter les stations fixes ou suffire lorsque plusieurs zones entourent le répéteur. Le rapport indique la méthode et le rayon de stabilité de la position proposée.

### Depuis le navigateur, sans MeshMapper

L'onglet *Mesurer* (*Wardriving* en mode Expert) wardrive directement depuis la page (`frontend/src/lib/logic/wardrive-live.js`), sans application ni compte, et sans dépendre d'une région meshmapper.net. La page se connecte en Web Bluetooth à la radio compagnon MeshCore (service UART Nordic `6e400001-…`) et lit la position du téléphone. Elle fonctionne dans Chrome et Edge sur Android et sur ordinateur. Safari ne gère pas le Web Bluetooth : sur iPhone, il faut le navigateur Bluefy.

- La page ajoute le canal `#brumesh-wardrive` dans un emplacement libre de la radio, sans jamais en écraser un autre.
- Un ping est un message `bm <jeton>` envoyé sur ce canal. Il ne contient aucune position.
- La page part ensuite à l'écoute du journal de réception brut de la radio (`PUSH_CODE_LOG_RX_DATA`). Elle déchiffre chaque écho (AES-128-ECB, émulé avec AES-CBC de Web Crypto) et le compare au jeton.
- Le premier saut du chemin de l'écho désigne le répéteur qui a entendu le portable. Son SNR n'est retenu que s'il a été entendu directement (chemin d'un saut), sinon il vaut `null`.
- Les paquets entendus au passage donnent des éléments RX : dernier saut d'un flood, ou annonce d'un répéteur sans saut.
- Un répéteur embarqué, trop fort (RSSI ≥ −30 dBm), est ignoré.
- Pour l'airtime, un ping part au plus toutes les 30 secondes, et seulement après 100 m de déplacement, avec une position précise à 50 m. Le contrôle du modèle compte de toute façon un carré de 100 m une seule fois par jour.
- **Ping intelligent** (activé par défaut, case à cocher sur la carte) : un ping automatique attend dans un carré de 100 m déjà pingé aujourd'hui depuis ce téléphone, sur le même découpage que le serveur (projection `planner.Proj` autour du centre de la région, jour UTC), ou dans une maille de la carte publiée qui compte déjà 10 pings sur 30 jours. Le temps d'antenne va aux endroits que le modèle ne connaît pas encore. « Pinger maintenant » envoie toujours. Désactivé, la page revient à un ping tous les 100 m.
- Les résultats sont envoyés à la porte publique au format MeshMapper. Une file conservée dans le navigateur garde les envois en attente pendant une perte de réseau.
- Le navigateur doit rester au premier plan, écran allumé (Wake Lock) : en arrière-plan, une page cesse de lire la radio et le GPS.

`tests/js/wardrive_live.mjs` vérifie le client face à une radio simulée, puis `tests/test_wardrive_live.py` fait passer ses envois par le serveur. Ces tests sont ignorés sans Node.js.

### Les portes du serveur

Deux portes d'entrée sont disponibles sur le serveur Python (`serve --wardrive-db`) :

- **`POST /api/v1/wardrive`**, au format du *Custom API Endpoint* de l'application (`{"data": [...]}`, en-tête `X-API-Key`). L'application officielle fonctionne telle quelle, et tout le monde peut contribuer. Dans MeshMapper, ouvrez *Settings > API Endpoints*, puis saisissez `https://bemeshlink.app/api/v1/wardrive` et la clé publique du tableau de bord (`mesh`). Vous pouvez aussi importer `meshmapper://custom-api?url=bemeshlink.app/api/v1/wardrive&key=mesh` avec *Import from Clipboard*. L'application ne transmet un envoi qu'une fois que meshmapper.net l'a accepté : le contributeur doit donc se trouver dans une région MeshMapper active.
- **`/wardrive-api.php/{status,auth,wardrive}`**, l'API propre de l'application, pour une version de l'application pointée vers ce serveur. Elle fournit la vérification de zone, des sessions `BRU-AAAAMMJJ-NNNN` avec une clé de *wire tag* par session, les battements de cœur et les envois, avec les réponses que l'application lit.

L'application refuse une clé vide. Chaque tableau de bord affiche donc sa propre clé publique : le nom d'hôte de son instance belge (`mesh` pour la carte nationale ; les anciennes clés régionales `brumesh`, `lggmesh`, `vlimesh`… restent acceptées), ou `"wardrive": {"public_key": …}` (`null` pour n'en afficher aucune). Le serveur accepte toutes ces clés (ou la liste `"wardrive": {"public_keys": […]}`), à raison de 30 envois par minute et par client. Tous les envois vont dans la même base, et chaque instance en lit ce qui tombe dans sa zone. La clé utilisée est enregistrée comme contributeur, ce qui indique de quel tableau de bord vient un envoi. La clé de contact de la radio distingue les appareils. Des clés nominatives peuvent s'ajouter dans `MESHINSIGHT_WARDRIVE_KEYS` (`nom=clé,nom2=clé2`, au moins 16 caractères), avec une limite de 120 envois par minute. La zone de l'API native se règle dans `"wardrive": {"zone": {"code": "BRU", "name": …, "lat": …, "lon": …, "radius_km": 200}}`. Les éléments sont enregistrés dans `wardrive.db`, à côté de la base de paquets. Le rapport n'en publie que des agrégats (mailles de 300 m, compteurs, résidus par répéteur), jamais une trace, une heure ou un contributeur. Une session hors ligne exportée en JSON s'importe avec la commande suivante.

```bash
python3 -m meshinsight wardrive-import export-meshmapper.json --contributor moi
```

**Vie privée des contributeurs.** Un ping entre dans le rapport le lendemain matin (jours UTC entiers, à partir de 6 h), une case publiée ne compte jamais plus de 10 pings, et `last_ts` est arrondi au jour. Avec une clé nominative, chacun récupère (`GET`) ou efface (`DELETE`) tout ce qu'il a envoyé par `/api/v1/wardrive/mine` (en-tête `X-API-Key`), ou depuis la section « Vos mesures » de l'onglet ; il y quitte aussi le classement. Une clé partagée (`mesh`) ne prouve rien : le propriétaire répond alors à la demande en ligne de commande, d'après la clé de contact de la radio (8 caractères, que n'importe qui peut imiter : `node erase` et la page « Mon nœud » n'effacent donc que les sessions ouvertes avec la clé complète).

```bash
python3 -m meshinsight wardrive-mine --contact <clé publique de la radio>          # copie JSON
python3 -m meshinsight wardrive-erase --contact <clé publique de la radio> --yes   # sans --yes : compte seulement
```

`"wardrive": {"retention_days": 125}` efface chaque heure les envois plus anciens (121 au moins, car l'apprentissage lit jusqu'à 90 jours). Par défaut (`null`), rien n'est effacé.

À chaque analyse, `analyze` lit `wardrive.db` à côté de la base (ou de `--observations-db` pour une instance régionale) et compare chaque ping TX de la région, sur 30 jours, à ce que « Puis-je me connecter ici ? » prédisait à cet endroit pour un portable dans la rue. Un ping réussit quand un répéteur l'a répété et que la radio a entendu cette répétition directement : c'est l'événement du modèle, une liaison qui fonctionne dans les deux sens avec un répéteur du maillage principal. Le mode « découverte » de MeshMapper envoie une requête sans saut et téléverse un élément DISC par répéteur qui a répondu directement, ou un seul sans répéteur si personne n'a répondu. Les éléments d'une même découverte (même contact, à moins de 4 s et 150 m) comptent pour un ping, réussi si un répéteur a répondu : c'est le même événement. Avant la version 2.16.1, seuls les TX comptaient, si bien qu'une session MeshMapper en découverte n'apparaissait pas sur la carte de l'onglet Mesurer.

- **Calibrage.** L'écart du portable est ajusté par maximum de vraisemblance, avec un a priori N(0, 10²) sur la correction. L'effet propre de l'appareil et les secteurs sont intégrés comme dans `coverage.py`, et les pings d'un même contributeur dans un même carré de 100 m le même jour partagent un poids de 1. Le poids cumulé d’un contributeur est plafonné à 40 par jour (`max_per_day`). L’effectif de Kish est calculé sur les poids totaux des groupes contributeur–jour–case. Répéter une mesure au même endroit ne permet donc pas de franchir seul le seuil. Le calibrage (±15 dB au maximum) s’applique à la couverture et à la planification à partir de `min_pings` mesures effectives de portables (50 par défaut, 200 dans la configuration d’exemple), si le log loss diminue sur les carrés géographiques mis de côté. Une correction en service (décalage, couche apprise ou correction locale) ne change d’état que lorsque l’écart apparié entre les deux scores dépasse son erreur type : en deçà, le dernier choix reste (`wardrive.served`, avec la date de la dernière bascule).
- **Couche apprise pour les portables.** Chaque ping est prédit deux fois, avec la physique seule et avec la couche apprise. Quand la couche s'est entraînée sur les discoveries et les échos des pings (étage rue, avec un effet de rue par répéteur), chaque ping est prédit par les arbres ajustés sans les relevés de son carré de 1,5 km : liens rue et pings partagent les mêmes carrés (`wardrive.fold_of`), sinon la couche se jugerait sur ses propres données. La couche passe sur la carte des portables quand elle donne un meilleur log loss hors échantillon, que l'étage rue gagne aussi sur ses carrés mis de côté, et avec au moins `min_learned_pings` (150) mesures effectives de portables. La comparaison utilise les seules mesures sans antenne externe, avec le décalage que chaque modèle peut appliquer. Si un groupe de carrés manque parmi les modèles de validation de l’étage rue, la couche reste désactivée. L'onglet affiche aussi le score en échantillon, pour référence, et l'historique des scores (`wardrive.history`, un point par heure).
- **Verdict prospectif.** Chaque ping postérieur au dernier entraînement est enregistré une fois, avec ce que prédisaient la physique et la couche apprise. Les deux sont comparées sur les mêmes pings, sur 30 jours (`wardrive.prospective`). Si la physique gagne nettement, la couche ne sert plus les portables (`prospective-regression`) jusqu'à ce que les pings suivants disent l'inverse. Voir [le modèle de production](modele-production.md).
- **Correction locale.** Ce que les pings disent encore une fois l'écart ajusté devient une correction en logit sur une grille de 200 m, lissée par un noyau gaussien de 400 m et rétrécie vers zéro (`field_prior`). Elle ne touche la carte que là où des gens ont mesuré, et ne s'applique qu'avec au moins `min_field_pings` (100) mesures effectives de portables et un meilleur log loss sur les portables des carrés mis de côté (`field`, `field_bandwidth_m`, `field_step_m`, `field_max_logit`).
- **SNR.** Le SNR entendu est comparé au SNR attendu par répéteur, dans les deux sens. Une écoute n'est envoyée que décodée : le biais est donc estimé sur une loi normale tronquée au seuil de décodage, et non par une simple moyenne qui pencherait vers le haut.

L'onglet **Wardriving** (mode Expert) affiche la carte prédiction/réalité, la courbe de calibrage, les scores et le tableau des répéteurs. On y trouve aussi la marche à suivre pour contribuer, et **où mesurer en priorité** (`wardrive.survey`) : la part des habitants qui vivent dans un carré de 1 km déjà mesuré, son détail par province (`by_province`), et les trente carrés non mesurés où un ping apprendrait le plus (d’abord deux par province), classés par habitants × p (1 − p), p étant la chance prédite dans la rue, et espacés de 3 km. La liste ne repose que sur la carte de couverture et la grille de population ; elle est publiée dès qu’une instance reçoit des envois, avant le premier ping. Les paramètres `days`, `margin_km`, `min_pings`, `prior_db`, `max_shift_db`, `apply`, `cell_m`, `dedupe_m`, `max_pings` et `max_per_day` de la section `"wardrive"` règlent l'analyse.

### Exporter le dataset privé

La base `wardrive.db` reçoit les relevés envoyés par MeshMapper et par la page de mesure BeMeshLink. Pour exporter tout l’historique disponible dans cette base :

```bash
python3 -m meshinsight wardrive-export --out data/training/wardrive-v1.jsonl.gz
```

`--wardrive-db` choisit une autre base. `--since` et `--until` délimitent la période en ISO 8601 UTC. Le même export fonctionne sur PostgreSQL dans l’environnement de l’origine. Le résumé affiche la période, le nombre de succès et d’échecs, et les volumes par type et par groupe spatial.

Chaque ligne décrit une tentative `TX` ou `DISC` avec sa position, son horodatage Unix, ses paramètres radio disponibles et la cible `answered`. Les réponses d’une même découverte sont regroupées. Le champ `hears` contient les réponses observées et leurs mesures. Pour prédire `answered`, gardez `hears` hors des variables d’entrée et réservez des valeurs entières de `spatial_fold` à l’évaluation. Vérifiez aussi le profil radio avant de combiner les campagnes.

Le fichier est privé et contient des positions GPS précises avec leur heure. Conservez-le dans `data/` ou un stockage d’entraînement privé. Le champ `schema_version` permet de vérifier le format au chargement.
