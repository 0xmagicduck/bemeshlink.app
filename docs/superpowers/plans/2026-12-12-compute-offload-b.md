# Training et planner sur workers de confiance (étape b) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** `learn.fit` et `planner.plan` s'exécutent sur un worker trusted quand il y en a un, sinon Modal, sinon local, comme aujourd'hui.

**Architecture:** un module `compute/offload.py` côté site : dépose le payload (celui que Modal reçoit déjà) dans le Space privé du calcul, met en file une tâche `public=0`, attend le résultat, le relit, nettoie. Côté file : une colonne `jobs.runtime` marque ces tâches (durée maximale), `claim` renvoie une URL GET de l'entrée et une URL PUT du résultat, `submit` accepte `{sha256, size}`. Côté worker : deux nouvelles catégories exécutées par `remote.run_job` / `remote.run_plan_job`.

**Tech Stack:** Python 3.10+ bibliothèque standard, SQLite/PostgreSQL, Spaces (SigV4 presign de `s3.py`), `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-12-compute-dispatch-design.md` (section « Étape b »)

## Global Constraints

- Branche `feat/compute-offload` empilée sur `feat/compute-dispatch` (PR #69 non fusionnée), worktree `../brumesh-insight-offload`.
- Version 2.52.0 (`meshinsight/__init__.py`, `pyproject.toml`), entrée CHANGELOG en français, commit `Compute 2.52: …`.
- Catégories : `learned-fit-v1` (`resource='any'`, `needs={"memory_mb": 4096}`, priorité 10, `runtime` 3600) et `plan-sites-v1` (`resource='gpu'`, priorité 20, `runtime` 180). Kernel = `meshinsight.__version__`.
- Clés Spaces : `compute/v1/private/<job>.bin` (entrée), `compute/v1/private/<job>.result` (résultat). Supprimées après lecture.
- Délai de prise : 60 s (`CLAIM_WAIT`). Sondage : 2 s.
- Chaîne de repli : la valeur de config/env devient une liste `"worker,modal"` ; chaque fournisseur rend `None` en cas d'échec et le suivant est essayé, puis local. `"modal"` seul garde le comportement actuel.
- Le site ne désérialise jamais de pickle : il relit le résultat par `read_result` (JSON zlib), après contrôle du SHA-256 annoncé.
- Points : `cost = max(1, round(secondes / 10))` à la validation (ruling : les tuiles valent ~15 points pour ~10-60 s).

## Review Focus

1. Un bénévole qui annonce les catégories trusted ne reçoit jamais la tâche (filtre `public`). Test en Tâche 1.
2. Une tâche privée ne fausse pas le débit des tuiles : `rates()` et donc `capacity()` ignorent `runtime IS NOT NULL`. Test en Tâche 1.
3. `prune` ne ferme pas une tâche privée en cours parce qu'elle a plus d'une heure (`created < now - STALE - runtime`). Test en Tâche 1.
4. Résultat dont le SHA-256 ne correspond pas à l'objet : le site le refuse et passe au fournisseur suivant. Test en Tâche 3.
5. Personne ne prend la tâche en 60 s : elle est fermée (`failed`, « Non prise ») et le site passe à Modal sans attendre plus. Test en Tâche 3.

---

### Task 1: File : tâches privées (`runtime`), résultat `{sha256, size}`

**Files:** Modify `meshinsight/compute/store.py`, `meshinsight/compute/service.py`. Test `tests/test_compute.py`.

**Interfaces — Produces:**
- Colonne `jobs.runtime INTEGER` (NULL = tâche historique ou tuile).
- `Store.enqueue_private(job: str, category: str, kernel: str, resource: str, needs: dict | None, priority: int, runtime: int, input_key: str, input_hash: str) -> str`
- `Store.private_state(job: str) -> dict | None` : `{"status", "result_key", "result_hash", "error"}`.
- `Store.close_private(job: str, reason: str) -> None` : `queued`/`running` → `failed`.
- `Store.trusted_workers(kernel: str) -> int` : workers trusted actifs vus depuis `RECENT` dont les capacités annoncent ce kernel.
- `claim` d'une tâche privée : `out["private"] = True`, `out["max_seconds"] = runtime`, `out["input_key"]` comme les tâches historiques. `heartbeat` plafonne à `started + runtime`.
- `submit` d'une tâche privée : `result == {"sha256": 64 hex, "size": 1..MAX_PRIVATE}` sinon quarantaine ; `status='validated'`, `result_key='compute/v1/private/<job>.result'`, `result_hash=sha256`, `cost` selon la durée.
- Service `claim` : pour `job["private"]`, `input_url` (GET, ttl du bail) et `result_url` (PUT presigné, ttl `max_seconds + 60`, sans en-tête signé).
- `MAX_PRIVATE = 64 << 20` dans `store.py`.

- [ ] **Step 1: Tests qui échouent** (`QueueTests`) :
  - `test_private_job_goes_to_a_trusted_worker_with_urls_and_returns_a_digest` : `enqueue_private(...)` ; un bénévole qui annonce le kernel → `claim` None ; `self.cpu1` (trusted) avec `{"slots":1,"kernels":{"learned-fit-v1": K}}` → claim avec `private`, `max_seconds == 3600` ; via HTTP (`http_servers`), la réponse porte `input_url` et `result_url` ; `submit` de `{"sha256": "a"*64, "size": 10}` → `private_state` = `validated`, `result_hash == "a"*64`.
  - `test_private_result_with_a_bad_shape_is_quarantined` : `{"sha256": "x", "size": 10}` → `QueueError` 422, état `quarantined`.
  - `test_private_jobs_do_not_count_in_tile_rates_and_survive_prune` : une tâche privée validée en 3000 s n'apparaît pas dans `rates()` ; une tâche privée `running` créée il y a 1,5 h avec `runtime=3600` reste `running` après `prune()`.
  - `test_unclaimed_private_job_is_closed` : `close_private(job, "Non prise")` → `failed`, plus réclamable.
- [ ] **Step 2:** lancer → FAIL.
- [ ] **Step 3: Implémenter** (colonne via `COLUMNS` ; `rates` : `AND runtime IS NULL` ; `prune` : `created < ? - COALESCE(runtime,0)` ; `submit` : branche `job["runtime"] is not None` avant la branche historique).
- [ ] **Step 4:** `tests.test_compute tests.test_compute_grid tests.test_compute_community` → PASS.
- [ ] **Step 5: Commit** `Compute: trusted-only jobs with a private input and an uploaded result`.

### Task 2: Worker : catégories `learned-fit-v1` et `plan-sites-v1`

**Files:** Modify `meshinsight/compute/worker.py`. Test `tests/test_compute.py`.

**Interfaces:**
- Consumes: réponse de `claim` de la Tâche 1.
- Produces: `OFFLOAD = {"learned-fit-v1": remote.run_job, "plan-sites-v1": remote.run_plan_job}` (noms résolus à l'appel) ; le worker les annonce dans `caps["kernels"]` avec `__version__` quand `self.backend is not None` (`plan-sites-v1` seulement si `resource == "gpu"`) ; `Worker.upload(url: str, raw: bytes) -> None` (PUT, HTTPS seulement comme `fetch`).

- [ ] **Step 1: Test qui échoue** `test_worker_runs_a_private_job_and_uploads_its_result` : faux claim `{"private": True, "category": "learned-fit-v1", "input_url", "input_hash", "result_url", …}` sur le serveur d'objets de test (`Artifacts`, accepter PUT) ; `remote.run_job` patché pour renvoyer `b"out"` ; `execute` rend `({"sha256": sha256(b"out"), "size": 3}, 1, 0)` et l'objet résultat contient `b"out"`. Entrée au SHA-256 faux → `ValueError`.
- [ ] **Step 2:** lancer → FAIL.
- [ ] **Step 3: Implémenter** dans `execute` (avant les branches existantes), téléchargement limité à `MAX_PRIVATE`.
- [ ] **Step 4:** tests compute → PASS.
- [ ] **Step 5: Commit** `Compute: workers run the learned layer's training and the planner`.

### Task 3: Site : `offload.run` et la chaîne `worker,modal`

**Files:** Create `meshinsight/compute/offload.py`. Modify `meshinsight/remote.py` (`fit`, `plan`), `meshinsight/analysis.py` (planner : tout fournisseur non vide, plus seulement `"modal"`). Version, CHANGELOG. Test `tests/test_compute.py` (offload) et le test existant de `remote`.

**Interfaces:**
- Produces: `offload.run(category: str, payload: bytes, *, resource: str, needs: dict | None, priority: int, runtime: int, store=None, spaces=None, clock=time.monotonic, sleep=time.sleep) -> bytes | None`. `store`/`spaces` par défaut depuis l'environnement (`BEMESH_COMPUTE_ENABLED=1`), sinon `None`.
- `remote.fit(..., provider="modal")` et `remote.plan(args, provider="modal")` acceptent `"worker"`, `"modal"` ou une liste séparée par des virgules ; `plan` rend `(result, {"provider": …, "seconds": …, **compute})`.

- [ ] **Step 1: Tests qui échouent** :
  - `test_offload_round_trip_through_a_trusted_worker` : store SQLite + `Artifacts` ; un thread joue le worker (claim, lit l'entrée, PUT du résultat, submit) ; `run` rend les octets du résultat ; les deux objets privés sont supprimés.
  - `test_offload_gives_up_when_nobody_can_take_it` : aucun worker trusted → `None` sans rien déposer ; un worker trusted présent mais qui ne prend pas → `None` après `CLAIM_WAIT` (horloge simulée), tâche `failed`.
  - `test_offload_refuses_a_result_whose_digest_differs` : le worker dépose `b"x"` mais annonce le SHA-256 de `b"y"` → `None`.
  - `test_remote_fit_tries_worker_then_modal` : `offload.run` patché → `None`, `modal` absent → `fit(..., provider="worker,modal")` rend `None` sans exception ; avec `offload.run` qui rend un `run_job` valide → le résultat de `read_result`.
- [ ] **Step 2:** lancer → FAIL.
- [ ] **Step 3: Implémenter** `offload.run` (`trusted_workers` → dépôt → `enqueue_private` → sondage → lecture/contrôle → suppression ; `close_private` sur délai), le découpage des fournisseurs dans `remote.fit`/`plan`, et dans `analysis.py` la condition `planner_provider and …` (ligne ~1711) et `if provider:` dans `planner()` (ligne ~1523).
- [ ] **Step 4:** `python3 -m unittest discover -s tests` (venv NumPy) → PASS.
- [ ] **Step 5: Commit** `Compute 2.52: learned layer training and planner on trusted workers`.
