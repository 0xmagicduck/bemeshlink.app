# BruMesh Insight sur DigitalOcean Kubernetes

> Historique : la production n’utilise plus DOKS depuis la 2.56.1 : ce qui suit décrit l’ancien cluster `brumesh-production`. Voir [deploy/home/README.md](../home/README.md). Restent utilisés : `Dockerfile` (image de l’origine), `runtime.py`, `smoke.py`, `bootstrap/state.py`, `chart/files/mosquitto.conf` (le chart reste vérifié par la CI) et la redirection GitHub Pages (`pages/`).

Le cluster `brumesh-production` tourne dans `ams3`, avec deux à trois workers CPU de 4 vCPU et 8 Gio chacun et un plan de contrôle haute disponibilité. Le load balancer TCP préserve l’adresse du visiteur pour Caddy, qui sert les certificats et route les quatorze domaines. Le PVC `brumesh-state` utilise `do-block-storage-retain`. SQLite et son journal WAL restent sur le même volume bloc. Le StatefulSet a une seule réplique, et les CronJobs accèdent au PVC sur le même nœud. Un redéploiement ou un transfert du volume peut interrompre les requêtes. Les originaux des scans restent dans le Space privé et sont floutés sur CPU dans DOKS. Modal reçoit les copies floutées pour la photogrammétrie et les splats. L’entraînement radio garde son application Modal dédiée.

`mesh.bemeshlink.app` est l’adresse de la carte Belgique. Les douze anciens domaines régionaux y redirigent en conservant le chemin et la requête. `brumesh.bemeshlink.app` sert la même carte et garde les URL des API et des observateurs privés. Les deux adresses acceptent les inscriptions Web Push. Le même processus utilise la base et la clé VAPID existantes pour envoyer les alertes de la carte nationale. La page et l’API du pilote de scan restent accessibles sur les deux adresses. L’administration reste sur `brumesh.bemeshlink.app`.

## Coût mensuel

Le dimensionnement cible est estimé à 166 $ HT par mois. Cette estimation comprend les deux workers (96 $), le plan de contrôle HA (40 $), le load balancer réseau (15 $), le volume de 50 Gio (5 $), le registre Basic (5 $) et le forfait Spaces (5 $). Avec le snapshot du relais et l’IP réservée conservés après la migration (environ 5,23 $ HT), le total atteint environ 191 € TTC au taux BCE du 8 décembre 2026 et avec la TVA de 21 %. Les opérations variables, la fiscalité et le taux de change peuvent modifier la facture.

Le budget BruMesh vise 200 € par mois. La configuration autorise un troisième worker en cas de besoin. Un troisième worker actif tout le mois porterait l’estimation à environ 245 € TTC, snapshot et IP réservée compris. Deux workers permettent déjà de remonter le volume sur un nœud disponible. Pour fixer la capacité à deux, définissez `worker_max_count = 2`. La reconstruction Modal utilise une carte L40S à la demande et consomme les crédits de calcul du workspace. Les frais après crédits se suivent dans Usage & Billing.

