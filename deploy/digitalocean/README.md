# BruMesh Insight sur DigitalOcean

Le site public est [brumesh.arborisis.com](https://brumesh.arborisis.com). Le fichier Terraform décrit un Droplet Ubuntu 24.04 à Amsterdam avec 4 vCPU et 8 Gio de mémoire, une IP réservée, un pare-feu, un volume ext4 de 50 Gio et le Space privé versionné `brumesh-arborisis-history`. Caddy gère le certificat HTTPS. Le pare-feu ouvre HTTP et HTTPS et limite SSH au CIDR d'administration fourni à Terraform.

## Collecte et historique

| Emplacement | Contenu |
|---|---|
| `/srv/brumesh/data/mesh.db` | Base SQLite persistante, observations brutes, paquets, annonces, identités, curseurs, scores et séries horaires |
| `/srv/brumesh/site/` | Instantané HTML, rapport JSON, historique de disponibilité (`history.json`) et derniers paquets (`packets.json`) publics, calculés toutes les 15 minutes |
| `s3://brumesh-arborisis-history/imports/local-20261204/` | Base locale d'origine et manifeste SHA-256 |
| `s3://brumesh-arborisis-history/imports/github/` | Les trois caches GitHub Actions disponibles à la migration, chacun avec son propre manifeste |
| `s3://brumesh-arborisis-history/snapshots/` | Base complète toutes les six heures, rétention opérationnelle de sept jours |
| `s3://brumesh-arborisis-history/current/mesh.sqlite3.gz` | Dernière sauvegarde complète avec manifeste attaché et conservation sans expiration |
| `s3://brumesh-arborisis-history/current/regions/<code>/` | Dernière sauvegarde de l'état de chaque instance régionale : historique des scores, séries et modèles |

La migration du 4 décembre 2026 a restauré depuis Spaces une base contenant 249 827 paquets et 2 763 288 observations, du 20 novembre au 4 décembre. Le rattrapage CoreScope a ajouté 2 484 912 observations sur 44 tranches, avec 5 paquets écartés au contrôle d'intégrité et zéro transmission partielle signalée.

Le réglage de production `retention_days: null` conserve toutes les données collectées. Chaque sauvegarde inclut cet historique. Le Space expire les anciennes copies opérationnelles et conserve les imports et la sauvegarde courante. La sauvegarde hebdomadaire DigitalOcean couvre le disque système. La copie SQLite cohérente comprend les transactions validées du journal WAL et couvre les données du volume. Le Droplet reste un point de panne unique, avec une cible de perte de données maximale de six heures entre deux sauvegardes réussies.

`/healthz` répond 200 quand les réceptions ont moins d'une heure et la dernière sauvegarde moins de sept heures. Le contrôle s'exécute toutes les cinq minutes. Caddy répond 503 à cette URL quand le contrôle échoue et continue de servir l'instantané du tableau de bord.

## Exploiter le serveur

```sh
systemctl list-timers --all 'brumesh-*'
journalctl -u brumesh-collect -u brumesh-archive -u brumesh-check --since today
systemctl start brumesh-collect.service
systemctl start brumesh-archive.service
```

Une nouvelle source CoreScope se configure dans `/etc/brumesh/config.json`. Les journaux MQTT, compagnon et JSONL peuvent alimenter la même base. Le collecteur garde son curseur par source et relit une fenêtre de 20 minutes pour intégrer les observations tardives. Les fenêtres historiques avancent par tranches de six heures, avec un curseur distinct de la collecte courante. Sur la base active, lancez le rattrapage sous le compte `brumesh`, avec le groupe `caddy`, depuis `/opt/brumesh/current`.

```sh
python3 -m meshinsight --db /srv/brumesh/data/mesh.db backfill \
  --since 2026-11-20T18:09:49Z --until 2026-12-01T14:48:44Z --page-size 1500
```

La mémoire des liens du résolveur de sauts se remplit d’elle-même à chaque analyse. Après un rattrapage, ou si elle a été perdue, recomptez-la à partir des paquets stockés, jour par jour, sous le même compte :

```sh
python3 -m meshinsight --config /etc/brumesh/config.json --db /srv/brumesh/data/mesh.db memory-rebuild --days 7
```

Chaque tranche publie le nombre d'observations nouvellement insérées et les erreurs de décodage, de hachage ou d'expansion. Un retour `incomplete` signale des transmissions dont la source a fourni moins d'observations que son propre compteur. La limite d'historique accessible dépend de l'instance CoreScope et de sa rétention.

## Mettre à jour l'application

Depuis le dépôt, construisez une archive contenant `meshinsight/` ainsi que `Caddyfile`, `install.sh`, les scripts Python et les unités systemd de ce répertoire. Transférez et décompressez l'archive dans un dossier privé sur le Droplet, puis exécutez `sh deploy/digitalocean/install.sh` depuis ce dossier. Le script installe un répertoire horodaté sous `/opt/brumesh/releases` et bascule `/opt/brumesh/current` atomiquement. Il faut relancer la collecte après l'installation.

```sh
systemctl reload caddy
systemctl start brumesh-collect.service
systemctl start brumesh-check.service
```

Le script réutilise `/etc/brumesh/config.json` lors des mises à jour. Pour une première installation, ou pour changer les réglages de production, joignez un fichier local `deploy/digitalocean/config.json` à l’archive. Pour revenir à une version précédente, repointez `/opt/brumesh/current` vers son répertoire sous `releases`, puis relancez la collecte.

## Wardriving

L'API (`brumesh-api.service`) reçoit les envois MeshMapper dans `/srv/brumesh/data/wardrive.db` : `POST /api/v1/wardrive` (Custom API Endpoint de l'application) et `/wardrive-api.php/*` (API native). Tout le monde peut envoyer des données avec la clé publique d'un tableau de bord : son nom d'hôte (`brumesh`, `lggmesh`…). Tous les envois arrivent dans la même base, et les instances régionales la lisent. Des clés nominatives, moins limitées en débit, se déclarent dans `/etc/brumesh/wardrive.env`, fichier `root:root` de mode `0600`, sous la forme `MESHINSIGHT_WARDRIVE_KEYS=nom=clé,nom2=clé2`. Pour ajouter un contributeur nommé, générez une clé, ajoutez-la au fichier, puis redémarrez l'API.

