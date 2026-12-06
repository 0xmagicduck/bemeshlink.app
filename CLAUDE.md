# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

`AGENTS.md` holds the repository guidelines (style, tests, commits, push & deploy). Its rules apply here too. `CONTRIBUTING.md` is the full contributor guide (branches, commit subjects, versioning, PR template) and `docs/architecture.md` maps every module. The README, `CONTRIBUTING.md`, `CHANGELOG.md` and `deploy/digitalocean/README.md` are written in French; code, comments and commit messages are in English.

## Commands

Python 3.10+, standard library only for the core (`paho-mqtt`, `meshcore` and `pywebpush` are optional extras). There is no build step and no linter configured.

```bash
python3 -m unittest discover -s tests              # full suite (ci.yml runs it on 3.10–3.13 for PRs; pages.yml before publishing)
python3 -m unittest tests.test_clock               # one module
python3 -m unittest tests.test_clock.SomeCase.test_x   # one test
python3 -m meshinsight run --out site              # collect + analyze → site/index.html, index.en.html, report.json, …
python3 -m meshinsight analyze --out site          # re-analyze the local store without collecting
python3 -m meshinsight status                      # store statistics
python3 -m meshinsight serve                       # dashboard + JSON API (/api/v1, OpenAPI, MCP over HTTP) on :8081
python3 -m meshinsight mcp --report site/report.json   # MCP over stdio
```

Global options go **before** the subcommand: `--config config.json` (overrides `config.example.json`-style defaults from `config.py`), `--db data/mesh.db`, `--quiet`. `analyze --region-code <code>` runs one of the Belgian regional instances defined in `belgium-regions.json`.

`tests/test_wardrive_live.py` drives `tests/js/wardrive_live.mjs` with Node.js and is skipped when `node` is absent. `tests/test_i18n.py` fails if a dashboard string lacks a French translation in `web/fr.json` or if `fr.json` holds a dead key.

## Architecture

The pipeline is **sources → store → Analyzer → report dict → renderers**.

- **Ingest** (`sources/`, `decoder.py`, `store.py`): every adapter (CoreScope HTTP, MQTT, companion radio, JSONL) feeds raw hex into one SQLite store. `decoder.py` recomputes the MeshCore packet hash and rejects mismatches; one transmission becomes one packet plus N observations (one per observer, each with SNR/RSSI/path). Sources are deduplicated by hash and keep per-source cursors. `ed25519.py` verifies advert signatures in pure Python.
- **Analysis** (`analysis.py`, `Analyzer.run()`): the central orchestrator. It calls the specialised models (`resolve.py` probabilistic hop resolution over the propagation tree, `signal.py` fixed-effects SNR, `radio.py` censored radio model, `graph.py` topology, `clock.py` node clocks, `history.py` availability, `planner.py`, `coverage.py`, `prefixes.py`, `packets.py`, `wardrive.py`, `summary.py`) and assembles one large report dict. `persist()` writes scores, hourly baselines and resolver link memory back to the store, so results depend on accumulated history, not only the current window. Liveness is measured in observer *exposure*, not wall-clock time.
- **Output** (`cli.py: cmd_analyze`): stages every file in a temp dir and swaps it into `--out` atomically: `report.json`, French `index.html` and English `index.en.html`, `api*.html`, `openapi.json`, `alerts.json`, `history.json`, `packets.json`, PWA files.
- **Dashboard** (`render.py`, `web/`): `render.py` produces a self-contained HTML page by substituting `__JS__`, `__DATA__`, `__LEAFLET_JS__`, etc. into `web/index.html`. `web/js/NN-*.js` files are concatenated **in filename order** inside one IIFE (`bundle_js`), so the numeric prefix sets load order and all modules share one scope. Strings are translated via `tr(...)`; French is the default language, applied at render time from `fr.json`.
- **Serving** (`api.py`, `mcp.py`): read-only views over a published `report.json` (reloaded when the collector replaces it). The API also accepts wardriving uploads into a separate `wardrive.db`, which `analyze` picks up from beside `mesh.db`.
- **Bundled data**: terrain (`brussels-eudem.json`), clutter (`brussels-clutter.json`), Belgian boundaries/regions/population. `cmd_analyze` falls back to them only when the region is Brussels-sized and centred.

## Deployment

Two independent deployments, each with its own SQLite history:

- **GitHub Pages**: `.github/workflows/pages.yml` runs tests, then `run`, every 15 minutes and on pushes to `main` touching `meshinsight/`, `tests/`, `pyproject.toml` or the workflow. The store is carried between runs in the Actions cache.
- **DigitalOcean** (production, brumesh.arborisis.com): see `deploy/digitalocean/README.md`. A release archive is installed by `install.sh` into `/opt/brumesh/releases` with an atomic `current` symlink. Systemd timers handle collection, archives to Spaces, health checks and the regional instances (`regions.py`, `brumesh-region-api@.service`).

Keep `data/`, `site/`, `config.json` and `.env` out of commits.
