# React dashboard: foundation and home — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the main dashboard's build with a React app (phases 1–2 of the spec: foundation, shell, home and map), up to the visual checkpoint draft PR.

**Architecture:** A Vite app in `frontend/` compiles to one self-contained `meshinsight/web/app/index.html` (JS and CSS inline, `__TOKEN__` placeholders kept) that is committed. `render.py` fills the placeholders exactly as today. Pure logic stays framework-free ES modules the Python tests run under Node; MapLibre and relief engines are imperative modules wrapped by React components.

**Tech Stack:** TypeScript strict, Vite 7, `vite-plugin-singlefile`, React 19, Tailwind CSS 4, shadcn/ui on Radix (restyled), Motion (`motion/react`), visx, lucide-react, Vitest + Testing Library + jsdom.

**Spec:** `docs/superpowers/specs/2026-12-19-frontend-react-design.md`

## Global Constraints

- One HTML file per language; no external stylesheet; fonts as base64 `data:`; scripts only inline or from `vendor/` (CSP `script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; font-src data:; worker-src 'self'`).
- `pip install` and the five required checks never need Node: `meshinsight/web/app/index.html` is committed and rebuilt with `npm --prefix frontend run build` whenever `frontend/src` changes.
- Every visible string goes through `tr("English text")` or `` tr`text ${x}` ``; keys and translations live in `meshinsight/web/fr.json` and `nl.json` (same keys).
- Colours only from the Chirp tokens of `meshinsight/web/theme.css` (no other hue); radius 4 px; no drop shadow; Archivo (`Chirp`) and B612 Mono (`Chirp Key`).
- Motion: 120–320 ms, damped springs, no bounce; `prefers-reduced-motion` puts everything at rest and hides nothing.
- Anti-slop: no default shadcn look, no gradient/glass/glow, no bento, no scroll fade-ins, no emoji, no figure not taken from the report.
- App JS+CSS ≤ 250 KB gzip (fonts, data, `atlas.js`, MapLibre excluded): warn only.
- Old URLs keep working: `#view?k=v`, `#node=<pk>`, aliases `signal→radio`, `method→help`, `home→overview`, `relays→repeaters`, `#content` = stay.
- Code, comments, commits in English; docs in French. JS/TS two-space indent, camelCase.
- Each ported old module is deleted from `meshinsight/web/js/` in the task that ports it; `web/js/` keeps the not-yet-ported modules as reference and for the i18n scan.

## Review Focus

1. A report without `summary`, `areas`, coverage grid or links (small regional instance, fresh store) → home shows its explicit empty states, never throws. Test in Task 8.
2. A browser without WebGL → the map area shows a labelled notice and the rest of home works. Test in Task 7.
3. `prefers-reduced-motion: reduce` → figures render at their final value, view changes are instant, nothing stays at `opacity: 0`. Test in Task 5.
4. A shared old link (`#signal`, `#method`, `#node=…`, `#map?reach=1`) → lands on the right view. Test in Task 6.
5. Figures in FR/NL/EN → the React render writes exactly what the server first paint wrote (U+202F groups in fr, `.` in nl), so nothing jumps on hydration. Test in Task 2.

---

### Task 1: Vite app scaffold that builds the page template

**Files:**
- Create: `frontend/package.json`, `frontend/package-lock.json`, `frontend/vite.config.ts`, `frontend/tsconfig.json`, `frontend/index.html`, `frontend/src/main.tsx`, `frontend/src/app/App.tsx`, `frontend/src/test/setup.ts`, `frontend/src/app/App.test.tsx`
- Create (built): `meshinsight/web/app/index.html`
- Modify: `.gitignore` (add `frontend/node_modules/`), `pyproject.toml:37` (add `"web/app/*"` to package data)

**Interfaces:**
- Produces: `npm --prefix frontend run build` → `meshinsight/web/app/index.html`; `npm --prefix frontend test` (Vitest run); `npm --prefix frontend run size` (prints gzip size of inline JS+CSS, warns > 250 KB).

