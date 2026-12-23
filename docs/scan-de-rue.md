# Pilote « Scan de rue »

Le pilote photographie des rues depuis un téléphone pour confronter le modèle de couverture à ce qui se trouve vraiment entre la rue et les répéteurs. Il est **désactivé par défaut** (`street_scan.enabled: false`). Tant que ce réglage est faux, le serveur ne sert ni la page ni les routes `/api/v1/scan`, et l’analyse ne calcule pas les tronçons candidats.

## Ce que le pilote ne change pas

- **MeshMapper reste la seule application qui émet les pings.** Il envoie toujours ses relevés à meshmapper.net et une copie à BeMeshLink par le Custom API Endpoint (`/api/v1/wardrive`). Ni ce flux, ni sa cadence radio, ni `wardrive.db` ne sont modifiés. La page de scan n’envoie aucun ping et n’utilise pas Bluetooth.
- **Le modèle public ne reçoit aucune correction.** Aucun résultat de scan n’entre dans `analyze`. Une correction future devra d’abord passer la porte décrite plus bas.
- **Les scans ont leur propre base**, `scan.db`, dans un dossier à part (`/srv/brumesh/scan`). Ils n’écrivent jamais dans `mesh.db` ni dans `wardrive.db`.

## Parcours

```
téléphone (scan.html)                API (api.py + scan.py)                Space privé               worker (scanwork.py)
 consentement, caméra, GPS  ──POST /sessions──▶  session reçue
 lot de 6 photos déclarées  ──POST /presign───▶  URL PUT de 5 min par photo
 PUT direct ─────────────────────────────────────────────────────────────▶ incoming/<scan>/NNNN.jpg
 Arrêter                    ──POST /finalize──▶  HEAD de chaque objet ───▶
                                                 tout présent → en attente ───────────────────────▶ réservation atomique
                                                                                                   téléchargement, SHA-256,
                                                                                                   contrôle qualité, LiDAR,
                                                                         results/<scan>/qc.json ◀── pings MeshMapper
```

Les photos ne transitent pas par le serveur maison à l’envoi. Le worker les télécharge ensuite, une à la fois et un scan à la fois.

| État (API) | Page | Sens |
|---|---|---|
| `received` | reçu | Session ouverte, photos en cours d’envoi |
| `queued` | en attente | Toutes les photos sont dans le Space, vérifiées par HEAD |
| `processing` | en traitement | Un worker détient le scan sous bail |
| `done` | terminé | Contrôle qualité réussi |
| `rescan` | à rescanner | Trop peu de photos utilisables, GPS imprécis, trajet trop court ou une seule direction de prise de vue |
| `failed` | échec | Abandonné, annulé, checksum faux, tentatives épuisées |

## Tous les tableaux de bord

La page et le visualiseur sont servis par l’API nationale sur `bemeshlink.app`. PostgreSQL conserve la file commune et les métadonnées. Les photos et les résultats restent dans le bucket du pilote. Le worker traite un scan à la fois et les quotas s’appliquent à l’échelle de la Belgique.

- **Région.** L’API vérifie la zone nationale et enregistre le code `be` sur le scan.
- **CORS.** Il liste les 14 origines, une par domaine. `tests/test_deploy.py` échoue si `scan-cors.xml` ne correspond plus à `belgium-regions.json` : après l’ajout d’un domaine, réappliquez le fichier au bucket.
- **Cible LiDAR.** L’obstruction vers la cible (BE-BRU-ARB01) n’est calculée que pour un scan à moins de `target_max_km` (5 km). Plus loin, le worker ne donne que la géométrie de la rue.
- **Wallonie.** Le DHMV II couvre la Flandre et Bruxelles. En Wallonie, la référence LiDAR est indisponible (`lidar.status`), et le reste du contrôle qualité s’applique.

## Garanties

