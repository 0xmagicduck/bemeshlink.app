# Dispatch par profil (étape a) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `claim` donne à chaque worker la tâche prioritaire qu'il peut tenir (mémoire, VRAM, cœurs, confiance) et qu'il finira avant que le site ne la calcule seul.

**Architecture:** trois colonnes de plus sur `jobs` (`needs`, `priority`, `deadline`), un profil GPU dans les capacités du worker, un `claim` qui lit un petit lot trié et filtre en Python. Le `Distributor` écrit l'échéance des tuiles restantes via `take`. La règle codée en dur de 2.50.2 (« CPU = copies de contrôle seulement ») est remplacée par la règle d'échéance.

**Tech Stack:** Python 3.10+ bibliothèque standard, SQLite (tests) / PostgreSQL (prod), `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-12-compute-dispatch-design.md` (section « Étape a »)

## Global Constraints

- Base : `origin/main` 2.50.2 (`51449c9`), branche `feat/compute-dispatch`, worktree séparé (l'arbre principal porte du travail non commité).
- Version 2.51.0 dans `meshinsight/__init__.py` et `pyproject.toml`, entrée en tête de `CHANGELOG.md` (en français), commit `Compute 2.51: …`.
- Un worker 2.47/2.48 (sans profil, ou `{}`) continue de recevoir les tâches sans `needs`.
- Une tâche `public=0` ne va jamais à un worker `volunteer`.
- Colonnes ajoutées via `COLUMNS` (migration SQLite et PostgreSQL existante).
- Priorités : tuiles de carte = 30 (copies de contrôle comprises), tâches historiques = 0.
- Lot lu par `claim` : `CLAIM_BATCH = 20`.

## Review Focus

1. Un worker CPU sans historique face à une tuile avec échéance : débit `SLOT_RATE["cpu"]` (10 cellules/s), donc une tuile de 2 500 cellules = 250 s ; il ne la prend que si l'échéance le permet. Test en Tâche 2.
2. Toutes les tuiles du lot sont hors délai pour ce worker mais une copie de contrôle attend plus loin : il doit la recevoir (la copie n'a pas d'échéance et le tri par priorité/seq ne doit pas l'enterrer). Test en Tâche 2.
3. Un profil avec `gpu_memory_mb` négatif, une chaîne `cuda` trop longue, ou un type faux : 400. Test en Tâche 1.
4. Une tâche `needs={"gpu_memory_mb": 20000}` et un worker GPU de 8 Go : pas de tâche, et le worker suivant (24 Go) la reçoit. Test en Tâche 1.
5. Le coordinateur hors ligne (pas de `take`) : les échéances déjà écrites restent, les tuiles restent prenables par les GPU (débit élevé) ; `close_tiles` les ferme comme avant. Couvert par les tests existants de `test_compute_grid.py`, à faire passer.

---

### Task 1: Profil worker, exigences et priorité dans `claim`

**Files:**
- Modify: `meshinsight/compute/store.py` (`COLUMNS`, `capabilities`, `claim`, `enqueue_tiles`, `verdicts` pour les copies, `dashboard` counts)
- Test: `tests/test_compute.py`

**Interfaces:**
- Produces: colonnes `jobs.needs TEXT`, `jobs.priority INTEGER NOT NULL DEFAULT 0`, `jobs.deadline REAL`. Capacités acceptées en plus : `gpu_memory_mb` (int 0…1<<24), `gpu_name` (str ≤ 40), `cuda` (str ≤ 8). `Store.fits(needs: dict | None, caps: dict | None) -> bool`. Constante `TILE_PRIORITY = 30`, `CLAIM_BATCH = 20`.

- [ ] **Step 1: Tests qui échouent** dans `QueueTests` :
  - `test_capabilities_accept_a_gpu_profile_and_refuse_bad_values` : `{"slots":1,"gpu_memory_mb":8192,"gpu_name":"RTX 4060","cuda":"8.9"}` accepté ; `gpu_memory_mb=-1`, `cuda="x"*9`, `gpu_name=3` → `QueueError` 400.
  - `test_needs_send_a_job_only_to_a_machine_that_holds_it` : insérer directement (SQL) une tâche `kernel=''`, `public=1`, `resource='gpu'`, `needs='{"gpu_memory_mb":20000}'` ; un worker GPU qui déclare 8192 → `claim` None ; un worker GPU qui déclare 24576 → la reçoit ; un worker sans profil → None.
  - `test_priority_beats_queue_order` : deux tâches historiques (`enqueue`), puis passer la seconde à `priority=10` en SQL ; `claim` rend la seconde.
  - `test_trusted_only_job_never_reaches_a_volunteer_even_if_it_fits` : tâche `public=0` sans `needs`, worker `enroll` (volunteer) → None, worker `invite("trusted")` → la reçoit.
- [ ] **Step 2:** `python3 -m unittest tests.test_compute -k needs -k priority -k profile -k trusted_only` → FAIL.
- [ ] **Step 3: Implémenter.**
  - `COLUMNS` += `("jobs","needs","TEXT")`, `("jobs","priority","INTEGER NOT NULL DEFAULT 0")`, `("jobs","deadline","REAL")`.
  - `capabilities` : clés autorisées + bornes ci-dessus.
  - `fits(needs, caps)` (staticmethod) : vrai si `needs` vide, sinon chaque clé de `needs` ∈ {`memory_mb`,`gpu_memory_mb`,`cores`} ≤ la valeur de `caps` (absente = 0).
  - `claim` : même filtre SQL qu'aujourd'hui **sans** la ligne `AND (kernel='' OR check_of IS NOT NULL OR ?<>'cpu')` (remplacée en Tâche 2), tri `ORDER BY priority DESC, seq, queued, id LIMIT CLAIM_BATCH`, `fetchall()`, première ligne pour laquelle `fits(json.loads(needs) if needs else None, caps)`. Retirer le paramètre `worker["resource"]` en trop.
  - `enqueue_tiles` et l'INSERT des copies dans `verdicts` : `priority=TILE_PRIORITY`.
  - `dashboard` counts : `GROUP BY category,resource,status` (colonne `category` ajoutée).
- [ ] **Step 4:** tests de la tâche + `python3 -m unittest tests.test_compute tests.test_compute_grid tests.test_compute_community`. Attendu : PASS, sauf les tests 2.50.2 qui supposent « CPU = copies seulement » ; les noter, ils sont repris en Tâche 2.
- [ ] **Step 5: Commit** `Compute: worker profile, job needs and priority in claim`.

### Task 2: Échéance des tuiles

**Files:**
- Modify: `meshinsight/compute/store.py` (`take`, `claim`, extraction du débit de `capacity`)
- Modify: `meshinsight/compute/coordinator.py` (`Distributor.run`)
- Test: `tests/test_compute_grid.py`

**Interfaces:**
- Consumes: colonne `deadline` (Tâche 1).
- Produces: `Store.rates(conn, since: float) -> dict[str, float]` (worker → débit médian en cellules/s par slot, tuiles validées, formule actuelle de `capacity`) ; `Store.take(ids, count, finish_in: float | None = None)` : si `finish_in` est donné, `UPDATE jobs SET deadline=now+finish_in WHERE status='queued' AND check_of IS NULL AND id IN (ids)` dans la même transaction.

- [ ] **Step 1: Tests qui échouent** dans `CommunityMap` :
  - `test_a_worker_that_would_finish_after_the_site_gets_no_tile` : enfiler la carte via `distributor.prepare(...)`, puis `store.take(ids, 0, finish_in=100)` ; worker CPU sans historique (10 cellules/s, tuile de 25 cellules → 2,5 s) reçoit une tuile ; avec `finish_in=1`, `claim` → None ; un worker `gpu` (1000 cellules/s) la reçoit.
  - `test_late_cpu_still_gets_the_cross_check_copy` : la carte a toutes ses tuiles hors délai pour le CPU et une copie `check_of` en file (produite comme dans les tests 2.50.2) : le CPU reçoit la copie.
  - Adapter les tests 2.50.2 qui affirmaient « un CPU ne reçoit jamais de tuile » : ils doivent écrire une échéance courte (`finish_in`) et garder la même conclusion.
- [ ] **Step 2:** `python3 -m unittest tests.test_compute_grid` → FAIL sur les nouveaux tests.
- [ ] **Step 3: Implémenter.**
  - `rates` : extrait de `capacity` (qui l'appelle désormais).
  - `take(..., finish_in)` : `count <= 0` ne court-circuite plus l'écriture de l'échéance.
  - `claim` : avant de choisir, `rate = rates(conn, now - 3600).get(worker_id) or SLOT_RATE[resource]` ; sauter une ligne si `deadline is not None and now + 100 * cost / rate > deadline`. Lecture des débits seulement si une ligne du lot porte une échéance (pas de requête en plus sinon).
  - `Distributor.run` : `self.store.take(..., finish_in=remaining_cells / local_rate)` où `local_rate = LOCAL_RATE["gpu"]` si `backend.gpu` sinon `LOCAL_RATE["cpu"] * worker_count(None)` (même calcul que `__call__`, extrait dans une méthode `local_rate(backend)`).
- [ ] **Step 4:** `python3 -m unittest tests.test_compute tests.test_compute_grid tests.test_compute_community` → PASS.
- [ ] **Step 5: Commit** `Compute: tiles carry the site's finish time; late workers skip them`.

### Task 3: Profil GPU déclaré par le worker, admin, version

**Files:**
- Modify: `meshinsight/compute/worker.py` (`Worker.__init__`, nouvelle `gpu_profile()`)
- Modify: `meshinsight/web/compute-admin.js` (ligne machine d'un worker, `renderPipeline` qui additionne par resource/status)
- Modify: `meshinsight/__init__.py`, `pyproject.toml`, `CHANGELOG.md`
- Test: `tests/test_compute_grid.py`

**Interfaces:**
- Produces: `gpu_profile() -> dict` : `{"gpu_name", "gpu_memory_mb", "cuda"}` via `cupy.cuda.runtime.getDeviceProperties(0)` (`name` décodé et tronqué à 40, `totalGlobalMem >> 20`, `f"{major}.{minor}"`), `{}` sans CuPy ou sur erreur. Fusionné dans `self.caps` si `resource == "gpu"`.

- [ ] **Step 1: Test qui échoue** `test_gpu_profile_is_empty_without_cupy_and_bounded_with_it` : avec `sys.modules["cupy"]` remplacé par un faux module (`getDeviceProperties` → `{"name": b"X"*60, "totalGlobalMem": 8 << 30, "major": 8, "minor": 9}`), le profil vaut `{"gpu_name": "X"*40, "gpu_memory_mb": 8192, "cuda": "8.9"}` et passe `Store.capabilities` ; avec un module qui lève, `{}`.
- [ ] **Step 2:** lancer → FAIL.
- [ ] **Step 3: Implémenter** `gpu_profile` et la fusion ; admin : ajouter `caps.gpu_name` et la VRAM (« 8 Go ») à la ligne machine (`compute-admin.js:252`), et `renderPipeline` cumule (`+=`) puisque les counts sont maintenant aussi par catégorie ; version 2.51.0 aux deux endroits ; entrée CHANGELOG « 2.51.0 — Calcul : dispatch par profil » (exigences matérielles, priorité, échéance qui remplace la règle CPU de 2.50.2, profil GPU visible dans `/admin`).
- [ ] **Step 4:** `python3 -m unittest discover -s tests` → PASS (suite complète).
- [ ] **Step 5: Commit** `Compute 2.51: dispatch by worker profile, priority and tile deadline`.