```sh
python3 -c 'import secrets; print(secrets.token_urlsafe(24))'
systemctl restart brumesh-api.service
```

Sur le Droplet, `/etc/systemd/system/brumesh-api.service.d/push-python.conf` remplace la commande de `brumesh-api.service` pour utiliser l'environnement Python de Web Push. Cette surcharge doit reprendre les mêmes options que l'unité du dépôt, dont `--config /etc/brumesh/config.json` et `--wardrive-db /srv/brumesh/data/wardrive.db`.

La collecte et les instances régionales lisent `wardrive.db` à côté de `mesh.db`. Chaque instance ne compare au modèle que les pings de sa propre région. Le service de sauvegarde l'archive à part, sous `s3://brumesh-arborisis-history/current/wardrive/` et `snapshots/…/wardrive/`, avec son propre état `archived-wardrive.json` : le contrôle de santé continue de lire celui de `mesh.db`.

## Restaurer et vérifier

Sur le Droplet, sélectionnez dans le Space un préfixe contenant `manifest.json` et `mesh.sqlite3.gz`. La présence du manifeste indique la fin de l'envoi. Le script contrôle la taille, l'empreinte, l'intégrité SQLite et l'inventaire des tables avant d'écrire une nouvelle base. La commande refuse un chemin de destination occupé.

```sh
cd /opt/brumesh/current
set -a
. /etc/brumesh/spaces.env
set +a
export PYTHONPATH=$PWD
python3 deploy/digitalocean/spaces.py restore /srv/brumesh/data/mesh.restored.db \
  --prefix current
python3 -m meshinsight --db /srv/brumesh/data/mesh.restored.db status
```

Pour une bascule, arrêtez les timers et les services de collecte et de sauvegarde ainsi que les écritures MQTT ou de rattrapage. Conservez une copie cohérente de la base en place, vérifiez l'inventaire de la base restaurée, puis installez cette dernière sous `/srv/brumesh/data/mesh.db` avec le propriétaire `brumesh:caddy`. Redémarrez la collecte, la sauvegarde et le contrôle de santé. Les fichiers `-wal` et `-shm` d'une autre base doivent être déplacés avec leur base avant la bascule.

## Reprovisionner l'infrastructure

La zone `arborisis.com` est gérée par DigitalOcean. Le sous-domaine reçoit une entrée A spécifique. Les variables `admin_cidrs` et `admin_public_key` sont requises. Pour un premier démarrage avant publication, passez `-var=publish_dns=false`. Une fois le serveur prêt, faites un nouveau plan avec `publish_dns=true`.

Utilisez un jeton DigitalOcean et une clé Spaces de provisionnement via les variables d'environnement `DIGITALOCEAN_TOKEN`, `SPACES_ACCESS_KEY_ID` et `SPACES_SECRET_ACCESS_KEY`. Exécutez `terraform init`, `terraform plan`, puis appliquez le plan vérifié. Révoquez la clé de provisionnement après usage. Le service de sauvegarde utilise uniquement une clé distincte limitée à ce Space. Installez cette clé sur le Droplet dans `/etc/brumesh/spaces.env`, fichier `root:root` de mode `0600`, avec `SPACES_ENDPOINT`, `SPACES_BUCKET`, `AWS_ACCESS_KEY_ID` et `AWS_SECRET_ACCESS_KEY`. Le processus de collecte utilise un environnement séparé.

