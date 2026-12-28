# AGENTS.md

Instructions for coding agents, whatever the tool. `CLAUDE.md` only imports this file: edit here.

<!-- bmad:context -->
<!-- Verified 2026-12-18 against 8a515ea. Managed by bmad-project-context; edits inside this block are replaced on refresh. Keep anything you want preserved outside the markers. -->

## BeMeshLink (`meshinsight`)

Collects raw MeshCore packets and turns them into the health dashboard of the Belgian mesh (https://bemeshlink.app). Python 3.10+, standard library only in the core, SQLite locally and PostgreSQL in production, a React dashboard compiled into one HTML page that `render.py` fills with the report. The pipeline is sources → store → `Analyzer` → report dict → renderers. `docs/architecture.md` maps every module and `CONTRIBUTING.md` is the full contributor guide (both in French); `README.md` explains the modelling choices.

## Policy

- Never push to `main`: it is protected. Branch from a freshly fetched `origin/main` as `<area>/<short-topic>` (`fix/`, `perf/`, `deploy/`, `docs/`, `chore/`, `experiment/`, or a domain such as `wardrive/`) and open a pull request; the five required checks (`tests (Python 3.10)` to `3.13`, `package`) must be green.
- Finish a change by committing it, pushing the branch and opening the pull request. Never merge it unless asked: every push to `main` deploys production (`deploy.yml` rebuilds the image and restarts the origin on the VPS). After a merge, check the `deploy` run and the live site.
- `main` moves often: `git fetch origin && git rebase origin/main` before pushing, and never force-push over someone else's work.
- Never commit `data/`, `site/`, `config.json`, `.env`, `*.tfstate` or `*.tfplan`. Start local configuration from `config.example.json`.
- Never add a third-party dependency to the core. Put it behind an optional extra in `pyproject.toml`, import it lazily and keep a pure Python fallback: the tests and CI run with no extra installed.
- Write code, comments, docstrings, commit messages and pull request titles in English. Write the README, the guides (`CONTRIBUTING.md`, `docs/`, `deploy/*/README.md`) and `CHANGELOG.md` in French.
- A versioned change bumps the version in both `meshinsight/__init__.py` and `pyproject.toml` (CI fails when they differ) and adds an entry at the top of `CHANGELOG.md`: minor for a feature or changed published figures, patch for a fix, major only for an incompatible `schema_version`. Docs, CI and deploy-only changes take no version.
- Treat `report.json` as a public contract (dashboard, API, MCP read it): adding a field is safe; renaming or removing one means adapting every reader and saying so in the pull request.

## Where things are

- Every subcommand: `meshinsight/cli.py: main`. Orchestrator: `meshinsight/analysis.py: Analyzer.run()`, then `persist()`.
- Dashboard: sources in `frontend/src/`, compiled page `meshinsight/web/app/index.html`, filled by `meshinsight/render.py`. Adding a view? Follow the steps in `docs/architecture.md`, section « Le tableau de bord ». Changing its look? Read `DESIGN.md`.
- API and MCP: `meshinsight/api.py`, `meshinsight/mcp.py`. Community compute: `meshinsight/compute/`, `deploy/compute/`.
- Home Assistant integration: `custom_components/bemeshlink/`, `blueprints/` and `hacs.json` (HACS imposes these places), guide and test command in `docs/home-assistant.md`. It reads the public API only, shares no code with `meshinsight`, and carries its own version in `manifest.json`.
- `bbs/` is a separate service (deployed by `deploy/bbs/`): share no code or data between it and `meshinsight`.
- Production runs on a VPS described in `deploy/vps/README.md` (PlanetScale PostgreSQL, R2, Cloudflare Tunnel), started by `deploy/home/` (launcher and configuration, see its README); the GPU worker and the BBS stay on the home server. Do not extend the Terraform, systemd and Kubernetes parts of `deploy/digitalocean/` and `deploy/doks/`, which are history; those folders stay for what the home image and workflows still use (`spaces.py`, `runtime.py`, `Dockerfile`, `smoke.py`, the Modal apps, the Pages redirect).
- Environment variables (`MESHINSIGHT_*`, `BEMESH_*`): documented in `README.md` and `deploy/home/README.md`.

## Running and verifying

- Test with `python3 scripts/run_tests.py` (unittest, not pytest; one process per test module, as CI does; `python3 -m unittest discover -s tests` runs the same tests in one process). The full suite takes two to three minutes: run one module while iterating (`python3 -m unittest tests.test_clock`) and the whole suite before pushing.
- Lint with `ruff check` (pyflakes rules only, configured in `pyproject.toml`); CI runs it. There is no formatter: do not reformat code you are not changing. The only build step is the dashboard's (below).
- Put global options before the subcommand: `python3 -m meshinsight --config config.json --db data/mesh.db analyze --out site`.
- `python3 -m meshinsight run --out site` collects then analyzes; `analyze --out site` rebuilds from the local store without collecting; `serve` serves the dashboard and the API on :8081.
- View the built page over HTTP (`python3 -m http.server -d site 8000`): the map does not load from `file://`.
- A green local run may have skipped tests: `tests/test_wardrive_live.py` needs Node.js, `tests/test_fastgrid.py` and `tests/test_learnfast.py` need NumPy (and XGBoost), and the GPU is tested only when CuPy finds one.
- `tests/test_i18n.py` fails when a dashboard string lacks a translation in `web/fr.json`, when `fr.json` holds a dead key, or when `web/nl.json` does not hold exactly the same keys.
- Replaying a copied store offline? Pass `now = max(observations.ts)`, or liveness and windows look empty.

## Conventions that differ from defaults

- Python: four spaces, `snake_case`, `from __future__ import annotations`, a module docstring saying what the module computes and where its data comes from. Comments explain why, not what.
- Dashboard: React 19, TypeScript strict, Tailwind 4, two spaces, `camelCase`. `frontend/src/app/` holds the shell, hash router and view registry, `design/` the tokens and shared components, `views/<view>/` one folder per view, `lib/` data, `tr()` and the map engines.
- `frontend/src/lib/logic/` stays pure JavaScript (no JSX, no TypeScript, no React, JSDoc types allowed): the Python tests run these modules under Node through `tests/js/*.mjs`.
- Change the dashboard with `npm --prefix frontend test`, then `npm --prefix frontend run build` and commit the rebuilt `meshinsight/web/app/` (the page and the 3D map script), `meshinsight/web/channels.js` and `meshinsight/web/model.js` with the sources (CI fails when they differ from a fresh build; pip and the Python jobs need no Node.js). `npm --prefix frontend run size` must stay under 350 KB gzip.
- Keep the page free of third parties: CSS and the report inline; the app with its translations, the fonts and the two heavy grids (`render.py: PARTS`) in `vendor/` beside it, named by their content and loaded as classic scripts, so the page also opens from a file and offline; MapLibre and PMTiles from `vendor/` too; no external resource except map tiles. Nothing that names a node may go in a `vendor/` file: they are cached for a year.
- Pass every visible string through `tr(...)` and add its translations to `web/fr.json` and `web/nl.json`.
- Times are Unix seconds (UTC) everywhere. Never read the wall clock in a computation: the analyzer receives `now`.
- Measure liveness in observer exposure, not wall-clock hours: a repeater is not down because the observer that heard it went silent.
- The pure Python path is the reference. An array engine (`accel.py`, `fastgrid.py`, `learnfast.py`, `forestfast.py`, `radiofast.py`) must reproduce its numbers, and every caller keeps the pure path for when `accel.backend()` returns `None`.
- Results depend on accumulated history, not only on the current window: `persist()` writes scores, hourly baselines, link memory and the learned layer's link history back to the store.
- Tests use no network: real packets from `tests/fixtures/` or seeded synthetic data (`random.Random(42)`). A bug fix comes with a test that failed before it; a change to decoding, liveness, topology, score or rendering comes with a focused regression test.
- Commit subjects: English, present tense, no final period, about 72 characters, naming the area and the behaviour; `<Area> <version>: <summary>` for a versioned change (`Wardrive 2.12: wardrive from the browser, without MeshMapper`). The body says why, and gives a before/after measure when published figures change.
- Pull requests: fill in the template (`## Summary`, `## Checks`), link the issue, add screenshots (light and dark) for a visible dashboard change.

<!-- /bmad:context -->
