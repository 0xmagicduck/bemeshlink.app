# Audit de BruMesh Health (version d'origine)

Projet audité : `01010101001/brumeshhealth.github.io`, script `brussels_mesh_health.py` (1 099 lignes) et page `index.html`.
Données de comparaison : 24 h de trafic MeshCore brut (≈ 20 000 paquets uniques, ≈ 194 000 réceptions, 47 observateurs) collectées le 4 décembre 2026 et rejouées dans les deux logiques.

Le script d'origine est clair, robuste aux variations de schéma de l'API, et sa grille de lecture (disponibilité, joignabilité, volume, RF) est pertinente. Les problèmes viennent des **données qu'il consomme**. Il ne voit pas les paquets, seulement ce que l'analyseur CoreScope d'ON8AR en a déjà résumé. Il hérite donc des biais de l'analyseur, surtout celui des observateurs, et en ajoute deux à cause de l'appariement par préfixe.

## 1. Une seule photo de l'API, pas un flux

```python
raw_nodes   = fetch_json("/api/nodes",   {"limit": 2500})
raw_packets = fetch_json("/api/packets", {"limit": 5000})
raw_stats   = fetch_json("/api/stats")
```

- 5 000 paquets groupés couvrent environ **6 h** du flux (médiane mesurée : 823 paquets uniques par heure). Les champs appelés « 24 h » décrivent donc les 6 dernières heures. Quand `/api/stats` ne répond pas, le repli `bru_packet_count_sample * 12` suppose un échantillon de 2 h.
- `packets_last_hour` vient de `/api/stats`, un compteur **de tout le réseau** belge, qui est comparé à un échantillon bruxellois : le pilier « volume » mélange deux périmètres.
- Rien n'est conservé d'une exécution à l'autre, à part le score. Il n'y a donc pas de vraie référence horaire.

## 2. L'appariement par préfixe d'un octet

```python
bru_prefixes = {pk[:2] for pk in bru_pubkeys}          # tous les nœuds, compagnons compris
...
or any(h[:2] in bru_prefixes for h in path if h)      # filtre « paquet bruxellois »
...
prefix = hop[:2]; hop_counts[prefix] += 1               # crédit de relais
last_pkt_seen.get(pk) or last_pkt_seen.get(prefix)      # « vu récemment »
```

Un saut de chemin MeshCore porte le hachage du relais sur 1, 2 ou 3 octets. Le script tronque systématiquement au **premier octet**.

| Constat (données réelles) | Valeur |
|---|---|
| Préfixes d'un octet occupés par les nœuds de la région | **77 sur 256** |
| Paquets classés « bruxellois » par le filtre d'origine (préfixe d'un octet, origine ou observateur IATA `BRU`) | **53 %** du flux |
| Paquets qui touchent réellement la région (origine signée ou relais régional résolu) | **29 %** du flux |
| Paquets retenus par le filtre d'origine sans origine ni relais dans la région | **56 %** des paquets retenus |
| Paquets régionaux manqués par le filtre d'origine | **19 %** |
| Floods régionaux qui utilisent encore des hachages d'un octet | 38 à 39 % |
| Répéteurs régionaux dont le hachage d'un octet est partagé par un autre relais à moins de 43 km | 28 sur 75 |
| Paire qui entre même en collision sur 2 octets | ARB01 / ARB02 (`A2B0`) |

Conséquences :

- **Faux positifs de trafic.** Un répéteur hérite des relais de tous les nœuds du pays qui partagent son premier octet, y compris des compagnons, qui ne relaient jamais. Le crédit d'origine rapporté aux relais résolus individuellement va d’un facteur **0,07 à 7,7** (p10 à p90). Exemples : BE-EPG-RP01 reçoit 813 « relais » contre 29 réellement résolus ; BE-3071-Erpsveld 900 contre 32.
- **Faux négatifs.** À l'inverse, les répéteurs les plus actifs sont sous-crédités, parce qu'un paquet groupé ne porte qu'**un seul chemin**, celui de l'observateur retenu. BE-BRU-Ribaucourt reçoit 58 relais contre 2 815 ; BE-BRU-Moris 128 contre 2 291.
- **Un répéteur éteint peut rester « Active ».** Il suffit qu'un autre nœud avec le même premier octet apparaisse dans un chemin dans les 2 h.
- Le poids de chaque répéteur (`traffic ** 0.65`) dépend de ce crédit faussé, et le pilier de disponibilité, qui vaut 35 points, en dépend aussi.

*Méthode : mêmes paquets, avec la logique d'origine rejouée sur un seul chemin par paquet (celui de la première réception, comme un paquet groupé de l'API) et la définition de la région de `meshinsight` ; d'un côté le crédit « premier octet du chemin », de l'autre les relais résolus par inférence probabiliste (voir le README). Les ratios portent sur les répéteurs ayant au moins 20 relais résolus. Reproductible avec `python3 scripts/compare_original.py` ; les chiffres sont des ordres de grandeur, pas une reproduction octet par octet.*

