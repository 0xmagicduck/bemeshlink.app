# Dispatch des workers par profil, training / planner / street scan sur workers de confiance

## Intention
Soulager au maximum le serveur maison et le site : plus de types de tâches, envoyées à la bonne
machine (petit CPU, gros CPU, petit ou gros GPU). Aujourd'hui seules les tuiles de carte
(`compute/grid.py`) partent aux workers ; le training du learned layer et le planner partent sur
Modal (`remote.fit`, `remote.plan`, payant), la reconstruction street scan aussi
(`recon.py --remote modal`), le flou reste à la maison.

## Objectifs / non-objectifs / anti-objectifs
- Objectif : chaque tâche déclare ses **exigences**, chaque worker son **profil** ; `claim` donne à
  un worker la tâche prioritaire qu'il peut tenir et qu'il finira à temps.
- Objectif : training (`learn.fit`), planner (`planner.plan`) et reconstruction street scan
  exécutables par un worker **trusted**, avec la chaîne de repli `worker → Modal → local`.
- Non-objectif : nouvelles tâches pour volontaires au-delà des tuiles (voir « Plus tard »).
- Non-objectif : flou EgoBlur hors de la maison (les originaux ne quittent jamais la maison,
  décision existante du pilote street scan).
- Anti-objectif : une photo, une history de liens ou un pickle de training lisible par un
  volontaire. Anti-objectif : un worker lent qui retient une tuile que le site finit avant lui
  (« bail perdu », voir `cpu-worker-lease-race`).

