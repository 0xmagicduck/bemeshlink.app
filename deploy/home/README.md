# BeMeshLink : lanceur, configuration et pages optionnelles

Ce guide s’adresse à la personne qui exploite le site. Il décrit le conteneur de l’origine (`brumesh-origin`) : comment le construire, le démarrer, le configurer, le surveiller et ouvrir ses pages optionnelles.

**Où tourne la production.** Depuis le 25 décembre 2026, sur un VPS : la machine, la base PlanetScale, les buckets R2, les sauvegardes et le passage à deux machines sont dans [deploy/vps/README.md](../vps/README.md). Le lanceur, `runtime.env` et `config.json` décrits ici sont les siens, dans `~/.local/share/brumesh-home`. Le nom « home » vient de l’ancien serveur et « brumesh » de l’ancien nom du projet : ils restent tels quels dans le code.

| Partie | État |
|---|---|
| Lanceur, configuration, surveillance, pages optionnelles, support | actuel, utilisé par la production |
| [Ancienne production : le serveur maison](#ancienne-production--le-serveur-maison) (PostgreSQL et Garage sur place, calcul sur la carte graphique) | gardé pour un retour arrière |

Le serveur maison ne garde que le worker GPU ([deploy/vps/README.md](../vps/README.md#worker-gpu-à-la-maison)) et le [BBS](../bbs/README.md).

## Sommaire

- [Construire et démarrer](#construire-et-démarrer)
- [Déploiement automatique](#déploiement-automatique)
- [Fichiers de configuration](#fichiers-de-configuration)
- [Variables d’environnement](#variables-denvironnement)
- [Calcul : processeurs, workers et carte graphique](#calcul--processeurs-workers-et-carte-graphique)
- [Surveillance des processus](#surveillance-des-processus)
- [Vie privée et mentions légales](#vie-privée-et-mentions-légales)
- [Fond de carte et cartes hors ligne du T-Deck](#fond-de-carte-et-cartes-hors-ligne-du-t-deck)
- [Firmware du T-Deck](#firmware-du-t-deck)
- [Publier le broker MQTT via Cloudflare Tunnel](#publier-le-broker-mqtt-via-cloudflare-tunnel)
- [Être trouvé par les agents (DNS)](#être-trouvé-par-les-agents-dns)
- [Ciel de la carte en 3D](#ciel-de-la-carte-en-3d)
- [Page « Idées et bugs »](#page--idées-et-bugs-)
- [Page « Partager une image »](#page--partager-une-image-)
- [Page « Mon répéteur »](#page--mon-répéteur-) et [scans 3D](#scans-3d)
- [Assistant](#assistant)
- [Demandes des visiteurs](#demandes-des-visiteurs) : [équipe IA et boîte mail](#léquipe-ia-et-la-boîte-mail), [téléphone](#la-ligne-téléphonique), [Google Workspace](#google-workspace), [Telegram](#le-bot-telegram)
- [Ancienne production : le serveur maison](#ancienne-production--le-serveur-maison)

## Construire et démarrer

`deploy.yml` construit l’image et redémarre l’origine à chaque push sur `main` (voir [Déploiement automatique](#déploiement-automatique)). Pour le faire à la main sur le VPS, suivez [ses commandes](../vps/README.md#déployer) : la production tourne sans carte graphique (`GPU=0`). Sur une machine avec une carte NVIDIA :

```sh
docker build --target home -t "bemeshlink-home:$(git rev-parse HEAD)" -f deploy/doks/Dockerfile .
docker rm -f brumesh-origin
BRUMESH_HOME_IMAGE="bemeshlink-home:$(git rev-parse HEAD)" sh deploy/home/start.sh
```

`start.sh` refuse de démarrer sans `BRUMESH_HOME_IMAGE`. Le conteneur utilise le réseau de l’hôte. Caddy y écoute sur `127.0.0.1:8780`, et le tunnel Cloudflare sert `bemeshlink.app` depuis cette adresse.

Rien d’important ne vit dans le conteneur : son système de fichiers est en lecture seule et ses fichiers de travail sont dans des `tmpfs`. PostgreSQL conserve les paquets, les historiques, les sessions de wardriving, les abonnements Web Push et les observations privées. Les rapports publiés et les données de démarrage sont dans le bucket privé que nomme `SPACES_BUCKET`, sous `home/`, et l’origine les reprend au redémarrage.

### Répéter avant de mettre en production

```sh
BRUMESH_HOME_IMAGE=bemeshlink-home:<sha> sh deploy/home/start.sh rehearsal
```

La répétition vérifie l’origine avec la base de répétition. Elle ne lance ni la collecte, ni les tâches périodiques, ni le tunnel, ni l’équipe IA, et ne monte pas leurs clés. Elle porte le même nom de conteneur et le même port que la production : lancez-la sur une autre machine, ou production arrêtée. Arrêtez-la avant de configurer la base de production et de lancer `start.sh` sans argument.

### Lire les journaux

En production, les journaux de l’origine vont dans le journal de l’hôte (pilote `journald`) et survivent aux déploiements :

```sh
journalctl CONTAINER_TAG=brumesh-origin
```

Caddy n’écrit aucun journal d’accès et ses avertissements ne portent plus la requête du visiteur (adresse IP, URL, en-têtes) depuis la 2.72 ; les lignes d’avant restent jusqu’à l’expiration du journal, ou jusqu’à un `journalctl --vacuum-time` lancé à la main. En répétition, le conteneur tourne sans pilote de journaux.

### Lancer un calcul national à la main

```sh
docker exec brumesh-origin python deploy/home/run.py national
curl https://bemeshlink.app/healthz
```

La première commande calcule le rapport et le publie dans le bucket après réussite. La seconde contrôle le rapport national.

## Déploiement automatique

`.github/workflows/deploy.yml` se déclenche à chaque push sur `main` (et à la demande, via `workflow_dispatch`). Après la suite de tests, le job `deploy` s’exécute sur un runner GitHub auto-hébergé, installé sur la machine qui porte le site. La variable `ORIGINS` du dépôt nomme ces machines par l’étiquette de leur runner ; sans elle, c’est `bemeshlink-vps`. S’il y en a [deux](../vps/README.md#deux-machines), elles passent l’une après l’autre.

Sur chaque machine, le job :

1. construit l’image `home` étiquetée par le SHA, sans CuPy ;
2. arrête `brumesh-origin` (60 secondes au plus) et le remplace avec `start.sh` ;
3. attend, 4 minutes au plus, que l’origine dise dans son journal qu’elle porte le site ou qu’elle attend ;
4. exécute `python3 deploy/doks/smoke.py --home`.

Si une étape échoue, il remet l’image précédente en service, la contrôle à son tour et le workflow reste rouge : le nouveau commit reste à corriger. S’il réussit, il supprime les anciennes images `bemeshlink-home` et garde les trois plus récentes pour un retour arrière.

À configurer : installer le runner sous l’utilisateur qui possède `~/.local/share/brumesh-home` et qui peut utiliser Docker, avec les libellés `self-hosted`, `linux` et celui de la machine, puis créer l’environnement GitHub `production`. Aucun secret GitHub n’est nécessaire, les identifiants restent dans `runtime.env`.

## Fichiers de configuration

Tout est dans `~/.local/share/brumesh-home` (ou le dossier que donne `BRUMESH_HOME_CONFIG`), un répertoire privé de l’hôte. Les fichiers montés dans le conteneur doivent pouvoir être lus par son UID 10001.

| Fichier | Contenu | Sans lui |
|---|---|---|
| `runtime.env` | Les [variables d’environnement](#variables-denvironnement), dont les identifiants de la base et des buckets | le lanceur s’arrête |
| `config.json` | Les réglages du site ; les clés possibles sont dans `config.example.json` | le lanceur s’arrête |
| `pg-ca.crt` | Les autorités qui vérifient le certificat de la base | le lanceur s’arrête |
| `broker/{acl,passwd}` | Les comptes et les droits de Mosquitto | le lanceur s’arrête (dossier `broker/`) |
| `vapid/vapid.pem` | La clé privée des alertes Web Push | le lanceur s’arrête (dossier `vapid/`) |
| `anthropic.key` | La clé de [Merle](#assistant) et de l’équipe IA | ni Merle, ni équipe |
| `mail.key` | Le mot de passe de la [boîte mail](#léquipe-ia-et-la-boîte-mail) | boîte non relevée |
| `phone.key` | La clé de la [ligne téléphonique](#la-ligne-téléphonique) | ligne fermée |
| `google.key` | L’accès à [Google Workspace](#google-workspace) | notes et agenda éteints |
| `telegram.key` | La clé du [bot Telegram](#le-bot-telegram) | bot éteint |
| `tunnel.key` | Le jeton du tunnel, que le conteneur ouvre alors lui-même ([deux machines](../vps/README.md#deux-machines)) | un `cloudflared` à part, sur le réseau de l’hôte, tient le tunnel |
| `basemap/` | Le [fond de carte](#fond-de-carte-et-cartes-hors-ligne-du-t-deck) | tuiles OpenStreetMap |
| `firmware/` | Le [firmware du T-Deck](#firmware-du-t-deck) | `/firmware/` répond 404 |

Les clés `mail`, `phone`, `google`, `telegram` et `tunnel` ne sont pas montées en répétition.

**Après un changement :**

- `config.json` : redémarrez l’origine avec `docker restart -t 60 brumesh-origin`.
- `runtime.env`, une clé ou un dossier ajouté : recréez le conteneur, avec `start.sh` ou en relançant `deploy.yml`. Un `docker restart` ne relit pas `runtime.env` et n’ajoute aucun montage.
- Avec [deux machines](../vps/README.md#installer-la-seconde), refaites aussi la copie vers la seconde.

**Écrire une clé.** Chaque clé va dans un fichier à elle seule, que seul l’UID 10001 peut lire : un fichier illisible laisse sa fonction éteinte, avec une ligne « cannot be read » dans le journal. Sur le VPS, l’utilisateur `ops` passe par Docker pour donner le fichier : [la commande](../vps/README.md#mot-de-passe-de-la-boîte-mail). Sur une machine où vous avez `sudo` :

```sh
sudo chown 10001 anthropic.key && sudo chmod 400 anthropic.key
```

## Variables d’environnement

### Dans `runtime.env`

| Variable | Rôle |
|---|---|
| `MESHINSIGHT_POSTGRES_DSN` | Connexion à PostgreSQL. En production, TLS vérifié avec `pg-ca.crt` ([détails](../vps/README.md#base-de-données)) |
| `MESHINSIGHT_ON8AR_KEY` | Clé donnée par l’opérateur d’ON8AR ; sans elle, ses paquets ne sont pas demandés ([conditions](../../docs/installation.md#les-conditions-don8ar)) |
| `SPACES_ENDPOINT`, `SPACES_BUCKET`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | Bucket S3 des rapports et des données de démarrage |
| `MESHINSIGHT_MQTT_USER`, `MESHINSIGHT_MQTT_PASSWORD` | Compte de lecture sur [notre broker](#publier-le-broker-mqtt-via-cloudflare-tunnel) |
| `MESHINSIGHT_PRIVATE_MQTT_PASSWORD` | Compte de lecture des [observateurs privés](../../docs/observateurs-prives.md) |
| `MESHINSIGHT_VAPID_PUBLIC`, `MESHINSIGHT_VAPID_PRIVATE`, `MESHINSIGHT_VAPID_SUBJECT` | Alertes Web Push ([valeurs](../../docs/tableau-de-bord.md#pwa-et-alertes)) |
| `MESHINSIGHT_WARDRIVE_KEYS` | Clés de wardriving, `nom=clé` séparées par des virgules ([wardriving](../../docs/wardriving.md)) |
| `MESHINSIGHT_MCP_TOKEN` | Jeton exigé par le serveur MCP ; sans lui, le serveur est ouvert ([API](../../docs/api.md)) |
| `MESHINSIGHT_MCP_RATE_PER_MINUTE` | Appels MCP par minute et par visiteur, 180 par défaut |
| `MESHINSIGHT_LIVE_MAX_STREAMS` | Flux en direct ouverts en même temps, 200 par défaut, dont 10 au plus par adresse |
| `MESHINSIGHT_LIVE_POLL_SECONDS` | Intervalle de lecture du flux en direct, 1 seconde par défaut (de 0 à 60) |
| `MESHINSIGHT_REGIONAL_HEALTH_MAX_AGE_SECONDS` | Âge du rapport au-delà duquel `/healthz` répond 503, 3 600 par défaut |
| `BEMESH_COMPUTE_*`, `BEMESH_PUBLIC_WORKERS`, `BEMESH_WARDRIVE_RANKING`, `BEMESH_WARDRIVE_SCORE_SECRET` | Calcul communautaire et classements ([deploy/compute/README.md](../compute/README.md), modèle `coordinator.env.example`). `BEMESH_COMPUTE_ADMIN_SECRET` est aussi le mot de passe de `/admin` |
| `BEMESH_FEEDBACK`, `BEMESH_FEEDBACK_ADMIN_TOKEN` | [Idées et bugs](#page--idées-et-bugs-) |
| `BEMESH_IMAGES`, `BEMESH_IMAGES_S3_*` | [Partager une image](#page--partager-une-image-) |
| `BEMESH_SCAN_S3_*` | [Scans 3D](#scans-3d) |

Une source MQTT de `config.json` nomme elle-même les variables de son compte (`username_env`, `password_env`) : ajoutez-les au même fichier.

### Pour `start.sh`

Elles se donnent sur la ligne de commande qui lance `start.sh`, pas dans `runtime.env`.

| Variable | Rôle | Défaut |
|---|---|---|
| `BRUMESH_HOME_IMAGE` | Image à démarrer | aucun, obligatoire |
| `BRUMESH_HOME_CONFIG` | Dossier de configuration | `~/.local/share/brumesh-home` |
| `BRUMESH_HOME_WORKERS` | Processus et fils de calcul radio | tous les processeurs logiques |
| `BRUMESH_HOME_GPU` | `0` : démarrer sans carte graphique (la production) | `1` |
| `BRUMESH_HOME_PLANNER_REMOTE` | Où part le planificateur | `worker` |
| `BRUMESH_HOME_STAGES_REMOTE` | Où partent trois étapes de l’analyse | `worker` |

### Quand l’API tourne sans `start.sh`

`MESHINSIGHT_ANTHROPIC_KEY_FILE`, `MESHINSIGHT_MAIL_PASSWORD_FILE`, `MESHINSIGHT_PHONE_KEY_FILE`, `MESHINSIGHT_GOOGLE_KEY_FILE` et `MESHINSIGHT_TELEGRAM_KEY_FILE` donnent le chemin des clés que le conteneur lit dans `/etc/brumesh/`.

## Calcul : processeurs, workers et carte graphique

Le calcul national utilise les processeurs logiques de l’hôte et, s’il y en a un, le GPU NVIDIA via NVIDIA Container Toolkit. En production, l’hôte n’en a pas : `BRUMESH_HOME_GPU=0`, et la carte graphique est celle d’un worker.

- **Le planificateur** part vers un worker GPU de confiance s’il y en a un (`worker`), pendant que le serveur calcule la carte de couverture. Il repart sur le serveur si aucun ne le prend. `BRUMESH_HOME_PLANNER_REMOTE=` force le calcul local.
- **Trois étapes de l’analyse** (vérification des positions, modèle radio, vérification du wardriving) partent de même vers un worker de confiance d’au moins 5 120 Mio et 4 cœurs, sans carte graphique ([louer un VPS](../compute/README.md#louer-un-vps-pour-soulager-le-site)). `BRUMESH_HOME_STAGES_REMOTE=` les garde sur le serveur.

Dans `report.json`, `meta.compute.stages` nomme celles faites ailleurs, `meta.compute.planner` indique le moteur distant, et les durées de `meta.timings` se recouvrent : leur somme dépasse `meta.compute_s`.

## Surveillance des processus

`run.py` lance et surveille les processus de l’origine.

| Processus | S’il s’arrête |
|---|---|
| API, Caddy, Mosquitto | le conteneur s’arrête, et Docker le redémarre |
| Collecteurs (`live`, journal MQTT, observateurs privés), tunnel | le site continue ; relancé après 5 s, puis de plus en plus tard jusqu’à 5 minutes, avec une ligne dans le journal |

Les observateurs privés ne démarrent que si `private_observers.enabled` vaut `true`.

Chaque tâche périodique a une durée maximale, au-delà de laquelle elle est arrêtée avec tout ce qu’elle a lancé :

| Tâche | Fréquence | Durée maximale | Condition |
|---|---|---|---|
| `national` : analyse et publication | 30 minutes | 45 minutes | toujours |
| `compute` : entretien de la file de calcul | 15 minutes | 15 minutes | `BEMESH_COMPUTE_ENABLED=1` |
| `map` : lecture de la carte MeshCore (`map-sync`) | un jour | 15 minutes | une source `meshcore_map` activée |
| `scans` : modèles 3D des répéteurs | une minute | 100 minutes | [scans 3D](#scans-3d) ouverts |

### Contrôler la santé du site

`/healthz` donne trois états à suivre séparément :

- `status` vaut `ok`, ou `stale` avec une réponse 503 quand le dernier rapport a plus d’une heure. Il ne change pas quand les réceptions s’arrêtent ;
- `reception` vaut `ok`, ou `stale` après deux heures sans réception ; `reception_age_seconds` donne l’âge de la dernière. La surveillance (Zabbix) doit donc suivre `reception` aussi ;
- `hidden_nodes` vaut `failed` quand les fichiers publiés peuvent encore nommer un nœud masqué.

`/admin` affiche en plus l’âge de la liste des observateurs (`observers_age_seconds`), mise à jour à chaque relevé de paquets, toutes les 5 minutes.

## Vie privée et mentions légales

La page `https://bemeshlink.app/privacy` (`privacy.nl.html`, `privacy.en.html`) est l’adresse de politique de confidentialité donnée par l’application Android et sa fiche Google Play. Elle est réécrite à chaque analyse nationale et au redémarrage de l’origine.

Ce que seul le propriétaire sait se remplit une fois dans la clé `legal` de `config.json`. Tant qu’une valeur manque, la page affiche un repère jaune « à compléter » au lieu d’inventer.

| Clé de `legal` | Contenu |
|---|---|
| `controller` | Responsable du traitement |
| `email` | `support@bemeshlink.app` |
| `address` | Adresse postale |
| `company_number` | Numéro d’entreprise BCE/KBO, qui sert aussi de numéro de TVA, s’il existe ; rien ne s’affiche s’il est vide |
| `log_retention` | Durée de conservation du journal de l’hôte, par exemple `"30 jours"` |
| `transfers` | Garanties des transferts hors de l’UE : Cloudflare, Hugging Face, GitHub |

`log_retention` et `transfers` acceptent aussi un objet par langue `{"fr": …, "nl": …, "en": …}`.

### Durées de conservation

La page lit les durées dans la même configuration. `null` veut dire que rien n’est effacé, et la page le dit.

| Clé de `config.json` | Ce qu’elle efface | Sans réglage |
|---|---|---|
| `retention_days` | Les réceptions ; les annonces gardent le maximum de cette valeur et de `Store.ADVERT_KEEP_DAYS` (60 jours) | 7 jours ; la production a mis `null` |
| `ciphertext_days` | Le contenu chiffré des paquets | `null` |
| `wardrive.retention_days` | Les envois de wardriving | `null` |
| `feedback.client_days`, `feedback.vote_days` | Les empreintes d’adresses du tableau d’idées | `null` |
| `compute.retention_days` | Les calculateurs inactifs | `null`, 30 jours au moins |
| `private_observers.retention_days` | Les observations privées | `null` |

`ciphertext_days` (30 par exemple) vide chaque heure le contenu chiffré des paquets plus anciens et la clé des radios qui se sont connectées à un nœud ; l’analyse n’en lit que l’empreinte, la longueur, l’itinéraire et le chemin, qui restent. Le premier passage avance de dix jours d’historique au plus par heure. PostgreSQL ne rend la place au disque qu’après un `VACUUM (FULL, ANALYZE) packets`, à lancer origine arrêtée. Les sauvegardes gardent l’ancien contenu jusqu’à leur propre expiration.

Point encore ouvert : l’application Android demande `/api/v1/nodes/<clé>` pour nommer un répéteur suivi dans une notification (la page le dit aussi) ; `alerts.json.names` porte désormais ces noms, il lui reste à les lire.

### Masquer, exporter ou effacer un nœud

La table `mesh.blocked` tient la liste des clés masquées. Un nœud masqué n'est plus collecté, et il ne sort plus ni dans le rapport, ni dans l'API, le MCP ou le flux en direct. Trois chemins y mènent :

- la page publique `/noeud` (`/mijn-node`, `/node`) : le propriétaire de la radio prouve sa clé par une annonce signée qui porte un code à usage unique ;
- la section « Nœuds masqués et demandes » de `/admin` ;
- la commande `node`, sur le serveur, à blanc tant que `--yes` manque :

```bash
docker exec brumesh-origin python -m meshinsight --config /etc/brumesh/config.json --db /srv/brumesh/data/mesh.db \
    node erase <clé publique> --state-db /srv/brumesh/regions/be/data/state.db --yes
```

Les chemins complets comptent : ce sont eux qui désignent les schémas PostgreSQL. `node list` montre la liste et les demandes, `node block`, `unblock` et `export` font le reste. N'envoyez un export qu'à quelqu'un qui a prouvé que la clé est la sienne. Pour un répéteur [décrit par son propriétaire](#page--mon-répéteur-), `node export` donne aussi la date de la preuve et la description, et `node erase` les efface.

Pour retirer un message de la page Canaux (`"channels": {"enabled": true}`), prenez la référence qu'elle affiche :

```bash
docker exec brumesh-origin python -m meshinsight --config /etc/brumesh/config.json --db /srv/brumesh/data/mesh.db channel withdraw <référence>
```

Un nom ajouté à `channels.hidden_names` demande un redémarrage de l'origine.

La clé `privacy` de `config.json` règle le tout : `self_service` (vrai par défaut ; faux retire la page, et le contrôle de `/noeud` dans `smoke.py` échoue alors), `erase_delay_days` (7) et `erase_queue` (**faux par défaut**). Tant que `erase_queue` est faux, une demande d'effacement masque le nœud tout de suite mais ne supprime rien : lancez vous-même `node erase … --yes` dans le mois que la page annonce. À `true`, chaque calcul national exécute les effacements dont le délai est passé.

#### Après la restauration d’une sauvegarde

La base restaurée ignore les masquages plus récents qu’elle. Remettez-les **avant de redémarrer l’origine**, à partir de la liste que `backup.sh` écrit à côté de chaque dump (`postgres/blocked-nodes-AAAAMMJJ-HHMM.txt` dans le bucket de sauvegarde ; prenez la plus récente). Copiez-la d’abord sur le VPS, dans `~/.local/share/brumesh-home`, sous le nom `blocked-nodes.txt` : sans ce fichier, la commande affiche une erreur de `sed` et ne masque rien. Puis, sur le VPS :

```bash
cd ~/.local/share/brumesh-home
export PGDATABASE="$(sed -n 's/^MESHINSIGHT_POSTGRES_DSN=//p' runtime.env)"
sed "s/.*/INSERT INTO mesh.blocked SELECT '&', extract(epoch from now()), 'owner', (SELECT adv_type FROM mesh.nodes WHERE pubkey='&') ON CONFLICT DO NOTHING;/" \
    blocked-nodes.txt | docker run -i --rm --network host -e PGDATABASE -v "$PWD/pg-ca.crt:/etc/brumesh/pg-ca.crt:ro" \
    postgres:17 sh -c 'psql "$PGDATABASE" -v ON_ERROR_STOP=1'
```

Redémarrez l’origine, puis effacez ce qui est revenu :

```bash
docker exec -i brumesh-origin python -m meshinsight --config /etc/brumesh/config.json --db /srv/brumesh/data/mesh.db \
    node erase --from /dev/stdin --state-db /srv/brumesh/regions/be/data/state.db --yes < blocked-nodes.txt
```

Cette commande efface aussi les nœuds simplement masqués : retirez du fichier ceux dont l’historique doit rester.

## Fond de carte et cartes hors ligne du T-Deck

### Construire le fond de carte

```sh
scripts/build_basemap.sh ~/.local/share/brumesh-home/basemap
```

Il faut la CLI `pmtiles` et `curl` ; le résultat pèse 675 Mo (décembre 2026). `start.sh` monte ce répertoire en lecture seule sur `/srv/basemap`, que Caddy sert sous `/tiles/`. Il survit donc aux déploiements, contrairement au site qui vit dans un `tmpfs`. Recréez le conteneur avec `start.sh` après la première construction pour créer le montage. Sans ce répertoire, la carte affiche les tuiles OpenStreetMap.

### Construire les cartes hors ligne du T-Deck

Elles se construisent à partir du fond de carte, avec podman ou docker et `python3` :

```sh
scripts/build_device_tiles.sh ~/.local/share/brumesh-home/basemap
```

Le script lance tileserver-gl dans un conteneur, dessine les tuiles en style Chirp sombre et écrit des paquets de 4 × 4 tuiles QOI dans `basemap/device/`, avec `manifest.json` et une archive `.tar` par région (`scripts/device_tiles/regions.json`). Caddy les sert donc déjà sous `/tiles/device/`, sans nouvelle route. Une construction interrompue reprend où elle s’était arrêtée ; comptez 1 à 1,5 Go et une à deux heures sur 8 cœurs pour les quatre régions.

## Firmware du T-Deck

Les T-Deck BeMeshLink cherchent leurs mises à jour sur `https://bemeshlink.app/firmware/tdeck-plus/<canal>/manifest.json` (canaux `stable` et `beta`). Caddy sert ce chemin depuis `/srv/firmware` (`mesh.caddy`), que `start.sh` monte en lecture seule depuis `~/.local/share/brumesh-home/firmware`. Comme le fond de carte, ce dossier vit hors du site et survit aux déploiements. Sans lui, `/firmware/` répond 404 et les appareils affichent « Aucune version publiée ».

- Créez le dossier une fois (`mkdir -p ~/.local/share/brumesh-home/firmware`), puis recréez le conteneur avec `start.sh` : un `docker restart` n'ajoute pas le montage.
- Publier une version : `tools/release/release.py` (dépôt `bemeshlink-tdeck`, voir `docs/RELEASES.md`) écrit `dist/firmware/tdeck-plus/<canal>/` avec l'image `bemeshlink-tdeck-plus-<version>.bin` et `manifest.json`. Copiez l'arborescence telle quelle, l'image avant le manifeste : `rsync -av dist/firmware/ ops@<serveur>:~/.local/share/brumesh-home/firmware/`. Aucun redémarrage n'est nécessaire.
- Les images ne changent jamais (un nom par version, mises en cache un an) ; le manifeste est servi en `no-cache` pour que les appareils voient tout de suite une nouvelle version.
- Retirer une version : remettez le manifeste précédent. Les appareils qui l'ont déjà installée la gardent (jamais de retour en arrière), les autres ne la voient plus.
- Le serveur n'est pas une garantie d'intégrité : chaque appareil vérifie la signature Ed25519 du manifeste avec la clé publique compilée dans son firmware, puis le SHA-256 de l'image. Un manifeste ou une image modifiés sur le serveur sont refusés. La clé privée reste sur la machine qui signe les versions, jamais sur ce serveur.
- L'installateur web `https://bemeshlink.app/flash.html` (`flash.nl.html` en néerlandais, `flash.en.html` en anglais) écrit sur un T-Deck branché en USB l'image d'usine du canal `stable` (champ `factory` du manifeste, `bemeshlink-tdeck-plus-<version>-factory.bin`, écrite par `release.py`) avec esptool-js (Web Serial : Chrome, Edge ou Opera sur ordinateur). Sans ce champ, la page affiche la version mais n'installe rien.
- Gardez les anciennes images quelques semaines : un appareil qui a commencé un téléchargement doit pouvoir le terminer.

## Publier le broker MQTT via Cloudflare Tunnel

1. Dans le tunnel de la production (`bemeshlink-vps`), ajoutez une **application publiée** `mqtt.bemeshlink.app` dans la zone `bemeshlink.app`, avec le chemin `^/mqtt$` et l’origine HTTP `http://127.0.0.1:8780`. L’en-tête HTTP Host peut être fixé à `bemeshlink.app` pour utiliser le point d’entrée MQTT de l’origine existante. La route crée l’alias DNS vers le tunnel. [Documentation Cloudflare](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/routing-to-tunnel/)
2. Les clients utilisent MQTT sur WebSocket TLS, avec l’URL `wss://mqtt.bemeshlink.app/mqtt` (port 443). Caddy transmet ce chemin à Mosquitto sur `127.0.0.1:9001`. Les clients authentifiés déjà configurés sur `wss://bemeshlink.app/mqtt` peuvent continuer à l’utiliser.
3. Dans les fichiers Mosquitto montés depuis `$BRUMESH_HOME_CONFIG/broker`, créez un compte de lecture pour le collecteur avec l’ACL `topic read meshcore/+/+/packets`. Donnez à chaque observateur public l’autorisation d’écrire sous son propre sujet `meshcore/<IATA>/<clé publique>/packets`. Le collecteur de paquets publics ne doit recevoir aucune autorisation de lecture sur `brumesh/private/#`.
4. Renseignez `MESHINSIGHT_MQTT_USER` et `MESHINSIGHT_MQTT_PASSWORD` dans le fichier privé `runtime.env`, puis recréez le conteneur avec `start.sh`. Le journal en direct affiche les réceptions CoreScope ainsi qu’un jour de réceptions MQTT. Les analyses s’appuient sur le flux CoreScope, sauf si notre broker est activé comme source : dans `config.json`, passez à `true` le champ `enabled` de l’entrée `mqtt` `127.0.0.1:1883` de `config.example.json`. Les réceptions MQTT entrent alors dans la base avec celles de CoreScope, sans double compte, et le journal séparé ne démarre plus.
5. Contrôlez l’abonnement et la première réception depuis l’onglet **Paquets**. Une réception MQTT affiche la source **MQTT**. L’adresse `https://mqtt.bemeshlink.app/` répond 404 et `/mqtt` attend une mise à niveau WebSocket.

## Être trouvé par les agents (DNS)

Le site publie seul ses catalogues pour agents ([docs/api.md](../../docs/api.md#être-trouvé-par-les-agents-ia)). DNS-AID, un brouillon de l’IETF, y ajoute une annonce dans le DNS. Dans la zone `bemeshlink.app` (Cloudflare → DNS → Enregistrements), créez ces cinq enregistrements, TTL 1 heure, une fois que `https://bemeshlink.app/.well-known/ai-catalog.json` répond :

| Type | Nom | Priorité | Cible | Valeur |
|---|---|---|---|---|
| SVCB | `@` | 1 | `.` | `alpn="h2,h3" proto=mcp path=/api/v1/mcp` |
| TXT | `@` | | | `"txtvers=1" "proto=mcp" "path=/api/v1/mcp"` |
| SVCB | `_mcp._agents` | 0 | `bemeshlink.app` | (vide) |
| SVCB | `_index._agents` | 1 | `bemeshlink.app` | `alpn="h2,h3" well-known=ai-catalog.json` |
| TXT | `_index._agents` | | | `"txtvers=1" "well-known=ai-catalog.json"` |

- `proto`, `path` et `well-known` n’ont pas encore de numéro à l’IANA. Si Cloudflare refuse ces noms, ne gardez que `alpn="h2,h3"` : les enregistrements TXT disent le reste. N’inventez pas de `keyNNNNN`, personne ne saurait le lire.
- Le TXT de `@` est un enregistrement de plus : ne touchez pas à celui du SPF, le courrier en dépend.
- Il n’y a pas d’agent A2A, donc pas de `_a2a._agents`. DNSSEC est déjà actif sur la zone.

Vérifiez ce qui est vraiment servi, surtout le premier, car `bemeshlink.app` passe par le proxy de Cloudflare :

```sh
for name in bemeshlink.app _mcp._agents.bemeshlink.app _index._agents.bemeshlink.app; do
  curl -s -H 'accept: application/dns-json' "https://cloudflare-dns.com/dns-query?name=$name&type=SVCB"; echo
done
```

## Ciel de la carte en 3D

Ajoutez `"sky": { "enabled": true }` à `config.json`, puis redémarrez l'origine : elle ouvre `/api/v1/sky` et l'annonce à la carte. L'origine doit pouvoir joindre `api.open-meteo.com` et `api.adsb.lol` en HTTPS ; aucune clé n'est nécessaire. Les deux quotas comptent par adresse IP : 10 000 appels par jour pour Open-Meteo, partagés avec la prévision tropo (le ciel en prend 6 552 au plus : 3 744 pour le pays, 2 808 pour les endroits regardés de près), et 500 requêtes par jour pour adsb.lol, que l'origine étale d'elle-même jusqu'à la remise à zéro. Une panne d'un service laisse une ligne `[sky]` dans le journal, et la carte garde la dernière réponse tant qu'elle est récente.

Pour l'éteindre, remettez `false` et redémarrez l'origine.

## Page « Idées et bugs »

Désactivée par défaut. Ajoutez `BEMESH_FEEDBACK=1` à `runtime.env`, puis recréez le conteneur avec `start.sh`. L’API sert `/idees`, `/ideeen` et `/ideas`, le menu du tableau de bord y renvoie au rendu suivant, et le schéma PostgreSQL `feedback` est créé au démarrage (il entre dans le `pg_dump` nocturne).

Le jeton du propriétaire est `BEMESH_FEEDBACK_ADMIN_TOKEN` (24 caractères au moins) ; à défaut, c’est `BEMESH_COMPUTE_ADMIN_SECRET`, le mot de passe de `/admin`. Sur la page, « Accès propriétaire » en bas de la liste demande ce jeton et ouvre la réponse officielle, le changement d’étape, le masquage et la suppression définitive.

Pour retirer la page, remettez l’option à `0` : les tables restent en place.

## Page « Partager une image »

Désactivée par défaut. Elle demande un bucket à elle seule, privé, et un jeton limité à ce bucket.

1. Bucket R2 `bemeshlink-images`, juridiction UE, sans domaine public ni adresse `r2.dev`. Une règle de cycle de vie y efface tout objet de plus de 31 jours : c’est un filet, l’origine efface à l’heure dite.
2. Dans Cloudflare, R2 → « Manage API tokens », créez un jeton « Object Read & Write » limité à ce bucket. Il donne la clé et le secret S3.
3. Ajoutez à `runtime.env` :

   ```sh
   BEMESH_IMAGES=1
   BEMESH_IMAGES_S3_ENDPOINT=https://<compte>.eu.r2.cloudflarestorage.com
   BEMESH_IMAGES_S3_BUCKET=bemeshlink-images
   BEMESH_IMAGES_S3_KEY=<clé>
   BEMESH_IMAGES_S3_SECRET=<secret>
   ```

4. Recréez le conteneur avec `start.sh` : un `docker restart` ne relit pas `runtime.env`. L’API sert `/partage`, `/delen`, `/share` et les liens `/i/…`, le schéma PostgreSQL `images` est créé, et le menu et la page vie privée suivent au rendu suivant. Le DNS et le tunnel ne changent pas.

Le jeton du propriétaire est celui du tableau d’idées. Un signalement masque l’image et ouvre une demande dans `/admin` avec son lien ; sur la page de l’image, « Accès propriétaire » permet de la voir, de la remettre ou de l’effacer. Dans un navigateur qui garde ce jeton, le bouton « Supprimer l’image maintenant » apparaît sur toutes les images. Tous les signalements arrivent dans une seule demande ouverte.

Limites : 15 Mo par image, 6 envois par minute et 40 images à la fois par réseau, 5 Go en tout (`meshinsight/images.py`). N’ajoutez pas ce bucket à `backup.sh` : une copie survivrait à l’image.

Pour retirer la page, remettez l’option à `0` ; les images présentes ne sont alors plus effacées à l’heure dite, seulement par la règle des 31 jours : videz le bucket.

## Page « Mon répéteur »

Désactivée par défaut. Le propriétaire d’un répéteur le prouve par une annonce signée, comme sur `/noeud`, puis le décrit. Il n’y a ni bucket ni secret à créer.

1. Ajoutez `"repeaters": { "enabled": true }` à `config.json`. `privacy.self_service` doit rester vrai : la preuve passe par lui. La clé de l’éditeur est celle du tableau d’idées (`BEMESH_FEEDBACK_ADMIN_TOKEN` ou, à défaut, `BEMESH_COMPUTE_ADMIN_SECRET`, 24 caractères au moins).
2. Redémarrez l’origine. L’API sert `/mon-repeteur`, `/mijn-repeater` et `/my-repeater`, le menu, les fiches, la page vie privée et le plan du site suivent, et le schéma PostgreSQL `repeaters` est créé (il entre dans la sauvegarde nocturne). S’il manque quelque chose, le journal dit « Repeater descriptions disabled » et le reste du site démarre.

La table `mesh.owners` garde la clé, l’empreinte du jeton et la date de la dernière preuve ; `repeaters.sheets` garde les descriptions. La table des propriétaires commande : sans elle, ou si le nœud est masqué, une description n’est plus montrée et l’origine l’efface dans la minute.

Un signalement masque la description et ouvre une demande dans `/admin`, avec son texte et la commande qui la remet :

```bash
curl -X POST -H 'Authorization: Bearer <clé de l’éditeur>' 'https://bemeshlink.app/api/v1/repeaters/<clé publique>/restore?updated=<date>'
```

La date est celle du texte que vous avez lu. Si le propriétaire l’a modifié depuis, ou sans date, la commande ne remet rien : elle répond 409 avec le texte actuel (`rows`) et sa date (`updated`). Lisez-le, puis relancez-la avec cette date. Le signalement et la description sont cités derrière « > » : la seule commande à copier est celle du début.

Une description remise ne peut plus être masquée par un signalement, jusqu’à sa prochaine modification. Sans réponse de votre part, elle reste masquée. Son propriétaire peut la corriger, mais elle ne revient pas pour autant ; il ne la publie à nouveau qu’en abandonnant le répéteur puis en le prouvant encore. Rien ne l’en empêche pour de bon : même masqué par vous (`node block`), un nœud se remontre par une annonce signée sur `/noeud`. Pour effacer une description sans toucher au nœud : `UPDATE repeaters.sheets SET sheet = '{}' WHERE pubkey = '<clé publique>'`. Ne supprimez pas la ligne : elle garde aussi le signalement, et un modèle 3D masqué reviendrait sur la carte.

Pour retirer la page, remettez `false` et redémarrez l’origine. Plus rien ne s’affiche, mais les descriptions et les preuves restent en base et ne sont plus effacées quand un nœud est masqué : pour tout effacer, `DROP SCHEMA repeaters CASCADE` et `DELETE FROM mesh.owners`.

### Scans 3D

Désactivés par défaut, en plus de la page. Le propriétaire photographie son répéteur, et son modèle 3D remplace l’équipement commun sur la carte. Personne n’a rien à valider : un modèle qui ne ressemble pas aux photos n’est pas publié, et un signalement masque un modèle comme il masque une description. Il faut un bucket à eux seuls, privé, et un jeton limité à ce bucket.

1. Installez d’abord le nouveau `deploy/vps/backup.sh` en `/usr/local/bin/bemeshlink-backup` : l’ancien copierait ce que les bénévoles reçoivent.
2. Bucket R2 `bemeshlink-repeaters`, juridiction UE, sans domaine public ni adresse `r2.dev`. Une règle de cycle de vie efface les objets de plus de 10 jours **dont le nom commence par `capture/`** : c’est un filet pour les photos. Sans ce préfixe, elle effacerait aussi les modèles publiés (`models/`).
3. Un jeton « Object Read & Write » limité à ce bucket, puis dans `runtime.env` :

   ```sh
   BEMESH_SCAN_S3_ENDPOINT=https://<compte>.eu.r2.cloudflarestorage.com
   BEMESH_SCAN_S3_BUCKET=bemeshlink-repeaters
   BEMESH_SCAN_S3_KEY=<clé>
   BEMESH_SCAN_S3_SECRET=<secret>
   ```

4. `"repeaters": { "enabled": true, "scans": true }` dans `config.json`, puis recréez le conteneur avec `start.sh` ou `deploy.yml` : un simple `docker restart` ne relit pas `runtime.env`. L’image contient déjà les paquets et le réseau qui découpe le répéteur (`MESHINSIGHT_SCAN_NETWORK`). S’il manque quelque chose, toute la page « Mon répéteur » reste éteinte, avec la raison dans le journal.

La tâche `scans` passe chaque minute : elle reprend ce que les workers ont rendu, puis prépare un seul scan. Sur le VPS de production, 64 photos demandent 18 minutes et 3,9 Go de mémoire (environ 5 minutes sur le serveur maison équipé, voir plus bas). La tâche ne prend que le processeur que le site laisse libre et, si la mémoire manque, c’est elle que le noyau arrête, pas le site. Un scan interrompu par un déploiement repart sans que cela compte comme un essai.

Une machine à vous, plus rapide, peut préparer les photos à sa place : c’est un worker de confiance installé avec `BEMESH_WORKER_PHOTOS=1` ([mode d’emploi](../compute/README.md#préparer-les-photos-des-scans)). S’il est éteint, occupé ou pas encore à la version du site, l’origine le fait elle-même, après une minute d’attente au plus s’il ne prend pas la tâche, vingt minutes au plus s’il la prend sans la finir.

Avec le calcul communautaire (`BEMESH_COMPUTE_ENABLED=1`), les bénévoles calculent les formes à partir de silhouettes en noir et blanc : moins d’une minute de processeur chacune, sans carte graphique, à partir de la version 2.88 du worker. L’origine vérifie la forme, la lisse et la peint, en une dizaine de secondes. Sans lui, ou si personne ne vient en deux heures, l’origine les construit elle-même.

Le message d’un signalement porte une adresse signée, `/relais/<clé>?seen=…` : vous y voyez le modèle et la description masqués, dans l’état signalé. La réponse 409 donne celle de l’état actuel (`see`). Ne la partagez pas. La commande qui remet une description remet aussi son modèle ; pour effacer un modèle, `curl -X DELETE` sur `/api/v1/repeaters/<clé publique>/model`, avec la même clé d’éditeur.

Limites : de 24 à 90 photos de 4 Mo par scan, 6 envois par jour et par répéteur, 6 Go en tout (`meshinsight/scans.py`).

N’ajoutez pas ce bucket à `backup.sh` : une copie survivrait à la photo et au modèle effacés. Un modèle perdu se refait avec de nouvelles photos.

Pour arrêter, remettez `"scans": false`, puis videz le bucket et le dossier `compute/v1/private/` du bucket de calcul : plus rien ne les efface alors. Videz aussi les tables (`TRUNCATE repeaters.scans, repeaters.parts, repeaters.models, repeaters.trash`), sinon le site annoncerait des modèles disparus une fois les scans rallumés.

## Assistant

Merle répond aux questions des visiteurs. Il est allumé par défaut et n’attend que sa clé :

1. Écrivez la clé Anthropic dans `~/.local/share/brumesh-home/anthropic.key`, puis donnez le fichier à l’UID 10001 ([Écrire une clé](#fichiers-de-configuration)). Un fichier que le conteneur ne peut pas lire laisse Merle éteint avec une ligne « cannot be read » dans le journal.
2. Recréez le conteneur avec `start.sh` ou `deploy.yml`.

Pour le refuser : `"assistant": {"enabled": false}` dans `config.json`.

La recherche dans la documentation charge un modèle dans le processus de l’API : comptez environ 720 Mo de mémoire en plus (853 Mo au lieu de 129 pour ce processus, 4,1 Go au lieu de 3,2 en pointe pour le conteneur pendant un calcul national). Coûts, limites et arrêt : [docs/assistant.md](../../docs/assistant.md).

## Demandes des visiteurs

Rien à régler : là où `/admin` est configuré, les visiteurs peuvent écrire au support, et ce qui est pour vous attend dans `/admin`. Les demandes sont dans le schéma `support` de PostgreSQL, sauvegardé avec le reste. Fonctionnement et arrêt : [docs/support.md](../../docs/support.md).

### L’équipe IA et la boîte mail

Avec la clé de Merle, cinq agents IA répondent seuls aux demandes, sans relecture humaine, et la page `/support` les montre au travail. Le lanceur les met toujours en service, sauf en répétition. **Dès la première version qui les contient, ils répondent aux demandes du site.** Pour ne pas les allumer, écrivez `"team": {"enabled": false}` dans `config.json` avant de déployer. Ils ne lisent et n’écrivent des e-mails qu’avec une adresse et un mot de passe.

Première mise en service de la boîte mail, dans cet ordre :

1. Le mot de passe de la boîte, dans un fichier à lui seul. Avec Gmail, c’est un [mot de passe d’application](#la-boîte-chez-google-workspace), sans ses espaces. Ces lignes ne le laissent ni à l’écran, ni dans l’historique du shell :

   ```bash
   cd ~/.local/share/brumesh-home
   (umask 077; read -rsp 'Mot de passe de la boîte mail : ' MAIL; printf '%s' "$MAIL" > mail.key)
   ```

   Donnez ensuite le fichier au conteneur : [la commande du VPS](../vps/README.md#mot-de-passe-de-la-boîte-mail), ou `sudo chown 10001 mail.key && sudo chmod 400 mail.key` là où vous avez `sudo`.
2. L’adresse, dans `config.json`. Les limites de dépense se changent au même endroit :

   ```json
   "team": { "enabled": true, "web": true, "daily_usd": 5.0, "monthly_usd": 30.0, "mail": { "address": "support@bemeshlink.app", "imap": "imap.gmail.com", "smtp": "smtp.gmail.com", "folder": "Support" } }
   ```

   Sans `imap` ni `smtp`, la boîte est chez Hostinger. Les deux vont ensemble, et seuls Hostinger et Gmail sont reconnus : ailleurs, le code ne sait pas qui a vérifié l’expéditeur, et laisse toutes les lettres.

   `"web": false` empêche les agents de chercher sur internet ([docs/support.md](../../docs/support.md#doù-viennent-les-réponses)).
3. Déployez, ou recréez le conteneur avec `start.sh` : un `docker restart` n’ajoute pas le montage de `mail.key`.
4. Dans `/admin`, « Demandes des visiteurs », ouvrez la ligne sous l’interrupteur de l’équipe : la boîte doit être « Relevée il y a … ». Écrivez-lui ensuite depuis une autre adresse.

Les messages déjà dans la boîte à la première mise en service ne sont jamais lus. Ensuite, l’équipe ne prend que ce qu’une personne lui adresse et le range dans le dossier `Support`. Le reste, dont les lettres juridiques, attend non lu dans la boîte de réception ; `/admin` en donne le compte et la raison.

Si la boîte n’a pas été relevée pendant un temps (arrêt, panne, mot de passe refusé), l’équipe lit à son retour ce qui est arrivé entre-temps. Au-delà de trois jours, elle n’y touche pas : tout ce qui est arrivé est pour vous, et une notification vous le dit. Une pause ou un budget épuisé ne comptent pas : la boîte est toujours relevée, et les nouvelles lettres attendent l’équipe. Si vous changez d’adresse, la nouvelle boîte repart de zéro ; effacez à la main les dossiers `Support` et les copies envoyées de l’ancienne.

Deux origines sur deux bases répondraient deux fois à la même lettre : effacez `mail.key` de l’ancienne machine quand la production déménage. Avec [deux machines](../vps/README.md#deux-machines) sur la même base, les deux portent les clés, car une seule travaille à la fois. Pour changer le mot de passe, supprimez le fichier, refaites l’étape 1, puis l’étape 3.

#### La boîte chez Google Workspace

Dans la console d’administration (admin.google.com), puis dans le compte de la boîte :

1. Applications → Google Workspace → Gmail → Accès des utilisateurs finaux → « Accès POP et IMAP » : activez IMAP pour tous, avec « Autoriser n’importe quel client de messagerie ». La restriction aux clients OAuth refuserait notre serveur. Google annonce jusqu’à 24 heures d’attente, souvent bien moins.
2. Dans le compte de la boîte, activez la validation en deux étapes, puis créez un mot de passe d’application sur [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords). C’est lui qui va dans `mail.key`. Il ouvre toute la boîte : ne le mettez nulle part ailleurs. Changer le mot de passe du compte le révoque, et la boîte s’arrête alors jusqu’au suivant.
3. Dans Gmail, Paramètres → Libellés : laissez « Afficher dans IMAP » coché pour « Messages envoyés », « Corbeille » et « Tous les messages ». S’il en manque un, une lettre supprimée pourrait rester dans la boîte : l’équipe la refuse. Le libellé `Support` se crée seul. S’il existe déjà, il doit être visible lui aussi et s’écrire exactement comme `folder` dans `config.json`.
4. Dans le DNS (Cloudflare) : l’enregistrement MX `smtp.google.com`, le SPF avec `include:_spf.google.com`, et le DKIM que donne Applications → Google Workspace → Gmail → « Authentifier les e-mails ». Vérifiez dans la console que l’authentification est démarrée.

**Venir de Hostinger.** L’ordre compte, car dès que le MX change, l’ancienne boîte ne reçoit plus rien :

1. Avant le MX, déployez une image 2.93 ou plus récente. Une plus ancienne laisserait sans réponse toutes les lettres arrivées chez Google.
2. Donnez à la nouvelle boîte, en alias, chaque ancienne adresse encore publiée. Une lettre reçue par un alias est pour vous : l’équipe ne répond qu’à ce qui est écrit à l’adresse de `config.json`.
3. Remplacez `mail.key`, changez `config.json`, puis recréez le conteneur. Avec une nouvelle adresse, l’équipe commence après la dernière lettre déjà là : répondez vous-même à ce qui est arrivé avant. À la même adresse, elle relit les trois derniers jours.
4. Copiez les anciens messages, si vous y tenez, avec l’importation de données de la console (serveur `imap.hostinger.com`). L’équipe ne prend pas une vieille lettre pour une nouvelle : elle ne croit que ce que Google a reçu lui-même. Jusqu’à la fin de la copie, ne supprimez aucune demande dans `/admin` : l’importation ramènerait ses lettres, et plus rien ne les effacerait. Si une demande a disparu entre-temps, à la main ou à la fin de sa durée de conservation, cherchez ses lettres dans Gmail et supprimez-les, corbeille comprise.
5. Dans le DNS, retirez Hostinger du SPF (`include:_spf.mail.hostinger.com`) et supprimez ses clés DKIM (`hostingermail…._domainkey`) : ses serveurs, partagés avec d’autres clients, pourraient sinon écrire au nom du domaine.
6. Supprimez l’ancienne boîte dès que la copie est faite. Une demande supprimée après le changement n’y est plus effacée, alors que la page Vie privée le promet.

**L’essai**, depuis une adresse extérieure : écrivez à l’équipe, attendez l’accusé et la réponse, répondez dans le même fil, puis supprimez la demande dans `/admin`. Une heure plus tard au plus, la recherche « dans : tous, y compris spam et corbeille » de Gmail ne doit plus trouver aucune de ces lettres, ni reçues ni envoyées.

Un administrateur de Google Workspace peut encore restaurer pendant quelques semaines ce qui a été effacé d’une boîte.

**Arrêter.** Du plus rapide au plus complet :

- l’interrupteur « L’équipe IA répond aux demandes » de `/admin`. La pause agit en dix secondes au plus et survit aux redémarrages. Les demandes attendent, le téléphone est fermé, et vos propres réponses partent toujours ;
- la même pause sans `/admin` (`resume` pour reprendre ; la commande parle de l’assistant, car elle sert aussi à Merle, dont la base est `assistant.db`) :

  ```sh
  docker exec brumesh-origin python -m meshinsight assistant pause --assistant-db /srv/brumesh/data/support.db
  ```

- `"team": {"enabled": false}` dans `config.json`, puis recréez le conteneur : toutes les demandes sont pour vous, comme avant l’équipe, et la boîte mail n’est plus lue. Sans `mail.key` ou sans adresse, seule la boîte mail s’arrête.

**Quand la boîte est éteinte**, une réponse à quelqu’un qui a écrit par e-mail, la vôtre ou celle d’un agent, ne part pas : elle attend, et part quand la boîte est rallumée. D’ici là, son lien privé la montre déjà à la personne, si l’accusé est arrivé. De même, les lettres d’une demande supprimée restent dans la boîte jusqu’à son retour. Si vous l’éteignez pour de bon :

- répondez aux demandes venues par e-mail depuis votre messagerie : l’adresse est le « Contact » de la demande dans `/admin` ;
- videz vous-même le dossier `Support` et les copies envoyées des demandes supprimées ou fermées : la page Vie privée promet qu’elles partent avec la demande.

**Dans le journal** : `journalctl CONTAINER_TAG=brumesh-origin | grep 'Support'`. Aucune ligne au démarrage veut dire que tout est en service ; `Support telephone disabled: team.phone.number is empty` dit seulement que vous n’avez pas ouvert de [ligne téléphonique](#la-ligne-téléphonique).

| Ligne | Ce qu’elle veut dire |
|---|---|
| `Support team disabled: …` | L’équipe est éteinte, les demandes vous attendent dans `/admin`. La raison suit : `team.enabled`, clé de Merle, réglage inconnu, ou base de données absente au démarrage. Dans ce dernier cas, redémarrez l’origine une fois la base revenue. |
| `Support mailbox disabled: …` | L’équipe ne travaille que pour le site : adresse ou mot de passe manquant. Les réponses par e-mail attendent (« Quand la boîte est éteinte », plus haut). |
| `… mail.key exists but cannot be read` | Le fichier n’appartient pas à l’UID 10001. |
| `Support mail: imap password`, `smtp connection` | Le serveur de la boîte refuse le mot de passe (nouvel essai après une heure) ou ne répond pas (après 15 minutes au plus). Avec Gmail, `imap connection` peut aussi dire qu’un libellé est caché : [étape 3](#la-boîte-chez-google-workspace). |
| `Support mail: a letter left unread (…)` | Une lettre a fait échouer le programme. Elle reste non lue dans la boîte de réception, pour vous, et les suivantes passent. |
| `Support team: case: …` | Une erreur pendant une demande. Elle est reprise deux fois, puis elle est à vous. Le journal ne cite jamais une demande. |

À l’arrêt du conteneur, une lettre en cours d’envoi a dix secondes pour finir de partir ; les autres partent au démarrage suivant. Si elle est coupée, elle ne repart pas seule : `/admin` la range dans « Lettres à vérifier ». Une demande coupée reprend au démarrage suivant.

### La ligne téléphonique

Les agents peuvent aussi répondre au téléphone, avec un numéro d’OVH, une passerelle à nous qui décroche et ElevenLabs pour l’oreille et la voix. Le lanceur passe toujours `--support-phone`, sauf en répétition, mais la ligne reste fermée tant qu’il manque un de ces deux points :

- `"number"` dans la section `phone` de `team`, dans `config.json`. Sans lui, le site ne dit pas un mot du téléphone ;
- `phone.key`, la clé de la ligne, à côté de `mail.key` et avec le même propriétaire. `start.sh` la monte dans `/etc/brumesh/phone.key` ; `MESHINSIGHT_PHONE_KEY_FILE` donne un autre chemin quand l’API tourne sans lui.

`phone.key` suit la même règle que `mail.key`. Ce qu’il faut faire avant de l’ouvrir, dans l’ordre, la passerelle, les filtres de Cloudflare, les appels d’essai et l’arrêt d’urgence : [deploy/phone/README.md](../phone/README.md). Ce que la ligne dit et garde : [docs/support.md](../../docs/support.md#le-téléphone).

Retirez `person`, sous `phone`, avant de remettre une image d’avant la 2.105 : toute l’équipe s’éteindrait. Retirez `phone` de `config.json` avant de remettre une image d’avant la 2.104. Avant la 2.91, toute l’équipe s’éteindrait ; de la 2.91 à la 2.103, la ligne resterait fermée et la page Vie privée nommerait Telnyx.

| Ligne du journal | Ce qu’elle veut dire |
|---|---|
| `Support telephone disabled: …` | La ligne est fermée, et la raison suit. Avec `team.phone.number is empty`, rien n’est en panne : vous n’avez pas donné de numéro. L’équipe répond toujours par écrit. |
| `Support telephone: a request without the signature of the gateway was refused` | Une fois par heure au plus. Si l’appelant entend « fermé » dès le début, jamais le menu, la passerelle et le site n’ont pas le même `phone.key`, ou l’heure d’une des deux machines a plus de cinq minutes d’écart. Si les appels passent, quelqu’un essaie l’adresse de la ligne : sans la clé, il n’obtient rien. |

### Google Workspace

L’équipe peut lire vos notes et votre agenda, tenir un registre et prendre vos rendez-vous. Tout se prépare avec [deploy/google/README.md](../google/README.md). Le lanceur passe toujours `--support-google`, sauf en répétition, mais rien ne part tant que `team.google.enabled` est à `false`. Le fichier `google.key` va à côté de `mail.key`, avec le même propriétaire.

### Le bot Telegram

Un bot peut vous prévenir sur Telegram quand une demande est pour vous, et envoyer votre réponse. Ce qu’il écrit, ce qu’il tait et comment lui répondre : [docs/support.md](../../docs/support.md#telegram). Le lanceur passe toujours `--support-telegram`, sauf en répétition, mais rien ne part tant que le réglage est à `false`.

Mise en service, **une fois la version 2.92 déployée et saine** : une image plus ancienne refuse le réglage de l’étape 3, et le site ne serait plus publié si le déploiement revenait en arrière.

1. Lisez « Ce que Telegram en dit », plus bas : le compte qui crée le bot en répond. Puis, dans Telegram, ouvrez [@BotFather](https://t.me/BotFather) (le vrai porte une coche bleue). Envoyez `/newbot`, donnez un nom, puis un identifiant qui finit par `bot`. N’y mettez pas votre nom : tout le monde peut trouver un bot. Il répond avec la clé. Envoyez ensuite `/setjoingroups`, choisissez le bot, puis `Disable` : personne ne pourra l’ajouter à un groupe.
2. La clé, dans un fichier à elle seule, à côté de `mail.key`. Ces lignes ne la laissent ni à l’écran, ni dans l’historique du shell :

   ```bash
   cd ~/.local/share/brumesh-home
   rm -f telegram.key
   (umask 077; read -rsp 'Clé du bot : ' BOT; printf '%s' "$BOT" > telegram.key)
   ```

   Donnez ensuite le fichier au conteneur : [la commande du VPS](../vps/README.md#mot-de-passe-de-la-boîte-mail) avec `telegram.key`, ou `sudo chown 10001 telegram.key && sudo chmod 400 telegram.key` là où vous avez `sudo`.
3. Le réglage, dans `config.json`. La page Vie privée nomme Telegram dès l’analyse suivante :

   ```json
   "support": { "telegram": true }
   ```

4. Recréez le conteneur avec `start.sh` : un `docker restart` n’ajoute pas le montage de `telegram.key`. Attendez que la page Vie privée nomme Telegram avant de continuer.
5. Ouvrez `/admin` sur votre téléphone, là où est Telegram : dans « Demandes des visiteurs », la ligne « Telegram » est apparue. « Relier Telegram » donne un lien, valable dix minutes, une fois : ouvrez-le et touchez « Démarrer ». Le premier compte qui l’ouvre est relié ; un autre lien le remplacera. Si la ligne n’y est pas, le journal dit pourquoi.

**Protégez ce compte Telegram** par un mot de passe (validation en deux étapes) : qui le tient répond aux visiteurs à votre place, et la clé reste dans votre conversation avec @BotFather. Si le bot vous dit qu’un autre compte est relié et que ce n’est pas vous, quelqu’un est entré dans `/admin` : touchez « Délier », changez `BEMESH_COMPUTE_ADMIN_SECRET` dans `runtime.env`, puis recréez le conteneur avec `start.sh`. Ce que ce changement fait aux demandes ouvertes : [docs/support.md](../../docs/support.md#ce-qui-est-gardé). Cette personne a aussi passé la connexion Cloudflare : changez le mot de passe de ce compte, vérifiez sa double authentification et révoquez les sessions dans Zero Trust.

**Ce que Telegram en dit** : ses [règles pour les bots](https://telegram.org/tos/bot-developers), au point 5.2 (i), interdisent d’y envoyer des données personnelles de tiers sans leur accord. Le bot vous transmet le texte des visiteurs : le filtre en retire une partie, pas tout. Telegram peut estimer que c’est interdit, et fermer le bot, le compte qui l’a créé, ou les deux. Créez-le donc depuis un compte que vous pouvez perdre. Sans le bot, tout continue dans `/admin`.

**Le secrétariat** : le même bot peut répondre à vos propres questions et préparer vos lettres et vos rendez-vous. Il a son réglage, `support.secretary`, et sa mise en service : [docs/support.md](../../docs/support.md#le-secrétariat).

`telegram.key` suit la même règle que `mail.key` : Telegram ne laisse qu’un lecteur par bot. `MESHINSIGHT_TELEGRAM_KEY_FILE` donne un autre chemin quand l’API tourne sans `start.sh`.

**Changer de bot** : « Délier » d’abord, et une minute de patience, puis supprimez la conversation si vous avez le secrétariat. Avec la clé d’un autre bot, le serveur ne peut plus vider les messages du premier, et le numéro de votre compte reste dans la base. Refaites ensuite les étapes 2, 4 et 5 avec la nouvelle clé. Une clé renouvelée chez @BotFather est celle du même bot : rien à délier, les étapes 2 et 4 suffisent.

**Arrêter**, dans cet ordre :

1. « Délier » dans `/admin` : le bot ne vous écrit plus, et vide les messages qu’il vous a envoyés sur les demandes. Laissez-lui une minute. Ce qu’il a dit d’autre, comme le secrétariat, ne s’efface que s’il a moins de 48 heures : supprimez vous-même la conversation dans Telegram. C’est assez pour une pause.
2. Pour de bon : `"telegram": false`, puis recréez le conteneur. La page Vie privée n’en parle plus après l’analyse suivante. Un bot éteint ne vide plus rien : s’il reste du texte dans sa conversation, supprimez-la vous-même dans Telegram.
3. Révoquez la clé chez @BotFather (`/revoke`, ou `/deletebot`) et supprimez `telegram.key`. Si la clé a fui, commencez par là, puis refaites les étapes 2 et 4 avec la nouvelle.

Retirez `telegram` de la section `support` avant de remettre une image d’avant la 2.92 : elle refuserait ce réglage, fermerait le support et ne publierait plus le site. De même pour `secretary` avant la 2.99.

| Ligne du journal | Ce qu’elle veut dire |
|---|---|
| `Support Telegram disabled: no bot key can be read in …` | Le réglage est à `true`, mais la clé manque, n’appartient pas à l’UID 10001, ou n’est pas une clé de @BotFather. La raison suit entre parenthèses. Tout le reste du support marche. |
| `Support Telegram: read (key)` | Telegram refuse la clé : révoquée, ou d’un bot supprimé. |
| `Support Telegram: read (elsewhere)` | Une autre machine lit ce bot. Une ligne seule peut venir d’une coupure du réseau : attendez une minute et regardez `/admin`. Si la panne y reste, retirez `telegram.key` à l’autre machine. Si vous n’en avez pas d’autre, la clé a fui : révoquez-la. |
| `Support Telegram: read (network)`, `write (network)` | Telegram ne répond pas. Nouvel essai après 5 secondes, puis de moins en moins souvent, au pire toutes les 5 minutes. |
| `Support Telegram: write (blocked)` | Vous avez bloqué le bot dans Telegram. |
| `Support Telegram: write (error 400)` | Telegram refuse d’écrire dans cette conversation, par exemple parce qu’elle n’existe plus. Ouvrez-la dans Telegram, sinon déliez et reliez votre compte. |
| `Support Telegram: read (…Error)`, `write (…Error)` | Une erreur de notre côté, le plus souvent la base. Le serveur réessaie de même, et rien n’est perdu. |
| `Support secretariat disabled: it needs the team …` | `support.secretary` est à `true`, mais l'équipe ne tourne pas : pas de clé Anthropic, ou `team.enabled` à `false`. Le reste du bot marche. |
| `Support Telegram: think (…Error)`, `act (…Error)`, `secretariat (…Error)` | Une erreur dans le secrétariat, le plus souvent la base. Il réessaie seul. Les demandes sont annoncées quand même. |
| `Support Telegram: an update left aside (…)`, `the text of a message was refused`, `notice lost (…)` | Une erreur sur un seul message : votre message n’a rien fait, le bot n’a envoyé que le titre et le lien, ou un avis d’une ligne manque. Regardez dans `/admin`. |

Quand Telegram demande seulement d’aller moins vite, le bot attend le temps demandé et n’écrit rien ici.

`read` est ce que le bot reçoit de vous, `write` ce qu’il vous écrit. `/admin` montre la même panne. Le journal ne cite jamais ni la clé, ni une demande.

## Ancienne production : le serveur maison

Jusqu’au 25 décembre 2026, un serveur à la maison portait tout : la collecte, l’analyse nationale sur sa carte graphique, l’API, PostgreSQL et un stockage S3 (Garage). Cette partie décrit cet état, gardé pour un retour arrière. Elle ne s’applique pas au VPS.

- Il démarrait avec `start.sh` et sa valeur par défaut `BRUMESH_HOME_GPU=1`, donc avec NVIDIA Container Toolkit.
- Les rapports étaient dans le bucket `brumesh-arborisis-history`, sur Garage. L’origine s’y rechargeait à chaque démarrage, et y publiait chaque calcul national réussi.

### Stockage

`deploy/home/storage/compose.yml` démarre PostgreSQL 17 et Garage, un stockage compatible S3, sous `~/.local/share/bemeshlink-storage` avec `pg.env`, `garage.toml` (modèle `garage.toml.example`) et une clé Garage par usage (`key-*.txt`, mode 0600). Les données sont sur `/srv/bemeshlink`, un miroir RAID 1 de deux SSD (`/dev/md/bemeshlink`, `LABEL=bemeshlink`). Les deux services n’écoutent que sur `127.0.0.1`.

- `runtime.env` : `MESHINSIGHT_POSTGRES_DSN=postgresql://brumesh_runtime:…@127.0.0.1:5432/brumesh?sslmode=disable` et `SPACES_ENDPOINT=http://127.0.0.1:3900`. Le rôle `brumesh_runtime` possède toutes les tables : il n’existe plus de compte d’administration séparé pour les migrations.
- Le tunnel publiait Garage sur `https://s3.bemeshlink.app` (route `http://127.0.0.1:3900`, `disableChunkedEncoding`). **Ce nom est fermé depuis le 30 décembre 2026** : un retour arrière demande de recréer l’enregistrement DNS (CNAME vers le tunnel, derrière le proxy), la route, la règle décrite ci-dessous, et d’[écarter ce nom du pare-feu](../vps/README.md#adresses-écartées-du-pare-feu). Les workers y lisaient et y écrivaient les tuiles par URL présignées. Une règle de configuration Cloudflare désactivait le contrôle d’intégrité du navigateur sur ce nom, car les clients S3 n’envoient pas d’agent utilisateur de navigateur. Le compute utilisait `BEMESH_COMPUTE_S3_ENDPOINT=https://s3.bemeshlink.app`, `BEMESH_COMPUTE_S3_REGION=us-east-1` et `BEMESH_COMPUTE_S3_ADDRESSING=path`.
- `backup.sh`, installé en `/usr/local/sbin/bemeshlink-backup` avec `bemeshlink-backup.timer` (03:30), écrit un `pg_dump` vérifié et un miroir fichier des deux buckets sur `/srv/backup` (disque dédié, 14 jours), puis les copie sur le partage NFS `BeMeshLink` du NAS monté sur `/srv/nas` (60 jours). `last-success` contient l’heure de la dernière sauvegarde réussie, suivie par Zabbix.
- Restaurer : `pg_restore -U postgres -d brumesh --clean --if-exists --no-owner --role=brumesh_runtime /srv/backup/postgres/brumesh-AAAAMMJJ.dump`, puis `rclone sync` du dossier de bucket vers Garage. Remettez ensuite la liste des nœuds masqués, avant de redémarrer l’origine, depuis le dossier du stockage :

  ```bash
  sed "s/.*/INSERT INTO mesh.blocked SELECT '&', extract(epoch from now()), 'owner', (SELECT adv_type FROM mesh.nodes WHERE pubkey='&') ON CONFLICT DO NOTHING;/" \
      /srv/backup/postgres/blocked-nodes.txt | docker compose exec -T postgres psql -U postgres -d brumesh
  ```

  Puis effacez ce qui est revenu, comme [plus haut](#après-la-restauration-dune-sauvegarde).