- [ ] **Step 1:** Write `App.test.tsx`: renders `<App />`, asserts an element with `role="main"` exists.
- [ ] **Step 2:** Run `npm --prefix frontend test` → FAIL (no App).
- [ ] **Step 3:** Scaffold. `frontend/index.html` is the page template: it carries every placeholder `render.py` fills today (`__LANG__`, `__TITLE__`, `__CANONICAL__`, `__ALTERNATES__`, `__MANIFEST__`, `__ICON__`, `__FONTS_CSS__`, `__THEME_CSS__`, `__THEME_JS__` (in `<script data-dashboard data-system>`), `__MAP_ASSETS__` (as `data-map-assets` on `<html>`), `__TRANSLATIONS__` in `<script type="application/json" id="messages">`, `__DATA__` in `<script type="application/json" id="report">`, `__SHELL__` in `<script type="application/json" id="shell">`, `__METHOD__` in `<template id="method">`, the `__HOME_*__` first paint inside `<div id="root">`), plus the head meta of today's `meshinsight/web/index.html`. Vite: `base: "./"`, `build.outDir: "../meshinsight/web/app"`, `emptyOutDir: true`, `viteSingleFile()`, `build.assetsInlineLimit` large enough that nothing is emitted as a separate file. `main.tsx` mounts with `createRoot(#root)` (replacing the first paint).
- [ ] **Step 4:** Run `npm --prefix frontend test` → PASS; run `npm --prefix frontend run build` → `meshinsight/web/app/index.html` exists, contains `__DATA__` and no `<link rel="stylesheet"` nor `<script src=` except the theme script placeholder.
- [ ] **Step 5:** Commit `Dashboard: scaffold the React app and its single-file build`.

### Task 2: Core library — report, translations, formatting

**Files:**
- Create: `frontend/src/lib/report.ts`, `frontend/src/lib/i18n.ts`, `frontend/src/lib/format.ts`, `frontend/src/lib/status.ts`, tests beside each (`*.test.ts`)
- Reference (port, then delete in Task 9): `meshinsight/web/js/00-core.js`

**Interfaces:**
- Produces:
  - `report.ts`: `type Report` (the fields the dashboard reads; `meta`, `summary`, `nodes`, `areas`, … typed as used), `const D: Report` (parsed once from `#report`), `const SHELL: Shell` from `#shell` with `type Shell = { lang: "fr"|"nl"|"en"; brand: string; region: string; links: {href: string; label: string}[]; languages: {code: string; href: string; label: string}[]; apiPage: string; networkLink: {href: string; label: string}; generated: string; generatedIso: string; window: string; sources: string; compute: string }`, `nodeIndex(pk: string): Node | undefined`, `nameOf(pk: string): string`.
  - `i18n.ts`: `tr(text: string): string` and tagged form `` tr`a ${x} b` `` (key = literal parts joined with `{0}`, `{1}`…, same as `tests/test_i18n.py: calls`), `locale(): string` (`fr-BE`, `nl-BE`, `en-GB`, as 00-core).
  - `format.ts`: `fmt(n, digits?)`, `pct(x, digits?)`, `compact(n)`, `ago(seconds, now)`, matching 00-core output exactly.
  - `status.ts`: `STATUS` map and `type Status`, glyph shape per status (as 00-core `GLYPH`).
- [ ] **Step 1:** Tests: `tr("Overview")` returns the `fr.json` value when messages are French and the key otherwise; `` tr`${3} repeaters` `` looks up `"{0} repeaters"` and substitutes; `fmt(12345)` is `"12 345"` under fr, `"12.345"` under nl, `"12,345"` under en (same as `render.py: _figure`); `pct(0.684)` equals `render.py: _percent(0.684, lang)` for the three languages.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement by porting the 00-core functions (same `Intl` options).
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `Dashboard: port report, translation and formatting helpers to TypeScript`.