- **Pas d’envoi partiel.** Chaque photo est déclarée avant l’envoi (taille, SHA-256, position, précision, heure). L’URL présignée signe la taille exacte (`Content-Length`), le type, `x-amz-acl: private` et `Content-MD5`. `finalize` vérifie chaque objet par HEAD et ne met le scan en file que si tout est présent, à la bonne taille et avec l’ETag égal au MD5 déclaré. Sinon, il renvoie la liste des photos manquantes ou invalides (et supprime ces dernières). Le worker recalcule tous les SHA-256 avant de traiter quoi que ce soit : une seule différence fait échouer le scan.
- **Idempotence.** Un second `finalize`, ou dix en même temps, crée une seule tâche. Les appels suivants répondent `duplicate: true`.
- **Isolation.** Identifiant de scan aléatoire de 128 bits, jeton secret de 256 bits dont seul le hachage est stocké, clés d’objet sous `incoming/<scan>/`. Le jeton d’un scan ne donne accès à aucun autre.
- **Quotas.** Par connexion et par jour (hachage HMAC quotidien, l’adresse IP n’est jamais stockée), sessions ouvertes simultanées, taille de la file, volume quotidien total, nombre et taille des photos, durée de capture. Les valeurs par défaut sont dans `scan.DEFAULTS`.
- **File persistante.** Réservation dans une transaction `BEGIN IMMEDIATE`, bail renouvelé pendant le traitement. Après un redémarrage, un bail expiré remet le scan en file. Le nombre de tentatives est limité (3). Un résultat n’est enregistré que par le détenteur du bail. Un verrou de fichier garantit un seul worker.
- **Disque.** Plafond d’espace temporaire et plancher d’espace libre. Si le worker manque de place, le scan retourne en file sans consommer de tentative. Le dossier temporaire est supprimé en fin de traitement, y compris en cas d’échec, et les restes d’un arrêt brutal sont nettoyés au démarrage.
- **Disponibilité.** Le worker tourne dans son unité, avec `Nice=19`, des E/S de priorité basse, `CPUQuota=150%` et `MemoryMax=4G`. Côté API, les vérifications HEAD ont un délai de 5 s et quatre finalisations au plus se déroulent en parallèle. Un test vérifie qu’un envoi MeshMapper reste traité en moins d’une seconde pendant qu’une finalisation attend un Space lent.
- **Rétention.** `scan-cleanup` (minuterie de 30 min) supprime les originaux après `retention_days` (7 jours par défaut), et immédiatement pour un envoi abandonné, annulé ou resté trop longtemps en file. Les résultats dérivés sont supprimés après `results_retention_days` (180 jours). Avec `positions_retention_days` (désactivé par défaut), les positions par photo, la version du navigateur et l’empreinte de connexion partent ce nombre de jours après la fin du traitement, une fois les originaux supprimés ; le visualiseur montre alors le scan sans son trajet. Les clés à supprimer viennent de `scan.db` : le bucket n’est jamais listé. Une suppression qui échoue est retentée au passage suivant. La règle de cycle de vie du bucket sert de filet de sécurité.

## Confidentialité

- Les photos ne sont jamais publiques. Aucune route ne sert, n’affiche ni n’exporte une photo, et le worker n’écrit dans le Space que `qc.json` (comptes, géométrie dérivée).
- Avec la reconstruction sur Modal (`--remote modal`), les **copies floutées** et leurs positions partent dans un conteneur Modal le temps du calcul. Les originaux, eux, ne quittent jamais le serveur maison et le Space privé : le floutage se fait avant l’envoi, sur la carte de la maison.
- **Visages et plaques** : le pilote ne propose aucune consultation ni aucun export d’image, donc rien n’est montré. Ajouter plus tard une consultation ou un export exige d’abord une étape de floutage des visages et des plaques. Cette étape n’est pas implémentée.
- Les positions des scans restent dans `scan.db` et dans le Space privé. La seule sortie publique du pilote est la liste des tronçons candidats, décrite ci-dessous.

## Tronçons candidats

Avec le pilote activé, la section `wardrive` du rapport (et donc `/api/v1/wardrive`) contient `candidates` : des carrés de 150 m où les pings portables répétés, avec ou sans réponse, contredisent la prédiction (écart d’au moins 0,3 sur la part de réponses et d’au moins 2,5 écarts-types binomiaux). Un carré n’est publié qu’avec **au moins deux contributeurs et deux jours distincts**. Seuls son centre arrondi et des comptes sont publiés, jamais d’heure, de trajet ni de contributeur. Les envois faits avec une même clé publique (`brumesh`) comptent comme un seul contributeur : tant que les volontaires ne se distinguent pas, aucun carré n’est publié. C’est voulu.

