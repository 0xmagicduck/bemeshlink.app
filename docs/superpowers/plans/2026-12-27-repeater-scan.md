# Repeater scan Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the owner of a repeater photographs it with a phone, and its real 3D model takes the place of the common one on the map.

**Architecture:** the browser sends photos to the origin. A job of the origin places the cameras (COLMAP), removes the background (BiRefNet lite, ONNX) and queues an anonymous set of black and white outlines. A community worker returns a shape. The job paints it from the photos, compares it with pictures kept aside, then writes the file that the map and the pages read.

**Tech Stack:** pycolmap, onnxruntime and Pillow behind the `scan` extra; NumPy, SciPy and Numba in the kernel; WebGL 2 in the map; plain JavaScript in the scanner page.

**Spec:** `docs/superpowers/specs/2026-12-27-repeater-scan-design.md`

## Global Constraints

- Everything in `AGENTS.md`. Version 2.88.0, entry at the top of `CHANGELOG.md` (French).
- Off by default: `"repeaters": {"enabled": false, "scans": false}`.
- A worker receives outlines and cameras: no picture, key, name, place, date, nor which photos were kept back.
- No byte from a worker is ever served.
- Photos are erased once the model is published, 48 h after a refusal, or 48 h after the last photo of a scan never sent.
- `meshinsight/repeatermesh.py` imports nothing from the project: its bytes are the kernel's identity.
- Nothing that names a node goes in `vendor/`. The application stays under 350 KB gzip.

## Interfaces

```python
# meshinsight/repeatermesh.py (the kernel; NumPy, SciPy, Numba)
run_job(payload: bytes, cancelled=lambda: False) -> bytes
pack(views, lo, hi, colour=True) -> bytes; unpack(data) -> (views, lo, hi)
shape(answer: bytes, views, lo, hi) -> (points, faces)        # the origin's part: checked cell by cell

# meshinsight/scanpaint.py (the origin; NumPy, SciPy, Numba): a volunteer cannot draw nor write anything on a model
skin(points, faces, views, lo, hi) -> (uv, texture)

# meshinsight/scanprep.py (the origin; pycolmap, onnxruntime, Pillow)
prepare(files: list[Path], model: Path, work: Path, say) -> tuple[bytes, bytes, bytes]      # (the cut-outs, their outlines for the worker, the cut-outs for the check)
accept(raw: bytes, held: bytes, cut: bytes) -> tuple[bytes, dict]                   # (the published file, its marks)
class Redo(Exception): code, details      # few, lost, nothing, background, round, small
class Refused(ValueError)

# meshinsight/compute/mesh.py (the queue, standard library)
CATEGORY = "repeater-mesh-v1"; KERNEL
enqueue(store, spaces, job, payload) -> str; collect(store, spaces, job) -> tuple[str, bytes | None]
settle(store, spaces, job, ok, reason=None); drop(store, spaces, job, reason)

# meshinsight/scans.py (the state of the scans and the job, standard library)
class Scans(store, bucket, queue=None, clock)       # store: the one of repeaters.py; queue: (compute store, its bucket)
    add, remove, send, discard, mine, drop_model    # its owner
    models() -> {key: id}; model(key); file(id)     # everybody: repeaters.py says of which keys
    sweep(); forget(db, key, now)                   # the clock, and a claim that ends
class Maker(scans, network).run()                   # one run of the job `scans`: scanprep.py works in a process of its own
```

| Request (under `/api/v1/repeaters`) | Who | Answer |
|---|---|---|
| `GET /<key>/scan` | owner | `{"state", "updated", "note": {"code", ...} or null, "ahead", "photos": [n, ...], "limits": {"least": 24, "most": 90, "bytes": 4194304}, "model": {"url", "created"} or null}` |
| `POST /<key>/scan/<n>` (JPEG body) | owner | `{"n"}`; metadata removed before storage, the same number replaces the photo |
| `DELETE /<key>/scan/<n>` | owner | `{"ok": true}` |
| `POST /<key>/scan/send` | owner | the scan, state `sent`; 409 under 24 photos, 429 after six times in a day |
| `DELETE /<key>/scan`, `DELETE /<key>/model` | owner | `{"ok": true}` |
| `GET /models` | anyone | `{"models": {"<key>": "/api/v1/repeaters/models/<id>"}}`, without hidden nor reported ones |
| `GET /models/<id>` | anyone | the file, `application/octet-stream`; 404 once hidden, reported or replaced |