Conservez l'état Terraform dans un emplacement privé. Il contient la clé du service de sauvegarde. Les accès de cette installation sont dans `data/bootstrap/` et l'état se trouve dans ce répertoire de déploiement. Ces fichiers restent exclus de Git. Conservez également une copie protégée de la clé SSH de déploiement. Si l'adresse d'administration change, mettez à jour `admin_cidrs` avec Terraform.

[Tarifs des Droplets](https://www.digitalocean.com/pricing/droplets) · [Volumes](https://docs.digitalocean.com/products/volumes/details/pricing/) · [Spaces](https://docs.digitalocean.com/products/spaces/details/pricing/) · [Sauvegardes](https://docs.digitalocean.com/products/backups/details/pricing/)

Le service `brumesh-api.service` écoute sur `127.0.0.1:8081`. Caddy publie les
routes `/api/v1/`, la documentation `/api.html` et `/api.en.html`, la
spécification `/openapi.json` et les fichiers de la PWA. Pour activer Web Push, installez
`pywebpush` dans l’interpréteur du service et configurez
`/etc/brumesh/push.env` avec les variables VAPID du README principal et
`BRUMESH_PUSH_ARGS=--push-origin https://brumesh.arborisis.com`. Le service lit
les rapports publiés et conserve les abonnements dans `/srv/brumesh/data/push.db`.

## Belgique et instances régionales

[mesh.arborisis.com](https://mesh.arborisis.com/) sert l’annuaire national en français, néerlandais et anglais. Le tableau de bord belge est à `/index.html`. La liste des domaines et des noms se trouve dans `meshinsight/belgium-regions.json`. Elle couvre Bruxelles, la Flandre, la Wallonie et les dix provinces. Elle suit les [codes ON8AR](https://on8ar.eu/regios/) et inclut le Limbourg (`be-vli`).

Les nouveaux tableaux de bord attribuent les coordonnées aux provinces à partir des [limites Statbel publiées en TopoJSON](https://github.com/bmesuere/belgium-topojson) (CC0). Les préfixes connus des noms servent pour les équipements sans coordonnées. Chaque instance analyse toutes les réceptions de la base, comme le tableau de bord de Bruxelles : seule la liste des répéteurs régionaux change. Ne garder que les observateurs locaux et les paquets d’origine locale privait les instances des relais entendus de l’autre côté de la frontière et des tentatives comptées du modèle radio. Les périmètres se recouvrent entre les provinces, les régions et le pays. Le tableau de bord historique de Bruxelles conserve son périmètre radio de 18 km.

Le collecteur ON8AR et sa sauvegarde restent communs. Chaque nouvelle instance lit la base d’observations en lecture seule et conserve son historique de scores, ses séries et ses modèles dans `/srv/brumesh/regions/<code>/data/state.db`, sur le volume. Ces historiques dérivés commencent au déploiement et ne se reconstruisent pas. La sauvegarde de six heures les copie aussi, base par base, sous `snapshots/<date>/regions/<code>/` et `current/regions/<code>/`. Pour en restaurer une, passez ce dernier préfixe à `spaces.py restore`, par exemple `--prefix current/regions/be-vbr`. Le service `brumesh-regions.service` calcule les tableaux de bord toutes les 30 minutes et garde un vCPU disponible pour la collecte sur le Droplet. Chaque instance a sa propre API et sa propre route `/healthz`, qui renvoie 503 si le rapport manque ou date de plus d’une heure.

Chaque instance garde aussi sa propre mémoire des liens du résolveur. Pour une instance jeune, ou après un changement des données analysées, recomptez-la depuis la base partagée sous le compte `brumesh`, la minuterie `brumesh-regions.timer` arrêtée :

```sh
python3 -m meshinsight --config /etc/brumesh/config.json --db /srv/brumesh/regions/be-vbr/data/state.db \
  memory-rebuild --days 7 --region-code be-vbr --observations-db /srv/brumesh/data/mesh.db
```

Après installation, rechargez Caddy et lancez la première analyse. Terraform crée les entrées A à partir de la liste des instances. Vérifiez le plan avant de l’appliquer, puis contrôlez `/healthz` et `/api/v1/meta` sur chaque domaine.

```sh
systemctl reload caddy
systemctl start --no-block brumesh-regions.service
journalctl -fu brumesh-regions.service
```
