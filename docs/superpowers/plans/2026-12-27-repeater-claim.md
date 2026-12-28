# Repeater claim and spec sheet Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the owner of a repeater proves it is theirs with one signed advert, without an account, and describes it on a page of the site.

**Architecture:** the proof already exists (`privacy.py`, page `/noeud`): it gains an action, `claim`, and a lasting `owners` table beside the packets. A new service, `repeaters.py`, modelled on `images.py`, keeps the sheets in its own store and serves the page and the API. Ownership is the only source of truth: a sheet without an owner is swept away.

**Tech Stack:** Python standard library, SQLite or PostgreSQL through `database.py`, plain HTML/CSS/JS pages like `web/images.*`, React for one block of the node sheet.

**Spec:** `docs/superpowers/specs/2026-12-27-repeater-scan-design.md`

## Global Constraints

- Everything in `AGENTS.md`. Version 2.87.0 in `meshinsight/__init__.py` and `pyproject.toml`, entry at the top of `CHANGELOG.md` (French).
- Off by default: `config.py` gains `"repeaters": {"enabled": False}`; nothing links to the page while it is off.
- Addresses: `/mon-repeteur` (fr), `/mijn-repeater` (nl), `/my-repeater` (en); API prefix `/api/v1/repeaters`.
- Tokens travel in `Authorization: Bearer`, never in an address. Only their SHA-256 is stored.
- The sheet is for display: never in `report.json`, the analysis, the radio model or the score.
- A hidden node (`Blocklist`) shows nothing and cannot be described.
- The application stays under 350 KB gzip (`npm --prefix frontend run size`).
- Visible strings: French in `fr.json`, Dutch in `nl.json`, same keys in both.

## Interfaces

```python
# privacy.py
ACTIONS = ("hide", "show", "export", "erase", "claim")
code_in(name: str) -> str | None          # the code a name carries: any case, alone or inside a longer name; "BML-REPEATER" carries none
owns(conn, key: str, token: str) -> bool
owner_since(conn, key: str) -> float | None
disown(conn, key: str, token: str | None = None) -> bool
CLAIMED_TYPES = (2, 3)                    # repeater, room; None (never heard) is accepted

# repeaters.py
class Repeaters(path, store_path, blocklist, cfg, token="", brand="BeMeshLink", origin="", alert=None)
    is_route(path) -> bool; serve(handler, path, head=False); sweep(now=None)
    public(key: str, lang: str) -> dict       # what everybody may see; pages.py calls it too
clean_sheet(body: dict) -> dict                # ValueError with an English message
rows(sheet: dict, lang: str) -> list[list[str]]  # [[label, value], ...] in the language asked
```

| Request | Who | Answer |
|---|---|---|
| `GET /api/v1/repeaters/<key>?lang=fr` | anyone | `{"key", "claimed": bool, "sheet": {...} or null, "rows": [[label, value]], "updated": ts or null}`; a hidden or unknown key answers like an unclaimed one |
| `GET /api/v1/repeaters/<key>/mine` | owner | the same with `"since"`, `"state"` (live, reported, checked) and `"name"`; 401 otherwise |
| `POST /api/v1/repeaters/<key>/sheet` | owner | the sheet as kept; every field empty removes it |
| `DELETE /api/v1/repeaters/<key>` | owner | gives the repeater up: `{"ok": true}` |
| `POST /api/v1/repeaters/<key>/report` `{text, lang}` | anyone, 5 a minute per network | hides the sheet, tells the publisher; 409 when already checked |
| `POST /api/v1/repeaters/<key>/restore?updated=<date>` | publisher's token | state `checked`; 409 with the current text and its date when it is not the one read |

Claiming uses the existing `POST /api/v1/privacy/requests {"key", "action": "claim"}` and `GET /api/v1/privacy/requests/<id>`; the token it returns becomes the owner's token once the advert is heard.

Sheet fields: `hardware` (text, 60), `antenna` (text, 60), `gain` (dBi, -10 to 30, one decimal), `height` (metres above the ground, 0 to 400, one decimal), `power` (dBm, 0 to 40, whole), `supply` (`mains`, `solar`, `battery`, `poe`, `other`), `notes` (text, 280, may hold line breaks). An empty field is absent.

