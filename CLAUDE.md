# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

`AGENTS.md` holds the repository guidelines (style, tests, commits, push & deploy). Its rules apply here too. `CONTRIBUTING.md` is the full contributor guide (branches, commit subjects, versioning, PR template) and `docs/architecture.md` maps every module. The README, `CONTRIBUTING.md`, `CHANGELOG.md` and `deploy/digitalocean/README.md` are written in French; code, comments and commit messages are in English.

## Commands

Python 3.10+, standard library only for the core. Optional extras in `pyproject.toml`: `mqtt` (paho-mqtt), `companion` (meshcore), `push` (pywebpush), `fast` (NumPy, SciPy, XGBoost) and `gpu` (the same plus CuPy). There is no build step and no linter configured.

```bash
python3 -m unittest discover -s tests              # full suite (ci.yml runs it on 3.10–3.13 for PRs; pages.yml before publishing)
python3 -m unittest tests.test_clock               # one module
python3 -m unittest tests.test_clock.SomeCase.test_x   # one test
python3 -m meshinsight run --out site              # collect + analyze → site/index.html, index.nl.html, index.en.html, report.json, …
python3 -m meshinsight analyze --out site          # re-analyze the local store without collecting
python3 -m meshinsight status                      # store statistics
python3 -m meshinsight serve                       # dashboard + JSON API (/api/v1, OpenAPI, MCP over HTTP) on :8081
python3 -m meshinsight mcp --report site/report.json   # MCP over stdio
```

Global options go **before** the subcommand: `--config config.json` (overrides the defaults in `config.py`, see `config.example.json`), `--db data/mesh.db`, `--quiet`. `analyze --region-code <code>` runs one of the Belgian regional instances defined in `belgium-regions.json`; `--observations-db` reads raw observations from a separate collector database (how regional instances share one store).

Other subcommands: `memory-rebuild` (recount the resolver's link memory), `learn-history` (replay stored days into the learned layer's link history), `wardrive-import` (MeshMapper exports), `snapshot` / `restore` (checksummed SQLite archives), `terrain` / `clutter` (cache elevation and LiDAR grids for a region), `backfill`, `mqtt`, `companion`, `import`, `push-keys`, and the private observers pilot (`companion --publish`, `private-ingest`, `private-compare`; off by default, `privobs.py`, data in a separate `private.db`). See `cli.py: main`.

Tests:
- `tests/test_wardrive_live.py` drives `tests/js/wardrive_live.mjs` with Node.js and is skipped when `node` is absent.
- `tests/test_fastgrid.py` and `tests/test_learnfast.py` compare the array engines with the pure Python reference; they skip without NumPy (and XGBoost for `test_learnfast`) and test the GPU only when CuPy finds one.
- `tests/test_i18n.py` fails if a dashboard string lacks a French translation in `web/fr.json`, if `fr.json` holds a dead key, or if `web/nl.json` (Dutch) does not hold exactly the same keys.
- Offline replays of a copied store must pass `now = max(observations.ts)`, or liveness and windows look empty.

Environment variables: `MESHINSIGHT_ACCEL` (`auto` | `gpu` | `cpu` | `off`), `MESHINSIGHT_GPU_LOCK` (file lock that serialises GPU maps across processes), `MESHINSIGHT_MCP_TOKEN`, `MESHINSIGHT_MQTT_PASSWORD`, `MESHINSIGHT_VAPID_*`, `MESHINSIGHT_WARDRIVE_KEYS`, `BEMESH_FEEDBACK` and `BEMESH_FEEDBACK_ADMIN_TOKEN` (ideas and bugs board).

## Architecture

The pipeline is **sources → store → Analyzer → report dict → renderers**.

