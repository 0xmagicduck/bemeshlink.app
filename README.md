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
  resolve.py      résolution probabiliste des sauts (propagation de croyance sur l'arbre)
  signal.py       modèle SNR à effets fixes (ridge, descente par blocs)
  graph.py        Brandes, Tarjan (articulations, ponts), composantes, k-core, impact d'isolement
  analysis.py     vivacité, topologie, RF, trafic, temps d'antenne, horloges, collisions, piliers, constats
  render.py       page HTML autonome (CSS + JS + JSON intégrés)
  web/            app.js (graphiques SVG sans dépendance), style.css (thèmes clair et sombre)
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

La probabilité d'un silence aussi long chez un nœud en marche se calcule à partir de **ses propres intervalles** (résidu empirique pondéré par la longueur, avec une queue lissée). Elle est combinée par Bayes avec un a priori de 0,97.

Statuts : up, uncertain, likely-down, down, advert-only, retired (≥ 72 h sans preuve).

### 4. Signal débiaisé

Pour chaque liaison (émetteur, récepteur, distance) :

```
SNR = μ + a[émetteur] + b[récepteur] + β·log10(d) + ε
```

Le modèle est ajusté en ridge par descente de coordonnées par blocs.

- **Liaisons observateur** : le dernier saut résolu vers l'observateur.
- **Liaisons mesurées par les répéteurs** : un DISCOVER_RESP contient le SNR *entrant* mesuré par le répéteur qui répond (783 échantillons). Les TRACE contiennent le SNR de chaque saut.

`a[émetteur]` est l'indice d'émission d'un répéteur, c'est-à-dire ce qu'il vaut une fois retirés la distance et la qualité de celui qui écoute. Le pilier RF utilise la **marge au plancher SF8 (−10 dB) à 5 km** pour un récepteur moyen, en médiane pondérée par l'importance des répéteurs.

### 5. Topologie

Le graphe des liaisons est construit à partir des sauts consécutifs fiables (poids ≥ 2). La carte l'affiche sur un fond OpenStreetMap ; la forme de chaque nœud indique aussi son statut, pour rester lisible sans les couleurs. On en tire :

- les points d'articulation et les ponts (Tarjan itératif) ;
- l'**impact d'isolement**, c'est-à-dire qui perd le maillage principal si tel nœud tombe ;
- la centralité de Brandes, le k-core et la part des nœuds ayant au moins 2 voisins.

### 6. Score composite

| Pilier | Poids | Mesure |
|---|---|---|
| Vivacité | 30 | P(vivant) moyenne pondérée par l'importance (centralité, relais, impact d'isolement) |
| Résilience | 20 | ≥ 2 voisins vivants, nœuds suspendus à un point de coupure, taille du composant principal |
| RF | 20 | Marge débiaisée à 5 km au-dessus du plancher de démodulation |
| Flux | 15 | Relais régionaux des 3 dernières heures par rapport à la référence horaire (historique persistant) ; part des floods relayés |
| Congestion | 15 | p90 du taux d'occupation radio par répéteur sur la dernière heure (formule Semtech) par rapport à la limite légale de 10 % |

Les intervalles à 90 % viennent d'un bootstrap sur les répéteurs et sur les liaisons. Les poids se règlent dans la configuration.

## Utilisation

```bash
# première exécution : remonte 24 h de paquets et 72 h d'annonces, puis analyse
python3 -m meshinsight run --out site

# ensuite, toutes les 10 à 15 minutes : ne récupère que la nouveauté
python3 -m meshinsight run --out site

python3 -m meshinsight status                    # état du magasin
python3 -m meshinsight analyze --window-hours 6  # réanalyse sans collecter
python3 scripts/compare_original.py              # chiffres de l'audit
python3 -m unittest discover -s tests            # 26 tests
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

### Automatisation

- **cron** : `*/15 * * * * /chemin/meshinsight/scripts/run.sh` (journal dans `data/run.log`).
- **systemd** : copier `deploy/meshinsight.{service,timer}` dans `~/.config/systemd/user/`, adapter `WorkingDirectory`, puis lancer `systemctl --user enable --now meshinsight.timer`.
- **GitHub Pages** : `.github/workflows/pages.yml` exécute la collecte toutes les 30 minutes, conserve `data/mesh.db` dans le cache Actions et publie `site/`. Le magasin persiste entre deux exécutions, ce qui donne une vraie référence horaire.

## Constats sur le maillage bruxellois (4 décembre 2026)

- **Score 79,3 / 100** (IC à 90 % : 76,7 à 84,0). Vivacité 91, résilience 81, RF 52, flux 100, congestion 70.
- **9 points de défaillance uniques** : un relais dont la perte coupe des nœuds régionaux du maillage principal (par exemple les deux nœuds 3090 d'Overijse).
- **38 à 39 % des floods régionaux utilisent encore des hachages d'un octet.** 28 des 75 répéteurs régionaux partagent leur octet avec un autre relais proche. Configurer les nœuds pour des hachages de chemin de 2 ou 3 octets lèverait l'ambiguïté pour tous les analyseurs.
- **ARB01 et ARB02 collisionnent même sur 2 octets** (`A2B0`), et seuls des chemins à 3 octets les distinguent.
- **25 répéteurs régionaux n'ont jamais eu leur horloge réglée** : horodatages signés en retard de 260 à 930 jours.
- **BE-BRU-Moris** est l'observateur dont tout dépend. Sans lui, 9 répéteurs perdraient le statut « up ».
- Seuls **3 observateurs sur 47** sont dans le rayon de 18 km : la couverture d'observation de Bruxelles est mince.
- Une fois les biais retirés, les répéteurs les mieux entendus sont BE-BRU-Belgica (+7,5 dB), Ribaucourt (+6,7 dB) et Jacqmain (+5,3 dB). BE-BRU-1060-test est en dessous des attentes (−8,0 ± 1,2 dB) : antenne, câble, hauteur ou puissance à vérifier.

## Limites connues

- **La pente distance est aplatie par la survie** : une liaison sous le plancher n'est jamais décodée, donc jamais vue. Les marges absolues sont optimistes, mais les comparaisons entre répéteurs restent valides.
- **Le temps d'antenne est une borne inférieure** : une transmission qu'aucun observateur n'entend n'est pas comptée.
- **La référence du pilier flux** est la médiane par heure de la journée sur les 28 derniers jours. Tant qu'il n'y a pas au moins deux jours d'historique pour une même heure, la moyenne de la fenêtre la remplace.
- **Les répéteurs sans position** ne sont résolus que par élimination, avec un a priori plus faible.
- **Les contenus chiffrés ne sont jamais déchiffrés** : seuls l'en-tête, le chemin et les champs publics (annonces, TRACE, découverte) sont exploités.
