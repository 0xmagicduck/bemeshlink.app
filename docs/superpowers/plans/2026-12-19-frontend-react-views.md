# React dashboard, phases 3–6: every view, PWA, switch-over — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Port the 13 remaining dashboard views and the legacy runtime (PWA, live feed, clock) to the React app built in phases 1–2, then delete the legacy frontend and ship 2.69.0.

**Architecture:** Phases 1–2 (`docs/superpowers/plans/2026-12-19-frontend-react-foundation.md`, merged into the branch `frontend/react-rewrite`, draft PR #97) built the shell, router, design system, the home and map views, and the MapLibre atlas and relief engines. This plan first adds the shared pieces every remaining view needs (Task 11), then ports the views in five independent groups that can run in parallel (Tasks 12–16), then switches over (Task 17).

**Tech stack:** React 19, TypeScript 7 strict (allowJs), Tailwind 4, radix-ui, motion, lucide-react, visx, Vitest 5 + Testing Library + jsdom. Task 11 adds `@tanstack/react-table`, `@tanstack/react-virtual` and `cmdk`.

**Spec:** `docs/superpowers/specs/2026-12-19-frontend-react-design.md` (French, binding). Project rules: `AGENTS.md`. Design: `DESIGN.md`.

## Global constraints

- **Parity.** Every number, label and state the legacy view shows on the same `report.json` stays identical: same calculation, same rounding, same empty state. The legacy page is frozen on `origin/main` (`meshinsight/web/index.html`, `meshinsight/web/js/NN-*.js`) and is the reference. Port calculations line by line; do not "improve" a model.
- **Look.** The Chirp identity only: zinc, ink, the status colours, the yellow brand flat on the black slab, Archivo, B612 Mono for keys. 4 px radius, ink rules, no shadow, no gradient, no glass, no scroll fade-ins, no emoji, no invented figure. Simple mode is airy, Expert mode is dense like an instrument. Expert views are "sheets" over the map (`surfaceOf` in `frontend/src/app/route.tsx`).
- **Page.** One self-contained HTML file with inline JS and CSS (CSP: inline only). Nothing external except map tiles and `vendor/` assets loaded the way the atlas loads them. The bundle is ≤ 320 KB gzip (a warning, per the spec) by `npm --prefix frontend run size`; report the size in each task.
- **Strings.** Every visible string goes through `tr("…")` or the tagged `` tr`…${x}…` `` form (`frontend/src/lib/i18n.ts`). Add the key with its French translation to `meshinsight/web/fr.json` and Dutch to `meshinsight/web/nl.json`; reuse a legacy key when the English is the same. `python3 -m unittest tests.test_i18n` must pass: no missing key, no dead key, same keys in fr and nl.
- **Merging.** Tasks 12–16 run in parallel worktrees and are merged by an integrator. Register each view with one line in `PORTED` in `frontend/src/app/views.tsx` (an Expert-only `overview` entry is the Expert overview). Append new translation keys at the end of `fr.json` and `nl.json`. Keep edits to shared files (`tokens.css`, `route.tsx`, `Shell.tsx`, design pieces) minimal and say which in your report.
- **URLs.** The hash URL is the source of truth for view, filters, sort and selection (`useRoute().setParams`). Old links keep working.
- **Accessibility.** Contrast ≥ 4.5:1, 44 px targets on phones, visible focus, `prefers-reduced-motion` respected (`useCalm()`), tables with real `<table>` semantics or ARIA grid, charts with a text equivalent.
- **Motion.** 120–320 ms (`DUR`, `EASE`, `SPRING` in `frontend/src/design/motion.ts`), no bounce. Only the pause-able map ripple and a down repeater's blink run continuously.
- **Code style.** Two spaces, camelCase, English comments that say why. Framework-free calculations that Python tests run under Node stay plain JS ES modules in `frontend/src/lib/logic/` (no JSX, no TypeScript); React imports them.
- **Tests.** Vitest per view: one test on a populated fixture (real numbers asserted), one on a report missing that view's sections (explicit empty state, never a throw). Write the test first and watch it fail. No network. Python tests stay green: `python3 -m unittest discover -s tests` (about 4.5 min; `/tmp` is a tmpfs — if `test_scan` fails, check `df -h /tmp` has > 5 GB free).
- **Build artifact.** `meshinsight/web/app/index.html` is the compiled page and is committed. In the parallel tasks 12–16, **do not commit it** (`git checkout meshinsight/web/app/index.html` before each commit): the integrator rebuilds it once after merging. Task 11 and Task 17 commit it.
- **Legacy deletion.** When a task fully ports a legacy module, it deletes that `meshinsight/web/js/NN-*.js` file (as phases 1–2 did) and removes now-dead keys from `fr.json`/`nl.json`. It leaves `meshinsight/web/index.html` and `style.css` for Task 17.
- **Commits.** English subject, present tense, about 72 characters, `Dashboard: <behaviour>`; body says why; end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never push, never open a PR, never touch `main`.
- **Preview.** Render a production report into a local site and serve it over HTTP (the map does not load from `file://`):
  `PYTHONPATH=. python3 /tmp/claude-1000/-home-bastienjavaux--t3-worktrees-brumesh-insight-t3-4fbb8063-0fad9ff7b88ef980/d65d1d4c-5e59-4ab6-86b4-fd35c814f5bb/scratchpad/render_site.py ~/Work/brumesh-insight-radio/data/prod/report.json <your-scratch>/site`, then `python3 -m http.server <free port> -d <your-scratch>/site`. Screenshots: `node …/scratchpad/cdp-shot.mjs <url> <out.png> <w> <h> <light|dark> [setup-js] [wait-ms]` (same scratchpad directory; `EVAL='<js>'` prints an expression's value). For the legacy reference, render the same report from a detached `origin/main` worktree. Never use port 8765.

## Review focus

1. A report from a small regional instance or a fresh store (missing `traffic`, `packets`, `planner`, `wardrive`, `quality`, `validation`, `prefixes`, `areas`, `coverage`) → each view shows its explicit empty state, never throws. The test is owned by each view's task.
2. A long list (all repeaters, all packets: several thousand rows) on a phone → the table stays responsive (virtualised) and keyboard-operable. Test in Task 11 (DataTable) and Task 12 (repeaters).
3. A deep link (`#repeaters?sort=…`, `#node=<pk>`, `#packets?…`, `#wardrive`) shared from the legacy page → lands on the same view, filter and selection. The test belongs to each task that owns a view's params.
4. Numbers in FR/NL/EN → the same formatting as the legacy view (U+202F groups in fr, `.` in nl). Test in each task through `format.ts`.
5. Offline PWA and the watch on a repeater → keep working after the legacy `86-pwa.js` is gone (the old Python tests `test_watch`, `test_live` point at the new logic modules). Test in Task 17.

---

### Task 11: Shared pieces for the remaining views

**Files:** create `frontend/src/design/ViewPage.tsx`, `frontend/src/design/DataTable.tsx`, `frontend/src/design/charts/*.tsx` (port of `meshinsight/web/js/10-charts.js`), `frontend/src/design/Term.tsx` (port of `05-glossary.js`), `frontend/src/design/Tip.tsx` (port of the `placeTip`/`bindTip` helpers in `00-core.js`), `frontend/src/lib/engines/minimap.js` (MapLibre replacement of the Leaflet `20-map.js`), and their tests. Modify `frontend/package.json` (TanStack Table, TanStack Virtual, cmdk) and `frontend/src/design/ui/` for any shadcn primitive the views need (tabs, popover, scroll-area, dialog).

**Produces (final, as built):**
- `design/ViewPage.tsx`: `ViewPage({ title, lede?, actions?, children })` (an `<article>` with the h1), `Section({ title, id?, aside?, children, className? })` (a labelled `<section>`, h2), `Kpis({ items: { label, value, note?, tone?: "good"|"warning"|"serious"|"critical" }[] })` (a list named "Key figures").
- `design/DataTable.tsx`: `DataTable<T>({ label, caption?, columns: Column<T>[], data, rowKey(row), sort?, dir?: 1|-1, onSort?(key, dir), onRow?(key, row), virtual?, className? })`; `Column<T> = { key, name, num?, title?, className?, cell?(row), value?(row) (sort value), open? (the cell that becomes the row's button; default the first) }`. Old `table()` sort: a new column sorts descending, missing values last both ways; pass `sort={params.sort} dir={params.dir === "1" ? 1 : -1} onSort={(k, d) => setParams({ sort: k, dir: d > 0 ? "1" : "" })}` to keep it in the URL. `virtual` for long lists (scroll box max 640 px, `aria-rowcount`/`aria-rowindex`).
- `design/charts` (index): `LineChart({ x, series: { name, values, color, area? }[], band?, bandName?, fmtX(x, long?), fmtY?, yMin?, yMaxFixed?, height?, label?, table?, extra?(k) })`, `BarsH({ items: { label, value, color?, tip? }[], fmt?, unit?, labelW? })`, `Columns({ items: { label, value }[], xName?, unit?, height? })`, `SegBar({ parts: { label, value, color }[] })`, `DotCI({ items: { label, v, se?, color?, pk?, tip? }[], name?, unit?, min?, max?, zero?, labelW?, onItem?(pk) })`, `Dumbbell({ items: { label, a, b, pk, tip? }[], aName, bName, onItem?(pk) })`, `Scatter({ points: [km, snr, n, repeater][], model?, floor?: { snr, sf } })` (was `D.meta.radio`), `Grouped({ items: { label, a, b, tip? }[], names: [a, b] })`, `Sparkline({ values, width?, height?, label? })`, `niceTicks`. Same props as the old option objects, `tip` is a ReactNode (use `TipRow`), `openNode` becomes `onItem`. Text equivalent: `aria-label` plus the folded "Data table" where the old chart had one. Parity fixture: `src/test/legacy-charts.json`.
- `design/Tip.tsx`: `const [tip, bind] = useTip()`; spread `bind(() => content, onLeave?)` on an element, render `{tip}`; `TipRow({ k, v })`.
- `design/Term.tsx`: `Term({ id: TermId, children })`; the texts are `glossary()` and `stateHelp()` in `lib/glossary.ts` (for Help). `design/ui/popover.tsx`: `Popover`, `PopoverTrigger`, `PopoverContent`.
- `design/MiniMap.tsx`: `const [box, map] = useMiniMap({ region: report.meta.region, onFeature?(id), onPoint?(lat, lon), className? })`; render `{box}` (give it a height), drive `map` (null until built) in effects. Handle (`lib/engines/minimap.js` `createMiniMap(container, { region, onFeature?, onPoint?, onError? })`): `ready`, `set(group, MiniFeature[])` (replaces a group; groups stack in first-set order), `image("coverage" | "terrain", grid | null)`, `fit(points?: [lat, lon][], { maxZoom = 13 }?)` (none: the region; one: zoom 12), `center(lat, lon, minZoom?)`, `setTheme()`, `destroy()`. `MiniFeature`: `{ type: "point", lat, lon, id?, tip?, status? | pin?: { text, color?, square? }, radius?, color?, weight?, opacity?, fill?, fillOpacity? }` · `{ type: "line", path: [lat, lon][], color?, width?, opacity?, dash? (in line widths) }` · `{ type: "box", south, west, north, east, id?, tip?, fill?, fillOpacity?, color?, width?, opacity?, dash? }`; colours are `"--s1"`-style theme names or CSS colours; `tip` is HTML (escape with `esc`/`tipRow` from `engines/shared.js`). `regionEdge(region, style?)` gives the region's outline (or disc) as lines. The map has its own zoom and "Back to the region" buttons, wheel zoom after a click, two-finger pan on touch.
- Bundle (measured with every piece imported): DataTable +15 KB gzip (Table ≈ 9, Virtual ≈ 5; `@tanstack/react-virtual` pinned to 3.13.23, later cores are 3× larger), charts +6, Term +3, mini-map +4, cmdk +5. The app is at 229.9 KB without them, so all of them together (≈ 260 KB) pass the 250 KB budget before any view code: the budget or the stack needs a decision.

- [x] Steps: test first for each piece (DataTable: sort, keyboard row activation, virtualisation with 5,000 rows; charts: the ticks and the text equivalent match `10-charts.js` on the same input; minimap: mocked maplibre, handle lifecycle), implement, `npm --prefix frontend test`, build, commit (including `meshinsight/web/app/index.html`).

### Task 12: Repeaters, the repeater sheet, search (spec step 3)

**Legacy:** `61-repeaters.js`, `51-relays.js`, `70-node.js`, `80-search.js`, and the matching markup in `web/index.html` (`#tab-repeaters`, the node sheet, the search box). **Create:** `frontend/src/views/repeaters/`, `frontend/src/views/node/` (a Sheet opened by `#node=<pk>`, from its row via `layoutId` or from its map marker via `useAtlas().projectNode`), `frontend/src/app/Search.tsx` (cmdk palette, ⌘K and `/`). Wire `openNode` targets (findings, cuts, map clicks) to the sheet.

### Task 13: Remaining Simple views (spec step 4)

**Legacy:** `52-join.js`, `54-heard.js` (its calculation moves to `frontend/src/lib/logic/heard.js` and `tests/test_live.py` points at it), `53-help.js` with `05-glossary.js` usage and `method.fr.html` / `method.en.html` (`#method` anchor), `56-prefixes.js`, `57-regions.js`. **Create:** `frontend/src/views/{join,heard,help,prefixes,regions}/`.

### Task 14: Expert overview, radio and signal, planner (spec step 5, part 1)

**Legacy:** `60-overview.js` (the Expert `overview`), `63-signal.js`, `64-radio.js`, `65-planner.js`. **Create:** `frontend/src/views/{overview,radio,planner}/`.

### Task 15: Wardriving and its live client (spec step 5, part 2)

**Legacy:** `65-wardrive.js`, `65-wardrive-live.js` (the browser radio client moves to `frontend/src/lib/logic/wardrive-live.js`; `tests/test_wardrive_live.py` and `tests/js/wardrive_live.mjs` point at it and pass under Node). **Create:** `frontend/src/views/wardrive/`.

### Task 16: Traffic, observers, quality and validation, packets (spec step 5, part 3)

**Legacy:** `66-traffic.js`, `67-observers.js`, `68-quality.js`, `68-assurance.js` (the `validation` view), `69-packets.js`. **Create:** `frontend/src/views/{traffic,observers,quality,validation,packets}/`.

### Task 17: PWA, live updates, switch-over, docs, 2.69.0 (spec step 6)

Integrator task, after 12–16 are merged. `86-pwa.js`, `87-live.js` and `15-clock.js` move to `frontend/src/lib/logic/` (pure JS) with React wiring; `tests/test_watch.py` and `tests/test_live.py` point at them. Restore the families/watch and home-link checks removed in phase 1 (ledger ruling, Task 3) as Vitest tests. Delete `meshinsight/web/index.html`, `style.css`, the remaining `web/js/`, `Pending` and `bundle_js` leftovers; `pyproject.toml` package data covers `web/app/*`. Update `DESIGN.md`, `docs/architecture.md`, `AGENTS.md`, `CONTRIBUTING.md`. Bump 2.69.0 in `meshinsight/__init__.py` and `pyproject.toml`, entry at the top of `CHANGELOG.md` (French). Fix the deferred minors from the phase 1–2 review (ledger). Full suite, screenshots of every view (light/dark, 1440 and 390), PR body updated.