## Contraintes
- Volontaires : uniquement des tâches vérifiables par recalcul et sans donnée privée (tuiles).
- Photos et training : `trust='trusted'` uniquement (décision de l'utilisateur, option B).
- Cœur en bibliothèque standard ; la file reste PostgreSQL/SQLite (`compute/store.py`), les
  entrées dans Spaces (presign SigV4 de `s3.py`, Spaces exige Content-MD5 sur PUT).
- Un worker 2.47/2.48 qui ne déclare pas les nouveaux champs continue de recevoir des tuiles.
- Les résultats de training/planner/reconstruction ne sont pas recalculables : la confiance vient
  du statut trusted, plus les contrôles qui existent déjà côté site (version identique, schéma du
  résultat, `ok`/métriques du learned layer, `reliable` de la reconstruction).

## Approches
1. **Étendre la file existante (choisie).** Exigences par tâche, profil par worker, `claim` qui
   choisit ; `remote.fit` / `plan` / `recon` gagnent un fournisseur `worker`. Un seul système,
   une seule admin, un seul système de crédit. Reprend trois idées de BOINC : plan classes
   (exigences matérielles), réplication adaptative (déjà amorcée par `verified`, voir la spec
   worker-standing), estimation de durée par hôte.
2. Canal séparé vers les machines trusted (RPC direct via WireGuard, « Modal maison »). Plus
   simple pour le training mais deux systèmes, dispatch non résolu. Écartée.
3. Framework externe (BOINC, Ray, Celery). BOINC : échéances en heures/jours incompatibles avec
   une carte toutes les ~30 min, serveur MySQL/Apache/démons C++, apps à repackager, vérification
   par redondance, pas de vraie notion de worker trusted. Écartée par l'utilisateur après
   discussion.

## Conception

### Étape a : exigences, profils, dispatch
- **Catégories = kernels.** On réutilise le couple `jobs.kernel` / `caps.kernels`
  (`{catégorie: id}`) : nouvelles catégories `learned-fit-v1`, `plan-sites-v1`,
  `street-recon-v1`. Leur id de kernel est `meshinsight.__version__` (training, planner : les
  pickles et résultats suivent le code, `remote.run_job` refuse déjà une autre version) et la
  version de l'environnement recon pour `street-recon-v1`. Un worker n'annonce une catégorie que
  s'il peut l'exécuter (imports disponibles : NumPy/XGBoost pour fit, CuPy pour plan GPU,
  `recon-venv` pour recon).
- **Profil worker.** `Store.capabilities` accepte en plus, bornés : `gpu_memory_mb` (int),
  `gpu_name` (str ≤ 40), `cuda` (str ≤ 8, capacité de calcul). Le worker les lit via CuPy quand
  il est GPU. `cores` et `memory_mb` existent déjà.
- **Exigences tâche.** Nouvelle colonne `jobs.needs` (JSON, NULL = aucune) :
  `{"memory_mb": n, "gpu_memory_mb": n, "cores": n}`, plus les colonnes existantes `resource`
  (`cpu` | `gpu` | `any`) et `public` (0 = trusted seulement). Ajoutée via `COLUMNS` / `migrate()`.
- **Priorité.** Nouvelle colonne `jobs.priority` (int, défaut 0). Barème :
  tuiles de la carte en cours = 30, planner = 20 (l'analyse l'attend), training = 10,
  reconstruction = 5. `claim` trie par `priority DESC, seq, queued, id`.
- **Échéance.** Nouvelle colonne `jobs.deadline` (REAL, NULL = aucune). Le `Distributor` l'écrit
  sur les tuiles restantes à chaque tour : heure où le site estime finir seul ce qui reste
  (cellules restantes / `LOCAL_RATE` du site). `claim` saute une tuile si
  `now + cost / débit_du_worker > deadline`, avec le débit médian de `Store.capacity` (ou
  `SLOT_RATE` sans historique). Un worker lent reçoit des tuiles en début de carte, plus en fin.
- **Filtrage dans `claim`.** Le SQL filtre `status`, `resource` (un worker `gpu` prend aussi
  `any`), `public`/trust, `kernel IN (...)`, puis lit un petit lot (≈ 20 lignes) trié ; le
  filtre Python retient la première ligne dont `needs` tient dans le profil et dont l'échéance
  est tenable. Pas de score plus fin en v1.
- **Admin.** `/admin` montre le profil de chaque worker (GPU, VRAM, catégories) et le nombre de
  tâches par catégorie et statut.

### Étape b : training et planner sur worker trusted
- `remote.fit` / `remote.plan` acceptent `provider="worker"` (config `learned.remote` et planner,
  valeur `"worker,modal"` = essai dans l'ordre, puis local comme aujourd'hui).
- **Envoi.** Si aucun worker trusted actif n'annonce la catégorie (comme `Store.volunteers`), on
  passe directement au fournisseur suivant. Sinon le payload (`remote.job` / `plan_job`, déjà
  versionné et compressé) est déposé sous un préfixe privé `compute/v1/private/<job>.bin`, et la
  tâche mise en file avec `public=0`, `needs`, `priority`, `spec` = `{category, input_hash, size}`.
- **Claim.** Le service renvoie une URL GET présignée (TTL = bail) seulement pour `public=0` et
  worker trusted (déjà garanti par le filtre), plus une URL PUT présignée pour le résultat
  (`compute/v1/private/results/<job>.bin`, Content-MD5).
- **Exécution.** Le worker exécute `remote.run_job` / `run_plan_job` (mêmes fonctions que Modal),
  envoie le résultat par PUT puis `submit` avec son SHA-256 et sa taille. Bail : heartbeat comme
  aujourd'hui ; `max_seconds` par catégorie : training 3600 (`resource=any`, un GPU prend aussi), planner 180 (le délai Modal actuel, `resource=gpu`).
- **Attente côté site.** L'analyse attend avec un délai : si personne n'a pris la tâche après
  60 s, ou pas de résultat au bout de `max_seconds`, la tâche est fermée (`close_tiles` généralisé)
  et on passe au fournisseur suivant. Le résultat est relu par `read_result` (JSON, jamais de
  unpickle côté site) et le préfixe privé supprimé après usage.
- Les résultats `submitted` d'un trusted passent `validated` sans recalcul ; crédit standard.

### Étape c : reconstruction street scan sur GPU trusted
- `recon.py --remote worker[,modal]` : le flou reste à la maison, la archive tar des copies
  floutées (`remote-job.tar`, même format que pour Modal) passe par le préfixe privé, la tâche
  `street-recon-v1` demande `resource=gpu`, `public=0`, `needs.gpu_memory_mb` selon le profil
  (`hd` ≥ 20 GB, sinon `local`).
- Image worker séparée `worker-recon` (Python 3.11, torch 2.5.1, gsplat, pycolmap-cuda12 : mêmes
  pièges que l'image Modal) ; seules les machines qui la lancent annoncent la catégorie.
- Le résultat (`remote-result.tar`) revient par PUT présigné ; `scanwork.py` le traite comme celui
  de Modal (`reliable`, métriques, publication).

## Tests
- `tests/test_compute_*` : `claim` respecte `needs`, priorité, échéance, trust ; un worker sans
  profil reçoit toujours des tuiles ; `capabilities` refuse des champs hors bornes.
- `remote` : chaîne `worker,modal` avec une file SQLite et un faux Spaces, repli quand aucun
  worker, quand le délai expire, quand la version diffère.
- Recon : test du chemin `worker` avec un faux `reconstruct` (sans torch).

## Laissé au builder
- La valeur exacte du lot lu par `claim` et le seuil de 60 s.
- Comment le worker détecte proprement chaque catégorie (imports, chemin de `recon-venv`).
- Le découpage en PR : une par étape (a, b, c), chacune avec sa version mineure et son entrée
  CHANGELOG.

## Plus tard (hors de cette spec)
- Nouvelles tâches pour volontaires : autres calculs en grille vérifiables par échantillon
  (cartes par répéteur, grilles candidates du planner) via le même kernel que les tuiles.
- Taille de tuile adaptée au débit du worker (les tuiles sont aujourd'hui découpées d'avance).