### Task 3: render.py builds from the app template

**Files:**
- Modify: `meshinsight/render.py` (`render()`, remove `bundle_js`; menu links become `__SHELL__` entries instead of string-inserted `<a>`), `tests/test_i18n.py`, `tests/test_access.py:240-320,520-540`, `tests/test_summary.py:100-175`, `tests/test_deploy_doks.py` if it references removed names
- Test: the modified tests

**Interfaces:**
- Consumes: placeholders of Task 1, `Shell` shape of Task 2.
- Produces: `render(report, path, lang)` unchanged signature; `_shell(report, lang, messages) -> dict` (the `Shell` object: feedback link when `BEMESH_FEEDBACK=1`, community boards from `compute.community.PAGES`/`enabled()`, BBS when `bbs_url` starts with `https://`, API page, network link, language links); `atlas.js` (vendor) is still inlined: prepend it to the page as today via a `__ATLAS_JS__` placeholder in a `<script>` before the app script.
- [ ] **Step 1:** Rewrite the dashboard assertions of `test_access.py` and `test_summary.py` to what the server still writes: `<html lang="{lang}"`, `<title>`, canonical/og/alternate links, `rel="manifest"`, `rel="icon"`, escaped `__DATA__` payload (`Example __DATA__ &lt;script&gt;` stays a valid check), first-paint state sentence and figures, and the `#shell` JSON containing the feedback/boards/BBS/API links and labels per language. Drop assertions on client-rendered markup (tabs, buttons, `motion-toggle`, `atlas-map`); their behaviour moves to Vitest in Tasks 6–8. In `test_i18n.py`: scan `frontend/src/**/*.{ts,tsx,js}` plus the remaining `meshinsight/web/js/*.js`; `template_texts()` reads `frontend/index.html`; delete `TestBundle`.
- [ ] **Step 2:** Run `python3 -m unittest tests.test_access tests.test_summary tests.test_i18n` → FAIL.
- [ ] **Step 3:** Implement `render()` on `web/app/index.html` with the one-pass substitution kept; `_localize_template` still applies to the template's head texts.
- [ ] **Step 4:** Run the three modules → PASS; then `python3 -m meshinsight --db <fixture db> analyze --out site` (or the fixture path the tests use) produces `site/index.html` that opens over `python3 -m http.server -d site 8000` and shows the React root.
- [ ] **Step 5:** Commit `Dashboard: render the page from the compiled React template`.

### Task 4: Pure models as ES modules, still tested from Python

**Files:**
- Create: `frontend/src/lib/logic/models.js` (from `meshinsight/web/js/30-models.js`, every top-level name exported; core names it used imported from `../format` / `../report` or passed in)
- Delete: `meshinsight/web/js/30-models.js`
- Modify: `tests/test_coverage.py:213,263`, `tests/test_prefixes.py:198`, `tests/test_clutter.py:234`, `tests/test_planner.py:224`, `frontend/tsconfig.json` (`allowJs`, `checkJs: false`)

**Interfaces:**
- Produces: `frontend/src/lib/logic/models.js` exporting the 30-models names unchanged (`reachProbability`, `reachAt`, `planSite`, `prefixRisks`, `haversineKm`, …). It imports nothing from React or TS files (plain JS, importable by Node 22).
- [ ] **Step 1:** Change each harness from "file text + code, `node -e`" to `node --input-type=module -e` with a first line `Object.assign(globalThis, await import(<file URL of models.js>));`, the rest of the harness unchanged.
- [ ] **Step 2:** Run `python3 -m unittest tests.test_coverage tests.test_prefixes tests.test_clutter tests.test_planner` → FAIL (file missing).
- [ ] **Step 3:** Move the file and add the exports.
- [ ] **Step 4:** Same command → PASS (identical numbers to before: the harness assertions are unchanged).
- [ ] **Step 5:** Commit `Dashboard: keep the radio models as an ES module tested from Python`.