## Référence LiDAR

Le worker et `scan-plan` lisent le MNS (DSM) et le MNT (DTM) à 1 m du Digitaal Hoogtemodel Vlaanderen II, déjà utilisé par `clutter.py`. Ce jeu couvre Bruxelles. À chaque point utilisable, ils calculent la largeur de la rue, la hauteur des façades de chaque côté et l’obstruction du trajet direct vers la cible (BE-BRU-ARB01 par défaut, antenne à `height_m` au-dessus du sol et au moins 2 m au-dessus de la surface). Ce sont des mesures de surface, pas des mesures radio.

Je n’ai pas vérifié le MNS régional propre à Bruxelles (urban.brussels / UrbIS) dans le cadre du pilote : la référence utilisée est le DHMV II à 1 m.

Premier passage réel de `scan-plan` autour de BE-BRU-ARB01 (rayon de 500 m, pas de 20 m, 7 décembre 2026) :

- 1 358 points au sol dégagé, résolution de 1 m.
- **Rue dégagée** : vue directe depuis plusieurs points vers 50,9027 N / 4,3791 E, à environ 490 m au nord-ouest.
- **Rue masquée** : vers 50,8977 N / 4,3848 E, à environ 300 m au sud. Un bloc d’environ 35 m de haut et 40 m de profondeur s’y dresse à 150 m du répéteur.
- Le modèle public actuel prédit pourtant p = 0,90 en rue à ce point masqué (prédiction, pas mesure). C’est exactement le cas qu’un scan et des pings MeshMapper peuvent trancher.
- À la position annoncée du répéteur, le MNS est égal au MNT : la hauteur réelle de l’antenne doit être renseignée dans `target.height_m` (15 m supposés).

Choisissez les deux rues sur une carte à partir de ces points : `scan-plan` ne connaît pas le réseau des rues.

## Reconstruction 3D et floutage

`reconstruct_cmd` lance `meshinsight/recon.py` sur le GPU, un scan à la fois, sous le verrou GPU partagé (délai maximal `reconstruct_timeout_s`, 1 h), ou en déporte la reconstruction sur Modal (voir plus bas). Il tourne dans deux environnements à part, installés une fois par `deploy/digitalocean/scan-recon-setup.sh`, jamais dans le cœur en bibliothèque standard :

| Étape | Outil | Environnement |
|---|---|---|
| Floutage des visages et des plaques | EgoBlur Gen2 de Meta (Apache-2.0), `meshinsight/blur.py` | `/opt/brumesh/blur-venv` : Python 3.12, torch 2.9.1 |
| Structure à partir du mouvement | COLMAP (pycolmap-cuda12), SIFT sur GPU | `/opt/brumesh/recon-venv` : Python 3.10, torch 2.4.1 |
| Scène 3D | Gaussian splatting (gsplat 1.5.3) | idem |

