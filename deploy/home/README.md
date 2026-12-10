# BeMeshLink sur le serveur maison

Le serveur maison exécute la collecte, l’analyse nationale, l’API et les traitements de scan. Le connecteur Cloudflare Tunnel rejoint Caddy sur `127.0.0.1:8780`. Le seul site public est `https://bemeshlink.app`. La carte nationale, les API, le visualiseur de scan et le chemin WebSocket `/mqtt` partagent ce domaine.

PostgreSQL géré chez DigitalOcean conserve les paquets, les historiques régionaux, les sessions de wardriving, les abonnements Web Push, les observations privées et les métadonnées de scan. Les rapports publiés et les données de démarrage sont dans le Space privé sous `home/`. Les photos et les reconstructions utilisent le Space du pilote. Le conteneur utilise des `tmpfs` pour les fichiers de travail et récupère les rapports depuis Spaces au redémarrage. Le répertoire de configuration de l’hôte contient le code de lancement et les identifiants des services.

## Construire et démarrer

Construisez l’image de la version à déployer sur le serveur maison.

```sh
docker build --target home -t bemeshlink-home:2.39.0 -f deploy/doks/Dockerfile .
BRUMESH_MODAL_APP=bemeshlink-analysis-2-37-0 modal deploy deploy/digitalocean/modal_learned.py
BRUMESH_SCAN_APP=bemeshlink-scan-2-37-0 modal deploy deploy/digitalocean/modal_scan.py
```

Le lanceur lit `runtime.env`, `config.json`, `pg-ca.crt`, `broker/{acl,passwd}` et `vapid/vapid.pem` sous `~/.local/share/brumesh-home`. `runtime.env` contient les variables existantes d’API, de scan, de Mosquitto, de Spaces et de Modal, ainsi que `MESHINSIGHT_POSTGRES_DSN`. Configurez `sslmode=verify-full` et `sslrootcert=/etc/brumesh/pg-ca.crt` dans cette chaîne. Ouvrez le pare-feu de la base à l’IPv4 publique de l’origine. Les fichiers montés dans le conteneur doivent pouvoir être lus par son UID 10001, dans un répertoire privé de l’hôte.

Le calcul national utilise les processeurs logiques de l’hôte et le GPU NVIDIA via NVIDIA Container Toolkit. `BRUMESH_HOME_WORKERS` fixe le nombre de processus et de fils de calcul radio. `BRUMESH_HOME_GPU=0` permet le démarrage sur un hôte sans GPU. Modal calcule le planificateur pendant les diagnostics d’observateurs. Le planificateur repart sur le serveur en cas d’échec de Modal. `BRUMESH_HOME_PLANNER_REMOTE=` force le calcul local. `meta.compute.planner` indique le moteur distant et `meta.timings.report_observers` indique la durée des diagnostics exécutés en parallèle.

Démarrez `sh deploy/home/start.sh rehearsal` pour vérifier l’origine avec la base de répétition et sans lancer les tâches périodiques. Arrêtez cette instance avant de configurer la base de production et de lancer `sh deploy/home/start.sh`. Le connecteur `cloudflared` utilise le réseau hôte et son jeton de connecteur. Les routes Cloudflare servent uniquement `bemeshlink.app` sur `http://127.0.0.1:8780`.

## Importer puis basculer

1. Mettez PostgreSQL et le Space en place. Depuis DigitalOcean, exécutez `python deploy/home/import_postgres.py /srv/brumesh` avec `MESHINSIGHT_POSTGRES_DSN` pointant sur une base de répétition vide. L’import lit une transaction SQLite par fichier, vérifie son intégrité et compare les effectifs de chaque table après `COPY`. PostgreSQL valide tous les schémas ensemble.
2. Initialisez les objets `home/assets.tar.gz` et `home/be.tar.gz` depuis l’origine DOKS avec `deploy.home.artifacts.sync(..., upload=True)` et les identifiants Spaces. Vérifiez le rapport, les API, le tunnel et une analyse nationale dans l’environnement de répétition.
3. Suspendez les CronJobs DOKS, terminez les opérations actives et arrêtez les autres processus qui écrivent avant l’import final dans la base vide de production. Vérifiez la sauvegarde et conservez le volume source le temps de valider la bascule. Redémarrez l’origine maison avec le DSN de production et pointez les enregistrements Cloudflare vers le tunnel.
4. Exécutez `python deploy/doks/smoke.py --home` depuis l’extérieur. Vérifiez aussi l’avancement des collectes et des analyses et le fonctionnement du worker. Après validation, retirez le déploiement DOKS et sa règle d’accès temporaire dans le pare-feu PostgreSQL.

Les sites se rechargent depuis Spaces à chaque démarrage. Sur l’hôte, `docker exec brumesh-origin python deploy/home/run.py national` lance un calcul national et publie le résultat dans Spaces après réussite. `curl https://bemeshlink.app/healthz` contrôle le rapport national.