Table (schema `repeaters`): `sheets(pubkey PRIMARY KEY, sheet TEXT, updated REAL, state TEXT DEFAULT 'live', report TEXT DEFAULT '')`. An edit after a report keeps the state `reported`; an edit of a `checked` sheet goes back to `live`.

## Review Focus

1. A code typed on a phone in lower case, with a space before it or beside the old name: it must prove the claim and never be published as a name.
2. The same repeater claimed by a second person who holds the radio: the first token stops working at once.
3. A node hidden or erased from `/noeud` after its owner described it: the sheet disappears from every public answer at once and from the store within a minute.
4. The database of production, where the first two privacy tables exist already: `owners` must be created there too.
5. A browser that refuses storage, or a second device: the private link must be enough to come back.

---

### Task 1: the claim in `privacy.py`

**Files:** Modify `meshinsight/privacy.py`, `meshinsight/store.py`, `meshinsight/sources/meshcore_map.py`, `meshinsight/mynode.py`, `meshinsight/cli.py` (export), `meshinsight/web/compute-admin.js`; Test `tests/test_privacy_claim.py`.

- [ ] Tests: a signed advert named by the code, by the code in lower case, or by `Toit BML-XXXXXXXX`, creates the owner and publishes no such name; a forged one does not; `owns` accepts the claim's token only; a second proof replaces the first; `purge` 31 days later keeps the owner; `erase` and `disown` remove it; `export` gives `since` and never the hash; `ensure` creates `owners` on PostgreSQL when the two older tables exist; claiming a companion (type 1) answers 400.
- [ ] Implement, run `python3 -m unittest tests.test_privacy_claim tests.test_privacy_block`, commit.

### Task 2: the service

**Files:** Create `meshinsight/repeaters.py`; Modify `meshinsight/api.py`, `meshinsight/cli.py` (`serve --repeaters-db`, `node export`), `meshinsight/database.py`, `meshinsight/config.py`, `config.example.json`, `deploy/home/run.py`, `deploy/doks/runtime.py`, `deploy/digitalocean/mesh.caddy`, `meshinsight/archive.py` if it lists stores; Test `tests/test_repeaters.py`.

- [ ] Tests: every row of the table above, over a real server like `tests/test_images.py`; `clean_sheet` limits and types; the sweep; a hidden key; state after an edit; the addresses in Caddy.
- [ ] Implement, run the module and `tests.test_deploy tests.test_deploy_doks tests.test_resilience`, commit.

### Task 3: the page

**Files:** Create `meshinsight/web/repeater.html`, `repeater.css`, `repeater.js`, `repeater.fr.json`, `repeater.nl.json`; Modify `meshinsight/render.py` (`render_repeater(lang, cfg, brand, origin)`), `web/node.html` (a link); Test in `tests/test_repeaters.py`.

- [ ] Steps: find (name or key, prefilled by `#key=`), prove (the code, the three gestures, live state, "send it again" after two minutes), describe (the sheet), then "Continue on your phone" (the private link `#<key>.<token>`, copied or as a QR code if the site already draws one). Repeaters already claimed in this browser are listed first.
- [ ] Check in a browser at 390 and 1280 px, light and dark; commit.

### Task 4: where visitors see it

**Files:** Modify `meshinsight/pages.py` (`relay`), `frontend/src/views/node/NodeSheet.tsx`, `meshinsight/render.py` (menu link and `region.repeater_page`), `meshinsight/cli.py`, `web/fr.json`, `web/nl.json`, the compiled `meshinsight/web/app/`; Test `tests/test_repeaters.py`, `frontend` tests.

- [ ] The repeater's page shows the rows and a report button, and never a stale sheet (its cache follows the sheet); the node sheet fetches the rows and links to the page; both only when the service is on, only for repeaters and rooms.
- [ ] `npm --prefix frontend test`, `run build`, `run size`; commit.

### Task 5: privacy texts, guides, version

**Files:** Modify `meshinsight/web/privacy.{fr,nl,en}.html`, `docs/architecture.md`, `README.md`, `deploy/home/README.md`, `deploy/vps/README.md`, `DESIGN.md`, `CHANGELOG.md`, `meshinsight/__init__.py`, `pyproject.toml`.

- [ ] Say what is kept (the key, the hash of the token, the date, the sheet), how long, and how to erase it. Whole test suite, `ruff check`, commit.
