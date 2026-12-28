# BeMeshLink sur le VPS

Depuis le 25 décembre 2026, la production tourne sur un VPS Contabo (8 cœurs, 23 Go, sans GPU). Le conteneur, `start.sh`, `run.py`, la configuration et les pages optionnelles sont ceux du [guide du serveur maison](../home/README.md), dans le même dossier `~/.local/share/brumesh-home` de l'utilisateur `ops`. Ce guide ne dit que ce qui change.

| Élément | Où |
|---|---|
| Site, API, collecte, calcul national | conteneur `brumesh-origin` sur le VPS |
| Base de données | PlanetScale PostgreSQL 17, PS-80 simple, AWS Francfort, base `bemeshlink`, facturée par Cloudflare |
| Rapports, tuiles de calcul, sauvegardes | R2, juridiction UE : `bemeshlink-history`, `bemeshlink-compute`, `bemeshlink-backup` ; `bemeshlink-images` pour les images partagées et `bemeshlink-repeaters` pour les scans 3D des répéteurs, chacun avec son propre jeton et hors des sauvegardes |
| Entrée publique | tunnel Cloudflare `bemeshlink-vps` (conteneur `bemeshlink-cloudflared`), aucun port ouvert sauf SSH |
| Calcul GPU | worker de confiance sur le serveur maison (RTX 2070 SUPER) |
| BBS | reste sur le serveur maison (radio USB), par le tunnel `brumesh-home` |

## Base de données

- Connexion directe sur le port 5432, en TLS vérifié (`sslmode=verify-full`, avec les autorités du système copiées dans `pg-ca.crt`). Le port 6432 (PgBouncer, mode transaction) ne convient pas : l'application règle `search_path` par session et crée des vues temporaires. Hyperdrive ne sert qu'aux Workers Cloudflare, pas à un programme Python.
- La base `bemeshlink` est en `C.UTF-8`, l'ordre de tri de SQLite et de l'ancienne image Alpine. La base par défaut `postgres` est en `en_US` : ne l'utilisez pas.
- Le rôle SQL `bemeshlink` possède tous les schémas et n'a accès qu'à cette base. Le nom de connexion est `bemeshlink.<branche>`. 50 connexions au plus.
- Une requête coûte environ 5 ms de réseau.
- Avec « Mon répéteur » activé, chaque affichage de la page d’un répéteur (`/relais/<clé>`) interroge la base, par quatre connexions à la fois au plus ; elle venait jusque-là de la mémoire. Après une seconde d’attente, elle s’affiche sans la description.

## Déployer

`.github/workflows/deploy.yml` s'exécute sur le runner `bemeshlink-vps`. Il construit l'image sans CuPy (`--build-arg GPU=0`) et la démarre avec `BRUMESH_HOME_GPU=0`. À la main :

```sh
docker build --build-arg GPU=0 --target home -t "bemeshlink-home:$(git rev-parse HEAD)" -f deploy/doks/Dockerfile .
docker stop -t 60 brumesh-origin; docker rm -f brumesh-origin
BRUMESH_HOME_GPU=0 BRUMESH_HOME_IMAGE="bemeshlink-home:$(git rev-parse HEAD)" sh deploy/home/start.sh
python3 deploy/doks/smoke.py --home
```

## Worker GPU à la maison

```sh
curl -fsSL https://bemeshlink.app/worker-install | BEMESH_WORKER_RESOURCE=gpu \
    BEMESH_WORKER_GPU_CPUS=10 BEMESH_WORKER_GPU_MEMORY_MB=12288 sh
```

Marquez-le ensuite « de confiance » dans `/admin`. Il prend le planificateur, l'apprentissage et la carte de couverture. L'apprentissage demande 4096 Mo, plus que la taille par défaut du worker GPU. Sans worker à jour, le VPS calcule tout lui-même, sur ses processeurs.

## Sauvegardes

`backup.sh`, installé en `/usr/local/bin/bemeshlink-backup` avec `bemeshlink-backup.timer` (03:30), écrit dans `bemeshlink-backup` :

- `postgres/brumesh-AAAAMMJJ-HHMM.dump`, un `pg_dump` relu avant l'envoi, et `postgres/blocked-nodes-….txt`. Verrou R2 de 14 jours : même la clé du serveur ne peut pas les effacer. Expiration à 60 jours ;
- `mirror/`, la copie des buckets `history` et `compute`, et `deleted/`, ce que le miroir a remplacé ou retiré (14 jours).

`~/.local/share/brumesh-home/backup.env` (mode 0600) contient la connexion `rclone` nommée `R2`. Sa clé écrit dans le bucket de sauvegarde et ne fait que lire les autres. `~/backup/last-success` contient l'heure de la dernière sauvegarde réussie. PlanetScale garde en plus ses propres sauvegardes.

Restaurer dans une base vide, origine arrêtée :

```sh
pg_restore -d "$DSN" --no-owner --no-privileges --no-comments --exit-on-error --jobs=6 brumesh-AAAAMMJJ-HHMM.dump
vacuumdb --analyze-in-stages -d "$DSN"
```

Remettez ensuite les nœuds masqués (« Masquer, exporter ou effacer un nœud » du [guide maison](../home/README.md)).

## Effacer le pilote « Scan de rue »

La 2.86 retire le code du pilote, pas ses données. À faire une seule fois, à la main, dans cet ordre, après la mise en production et son contrôle : un retour à une version antérieure a besoin de tout ce qui suit. Ne tardez pas ensuite, car la page Vie privée ne décrit déjà plus ces données.

1. Installez le nouveau `backup.sh` en `/usr/local/bin/bemeshlink-backup`. L’ancien copie encore `bemeshlink-scan` et s’arrête, chaque nuit, avant `last-success` si ce bucket manque.
2. Retirez le bloc `street_scan` de `~/.local/share/brumesh-home/config.json`, et `MESHINSIGHT_SCAN_KEY_ID`, `MESHINSIGHT_SCAN_SECRET` et `MESHINSIGHT_SCAN_ADMIN_TOKEN` de `runtime.env` (`BRUMESH_HOME_SCAN_APP` aussi, s’il est défini). Redémarrez l’origine.
3. Supprimez le schéma `scan` de la base `bemeshlink` : `DROP SCHEMA scan CASCADE`.
4. Videz et supprimez le bucket R2 `bemeshlink-scan`, puis `mirror/scan` dans `bemeshlink-backup`. Révoquez la clé R2 du pilote et retirez ce bucket de la clé de `backup.env`.
5. Arrêtez les applications Modal `bemeshlink-scan-…` (`modal app list`, puis `modal app stop`).
6. Sur le serveur maison : le bucket Garage `brumesh-arborisis-street-scan`, ses copies sous `/srv/backup` et sur le NAS, et l’image `bemeshlink-worker-recon:pilot`. Installez aussi le nouveau `deploy/home/storage/backup.sh` si l’ancien tourne encore.
7. Renvoyez `home/assets.tar.gz` (bucket `bemeshlink-history`) sans les deux modèles EgoBlur. `RETIRED`, dans `deploy/home/artifacts.py`, peut ensuite disparaître.

Les sauvegardes gardent encore ces données un moment : `deleted/<jour>/scan` 14 jours, et les dumps, verrouillés 14 jours, jusqu’à leur expiration à 60 jours.