### Task 5: Design system

**Files:**
- Create: `frontend/src/design/tokens.css` (Tailwind `@import "tailwindcss"` + `@theme inline` mapping every `theme.css` variable: `--color-page: var(--page)`, `--color-ink`, `--color-ink-2`, `--color-surface`, `--color-surface-2`, `--color-grid`, `--color-good`, `--color-warning`, `--color-critical`, `--color-s3`, `--color-sun`, `--color-on-sun`, …; `--radius-*: 4px`; `--font-sans: var(--sans)`, `--font-key: "Chirp Key"`; six text sizes; `--ease-out-quint`)
- Create: `frontend/src/design/motion.ts`, `frontend/src/design/ui/{button,sheet,dialog,tabs,tooltip,popover,accordion,toggle-group,scroll-area}.tsx` (shadcn source copied then restyled to the tokens), `frontend/src/design/StatusMark.tsx`, `frontend/src/design/Figure.tsx`, tests for `Figure` and `StatusMark`

**Interfaces:**
- Produces: `motion.ts`: `DUR = { fast: 0.12, base: 0.2, slow: 0.32 }`, `SPRING = { type: "spring", stiffness: 420, damping: 40 }`, `useCalm(): boolean` (true under reduced motion). `<Figure value={number|null} format={(n)=>string} />` animates between values only when `value` changes after mount and `useCalm()` is false; `null` renders `—`. `<StatusMark status={Status} />` draws the 00-core glyph shape in the status colour with an accessible name from `tr`. UI components keep shadcn names (`Button` variants `solid` = sun on black slab, `plain`, `quiet`; sizes `sm` 32 px, `md` 40 px, `touch` 44 px).
- [ ] **Step 1:** Tests: `Figure` renders the formatted final value on first render (no tween from 0); with `matchMedia('(prefers-reduced-motion: reduce)')` mocked true, a value change renders the new value synchronously; `null` → `—`. `StatusMark status="down"` has an accessible name and a distinct shape class from `"up"`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement; a global rule `@media (prefers-reduced-motion: reduce) { *, ::before, ::after { animation-duration: 0s !important; transition-duration: 0s !important } }` plus `MotionConfig reducedMotion="user"` at the app root.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `Dashboard: Chirp design system on Tailwind and Radix`.

### Task 6: Router and shell

**Files:**
- Create: `frontend/src/app/route.ts`, `frontend/src/app/route.test.ts`, `frontend/src/app/Shell.tsx`, `frontend/src/app/Shell.test.tsx`, `frontend/src/app/views.tsx`, `frontend/src/app/Pending.tsx`
- Modify: `frontend/src/app/App.tsx`
- Delete: `meshinsight/web/js/85-shell.js`, `meshinsight/web/js/40-router.js` (its unported view names stay listed in `views.tsx`)