- **Floutage d’abord.** Toute la suite part des copies floutées, et la scène 3D aussi : ses couleurs viennent de ces copies. Les seuils sont plus bas que ceux d’EgoBlur pour une caméra RGB (0,5 au lieu de 0,674 pour les visages et 0,745 pour les plaques), les boîtes sont agrandies de 25 %, et les plaques sont floutées sur tout leur rectangle. Les modèles (`ego_blur_face_gen2.jit`, `ego_blur_lp_gen2.jit`) se téléchargent sur projectaria.com après un formulaire et vont dans `/opt/brumesh/models/egoblur` ; le rapport de floutage garde leur SHA-256.
- **Rien sans rapport de floutage.** Le worker ne publie que les fichiers de `blurred/` et `recon/` déclarés par la reconstruction, seulement si le rapport EgoBlur couvre chaque photo, et jamais un chemin qui sortirait de ces dossiers (`blurred/../0001.jpg` serait un original : un test le vérifie). Les originaux restent dans `incoming/` et disparaissent après 7 jours.
- **Recalage.** Le modèle COLMAP est mis à l’échelle et orienté sur les positions GPS dans un repère local est-nord-haut en mètres. Une rue presque droite laisse libre la rotation autour de son axe : la verticale des téléphones (tenus droits) la fixe, puis un recalage horizontal affine le cap, l’échelle et la position.
- **Mesure honnête.** Une photo sur huit est retirée de l’entraînement et sert à mesurer la fidélité (PSNR). `reliable` n’est vrai qu’avec au moins 70 % des photos placées, un résidu GPS médian de 3 m au plus et un PSNR hors entraînement d’au moins 20 dB. Une marche refusée par le contrôle qualité (une seule direction, GPS imprécis ou figé, trop courte) n’est jamais fiable, même si la reconstruction dit le contraire (`limited_by`).
- **Ce que la 3D vaut.** Une marche filmée vers l’avant donne peu de parallaxe sur les façades : la scène est convaincante depuis le trajet, beaucoup moins dès qu’on s’en écarte. C’est une maquette visuelle, pas une mesure ; les mesures de géométrie restent celles du LiDAR.
- **Première marche réelle** (iPhone, 78 photos, 7 décembre 2026, RTX 2070 SUPER, environ 6 minutes) :

  | Réglage | Photos placées | Résidu GPS médian | Gaussiennes | PSNR hors entraînement |
  |---|---|---|---|---|
  | COLMAP par défaut, densification 0,0006, 7 000 pas | 71 / 78 | 0,93 m | 47 236 | 18,3 dB |
  | COLMAP par défaut, densification 0,0002, 15 000 pas | 46 / 78 | 0,60 m | 1 381 538 | 16,3 dB |
  | COLMAP réglé pour la marche avant, 0,0003, 15 000 pas (retenu) | 76 / 78 | 1,17 m | 444 340 | 18,1 dB |

  Façades et haies sont reconnaissables depuis le trajet ; l’asphalte uniforme reste flou (peu de points), et ce qui sort du champ des photos (prises en portrait) n’est jamais vu. La scène reste donc « non fiable » (PSNR < 20 dB). Des photos prises aussi de biais vers les façades amélioreraient plus que tout réglage.
- **COLMAP pour une marche** : angle de triangulation initial 4° (16° par défaut), mouvement vers l’avant accepté jusqu’à 0,995 (0,95), 15 inliers minimum pour placer une photo (30), graine fixe. La seconde marche réelle (GPS figé) n’avait aucune photo utilisable : rien à reconstruire.

### Reconstruction sur Modal (2.29)

La carte de la maison (RTX 2070 SUPER, 8 Go) oblige à entraîner la scène à 960 px. Avec `--remote modal`, seul le floutage reste à la maison. COLMAP et le Gaussian splatting tournent sur une carte Modal (L40S, 48 Go, par défaut), au profil `hd` :

| Profil | Où | Côté le plus long | Pas | Gaussiennes au plus | Photos |
|---|---|---|---|---|---|
| `local` | carte de la maison, ou repli | 960 px | 15 000 | 1,5 M | mémoire hôte épinglée |
| `hd` | Modal | taille prise (1 600 px aujourd’hui, 2 560 px avec la nouvelle capture) | 30 000 | 3 M | sur la carte |

