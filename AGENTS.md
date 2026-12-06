# Repository Guidelines

The full contributor guide is `CONTRIBUTING.md` (in French); `docs/architecture.md` maps every module. This file is the short version for coding agents.

## Project Structure & Module Organization

`meshinsight/` collects raw MeshCore packets and turns them into a health dashboard for the Brussels mesh. Source adapters live in `meshinsight/sources/`, packet decoding in `decoder.py`, SQLite persistence in `store.py`, and report generation in `analysis.py` and `render.py`. Edit dashboard JavaScript and CSS in `meshinsight/web/`, which also contains vendored Leaflet assets. Tests and packet fixtures live in `tests/` and `tests/fixtures/`. Look in `scripts/` for local automation, `deploy/` for deployment files, `.github/workflows/pages.yml` for GitHub Pages publishing and `.github/workflows/ci.yml` for the pull request checks.

## Build, Test, and Development Commands

Run these commands from the repository root with Python 3.10 or later. The core uses the standard library.

- `python3 -m meshinsight run --out site` collects packets and builds `site/index.html` and `site/report.json`.
- `python3 -m meshinsight analyze --out site` rebuilds the dashboard from the local SQLite store.
- `python3 -m http.server -d site 8000` serves the dashboard locally so the map can load its tiles.
- `python3 -m unittest discover -s tests` runs the full suite, as in the Pages workflow.

## Coding Style & Naming Conventions

Use four spaces and `snake_case` for Python functions, variables, and modules. Use two spaces in dashboard JavaScript and CSS, and `camelCase` for JavaScript functions. Keep the dashboard compatible with the Python renderer, which embeds its assets directly in the HTML.

## Testing Guidelines

Use `unittest.TestCase` with `test_*.py` files and descriptive `test_*` methods. Use packet fixtures or seeded synthetic data so tests run without live feeds. Add focused regression cases for changes to decoding, liveness, topology, or rendering. The Pages workflow requires the suite to pass before publishing.

## Commit & Pull Request Guidelines

Follow Git history with descriptive subjects that name the affected area and behavior. Use the commit body to explain the motivation and impact of broader changes. Name branches `<area>/<short-topic>` (`fix/`, `perf/`, `deploy/`, `docs/`, `chore/`, `experiment/`, or a domain such as `wardrive/`). Versioned changes use the subject `<Area> <version>: <summary>` (for example `Wardrive 2.12: wardrive from the browser, without MeshMapper`), bump the version in both `meshinsight/__init__.py` and `pyproject.toml` (minor for a feature or changed published figures, patch for a fix, major only for an incompatible `schema_version`), and add an entry at the top of `CHANGELOG.md`. In pull requests, fill in the template: summarize behavior changes under `## Summary`, report checks run under `## Checks`, link related issues when available, and include screenshots for visible dashboard changes.

## Local Configuration

Start from `config.example.json` and pass local overrides with `--config config.json` before the subcommand. Keep credentials, the generated `site/` directory, and the local `data/` store out of commits.

## Push & Deployment

Finish every repository change by committing and pushing it to GitHub, deploying it to production, and verifying the live site. Follow `deploy/digitalocean/README.md` for the DigitalOcean release and check the GitHub Pages workflow triggered by the push to `main`.
