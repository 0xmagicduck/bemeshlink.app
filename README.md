# BeMeshLink (`meshinsight`) : santé du maillage MeshCore belge, au niveau du paquet

[![ci](https://github.com/0xmagicduck/bemeshlink.app/actions/workflows/ci.yml/badge.svg)](https://github.com/0xmagicduck/bemeshlink.app/actions/workflows/ci.yml)
[![deploy](https://github.com/0xmagicduck/bemeshlink.app/actions/workflows/deploy.yml/badge.svg)](https://github.com/0xmagicduck/bemeshlink.app/actions/workflows/deploy.yml)
[![Licence MIT](https://img.shields.io/badge/licence-MIT-green)](LICENSE)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Dépendances](https://img.shields.io/badge/d%C3%A9pendances-biblioth%C3%A8que%20standard-brightgreen)

`meshinsight` est la refonte « analyste de données » de [BruMesh Health](https://github.com/01010101001/brumeshhealth.github.io). Le produit publié s'appelle **BeMeshLink** depuis la version 2.35.3 (domaine `bemeshlink.app`) ; le paquet Python garde le nom `meshinsight`. La configuration par défaut décrit Bruxelles. La production publie un seul site national (code `be`) qui note chaque région et chaque province ; les zones sont définies dans `meshinsight/belgium-regions.json`, et `analyze --region-code` reste disponible en ligne de commande pour analyser une seule zone.

L'original lit les résumés de l'analyseur ON8AR (CoreScope) et en tire un score. Ici, on **récupère les paquets bruts**, on les **redécode soi-même** et on **reconstruit** à partir des octets :

- qui a relayé quoi ;
- quels répéteurs sont vivants ;
- la qualité radio réelle des liaisons ;
- la structure du maillage.

Le résultat est un tableau de bord HTML statique (une page par langue et ses scripts dans `vendor/`, compatible GitHub Pages) accompagné de `report.json`.

L'audit chiffré de l'original se trouve dans [`docs/audit-brumeshhealth.md`](docs/audit-brumeshhealth.md).

Pour contribuer, lisez [CONTRIBUTING.md](CONTRIBUTING.md) (conventions, tests, branches, commits, versions). La carte du code se trouve dans [`docs/architecture.md`](docs/architecture.md), et l'historique des versions dans [CHANGELOG.md](CHANGELOG.md).

```
python3 -m meshinsight run --out site      # collecte incrémentale + analyse + rendu
python3 -m http.server -d site 8000        # puis http://localhost:8000
```

Les tuiles OpenStreetMap exigent une page servie en http(s). Ouverte directement depuis le disque (`file://`), la page fonctionne, mais la carte n'a pas de fond.

Le cœur n'utilise que la bibliothèque standard (Python ≥ 3.10), sans NumPy. Les extras optionnels (`mqtt`, `companion`, `push`, `fast`/`gpu`, `radio-fast`, `remote`, `postgres`, `assistant`) s'installent à la demande, voir `pyproject.toml`. La version courante et l'historique des versions sont dans [CHANGELOG.md](CHANGELOG.md). Le tableau de bord est une application React compilée en une seule page (`frontend/`, voir [CONTRIBUTING.md](CONTRIBUTING.md)), qui embarque son JavaScript, ses styles, ses polices et les données ; MapLibre GL JS et PMTiles (`meshinsight/web/vendor/`) sont servis à côté d'elle. Le fond de carte est un extrait vectoriel Protomaps auto-hébergé (`tiles/belgium.pmtiles`, données OpenStreetMap, construit par `scripts/build_basemap.sh`) ; sans lui, la carte charge les tuiles OpenStreetMap en ligne.

---

## Pourquoi une nouvelle version

| | BruMesh Health (origine) | meshinsight |
|---|---|---|
| Donnée d'entrée | 1 instantané : `/api/packets?limit=5000` (≈ 6 h), `/api/nodes`, `/api/stats` | Flux brut incrémental (curseur, chevauchement, dédoublonnage), conservé 7 jours dans SQLite |
| Décodage | Champs déjà décodés par l'analyseur | Décodeur MeshCore local (en-tête, transport, chemins de 1 à 3 octets, ADVERT, TRACE, CONTROL…), hachage recalculé et comparé |
| Sources | ON8AR uniquement | CoreScope (n'importe quelle instance), MQTT `meshcoretomqtt`, **votre propre radio compagnon**, journaux JSONL |
| Identité des nœuds | Annuaire de l'analyseur | Annonces **vérifiées Ed25519** localement ; l'annuaire n'est qu'un amorçage facultatif (`--no-seed`) |
| Attribution des relais | Premier octet du saut (`hop[:2]`) | Inférence probabiliste sur l'arbre de propagation de chaque paquet |
| Vivacité | Heures murales depuis le dernier paquet (2 h / 12 h / 24 h) | Modèle bayésien : temps compté en exposition des observateurs, silence comparé aux intervalles propres au nœud |
| Signal | Médiane du SNR **aux observateurs** | Modèle à effets fixes émetteur + récepteur + distance ; SNR mesuré **par les répéteurs** (DISCOVER_RESP, TRACE) |
| Robustesse | Observateurs entendus ≥ 2 | Graphe radio : points d'articulation, ponts, impact d'isolement, k-core, centralité |
| Incertitude | Aucune | Intervalles bootstrap à 90 %, analyse « retirer un observateur » |

### Le problème des observateurs, concrètement

Le SNR qu'affiche un analyseur est celui du **dernier saut vers l'observateur** qui a capté le paquet. Il dépend donc du toit, de l'antenne et de la distance de cet observateur bien plus que du répéteur.

Sur les 47 observateurs, le biais propre de chaque récepteur va de **−6 dB à +10,5 dB**. Retirer un seul observateur déplace la médiane naïve de **2,4 dB**, contre **0,8 dB** pour la marge débiaisée.

## Architecture

```
meshinsight/
  decoder.py      décodeur MeshCore (format filaire, hachage de paquet, ADVERT/TRACE/CONTROL)
  ed25519.py      vérification Ed25519 RFC 8032 en Python pur (signatures des annonces)
  store.py        magasin SQLite : paquets, observations, observateurs, nœuds, annonces, historique
  sources/        corescope.py · mqtt.py · companion.py · jsonl.py
  resolve.py      résolution probabiliste des sauts : marginales, paires et chemin conjoint sur l'arbre,
                  a priori de distance appris, mémoire des liens (demi-vie 7 jours), validation intégrée
  signal.py       modèle SNR à effets fixes (ridge, descente par blocs)
  graph.py        Brandes, Tarjan (articulations, ponts), composantes, k-core, impact d'isolement
  clock.py        horloges des nœuds : série complète des annonces signées, calibrage des observateurs, redémarrages
  analysis.py     vivacité, topologie, RF, trafic, temps d'antenne, horloges, collisions, piliers, constats
  prefixes.py     préfixes libres pour un nouveau répéteur (détenteurs pondérés par activité et distance)
  packets.py      explorateur de paquets : 250 derniers paquets régionaux et leur arbre résolu (packets.json)
  history.py      disponibilité par répéteur (7 et 30 jours, jours, heures, pannes, grille jour × heure), MTBF et MTTR
  coverage.py     « Puis-je me connecter ici ? » : probabilité de joindre le maillage principal par appareil, grille de couverture
  summary.py      synthèse en langage clair (niveau ok/warn/bad, phrase, chiffres clés) et action suggérée par constat
  radio.py        modèle radio censuré et hiérarchique ; learn.py/ml.py couche apprise (arbres boostés)
  localization.py estimation des coordonnées des répéteurs (stations fixes, wardriving), placement.py zone probable d'après les liens entre répéteurs, planner.py sites de répéteurs et d'observateurs
  assurance.py    calibration publique, livraison conditionnelle et coût observé des floods
  bemesh.py       contrôle #BEmesh : écart de chaque répéteur aux réglages communautaires belges
  forecast.py     chance que chaque répéteur soit entendu dans les 24 h, notée le lendemain (report.validation.heard_24h)
  health.py       score de santé d'une zone et de chaque zone belge en dessous (Fay–Herriot, moyenne géométrique)
  preview.py      aperçu social d'un répéteur ou du réseau, en PNG
  feedback.py     tableau public « Idées et bugs » (serve --feedback-db, /idees, /ideeen, /ideas)
  images.py       images partagées par lien, sans métadonnées, effacées à l’heure choisie (serve --images-db, /partage, /delen, /share)
  repeaters.py    ce que le propriétaire d’un répéteur en dit, une fois la clé prouvée (serve --repeaters-db, /mon-repeteur, /mijn-repeater, /my-repeater)
  scans.py        le scan 3D d’un répéteur, de ses photos au modèle publié ; scanprep.py place et découpe les photos, repeatermesh.py calcule la forme, scanpaint.py la peint
  imageclean.py   retire les métadonnées d’une image JPEG, PNG ou WebP sans toucher aux pixels
  api.py · mcp.py API JSON /api/v1 (OpenAPI 3.1, flux SSE /live), serveur MCP en lecture seule (stdio et HTTP)
  compute/        calcul communautaire : file, baux et vérification des tuiles, workers bénévoles ou de confiance, /admin
  render.py       page HTML (CSS et données intégrés) et ses scripts dans vendor/
  web/            app/index.html (page React compilée depuis frontend/, versionnée), fr.json et nl.json
                  (traductions, vérifiées par tests/test_i18n.py), vendor/ (MapLibre, PMTiles, polices), pages secondaires
frontend/         sources du tableau de bord : React 19, TypeScript, Tailwind 4, Vite (routeur #vue?k=v et #node=<clé>,
                  recherche Ctrl+K, thèmes clair et sombre) ; src/lib/logic/ en JavaScript pur, testé aussi sous Node
bbs/              service BBS séparé : tableau d'affichage texte sur le web et par message direct MeshCore (voir plus bas)
tests/            décodeur sur paquets réels, RFC 8032, temps d'antenne Semtech, résolveur, graphes,
                  modèle de signal, scénarios de bout en bout (vraie panne vs panne d'observateur)
scripts/          run.sh (cron), live.sh (flux continu), build_population.py, compare_original.py (rejoue l'heuristique d'origine)
deploy/           vps/ (production actuelle : VPS, PostgreSQL PlanetScale, R2), home/ (lanceur et configuration de la production),
                  compute/ (workers), bbs/ (conteneur du BBS) ; digitalocean/ et doks/ sont les anciens déploiements, que la production n'utilise plus depuis la 2.56.1
docs/             architecture.md (carte du code), audit-brumeshhealth.md, etude-modele-radio.md, modele-production.md,
                  observateurs-prives.md
```

### 1. Décodage et contrôle d'intégrité

Chaque paquet est décodé à partir de `raw_hex` :

- route sur 2 bits, type sur 4 bits, version sur 2 bits ;
- codes de transport ;
- `path_len` : taille de hachage sur 2 bits, nombre de sauts sur 6 bits ;
- chemin.

Le hachage MeshCore `sha256(type ‖ [path_len si TRACE] ‖ payload)[:8]` est recalculé puis comparé à celui de la source, et tout écart est rejeté. Une même transmission vue par N observateurs devient 1 paquet et N observations, chacune avec son SNR, son RSSI et son chemin.

### 2. Qui a relayé quoi : résolution des sauts

Un saut de chemin ne contient que les 1 à 3 premiers octets de la clé du relais. Sur 256 préfixes d'un octet, la région en occupe 77. Pour chaque paquet :

- les chemins de toutes les réceptions sont fusionnés en un **arbre de propagation** ;
- chaque nœud de l'arbre a pour candidats les répéteurs et salons dont la clé commence par ce préfixe (jamais les compagnons ni les capteurs), plus un état « inconnu » ;
- un a priori de liaison par la distance (mélange 0,85 × Exp(8 km) + 0,15 × Uniforme(80 km)) relie parents et enfants. L'origine signée et la position des observateurs servent d'**ancres** ;
- la propagation de croyance somme-produit (montée puis descente) donne la probabilité a posteriori de chaque candidat ;
- une deuxième passe ajoute l'a priori appris des arêtes fréquentes.

Un relais est crédité de sa probabilité, jamais d'un comptage de préfixe. Dans les données actuelles, 82 % des sauts ont une probabilité a posteriori ≥ 0,9.

### 3. Vivacité sans biais d'observateur

L'horloge ne compte pas en heures murales mais en **exposition**, c'est-à-dire le volume de paquets que captaient les observateurs qui entendent habituellement ce nœud. Si ces observateurs se taisent, le temps s'arrête pour le nœud.

La probabilité d'un silence aussi long chez un nœud en marche se calcule à partir de **ses propres intervalles** (résidu empirique pondéré par la longueur, avec une queue lissée). On retient la plus grande de deux estimations : la fenêtre de 24 h (en exposition) et **tout l'historique stocké du nœud** (table `hourly`, une ligne par heure suivie, jamais purgée, en heures). Un répéteur qui se tait chaque nuit n'est donc pas déclaré en panne à 3 h du matin, et un répéteur silencieux depuis plus de 24 h reste jugé sur ses relais passés au lieu de disparaître des pannes.

Pour qu'un nœud soit tombé, une panne doit s'être produite **pendant** le silence. L'a priori de panne vaut donc 1 − exp(−λ·t), où t est la durée murale du silence et λ une panne par répéteur et par mois (réglable : `"liveness": {"failures_per_day": …}`). Une accalmie de 20 minutes chez un répéteur très actif n'est plus une alerte ; des heures de silence chez un nœud qui relaie toutes les trois minutes en restent une.

Pendant un même silence, P(vivant) ne remonte jamais : sans paquet, aucun fait nouveau ne plaide pour le nœud. L'heure exacte du dernier signe de vie est gardée d'une exécution à l'autre, avec sa nature (relais ou annonce).

**Seuls les sauts certains comptent.** Un saut d'un octet désigne une dizaine de répéteurs à la fois ; la résolution choisit le plus probable, même quand le vrai relais n'est aucun d'eux, et ces attributions gardaient « en service » des répéteurs muets depuis des jours. Un répéteur qui a relayé pendant au moins 6 heures sous un préfixe de 2 octets ou plus qu'il est seul à porter est donc jugé sur ces relais-là et sur ses propres annonces (métrique `sure` de `hourly`, annonces comprises). Les autres (ancien firmware, préfixe de 2 octets partagé) restent jugés sur tous leurs relais. Au premier lancement, `backfill_sure_hours` recompte cette métrique dans les observations stockées.

**Clé remplacée.** Un répéteur réinstallé reçoit une nouvelle clé. L'ancienne passe en `retired`, sans panne, quand un nœud de même nom et de même rôle, à moins de 1 km, a donné signe de vie après elle et est apparu depuis (ou est le seul des deux entendu depuis 7 jours).

Statuts : up, uncertain, likely-down, down, idle (vu seulement par ses annonces), retired (7 jours sans signe de vie pour un nœud qui a un historique, 72 h sans preuve sinon, ou clé remplacée).

**Sept jours sans signe de vie** : le nœud quitte tout ce qui est publié (`without_gone`), sauf s'il sert encore d'observateur. Rien n'est effacé de la base : il revient avec son historique dès qu'il est entendu.

`detect_h` est le silence, en heures, au bout duquel P(vivant) passe sous 50 % : la vitesse à laquelle une panne de ce répéteur se voit. Au-delà de 24 h, le répéteur est entendu trop rarement pour être mesuré (`measurable` faux) : il garde son statut, mais ne compte ni dans la disponibilité moyenne, ni dans MTBF et MTTR, ni dans le pilier Fiabilité, ni dans le niveau de l'accueil.

**Historique des pannes** (`history.py`). Une panne garde son heure de déclaration (`start`) ; `last` donne le dernier signe de vie qui la précède. La disponibilité d'un répéteur mesurable compte la panne depuis ce dernier signe, dans la limite de `detect_h`, et seulement si le collecteur a reçu des paquets à chaque heure de l'intervalle. Une panne ne se termine que si le répéteur a vraiment été entendu. Les changements de règle sont datés (`uptime.breaks`) : les chiffres d'avant et d'après ne se comparent pas.

**Chance d'être entendu dans les 24 h** (`forecast.py`, champ `p_heard_24h`). P(vivant) ne se vérifie pas ; cette probabilité-ci, si, dès le lendemain. Une régression logistique sur huit grandeurs connues au moment du calcul est réajustée chaque jour sur 14 jours d'exécutions ; une prévision par jour est figée, puis notée (`validation.heard_24h`), à côté de P(vivant) lu comme la même prévision. Elle reste vide tant que 2 000 cas n'ont pas été observés avec les règles en cours. Elle ne décide d'aucun statut et n'entre dans aucun score : un répéteur sain peut rester un jour sans être entendu.

### 3 bis. Horloges des répéteurs

Chaque annonce porte l'heure du nœud, signée. Son décalage est l'heure signée moins l'instant d'émission : c'est la médiane des réceptions les plus directes, une fois retiré le décalage d'horloge propre à chaque observateur. Ces décalages sont calibrés sur les transmissions captées simultanément par plusieurs observateurs.

Lire la **dernière** annonce seule trompe. Un nœud sans RTC sauvegardée repart d'une date de firmware à chaque redémarrage : le 15 mai 2024 pour l'horloge volatile de MeshCore, la date de compilation pour les versions récentes. Il émet souvent une annonce dès le boot, avant que l'heure soit réglée de nouveau. La série est donc découpée à chaque saut de plus d'une heure, et seul le dernier tronçon est résumé, par la médiane de ses 5 dernières annonces. Les seuils sont ceux de CoreScope (ON8AR) : ≤ 5 min ok, ≤ 1 h dérive.

| Catégorie | Signification |
|---|---|
| ok / drift | ≤ 5 min / ≤ 1 h d'écart |
| wrong | horloge qui tourne mais décalée de plus d'une heure (souvent en avance) |
| reset | redémarré, horloge repartie à la date par défaut, alors qu'elle était juste avant : ce n'est pas une horloge cassée |
| unset | plus d'un jour de retard, jamais juste sur la semaine ; avec l'époque volatile, ce retard donne l'uptime |

Chaque remise à zéro compte comme un redémarrage. Plusieurs redémarrages dans la semaine trahissent souvent un problème d'alimentation (solaire, batterie).

### 4. Signal débiaisé

Pour chaque liaison (émetteur, récepteur, distance) :

```
SNR = μ + a[émetteur] + b[récepteur] + β·log10(d) + ε
```

Le modèle est ajusté en ridge par descente de coordonnées par blocs.

- **Liaisons observateur** : le dernier saut résolu vers l'observateur.
- **Liaisons mesurées par les répéteurs** : un DISCOVER_RESP contient le SNR *entrant* mesuré par le répéteur qui répond (783 échantillons). Les TRACE contiennent le SNR de chaque saut.

`a[émetteur]` est l'indice d'émission d'un répéteur, c'est-à-dire ce qu'il vaut une fois retirés la distance et la qualité de celui qui écoute. Ce modèle à effets fixes ne sert plus qu'à comparer les pentes : le pilier RF vient du modèle censuré (section 4 bis et score composite).

### 4 bis. Modèle radio censuré

L'onglet **Radio model** exploite le RSSI pour étalonner le bruit de chaque récepteur. Les lectures qui plafonnent restent des bornes inférieures quand le RSSI manque. Les réceptions en dessous du seuil de décodage sont estimées à partir de transmissions attestées par un autre observateur, pendant les créneaux actifs des observateurs qui journalisent plusieurs copies.

Les liens entre répéteurs viennent des arbres de diffusion (`radio.tree_attempts`). Un répéteur relaie la première copie qu'il décode : le saut qui le précède dans son chemin est une transmission décodée, et chaque saut plus haut une transmission qu'il a manquée. Seuls comptent les sauts résolus sans ambiguïté et les transmissions attestées ailleurs que par la branche du récepteur. Ces liens n'ont pas de SNR, mais ils couvrent toutes les paires de répéteurs que les diffusions traversent, et non les seules paires qui ont un observateur au bout.

Le modèle combine atténuation selon la distance, effets d'émission et de réception, ombrage et probabilité de blocage. Les paires qui n'ont jamais réussi à décoder apportent de l'information sur le blocage. Le graphique d'étalonnage compare les fréquences observées aux probabilités du modèle et à celles d'une correction monotone apprise sur d'autres groupes d'émetteurs. Le modèle physique utilise toute la fenêtre. Une validation temporelle reste nécessaire pour estimer sa précision à une date future.

Les paramètres `radio_model` règlent le facteur de bruit (`noise_figure_db`), le début du plafonnement (`sat_snr`), la distance maximale des tentatives inférées (`max_pair_km`), les écarts-types a priori des effets d'émission et de réception (`sigma_tx_db`, `sigma_rx_db`) et l'usage des liens de relais (`relay_links`, activé par défaut). L'onglet **Signal (debiased)** conserve l'estimateur sur les seules liaisons décodées et son diagnostic de sensibilité à chaque observateur.

L'analyse utilise le profil radio compatible le plus observé, à partir de la fréquence, de la largeur de bande, du SF et du codage. Le profil de chaque réception prime sur celui déclaré par l'observateur. Les réceptions de profil inconnu restent utilisables. Les émissions locales et les autres profils restent dans l'archive et leurs exclusions sont comptées dans **Data quality**.

### 4 ter. Couche apprise : arbres boostés sur la vraisemblance des liens

Le modèle radio laisse au hasard tout ce que la distance, les effets des deux nœuds et le relief n'expliquent pas : environ 8 à 10 dB d'ombrage d'un lien à l'autre. Une partie de ce « hasard » ne l'est pas. Une antenne masquée vers le nord-est perd tous ses liens dans cette direction ; un trajet au-dessus d'îlots denses et hauts perd plus qu'un trajet au-dessus de parcs. `meshinsight/learn.py` apprend cette part-là à partir de **toutes** les données du store : SNR décodés, lectures saturées, tentatives comptées qui ont échoué et paires qui n'ont jamais décodé.

- **La cible est la vraisemblance censurée du lien, pas un nombre.** Pour un lien de moyenne a priori m + F, l'identité de Fisher donne le gradient et la courbure de sa log-vraisemblance marginale à partir des moments a posteriori que le modèle radio sait déjà calculer. Des arbres de décision boostés (`meshinsight/ml.py`, en Python pur : histogrammes, pas de Newton, valeurs manquantes, sous-échantillonnage, arrêt précoce ; XGBoost sur GPU quand il est installé, voir « Calcul sur GPU ») font des pas de Newton sur cette somme. Chaque paire silencieuse pèse exactement l'information qu'elle porte, et une paire bloquée ne pèse que pour sa part « ouverte ».
- **L'ombrage d'un lien entendu suit une Student-t (ν = 4), comme dans le modèle radio** (depuis 2.22). Un saut attribué au mauvais nœud (préfixes de 1 octet partagés), une position fausse ou un épisode troposphérique donnent des liens entendus 40 à 100 dB au-dessus de ce que leur distance permet. Sous un a priori gaussien, ces quelques liens fixaient l'écart d'ombrage (14 à 15 dB hors échantillon au lieu de 8) et tiraient les arbres de toute leur force. La t est écrite comme un mélange de gaussiennes (8 échelles de précision, règle des trapèzes en log λ) : le gradient d'un aberrant est borné, et la courbure reste positive. Les paires muettes gardent l'a priori gaussien, dont la queue basse est déjà la composante « bloquée ». Le niveau des portables (étage rue) reste une moyenne. Sur 17 jours bruxellois, en validation croisée par paire, la t bat la gaussienne sur toutes les mesures : vraisemblance, AUC entendu/muet (0,982 → 0,985), erreur sur le SNR moyen (19,0 → 18,7 dB). Le détail est dans [docs/etude-modele-radio.md](docs/etude-modele-radio.md).
- **L'historique passe le même filtre de plausibilité que la fenêtre** : une paire dont le SNR médian dépasse le plafond de l'espace libre à sa distance (+6 dB) est écartée (`learned.history.implausible`). Les effets des nœuds absents de la fenêtre sont estimés avec les poids t du modèle radio.
- **Les variables** sont celles qu'un lien de portable a aussi : distance, diffraction du relief aux hauteurs du lien, hauteur du récepteur, effets des deux nœuds, bâtiments et arbres aux deux bouts et le long du trajet (grille LiDAR), et le **résidu par secteur** de chaque nœud (moyenne rétrécie des résidus de ses autres liens dans la même direction à 45°, les deux rôles confondus).
- **Validation honnête.** Cinq groupes de paires donnent des prédictions hors échantillon : les effets des nœuds sont réajustés sans les liens mis de côté, et les résidus par secteur ne viennent que des liens d'entraînement. La physique et la couche apprise reçoivent chacune leur meilleur écart d'ombrage sur la même vraisemblance, et un facteur de calibrage κ est appris hors échantillon. La couche n'est appliquée que si elle gagne au moins `min_gain` nat par lien. L'AUC hors échantillon (paires entendues classées avant les paires muettes, parmi les paires aux tentatives comptées) est publiée à côté (`cv.auc_physical`, `cv.auc_learned`) : elle ne dépend pas de l'écart d'ombrage choisi. L'ombrage restant suit la loi de la variance totale (τ² = dispersion apprise² + τ restant²), si bien que la carte est redistribuée, pas gonflée.
- **Tout l'historique, pas seulement 24 h.** Dès que la fenêtre de 24 h ne chevauche plus le dernier jour conservé, ses liens radio sont rangés dans la table `link_days` (échantillon de 40 valeurs par lien et par jour, avec les décomptes exacts) : un bloc par jour, sans calcul supplémentaire. À l'entraînement, chaque paire orientée est fusionnée sur tous les jours où elle a été vue, ses tentatives et réussites étant mises à l'échelle de la part de valeurs gardée. La référence physique reste le modèle radio de la fenêtre courante, et seuls les nœuds absents de la fenêtre voient leur effet estimé sur l'historique. Réajuster tout le modèle sur des jours cumulés ne marche pas : une paire entendue une seule fois en deux semaines devient un lien « ouvert », et l'exposant d'affaiblissement tombe de 3,15 sur un jour à 1,5 (la borne) sur seize jours. Les arbres apprennent donc le résidu du modèle même auquel la carte l'ajoute. `python3 -m meshinsight learn-history` (avec `--region-code` et `--observations-db` pour une instance régionale) rejoue les jours que la base contient déjà, à raison de 3 à 5 s par jour. `"learned": {"history_days": …}` limite la profondeur (par défaut, tout).
- **Coût.** Les arbres sont réentraînés une fois par jour (`retrain_hours`, environ 40 s sur trois jours d'historique) et conservés dans le store, avec leurs résidus par secteur, entre les exécutions. L'ombrage restant est rapporté au modèle radio de la fenêtre courante.

Sur les données d'ON8AR du 6 décembre 2026 (5 704 liens, dont 278 entendus), la couche gagne +0,026 nat par lien hors échantillon et ramène l'erreur sur le SNR moyen des liens entendus de 26,0 à 23,7 dB. Le gain est réel mais modeste, et le même ordre de grandeur se retrouve sur l'instantané du 4 décembre. Les arbres s'appuient surtout sur l'effet de l'émetteur, puis sur les résidus par secteur.

**Les portables ne l'obtiennent que si le terrain la confirme.** Aucun lien d'entraînement n'est à 1,5 m : le niveau moyen du résidu pour un portable n'est pas identifiable, et appliquée telle quelle, la couche faisait passer la couverture « rue » de 9 % à 16 %. Elle est donc centrée sur la région (`device_shift`), puis n'entre dans « Puis-je me connecter ici ? » que lorsque les pings de wardriving montrent, sur les jours mis de côté, qu'elle prédit mieux qu'avec la physique seule (voir plus bas). L'onglet **Radio et signal** affiche les scores, ce qu'utilisent les arbres et les directions qui s'écartent le plus ; la section `learned` de l'API publie le tout. Les réglages se trouvent dans `"learned": {…}` (voir `learn.DEFAULTS`).

### 5. Topologie

Le graphe des liaisons est construit à partir des sauts consécutifs fiables (poids ≥ 2). La carte l'affiche sur un fond OpenStreetMap ; la forme de chaque nœud indique aussi son statut, pour rester lisible sans les couleurs. On en tire :

- les points d'articulation et les ponts (Tarjan itératif) ;
- l'**impact d'isolement**, c'est-à-dire qui perd le maillage principal si tel nœud tombe ;
- la centralité de Brandes, le k-core et la part des nœuds ayant au moins 2 voisins.

### 5 bis. Planifier les répéteurs et les observateurs

L'onglet **Planner** classe les sites par résilience, par habitants nouvellement couverts ou par un équilibre des deux. Un nouveau répéteur a une qualité de site incertaine (± l'écart des effets radio) commune à toutes ses liaisons ; les liaisons d'un même secteur de 45° comptent pour une chance. Un site est proposé dès qu'il rejoint le maillage principal avec une probabilité d'au moins 50 %, même sans liaison isolée à 50 % : c'est ce qui permet de proposer des sites dans les trous entre répéteurs. La résilience est une espérance sur les liaisons du site, la couverture compte les habitants (Kontur Population, CC BY 4.0, fichier `meshinsight/belgium-population.json.gz` reconstruit par `scripts/build_population.py`). Chaque site indique aussi la qualité de site nécessaire pour se raccorder à 50 % et 90 %. Le graphe des relais inclut les liaisons vues trop rarement pour la topologie mais plausibles pour le modèle radio. Un répéteur actif sans aucune liaison observée, mais que le modèle place déjà à portée du maillage principal, est listé à part (`planner.unobserved`) : le « raccorder » ne rapporte rien. La grille ne sert que de présélection : chaque site affiché est essayé en 25 points de sa maille, et ses habitants sont comptés à leur point de population avec le modèle de « Puis-je me connecter ici ? ». `planner.provinces` donne le meilleur site raccordable de chaque province. La carte et le formulaire de coordonnées refont dans la page le calcul de la grille, sans ce comptage fin. Les listes d'améliorations et de sites d'observation ciblent respectivement les répéteurs existants et les zones faiblement observées.

`grid_km`, `margin_km` et `spacing_km` règlent le maillage des candidats et leur espacement. `p_join` fixe la probabilité de raccordement exigée et `p_link` le seuil d'une liaison « probable ». `companion_offset_db`, `new_node_offset_db` et `upgrade_db` règlent les scénarios radio ; `site_sigma_db` (4 dB) est l’incertitude d’un site que personne n’a mesuré, sur la carte de couverture aussi ; `coverage_floor` écarte les liaisons portatives trop improbables. `picks` et `top` limitent les listes, `draws` fixe le nombre de tirages de résilience. `blind_observers` fixe le nombre maximal d'observateurs d'un répéteur considéré comme insuffisamment observé. `population_file` (racine de la configuration) remplace la grille de population.

Le planificateur utilise la distance, les effets radio estimés et le profil d’altitude disponible. Les résultats restent des hypothèses à vérifier sur place pour l'altitude, le relief, les obstacles et le montage d'antenne.

### 6. Score composite, par zone

| Pilier | Poids | Mesure |
|---|---|---|
| Vivacité | 20 | P(vivant) moyenne pondérée par l'importance (centralité, relais, impact d'isolement) |
| Fiabilité | 15 | Part du temps connu passée en service sur 7 jours, pondérée par l’importance et les heures observées |
| Résilience | 15 | Moyenne des parts de paires de relais reliées par au moins un chemin et par deux chemins sans relais intermédiaire commun |
| RF | 15 | Probabilité qu'un récepteur moyen situé à 5 km ait une liaison qui fonctionne avec le répéteur, obstacles et ombrage compris (`p_link` du modèle censuré), en médiane pondérée par l'importance des répéteurs mesurés |
| Couverture | 15 | Probabilité moyenne qu'un habitant de la zone joigne le maillage avec une radio portative dans la rue (carte de couverture × grille de population) |
| Congestion | 10 | Part des émissions qui trouvent le canal libre, d'après la charge du canal au récepteur de chaque répéteur : temps d'antenne des émetteurs (formule Semtech) × probabilité de liaison, étalonné sur les observateurs qui notent chaque copie |
| Flux | 10 | Volume de relais et part des diffusions relayées dans la région sur les 3 dernières heures complètes. Réseau entier seulement |

Le score est une moyenne géométrique pondérée des piliers disponibles, chacun compté au minimum pour 1. Les poids du tableau sont configurables. Le tableau de bord affiche les poids après renormalisation. Le score décrit l’état observé du réseau. Il ne donne pas la probabilité de livraison d’un message.

**Fiabilité.** Chaque répéteur compte en proportion de son importance et de ses heures connues (`known7_h`). Le poids du pilier est lui-même multiplié par la fraction des 168 heures documentée sur le parc, pondérée par l’importance (`history_share`). Avec une demi-semaine connue pour tout le parc, la fiabilité dispose de 7,5 points de poids sur les 15 prévus, avant renormalisation. Les heures inconnues ne comptent ni en succès ni en panne.

**Résilience.** Sur le graphe non orienté des liaisons observées, une paire de relais vaut 0 sans chemin, 50 avec un chemin et 100 avec deux chemins sans intermédiaire commun. Un pont unique n’offre aucun secours. Un relais actif doit avoir une liaison retenue ou un relais de paquet attribué avec au moins 60 % de confiance. Un relais qui a relayé a reçu ce paquet : il a au moins une liaison. S’il a été vu trop rarement pour qu’une liaison atteigne le seuil de deux paquets, il est sous-observé et non coupé : il entre dans le calcul des chemins comme une feuille accrochée à sa liaison brute la plus lourde (un chemin, aucun secours), sans rejoindre la carte ni les points de coupure. Avant la 2.66, ces relais comptaient pour zéro chemin et la résilience suivait la position des observateurs. Le calcul des chemins reprend aussi les liaisons vues depuis moins de sept jours entre deux relais actifs (mémoire du résolveur, poids décru d’au moins deux paquets) : une liaison relie deux sites fixes, et la fenêtre d’un jour ne contient que celles dont le trafic est passé devant un observateur ce jour-là. La carte ne montre que les liaisons de la fenêtre. Un point de coupure doit l’être dans les deux graphes, celui du jour et celui de la semaine : sur huit jours rejoués, le lendemain démentait 35 % des points tirés du seul graphe du jour, et 17 % de ceux qui restent. Une simple annonce ne suffit pas. Le calcul demande deux relais actifs dans l’instance. Pour chaque zone, les départs sont locaux et les destinations couvrent toute l’instance. Les trajets peuvent passer par des relais actifs à l’étranger. Ces chemins ont été déduits des observations de la fenêtre, sans garantie de simultanéité ni de fonctionnement dans les deux sens.

**RF.** La marge n’est connue que pour les répéteurs qu’un observateur entend directement. Le poids du pilier est donc multiplié par leur part du parc en service, pondérée par l’importance (`measured_share`), comme la fiabilité l’est par l’historique. « Un récepteur moyen » est la moyenne des observateurs mesurés : la fourchette du pilier ajoute l’erreur type de cette moyenne (l’écart-type de leurs effets de réception, au moins `sigma_rx`, divisé par `√n`), une erreur commune à toutes les zones, qui ne se réduit pas avec le nombre de répéteurs. Le terrain derrière la probabilité (niveau, pente, part de trajets masqués et dispersion du modèle radio) ne change pas d’une exécution à l’autre, mais son ajustement suit les observateurs en service : le pilier garde celui des exécutions passées, avec une demi-vie d’une semaine (`Analyzer.rf_past`). Les effets d’émission des répéteurs restent ceux de la fenêtre. Quand un quart, la moitié ou les trois quarts des observateurs tombent, le pilier bouge de 0,5, 1,3 et 0,7 point au lieu de 6,0, 11,4 et 23,4.

**Congestion.** Un observateur qui note chaque copie entendue mesure le temps pendant lequel le canal est occupé là où il écoute. Une émission passe si rien d’autre n’est en l’air pendant sa durée ni juste avant : `exp(−2 × occupation)`, le débit d’un canal ALOHA non synchronisé. La charge au récepteur de chaque répéteur vient d’un modèle : la somme, sur les émetteurs, de leur part de temps en émission multipliée par la probabilité que ce récepteur les entende (`p_link` du modèle radio, avec l’effet de réception du répéteur). Le modèle est mis à l’échelle des mesures des observateurs qui notent chaque copie, par une droite passant par l’origine (`Analyzer.channel_model`) ; l’erreur de cette échelle, estimée en retirant chaque site à son tour, entre dans la fourchette comme une erreur commune à toutes les zones. S’y ajoute l’erreur du modèle sur la charge de chaque province, indépendante d’une province à l’autre : la moitié de l’erreur qu’il commet sur un site qu’il n’a pas vu, réestimée à chaque exécution (20 % de la charge le 18 décembre). C’est ce qui manquait aux provinces chargées (Bruxelles, Limbourg, Liège), dont la congestion bougeait entre moitiés d’observateurs de 2,6 à 3,4 fois l’erreur publiée. Sous trois sites de mesure, ou si le modèle ne suit pas les mesures (corrélation sous 0,7), chaque répéteur prend la mesure de l’observateur le plus proche à moins de 15 km et le poids du pilier suit la part du parc ainsi mesurée (`measured_share`). C’est un ordre de grandeur : les émissions perdues dans une collision ne sont pas entendues (le pilier est trop favorable), et un signal nettement plus fort survit à une collision (il est trop sévère). Jusqu’à la 2.65, le pilier comparait le temps d’émission observé de chaque répéteur à la limite légale de 10 % : il valait 100 partout, et baissait quand une zone gagnait des observateurs.

**Flux.** C’est une alarme et non une mesure de qualité : le pilier vaut 100 tant que le réseau porte son trafic habituel (quatre exécutions sur cinq dans l’historique de production) et descend quand le trafic s’effondre. Le volume apporte 70 points au maximum, atteints à 80 % du volume de référence. Les diffusions apportent les 30 autres, atteints quand 90 % ont un relais local attribué. Sans diffusion, seul le volume compte. Une heure complète sans aucun paquet capté sur le réseau rend le pilier indisponible.

Les fourchettes à 90 % sont indicatives. Elles utilisent la dispersion des répéteurs rapportée à leur effectif efficace de Kish (`n_eff`). Le calcul combine les bornes comme si les piliers variaient ensemble. Elles incluent deux erreurs que davantage de répéteurs ne réduisent pas : le récepteur de référence du pilier RF, et l’écart d’un portable dans la rue sur lequel repose la carte de couverture (son erreur d’ajustement quand les pings du wardriving l’ont calé ; quand leur correction est ajustée mais laissée de côté, le décalage qu’elle proposait et son erreur réunis ; 4 dB sans ajustement, les pings ayant déplacé l’écart national de 3,8 dB ; chaque cellule de la carte est déplacée d’autant sur l’échelle logit). Une baisse d’une zone est jugée contre la seule dispersion des répéteurs (`ci_sampling`), ces deux erreurs étant les mêmes d’une exécution à l’autre. Le calcul ne modélise ni les dépendances entre chemins, ni l’incertitude du flux. [Exemple de lecture du score](docs/screenshots/score.png).

Sur une instance belge, le même score est calculé pour chaque région (Bruxelles, Flandre, Wallonie) et chaque province (`report.areas`, vue Provinces). Les provinces suivent une estimation pour petits domaines de type Fay–Herriot, comme les instituts statistiques pour les petites communes :

- une province emprunte à sa région d'autant plus qu'elle mesure peu ;
- la variance entre provinces est estimée par l'équation des moments de Fay–Herriot, mise en commun sur toutes les provinces ;
- la variance d'échantillonnage d'une province vient de la dispersion de sa région divisée par son effectif efficace ;
- une province d'un seul répéteur montre surtout le niveau de sa région, sauf si l'écart dépasse nettement le bruit ;
- le niveau de preuve (`solid`, `partial`, `weak`) dit quelle part de la valeur est mesurée sur place ;
- une zone sans répéteur en service garde sa couverture et affiche « Sans score ».

À côté du score composite, `score.now` réunit les piliers qui décrivent l’état du jour et `score.build` ceux qui décrivent la construction du réseau (même calcul, sous-ensembles de piliers de `health.py`). Le composite ne change pas. L’accueil et l’alerte `score-now` lisent `score.now` : la couverture se construit en années et n’a pas à garder le voyant orange.

Chaque exécution enregistre le score de chaque zone. Une baisse ne devient une alerte (`area:<code>`, notification push) que si elle dure au moins deux exécutions et dépasse à la fois le bruit habituel (3 × MAD), la demi-largeur de la fourchette et 5 points. La référence est la médiane des exécutions vieilles d’au moins 24 h. Les variations, tendances régionales et alertes utilisent uniquement les exécutions de même méthode (`hierarchical-paths` depuis la 2.59).

## Utilisation

```bash
# première exécution : remonte 24 h de paquets et 72 h d'annonces, puis analyse
python3 -m meshinsight run --out site

# ensuite, toutes les 10 à 15 minutes : ne récupère que la nouveauté
python3 -m meshinsight run --out site

python3 -m meshinsight status                    # état du magasin
python3 -m meshinsight analyze --window-hours 6  # réanalyse sans collecter
python3 -m meshinsight backfill --since 2026-12-01T00:00:00Z --until 2026-12-02T00:00:00Z  # historique CoreScope par tranches de 6 h (reprenable)
python3 -m meshinsight live                      # collecte continue pour le flux en direct (/api/v1/live)
python3 -m meshinsight memory-rebuild --days 7     # recompte la mémoire des liens du résolveur
python3 -m meshinsight locate "bru"                # position probable des répéteurs, dans ce terminal seulement
python3 -m meshinsight snapshot data/snapshots   # archive vérifiée du magasin (restore pour la relire)
python3 scripts/compare_original.py              # chiffres de l'audit
python3 scripts/run_tests.py                     # suite complète
```

### Dépendre moins d'ON8AR

Toutes les sources alimentent le même magasin et peuvent se compléter. Une réception que deux sources apportent (même paquet, même observateur, même chemin, même sens) n'est comptée qu'une fois : la seconde copie remplit seulement ce qui manquait à la première (SNR, RSSI, radio). `observer_sources` garde qui a fourni quel observateur, et `meta.sources` du rapport le résume.

```bash
# 1. sans l'annuaire ON8AR : les identités viennent uniquement des annonces signées
python3 -m meshinsight collect --no-seed

# 2. un broker MQTT meshcoretomqtt (pip install paho-mqtt)
MESHINSIGHT_MQTT_PASSWORD=… python3 -m meshinsight mqtt --host broker.example --user moi --tls

# 3. votre propre radio compagnon comme observateur (pip install meshcore)
python3 -m meshinsight companion --port /dev/ttyUSB0 --lat 50.85 --lon 4.35

# 4. n'importe quel journal brut : une ligne JSON avec raw_hex, snr, rssi, ts, observer
python3 -m meshinsight import capture.jsonl --observer mon-noeud
```

Pour ajouter une source ou désactiver ON8AR, modifiez `sources` dans la configuration. L'ordre est celui de la confiance : quand deux sources décrivent le même observateur ou le même nœud, la première l'emporte. `config.example.json` donne les entrées connues, toutes désactivées sauf ON8AR :

```bash
python3 -m meshinsight --config config.json run
```

- **`corescope`** : une autre instance CoreScope (`url`, `seed_nodes`, `interval_s`). Pendant la collecte continue (`live`), chaque source a son propre rythme et attend de plus en plus longtemps après une panne (15 minutes au plus), sans ralentir les autres.
- **`mqtt`** : un broker `meshcoretomqtt` lu par `live` à côté de CoreScope (`host`, `port`, `tls`, `websocket_path`, `topics`, `username_env`, `password_env` ; le mot de passe vient toujours d'une variable d'environnement). La clé publique du sujet dit qui a entendu le paquet, jamais le contenu du message ; une horloge d'observateur fausse est remplacée par l'heure d'arrivée. Les radios du pilote « Observateurs privés » sont écartées.
- **`meshcore_map`** : la carte publique MeshCore, lue une fois par jour par `python3 -m meshinsight map-sync`. Seules les annonces signées et valides de répéteurs belges sont gardées. Le rapport liste alors dans `unheard` ceux qu'aucun observateur n'a identifiés. Un répéteur qui ne relaie qu'avec des hachages d'un octet peut y figurer alors qu'il fonctionne.

Demandez l'accord de l'opérateur avant d'activer sa source : la page « Vie privée » la nomme alors d'elle-même (`label`, `link`, `controller`). LetsMesh ne se lit qu'avec un compte d'abonné et un accord écrit.

Un observateur placé là où le tableau de bord signale un « observateur le plus sollicité » ou des répéteurs entendus par un seul observateur améliore directement la vivacité et le modèle de signal.

### Automatisation

- **VPS**. [BeMeshLink](https://bemeshlink.app) est accessible via Cloudflare Tunnel. Le site et le calcul national tournent sur un VPS, la base PostgreSQL est chez PlanetScale à Francfort, les fichiers et les sauvegardes sont dans R2, et un worker GPU reste à la maison. Voir le [guide de déploiement](deploy/vps/README.md).

- **GitHub Pages**. Les liens historiques pointent vers la carte Belgique.
- **En local (facultatif)** : cron `*/15 * * * * /chemin/meshinsight/scripts/run.sh` (journal dans `data/run.log`), ou systemd : copier `deploy/meshinsight.{service,timer}` dans `~/.config/systemd/user/`, adapter `WorkingDirectory`, puis lancer `systemctl --user enable --now meshinsight.timer`. Ce magasin local est indépendant de celui de production.

## Constats historiques sur le maillage bruxellois (4 décembre 2026, 18 h)

- **Score historique 80,5 / 100** (IC à 90 % : 77,3 à 83,0), calculé avec l'ancien pilier RF. Vivacité 96, résilience 82, RF 54, flux 100, congestion 64.
- **64 répéteurs régionaux sur 70 en service sont « up »**. BE-JET-C7 est réellement silencieux depuis plus de 20 h ; ON8AR ne lui attribue plus de relais certain depuis la même heure.
- **6 points de défaillance uniques** : un relais dont la perte coupe des nœuds régionaux du maillage principal (par exemple les nœuds 3090 d'Overijse).
- **38 % des floods régionaux utilisent encore des hachages d'un octet.** 28 des 75 répéteurs régionaux partagent leur octet avec un autre relais proche. Configurer les nœuds pour des hachages de chemin de 2 ou 3 octets lèverait l'ambiguïté pour tous les analyseurs.
- **ARB01 et ARB02 collisionnent même sur 2 octets** (`A2B0`), et seuls des chemins à 3 octets les distinguent.
- **Horloges** : 36 répéteurs ok, 1 en dérive, 14 jamais réglés depuis leur dernier démarrage (uptime lisible pour ceux qui partent de l'époque 2024 : de quelques minutes à 168 jours), 9 en avance, et 1 qui vient de redémarrer (be-bru-deheyn, dont l'horloge était juste avant le reboot). Les 9 horloges en avance le sont presque exactement de 1, 2, 3 ou 4 × 28 h : une telle régularité suggère une cause commune à chercher. Sur les 61 répéteurs comparables, ces catégories concordent avec la sévérité affichée par ON8AR.
- **BE SCA M a redémarré 2 fois en un jour** : on le voit aux remises à zéro de l'horloge dans ses annonces signées.
- **BE-BRU-Moris** est l'observateur dont tout dépend. Sans lui, 4 répéteurs perdraient le statut « up ».
- Seuls **3 observateurs sur 47** sont dans le rayon de 18 km : la couverture d'observation de Bruxelles est mince.
- Une fois les biais retirés, les répéteurs les mieux entendus sont BE-BRU-Belgica (+7,7 dB), Ribaucourt (+7,0 dB) et Jacqmain (+5,5 dB). BE-BRU-1060-test est en dessous des attentes (−7,8 ± 1,2 dB) : antenne, câble, hauteur ou puissance à vérifier.

## Limites connues

- **Les tentatives radio sont inférées**. Si aucun observateur n'entend la transmission, elle échappe au modèle. Une interruption de collecte ou l'émission d'un répéteur pendant une écoute peut ressembler à un échec de réception. La couverture, le blocage et le seuil restent des estimations.
- **Le temps d'antenne est une borne inférieure** : une transmission qu'aucun observateur n'entend n'est pas comptée.
- **La référence du pilier flux** est la médiane par heure de la journée sur les 28 derniers jours. Tant qu'il n'y a pas au moins deux jours d'historique pour une même heure, la moyenne de la fenêtre la remplace.
- **Les répéteurs sans position** ne sont résolus que par élimination, avec un a priori plus faible.
- **Le gain hors échantillon de la couche apprise reste modeste** (environ 0,03 nat par lien) : l'effet propre de chaque nœud en explique déjà l'essentiel, et la position de beaucoup de nœuds n'est connue qu'à quelques centaines de mètres près.
- **Le serveur ne déchiffre jamais les contenus chiffrés** (la page [Canaux](#canaux), si elle est activée, le fait dans le navigateur du visiteur) : seuls l'en-tête, le chemin et les champs publics (annonces, TRACE, découverte) sont exploités.
- **La page est un instantané.** Son âge s'affiche dans l'en-tête, et un bandeau apparaît au-delà de 2 h sans collecte. Un analyseur en direct montrera alors des annonces plus récentes : comparez d'abord l'heure de génération.
- **Les compteurs de relais d'un analyseur ne sont pas comparables** : ceux d'ON8AR attribuent un saut à chaque nœud dont la clé commence par le préfixe. Un nœud bruxellois qui partage un octet avec un relais allemand très actif y affiche ainsi des centaines de relais qui ne sont pas les siens.

## Tableau de bord, API et MCP

Le tableau de bord s’ouvre en français, en mode **Simple** et en thème sombre. L’accueil réunit la disponibilité des répéteurs, la couverture estimée, les relais de la dernière heure et les alertes ; en mode Simple, les trois chiffres clés (disponibilité, couverture, évolution horaire des messages relayés) précèdent la carte depuis la 2.55.1. Le relief radio interactif (2.56.0) permet de zoomer, de retrouver le cadrage initial et de suspendre l’animation. Sélectionnez un répéteur sur la carte pour ouvrir sa fiche. Le mode **Expert** donne accès aux mesures et à la topologie. Les boutons **FR / NL / EN** et de thème permettent de changer de langue et de passer au thème clair. Après la génération, le serveur local sert le tableau de bord et l’API avec la même URL.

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

**Langues.** Le tableau de bord existe en français (`index.html`), en néerlandais (`index.nl.html`, servi aussi sous `/nl`) et en anglais (`index.en.html`, sous `/en`). Les traductions sont dans `meshinsight/web/fr.json` et `meshinsight/web/nl.json` ; `tests/test_i18n.py` vérifie qu’il n’en manque aucune.

**« Suis-je entendu ? »** Pour un nœud donné, la page suit en direct les réceptions de ses annonces par les observateurs. La route `/api/v1/heard?node=<8 à 64 caractères hexadécimaux de la clé>` renvoie ces réceptions sur 7 jours (200 au plus), depuis le flux en direct de l’origine.

**Contrôle #BEmesh.** `meshinsight/bemesh.py` compare chaque répéteur belge aux réglages convenus par la communauté (#BEmesh, NodeNet.be, Radio-Actief) à partir de ses propres paquets : taille du hachage de chemin, intervalle des annonces, portée, position, préfixe, horloge. La fiche du répéteur donne la commande à taper pour corriger. Le résultat est publié dans la section `bemesh` du rapport et sous `/api/v1/bemesh`.

**Idées et bugs.** `serve --feedback-db <base>` ouvre un tableau public d’idées et de bugs (`/idees`, `/ideeen`, `/ideas`) : chacun propose, vote et commente sans compte, et le propriétaire répond avec son jeton. Sur l’origine maison, l’option `BEMESH_FEEDBACK=1` l’active (voir [deploy/home/README.md](deploy/home/README.md#page--idées-et-bugs-)).

**Partager une image.** `serve --images-db <base>` ouvre une page (`/partage`, `/delen`, `/share`) où chacun dépose une image JPEG, PNG ou WebP, choisit combien de temps elle reste et reçoit un lien. Le serveur retire les métadonnées avant de l’enregistrer dans un bucket S3 privé (`BEMESH_IMAGES_S3_*`), et l’efface à l’heure dite. Sur l’origine maison, l’option `BEMESH_IMAGES=1` l’active (voir [deploy/home/README.md](deploy/home/README.md#page--partager-une-image-)).

**Décrire son répéteur.** Avec `"repeaters": { "enabled": true }` dans la configuration et `serve --live-db data/mesh.db --repeaters-db data/repeaters.db`, la page `/mon-repeteur` (`/mijn-repeater`, `/my-repeater`) laisse le propriétaire d’un répéteur ou d’un salon indiquer son matériel, son antenne, sa hauteur, sa puissance et son alimentation. Il n’y a pas de compte : la preuve est celle de la page « Mon nœud », une annonce signée qui porte un code à usage unique (`privacy.self_service` doit rester actif). Ce qu’il écrit paraît dans la fiche, sur la page du répéteur et sous `/api/v1/repeaters/<clé>?lang=fr`, jamais dans `report.json` ni dans l’analyse. Il faut aussi la clé de l’éditeur, `BEMESH_FEEDBACK_ADMIN_TOKEN` (24 caractères au moins), pour vérifier les descriptions signalées (voir [deploy/home/README.md](deploy/home/README.md#page--mon-répéteur-)).

**Scanner son répéteur en 3D.** Avec `"scans": true` à côté de `"enabled": true`, la même page guide le propriétaire tout autour de son répéteur avec la caméra du téléphone, ou reprend des photos ou une vidéo déjà faites. Le reste est automatique. La commande `scans`, lancée chaque minute, place les photos (COLMAP) et découpe le répéteur (BiRefNet), ce qui demande l’extra `scan` (`pip install '.[scan]'` dans le dépôt), le fichier du réseau (`MESHINSIGHT_SCAN_NETWORK`) et environ 4 Go de mémoire ; une machine à vous peut le faire plus vite ([worker équipé](deploy/compute/README.md#préparer-les-photos-des-scans)). Un worker communautaire reçoit des silhouettes en noir et blanc, jamais une photo, et cherche la forme sur son processeur, sans carte graphique. Le site la vérifie, y pose les couleurs, compare le modèle à des photos mises de côté, et le publie ou dit au propriétaire ce qu’il faut reprendre. Sans worker au bout de deux heures, le site le construit lui-même. Photos et modèles sont dans un bucket S3 privé (`BEMESH_SCAN_S3_*`). Le modèle prend la place de l’équipement commun sur la carte 3D et se tourne à la main sur la page du répéteur ; `/api/v1/repeaters/models` donne la liste (voir [deploy/home/README.md](deploy/home/README.md#scans-3d)).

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

L’intégration `custom_components/bemeshlink` amène dans Home Assistant la santé du réseau, vos répéteurs, les pannes et la prévision tropo, à partir de cette même API. Elle s’installe par HACS : ajoutez ce dépôt comme dépôt personnalisé de type **Intégration**. Voir [docs/home-assistant.md](docs/home-assistant.md).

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

## Relief et prédictions radio

La configuration bruxelloise utilise une grille de 49 × 49 points à 1 km. Elle a été obtenue à partir de **Copernicus EU-DEM v1.1**, fourni par le programme Copernicus et distribué via [Open Topo Data](https://www.opentopodata.org/datasets/eudem/). Le modèle et la simulation restent utilisables hors ligne. La planification propose un calque d’altitude et indique l’altitude du site simulé.

Pour une autre zone, un pas plus fin ou une grille plus large, générez un cache à côté de la base de paquets. Le service d’élévation est interrogé par lots et le cache est ensuite réutilisé à chaque analyse. Le fournisseur par défaut est l’[API d’élévation Open-Meteo](https://open-meteo.com/en/docs/elevation-api), qui distribue les données Copernicus DEM GLO-90. Le fournisseur `opentopodata` utilise EU-DEM pour l’Europe.

```bash
python3 -m meshinsight --config config.json terrain --provider opentopodata --step-km 1
python3 -m meshinsight --config config.json analyze --out site
```

Le modèle calcule une perte de diffraction à partir du profil d’altitude, de la fréquence et de hauteurs d’antenne supposées. La correction est plafonnée à 18 dB et s’applique aux trajets couverts par la grille. Hors de la grille, la prédiction utilise la distance et les effets radio estimés. Les portées génériques et la marge de référence du score décrivent un trajet ouvert.

## Calcul sur plusieurs cœurs

L’analyse répartit les deux passes de résolution des chemins, l’évaluation des sites du
planificateur (à chaque choix successif) et la grille de couverture CPU entre des processus
Python indépendants. Les calculs gardent leur ordre et les mêmes modèles ; SQLite et la
publication restent dans le processus principal. La collecte réseau reste inchangée.

```sh
python3 -m meshinsight analyze --out site --workers 4
python3 -m meshinsight run --out site --workers 2
python3 -m meshinsight analyze --out site --workers 1  # mode séquentiel
```

La priorité est `--workers`, puis la clé JSON `"workers"`, puis `MESHINSIGHT_WORKERS`.
Par défaut (`0`), le nombre est automatique : affinité CPU et quota Linux du conteneur,
avec un maximum de quatre processus. Une valeur positive impose le nombre voulu.
Avec l’option `pip install '.[radio-fast]'`, le modèle radio compile aussi le calcul des
postérieurs des liaisons et le répartit entre les fils CPU, et la carte de couverture sur CPU
parcourt la forêt de la couche apprise en code compilé (`forestfast.py`, douze fois plus vite). Les petits lots restent séquentiels
pour éviter le coût de démarrage. Chaque processus
possède une copie des modèles et du relief : réduisez ce nombre si la mémoire est limitée
ou si plusieurs analyses tournent simultanément. Sur l’origine maison, le job national utilise les processeurs de
l’hôte, et le planificateur peut travailler sur Modal pendant les diagnostics d’observateurs.
Le GPU calcule la grille dans un seul processus et NumPy la répartit par lots sur CPU.
Sur CPU, la carte nationale est tracée à 0,5 km (`coverage.map_cells` fixe le nombre maximal de cases)
et la part d’habitants couverts est lue au point de population de chacun, pas dans la case.
Le gain total dépend du temps passé dans les
étapes parallélisées et doit se mesurer sur une base représentative (`meta.timings`).

## Calcul sur GPU (et sur NumPy)

Le cœur reste en Python standard : sans dépendance, tout tourne comme avant (tests, CI). Quand NumPy est installé (`pip install .[fast]`), et mieux encore CuPy avec une carte NVIDIA (`pip install .[gpu]`), les calculs lourds passent sur des tableaux (`meshinsight/accel.py` ; `MESHINSIGHT_ACCEL=auto|gpu|cpu|off`). Les résultats sont ceux du chemin Python, aux arrondis près : les tests `test_fastgrid.py` et `test_learnfast.py` comparent les deux.

- **Cartes de couverture** (`meshinsight/fastgrid.py`) : visibilité et dégagement radio de chaque répéteur vers chaque case, à partir de la grille de relief belge. Sur le GPU, chaque profil de relief est un fil CUDA qui parcourt le terrain en registres (en simple précision, coordonnées en indices de grille : moins de 0,002 dB d'écart), les arbres de la couche apprise sont évalués pour tous les liens à la fois, et le meilleur lien par secteur est un maximum réparti. La carte devient bien plus fine et plus juste : mailles de 250 m (100 m pour Bruxelles) au lieu de 1 à 5 km, relief à 250 m au lieu de 500 m, profils de 320 échantillons (un tous les 125 m jusqu'à 40 km) au lieu de 160, quadrature à 5 nœuds comme le contrôle d'un point. Au-delà de 20 000 cases, la grille du rapport est compressée (`"encoding": "zlib-up"`) et décompressée dans le navigateur.
- **Planificateur** : les profils des sites candidats sont calculés en lot, en double précision, si bien que les sites choisis sont identiques à l'octet près.
- **Contrôle par le wardriving** (`meshinsight/wardrive.py`) : les pertes de lien de tous les relevés (relief en double précision, arbres de la couche apprise) sont calculées d'un coup avant de noter les relevés, au lieu d'un profil et d'un passage des arbres par paire. Sur la Flandre-Orientale (1 236 relevés, 900 arbres), l'étape passe de 140 s à 8 s.
- **Couche apprise** (`meshinsight/learnfast.py`) : la vraisemblance censurée de tous les liens est évaluée d'un coup, et les arbres sont entraînés par XGBoost (`device="cuda"`) sur les mêmes pas de Newton, avec arrêt précoce sur la même vraisemblance mise de côté. Ils reviennent au format de `ml.py` : le tableau de bord et l'API les lisent sans changement. Plus d'arbres et plus profonds (jusqu'à 1 500, profondeur 4, pas 0,03, `learnfast.XGB_DEFAULTS`).

Mesures sur le serveur maison (i7 12 fils, RTX 2070 SUPER), instance nationale `be` sur l'instantané du 4 décembre et la grille de relief : 1 040 s en Python pur (dont 818 s pour centrer la couche apprise et 96 s pour une carte à 5 km), **131 s** avec le GPU pour une carte à 250 m de 1,48 million de cases. La couche apprise passe de 84 à 11 s sur les liens bruxellois, avec le même gain hors échantillon (0,020 à 0,021 nat par lien) : sur un seul jour de liens, ajouter des arbres n'apporte presque rien, c'est l'historique qui compte. Le planificateur du Brabant flamand passe de 65 à 24 s. Un verrou (`MESHINSIGHT_GPU_LOCK`, par défaut `/tmp/meshinsight-gpu.lock`) fait passer les instances régionales lancées en parallèle l'une après l'autre sur la carte graphique.

**Entraînement déporté sur Modal.** Les instances régionales réentraînent leur couche apprise dans la même heure, et une nouvelle version de la couche les réentraîne toutes ensemble : à douze sur une carte et douze cœurs, l'entraînement prenait de 750 à 1 000 s au lieu de 85 s seul. Avec `"learned": {"remote": "modal"}`, `meshinsight/remote.py` envoie chaque entraînement (environ 3 Mo compressés : modèle radio, historique des liens, positions, grilles, liens de rue) à une fonction [Modal](https://modal.com) facturée à la seconde, et relit le résultat en JSON. Si le paquet `modal` ou son jeton manque, si l'appel échoue ou si la fonction déployée porte une autre version, l'entraînement se fait sur place, comme avant. Le rapport indique le moteur utilisé (`learned.remote`). Mesuré sur 17 jours bruxellois (10 000 liens) : 69 s sur 8 cœurs, avec les mêmes nombres qu'en local (environ 0,0075 $ par entraînement) ; 80 s sur un T4 avec 4 cœurs (environ 0,0175 $). Avec si peu de données, la carte passe son temps à lancer des noyaux, d'où les 8 cœurs par défaut.

## Calcul communautaire, workers de confiance et administration

Le calcul lourd peut sortir du serveur maison (`meshinsight/compute/`, voir [deploy/compute/README.md](deploy/compute/README.md) et [COMMUNITY.md](deploy/compute/COMMUNITY.md)) :

- **Tuiles de couverture bénévoles.** La carte nationale est découpée en tuiles (`coverage-tile-v1`) que des workers bénévoles calculent dans un conteneur isolé. Chaque tuile reçue est revérifiée par recalcul d’un échantillon secret et par une copie d’un second worker ; une tuile fausse part en quarantaine et compte une faute. Un point est gagné par centaine de cellules validées, comme sur Folding@home. L’installation tient en une commande (`curl -fsSL https://bemeshlink.app/worker-install | sh`) : le worker s’inscrit seul, sans secret du propriétaire, sur Linux, macOS ou WSL. Le dispatch (2.51) choisit la tâche la plus prioritaire que la machine peut tenir (mémoire, mémoire GPU, cœurs déclarés) avant l’échéance de la tuile.
- **Modèles 3D des répéteurs.** Un worker bénévole reçoit les silhouettes en noir et blanc d’un répéteur photographié par son propriétaire, sans photo, nom ni lieu, et dit quelles cases d’une grille fine sont dans le répéteur (`repeater-mesh-v1`, sur le processeur). Le site recalcule celles dont la surface dépend, fabrique et peint le modèle, puis le compare à des photos mises de côté avant de le publier. Sans worker, il le construit lui-même (voir [deploy/home/README.md](deploy/home/README.md#scans-3d)).
- **Workers de confiance.** Un worker marqué « de confiance » dans `/admin` reçoit aussi les tâches privées, dont les entrées restent dans le Space privé du pilote : entraînement de la couche apprise (`learned-fit-v1`), sites du planificateur (`plan-sites-v1`) et, avec `MESHINSIGHT_STAGES_REMOTE=worker`, trois étapes de l’analyse (`analysis-stage-v1`) qu’un [VPS loué](deploy/compute/README.md#louer-un-vps-pour-soulager-le-site) sans carte graphique peut prendre : la première se partage entre tous ces workers et le site. La chaîne de repli se règle par fournisseur, par exemple `"worker,modal"` ou `"remote": "worker,modal"` : worker de confiance d’abord, puis Modal, puis la machine du site. Le site vérifie l’empreinte SHA-256 du résultat, refuse tout écart et supprime l’entrée et le résultat dès lecture. Ces tâches ne vont jamais aux bénévoles ; repasser un worker en bénévole renvoie ses tâches privées en file.
- **Classements, avec retrait.** Chaque worker et chaque radio de wardriving figurent par défaut au classement de leur domaine (calcul ou wardriving), sous un alias aléatoire ou un pseudo choisi. Le détenteur d’un jeton de worker ou d’une clé individuelle en sort lui-même ; pour une radio qui envoie avec la clé publique partagée, le propriétaire lance `python3 -m meshinsight.compute ranking-hide wardriver-… --wardrive-db …` (`--show` pour annuler).
- **Salle de contrôle.** La page privée `/admin` (2.50) dit en une ligne si tout fonctionne ou liste les points à vérifier (service en retard, worker silencieux, tâches en échec ou en quarantaine), montre chaque worker en unité de rack avec ses slots, et pilote les files CPU/GPU et les inscriptions par interrupteurs.

Le coordinateur se pilote en ligne de commande : `python3 -m meshinsight.compute migrate`, `enqueue`, `assemble`, `maintain` (production) ou `cycle` (contrôle qualité), et `offload` pour exécuter une tâche privée sur un worker de confiance. Sans worker ni Modal, tout se calcule sur place comme avant, et un échec du calcul distribué laisse le dernier rapport local en service.

## Relief et bâti pour toute la Belgique

`meshinsight/landscape.py` construit une grille de mailles de 250 m sur la Belgique et ses abords (49,45–51,55 N, 2,50–6,45 E). Chaque maille porte l'altitude moyenne du sol, la hauteur moyenne des obstacles d'au moins 3 m et la part du sol qu'ils couvrent, calculées comme pour la grille bruxelloise :

- **Flandre et Bruxelles** : [Digitaal Hoogtemodel Vlaanderen II](https://www.vlaanderen.be/datavindplaats/catalogus/wcs-digitaal-hoogtemodel-vlaanderen) (MNS et MNT à 1 m, WCS), 10 × 10 échantillons par maille.
- **Wallonie** : [LiDAR 2021-2022 du SPW](https://geoportail.wallonie.be/catalogue/5a4c28fe-d30c-493e-861e-a80ebc703b64.html) (MNS et MNT à 0,5 m). Le service ne publie pas de WCS, seulement une carte ArcGIS dont l'opération *identify* renvoie les valeurs brutes d'un multipoint, à environ 250 points par seconde. La grille prend donc 3 × 3 échantillons par maille, ce qui représente quelques heures de construction, une seule fois.
- **Ailleurs** (mer, pays voisins, trous du LiDAR) : Copernicus EU-DEM v1.1 sur une maille de 1 km, via [Open Topo Data](https://www.opentopodata.org/datasets/eudem/) (100 points par appel, un appel par seconde : 11 minutes). Open-Meteo répond 429 dès les premiers lots des 66 000 points de la base.

```bash
python3 -m meshinsight.landscape --out data/belgium-landscape.json.gz --work data/landscape-work
```

La construction reprend où elle s'est arrêtée. `analyze` cherche `belgium-landscape.json.gz` à côté de la base, puis à côté de la base du collecteur (instances régionales), puis dans le paquet (ou `"landscape_file"`). Les liens radio, le modèle physique et la couche apprise lisent la grille entière : relief et bâti sont connus pour tous les liens belges, plus seulement dans un disque de 24 km autour de Bruxelles. Le planificateur, la couverture et le rapport en lisent une découpe autour de la région, regroupée en mailles plus grandes quand la région est vaste, pour que la page reste légère. Une grille régionale (`terrain.json`, `clutter.json` à côté de la base, `--terrain`, `--clutter`) garde la priorité.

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

La couverture et le modèle radio n'utilisent pas l'indice : essayé sur 27 jours, il n'améliore pas leurs prévisions de façon prouvée ([étude](docs/etude-modele-radio.md), section 11).

## Bâtiments et « Puis-je me connecter ici ? »

Le modèle radio est ajusté sur des liaisons entre répéteurs, presque tous sur des toits. Un portable dans la rue compte donc −20 dB par rapport à un nœud moyen (de 10–15 m à 1,5 m, environ 20 dB de gain de hauteur à 868 MHz, plus le corps et une antenne courte), une fenêtre −10 dB, une antenne sur le toit 0 dB. Pour un appareil, une liaison suit le cœur gaussien de l’ombrage, et l’effet propre de l’appareil, commun à toutes ses liaisons, ajoute 6 dB d’écart dans la rue et 4 dB à une fenêtre aux 4 dB du modèle.

Autour de Bruxelles, ces écarts suivent les bâtiments et les arbres. `meshinsight/brussels-clutter.json` est une grille de mailles de 200 m (rayon de 20 km) tirée du LiDAR du [Digitaal Hoogtemodel Vlaanderen II](https://www.vlaanderen.be/datavindplaats/catalogus/wcs-digitaal-hoogtemodel-vlaanderen) (modèle de surface moins modèle de terrain à 1 m, qui couvre la Flandre et Bruxelles), échantillonné tous les 5 m par son service WCS gratuit. Chaque maille donne la part du sol couverte par des obstacles d’au moins 3 m et leur hauteur moyenne. La perte toit-rue de COST 231 Walfisch–Ikegami décale l’écart d’un endroit par rapport à l’endroit typique de la région, de 15 dB de perte et 6 dB de gain au plus. Les mailles sans données, les autres régions et l’antenne sur le toit gardent l’écart de base.

```bash
python3 -m meshinsight --config config.json clutter --step-m 200 --sample-m 5
```

La commande écrit `clutter.json` à côté de la base de paquets ; `analyze` le prend avant la grille bruxelloise livrée. D’autres sources gratuites existent pour aller plus loin : le LiDAR 2021 de Bruxelles (UrbIS, CC0, sur datastore.brussels) et les modèles de surface wallons 2013-2014 et 2021-2022 (geoservices.wallonie.be). OpenStreetMap n’a de hauteur que pour une fraction infime des bâtiments bruxellois.

## Wardriving : le modèle face au terrain

Le modèle de couverture est ajusté sur des liaisons entre répéteurs. L'écart d'un portable dans la rue (−20 dB) reste une hypothèse. Les pings de wardriving la vérifient et la corrigent. `meshinsight/wardrive.py` reçoit les envois de [MeshMapper](https://github.com/MeshMapper) (application MeshCore sous licence MIT). Un ping TX est émis sur le canal `#wardriving`, et l'application note les répéteurs qui le répètent directement dans les 5 secondes. Les éléments RX, DISC et TRACE donnent en plus le SNR mesuré aux deux bouts.

Les découvertes `DISC` avec une clé publique complète et les réceptions `RX` avec un préfixe long unique contribuent aussi à la [localisation des répéteurs](docs/architecture.md#localisation-des-répéteurs). Les mesures GPS peuvent compléter les stations fixes ou suffire lorsque plusieurs zones entourent le répéteur. Le rapport indique la méthode et le rayon de stabilité de la position proposée.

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
- **Verdict prospectif.** Chaque ping postérieur au dernier entraînement est enregistré une fois, avec ce que prédisaient la physique et la couche apprise. Les deux sont comparées sur les mêmes pings, sur 30 jours (`wardrive.prospective`). Si la physique gagne nettement, la couche ne sert plus les portables (`prospective-regression`) jusqu'à ce que les pings suivants disent l'inverse. Voir [le modèle de production](docs/modele-production.md).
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

## Validation publique, livraison et provenance

L’onglet Expert **Validation du modèle** (`#validation`) publie les scores de
couverture prospectifs : Brier, log-loss, AUC (indisponible avec une seule classe),
ECE et diagramme de fiabilité avec effectifs et intervalles descriptifs à 95 %.
Le calcul fige une carte de référence au plus une fois par 24 heures dans l’état
privé. Chaque nouveau ping est comparé à la dernière carte figée qui précède
strictement son émission, même lorsque son envoi arrive après le calcul suivant.
Les résultats couvrent 30 jours, par campagne (jour
UTC), posture et distance au répéteur le plus proche du maillage principal figé.
Les doublons d’un contributeur dans un carré de 100 m le même jour partagent un
poids de 1. Il faut une carte de référence antérieure conservée pour compter une mesure.

Les mesures MeshMapper actuelles vérifient la posture **rue** sans antenne externe.
Fenêtre et toit affichent des effectifs nuls et des scores indisponibles : il faut
des campagnes identifiant ces postures avant de les valider. Au premier lancement,
l’onglet attend de nouvelles mesures ; il ne remplace jamais cette absence par
les scores en échantillon de l’onglet Wardriving. La grille quantifie les
probabilités dans l’espace ; les mesures proches restent corrélées.

Le [Space Hugging Face](https://huggingface.co/spaces/evil2root/bemeshlink-validation)
archive le rapport national chaque jour. On peut comparer des versions,
visualiser leur fiabilité, tester la probabilité prédite à des coordonnées et
télécharger les scores agrégés, la grille publique et les paramètres publiés du
modèle. Chaque instantané a une URL stable, une empreinte SHA-256 et un commit
dans l’historique Git du Space. Les scores d’un instantané résument les cartes
de référence de sa fenêtre de 30 jours. Pour activer la publication, ajoutez le
secret GitHub `HF_TOKEN` avec un droit d’écriture dans le Space, puis lancez
**Hugging Face model validation** sur `main`.

Les nouvelles sections de `report.json` sont aussi disponibles sous `/api/v1/` :

| Section | Contenu et limites |
|---|---|
| `validation` | Scores prospectifs, campagnes, postures, distances et fiabilité ; aucune trace individuelle publique |
| `delivery` | PDR directionnel et intervalle de Wilson par lien, part attendue par le modèle (`predicted`, corrigée par ce que font les liens déjà comptés) ; les paires muettes que le modèle n’attendait pas sont seulement comptées (`never_decoded`) ; agrégats par émetteur sur toutes les paires ; nombre de récepteurs comme redondance observée |
| `link_margins` | SNR moins le seuil de décodage ajusté par le modèle radio (à défaut, celui du SF configuré) : médiane et décile bas par lien, réceptions réussies uniquement |
| `airtime_accounting` | Coût cumulé des floods observés (tous relais inférés), part des relais, coûts par type de paquet, duty par répéteur et bande configurée |
| `evidence_layers` | Collections déclaré / mesuré / prédit avec champ `source` obligatoire ; référence à la grille `coverage.grid` |

Le PDR est **conditionnel** à une émission attestée par un autre observateur et à
l’activité du récepteur. Les transmissions manquées par tous les collecteurs ne
sont pas connues. Le PDR d’un émetteur agrège les opportunités par récepteur, sans
prétendre mesurer la livraison unique bout en bout. `delivery.paths` expose jusqu’à
250 chemins observés : leur fiabilité prédite est le produit des PDR directionnels
sous hypothèse d’indépendance des sauts ; un chemin dont un saut est inconnu n’est pas publié.
La redondance de récepteurs ne garantit pas des routes indépendantes.

Le temps d’antenne et le duty-cycle restent des **bornes inférieures observées**.
La part des relais mesure le surcoût de l’inondation ; les coûts par type distinguent
les catégories de trafic sans assimiler tout contrôle à du trafic utilisateur.
Un profil radio unique est comptabilisé par analyse. Sans fréquence connue, la
sous-bande reste inconnue, sans affectation automatique d’une limite réglementaire.

La carte permet d’activer séparément positions déclarées, mesures de terrain,
positions prédites et couverture prédite. Les positions prédites sont désactivées
par défaut. Les champs historiques restent compatibles ; `meta.field_sources` précise la provenance des métriques mélangées dans ces objets.

## Pilotes désactivés par défaut

Un pilote expérimental reste éteint tant qu’on ne l’allume pas :

- **Observateurs privés** (`privobs.py`, [docs/observateurs-prives.md](docs/observateurs-prives.md)) : un broker MQTT privé alimente une base séparée (`private-ingest`), puis `private-compare` mesure ce que ces observateurs changent face à ON8AR seul, sur des blocs mis de côté.

## Assistant et support

Merle, l’assistant du site, répond aux questions sur le réseau avec Claude Opus (API d’Anthropic), à partir des chiffres publiés, et l’accueil peut montrer un résumé écrit par IA. Il est allumé par défaut mais n’appelle rien sans une clé sur le serveur, et un budget maximal par jour et par mois le borne : voir [docs/assistant.md](docs/assistant.md). Avec la même clé, cinq agents IA répondent aux demandes de la page `/support` et, si on leur donne une boîte, aux e-mails ; ils lisent les documents du site et ceux de MeshCore, et deux d’entre eux peuvent poser une question à internet (`"team": {"web": false}` l’empêche) ; ce qu’ils ne doivent pas régler va à l’éditeur, dans `/admin`. Sans eux, c’est lui qui répond à tout : voir [docs/support.md](docs/support.md).

### Ligne téléphonique

L’équipe peut aussi répondre au téléphone. La ligne est fermée par défaut ; il lui faut `serve --support-phone`, un numéro dans `team.phone.number` et une clé dans le fichier que nomme `MESHINSIGHT_PHONE_KEY_FILE` (`/etc/brumesh/phone.key` par défaut). Ce qu’elle dit, décide et garde : [docs/support.md](docs/support.md#le-téléphone). Fournisseurs, réglages et essais : [deploy/phone/README.md](deploy/phone/README.md).

### Agenda, notes et registre dans Google Workspace

L’équipe peut lire des notes et un agenda que l’éditeur écrit dans Google Workspace, tenir un registre des demandes, et prendre un rendez-vous avec l’éditeur. C’est éteint par défaut ; il lui faut `serve --support-google`, `"team": {"google": {"enabled": true}}` et le fichier que nomme `MESHINSIGHT_GOOGLE_KEY_FILE` (`/etc/brumesh/google.key` par défaut). Ce que les agents en font : [docs/support.md](docs/support.md#google-workspace). Mise en service : [deploy/google/README.md](deploy/google/README.md).

### Bot Telegram de l’éditeur

Un bot peut écrire à l’éditeur sur Telegram quand une demande a besoin d’une personne, et envoyer la réponse qu’il écrit là. Il est éteint par défaut ; il lui faut `serve --support-telegram`, `"support": {"telegram": true}` et la clé du bot dans le fichier que nomme `MESHINSIGHT_TELEGRAM_KEY_FILE` (`/etc/brumesh/telegram.key` par défaut). Ce que Telegram voit, et comment répondre : [docs/support.md](docs/support.md#telegram). Mise en service : [deploy/home/README.md](deploy/home/README.md#le-bot-telegram).

### Secrétariat de l’éditeur dans Telegram

Avec `"support": {"telegram": true, "secretary": true}`, ce bot est aussi le secrétariat de l’éditeur : il répond à ses questions sur le réseau, les demandes, son agenda et ses lettres, et ne fait rien sans qu’il touche un bouton. Éteint par défaut : voir [Le secrétariat](docs/support.md#le-secrétariat).

## BBS : tableau d’affichage MeshCore

Le BBS (2.55.0, dossier `bbs/`) est un service séparé de l’analyse : un tableau d’affichage en texte, lisible sur le web (terminal rétro en français, clavier et mobile) et par message direct MeshCore depuis une radio Heltec V3 dédiée en firmware Companion USB. Il ne partage avec BeMeshLink ni base, ni cookies, ni identifiants, et il tourne dans son propre conteneur Docker avec sa base SQLite, ses secrets et ses sauvegardes vérifiées (voir [deploy/bbs/README.md](deploy/bbs/README.md)).

Par radio, en message direct seulement, les commandes `MENU`, `NEWS`, `READ` et `POST` lisent et publient des messages ; `POST` demande une confirmation explicite, puis une modération si `BBS_MODERATION` est activée. `METEO [ville]` donne la météo de 13 villes belges et `RSS [source] [page]` les titres de flux (RTBF Info, VRT NWS, titres MeshCore). Les réponses radio sont limitées en taille, avec limites de débit et anti-doublons. La clé `"bbs_url"` de la configuration ajoute un lien « BBS » au menu du tableau de bord ; sans elle, rien ne change.

## Contribuer

Les contributions sont bienvenues : corrections, nouveaux modèles, traductions, signalements de chiffres douteux.

- [CONTRIBUTING.md](CONTRIBUTING.md) : mise en place, conventions de code, tests, branches, commits, versions et pull requests.
- [docs/architecture.md](docs/architecture.md) : la chaîne de traitement et le rôle de chaque module.
- [CHANGELOG.md](CHANGELOG.md) : ce qui a changé à chaque version.
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) et [SECURITY.md](SECURITY.md) : règles de la communauté et signalement des failles.

## Licence

Le code de `meshinsight` est distribué sous [licence MIT](LICENSE) : tout le monde peut l'utiliser, le copier, le modifier et le redistribuer, y compris à des fins commerciales, à condition de conserver la mention de copyright et le texte de la licence.

Les éléments tiers embarqués gardent leur propre licence et leur attribution :

| Élément | Fichier | Source et licence |
|---|---|---|
| Leaflet 1.9.4 | `meshinsight/web/vendor/` | © Vladimir Agafonkin, CloudMade, licence BSD-2-Clause |
| MapLibre GL JS 5.24.2 | `meshinsight/web/vendor/maplibre-*` | © contributeurs MapLibre, licence BSD-3-Clause (`maplibre-LICENSE.txt`) |
| PMTiles 4.5.0 | `meshinsight/web/vendor/pmtiles-4.5.0.js` | © Protomaps, licence BSD-3-Clause (`pmtiles-LICENSE.txt`) |
| Sol de la carte en 3D | `meshinsight/web/vendor/belgium-ground-1.bin` | Digitaal Hoogtemodel Vlaanderen II, Digitaal Vlaanderen ; SPW, Relief de la Wallonie 2021-2022 ; Copernicus EU-DEM v1.1 |
| Éoliennes, moulins, églises, phares et beffrois de la carte en 3D | `meshinsight/web/vendor/landmarks-1.bin` | © les contributeurs d'OpenStreetMap, ODbL |
| three.js 0.188.0 | `meshinsight/web/app/office.js` | © les auteurs de three.js, licence MIT (`meshinsight/web/vendor/three-LICENSE.txt`) |
| Documentation de MeshCore (FAQ et commandes), lue par Merle et par l’équipe de support | `meshinsight/assistant/meshcore/` | © Scott Powell / rippleradios.com, [MeshCore](https://github.com/meshcore-dev/MeshCore), licence MIT (`LICENSE` à côté) |
| Bureau en 3D de la page Support | `meshinsight/web/vendor/office-*` | CC0 : Poly Haven et ambientCG (pièce), MakeHuman et Mesh2Motion (personnes), détail dans [CREDITS.md](scripts/blender/office/CREDITS.md) ; le reste est fait par nos scripts. Carte au mur : Statbel |
| Messages enregistrés de la ligne téléphonique | `meshinsight/web/vendor/phone-*.mp3` | Voix de synthèse ElevenLabs, faites avec un abonnement payant qui permet l'usage commercial (`deploy/phone/record.py`) |
| Polices Archivo, B612 Mono | `meshinsight/web/vendor/*.woff2` | SIL Open Font License 1.1 (`*-OFL.txt`) |
| Relief de Bruxelles | `meshinsight/brussels-eudem.json` | Copernicus EU-DEM v1.1, programme Copernicus de l'Union européenne, via Open Topo Data |
| Bâti et végétation | `meshinsight/brussels-clutter.json` | Digitaal Hoogtemodel Vlaanderen II, Digitaal Vlaanderen |
| Population | `meshinsight/belgium-population.json.gz` | Kontur Population 2023-11-01, CC BY 4.0 |
| Frontières de la page tropo | `meshinsight/web/tropo.html` | [Natural Earth](https://www.naturalearthdata.com/), domaine public |
| Météo de la carte en 3D (`sky`, rien d'embarqué) | `/api/v1/sky` | [Open-Meteo](https://open-meteo.com/), CC BY 4.0 |
| Avions de la carte en 3D (`sky`, rien d'embarqué) | `/api/v1/sky` | [adsb.lol](https://adsb.lol/), ODbL 1.0 |
| Limites administratives | `meshinsight/belgium-boundaries.json` | Statbel, via [belgium-topojson](https://github.com/bmesuere/belgium-topojson) |
| Fond vectoriel Protomaps (PMTiles auto-hébergé ; tuiles OpenStreetMap en ligne à défaut) | `tiles/belgium.pmtiles` | © les contributeurs d'OpenStreetMap, ODbL |

Si vous redistribuez ces fichiers de données, conservez leur attribution.