**Interfaces:**
- Produces: `route.ts`: `parseHash(hash: string): {view: ViewId; params: Record<string,string>; anchor: string|null} | {node: string} | null`, `hashFor(view, params)`, `useRoute(): {view, params, node, mode, navigate(view, params?, replace?), setParams(patch), openNode(pk), leaveNode(), setMode(m)}`; `ViewId` union of the 14 views; `EXPERT_ONLY` set as in 40-router; `PANELS`/`surfaceOf` semantics kept (`home` and `map` stand on the map, others are sheets over it). Mode persisted in `localStorage` key `mi-mode`, theme in `mi-theme` (same keys as `theme.js`).
- `views.tsx`: `VIEWS: Record<ViewId, LazyComponent>`; unported views render `<Pending view=… />` (one sentence through `tr`, link back to home).
- Shell: black top band (chirp logo, brand, views of the current mode, search button placeholder, theme toggle, Simple/Expert switch, language links from `SHELL.languages`, menu with `SHELL.links`); ≥ 1024 px Expert families in a side column (Network, Traffic, Models, Data, as `index.html` today); < 1024 px Expert tabs scroll horizontally; Simple on phone: bottom bar of main destinations, 44 px targets. View change: `AnimatePresence mode="popLayout"`, the sheet slides 12 px + fades over `DUR.base`; the map never unmounts.
- [ ] **Step 1:** Tests (`route.test.ts`): `parseHash("#signal").view === "radio"`; `parseHash("#method")` → `{view:"help", anchor:"method"}`; `parseHash("#node=ab%20c")` → `{node:"ab c"}`; `parseHash("#map?reach=1").params.reach === "1"`; `parseHash("#content") === null`; `parseHash("#nope").view === "overview"`; `hashFor("map",{reach:"1",x:""}) === "#map?reach=1"`; navigating to an `EXPERT_ONLY` view in Simple switches mode to expert. `Shell.test.tsx`: renders every `SHELL.links` label as a link with its href; theme toggle flips `document.documentElement.dataset.theme` and writes `mi-theme`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement (port of 40-router and 85-shell).
- [ ] **Step 4:** Run → PASS; build, render `site/`, check in a browser at 1440 and 390 px, light and dark: every view link navigates and Back works.
- [ ] **Step 5:** Commit `Dashboard: hash router and shell in React`.

### Task 7: Atlas and relief engines

**Files:**
- Create: `frontend/src/lib/engines/atlas.js` (port of `22-atlas.js` without the Leaflet branch: `leafletBuild`, `leafletApply`, `leafletOverlay`, `leafletReach`, `LF` removed), `frontend/src/lib/engines/relief.js` (port of `21-relief.js`), `frontend/src/views/map/Atlas.tsx`, `frontend/src/views/map/Relief.tsx`, `frontend/src/views/map/Atlas.test.tsx`
- Delete: `meshinsight/web/js/21-relief.js`, `meshinsight/web/js/22-atlas.js`

