# BeMeshLink sur le VPS

Ce guide décrit la machine de production de [bemeshlink.app](https://bemeshlink.app) et tout ce qui l'entoure : base de données, déploiement, seconde machine de secours, worker GPU et sauvegardes. Il s'adresse à la personne qui exploite le site.

Depuis le 25 décembre 2026, la production tourne sur un VPS Contabo (8 cœurs, 23 Go, sans GPU). Le conteneur, `start.sh`, `run.py`, les fichiers de configuration, la surveillance et les pages optionnelles sont décrits dans le [guide du lanceur](../home/README.md). Tout est dans le dossier `~/.local/share/brumesh-home` de l'utilisateur `ops`.

| Élément | Où |
|---|---|
| Site, API, collecte, calcul national | conteneur `brumesh-origin` sur le VPS |
| Base de données | PlanetScale PostgreSQL 17, PS-80 simple, AWS Francfort, base `bemeshlink`, facturée par Cloudflare |
| Rapports, tuiles de calcul, sauvegardes | R2, juridiction UE : `bemeshlink-history`, `bemeshlink-compute`, `bemeshlink-backup` ; `bemeshlink-images` pour les images partagées et `bemeshlink-repeaters` pour les scans 3D des répéteurs, chacun avec son propre jeton et hors des sauvegardes |
| Entrée publique | tunnel Cloudflare `bemeshlink-vps` (conteneur `bemeshlink-cloudflared`, ou l’origine elle-même avec [deux machines](#deux-machines)), aucun port ouvert sauf SSH |
| `www.bemeshlink.app` | redirection 301 vers `bemeshlink.app`, faite par Cloudflare sans passer par le VPS : une règle de redirection et un enregistrement AAAA `100::` derrière le proxy |
| Calcul GPU | [worker de confiance](#worker-gpu-à-la-maison) sur le serveur maison (RTX 2070 SUPER) |
| BBS | reste sur le serveur maison (radio USB), par le tunnel `brumesh-home` ([guide](../bbs/README.md)) |
| Page de statut des services | second VPS, par son propre tunnel `bemeshlink-status` ([guide](../status/README.md)) |

## Base de données

- Connexion directe sur le port 5432, en TLS vérifié (`sslmode=verify-full`, avec les autorités du système copiées dans `pg-ca.crt`). Le port 6432 (PgBouncer, mode transaction) ne convient pas : l'application règle `search_path` par session et crée des vues temporaires. Hyperdrive ne sert qu'aux Workers Cloudflare, pas à un programme Python.
- La base `bemeshlink` est en `C.UTF-8`, l'ordre de tri de SQLite et de l'ancienne image Alpine. La base par défaut `postgres` est en `en_US` : ne l'utilisez pas.
- Le rôle SQL `bemeshlink` possède tous les schémas et n'a accès qu'à cette base. Le nom de connexion est `bemeshlink.<branche>`. 50 connexions au plus. Le support en garde 8 au plus, réutilisées pendant une minute.
- Une requête coûte environ 5 ms de réseau.
- Avec « Mon répéteur » activé, chaque affichage de la page d’un répéteur (`/relais/<clé>`) interroge la base, par quatre connexions à la fois au plus ; elle venait jusque-là de la mémoire. Après une seconde d’attente, elle s’affiche sans la description.

## Réglages Cloudflare

La zone `bemeshlink.app` est en offre Pro. Ces réglages s’écartent de ceux d’origine, et le site en dépend :

| Réglage | Valeur | Pourquoi |
|---|---|---|
| Browser Cache TTL | Respect Existing Headers | Sinon un navigateur garde quatre heures ce que l’origine donne pour une minute, comme le badge d’un nœud masqué |
| Always Online | coupé | Une vieille copie d’une page montrerait des nœuds masqués ou effacés |
| Minimum TLS Version | 1.2 | TLS 1.0 et 1.1 sont abandonnés |
| JavaScript Detections | coupé | Ajoute un script aux pages, et aucune règle ne s’en sert. La page Vie privée dit qu’il n’y en a pas |
| Règle de configuration « Programs » | Browser Integrity Check coupé pour l’API, le MCP, `report.json`, les badges, l’API des workers, le MQTT, le wardriving et les micrologiciels | Il refusait par un `403` tout programme Python qui garde son `User-Agent` par défaut. Il le fait encore pour les pages |
| Règle de sécurité « Phone line », en premier | Skip, sans journal | [Ligne téléphonique](../phone/README.md) |
| Cloudflare Managed Ruleset | en marche, réglages d’origine, sauf sur les formulaires, les envois de fichiers et les programmes | Arrête les attaques connues sur les pages et l’API. Un texte libre ou une photo peut ressembler à une attaque : ces adresses sont écartées ([liste](#adresses-écartées-du-pare-feu)) |
| Cloudflare Access, application « BeMeshLink admin » | `/admin` et `/admin/*`, une seule adresse e-mail admise, session de sept jours | Une connexion au compte Cloudflare, avant le mot de passe de `/admin` |

À ne jamais activer :

- « Remove visitor IP headers » et Pseudo IPv4 « Overwrite Headers » : l’origine perdrait l’adresse des visiteurs, et tous partageraient la même limite de requêtes ;
- le cache sur `/tiles/` : `belgium.pmtiles` pèse 675 Mo, plus que les 512 Mo que Pro sait garder, et chaque lecture partielle pourrait tirer le fichier entier par le tunnel.

**Une requête légitime est bloquée.** Security, Analytics, Events donne la règle en cause : coupez cette règle-là, pas tout le pare-feu. Une nouvelle route qui reçoit du texte libre ou un fichier s’ajoute aux [adresses écartées](#adresses-écartées-du-pare-feu).

**`/admin` ne se met plus à jour.** Sa connexion Cloudflare a expiré : rechargez la page. Si Access lui-même tombe en panne, supprimez l’application dans Zero Trust, Access, Applications : le mot de passe de `/admin` reste.

Une règle qui bloque les adresses « contenant `.php` » couperait MeshMapper, qui écrit sous `/wardrive-api.php/`.

### Adresses écartées du pare-feu

L’expression de la règle « Cloudflare Managed Ruleset » écarte :

- les noms `workers.bemeshlink.app` et `mqtt.bemeshlink.app` ;
- sur `bbs.bemeshlink.app`, ce qui commence par `/api/admin/` ;
- sur `bemeshlink.app`, `/mqtt` et ce qui commence par `/api/v1/mcp`, `/api/v1/ask`, `/api/v1/support`, `/api/v1/feedback`, `/api/v1/images`, `/api/v1/repeaters`, `/api/v1/privacy`, `/api/v1/push/`, `/api/v1/wardrive`, `/wardrive-api.php/` ou `/admin/support`.

## Déployer

Chaque push sur `main` déploie : `.github/workflows/deploy.yml` s'exécute sur le runner `bemeshlink-vps`, construit l'image sans CuPy (`--build-arg GPU=0`) et la démarre avec `BRUMESH_HOME_GPU=0`. Ses étapes, le retour arrière automatique et la mise en place du runner sont dans [Déploiement automatique](../home/README.md#déploiement-automatique).

À la main, en `ops`, à la racine d'une copie du dépôt :

```sh
docker build --build-arg GPU=0 --target home -t "bemeshlink-home:$(git rev-parse HEAD)" -f deploy/doks/Dockerfile .
docker stop -t 60 brumesh-origin; docker rm -f brumesh-origin
BRUMESH_HOME_GPU=0 BRUMESH_HOME_IMAGE="bemeshlink-home:$(git rev-parse HEAD)" sh deploy/home/start.sh
python3 deploy/doks/smoke.py --home
```

Pour revenir à la version précédente, passez à `start.sh` une des trois dernières images, gardées par le déploiement (`docker images bemeshlink-home`), après les mêmes `docker stop` et `docker rm`.

## Deux machines

Une seconde machine peut attendre à côté et reprendre tout le site si la première meurt : pages, API, collecte, support, Telegram et analyse. Une seule travaille à la fois. Elle tient pour cela un bail dans la base (`deploy/home/lease.py`), qu’elle renouvelle toutes les 10 secondes ; l’autre prend sa place après 90 secondes sans renouvellement.

| Événement | Ce qui se passe |
|---|---|
| Machine morte ou figée | L’autre prend le relais après 90 à 100 secondes, plus son démarrage. Mesurez-le avec les essais ci-dessous |
| L’API, Caddy ou le broker s’arrête | La machine rend le bail, l’autre le prend dans les 10 secondes |
| Déploiement | La machine garde le bail et revient, comme avant |
| Base arrêtée | Rien ne bouge : les pages restent en ligne |

Pendant un relais, les pages répondent par une erreur, les paquets envoyés à notre broker sont perdus (la collecte CoreScope se rattrape) et l’analyse en cours est refaite. Il n’y a pas de retour automatique vers la première machine.

Ce que cela ne couvre pas : une panne de PlanetScale, de R2 ou de Cloudflare ; une machine qui atteint la base mais plus Cloudflare (arrêtez-la, l’autre prend le relais) ; une machine coupée de la base seule, qui sert encore une partie des visites jusqu’à ce qu’elle la retrouve ; le téléphone, dont la passerelle ne tourne que sur une machine ([la changer de machine](../phone/README.md#changer-la-passerelle-de-machine)).

### Préparer la première machine

À faire une fois que **deux** déploiements ont eu lieu avec le bail : l’image d’avant, qu’un retour en arrière remettrait, l’ignore. Le conteneur de l’origine ouvre ensuite le tunnel lui-même. En `ops`, dans `~/.local/share/brumesh-home` :

```sh
img=$(docker inspect -f '{{.Config.Image}}' brumesh-origin)
docker run --rm --network none --user 0 -v "$PWD:/c" --entrypoint sh "$img" \
    -c 'cp /c/tunnel.token /c/tunnel.key && chown 10001:10001 /c/tunnel.key && chmod 400 /c/tunnel.key'
```

Relancez le workflow `deploy` (Actions, « Run workflow »). Quand `docker logs brumesh-origin 2>&1 | grep 'Registered tunnel'` répond, retirez l’ancien connecteur. **Il doit être arrêté avant que la seconde machine démarre** : après un relais, il enverrait des visiteurs vers une machine sans site.

```sh
docker update --restart=no bemeshlink-cloudflared && docker stop bemeshlink-cloudflared
```

### Installer la seconde

Un VPS de même taille, Ubuntu 24.04, au nom d’hôte différent (`hostname`) : c’est lui qui distingue les machines. En root :

```sh
curl -fsSL https://get.docker.com | sh
adduser --uid UID --disabled-password --gecos '' ops && usermod -aG docker ops
install -d -m 700 -o ops -g ops /home/ops/.ssh
install -m 600 -o ops -g ops ~/.ssh/authorized_keys /home/ops/.ssh/
mkdir -p /etc/systemd/journald.conf.d
printf '[Journal]\nMaxRetentionSec=30day\n' > /etc/systemd/journald.conf.d/retention.conf
systemctl restart systemd-journald
```

`UID` est ce que répond `id -u ops` sur la première : la copie ci-dessous garde les propriétaires. La durée du journal est celle que la page de confidentialité annonce (`legal.log_retention`).

Fermez tous les ports entrants sauf SSH. Puis, depuis votre ordinateur, copiez la configuration avec ses propriétaires ; rien ne s’écrit sur votre ordinateur :

```sh
ssh ops@VPS2 'mkdir -p -m 700 ~/.local/share/brumesh-home'
ssh ops@VPS1 'docker run --rm --network none -v ~/.local/share/brumesh-home:/c:ro alpine tar -C /c -cf - .' |
  ssh ops@VPS2 'docker run --rm -i --network none -v ~/.local/share/brumesh-home:/c alpine tar -C /c -xpf -'
```

**Refaites cette copie après chaque changement** de `config.json`, de `runtime.env`, d’une clé, du fond de carte ou du firmware, puis relancez le workflow `deploy` : un `docker restart` ne relit pas `runtime.env` et n’ajoute pas une nouvelle clé. Sinon elle reprendrait le site avec les anciens réglages.

Installez sur la seconde un runner GitHub (Settings, Actions, Runners, « New self-hosted runner ») avec l’étiquette `bemeshlink-vps-2`, puis déclarez les deux machines, celle qui porte le site d’habitude en premier :

```sh
gh variable set ORIGINS --body '["bemeshlink-vps","bemeshlink-vps-2"]'
gh workflow run deploy.yml --ref main
```

Installez-y aussi `backup.sh` et son minuteur, **sans l’activer** : une seule machine sauvegarde.

### Vérifier et essayer

- `docker logs --tail 5 brumesh-origin` sur la seconde : `origin: standing by, "…" leads`.
- `docker exec brumesh-origin python -m deploy.home.lease`, sur l’une ou l’autre, nomme celle qui porte le site.
- **Passer la main** : `docker stop -t 60 brumesh-origin` sur la première, attendez que l’autre dise `leading`, puis `docker start brumesh-origin`. Elle revient en attente.
- **Mort réelle** : éteignez la première depuis le panneau de l’hébergeur. À faire une fois, à une heure calme : un simple `docker kill` ferme les connexions proprement, une vraie panne non.

Après chaque essai : `python3 deploy/doks/smoke.py --home`, `/admin`, un message Telegram, et un nouveau rapport dans l’heure.

### Quand la première est vraiment morte

1. Le site est déjà passé sur la seconde.
2. `gh variable set ORIGINS --body '["bemeshlink-vps-2"]'` : un déploiement attendrait sans fin un runner éteint.
3. Activez les sauvegardes sur la seconde : `systemctl enable --now bemeshlink-backup.timer`.
4. Si la première revient, elle se met en attente. Si un réglage a changé entre-temps, faites d’abord la copie dans l’autre sens, de VPS2 vers VPS1. Remettez `ORIGINS`, et la sauvegarde sur une seule des deux.

**Toute opération « origine arrêtée »** (restauration, `VACUUM (FULL)`) demande d’arrêter les deux machines, celle qui attend d’abord : sinon elle reprendrait le site 90 secondes plus tard, en pleine opération.

**Revenir à une machine** : `docker rm -f brumesh-origin` sur la seconde, puis `gh variable delete ORIGINS`. Sans `tunnel.key`, une machine refuse de prendre la place d’une autre encore en vie.

La seconde machine peut aussi calculer pour le site. Installez-y le worker avec une limite de mémoire écrite à la main, qui laisse au site la place de reprendre :

```sh
curl -fsSL https://bemeshlink.app/worker-install | BEMESH_WORKER_DEDICATED=1 BEMESH_WORKER_MEMORY_MB=8192 sh
```

Puis marquez-le de confiance dans `/admin`. Sans `BEMESH_WORKER_MEMORY_MB`, il prendrait toute la mémoire sauf 1 Gio. Sans `BEMESH_WORKER_DEDICATED=1`, l’installateur le plafonnerait à 3 Go sur 8 cœurs, trop peu pour les étapes de l’analyse. Ses processus ont la priorité la plus basse : le site passe devant.

## Mot de passe de la boîte mail

L’équipe IA et sa mise en service sont décrites dans le [guide du lanceur](../home/README.md#léquipe-ia-et-la-boîte-mail), et le mot de passe à prendre chez Google [au même endroit](../home/README.md#la-boîte-chez-google-workspace). Cette section dit comment donner le fichier `mail.key` au conteneur, qui tourne sous l’UID 10001 : `ops` n’a pas `sudo` sans mot de passe, mais il a Docker. Origine en marche, dans `~/.local/share/brumesh-home` :

```sh
docker run --rm --network none --user 0 -v "$PWD/mail.key:/k" --entrypoint sh \
    "$(docker inspect -f '{{.Image}}' brumesh-origin)" -c 'chown 10001:10001 /k && chmod 400 /k'
```

`ops` ne peut alors plus lire ni modifier le fichier, seulement le supprimer pour en écrire un autre.

Faites de même pour les autres clés, en remplaçant `mail.key` dans la commande :

- `anthropic.key`, la clé de [Merle et de l’équipe IA](../home/README.md#assistant) ;
- `phone.key`, la clé de la [ligne téléphonique](../home/README.md#la-ligne-téléphonique). La passerelle en a sa copie, dans `~/.local/share/bemeshlink-phone/keys` ;
- `google.key`, l’accès à [Google Workspace](../google/README.md) ;
- `telegram.key`, la clé du [bot Telegram](../home/README.md#le-bot-telegram).

## Worker GPU à la maison

```sh
curl -fsSL https://bemeshlink.app/worker-install | BEMESH_WORKER_RESOURCE=gpu \
    BEMESH_WORKER_GPU_CPUS=10 BEMESH_WORKER_GPU_MEMORY_MB=12288 sh
```

Marquez-le ensuite « de confiance » dans `/admin`. Il prend le planificateur, l'apprentissage et la carte de couverture. L'apprentissage demande 4096 Mo, plus que la taille par défaut du worker GPU (3072 Mo). Sans worker à jour, le VPS calcule tout lui-même, sur ses processeurs.

Le même worker peut aussi préparer les photos des scans 3D : [`BEMESH_WORKER_PHOTOS=1`](../compute/README.md#préparer-les-photos-des-scans).

## Sauvegardes

### Ce qui est sauvegardé

`backup.sh`, installé en `/usr/local/bin/bemeshlink-backup` avec `bemeshlink-backup.timer` (03:30), écrit dans `bemeshlink-backup` :

- `postgres/brumesh-AAAAMMJJ-HHMM.dump`, un `pg_dump` relu avant l'envoi, et `postgres/blocked-nodes-….txt`. Verrou R2 de 14 jours : même la clé du serveur ne peut pas les effacer. Expiration à 60 jours ;
- `mirror/`, la copie des buckets `history` et `compute`, et `deleted/`, ce que le miroir a remplacé ou retiré (14 jours).

`~/.local/share/brumesh-home/backup.env` (mode 0600) contient la connexion `rclone` nommée `R2`. Sa clé écrit dans le bucket de sauvegarde et ne fait que lire les autres. `~/backup/last-success` contient l'heure de la dernière sauvegarde réussie. PlanetScale garde en plus ses propres sauvegardes.

`config.json`, `runtime.env`, `anthropic.key`, `mail.key`, `phone.key`, `google.key`, `telegram.key`, `tunnel.key` et le dossier de la [passerelle téléphonique](../phone/README.md) ne sont dans aucune sauvegarde : gardez les secrets dans votre gestionnaire de mots de passe. Les demandes et les lettres sont dans le schéma `support`, donc dans le `pg_dump` : une demande supprimée du site y reste jusqu’à 60 jours.

### Restaurer

Restaurez dans une base vide, origine arrêtée, sur les deux machines s’il y en a deux et celle qui attend d’abord.

1. Prenez dans le bucket de sauvegarde le dump voulu et la liste de nœuds masqués **la plus récente** (`postgres/blocked-nodes-….txt`).
2. Restaurez avec les outils de PostgreSQL 17. `$DSN` est la valeur de `MESHINSIGHT_POSTGRES_DSN` dans `runtime.env` ; si elle nomme `/etc/brumesh/pg-ca.crt`, c’est le chemin du conteneur : `backup.sh` montre comment lancer ces outils depuis l’image `postgres:17` avec ce fichier.

   ```sh
   pg_restore -d "$DSN" --no-owner --no-privileges --no-comments --exit-on-error --jobs=6 brumesh-AAAAMMJJ-HHMM.dump
   vacuumdb --analyze-in-stages -d "$DSN"
   ```

3. Remettez les nœuds masqués **avant** de redémarrer l’origine : [la commande](../home/README.md#après-la-restauration-dune-sauvegarde).
