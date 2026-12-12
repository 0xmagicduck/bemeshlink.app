# Street scan sur GPU de confiance (étape c) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** la reconstruction d'une marche (étapes 2 à 5 de `recon.py`, après le flou fait à la maison) tourne sur un worker GPU de confiance, puis Modal, puis la carte maison ; et le propriétaire peut marquer un worker « de confiance » depuis `/admin`.

**Architecture:** même mécanisme que l'étape b (`compute/offload.py`, tâche `public=0`, entrée et résultat dans le Space privé). `recon.py` (environnement torch, sans accès à la file) appelle une commande `python -m meshinsight.compute offload` lancée par l'interpréteur du site, comme il appelle déjà Modal par un sous-processus. Le worker GPU qui a gsplat et pycolmap exécute `recon.run_job`, la fonction de Modal.

**Spec:** `docs/superpowers/specs/2026-12-12-compute-dispatch-design.md` (section « Étape c »)

## Global Constraints

- Branche `feat/compute-recon` empilée sur `feat/compute-offload` (#70), worktree `../brumesh-insight-recon`.
- Version 2.53.0, CHANGELOG en français, commit `Compute 2.53: …`.
- Catégorie `street-recon-v1` : `resource='gpu'`, `needs={"gpu_memory_mb": 20000}` (profil `hd`), priorité 5, `runtime` 3000 (le `timeout` de la fonction Modal).
- `MAX_PRIVATE` passe à 512 Mo (90 photos × 4 Mo = 360 Mo d'entrée ; 3 M splats × 32 o ≈ 96 Mo de résultat). `offload.run` refuse une charge plus grosse sans rien déposer.
- Le flou reste à la maison : seules les copies floutées partent (format `recon.job` inchangé).
- Le site ne lit du résultat que `RESULT_FILES` (`recon._members`, inchangé).

## Review Focus

1. Un bénévole ne peut pas se marquer de confiance (route admin seulement, secret propriétaire) ; `trust` sur un worker révoqué → 404. Test en Tâche 1.
2. Passer un worker en bénévole coupe ses tâches privées en cours (comme `suspend`). Test en Tâche 1.
3. Charge > `MAX_PRIVATE` : `offload.run` rend None sans dépôt ni tâche. Test en Tâche 2.
4. Un worker sans gsplat/pycolmap n'annonce pas `street-recon-v1`. Test en Tâche 3.
5. `--remote worker,modal` : échec du worker → Modal ; échec des deux → reconstruction locale (ou `remote-failed` avec `--require-remote`). Test en Tâche 4.

---

### Task 1: Marquer un worker de confiance depuis `/admin`

**Files:** `meshinsight/compute/store.py` (`control`), `meshinsight/web/compute-admin.js`, test `tests/test_compute.py`.

**Interfaces — Produces:** actions `control("trust", worker_id, None)` et `control("distrust", worker_id, None)` : `UPDATE workers SET trust=…`, audit ; `distrust` expire les baux en cours des tâches `public=0` de ce worker. Bouton dans l'unité worker : « Marquer de confiance » / « Repasser en bénévole » avec confirmation.

- [ ] Tests qui échouent : `test_owner_marks_a_worker_trusted_then_volunteer_again` (enroll → `trust` → reçoit une tâche privée ; `distrust` → la tâche en cours repart en file et il n'en reçoit plus ; audit contient `trust` et `distrust`) ; `test_trust_refuses_a_revoked_worker` (404).
- [ ] Implémenter, tests compute → PASS, commit `Compute: the owner marks a worker trusted in /admin`.

### Task 2: Charges privées jusqu'à 512 Mo

**Files:** `meshinsight/compute/store.py` (`MAX_PRIVATE`), `meshinsight/compute/offload.py`, test `tests/test_compute.py`.

- [ ] Test qui échoue `test_offload_refuses_a_payload_above_the_limit` (patch `offload.MAX_PRIVATE` à 4 octets → None, aucun objet, aucune tâche).
- [ ] Implémenter, commit `Compute: private payloads up to 512 MB, checked before upload`.

### Task 3: Le worker exécute `street-recon-v1`

**Files:** `meshinsight/compute/worker.py`, `meshinsight/recon.py` (`run_job(payload, log=None, where="modal")`), test `tests/test_compute.py`.

**Interfaces — Produces:** `OFFLOAD["street-recon-v1"] = ("recon", "run_job")` (module, fonction ; les deux autres deviennent `("remote", …)`) ; `recon_ready() -> bool` (`importlib.util.find_spec` de `gsplat` et `pycolmap`) ; annonce si `resource == "gpu"` et `recon_ready()`. Le worker appelle `run_job(raw, where="worker")`.

- [ ] Tests qui échouent : `test_gpu_worker_announces_street_recon_only_with_its_libraries` ; `test_recon_job_reports_where_it_ran` (`recon.run_job` avec `reconstruct` patché, `where="worker"` → `compute.where == "worker"`).
- [ ] Implémenter, commit `Compute: GPU workers with gsplat and pycolmap reconstruct street scans`.

### Task 4: `recon.py --remote worker,modal` et `python -m meshinsight.compute offload`

**Files:** `meshinsight/compute/__main__.py` (sous-commande `offload`), `meshinsight/recon.py` (`remote()` par fournisseur, options `--remote`, `--offload-python`, `--offload-root`), test `tests/test_recon_remote.py`, version, CHANGELOG, `deploy/compute/README.md`.

**Interfaces — Produces:**
- `python -m meshinsight.compute offload CATEGORY JOB OUT --resource R --runtime S --priority P [--gpu-memory-mb N]` : lit JOB, `offload.run`, écrit OUT ; code 0 si résultat, 1 sinon.
- `recon.remote(work, blurred, positions, opts, provider="modal", …)` : `provider` ∈ {`modal`, `worker`} ; pour `worker`, la commande ci-dessus lancée par `--offload-python` (défaut `sys.executable`) avec `cwd=--offload-root` (défaut : dossier parent de `meshinsight/`).
- `--remote` accepte `modal`, `worker` ou `worker,modal` ; `compute.where` vaut le fournisseur qui a réussi.

- [ ] Tests qui échouent dans `test_recon_remote.py` : `test_worker_then_modal_then_local` (sous-processus simulés : worker en échec → Modal OK, `where == "modal"` ; tous deux en échec → `reconstruct` local) ; `test_offload_cli_writes_the_result` (`offload.run` patché).
- [ ] Implémenter ; CHANGELOG 2.53.0 (marquage de confiance dans `/admin`, street scan sur GPU de confiance, limite 512 Mo, `reconstruct_timeout_s` à relever si `worker,modal`) ; suite complète → PASS ; commit `Compute 2.53: street scans reconstructed on trusted GPU workers`.

### Task 5: Image `worker-recon`

**Files:** `deploy/compute/Dockerfile` (stage `recon` : `nvidia/cuda:12.4.1-devel-ubuntu22.04` + Python 3.11, mêmes paquets que `deploy/digitalocean/modal_scan.py`, `TORCH_CUDA_ARCH_LIST` étendu à 7.5 et 8.9 pour les cartes grand public), `deploy/compute/compose.recon.yaml` (`mem_limit: 32g`, 1 slot), `deploy/compute/README.md` (section « Worker de reconstruction »).

- [ ] `docker build --target recon` non exécutable ici : le noter dans la PR. Vérifier seulement la syntaxe (`docker compose -f … config` si Docker est présent).
- [ ] Commit `Deploy: worker-recon image for trusted GPU workers`.