One scan at a time for a repeater. States: `open` → `sent` → `preparing` → `building` → `live`, or `redo` with a note (photos kept 48 h, more can be added, then `send` again). Notes: `few`, `lost`, `nothing`, `background`, `round` (with the two photos on either side of the gap), `small`, `poor` (the model does not look like the photos), `trouble` (our fault, after three attempts).

The file of a model (deflated, little endian): `"BMLOWN"`, uint16 version 1, uint16 points, uint16 triangles, float32 half, height, wide, tip x, tip y, uint32 bytes of the JPEG; points of 16 bytes (int16×4 position / half, int8×4 normal, uint16×2 u v, v = 0 on the top row); triangles uint16×3 counter-clockwise from outside; the JPEG. z = 0 at its foot, (0, 0) the middle of the mast, height in units of the scan (it has no scale).

## Review Focus

1. The phone locks, the tab closes or the network drops in the middle of a tour: the photos already sent are still there, and the page goes on from them.
2. A deploy stops the job in the middle of a scan: the scan goes on at the next run, without using up an attempt.
3. No worker comes for hours: the origin builds the model itself.
4. A worker returns a model of something else, a huge archive or numbers out of bounds: refused, never published, never a crash of the job.
5. The repeater is released, erased, hidden or reported while its scan is being prepared: nothing of it is published.

---

### Task 1: the kernel and the origin's part (lead)

**Files:** Create `meshinsight/repeatermesh.py`, `meshinsight/scanprep.py`; Modify `pyproject.toml` (extra `scan`); Test `tests/test_repeatermesh.py`.

- [ ] Synthetic views of a known object (a box, a thin rod, a mast) drawn by the test: outline over 0.9, the rod kept, the mast cut; refusals (few sides, numbers out of bounds, another object); the file read back by the reader of the map.

### Task 2: the queue

**Files:** `compute-queue.patch` of the research, without its stub; `meshinsight/compute/mesh.py`, `store.py`, `service.py`, `worker.py`, `deploy/compute/Dockerfile`, texts of the community pages; Test `tests/test_compute_mesh.py`.

- [ ] The kernel runs on the processor: every worker with Numba may take it, with a graphics card or not. `NEEDS = {"memory_mb": 1536}`, `RUNTIME = 900`, `POINTS = 100`.

### Task 3: the map

**Files:** `frontend/src/lib/engines/gl.js`, `scanned.js`, `depth.js`, `raised.js`; `meshinsight/render.py`, `cli.py`; the rebuilt `meshinsight/web/app/depth.js`; a small `web/model.js` for the pages; Tests in `frontend`.

- [ ] A scanned repeater keeps its usual foot, mast and state band, and wears its own model above. Everything else is drawn as before.

### Task 4: the scans' service and job

**Files:** Create `meshinsight/scans.py`; Modify `repeaters.py`, `cli.py` (`scans`), `deploy/home/run.py`, `deploy/doks/Dockerfile` (extra and network), `deploy/vps/backup.sh`, `config.py`; Test `tests/test_scans.py`.

### Task 5: the scanner

**Files:** `meshinsight/web/repeater.html`, `scanner.js`, `repeater.css`, the two dictionaries; Tests in `tests/js/` and a browser run.

- [ ] Camera tour with a ring of angles, blurred and doubled pictures refused, photos and video imported, sending that survives a lost network, the state of the model, the model shown.

### Task 6: where the model shows, texts, version

**Files:** `pages.py`, `NodeSheet.tsx`, privacy pages, guides, `CHANGELOG.md`, versions.