## 3. Le signal mesure les observateurs, pas les répéteurs

```python
snr = get_first(pkt, ("snr", "rx_snr", "last_snr"))     # SNR de la réception par l'observateur
median_snr = statistics.median(snr_values)
snr_norm   = (median_snr + 12) / 22
"snr": get_first(rpt, ("snr", "last_snr"))              # colonne par répéteur
```

Le SNR d'une observation est celui du **dernier saut**, vers l'observateur qui a capté le paquet. Il dépend surtout de l'emplacement de l'observateur (toit ou intérieur), de sa distance au dernier relais et de son matériel. La qualité du répéteur n'y contribue que pour une part. Avec seulement 3 observateurs dans le rayon de 18 km, la « médiane SNR de Bruxelles » est en pratique la médiane de quelques liaisons privilégiées.

Mesure de sensibilité (on retire un observateur, on recalcule tout) :

| Métrique | Décalage maximal en retirant 1 observateur |
|---|---|
| Médiane naïve du SNR aux observateurs (logique d'origine) | **2,4 dB** (BE-BRU-Bécodok) |
| Marge débiaisée par répéteur à 5 km (nouvelle version) | **0,8 dB** |

Le nouveau modèle d'effets fixes estime un biais propre à chaque récepteur. Selon lui, ce biais va de −6 dB à +10,5 dB selon l'observateur (BE-VIL-MQTT : +10,5 ± 2,9 dB). C'est exactement l'écart que la logique d'origine attribue à tort aux répéteurs.

## 4. Seuils figés sur l'horloge murale

```python
ACTIVE_THRESHOLD_H = 2.0   # Active
QUIET_THRESHOLD_H  = 12.0  # Quiet
SILENT_THRESHOLD_H = 24.0  # Silent, puis Down
```

- Les seuils sont les mêmes pour un répéteur qui relaie 116 paquets par heure et pour un autre qui en relaie 2. Deux heures de silence sont anodines pour le second et alarmantes pour le premier.
- Le temps est mesuré en **heures murales**. Quand le seul observateur qui entend un répéteur tombe, le répéteur passe à « Quiet » puis « Down » alors qu'il fonctionne. Le test `test_observer_outage_is_not_a_repeater_outage` reproduit exactement ce cas.
- Le bloc annonce (advert) suppose une cadence de 47 h, mais l'horloge de 25 répéteurs régionaux n'a jamais été réglée. Leurs horodatages signés ont 260 à 930 jours de retard.

## 5. Pilier RF : un terme toujours plancher

```python
hop_norm = 1.0 if avg_hops <= 3.0 else max(0.3, 1.0 - (avg_hops - 3.0) * 0.15)
```

La longueur moyenne des chemins de flood est de **10,9 sauts**, donc `hop_norm` reste bloqué à 0,3. Les 30 % de ce pilier qui en dépendent sont une constante. Les longs chemins sont d'ailleurs normaux dans un maillage national, puisqu'un flood remonte jusqu'aux observateurs de Flandre et de Wallonie.

## 6. Joignabilité

`redundancy_ratio` compte les répéteurs « entendus par au moins 2 observateurs ». C'est une mesure de **couverture des observateurs**, pas de redondance radio du maillage : un répéteur peut avoir 6 voisins radio et un seul observateur à portée.

## Ce que fait la nouvelle version

| Problème | Réponse dans `meshinsight` |
|---|---|
| Photo de l'API | Collecte incrémentale par curseur, chevauchement et dédoublonnage ; magasin SQLite local de 7 jours ; référence horaire persistante |
| Dépendance à ON8AR | Les paquets bruts sont redécodés localement et leur hachage est recalculé (860 sur 860 conformes). Sources interchangeables : CoreScope, MQTT, votre propre radio compagnon, JSONL |
| Préfixes d'un octet | Inférence probabiliste par propagation de croyance sur l'arbre de propagation de chaque paquet, avec un a priori de distance et des ancres aux observateurs ; respect de la taille 1, 2 ou 3 octets ; exclusion des compagnons et capteurs |
| Signal centré sur les observateurs | Modèle d'effets fixes `SNR = μ + émetteur + récepteur + β·log10(d)` ; SNR mesuré **par les répéteurs eux-mêmes** (DISCOVER_RESP, TRACE) ; score RF fondé sur la marge débiaisée à 5 km |
| Seuils fixes | Vivacité bayésienne : temps mesuré en exposition des observateurs, silence comparé à la distribution des intervalles **propre à chaque nœud** |
| Identité | Signatures Ed25519 des annonces vérifiées localement ; une annonce falsifiée ne renomme ni ne déplace un nœud |
| Joignabilité | Graphe radio inféré : points d'articulation, ponts, impact d'isolement, k-core, centralité |
| Pas d'incertitude | Intervalles bootstrap à 90 % ; analyse « on retire un observateur » |

## Ce qui change par rapport à l'original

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
