# BBS MeshCore de BeMeshLink

Le BBS est un tableau d'affichage en texte, lisible sur [bbs.bemeshlink.app](https://bbs.bemeshlink.app) et par message direct MeshCore. Ce guide sert à l'installer, à le mettre à jour et à l'exploiter ; il donne aussi les [commandes radio](#commandes-radio) et leurs limites.

Le BBS tourne sur le serveur maison, où la radio est branchée en USB, dans son propre conteneur `bemeshlink-bbs`, avec sa base SQLite, ses secrets et ses sauvegardes. Le site, lui, est sur un [VPS](../vps/README.md). Les deux ne partagent ni base, ni cookies, ni identifiants : arrêter, mettre à jour ou revenir en arrière sur le BBS ne touche ni au site, ni à la collecte, ni au broker MQTT, ni au worker GPU de la même machine.

La radio est une Heltec V3 dédiée, en firmware Companion USB. Le conteneur ne reçoit que ce périphérique série. Il ne tourne ni en mode privilégié ni avec le socket Docker. Le BBS ne flashe jamais rien. BE-BRU-ARB01 n'est jamais concerné.

## Fichiers sur l'hôte

Tout se trouve sous `~/.local/share/bemeshlink-bbs` (répertoire 0700 de l'utilisateur `ops`) :

| Fichier | Contenu |
| --- | --- |
| `bbs.env` (0600) | réglages et secrets, lus par le conteneur |
| `data/bbs.sqlite3` | la base (messages, modération, sessions, anti-doublons) |
| `data/backups/` | sauvegardes quotidiennes vérifiées, les 14 dernières |
| `current.tag`, `previous.tag` | version en service et version précédente de l'image |

`bbs.env` contient :

```sh
# meshcore, ou sim pour la radio simulée
BBS_RADIO=meshcore
BBS_RADIO_DEVICE=/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0
BBS_PUBLIC_ORIGIN=https://bbs.bemeshlink.app
# * : tout contact peut POST ; sinon des clés publiques séparées par des virgules
BBS_RADIO_WRITERS=*
# off : publié dès le OUI ; on (défaut) : en attente de modération
BBS_MODERATION=off
# python -m bbs hash-password
BBS_ADMIN_PASSWORD_HASH=scrypt$...
# coupe les réponses radio quel que soit le réglage en base
# BBS_RADIO_REPLIES=off
# recette seulement, avec BBS_RADIO=sim
# BBS_SIM_API=1
```

Mettez chaque commentaire sur sa propre ligne : Docker garde dans la valeur tout ce qui suit le signe `=`.

Un réglage absent prend son défaut :

| Réglage | Défaut | Effet |
| --- | --- | --- |
| `BBS_RADIO` | `sim` | radio simulée tant que `meshcore` n'est pas écrit |
| `BBS_RADIO_WRITERS` | vide | personne ne peut `POST` par radio |
| `BBS_MODERATION` | `on` | un message attend la modération |
| `BBS_RADIO_REPLIES` | `on` | `off` coupe les réponses radio |
| `BBS_FEEDS` | en service | `off` coupe la météo et les flux |

Le chemin `by-id` de la Heltec contient le numéro de série `0001`, commun à toutes les CP2102 des Heltec. Ne branchez pas une deuxième Heltec sur ce serveur : elle prendrait le même nom. Les chemins `by-path` contiennent des `:` que `docker --device` refuse.

## Installer ou mettre à jour

Travaillez depuis une copie du dépôt sur le serveur (`git archive` des dossiers `bbs` et `deploy/bbs`), avec `S=deploy/bbs/bbs.sh`.

### Première installation

1. Construisez l'image, puis l'empreinte du mot de passe d'administration (16 caractères au moins) :

   ```sh
   $S build <tag> <dossier des sources>
   docker run --rm -i bemeshlink-bbs:<tag> hash-password < fichier-du-mot-de-passe
   ```

2. Écrivez `~/.local/share/bemeshlink-bbs/bbs.env`, avec cette empreinte dans `BBS_ADMIN_PASSWORD_HASH`.
3. Démarrez le BBS, puis réglez la radio. L'ordre compte : `setup-radio` se sert de l'image que `up` a notée dans `current.tag`.

   ```sh
   $S up <tag>
   $S setup-radio "BeMeshLink BBS"    # nom, réglages radio belges, pas de position
   $S status
   ```

### Mise à jour

```sh
$S build <tag> <dossier des sources>
$S down; $S up <tag>
$S status
```

### Ce que règle `setup-radio`

`setup-radio` règle la radio sur 869,618 MHz, 62,5 kHz, SF8, CR 4/8 (le réglage de 97,5 % des réceptions mesurées par BeMeshLink), sans répétition côté client, sans position, avec l'ajout automatique des contacts : un message direct n'est déchiffrable que depuis un contact connu. L'horloge est remise à l'heure à chaque connexion.

### Limites du conteneur

Le conteneur est limité à 0,5 processeur, 256 Mo de mémoire sans swap et 64 processus. Ses journaux sont plafonnés à 3 × 5 Mo et ne contiennent ni texte de message, ni clé publique, ni adresse IP. Il écoute sur `127.0.0.1:8790` seulement.

## Publication HTTPS

Le tunnel Cloudflare du serveur maison (`brumesh-home`) sert le BBS sur sa propre origine. Dans la configuration du tunnel, une règle d'entrée `bbs.bemeshlink.app` → `http://127.0.0.1:8790` est placée avant la règle finale `http_status:404`, avec un enregistrement DNS `CNAME bbs` vers `<id du tunnel>.cfargotunnel.com` (proxifié). Les règles existantes ne changent pas. Le cookie d'administration est `__Host-bbs` (Secure, HttpOnly, SameSite=Strict, 12 heures) : il ne part jamais vers `bemeshlink.app`.

Pour couper l'accès public sans toucher au reste, retirez cette règle et l'enregistrement DNS. Arrêter le conteneur suffit aussi : Cloudflare répond alors 502 pour `bbs.bemeshlink.app` seulement.

## Lien depuis BeMeshLink

La clé `"bbs_url": "https://bbs.bemeshlink.app/"` du `config.json` du site, sur le VPS ([fichiers de configuration](../home/README.md#fichiers-de-configuration)), ajoute « BBS » au menu du tableau de bord à la prochaine analyse nationale. Sans cette clé, il n'y a pas de lien.

Redémarrez l'origine après le changement (`docker restart -t 60 brumesh-origin`). `config.json` est monté seul dans le conteneur : `sed -i` et beaucoup d'éditeurs le remplacent par un nouveau fichier, que l'origine ne voit pas avant son redémarrage.

## Exploitation

| Besoin | Commande (`S=~/bbs/deploy/bbs/bbs.sh`) |
| --- | --- |
| état web et radio | `$S status` ou `curl https://bbs.bemeshlink.app/healthz` |
| la radio seule (200 si liée, 503 sinon) | `curl https://bbs.bemeshlink.app/healthz/radio` |
| **couper les réponses radio** | `$S radio off` (ou le bouton de `/#admin`) ; `$S radio on` pour reprendre |
| **couper tout le BBS** | `$S down` |
| sauvegarde immédiate | `$S backup` |
| restauration | `$S restore bbs-AAAAMMJJ-HHMMSS.sqlite3` (sauvegarde d'abord l'état courant) |
| retour à la version précédente | `$S rollback` ou `$S rollback <tag>` (sauvegarde d'abord) |
| arrêter et relancer | `$S restart` |
| journaux | `$S logs` |

La radio débranchée ne bloque pas le web : `/healthz` reste à 200 et `/healthz/radio` passe à 503. Le BBS retente la connexion toutes les 2 à 60 s. Si la Heltec revient sous un autre numéro de périphérique, lancez `$S restart`. Si le serveur redémarre sans la Heltec, Docker ne peut pas recréer le conteneur avec son périphérique : rebranchez-la, puis lancez `$S restart`, qui retire l'ancien conteneur avant d'en créer un.

## Commandes radio

Le BBS répond seulement en message direct, jamais sur un canal. Une réponse fait au plus 150 octets : le firmware refuse un texte au-delà de 160 octets (`MAX_TEXT_LEN`, 158 après la troisième tentative).

| Commande | Réponse |
| --- | --- |
| `MENU` (ou `AIDE`, `HELP`, `?`) | la liste des commandes |
| `NEWS [page]` | les 3 derniers messages publiés par page, `!` pour une annonce |
| `READ <n> [partie]` | le message n, en parties de 128 octets |
| `METEO [ville]` | la météo Open-Meteo d'une ville belge (13 villes, noms français ou néerlandais, accents facultatifs ; Bruxelles par défaut) |
| `RSS [source] [page]` | les derniers titres MeshCore (versions GitHub), RTBF Info et VRT NWS, 2 par page ; `RSS meshcore`, `RSS rtbf` ou `RSS vrt` pour une seule source |
| `POST <texte>` | contacts de `BBS_RADIO_WRITERS` (`*` : tout le monde) : avertit que le texte sera public et demande `OUI` (ou `NON`) dans les 5 minutes, puis le publie (ou le place en modération avec `BBS_MODERATION=on`) |

### Limites

- 6 commandes par minute et par contact (un avertissement, puis silence) ;
- 40 réponses par 10 minutes pour tout le BBS ;
- sans modération, 10 messages publiés par contact et 100 pour tout le BBS sur 24 h ;
- avec modération, 3 messages en attente par contact et 50 en tout.

L'admin peut supprimer tout message publié.

Un message déjà traité (même expéditeur, même horodatage, même texte) n'a pas de deuxième réponse, même après un redémarrage. Un message vieux de plus de 10 minutes, resté dans la file de la radio pendant une coupure, n'a pas de réponse. Les réponses partent tout de suite ou jamais : une reconnexion ne rejoue rien.

### Météo et flux

Un fil de fond relit la météo et les flux toutes les 30 minutes (`bbs/feeds.py`), avec seulement les titres, dates et liens. Une source en panne garde ses derniers titres et `/healthz` donne l'heure de la dernière réussite (`feeds`). `BBS_FEEDS=off` coupe ces appels sortants.

### Ce que voit le public

Le web public ne montre jamais l'expéditeur radio, sa clé, un identifiant interne ou une adresse IP. La page d'administration montre les 8 premiers caractères de la clé pour la modération.

## Recette

`deploy/bbs/e2e.py` vérifie une instance en radio simulée (`BBS_RADIO=sim`, `BBS_SIM_API=1`), sur une instance de recette séparée et jamais en production :

```sh
BBS_HOME=<instance de recette> BBS_E2E_PASSWORD_FILE=<fichier> BBS_E2E_WRITER=<12 hex autorisés> \
  python3 deploy/bbs/e2e.py http://127.0.0.1:8790 https://bbs.bemeshlink.app
```

Le script parcourt MENU, POST, confirmation, modération, publication sur le web, refus d'un contact non autorisé, doublons, interrupteur radio, redémarrage, sauvegarde et restauration. La liaison radio réelle se vérifie à la main avec une deuxième radio.