- **Ce qui part et revient.** `recon.py` envoie une archive tar : les copies floutées (`blurred/NNNN.jpg`), leurs positions et le profil. Il reçoit `result.json`, `recon/scene.splat` et `recon/cameras.json`. Des deux côtés, seuls ces noms sont lus, et aucun fichier n’est écrit à partir d’un chemin de l’archive. Rien n’est désérialisé avec pickle. La fonction refuse le travail d’une autre version de meshinsight.
- **Repli.** Sans client ni jeton Modal, si l’appel échoue ou si la version déployée diffère, la marche est reconstruite à la maison au profil `local`, comme avant. `compute.where` (`modal` ou `local`) et `compute.remote_failed` le disent dans le résultat.
- **Verrou GPU.** Avec `"reconstruct_locks_gpu": true`, le worker ne prend plus le verrou pendant toute la commande. `recon.py --gpu-lock` le prend seulement autour du floutage et d’une éventuelle reconstruction locale, et les cartes de couverture gardent la carte de la maison pendant le calcul distant.
- **Client.** Le client `modal` demande Python 3.11 ou plus, alors que `recon-venv` est en 3.10. L’appel passe donc par `--modal-python /opt/brumesh/gpu-venv/bin/python`, qui a déjà le client pour la couche apprise.
- **Image.** gsplat n’a pas de roue précompilée pour les versions de Python que Modal accepte. L’image (`deploy/digitalocean/modal_scan.py`) part de CUDA 12.4 devel et compile ses noyaux une fois, au build, pour les A100, A10/L4, L40S et H100. Elle utilise torch 2.5.1, dont le runtime CUDA est celui qu’impose `cuda-toolkit` 12.4.1, dépendance de pycolmap-cuda12 (avec torch 2.4.1, pip remplace torch). Elle ajoute aussi les bibliothèques X11 que charge le module C++ de pycolmap.
- **Mesuré sur la première marche** (78 copies floutées, 1 600 px, L40S, 8 décembre 2026) :

  | Réglage | Durée sur Modal | Gaussiennes | PSNR hors entraînement | Coût |
  |---|---|---|---|---|
  | profil `local` (960 px, 15 000 pas) | 94 s (environ 6 min sur la 2070) | 505 280 | 18,8 dB | ≈ 0,07 $ |
  | profil `hd` (1 532 px après correction de distorsion, 30 000 pas) | 295 s | 2 174 473 | 17,6 dB, à pleine résolution | ≈ 0,20 $ |
  | `hd` + nuage dense COLMAP PatchMatch comme points de départ | 1 164 s | 1 927 965 | 17,8 dB | ≈ 0,80 $ |

- **Capture.** La page demande une vidéo 4K à la caméra, et le navigateur se rabat sur le meilleur mode disponible. Elle garde `capture_max_side` px (2 560 par défaut, contre 1 600 avant). Les plafonds suivent : 4 Mo par photo (`max_image_bytes`), 300 Mo par scan (`max_session_bytes`) et 4 Go par jour (`daily_bytes`). Une configuration qui fixe encore `max_image_bytes: 1500000` refuse les grandes photos : la page retombe alors sur une qualité JPEG plus basse, puis abandonne la photo.

  En `hd`, l’arrière-plan (maisons, arbres) est nettement plus net vu depuis le trajet. Le PSNR est mesuré à la résolution d’entraînement : à 1 532 px, il compte des détails que la mesure à 960 px ne voit pas. L’asphalte uniforme reste flou dans tous les cas. Le nuage dense n’a pas été retenu : une marche filmée vers l’avant donne de faibles angles de triangulation, et PatchMatch n’a fusionné que 46 000 points en 14 minutes. La carte n’est pas non plus ce qui limite : moins de 2,5 Go de VRAM utilisés. Ce qui limitera la qualité désormais, ce sont les photos : leur résolution (d’où la capture en 2 560 px) et leurs angles de vue (photos de biais vers les façades).
- **CORS** : Spaces applique la première règle dont l’origine correspond, puis vérifie la méthode. brumesh a donc sa propre règle (PUT et GET) en tête, les 13 autres domaines une règle PUT seule.

## Visualiseur privé

`https://bemeshlink.app/scan-viewer.html`, seulement sur brumesh (`serve --scan-admin`), derrière `MESHINSIGHT_SCAN_ADMIN_TOKEN` (32 caractères au moins, dans le `runtime.env` de l’origine). Sans ce jeton, le visualiseur reste fermé et le scan continue de fonctionner.

- La carte montre chaque marche traitée, colorée selon la reconstruction (verte : fiable, orange : non fiable, bleue : photos seules).
- La vue 3D s’ouvre sur la première capture. ← et → passent à la capture précédente ou suivante, glisser fait regarder autour, ZQSD ou WASD déplacent (R/F pour monter ou descendre), la molette zoome. La photo floutée de la capture s’affiche en vignette.
- Les fichiers viennent du bucket par des liens signés de 15 minutes, uniquement sous `view/`. Le CORS du bucket n’autorise la lecture que depuis bemeshlink.app.
- « Retraiter » remet une marche en file tant que ses originaux existent (7 jours), par exemple après une amélioration du pipeline. `scan-requeue` fait de même en ligne de commande.
- Copies floutées et scènes 3D sont supprimées après `results_retention_days` (180 jours), avec une règle de cycle de vie à 190 jours en filet de sécurité.