- **Ingest** (`sources/`, `decoder.py`, `store.py`): every adapter (CoreScope HTTP, MQTT, companion radio, JSONL) feeds raw hex into one SQLite store. `decoder.py` recomputes the MeshCore packet hash and rejects mismatches; one transmission becomes one packet plus N observations (one per observer, each with SNR/RSSI/path). Sources are deduplicated by hash and keep per-source cursors. `ed25519.py` verifies advert signatures in pure Python.
- **Analysis** (`analysis.py`, `Analyzer.run()`): the central orchestrator. It calls the specialised models (`resolve.py` probabilistic hop resolution over the propagation tree, `signal.py` fixed-effects SNR, `radio.py` censored radio model, `graph.py` topology, `clock.py` node clocks, `history.py` availability, `planner.py` repeater placement weighted by residents from `population.py`, `coverage.py` reach maps, `prefixes.py`, `packets.py`, `wardrive.py`, `alerts.py`, `summary.py`, and `health.py`, the health score of the instance and of every Belgian region and province below it, small provinces borrowing from their region by Fay–Herriot shrinkage) and assembles one large report dict. `persist()` writes scores, hourly baselines, resolver link memory and the learned layer's link history back to the store, so results depend on accumulated history, not only the current window. Liveness is measured in observer *exposure*, not wall-clock time.
- **Propagation inputs**: `terrain.py` (elevation grid, single-edge diffraction) and `clutter.py` (buildings and trees, rooftop-to-street loss). `cmd_analyze` resolves the grids in this order: an explicit `--terrain` / `--clutter` or config path, `terrain.json` / `clutter.json` beside the database, the Belgian landscape grid (`landscape.py`, `belgium-landscape.json.gz` beside the database or the collector database; built on the server, not committed), then the bundled Brussels grids (`brussels-eudem.json`, `brussels-clutter.json`) only when the region is Brussels-sized and centred.
- **Learned layer** (`learn.py`, `ml.py`): boosted trees on the residual of the censored radio model, trained on the stored link history. MeshMapper discoveries (`wardrive.device_links`) train a second stage on street links, gated on receiver height so repeater links are untouched (`street_stage`); wardriving pings decide whether handhelds get the layer. `ml.py` is a pure Python histogram GBDT.
- **Array engines** (`accel.py`, `fastgrid.py`, `learnfast.py`): optional NumPy/CuPy/XGBoost versions of the hot paths (coverage maps, planner, learned-layer posteriors and trees). `accel.backend()` returns `None` when the extras are absent, and every caller keeps its pure Python path, which is the reference: an array path must reproduce its numbers (the terrain kernel is compiled without FMA contraction for that reason). GitHub Pages runs pure Python. `report.json` → `meta.compute` records the engine used.
- **Output** (`cli.py: cmd_analyze`): stages every file in a temp dir and swaps it into `--out` atomically: `report.json`, `dashboard.json` (the slim view the page embeds and `87-live.js` reloads, `render.py: dashboard_view`), French `index.html`, Dutch `index.nl.html` and English `index.en.html`, `api*.html`, `openapi.json`, `alerts.json`, `history.json`, `packets.json`, PWA files.
- **Dashboard** (`render.py`, `web/`): `render.py` produces a self-contained HTML page by substituting `__JS__`, `__DATA__`, `__LEAFLET_JS__`, etc. into `web/index.html`. `web/js/NN-*.js` files are concatenated **in filename order** inside one IIFE (`bundle_js`), so the numeric prefix sets load order and all modules share one scope. Strings are translated via `tr(...)`; French is the default language, applied at render time from `fr.json`. `directory.py` renders the Belgian directory page (`web/belgium.*`).
- **Serving** (`api.py`, `mcp.py`): read-only views over a published `report.json` (reloaded when the collector replaces it). The API also accepts wardriving uploads (MeshMapper Custom API and the browser client in `65-wardrive-live.js`) into a separate `wardrive.db`, which `analyze` picks up from beside `mesh.db`.
- **Ideas and bugs board** (`feedback.py`, `web/feedback.*`): `serve --feedback-db` serves `/idees` and `/ideas` plus `/api/v1/feedback`; visitors post, vote and comment without an account, the owner answers and moderates with a bearer token. Off by default (`BEMESH_FEEDBACK=1` on the home origin).
- **Bundled data**: terrain, clutter, Belgian boundaries/regions (`belgium.py`) and population (`belgium-population.json.gz`, built by `scripts/build_population.py`).

## Deployment

Two independent deployments, each with its own SQLite history:

- **GitHub Pages**: `.github/workflows/pages.yml` runs tests, then `run`, every 15 minutes and on pushes to `main` touching `meshinsight/`, `tests/`, `pyproject.toml` or the workflow. The store is carried between runs in the Actions cache.
- **Production** (`bemeshlink.app`): the home origin (`brumesh-origin` container, `deploy/home/start.sh`) runs the national dashboard behind Cloudflare Tunnel. Nothing runs on DigitalOcean any more: PostgreSQL 17 and Garage (S3, public at `s3.bemeshlink.app` for scan uploads and community workers) run beside it from `deploy/home/storage/` on an SSD mirror, with nightly backups to a local disk and the NAS. See `deploy/home/README.md`.
  - `deploy/digitalocean/` and `deploy/doks/` stay only for code the home image still imports (`spaces.py`, `runtime.py`); their Terraform, systemd and Kubernetes parts are history.

`main` is protected: changes land through a pull request with green CI (see `CONTRIBUTING.md`). Keep `data/`, `site/`, `config.json`, `.env` and Terraform state out of commits.
