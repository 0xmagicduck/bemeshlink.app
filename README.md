# meshinsight : santé du maillage MeshCore bruxellois, au niveau du paquet

`meshinsight` est la refonte « analyste de données » de [BruMesh Health](https://github.com/01010101001/brumeshhealth.github.io).

L'original lit les résumés de l'analyseur ON8AR (CoreScope) et en tire un score. Ici, on **récupère les paquets bruts**, on les **redécode soi-même** et on **reconstruit** à partir des octets :

- qui a relayé quoi ;
- quels répéteurs sont vivants ;
- la qualité radio réelle des liaisons ;
- la structure du maillage.

Le résultat est un tableau de bord HTML autonome (un seul fichier, compatible GitHub Pages) accompagné de `report.json`.

L'audit chiffré de l'original se trouve dans [`docs/audit-brumeshhealth.md`](docs/audit-brumeshhealth.md).

```
python3 -m meshinsight run --out site      # collecte incrémentale + analyse + rendu
python3 -m http.server -d site 8000        # puis http://localhost:8000
```

Les tuiles OpenStreetMap exigent une page servie en http(s). Ouverte directement depuis le disque (`file://`), la page fonctionne, mais la carte n'a pas de fond.

Le cœur n'utilise que la bibliothèque standard (Python ≥ 3.10), sans NumPy. La page embarque tout, y compris Leaflet 1.9.4 (vérifié par empreinte SRI) : la seule ressource externe est le fond de carte OpenStreetMap.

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
  render.py       page HTML autonome (CSS + JS + JSON intégrés)
  web/            index.html (gabarit de la page), js/NN-*.js (modules assemblés dans l'ordre par render.py :
                  graphiques SVG, routeur #vue?k=v et #node=<clé>, recherche Ctrl+K), style.css (clair et sombre),
                  fr.json (traductions, vérifiées par tests/test_i18n.py)
tests/            décodeur sur paquets réels, RFC 8032, temps d'antenne Semtech, résolveur, graphes,
                  modèle de signal, scénarios de bout en bout (vraie panne vs panne d'observateur)
scripts/          run.sh (cron), compare_original.py (rejoue l'heuristique d'origine)
deploy/           unités systemd (service + minuterie)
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

La probabilité d'un silence aussi long chez un nœud en marche se calcule à partir de **ses propres intervalles** (résidu empirique pondéré par la longueur, avec une queue lissée).

Pour qu'un nœud soit tombé, une panne doit s'être produite **pendant** le silence. L'a priori de panne vaut donc 1 − exp(−λ·t), où t est la durée murale du silence et λ une panne par répéteur et par mois (réglable : `"liveness": {"failures_per_day": …}`). Une accalmie de 20 minutes chez un répéteur très actif n'est plus une alerte ; des heures de silence chez un nœud qui relaie toutes les trois minutes en restent une.

Statuts : up, uncertain, likely-down, down, advert-only, retired (≥ 72 h sans preuve).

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

`a[émetteur]` est l'indice d'émission d'un répéteur, c'est-à-dire ce qu'il vaut une fois retirés la distance et la qualité de celui qui écoute. Le pilier RF utilise la **marge au plancher SF8 (−10 dB) à 5 km** pour un récepteur moyen, en médiane pondérée par l'importance des répéteurs.

### 4 bis. Modèle radio censuré

L'onglet **Radio model** exploite le RSSI pour étalonner le bruit de chaque récepteur. Les lectures qui plafonnent restent des bornes inférieures quand le RSSI manque. Les réceptions en dessous du seuil de décodage sont estimées à partir de transmissions attestées par un autre observateur, pendant les créneaux actifs des observateurs qui journalisent plusieurs copies.

Le modèle combine atténuation selon la distance, effets d'émission et de réception, ombrage et probabilité de blocage. Les paires qui n'ont jamais réussi à décoder apportent de l'information sur le blocage. Le graphique d'étalonnage compare les fréquences observées aux probabilités du modèle et à celles d'une correction monotone apprise sur d'autres groupes d'émetteurs. Le modèle physique utilise toute la fenêtre. Une validation temporelle reste nécessaire pour estimer sa précision à une date future.

Les paramètres `radio_model` règlent le facteur de bruit (`noise_figure_db`), le début du plafonnement (`sat_snr`), la distance maximale des tentatives inférées (`max_pair_km`) et les écarts-types a priori des effets d'émission et de réception (`sigma_tx_db`, `sigma_rx_db`). L'onglet **Signal (debiased)** conserve l'estimateur sur les seules liaisons décodées et son diagnostic de sensibilité à chaque observateur.

L'analyse utilise le profil radio compatible le plus observé, à partir de la fréquence, de la largeur de bande, du SF et du codage. Le profil de chaque réception prime sur celui déclaré par l'observateur. Les réceptions de profil inconnu restent utilisables. Les émissions locales et les autres profils restent dans l'archive et leurs exclusions sont comptées dans **Data quality**.

### 5. Topologie

Le graphe des liaisons est construit à partir des sauts consécutifs fiables (poids ≥ 2). La carte l'affiche sur un fond OpenStreetMap ; la forme de chaque nœud indique aussi son statut, pour rester lisible sans les couleurs. On en tire :

- les points d'articulation et les ponts (Tarjan itératif) ;
- l'**impact d'isolement**, c'est-à-dire qui perd le maillage principal si tel nœud tombe ;
- la centralité de Brandes, le k-core et la part des nœuds ayant au moins 2 voisins.

### 5 bis. Planifier les répéteurs et les observateurs

L'onglet **Planner** classe les sites par gain de couverture, de résilience ou par un équilibre des deux. La carte et le formulaire de coordonnées permettent de simuler un emplacement et un gain d'antenne. Après chaque placement, le plan recalcule les liens et la couverture, y compris les liens entre sites proposés. La couverture supplémentaire est pondérée par la probabilité de rejoindre le maillage principal. Les listes d'améliorations et de sites d'observation ciblent respectivement les répéteurs existants et les zones faiblement observées.

`grid_km`, `margin_km` et `spacing_km` règlent le maillage des candidats et leur espacement. `p_link` fixe le seuil des liaisons dans les deux sens. `companion_offset_db`, `new_node_offset_db` et `upgrade_db` règlent les scénarios radio. `picks` et `top` limitent les listes. `blind_observers` fixe le nombre maximal d'observateurs d'un répéteur considéré comme insuffisamment observé.

Le planificateur utilise la distance, les effets radio estimés et le profil d’altitude disponible. Les résultats restent des hypothèses à vérifier sur place pour l'altitude, le relief, les obstacles et le montage d'antenne.

### 6. Score composite

| Pilier | Poids | Mesure |
|---|---|---|
| Vivacité | 30 | P(vivant) moyenne pondérée par l'importance (centralité, relais, impact d'isolement) |
| Résilience | 20 | ≥ 2 voisins vivants, nœuds suspendus à un point de coupure, taille du composant principal |
| RF | 20 | Probabilité de décodage à 5 km sur une liaison ouverte avec un récepteur typique, pondérée par l'importance des répéteurs mesurés |
| Flux | 15 | Relais régionaux des 3 dernières heures par rapport à la référence horaire (historique persistant) ; part des floods relayés |
| Congestion | 15 | p90 du taux d'occupation radio par répéteur sur la dernière heure (formule Semtech) par rapport à la limite légale de 10 % |

Les intervalles à 90 % viennent d'un bootstrap sur les répéteurs et sur les liaisons. Les poids se règlent dans la configuration. Si le modèle censuré manque de mesures, le calcul revient à l'estimateur historique. Le graphique distingue les méthodes et présente la variation par rapport à la dernière exécution calculée avec la même méthode.

## Utilisation

```bash
# première exécution : remonte 24 h de paquets et 72 h d'annonces, puis analyse
python3 -m meshinsight run --out site

# ensuite, toutes les 10 à 15 minutes : ne récupère que la nouveauté
python3 -m meshinsight run --out site

python3 -m meshinsight status                    # état du magasin
python3 -m meshinsight analyze --window-hours 6  # réanalyse sans collecter
python3 -m meshinsight memory-rebuild --days 7     # recompte la mémoire des liens du résolveur
python3 scripts/compare_original.py              # chiffres de l'audit
python3 -m unittest discover -s tests
```

### Dépendre moins d'ON8AR

Toutes les sources alimentent le même magasin et sont dédoublonnées par hachage de paquet. Elles peuvent donc se compléter.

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

Pour ajouter une autre instance CoreScope, ou désactiver ON8AR, modifiez `sources` dans la configuration (voir `config.example.json`) :

```bash
python3 -m meshinsight --config config.json run
```

Un observateur placé là où le tableau de bord signale un « observateur le plus sollicité » ou des répéteurs entendus par un seul observateur améliore directement la vivacité et le modèle de signal.

### Banc d’essai des trajets

```bash
python3 -m meshinsight path-benchmark --synthetic --seed 26 --predictions
python3 -m meshinsight --db data/mesh.db path-benchmark
```

La simulation génère les identités avant les réceptions, avec des préfixes partagés, des relais absents de l’annuaire et des observateurs masqués. La deuxième commande inventorie les données réelles. Un résultat `no_verified_labels` indique zéro trajet vérifié et des métriques d’exactitude indisponibles. L’instantané local du 4 décembre 2026 contient 265 107 réceptions CoreScope de 49 observateurs, dont BE-BRU-ARB01. Il fournit des préfixes, des heures de réception, du SNR et du RSSI, ainsi qu’un annuaire et des profils d’observateurs. Il manque les journaux de retransmission indépendants et les plages d’écoute exhaustive.

Le benchmark reprend la construction d’arbres et les facteurs du résolveur 2.6 (`9313a8a`). Il ajuste son a priori de distance et de rôles et reconstruit sa mémoire de liens dans un instantané antérieur à la calibration. Les deux classements utilisent les mêmes candidats, y compris un état de relais inconnu. Le top 3 porte sur les trajets complets distincts. Pour chaque trajet d’un flood, le score maximise sur les branches latérales et le premier choix correspond à la projection du maximum conjoint du 2.6. Le classement expérimental ajoute des termes de SNR/RSSI, de bruit des récepteurs, de relief et de non-réception en écoute confirmée. L’historique des liens est commun aux deux. Le relief provient par défaut de la grille EU-DEM embarquée et peut être désactivé avec `--no-terrain`.

#### Protocole de collecte

1. Avant la campagne, figez un instantané SQLite autonome avec la sauvegarde SQLite et notez son heure UTC, après la dernière réception et la dernière mise à jour des profils qu’il contient. Conservez-le avec la configuration radio et l’annuaire connus à cette date. Fixez à l’avance les jours UTC de calibration et de test, les observateurs à masquer et le seuil d’abstention. Les deux relectures partagent l’annuaire gelé des relais. Choisissez un annuaire établi indépendamment des observateurs masqués si vous voulez également tester l’absence de leurs contributions à l’inventaire.
2. Synchronisez les horloges des récepteurs et des relais instrumentés et conservez leurs décalages et incertitudes. Avec l’accord des opérateurs, essayez d’inclure BE-BRU-ARB01. L’annuaire local montre deux clés pour ce nom. Relevez la clé complète sur le relais pendant la session. Enregistrez les RX et les TX avec leur heure UTC, leur direction, la clé complète du relais, les octets de la trame, le profil radio et, pour les RX, le SNR/RSSI si disponible. Des captures RX simultanées seules confirment les réceptions. La vérification des identités traversées exige un TX relié au RX sur chaque relais, ou une instrumentation contrôlée qui établit la même preuve.
3. Espacez les émissions de test et utilisez des charges utiles uniques pour les distinguer. Reliez les captures par le hachage du décodeur MeshInsight, l’ordre temporel et l’évolution des préfixes. Faites vérifier la chaîne de TX jusqu’à la copie reçue. Pour un trajet direct, attachez le label à une copie dont la route restante contient la séquence complète que les TX ont ensuite confirmée. Pour un TRACE, utilisez les préfixes du message et confirmez le passage effectif par chaque relais. Gardez à part toute preuve partielle ou ambiguë, notamment les retransmissions de charges utiles identiques et les branches physiques que les préfixes seuls confondent. L’explorateur de paquets, les prédictions du 2.6 et les correspondances uniques de préfixes servent au diagnostic et sont exclus de la labellisation.
4. Archivez les copies d’observation dans un deuxième instantané SQLite. Les collecteurs et `meshinsight import` fournissent les réceptions. Conservez le journal de preuve séparément et limitez l’archive d’évaluation aux flux qui servent d’observateurs. Exportez un JSONL avec une ligne par copie dont le trajet complet est vérifié. Copiez exactement l’identifiant et l’heure de la réception SQLite, par exemple depuis `observations` avec `SELECT observer, ts, path FROM observations WHERE hash = ?`. Conservez la référence du journal, les lignes de preuve et l’heure effective de vérification. Vérifiez les labels de calibration avant le jour du test.

```json
{"packet_hash":"1234567890abcdef","observer":"radio-test","received_at":"2026-12-07T13:00:10Z","prefixes":["aa","bb"],"relays":["aa00000000000000000000000000000000000000000000000000000000000000","bb00000000000000000000000000000000000000000000000000000000000000"],"verified_at":"2026-12-07T13:00:20Z","evidence":{"method":"relay_tx_capture","reference":"campagne-01/captures, RX 15 et TX 31, 42"}}
```

`received_at` et `verified_at` acceptent les secondes Unix ou un horodatage ISO avec décalage explicite. `prefixes` contient les préfixes dans l’ordre du trajet et `relays` les clés publiques complètes, expéditeur et observateur de destination exclus sauf s’ils ont effectivement relayé. `evidence.method` accepte aussi `controlled_relay_capture`. La commande contrôle le format et la correspondance avec la copie archivée. La preuve reste vérifiable dans les journaux référencés.

Pour exploiter les silences, fournissez un second JSONL avec les plages d’écoute constatées. Une plage en ligne compte comme preuve négative uniquement pour un flood, si elle couvre les réceptions du paquet avec une marge de cinq secondes de chaque côté, sur le profil exact attendu, et si le journal RX est exhaustif. Confirmez l’état du récepteur et celui du collecteur pendant la même plage, via des journaux de service ou des battements de cœur accompagnés d’un contrôle des pertes. Un export dédupliqué ne suffit pas à attester l’exhaustivité. Les plages hors ligne et l’absence de télémétrie ne pénalisent aucun trajet.

```json
{"observer":"radio-test","start":"2026-12-07T12:50:00Z","end":"2026-12-07T13:10:00Z","state":"online","complete":true,"radio":"869.618,62.5,8,8"}
{"observer":"radio-test","start":"2026-12-07T13:10:00Z","end":"2026-12-07T13:20:00Z","state":"offline"}
```

```bash
python3 -m meshinsight --db data/campagne.db path-benchmark \
  --history-db data/avant-campagne.db --history-as-of 2026-12-06T23:50:00Z \
  --calibration-from 2026-12-07 --test-from 2026-12-09 \
  --labels data/trajets.jsonl --listening data/ecoute.jsonl \
  --holdout identifiant-observateur --predictions > data/benchmark.json
```

La commande conserve toutes les copies d’un hachage dans le même lot. Elle écarte les hachages déjà présents dans l’historique et ceux qui chevauchent une coupure. La relecture `held_out` masque les réceptions, profils et plages d’écoute des observateurs choisis dès l’ajustement, puis exclut leurs labels de la calibration. Elle garde les mêmes trajets vérifiés au dénominateur du test, y compris quand aucune copie exploitable ne reste. Les résultats sont agrégés et ventilés par jour UTC.

`candidate_recall` mesure la présence du trajet entier dans l’espace commun des candidats. `top_1` et `top_3` comptent aussi les trajets absents des candidats comme des échecs. Chaque paquet pèse autant, même si plusieurs de ses copies sont vérifiées. Une calibration monotone relie l’écart de score entre les deux premiers au taux de succès du premier, y compris ses erreurs quand le vrai trajet manque. Elle est ajustée séparément par modèle et relecture, avec au moins 30 paquets et au moins cinq paquets pour chaque résultat, correct et incorrect. Une tranche jamais vue, un premier choix incomplet ou une confiance inférieure à `--threshold` (0,8 par défaut) donne `indeterminate`. `risk_coverage` donne l’erreur parmi les réponses et leur couverture par seuil. `packets_with_answer_share` indique la part des paquets avec au moins un trajet déterminé. La confiance concerne le premier choix entier. Les écarts de score du top 3 servent à ordonner les autres choix.

Le [classement appris des trajets](docs/classement-trajets.md) réutilise ce banc d’essai et les candidats du 2.6. Le rapport décrit les commandes d’entraînement, d’évaluation et de résolution expérimentale.

#### Recherche de preuves dans ON8AR

```bash
python3 -m meshinsight path-evidence
python3 -m meshinsight path-evidence --since 2026-12-05T13:20:00Z --until 2026-12-05T13:35:00Z
python3 -m meshinsight path-evidence --capture data/on8ar-page-1.json --capture data/on8ar-page-2.json
```

La commande interroge la dernière heure par défaut. Elle peut aussi relire une ou plusieurs réponses JSON de `/api/packets` en mode `groupByHash=false&expand=observations`. Elle rapproche, pour chaque flood, les RX et les TX du même paquet d’après les préfixes, la clé complète du relais, le profil radio et l’ordre des événements. `--max-gap` fixe le délai maximal entre deux événements consécutifs, cinq secondes par défaut. Le rapport compte aussi les observations dépourvues de direction et les réponses dont les observations sont incomplètes. [API ON8AR](https://analyzer.on8ar.eu/api/spec)

Une chaîne complète dans les observations publiques apparaît dans `matched_for_review`, avec les identifiants des événements et des transmissions qui permettent de retrouver les preuves. Les journaux publics peuvent manquer des branches concurrentes ou des informations sur les horloges. Chaque chaîne reste donc une proposition de vérification (`complete: false`). Le rapport indique les sauts manquants et les appariements concurrents. Un lot de trois pages publiques du 5 décembre 2026 contenait 30 450 observations, dont 23 TX. Quatre étaient compatibles avec une retransmission et aucune n’avait de RX concordant dans ces pages.

### Automatisation

- **DigitalOcean**. Le site de production est disponible sur [brumesh.arborisis.com](https://brumesh.arborisis.com). Le Droplet conserve SQLite sur un volume distinct et sauvegarde la base complète dans un Space privé versionné. Voir [déploiement et restauration](deploy/digitalocean/README.md).

- **GitHub Actions + Pages (par défaut)** : `.github/workflows/pages.yml` collecte, analyse et publie `site/` sur GitHub Pages toutes les 15 minutes, sans aucune machine allumée de votre côté. Un push qui modifie le code republie aussitôt, et l'onglet *Actions → meshinsight → Run workflow* lance une exécution à la main. Le magasin `data/mesh.db` passe d'une exécution à l'autre par le cache Actions, ce qui donne une vraie référence horaire. Le planificateur de GitHub fonctionne « au mieux » : une planification neuve peut mettre quelques heures à démarrer, et des créneaux sont parfois retardés ou sautés. La page affiche donc son âge.
- **En local (facultatif)** : cron `*/15 * * * * /chemin/meshinsight/scripts/run.sh` (journal dans `data/run.log`), ou systemd : copier `deploy/meshinsight.{service,timer}` dans `~/.config/systemd/user/`, adapter `WorkingDirectory`, puis lancer `systemctl --user enable --now meshinsight.timer`. Ce magasin local est indépendant de celui de GitHub.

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
- **Les contenus chiffrés ne sont jamais déchiffrés** : seuls l'en-tête, le chemin et les champs publics (annonces, TRACE, découverte) sont exploités.
- **La page est un instantané.** Son âge s'affiche dans l'en-tête, et un bandeau apparaît au-delà de 2 h sans collecte. Un analyseur en direct montrera alors des annonces plus récentes : comparez d'abord l'heure de génération.
- **Les compteurs de relais d'un analyseur ne sont pas comparables** : ceux d'ON8AR attribuent un saut à chaque nœud dont la clé commence par le préfixe. Un nœud bruxellois qui partage un octet avec un relais allemand très actif y affiche ainsi des centaines de relais qui ne sont pas les siens.

## Tableau de bord, API et MCP

Le tableau de bord est en français par défaut. Le bouton **EN** ouvre la version anglaise sur le même onglet. Après la génération, le serveur local sert le tableau de bord et l’API avec la même URL.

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

La route `/api/v1/history/<clé>` renvoie l’historique de disponibilité d’un répéteur (30 jours, 168 heures, pannes et grille jour × heure), publié aussi dans `history.json`. L’historique vient de la base du collecteur : GitHub Pages et DigitalOcean tiennent chacun le leur.

La route `/api/v1/reach?lat=50.84&lon=4.36&device=street` (appareils `street`, `window` ou `roof`) indique la probabilité qu’une radio à cet endroit joigne le maillage principal, les répéteurs les plus susceptibles de répondre et un conseil. Le serveur ne journalise jamais les paramètres de requête. Le tableau de bord fait le même calcul dans le navigateur, sans envoyer la position.

Les dates du JSON sont des secondes Unix. `last_reception` indique la dernière réception réelle et `computed_at` l’heure de calcul. Sur GitHub Pages, la page API et la spécification `openapi.json` pointent vers l’API publique de BruMesh. Le rapport `report.json` reste disponible sur l’hébergement statique.

La section **Installer le MCP** propose un lien prérempli pour Claude, des liens d’installation pour VS Code et Cursor, et un accès à la configuration de ChatGPT. L’URL du serveur et un prompt de configuration sont copiables depuis la page. Pour le serveur public, sélectionnez **Aucune authentification** dans ChatGPT. ChatGPT et Claude ont besoin d’une URL HTTPS publique.

Pour un client MCP, déclarez la commande suivante avec un chemin absolu vers le rapport. Le processus expose en lecture seule des outils de consultation, de liste, de recherche, d’historique (`get_node_history`), de vérification de couverture (`check_reach`), de choix de préfixe (`suggest_prefixes`) et d’exploration des paquets (`list_packets`, `get_packet`) ainsi que des ressources `brumesh://report/…`.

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

Les clients distants peuvent utiliser `https://<hôte>/api/v1/mcp` en transport **Streamable HTTP** sur une instance servie par Python. Si `MESHINSIGHT_MCP_TOKEN` est défini, le client doit envoyer `Authorization: Bearer <jeton>`. Pour un client qui envoie un en-tête `Origin`, configurez son origine avec `serve --mcp-origin https://client.example.org`.

## PWA et alertes

Installez BruMesh depuis un navigateur compatible sous HTTPS ou sur localhost. Après la première visite, le dernier tableau de bord reste accessible hors ligne, avec les données et le relief mis en cache. Les tuiles OpenStreetMap se chargent avec une connexion.

Le bouton **Alertes** demande l’autorisation d’afficher des notifications. Les alertes signalent les pannes possibles de répéteurs, un score inférieur à 55 ou deux heures sans réception. Sur un hébergement statique, les vérifications s’exécutent pendant que le tableau de bord est ouvert.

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
