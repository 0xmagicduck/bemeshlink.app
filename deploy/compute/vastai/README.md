# Worker GPU sur Vast.ai

Une carte graphique récente louée sur Vast.ai calcule une grande part de la carte de couverture nationale. Ce guide s’adresse à l’exploitant du site : créer le modèle d’instance (*template*), louer une machine, la mettre à jour et la rendre. Le partage de la carte est expliqué dans [COMMUNITY.md](../COMMUNITY.md#la-carte-nationale-calculée-par-la-communauté).

**Une seule carte suffit.** Une RTX 4090 va environ deux fois plus vite que la RTX 2070 SUPER du serveur maison. Le partage ne s’enclenche que si les workers actifs atteignent `BEMESH_COMPUTE_MIN_SHARE` (30 %) de la vitesse du site, soit environ 960 cellules par seconde sur un serveur de 8 cœurs sans carte graphique. Une Droplet CPU (environ 32 cellules par seconde) n’y arrive pas seule.

## Créer le template

Une seule fois, avec le CLI (`pip install vastai`, puis `vastai set api-key …`) :

```sh
sh deploy/compute/vastai/create-template.sh     # affiche le hash du template privé
```

Le template utilise l’image `pytorch/pytorch` (présente dans le cache de la plupart des hôtes), 20 Go de disque et le script de démarrage `onstart.sh`, téléchargé depuis GitHub à la référence `BEMESH_REF` (par défaut `main`). Il ne contient aucun secret : chaque instance s’inscrit seule, tant que le mode bénévole est ouvert dans `/admin`.

| Option | Effet |
| --- | --- |
| `BEMESH_REPO`, `BEMESH_REF` | dépôt et référence du code (`main`) |
| `BEMESH_WORKER_ORIGIN` | domaine des workers |
| `BEMESH_VAST_CPU=1` | ajoute un worker CPU sur les cœurs restants ; ses gains sont faibles à côté de la carte |
| `BEMESH_VAST_IMAGE`, `BEMESH_VAST_TAG` | autre image de base |
| `BEMESH_VAST_SEARCH` | autres critères de recherche des offres |

## Louer une instance

```sh
vastai search offers "$(sh deploy/compute/vastai/create-template.sh --search)" -o dph
vastai create instance <id de l'offre> --template_hash <hash>                    # à la demande
vastai create instance <id de l'offre> --template_hash <hash> --bid_price 0.15   # interruptible
```

Au démarrage, `onstart.sh` effectue les opérations suivantes :

1. Il installe NumPy, Numba, SciPy, XGBoost et CuPy (avec les bibliothèques CUDA) dans un virtualenv.
2. Il télécharge le code.
3. Il inscrit un worker GPU par carte, avec un jeton par carte conservé dans `/workspace/bemeshlink`. Une instance redémarrée garde ainsi son classement.
4. Il les lance sous un utilisateur sans privilèges.

Un superviseur relance un worker arrêté. Quand le coordinateur change de noyau, il télécharge le nouveau code et redémarre les workers. Les journaux sont dans `/workspace/bemeshlink/*.log`.

**Vérifier** : le worker apparaît dans `/admin` et sur `/workers`, puis `report.json` → `coverage.grid.community` montre des tuiles à l’analyse nationale suivante.

## Rendre l’instance

`vastai destroy instance <id>`, puis révoquer le worker dans `/admin` si l’instance ne doit pas revenir.

## Mettre à jour une instance existante

Le script installe ses dépendances à chaque démarrage et à chaque mise à jour du code : un redémarrage suffit pour recevoir celles d’une nouvelle version (XGBoost depuis la 2.53.2). Une instance créée avant que le template ne suive `main` garde la référence de sa création ; la repointer sur `main` (ce qui la redémarre) :

```sh
url=https://raw.githubusercontent.com/0xmagicduck/bemeshlink.app/main/deploy/compute/vastai/onstart.sh
vastai update instance <ID> \
  --env "-e BEMESH_REPO=0xmagicduck/bemeshlink.app -e BEMESH_REF=main -e BEMESH_WORKER_ORIGIN=https://workers.bemeshlink.app" \
  --onstart "python3 -c \"import urllib.request; open('/root/bemeshlink-onstart.sh', 'wb').write(urllib.request.urlopen(urllib.request.Request('$url', headers={'User-Agent': 'BeMeshLink-worker'}), timeout=60).read())\" && bash /root/bemeshlink-onstart.sh"
```

## Différences avec `worker-install`

Une instance Vast est déjà un conteneur : il n’y a ni Docker, ni réseau interne, ni relais de sortie. Le worker y tourne sans l’isolation réseau de `compose.yaml`. C’est acceptable parce que l’instance est louée pour ce seul usage et ne contient rien d’autre.

L’instance s’inscrit comme bénévole : ses tâches restent publiques et chaque tuile est vérifiée par le site. Marquée « de confiance » dans `/admin`, elle recevrait aussi des [tâches privées](../README.md#confier-des-tâches-privées-à-une-machine-de-confiance). Elle ne reçoit jamais les photos des scans, réservées à une machine à vous, chez vous.

## Pourquoi un template et pas Vast Serverless

Vast Serverless route des requêtes HTTP vers un PyWorker, un serveur web qui tourne sur chaque instance. Le worker BeMeshLink fonctionne à l’inverse : il ne fait que des appels HTTPS sortants vers le coordinateur, prend une tuile, la calcule et renvoie le résultat. Il n’y a donc rien à router ni de port à ouvrir. Un template d’instance ordinaire suffit.

En mode interruptible (enchère), on obtient le même avantage qu’en serverless, à savoir payer peu une carte qui peut disparaître : une tuile interrompue retourne dans la file à l’expiration de son bail (45 s) et le site la recalcule au besoin.