## Porte avant toute correction du modèle

`scan-holdout points.json` compare une correction candidate au modèle actuel. Seuls comptent les points d’une deuxième sortie gardée hors de l’entraînement (`held_out: true`), chacun noté par les deux modèles (`p_model`, `p_corrected`) face à ce qui s’est passé (`y`, réponses et non-réponses comprises). Le verdict `improved` exige au moins 30 points et un intervalle bootstrap apparié à 95 % de la variation de log loss entièrement sous zéro.

## Correspondance photos ↔ pings

Elle se fait par position (25 m). L’heure n’est utilisée que si l’horloge du téléphone de scan a été mesurée (aller-retour ≤ 2 s) **et** que `pings_clock_synced` est vrai : BeMeshLink ne peut pas vérifier l’horloge du téléphone MeshMapper. Les pings sans réponse sont conservés. Seuls des comptes sortent de la correspondance.

## Spaces : ce qui est documenté et ce qui reste à vérifier

D’après la documentation DigitalOcean (consultée le 7 décembre 2026) :

- SigV4 recommandé, URL présignées prises en charge, région de signature = slug du datacenter (`ams3`) ([API Spaces](https://docs.digitalocean.com/reference/api/spaces/), [compatibilité S3](https://docs.digitalocean.com/products/spaces/reference/s3-compatibility/)).
- PutObject, HeadObject, GetObject, DeleteObject pris en charge. PutObject accepte l’en-tête `x-amz-checksum-sha256`, mais ne le vérifie pas (voir le tableau ci-dessous).
- La pagination de ListObjectsV2 n’est pas prise en charge ([limites](https://docs.digitalocean.com/products/spaces/details/limits/)) : le pilote ne liste jamais.
- CORS par le panneau ou `PutBucketCors`, avec une clé à accès complet ([CORS](https://docs.digitalocean.com/products/spaces/how-to/configure-cors/)). Cycle de vie : expiration par âge et nettoyage des envois multipart incomplets ([cycle de vie](https://docs.digitalocean.com/products/spaces/how-to/configure-lifecycle-rules/)).
- Clés à accès limité par bucket, niveau « Read/Write/Delete » ([accès](https://docs.digitalocean.com/products/spaces/how-to/manage-access/)). Fichiers et listing privés par défaut.
- Les URL présignées passent mal par le CDN : laissez le CDN **désactivé** sur ce bucket.

Mesuré sur le vrai bucket le 7 décembre 2026 (URL présignées par `s3.py`) :

| Essai | Réponse de Spaces |
|---|---|
| Corps plus long que le `Content-Length` signé | 403, refusé |
| Même taille, autres octets, `x-amz-checksum-sha256` signé | **200, accepté** : Spaces n’applique pas ce checksum |
| Même taille, autres octets, `Content-MD5` signé | 400 BadDigest, refusé |
| `x-amz-acl: public-read` au lieu de la valeur signée | 403 |
| URL expirée | 403 |
| GET anonyme | 403 |
| Pré-vol CORS depuis un domaine BeMeshLink / un autre site | 200 / 403 |
| ETag d’un PUT simple | MD5 hexadécimal du contenu |

D’où `Content-MD5` signé (`"content_md5": true`), et `x-amz-checksum-sha256` désactivé par défaut (`"checksum": false`). Le worker recalcule quand même chaque SHA-256.

N’utilisez pas le Space d’archives `brumesh-arborisis-history` : il est versionné, donc un original « supprimé » y resterait en version non courante, ce qui casserait la rétention de 7 jours. Il faut un **bucket séparé, non versionné, privé, sans CDN**. D’après la [page tarifaire](https://docs.digitalocean.com/products/spaces/details/pricing/), un bucket de plus entre dans l’abonnement Spaces existant (250 Gio inclus pour l’ensemble des buckets), mais c’est à vous de décider de le créer.

## Mise en service

1. Créez le bucket (en production : `brumesh-arborisis-street-scan`, `ams3`) : privé, listing privé, sans CDN, sans versionnage.
2. Créez une clé **à accès limité** : Read/Write/Delete sur ce seul bucket. Elle sert au serveur.
3. Depuis une machine d’administration, avec une clé à accès complet que le serveur ne conserve pas, appliquez `deploy/digitalocean/scan-cors.xml` et `scan-lifecycle.xml` :
   ```sh
   s3cmd setcors deploy/digitalocean/scan-cors.xml s3://brumesh-arborisis-street-scan
   s3cmd setlifecycle deploy/digitalocean/scan-lifecycle.xml s3://brumesh-arborisis-street-scan
   ```
4. Ajoutez le bloc de `deploy/digitalocean/scan-config.example.json` au `config.json` de l’origine (`~/.local/share/brumesh-home/config.json`, monté en `/etc/brumesh/config.json`) en remplaçant le nom du bucket. Reportez les variables de `scan.env.example` (clé limitée, jeton du visualiseur) dans `runtime.env`, dans le même dossier.
5. Redémarrez l’origine avec `sh deploy/home/start.sh` (voir [deploy/home/README.md](../deploy/home/README.md)) ou relancez `deploy.yml`. Avec `street_scan.enabled`, l’origine lance elle-même le worker de scan et, toutes les 30 minutes, le nettoyage.
6. Reconstruction sur Modal (facultatif) : déployez `modal_scan.py` à la main sous le nom donné par `BRUMESH_HOME_SCAN_APP` (voir [deploy/home/README.md](../deploy/home/README.md)). Le premier déploiement compile gsplat, ce qui prend environ dix minutes. Ajoutez ensuite à `reconstruct_cmd` l’option `--remote modal`, et `"reconstruct_locks_gpu": true` à côté (voir `scan-config.example.json`). Le jeton Modal est lu dans `runtime.env`.
7. Vérifiez : `curl https://bemeshlink.app/api/v1/scan` répond `"enabled": true`, et la page `https://bemeshlink.app/scan.html` s’ouvre avec son en-tête `Content-Security-Policy` qui nomme le bucket.

Pour revenir en arrière : `street_scan.enabled: false` dans `config.json`, puis redémarrez l’origine (`start.sh`) : le worker et le nettoyage ne sont plus lancés. Un dernier `docker exec brumesh-origin python -m meshinsight --config /etc/brumesh/config.json scan-cleanup --scan-db /srv/brumesh/scan/scan.db`, lancé avant le redémarrage, supprime les originaux.

## Premier scan

1. Faites un passage MeshMapper habituel dans les deux rues (dégagée et masquée), le même jour ou un autre, sans rien changer à sa configuration.
2. Sur le téléphone, ouvrez `scan.html` dans Safari (iPhone) ou Chrome (Android). Lisez la page, cochez le consentement, autorisez la caméra et la position (et la boussole sur iPhone).
3. Démarrer, puis marchez la rue dans un sens et revenez dans l’autre, caméra vers les façades, page au premier plan et écran allumé. Arrêter.
4. La page affiche reçu → en attente → en traitement → terminé ou à rescanner.
5. Sur le serveur : `docker exec brumesh-origin python -m meshinsight --config /etc/brumesh/config.json scan-status --scan-db /srv/brumesh/scan/scan.db` et les journaux de l’origine (`journalctl CONTAINER_TAG=brumesh-origin`). Le rapport complet est dans `s3://<bucket>/street-scan/results/<scan>/qc.json` (bucket privé).

## Tests

`tests/test_scan.py` utilise un faux Spaces local qui vérifie SigV4 comme S3 (signature, expiration, en-têtes signés, Content-MD5 comme Spaces, CORS). Il couvre les vecteurs de test AWS, les quotas, les envois concurrents, un objet manquant, incomplet ou trop volumineux, la double finalisation, la file, la reprise après interruption, le plafond disque, le nettoyage, la porte et la non-régression MeshMapper. `tests/test_scan_page.py` couvre les traductions et la logique de la page sous Node.js. `tests/test_scan_browser.py` pilote la page dans Chromium sans interface (caméra factice, marche simulée, gabarits iPhone et Android) quand `MESHINSIGHT_BROWSER_TESTS=1` : c’est une simulation, pas un essai sur téléphone.