**Interfaces:**
- Consumes: `models.js` (Task 4), `report.ts`, `i18n.ts`, `format.ts`.
- Produces: `createAtlas(container: HTMLElement, opts: {data, theme, onNode(pk), onHover(pk|null)}) → {show(), hide(), focus(pk), filter(params), reach(on: boolean), refresh(data), setTheme(t), destroy()}` (the public behaviour of today's `atlasShow`/`atlasHide`/`atlasFocus`/`atlasFilter`/`atlasReach`/`atlasRefresh`); `webglAvailable(): boolean`; `createRelief(canvas, opts) → {play(), pause(), reset(), destroy()}`. `<Atlas>` owns one engine for the app lifetime (mounted once under the shell, never remounted on view change) and exposes `projectNode(pk): {x,y}|null` through a context so the node sheet can start its `layoutId` animation from a DOM stand-in at that point (Task 8 and later views).
- [ ] **Step 1:** Test: with `webglAvailable` mocked false, `<Atlas>` renders a notice with role `status` and text from `tr("This browser cannot draw the map (WebGL is off).")`, and does not call `createAtlas`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Port both engines (replace shared-scope globals with imports; behaviour, layers, ripple timing and the pause control unchanged); MapLibre still loaded at runtime from `vendor/` via `data-map-assets`.
- [ ] **Step 4:** Run → PASS; in the browser the atlas draws the national fixture with the same layers as production, the relief animates, pause and reduced motion freeze it.
- [ ] **Step 5:** Commit `Dashboard: MapLibre atlas and radio relief as engines under React`.

### Task 8: Home view

**Files:**
- Create: `frontend/src/views/home/Home.tsx`, `StatusLine.tsx`, `FigureBand.tsx`, `Findings.tsx`, `AreaLines.tsx`, `HourBars.tsx` (visx), `frontend/src/views/home/Home.test.tsx`, `frontend/src/test/fixtures.ts` (a small report built from `tests/fixtures/` values and a variant with `summary`, `areas`, coverage and links removed)
- Delete: `meshinsight/web/js/50-home.js`

**Interfaces:**
- Consumes: `D`, `tr`, `fmt`/`pct`, `Figure`, `StatusMark`, `Accordion`, `useRoute().openNode`, `<Atlas>` context.
- Produces: `<Home />` registered as `VIEWS.overview` in Simple mode (`PANELS.overview.simple`).
- Behaviour (as 50-home and DESIGN.md): cartouche over the map with the state sentence (level `good|warn|bad` from `summary.level`), « À surveiller » findings as an accordion (critical first; a finding naming a repeater opens it via `openNode`), actions `Open the map` (`#map`) and `Can I connect here?` (`#map?reach=1`, primary sun button); figure band at the foot: repeaters up / in service, people covered (or coverage share), relays in the last hour; one line per region with in-service repeaters and a bar proportional to its share; hour bars of the last 24 h.
- [ ] **Step 1:** Tests: with the full fixture the state sentence equals `tr` of the level's text and the four figures equal the `__HOME_*__` values `render.py: _home_first_paint` writes for the same report and language (call the same formatting rules: `fmt`, `pct`); critical findings come first; with no problems the « Nothing needs attention » line shows; with the stripped fixture the view renders without throwing and shows `—` figures and no region lines.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement. Entrance: cartouche and band settle once on first paint only if the first paint was not server-rendered (no double animation); figures animate on live updates only.
- [ ] **Step 4:** Run → PASS; browser check at 1440, 1024, 768, 390, light and dark, against today's production home.
- [ ] **Step 5:** Commit `Dashboard: home view in React`.

### Task 9: Map view and removal of the old core

**Files:**
- Create: `frontend/src/views/map/MapView.tsx`, `Legend.tsx`, `LayerSwitches.tsx`, `Filters.tsx`, `MapView.test.tsx`
- Delete: `meshinsight/web/js/62-map-view.js` (`00-core.js` stays until phase 6: later ports read it, and it is only scanned by the i18n test, never shipped)

**Interfaces:**
- Consumes: `<Atlas>` engine API (`filter`, `reach`), `useRoute().setParams`.
- Produces: `<MapView />` as `VIEWS.map` (both modes; Simple shows fewer layers, as `MODE_AWARE` today). Filters, layers and reach state live in the URL params (`setParams`), restoring on reload.
- [ ] **Step 1:** Tests: toggling a layer calls `setParams` with that layer key and the engine's `filter` with the same params; loading `#map?reach=1` calls `reach(true)` once.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement (port of 62-map-view, legend tied to each layer).
- [ ] **Step 4:** Run → PASS; browser check as in Task 8.
- [ ] **Step 5:** Commit `Dashboard: map view in React`.

### Task 10: Frontend CI job and checkpoint draft PR

**Files:**
- Modify: `.github/workflows/ci.yml` (new job `frontend`, not added to the required checks: Node 22, `npm ci`, `npm test`, `npm run build`, `git diff --exit-code meshinsight/web/app/index.html`, `npm run size`)
- Create: `docs/screenshots/react-home-{light,dark}-{1440,390}.png`

- [ ] **Step 1:** Run locally: `npm --prefix frontend ci && npm --prefix frontend test && npm --prefix frontend run build && git diff --exit-code meshinsight/web/app/index.html && npm --prefix frontend run size` → all pass, size printed (record it).
- [ ] **Step 2:** `ruff check` and the full suite `python3 -m unittest discover -s tests` → green (note any skipped Node/NumPy tests).
- [ ] **Step 3:** Screenshots of home and map, light and dark, 1440 and 390 px, from `analyze --out site` served over HTTP.
- [ ] **Step 4:** `git fetch origin && git rebase origin/main`, push `frontend/react-rewrite`, open a **draft** PR (template `## Summary`, `## Checks`, screenshots, the note that views of phases 3–5 show the pending notice and that the old front is frozen on `main`).
- [ ] **Step 5:** Stop for the author's visual approval before phase 3.
