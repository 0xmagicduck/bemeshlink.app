# Observateurs privés

Ce guide sert à brancher vos propres observateurs MeshCore, des radios fixes en écoute seule, à côté du flux public ON8AR/CoreScope, puis à mesurer ce qu’ils apportent. Il s’adresse à la personne qui exploite un collecteur BeMeshLink.

C’est un **pilote, désactivé par défaut** (`private_observers.enabled: false`). Tant que ce réglage est faux, `companion --publish`, `private-ingest` et `private-compare` refusent de démarrer. Ses réceptions restent dans une base à part et ne gonflent aucun compteur publié.

- **Installer** : [Mise en place](#mise-en-place), avec un ordinateur branché à la radio ou avec le [firmware observateur](#firmware-observateur-mqtt-sans-collecteur).
- **Mesurer le gain** : [la comparaison](#comparer-on8ar-seul-et-on8ar-avec-les-observateurs-privés).
- **Comprendre** : [le parcours d’une réception](#parcours) et [la règle de rapprochement](#paquet-émission-réception).

## Ce que le pilote ne change pas

- **Le flux ON8AR reste la seule source de `mesh.db`.** Aucune réception privée n’y entre ; `collect`, `run` et `analyze` ne lisent rien du pilote, et les chiffres publiés ne bougent pas.
- **MeshMapper et `wardrive.db` ne sont pas touchés.** Un observateur privé est une station fixe (toit, terrasse, fenêtre) : la configuration refuse tout autre placement. Une radio portable dans la rue passe par le wardriving, pas par ce pilote.
- **Le répéteur BE-BRU-ARB01 garde sa McGill 6 dBi.** Le pilote ne parle qu’à la radio de l’observateur, avec des commandes locales (statistiques, batterie). Il n’envoie aucune commande d’émission.
- **Le collecteur Companion sans `--publish` fonctionne comme avant** (`run_companion` est inchangé).
- **Un nœud retiré le reste.** L’ingestion ignore les nœuds de la liste de blocage, et une radio du pilote qui publierait aussi sur le broker public est écartée du flux MQTT de `mesh.db`.
- **Le firmware ne change pas.** Le collecteur lit les trames RX que le firmware Companion envoie déjà sur le port série.

Le premier observateur est une Heltec dédiée, en réception seule, sur la terrasse, avec la McGill 9 dBi.

## Mise en place

### 1. Le broker

En production, Mosquitto tourne dans le conteneur de l’origine (`brumesh-origin`), à l’écoute de la boucle locale seulement : les observateurs passent par `wss://mqtt.bemeshlink.app/mqtt` (Cloudflare Tunnel, puis Caddy), l’ingestion par `127.0.0.1:1883`. Les comptes et l’ACL sont dans `broker/` sous `~/.local/share/brumesh-home`. La publication du broker est décrite dans [deploy/home/README.md](../deploy/home/README.md#publier-le-broker-mqtt-via-cloudflare-tunnel).

Ailleurs, il faut un Mosquitto privé en TLS, un compte par observateur et un compte pour l’ingestion, avec une ACL qui limite chacun à son sujet :

```
user heltec-terrasse
topic write brumesh/private/bru-terrasse-heltec/#
user meshinsight-ingest
topic read brumesh/private/#
```

L’ingestion vérifie aussi que le sujet nomme l’observateur du message.

### 2. La configuration

Partez de [`private-observers.example.json`](../private-observers.example.json) : il ne contient aucun secret. Le collecteur et l’ingestion tournent sur des machines différentes, chacun avec son propre `username`.

1. Renseignez `lat`, `lon` et `height_m` de la terrasse, et `radio` avec le profil de la Heltec (`MHz,kHz,sf,cr`) pour que le heartbeat le contrôle.
2. Mettez le mot de passe du compte dans la variable nommée par `broker.password_env` (`MESHINSIGHT_PRIVATE_MQTT_PASSWORD` par défaut).
3. Passez `enabled` à `true`.

### 3. Le collecteur

Sur la machine branchée à la Heltec (`pip install meshcore paho-mqtt`) :

```bash
python3 -m meshinsight --config private.json companion --publish --port /dev/ttyUSB0 --observer-id bru-terrasse-heltec
```

Après trois heartbeats sans lien série, il publie `offline` et s’arrête, pour que le gestionnaire de services le relance. Gardez la machine synchronisée par NTP.

Sans ordinateur à brancher, passez au [firmware observateur](#firmware-observateur-mqtt-sans-collecteur).

### 4. L’ingestion

En production, il n’y a rien à lancer : l’origine démarre `private-ingest` elle-même quand `private_observers.enabled` est vrai dans sa configuration, et la relance s’il s’arrête. Sa base est alors le schéma PostgreSQL `private_obs` du site.

Ailleurs, sur le serveur (`pip install paho-mqtt`) :

```bash
python3 -m meshinsight --config private.json --db /srv/brumesh/data/mesh.db private-ingest
```

La base est `private_observers.db`, sinon `private.db` à côté du magasin ; `--private-db` en choisit une autre. L’ingestion utilise une session MQTT persistante (`clean_session: false`) : le broker garde les messages pendant une coupure de l’ingestion, et les relivraisons sont reconnues. En production, cette réserve vit en mémoire dans le conteneur de l’origine : elle ne survit pas à son redémarrage.

Rien n’est supprimé par défaut. `private_observers.retention_days` (par exemple 180) efface chaque heure les réceptions et heartbeats plus anciens ; gardez-le plus long que la période d’une comparaison.

## Firmware observateur MQTT (sans collecteur)

Un observateur peut aussi tourner sur le [firmware observateur MQTT](https://observer.gessaman.com/) (build répéteur ou compagnon). Il publie lui-même par son WiFi, sans ordinateur branché. Le build **compagnon** ne répète rien et n’envoie d’advert que sur demande de l’application : il convient à l’écoute seule. Le build répéteur retransmet par défaut (`set repeat off`).

Une case « custom » du firmware publie vers le broker du pilote, sous `brumesh/private/<CLÉ PUBLIQUE>/packets` et `/status`. L’observateur est déclaré dans la configuration avec sa clé publique et l’intervalle de son statut (`status_interval_s`, de 60 à 3 600 s) :

```json
{"id": "be-bru-arb-obs01", "placement": "fixed", "pubkey": "<64 hex>", "status_interval_s": 60, "antenna": "McGill 9 dBi", "gain_dbi": 9}
```

Réglez ensuite la carte, par son port série à 115200 bauds. Les cartes sans PSRAM, comme la Heltec V3, tiennent au plus deux cases TLS ; une case `wss://` vers le broker remplace donc l’une des deux cases Let’s Mesh par défaut :

```
set mqtt1.preset custom
set mqtt1.server wss://mqtt.bemeshlink.app:443/mqtt
set mqtt1.username obs-be-bru-arb-obs01
set mqtt1.password <mot de passe du compte>
set mqtt1.topic brumesh/private/{device}/{type}
set mqtt.interval 1
```

Une carte déjà réglée sur `wss://bemeshlink.app:443/mqtt` continue de fonctionner.

### Ce qui change par rapport au collecteur

- **Heure.** Le firmware horodate au moment où il **publie** (son horloge, réglée par NTP), après sa file d’attente (`ts_source: "publish"`). Le lien montant actif, l’écart avec la réception est de quelques dizaines de millisecondes. Un paquet mis en file pendant une coupure WiFi arrive en retard : s’il suit une émission ON8AR identique de moins de `match.late_s` (120 s), il reste ambigu (`late_publish`) au lieu de compter comme une nouvelle émission.
- **Doublons.** Pas de session ni de numéro de séquence. Une relivraison MQTT est le même message. Une republication après un envoi raté porte les mêmes octets, le même SNR et le même RSSI à quelques secondes près : à moins de 30 s, c’est la même réception.
- **Émissions propres.** Les paquets `direction: "tx"` (ses adverts) sont ignorés : ce ne sont pas des réceptions.
- **Heartbeat.** Le statut périodique (`mqtt.interval`, 5 min par défaut, 1 min conseillé) devient le heartbeat. Il est à l’écoute s’il est `online`, sur le profil radio attendu, et si son compteur `packets_received` a bougé depuis moins de `stall_s`. Sans `stats`, rien ne montre que la radio entend : pas d’écoute. Un `uptime_secs` qui recule marque un redémarrage. Le firmware n’a pas de dernière volonté MQTT : un observateur qui se tait sort simplement de l’exposition après 2,5 intervalles.

## Comparer ON8AR seul et ON8AR avec les observateurs privés

Le rapport compte ce que vos observateurs ajoutent sur une période, puis, avec assez de données mises de côté, mesure s’ils améliorent le modèle radio.

```bash
python3 -m meshinsight --config private.json --db data/mesh.db private-compare \
  --since 2026-12-09T00:00:00Z --until 2027-01-09T00:00:00Z --split-out split.json --out compare.json
```

Sans `--since` ni `--until`, la période va de la première à la dernière réception privée.

Le découpage est reproductible : chaque bloc de 24 h (`split.block_hours`) part en entraînement ou en test selon un hash salé (`split.salt`, 30 % en test). `--split split.json` réutilise exactement les mêmes blocs mis de côté.

### Étape A : ce que l’observateur entend en plus

Aucun modèle n’intervient. Pour les blocs de test (`held_out`) et ceux d’entraînement, `counts` donne paquets, émissions et réceptions pour ON8AR seul et avec les observateurs privés. Les émissions avec observateurs privés forment un intervalle : la borne basse ne compte aucune réception ambiguë comme nouvelle, la borne haute les compte toutes.

Par observateur, le rapport donne :

- l’exposition et les classes de réceptions ;
- la part des émissions ON8AR entendues pendant l’écoute (`heard_share`) ;
- les émissions ON8AR non entendues pendant l’écoute (`not_heard_while_exposed`), dont beaucoup viennent de trop loin et ne sont pas des échecs ;
- les émissions sans ON8AR et leurs émetteurs (dernier saut des floods) ;
- le SNR et le RSSI médians.

### Étape B : gain sur le modèle, avec des données de test indépendantes

1. `--arms arms/` (un dossier qui n’existe pas encore) construit deux magasins d’entraînement qui ne contiennent que les blocs d’entraînement : `ref.db` (ON8AR) et `with_private.db` (le même, plus les réceptions privées ramenées sur l’horloge d’ON8AR, venant d’une station fixe à sa position). Lancez `learn-history` puis `analyze` sur chacun. Le modèle traite la terrasse comme les autres observateurs fixes (5 m), jamais comme un appareil dans la rue (1,5 m). Le gain de l’antenne entre dans l’effet propre du récepteur.
2. Notez les deux bras sur les mêmes cibles des blocs de test, puis passez-les avec `--points` (liste de `{block, y, p_ref, p_private, rx, tx}`). Le rapport donne un chiffre seulement si chaque point est dans un bloc de test, si aucune cible ne fait intervenir un observateur privé (sinon l’observateur se noterait lui-même) et s’il y a au moins 5 blocs et 200 points (`gate`). L’intervalle à 95 % rééchantillonne des blocs entiers, puisque les réceptions d’une même session sont corrélées. Sinon, `model.status` vaut `not-measured`, avec la raison.

Le pilote ne produit pas lui-même les notes de l’étape B : c’est la prochaine étape, une fois que la Heltec aura accumulé assez de blocs de test.

## Parcours

Une réception va de la radio à la base privée par un broker MQTT, et n’est comparée au flux public qu’au moment du rapport.

```
Heltec (firmware Companion)     collecteur (companion --publish)        broker MQTT privé        serveur (private-ingest)
 trame RX : SNR, RSSI, octets ─▶ heure collecteur, id stable,     ─QoS 1─▶ <prefix>/<id>/rx    ─▶ private.db (receptions)
 GET_STATS (local)            ─▶ heartbeat toutes les 30 s        ─QoS 1, retenu─▶ /status     ─▶ private.db (heartbeats)
                                 testament « offline » (LWT)                                       │
                                                                     mesh.db (ON8AR) ──────────────┴─▶ private-compare
```

### Message de réception (`<prefix>/<id>/rx`)

| Champ | Contenu |
|---|---|
| `observer` | Identifiant stable choisi dans la configuration (`bru-terrasse-heltec`). Il ne change pas si la radio est remplacée. 48 caractères au plus : un identifiant de 64 caractères hexadécimaux serait pris pour la clé d’un répéteur par l’analyseur. |
| `session`, `seq` | Session du collecteur (une par démarrage) et numéro d’ordre. Ensemble, ils nomment le message : une relivraison MQTT porte la même clé. |
| `ts`, `ts_source` | **Heure de réception côté collecteur** (`"collector"`), lue sur l’horloge de la machine au moment où la trame arrive par USB. La trame RX du firmware Companion ne contient pas d’heure radio. Gardez la machine synchronisée par NTP ; le décalage restant est mesuré à la comparaison. |
| `raw` | Le paquet brut, tel que reçu (chemin compris). La clé `raw_hex` de la bibliothèque `meshcore` contient aussi les octets SNR et RSSI : elle n’est jamais utilisée. |
| `snr`, `rssi` | Mesures de cette radio pour cette réception. |
| `radio`, `radio_pubkey`, `collector` | Profil radio (`MHz,kHz,sf,cr`), clé de la radio et version du collecteur : la provenance. |

À l’ingestion, chaque réception garde aussi `source` (broker), `received` (première arrivée) et `deliveries` (nombre de livraisons).

### Heartbeat (`<prefix>/<id>/status`, retenu)

`listening: true` exige quatre conditions :

- le lien série est ouvert ;
- la radio répond à `GET_STATS` (ou à la batterie sur un firmware plus ancien) ;
- son profil radio est celui attendu (`private_observers.radio`, si renseigné) ;
- son compteur de réception a bougé depuis moins de `stall_s` (15 min).

Sinon, `reasons` explique l’échec : `disconnected`, `no_reply`, `radio_profile`, `radio_profile_unknown` ou `rx_stalled` pour le collecteur, `offline` ou `no_stats` en plus pour le [firmware observateur](#firmware-observateur-mqtt-sans-collecteur).

Le message porte aussi `uptime_s` (redémarrages de la radio), `noise_floor`, `rx_air_s`, `rx_counter` et la tension de batterie. Quand le collecteur s’arrête, il publie `state: offline` avec la raison `stopped` ou `radio_link_lost`. S’il disparaît sans prévenir, le broker publie son testament (`state: offline`, `lwt: true`), et la raison est `connection_lost`.

## Paquet, émission, réception

| | Définition | Exemple |
|---|---|---|
| **paquet** | le hash MeshCore (type et charge utile), ce que contient `packets` | un message de canal |
| **émission** | une transmission de ces octets par une radio à un instant donné | l’envoi d’origine ; la retransmission par un répéteur (son chemin diffère) ; un nouvel envoi des mêmes octets deux minutes plus tard |
| **réception** | un observateur qui décode une émission, avec son heure, son SNR et son RSSI | ON8AR et la Heltec entendent le même envoi : une émission, deux réceptions |

Une livraison MQTT en double n’est jamais une nouvelle réception : la clé `observer:session:seq` existe déjà, le message est compté dans `deliveries` et nulle part ailleurs. Un même message relivré avec un autre contenu est un conflit : la première version reste.

### Rapprochement

Le hash seul ne suffit jamais. Deux réceptions ne partagent une émission que si :

1. **les octets sur l’air sont identiques** (hash et chemin) : une retransmission a un autre chemin, c’est une autre émission ;
2. **le profil radio est compatible** : un observateur ON8AR connu sur une autre fréquence ne peut pas avoir entendu la même émission ;
3. **les heures concordent une fois le décalage d’horloge corrigé.** Le décalage de chaque observateur privé vis-à-vis d’ON8AR est la médiane des écarts sur les émissions que chacun a entendues une seule fois. La tolérance vaut quatre fois leur dispersion robuste, plus une seconde, car ON8AR horodate à la seconde entière, et 10 s au plus. Tant qu’il y a moins de 20 émissions de calibration, une réception qu’ON8AR pourrait avoir entendue reste ambiguë (`uncalibrated_clock`), pour qu’une horloge fausse ne crée pas de fausses « nouvelles émissions ».

Les émissions ON8AR sont construites à partir d’ON8AR seul : elles sont les mêmes avec ou sans observateurs privés. Une réception privée a trois issues :

- elle rejoint l’une d’elles (`shared`) ;
- elle ouvre une émission qu’ON8AR n’a pas entendue (`new_emission` si le hash est connu, `new_packet` sinon) ;
- elle reste **ambiguë** et brute.

| Raison d’une réception ambiguë | Cas |
|---|---|
| `two_emissions`, `several_emissions` | plusieurs émissions ON8AR des mêmes octets à portée |
| `timing` | une émission voisine trop proche pour trancher |
| `trace` | un TRACE dont le chemin n’est pas conservé dans `mesh.db` |
| `observer_twice` | deux réceptions du même observateur pour une seule émission, alors qu’une radio ne décode une émission qu’une fois |
| `uncalibrated_clock` | trop peu d’émissions communes pour connaître le décalage d’horloge |
| `late_publish` | un paquet publié en retard par le firmware observateur |

### Vérification sur des données réelles

Sur l’instantané local (3,1 jours, 265 107 réceptions ON8AR), un observateur ON8AR bruxellois a été retiré du flux puis traité comme observateur privé, avec 3,2 s de décalage d’horloge ajouté. Le décalage retrouvé est de 3,19 s, et la classification est identique à celle obtenue sans décalage.

| Ses 19 438 réceptions | Rapprochement | Contrôle en SQL |
|---|---:|---:|
| rejoignent une émission ON8AR | 7 196 | 7 354, mêmes octets entendus par un autre observateur dans les 2 s |
| restent ambiguës | 301 | |
| sont de nouvelles émissions d’un paquet connu | 11 799 | |
| portent un hash que personne d’autre n’a entendu | 142 | 142 |

Un rapprochement sur le seul hash aurait déclaré 19 296 réceptions « déjà entendues ».

### Capteur hors ligne

L’exposition d’un observateur vient uniquement de ses heartbeats. Elle couvre l’intervalle entre deux heartbeats consécutifs de la même session qui disent tous les deux `listening`, espacés de 2,5 intervalles au plus et sans redémarrage de la radio entre les deux (`uptime_s`). Un compteur figé retire aussi les `stall_s` qui précèdent. Hors exposition, une émission ON8AR n’est ni entendue ni manquée : elle sort du dénominateur. Une réception arrivée en retard (broker injoignable pendant un temps) compte toujours, à son heure de capture.

## Limites connues

- L’heure d’une réception privée est celle du collecteur, pas celle de la radio. La latence USB est de quelques millisecondes, bien en dessous de la seconde d’ON8AR. Avec le firmware observateur, c’est l’heure de publication : juste après la réception quand le WiFi tient, en retard après une coupure.
- Deux répéteurs qui partagent un préfixe et retransmettent les mêmes octets à moins d’une seconde d’intervalle se confondent dans les horodatages d’ON8AR. L’erreur va toujours dans le même sens : elle sous-compte les émissions et n’en ajoute jamais.
- `mesh.db` ne conserve pas le chemin des TRACE : un TRACE qu’ON8AR a entendu reste ambigu.
- Le modèle radio place tous les observateurs fixes à la même hauteur. `height_m` est enregistré, mais pas encore utilisé.