[Tarifs DOKS](https://docs.digitalocean.com/products/kubernetes/details/pricing/) · [Tarifs des load balancers](https://docs.digitalocean.com/products/networking/load-balancers/details/pricing/) · [IP réservées](https://docs.digitalocean.com/products/networking/reserved-ips/details/pricing/) · [Snapshots](https://docs.digitalocean.com/products/snapshots/details/pricing/) · [Plafonds Modal](https://modal.com/docs/guide/budgets) · [Taux BCE](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/eurofxref-graph-usd.en.html)

## Provisionner

Depuis la racine du dépôt, initialisez et vérifiez le plan Terraform. Le jeton local DigitalOcean s’utilise via `DIGITALOCEAN_TOKEN` et n’est requis ni par les pods ni par GitHub Actions.

```sh
terraform -chdir=deploy/doks/terraform init
terraform -chdir=deploy/doks/terraform plan -out=infra.tfplan
terraform -chdir=deploy/doks/terraform apply infra.tfplan
```

Conservez l’état Terraform dans un emplacement privé et sauvegardé. Il contient des identifiants Kubernetes. Appliquez `deploy/doks/bootstrap/namespace.yaml` avec un kubeconfig administrateur temporaire. Le namespace applique le niveau Pod Security `restricted`.

```sh
kubectl apply -f deploy/doks/bootstrap/namespace.yaml
```

Le cluster utilise le registre privé DOCR et un Secret `brumesh-registry` en lecture seule. La configuration de l’origine s’importe via `bootstrap/secrets.py`, à partir d’une archive privée dont les chemins sont relatifs à `/`. Incluez `etc/brumesh/config.json`, `etc/brumesh/{push,wardrive,scan,spaces,modal,private}.env` et `etc/mosquitto/brumesh-private.{acl,passwd}`. Si `push.env` référence un fichier VAPID, fournissez-le via `--vapid-key`. Conservez les clés VAPID et MQTT pour préserver les abonnements et les observateurs. Après la bascule, créez deux clés Spaces limitées aux buckets BruMesh pour DOKS, vérifiez l’écriture avec chacune, puis passez les clés Spaces du serveur maison en lecture seule. La clé historique d’archivage suit `legacy_relay_enabled` dans Terraform.

## Publier les versions sur GitHub

Le workflow `doks.yml` teste `main`, construit les images CPU `brumesh-runtime` et `brumesh-scan` et les publie dans le registre. Il déploie les images par digest et crée des fonctions Modal nommées d’après le commit, pour qu’un retour Helm retrouve les bonnes versions. Une fois le déploiement vérifié, `modal_prune.py` arrête les applications Modal des anciennes versions et garde les trois plus récentes de chaque famille, celle du commit déployé comprise. L’origine régénère les pages avec le rapport existant au démarrage. Les changements d’interface deviennent visibles dès le déploiement. Les contrôles de pull request rendent le chart et démarrent l’image. Le workflow GitHub Pages publie une redirection vers la carte nationale.

- L’environnement GitHub `doks-registry` reçoit `DOCR_WRITE_CONFIG`, une configuration Docker en écriture pour DOCR. Renouvelez-la avant son expiration. Activez `DOKS_PUBLISH_ENABLED=true` pour publier.
- L’environnement `doks-production` reçoit `DOKS_RELEASE_KUBECONFIG`, le kubeconfig du compte `brumesh-release` limité au namespace, ainsi que `MODAL_TOKEN_ID` et `MODAL_TOKEN_SECRET`. Le jeton du compte de service se renouvelle en remplaçant son Secret Kubernetes et le kubeconfig GitHub. Les métadonnées Helm sont des ConfigMaps.
- Activez `DOKS_DEPLOY_ENABLED=true` après la première bascule et la vérification publique. Le workflow attend le déploiement, puis contrôle les quatorze domaines en HTTPS. Les environnements sont réservés aux branches protégées.

## Migrer l’origine maison

1. Déployez le chart avec les valeurs de démarrage (`replicas: 0`, `jobs.suspend: true`), les deux digests et `HELM_DRIVER=configmap`. Créez le pod de transfert avec le même digest que l’image `runtime`.

   ```sh
   kubectl set image --local -f deploy/doks/bootstrap/transfer.yaml transfer="$RUNTIME_IMAGE" -o yaml | kubectl apply -f -
   kubectl -n brumesh wait --for=condition=Ready pod/brumesh-transfer --timeout=5m
   ```

2. Faites un export de répétition depuis la maison avec `python3 state.py export /srv/brumesh /chemin/prive/origin.tar.gz`. L’export utilise l’API de sauvegarde SQLite, inclut les états régionaux, l’API, les observations privées et les rapports publics. Transférez le bundle dans le pod, puis vérifiez-le avec `python /app/deploy/doks/bootstrap/state.py stage /srv/brumesh/import /srv/brumesh/origin.tar.gz`. Depuis le Droplet, copiez le contenu du stockage Caddy vers `/srv/brumesh/tls/caddy` pour disposer de certificats valides avant le changement DNS. Copiez les deux modèles EgoBlur existants dans `/srv/brumesh/models/egoblur` et comparez leurs empreintes SHA-256. Utilisez l’UID et le GID `10001` sur le volume. Caddy utilise l’UID `10002` et le GID `10001`, qui a besoin d’écrire dans `tls` et de lire le sous-arbre `site`.
3. Pour basculer, suspendez collectes, analyses régionales, sauvegardes et nettoyage chez vous. Attendez la fin des traitements, puis arrêtez les API, le worker, l’ingestion et Mosquitto. Refaites l’export dans un nouveau bundle et vérifiez-le sur le cluster. Dans le pod de transfert, déplacez les anciens sous-répertoires de données et de site hors du chemin actif, puis installez les répertoires de l’import vérifié. Conservez le bundle source et son inventaire. Supprimez le pod de transfert avant de monter le volume dans le StatefulSet.
4. Installez le chart avec `production.yaml` et les applications Modal déployées pour ce commit. Lancez une collecte, une analyse nationale et une sauvegarde à la demande depuis les CronJobs, puis `python deploy/doks/smoke.py --ip IP_DU_LOAD_BALANCER --attempts 12`. Vérifiez les certificats, les API d’envoi, un abonnement Web Push existant, les journaux d’ingestion et l’exécution du worker de scans avant de publier le DNS. La dernière sauvegarde validée doit permettre de restaurer les bases incluses dans l’export.
5. Mettez à jour les enregistrements A des quatorze domaines. Le Terraform historique accepte `origin_ipv4_override` pour cette bascule. Conservez le Droplet avec un relais vers DOKS le temps que les caches DNS expirent. Vérifiez ensuite `python deploy/doks/smoke.py` depuis l’extérieur et le dernier run GitHub Pages sur `main`. Après un cycle DNS et la validation de la sauvegarde, prenez ou confirmez le snapshot du relais puis appliquez le Terraform historique avec `legacy_relay_enabled = false`. Cette opération garde le volume historique et l’IP réservée pour la restauration. Si le volume du Droplet a déjà été supprimé, appliquez aussi `legacy_volume_enabled = false` pour éviter de le recréer.

## Exploiter et restaurer

```sh
kubectl -n brumesh get pods,cronjobs,jobs,pvc
kubectl -n brumesh logs brumesh-0 -c private-ingest
kubectl -n brumesh logs brumesh-0 -c scan-worker
kubectl -n brumesh create job --from=cronjob/brumesh-archive archive-manual
```

Les journaux des jobs et `/healthz` permettent de suivre la fraîcheur des collectes et des sauvegardes. Le job `brumesh-national` démarre toutes les demi-heures, aux minutes 18 et 48. Un calcul prend environ 25 minutes. Il utilise deux processus CPU (`jobs.analysisWorkers`, `1` pour le mode séquentiel) pour la résolution, les candidats du planificateur et la couverture, avec deux cœurs réservés, près de deux heures et d’un plafond de 5 Gio pour calculer la carte à sa résolution actuelle. Un calcul qui dépasse la demi-heure fait sauter le lancement suivant au lieu d’être interrompu. Les jobs écrivent leurs journaux sans tampon, si bien qu’un calcul interrompu laisse ses traces. Un verrou sur le volume empêche un lancement manuel et un lancement planifié d’écrire simultanément. L’API nationale expose l’âge du calcul dans `analysis_age_seconds` et signale un rapport périmé après trois heures. Bruxelles garde sa collecte toutes les quinze minutes. Une collecte suivie de son analyse dispose d’un cœur réservé et de 29 minutes : si elle dépasse le quart d’heure, le lancement suivant est sauté au lieu de l’interrompre. Les archives SQLite, y compris les anciens états régionaux, restent sous `current/`, `current/regions/`, `current/wardrive/`, `current/push/`, `current/private/` et `current/scan/` dans le Space privé. `spaces.py restore` vérifie les empreintes et l’inventaire SQLite avant d’installer une base sous un nom libre.

Le conteneur `live` du pod interroge la même source CoreScope toutes les 10 secondes et stocke chaque paquet dès son arrivée dans `mesh.db`, en parallèle des CronJobs qui gardent l’amorçage, le rattrapage large et l’élagage. L’API pousse ces paquets aux tableaux de bord ouverts par `GET /api/v1/live` (Server-Sent Events) et signale chaque nouvelle analyse publiée, que la page applique sans rechargement. Sans ce flux, par exemple derrière un hébergeur statique, les pages restent des instantanés comme avant.

Pour revenir à une version applicative, utilisez `HELM_DRIVER=configmap helm -n brumesh history brumesh` puis `helm rollback` avec la même variable, et vérifiez la production. Pour revenir au serveur maison après que DOKS a accepté des écritures, gelez d’abord les écritures DOKS. Faites un export du volume, installez la copie vérifiée chez vous et restituez à l’origine maison des clés Spaces distinctes avec droit d’écriture. Restaurez le relais depuis son snapshot si vous l’avez retiré. Relancez les unités source et vérifiez le relais avant de repointer le DNS. Ce transfert préserve les écritures reçues depuis la bascule.
