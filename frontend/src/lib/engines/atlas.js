// The atlas: one MapLibre map behind the views drawn on it (home, map, later repeaters). MapLibre GL
// is loaded from vendor/ the first time a map view opens (paths in <html data-map-assets>, set by
// render.py). React drives it through the handle createAtlas returns; nothing here knows React.
// Ported from web/js/22-atlas.js, without the Leaflet fallback: no WebGL shows a notice instead.
import { tr, locale } from "../i18n";
import { ago, fmt, pct } from "../format";
import { stateOf } from "../relays";
import { STATUSES } from "../status";
import { SHELL } from "../page";
import { cssv, drawGlyph, esc, isDark, gridBytes, located, outerRings, pointerTip, reducedMotion, st, tipRow } from "./shared";

const OSM = { tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"], attribution: "© OpenStreetMap" };
// raised, the camera leans over the country from a little west of south, and comes closer: tilted, it takes less room
const TILT = 52, TURN = -14, CLOSER = 0.25;
const PROBLEM = new Set(["down", "likely-down"]);
// Under this zoom the map shows a country: what works is a quiet dot, only trouble keeps its symbol, and
// nothing moves. From it on the reader looks at a place: full symbols, ripples, the basemap's own names.
const NEAR = 8.5;
// the archive scripts/build_basemap.sh cuts: past it there is no basemap, so the map fades to paper
const ARCHIVE = { south: 49.3, west: 2.3, north: 51.7, east: 6.6 };
// the names a country view needs, over the markers (fr, nl, en); the basemap's come in closer
const CITIES = [
  ["Bruxelles", "Brussel", "Brussels", 50.847, 4.357], ["Anvers", "Antwerpen", "Antwerp", 51.221, 4.4], ["Gand", "Gent", "Ghent", 51.054, 3.725],
  ["Liège", "Luik", "Liège", 50.633, 5.568], ["Bruges", "Brugge", "Bruges", 51.209, 3.225], ["Namur", "Namen", "Namur", 50.467, 4.867],
  ["Charleroi", "Charleroi", "Charleroi", 50.411, 4.444], ["Mons", "Bergen", "Mons", 50.454, 3.952], ["Louvain", "Leuven", "Leuven", 50.879, 4.701],
  ["Hasselt", "Hasselt", "Hasselt", 50.93, 5.338], ["Arlon", "Aarlen", "Arlon", 49.683, 5.816], ["Courtrai", "Kortrijk", "Kortrijk", 50.828, 3.265],
  ["Ostende", "Oostende", "Ostend", 51.225, 2.92], ["Bastogne", "Bastenaken", "Bastogne", 50.004, 5.715],
];

/**
 * The map layers: key, label, on by default in Simple, in Expert.
 * @returns {[string, string, boolean, boolean][]}
 */
export const atlasLayers = () => [
  ["cov", tr("Predicted coverage"), false, false],
  ["links", tr("Links between repeaters"), false, true],
  ["fragile", tr("Fragile links and repeaters"), false, false],
  ["obs", tr("Observers"), false, true],
  ["measured", tr("Measured field probes"), false, false],
  ["relief", tr("Elevation data"), false, false],
];

/**
 * Whether a layer shows until the reader decides: the map view asks one question at a time (its state, #map?reach=1
 * the coverage, #map?fragile=1 the weak points) and each comes with its layer; home draws coverage only.
 * The coverage never shows without the field tests that checked it.
 * @param {string} key
 * @param {{view: string, mode: string, params?: Record<string, string>}} state
 * @returns {boolean}
 */
export function layerDefault(key, { view, mode, params = {} }) {
  if (key === "measured") return layerOn("cov", { view, mode, params });
  if (view === "home" || params.reach === "1") return key === "cov";
  if (view !== "map" || params.fragile === "1") return false;
  const def = atlasLayers().find((l) => l[0] === key);
  return !!def && (mode === "simple" ? def[2] : def[3]);
}
/** Whether a layer shows: the map view follows the address first. @type {typeof layerDefault} */
export const layerOn = (key, state) => (state.view === "map" && state.params?.[key] ? state.params[key] === "1" : layerDefault(key, state));

/** The towns of the country view, by name: places to check without a pointer. @returns {{name: string, lat: number, lon: number}[]} */
export const cities = () => { const lang = { fr: 0, nl: 1 }[locale().slice(0, 2)] ?? 2; return CITIES.map((c) => ({ name: c[lang], lat: c[3], lon: c[4] })); };

/** Whether the browser draws WebGL; `raised`: the WebGL 2 the map in 3D is drawn with. */
export function webglAvailable(raised = false) {
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || (!raised && c.getContext("webgl")));
  } catch {
    return false;
  }
}

function loadScript(src) {
  return new Promise((ok, ko) => {
    const s = document.createElement("script");
    s.src = src;
    s.onload = ok;
    s.onerror = () => { s.remove(); ko(new Error(`${src} did not load`)); };
    document.head.appendChild(s);
  });
}

let library = null, protocol = null;
/** The bytes of a tile of the vector basemap, as MapLibre reads them; null where there is none. */
const tileOf = async (z, x, y) => (await protocol?.tiles.get(BASEMAP())?.getZxy(z, x, y))?.data ?? null;
const BASEMAP = () => new URL("tiles/belgium.pmtiles", location.href).href;
/** MapLibre GL from vendor/, once (a failed download is tried again at the next call); resolves to the
 *  basemap: "vector" (tiles/belgium.pmtiles) or "raster". */
export function maplibre() {
  return (library ||= (async () => {
    const assets = JSON.parse(document.documentElement.dataset.mapAssets || "{}");
    if (!window.maplibregl) {
      await loadScript(assets.maplibre);
      window.maplibregl.setWorkerUrl(assets.worker);
    }
    // the Belgian vector basemap when the server has it (scripts/build_basemap.sh), else OSM rasters
    try {
      const r = await fetch("tiles/belgium.pmtiles", { headers: { Range: "bytes=0-6" }, cache: "no-cache" });
      if (r.ok && (await r.text()).startsWith("PMTiles")) {
        await loadScript(assets.pmtiles);
        window.maplibregl.addProtocol("pmtiles", (protocol = new window.pmtiles.Protocol()).tile);
        return "vector";
      }
    } catch { /* no basemap on this server */ }
    return "raster";
  })().catch((error) => { library = null; throw error; }));
}

let engine = null;
/** The 3D engine (depth.js, a script of its own in vendor/), once; null where it cannot be had: the map stays flat, and the next call tries again. */
const depthEngine = () => (engine ||= loadScript(JSON.parse(document.documentElement.dataset.mapAssets || "{}").depth).then(() => window.DEPTH)
  .catch((error) => { console.warn("atlas:", error); engine = null; return null; }));

// ---------------------------------------------------------------- the data
// Ripple frequency follows the relays of the last hour on a log scale: the busiest repeater ripples
// once per --ripple-fast, one that relayed once per --ripple-slow; silent or failing ones stay still.
const seconds = (name, fallback) => parseFloat(cssv(name)) || fallback;
function phaseOf(pk) { let h = 0; for (let i = 0; i < 8; i++) h = (h * 31 + pk.charCodeAt(i)) >>> 0; return (h % 1000) / 1000; }

// the letters of history.json's hours, as at() reads them; lower case: out for more than a day by then
/** @type {Record<string, string>} */
export const LETTER = { U: "up", Q: "uncertain", L: "likely-down", D: "down", I: "idle", R: "retired" };
/** An outage of more than a day is known, and the silence of a repeater rarely heard proves little: both stay on the map, drawn lighter than an outage that has just begun. */
const isOld = (n, now) => PROBLEM.has(n.status) && (n.measurable === false || now - (n.silent_since ?? n.outage_start ?? now - (n.gap_h || 0) * 3600) > 86400);
const rank = (status) => (PROBLEM.has(status) ? 2e6 : status === "uncertain" ? 1e6 : 0);

/** The repeaters as they are drawn, of the region and around it, and the ripples of those that relay; codes: as they were (at()). */
function nodeData(D, codes = null) {
  const fast = 1 / seconds("--ripple-fast", 1), slow = 1 / seconds("--ripple-slow", 4);
  const regional = D.nodes.filter((n) => n.region && located(n));
  const busiest = Math.max(1, ...regional.filter((n) => n.status === "up").map((n) => n.relays_1h || 0));
  const nodes = [], outside = [], ripples = [];
  for (const n of D.nodes) {
    if (!located(n)) continue;
    const code = codes?.[n.pk], status = codes ? LETTER[code?.toUpperCase()] : stateOf(n).status;
    if (!status) continue;   // replaying: nothing was known of it at that hour
    const p = { pk: n.pk, status, imp: n.importance || 0, cut: n.articulation ? 1 : 0,
      old: (codes ? code !== code.toUpperCase() : isOld(n, D.meta.generated)) ? 1 : 0 };
    const f = { type: "Feature", properties: p, geometry: { type: "Point", coordinates: [n.lon, n.lat] } };
    if (!n.region) { outside.push(f); continue; }
    p.z = rank(status) + (p.old ? -5e5 : 0) + p.imp;
    nodes.push(f);
    const r = n.relays_1h || 0;
    if (n.status === "up" && r > 0) ripples.push([n.lon, n.lat, slow + (fast - slow) * Math.log1p(r) / Math.log1p(busiest), phaseOf(n.pk)]);
  }
  return { nodes: { type: "FeatureCollection", features: nodes }, outside: { type: "FeatureCollection", features: outside }, ripples };
}

function atlasData(D, codes = null) {
  const pos = new Map(D.nodes.filter(located).map((n) => [n.pk, [n.lon, n.lat]]));
  const byPk = new Map(D.nodes.map((n) => [n.pk, n]));
  const neigh = new Map();
  for (const e of D.edges || []) {
    for (const [a, b] of [[e.a, e.b], [e.b, e.a]]) {
      if (!neigh.has(a)) neigh.set(a, []);
      neigh.get(a).push({ pk: b, w: e.w });
    }
  }
  const links = (D.edges || []).filter((e) => pos.has(e.a) && pos.has(e.b)).map((e) => ({ type: "Feature",
    properties: { a: e.a, b: e.b, w: e.w, bridge: e.bridge && byPk.get(e.a).region && byPk.get(e.b).region ? 1 : 0, far: byPk.get(e.a).region || byPk.get(e.b).region ? 0 : 1 }, geometry: { type: "LineString", coordinates: [pos.get(e.a), pos.get(e.b)] } }));
  const observers = (D.observers || []).filter((o) => Number.isFinite(o.lat) && Number.isFinite(o.lon) && !byPk.has(o.id)).map((o) => ({ type: "Feature",
    properties: { id: o.id, name: o.name, iata: o.iata || "" }, geometry: { type: "Point", coordinates: [o.lon, o.lat] } }));
  const measured = (D.evidence_layers?.measured?.cells?.rows || []).map((c) => ({ type: "Feature",
    properties: { n: c[2], ok: c[3] }, geometry: { type: "Point", coordinates: [c[1], c[0]] } }));
  const region = D.meta.region;
  const rings = (outline) => (outline || []).map((ring) => ring.map(([la, lo]) => [lo, la]));
  const areas = Object.entries(D.areas || {}).filter(([code]) => code !== region.code).map(([code, a]) => ({ type: "Feature",
    properties: { code, level: a.parent === region.code ? 1 : 2 }, geometry: { type: "MultiLineString", coordinates: rings(a.outline) } }));
  const edge = rings(outerRings(region.outline || []));
  const border = { type: "Feature", properties: {}, geometry: { type: "MultiLineString", coordinates: edge } };
  // the country as the figure: everything outside it lies under a sheet of paper
  const world = [[-180, -85], [180, -85], [180, 85], [-180, 85], [-180, -85]], { south, west, north, east } = ARCHIVE;
  const sheet = (holes) => ({ type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [world, ...holes] } });
  const fc = (features) => ({ type: "FeatureCollection", features });
  return { ...nodeData(D, codes), links: fc(links), observers: fc(observers), measured: fc(measured),
    areas: fc(areas), border: fc(edge.length ? [border] : []),
    land: fc(edge.map((ring) => ({ type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [ring] } }))),
    abroad: fc(edge.length ? [sheet(edge)] : []), beyond: fc([sheet([[[west, south], [east, south], [east, north], [west, north], [west, south]]])]), pos, byPk, neigh };
}

// the region's frame: its outline when it has one, else the analysis disc
export function regionBounds(reg) {
  let s = 90, n = -90, w = 180, e = -180;
  if (Array.isArray(reg.outline) && reg.outline.length) {
    for (const ring of reg.outline) for (const [la, lo] of ring) { s = Math.min(s, la); n = Math.max(n, la); w = Math.min(w, lo); e = Math.max(e, lo); }
  } else {
    const dLat = reg.radius_km / 111, dLon = reg.radius_km / (111 * Math.cos(reg.lat * Math.PI / 180));
    [s, n, w, e] = [reg.lat - dLat, reg.lat + dLat, reg.lon - dLon, reg.lon + dLon];
  }
  return [[w, s], [e, n]];
}

// room left on the map by the panels floating over it ([data-atlas-cover]), so the region is
// framed in what shows
function padding(container, point = false) {
  const box = container.getBoundingClientRect(), pad = { top: box.width < 600 ? 64 : 32, right: 32, bottom: 32, left: 32 };   // on a phone the buttons fill the top
  if (!box.width || !box.height) return pad;
  for (const el of document.querySelectorAll("[data-atlas-cover]")) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || r.right <= box.left || r.left >= box.right || r.bottom <= box.top || r.top >= box.bottom) continue;
    if (r.width > box.width * 0.6) pad.bottom = Math.max(pad.bottom, box.bottom - r.top + 16);   // a sheet over the lower part
    else if (r.height < 60) continue;   // the folded layers: a corner the country need not avoid
    else if (r.left - box.left < box.right - r.right) pad.left = Math.max(pad.left, r.right - box.left + 16);
    else pad.right = Math.max(pad.right, box.right - r.left + 16);
  }
  if (point) return pad;   // a single mark fits in any gap: it stands in the middle of the one left
  // keep at least 40 % of the map for the region
  const squeeze = (a, b, room) => { const over = pad[a] + pad[b] - room * 0.6; if (over > 0) { const k = (room * 0.6) / (pad[a] + pad[b]); pad[a] *= k; pad[b] *= k; } };
  // the larger side is a panel, which hides what it covers; the other a corner (the key): it gives way first
  const slight = pad.left < pad.right ? "left" : "right";
  pad[slight] = Math.max(32, Math.min(pad[slight], box.width * 0.6 - pad[slight === "left" ? "right" : "left"]));
  squeeze("left", "right", box.width);
  squeeze("top", "bottom", box.height);
  return pad;
}

// ---------------------------------------------------------------- colours and symbols
export function palette() {
  const c = (name) => cssv(name);
  return { land: c("--surface"), sun: c("--sun"), paper: c("--paper"), paper2: c("--paper-2"), ink: c("--ink"), ink2: c("--ink-2"), ink3: c("--ink-3"), rule: c("--rule"),
    rule2: c("--rule-2"), green: c("--green"), brown: c("--brown"), blue: c("--blue"), water: c("--water"), score: [1, 2, 3, 4].map((i) => c(`--score-${i}`)) };
}
// the status symbols, drawn once per theme at twice the pixel density ("down-old": an outage of more than a day)
function glyphCanvas(name) {
  const old = name.endsWith("-old"), s = st(old ? name.slice(0, -4) : name), size = 32, cv = document.createElement("canvas");
  cv.width = cv.height = size;
  const x = cv.getContext("2d");
  x.scale(size / 16, size / 16);
  if (old) { x.translate(8, 8); x.scale(0.78, 0.78); x.translate(-8, -8); }
  drawGlyph(x, s.shape, cssv(s.color), cssv("--paper"), old);
  return cv;
}
export function statusImage(name) {
  const cv = glyphCanvas(name), { width, height } = cv;
  return { width, height, data: cv.getContext("2d").getImageData(0, 0, width, height).data };
}
// paper growing towards the edges of the basemap archive, where its tiles stop
function fadeCanvas(paper) {
  const cv = document.createElement("canvas"), n = (cv.width = cv.height = 128), x = cv.getContext("2d");
  x.fillStyle = paper;
  x.fillRect(0, 0, 1, 1);
  const [r, g, b] = x.getImageData(0, 0, 1, 1).data, img = x.createImageData(n, n);
  for (let j = 0; j < n; j++) for (let i = 0; i < n; i++) {
    const edge = Math.min(i, j, n - 1 - i, n - 1 - j) / (n * 0.09), a = edge >= 1 ? 0 : (1 - edge) ** 1.5;
    img.data.set([r, g, b, Math.round(255 * a)], 4 * (j * n + i));
  }
  x.putImageData(img, 0, 0);
  return cv;
}
// the hatch of what nobody measured, as the pages draw it
function hatchImage() {
  const size = 16, cv = document.createElement("canvas");
  cv.width = cv.height = size;
  const x = cv.getContext("2d");
  x.fillStyle = cssv("--surface"); x.fillRect(0, 0, size, size);
  x.strokeStyle = cssv("--rule-2"); x.lineWidth = 1.5;
  for (const d of [-size, 0, size]) { x.beginPath(); x.moveTo(d, size); x.lineTo(d + size, 0); x.stroke(); }
  return { width: size, height: size, data: x.getImageData(0, 0, size, size).data };
}
// a repeater outside the analysis, or a square tested in the street: "met" when at least half the pings were answered, "missed"
function pointImage(id) {
  const size = 32, cv = document.createElement("canvas");
  cv.width = cv.height = size;
  const x = cv.getContext("2d");
  x.scale(2, 2);
  const out = id === "outside", ink = cssv(out ? "--ink-2" : "--ink");
  x.beginPath();
  if (out) x.arc(8, 8, 2.6, 0, 7); else x.rect(5, 5, 6, 6);
  x.fillStyle = id === "met" ? ink : cssv("--paper"); x.fill(); x.lineWidth = 1.1; x.strokeStyle = ink; x.stroke();
  return { width: size, height: size, data: x.getImageData(0, 0, size, size).data };
}
/**
 * What P(reach the main mesh) means for a handheld in the street, best first: from, ink, opacity, words. Every map and
 * key reads it here. Green starts where a try works more often than it fails; the words hold against the field tests
 * (wardrive.reliability: 71 %, 58 % and 47 % answered on 24 December 2026).
 * @returns {[number, string, number, string][]}
 */
export const coverageClasses = () => [
  [0.8, "--green", 0.65, tr("Works most of the time")],
  [0.5, "--green", 0.42, tr("Works more often than it fails")],
  [0.2, "--ink-2", 0.2, tr("Uncertain: often fails")],
];
export async function coverageCanvas(grid) {
  const bytes = await gridBytes(grid), n = grid.size, cv = document.createElement("canvas");
  cv.width = cv.height = n;
  const x = cv.getContext("2d");
  const inks = coverageClasses().map(([from, ink, opacity]) => {
    x.fillStyle = cssv(ink);
    x.fillRect(0, 0, 1, 1);
    const [r, g, b] = x.getImageData(0, 0, 1, 1).data;
    return { from: from * 250, rgba: [r, g, b, Math.round(opacity * 255)] };
  }), img = x.createImageData(n, n);
  for (let k = 0; k < n * n; k++) {
    const ink = bytes[k] < 255 && inks.find((c) => bytes[k] >= c.from);
    if (ink) img.data.set(ink.rgba, 4 * k);
  }
  x.putImageData(img, 0, 0);
  return cv;
}
export function elevationCanvas(grid) {
  const [cols, rows] = grid.size, cv = document.createElement("canvas");
  cv.width = cols; cv.height = rows;
  const x = cv.getContext("2d"), z = grid.elevation_m, min = Math.min(...z), max = Math.max(...z), brown = cssv("--brown");
  // contour ink: darker is higher
  for (let j = 0; j < rows; j++) for (let i = 0; i < cols; i++) {
    x.fillStyle = `color-mix(in srgb, ${brown} ${Math.round(100 * (z[j * cols + i] - min) / (max - min || 1))}%, transparent)`;
    x.fillRect(i, rows - j - 1, 1, 1);
  }
  return cv;
}
export const gridCorners = (south, west, north, east) => [[west, north], [east, north], [east, south], [west, south]];

// ---------------------------------------------------------------- MapLibre style
function vectorBase(C) {
  const name = ["coalesce", ["get", "name:" + locale().slice(0, 2)], ["get", "name"]];
  return [
    { id: "earth", type: "fill", source: "base", "source-layer": "earth", paint: { "fill-color": C.paper } },
    { id: "urban", type: "fill", source: "base", "source-layer": "landuse", filter: ["in", ["get", "kind"], ["literal", ["residential", "urban_area", "industrial", "commercial"]]],
      paint: { "fill-color": C.paper2 } },
    { id: "water", type: "fill", source: "base", "source-layer": "water", filter: ["==", ["geometry-type"], "Polygon"], paint: { "fill-color": C.water } },
    // the same layer holds the rivers as lines: filled, each would draw a false lake between its bends
    { id: "waterways", type: "line", source: "base", "source-layer": "water", filter: ["all", ["==", ["geometry-type"], "LineString"], ["in", ["get", "kind"], ["literal", ["river", "canal"]]]],
      paint: { "line-color": C.water, "line-width": ["interpolate", ["linear"], ["zoom"], 8, 0.6, 14, 2.4] } },
    { id: "roads-major", type: "line", source: "base", "source-layer": "roads", filter: ["in", ["get", "kind"], ["literal", ["highway", "major_road"]]],
      paint: { "line-color": C.rule, "line-width": ["interpolate", ["linear"], ["zoom"], 7, 0.4, 14, 2.2] } },
    { id: "roads-minor", type: "line", source: "base", "source-layer": "roads", minzoom: 12, filter: ["in", ["get", "kind"], ["literal", ["medium_road", "minor_road"]]],
      paint: { "line-color": C.rule, "line-width": ["interpolate", ["linear"], ["zoom"], 12, 0.3, 16, 1.6] } },
    { id: "buildings", type: "fill", source: "base", "source-layer": "buildings", minzoom: 14, paint: { "fill-color": C.paper2, "fill-outline-color": C.rule } },
    { id: "boundaries", type: "line", source: "base", "source-layer": "boundaries", filter: ["<=", ["get", "kind_detail"], 4],
      paint: { "line-color": C.ink2, "line-width": 0.6, "line-dasharray": [4, 2] } },
    { id: "places", type: "symbol", source: "base", "source-layer": "places", filter: ["==", ["get", "kind"], "locality"],
      layout: { "text-field": name, "text-font": ["Noto Sans Regular"], "text-size": ["interpolate", ["linear"], ["zoom"], 7, 10, 13, 13],
        "symbol-sort-key": ["get", "min_zoom"], "text-padding": 6 },
      paint: { "text-color": C.ink2, "text-halo-color": C.paper, "text-halo-width": 1.4 } },
  ];
}
/** The paper and the basemap under the data, as a style: the atlas and the mini-maps share it. */
export function basemapStyle(C, base) {
  const sources = {}, layers = [{ id: "paper", type: "background", paint: { "background-color": C.paper } }];
  if (base === "vector") {
    sources.base = { type: "vector", url: "pmtiles://" + BASEMAP(), attribution: "© OpenStreetMap · Protomaps" };
    layers.push(...vectorBase(C));
  } else {
    sources.osm = { type: "raster", tiles: OSM.tiles, tileSize: 256, maxzoom: 19, attribution: OSM.attribution };
    // the OSM sheet reprinted in grey on the paper: no colour of its own competes with the data inks
    layers.push({ id: "osm", type: "raster", source: "osm", paint: isDark()
      ? { "raster-saturation": -1, "raster-brightness-min": 0.92, "raster-brightness-max": 0.06, "raster-contrast": -0.2, "raster-opacity": 0.6 }
      : { "raster-saturation": -1, "raster-contrast": -0.25, "raster-brightness-min": 0.3, "raster-opacity": 0.5 } });
  }
  const style = { version: 8, sources, layers };
  if (base === "vector") style.glyphs = new URL("tiles/fonts/", location.href).href + "{fontstack}/{range}.pbf";  // URL() would encode the braces
  return style;
}
const COVERAGE = { id: "coverage", type: "raster", source: "coverage", paint: { "raster-opacity": 1, "raster-fade-duration": 0, "raster-resampling": "nearest" } };
const coverageSource = (canvas, grid) => ({ type: "canvas", canvas, animate: false, coordinates: gridCorners(...grid.bounds[0], ...grid.bounds[1]) });
function atlasStyle(C, D, data, cov, base) {
  const geo = (d) => ({ type: "geojson", data: d });
  const empty = { type: "FeatureCollection", features: [] };
  const style = basemapStyle(C, base), { sources, layers } = style;
  Object.assign(sources, { nodes: geo(data.nodes), outside: geo(data.outside), links: geo(data.links), observers: geo(data.observers),
    measured: geo(data.measured), areas: geo(data.areas), border: geo(data.border), land: geo(data.land), abroad: geo(data.abroad), beyond: geo(data.beyond),
    choro: geo(empty), focus: geo(empty), focuslinks: geo(empty), reach: geo(empty),
    veil: geo({ type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [[[-180, -85], [180, -85], [180, 85], [-180, 85], [-180, -85]]] } }) });
  const vector = base === "vector";
  if (vector) {
    // the country stands on the page as a lighter sheet, under its own water and roads
    layers.splice(layers.findIndex((l) => l.id === "earth") + 1, 0, { id: "land", type: "fill", source: "land", paint: { "fill-color": C.land } });
    layers.find((l) => l.id === "places").minzoom = NEAR;
  }
  if (cov) {
    sources.coverage = coverageSource(cov, D.coverage.grid);
    layers.push(COVERAGE);
  }
  layers.push({ id: "abroad", type: "fill", source: "abroad", paint: { "fill-color": C.paper, "fill-opacity": 0.8, "fill-antialias": false } });
  if (vector) {
    sources.fade = { type: "canvas", canvas: fadeCanvas(C.paper), animate: false, coordinates: gridCorners(ARCHIVE.south, ARCHIVE.west, ARCHIVE.north, ARCHIVE.east) };
    layers.push({ id: "fade", type: "raster", source: "fade", paint: { "raster-fade-duration": 0 } },
      { id: "beyond", type: "fill", source: "beyond", paint: { "fill-color": C.paper, "fill-antialias": false } });
  }
  const byZoom = (...stops) => ["interpolate", ["linear"], ["zoom"], ...stops], weight = ["ln", ["+", 1, ["get", "w"]]];
  const icon = { "icon-allow-overlap": true, "icon-ignore-placement": true, "symbol-sort-key": ["get", "z"],
    "icon-image": ["concat", "st-", ["get", "status"], ["case", ["==", ["get", "old"], 1], "-old", ""]] };
  layers.push(
    { id: "areas", type: "line", source: "areas", filter: ["==", ["get", "level"], 2],
      paint: { "line-color": C.ink2, "line-opacity": byZoom(8.5, 0.38, 10, 0), "line-width": byZoom(6, 0.5, 9, 0.9) } },
    { id: "border", type: "line", source: "border", layout: { "line-join": "round" }, // close up, the basemap draws both borders finer than these outlines
      paint: { "line-color": C.ink, "line-opacity": byZoom(8.5, 1, 10.5, 0.3), "line-width": byZoom(6, 1.1, 10, 1.8) } },
    { id: "links", type: "line", source: "links", layout: { "line-cap": "round" },
      paint: { "line-color": C.ink2, "line-opacity": byZoom(6, ["match", ["get", "far"], 1, 0.03, 0.11], 8, ["match", ["get", "far"], 1, 0.06, 0.2], 10, ["match", ["get", "far"], 1, 0.2, 0.42]), "line-width": byZoom(6, ["interpolate", ["linear"], weight, 0, 0.3, 8, 1.1],
        11, ["interpolate", ["linear"], weight, 0, 0.6, 8, 3]) } },
    { id: "fragile-links", type: "line", source: "links", filter: ["all", ["==", ["get", "bridge"], 1], ["==", ["get", "far"], 0]], layout: { visibility: "none", "line-cap": "round" },
      // ink, not the red of an outage: what is fragile still works
      paint: { "line-color": C.ink, "line-width": byZoom(6, 1.2, 11, 2.6) } },
    { id: "measured", type: "symbol", source: "measured", layout: { "icon-image": ["case", [">=", ["get", "ok"], ["/", ["get", "n"], 2]], "met", "missed"],
      "icon-allow-overlap": true, "icon-ignore-placement": true, "icon-size": byZoom(6, 0.15, 9, 0.35, 11, 0.7, 13, 1.3) } },
    { id: "outside", type: "symbol", source: "outside", layout: { "icon-image": "outside", "icon-allow-overlap": true, "icon-ignore-placement": true, "icon-size": byZoom(6, 0.3, 12, 0.9) },
      paint: { "icon-opacity": byZoom(6, 0.35, 10, 1) } },
    { id: "observers", type: "circle", source: "observers", paint: { "circle-radius": byZoom(6, 2.2, 10, 3.8), "circle-color": C.paper, "circle-stroke-color": C.blue, "circle-stroke-width": byZoom(6, 1.2, 10, 1.8) } },
    { id: "nodes-calm", type: "circle", source: "nodes", maxzoom: NEAR, paint: { "circle-radius": byZoom(5, 1.3, 7, 2.1, NEAR, 3.1),
      "circle-color": ["match", ["get", "status"], "up", C.green, C.paper], "circle-stroke-color": ["match", ["get", "status"], "up", C.land, C.ink2], "circle-stroke-width": byZoom(6, 0.4, NEAR, 0.9) } },
    { id: "nodes-up", type: "symbol", source: "nodes", minzoom: NEAR, layout: { ...icon, "icon-size": byZoom(NEAR, 0.72, 13, 1.15) } },
    { id: "fragile-nodes", type: "circle", source: "nodes", layout: { visibility: "none" },
      paint: { "circle-radius": byZoom(6, 4.5, 12, 11), "circle-color": "rgba(0,0,0,0)", "circle-stroke-color": C.ink, "circle-stroke-width": byZoom(6, 1.1, 12, 1.8) } },
    { id: "nodes", type: "symbol", source: "nodes", layout: { ...icon,
      "icon-size": byZoom(6, ["match", ["get", "status"], "uncertain", 0.44, 0.62], 9, ["match", ["get", "status"], "uncertain", 0.72, 0.92], 13, 1.2) } },
  );
  // the provinces as one figure, over everything else (areas()): a step of the score's earths each, hatched when not measured
  layers.push(
    { id: "choro", type: "fill", source: "choro", filter: [">", ["get", "step"], 0], layout: { "fill-sort-key": ["get", "z"] }, paint: { "fill-color": ["match", ["get", "step"], 1, C.score[0], 2, C.score[1], 3, C.score[2], C.score[3]] } },
    { id: "choro-none", type: "fill", source: "choro", filter: ["==", ["get", "step"], 0], paint: { "fill-pattern": "hatch" } },
    { id: "choro-line", type: "line", source: "choro", layout: { "line-join": "round", "line-sort-key": ["get", "from"] }, paint: { "line-color": ["case", ["==", ["get", "from"], 1], C.ink, C.paper], "line-width": ["case", ["==", ["get", "from"], 1], 3.5, 1.5] } },
  );
  if (vector) {
    sources.cities = geo({ type: "FeatureCollection", features: cities().map((c, i) => ({ type: "Feature", properties: { name: c.name, i }, geometry: { type: "Point", coordinates: [c.lon, c.lat] } })) });
    layers.push({ id: "cities", type: "symbol", source: "cities", maxzoom: NEAR, layout: { "text-field": ["get", "name"], "text-font": ["Noto Sans Regular"], "text-size": byZoom(6, 11, NEAR, 14),
      "symbol-sort-key": ["get", "i"], "text-padding": 8 }, paint: { "text-color": C.ink, "text-halo-color": C.land, "text-halo-width": 1.8 } });
  }
  layers.push(
    { id: "veil", type: "fill", source: "veil", layout: { visibility: "none" }, paint: { "fill-color": C.paper, "fill-opacity": 0.76 } },
    { id: "focus-links", type: "line", source: "focuslinks", layout: { "line-cap": "round" },
      paint: { "line-color": C.ink, "line-opacity": ["case", ["==", ["get", "bridge"], 1], 1, 0.5],
        "line-width": ["interpolate", ["linear"], weight, 0, 0.8, 8, 3] } },
    // the one chosen stands on the brand's yellow; the one under the pointer, or in an incident, is ringed
    { id: "focus-ring", type: "circle", source: "focus", filter: ["has", "ring"], paint: { "circle-radius": ["match", ["get", "ring"], "chosen", 13, 10],
      "circle-color": ["match", ["get", "ring"], "chosen", C.sun, "rgba(0,0,0,0)"], "circle-stroke-color": C.ink, "circle-stroke-width": ["match", ["get", "ring"], "chosen", 2, 1.5] } },
    { id: "focus-nodes", type: "symbol", source: "focus", filter: ["!", ["has", "ring"]], layout: { ...icon, "icon-size": byZoom(6, 0.75, 13, 1.2) } },
    { id: "reach-lines", type: "line", source: "reach", filter: ["==", ["geometry-type"], "LineString"],
      paint: { "line-color": C.ink, "line-width": ["+", 1, ["*", 3, ["get", "p"]]], "line-dasharray": [2, 1.5] } },
    { id: "reach-point", type: "circle", source: "reach", filter: ["==", ["geometry-type"], "Point"],
      paint: { "circle-radius": 7, "circle-color": C.sun, "circle-stroke-color": C.ink, "circle-stroke-width": 2 } },
  );
  return style;
}
// which repeaters each layer draws: trouble alone in "nodes", over everything that works
const TROUBLE = ["in", ["get", "status"], ["literal", ["uncertain", "likely-down", "down"]]];
const NODE_LAYERS = { "nodes-calm": ["in", ["get", "status"], ["literal", ["up", "idle"]]], "nodes-up": ["!", TROUBLE], nodes: TROUBLE, "fragile-nodes": ["==", ["get", "cut"], 1] };

// ---------------------------------------------------------------- ripples (WebGL)
// One draw call for every relaying repeater: a ring grows from the node and fades, at the node's
// own frequency (atlasData). The phase comes from the clock in the shader, so a frame costs the
// GPU a few hundred points and the main thread nothing but a repaint.
function rippleLayer(points, still, colour) {
  let program, buffer, count = 0, uMatrix, uTime, uScale, uColor, map;
  const vs = `attribute vec2 a_pos; attribute vec2 a_wave; uniform mat4 u_matrix; uniform float u_time; uniform float u_scale;
    varying float v_phase; void main() { v_phase = fract(u_time * a_wave.x + a_wave.y);
    gl_Position = u_matrix * vec4(a_pos, 0.0, 1.0); gl_PointSize = (6.0 + 22.0 * v_phase) * u_scale; }`;
  const fs = `precision mediump float; uniform vec4 u_color; varying float v_phase; void main() {
    float r = length(gl_PointCoord - 0.5) * 2.0; float ring = smoothstep(0.78, 0.86, r) * (1.0 - smoothstep(0.92, 1.0, r));
    gl_FragColor = u_color * ring * (1.0 - v_phase) * 0.75; }`;
  const merc = (lon, lat) => [(lon + 180) / 360, (180 - (180 / Math.PI) * Math.log(Math.tan(Math.PI / 4 + lat * Math.PI / 360))) / 360];
  function upload(gl, pts) {
    const data = new Float32Array(pts.length * 4);
    pts.forEach(([lon, lat, f, o], i) => { const [x, y] = merc(lon, lat); data.set([x, y, f, o], i * 4); });
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    count = pts.length;
  }
  return {
    id: "ripples", type: "custom", renderingMode: "2d",
    onAdd(m, gl) {
      map = m;
      const shader = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); return s; };
      program = gl.createProgram();
      gl.attachShader(program, shader(gl.VERTEX_SHADER, vs));
      gl.attachShader(program, shader(gl.FRAGMENT_SHADER, fs));
      gl.linkProgram(program);
      uMatrix = gl.getUniformLocation(program, "u_matrix"); uTime = gl.getUniformLocation(program, "u_time");
      uScale = gl.getUniformLocation(program, "u_scale"); uColor = gl.getUniformLocation(program, "u_color");
      buffer = gl.createBuffer();
      upload(gl, points);
    },
    render(gl, args) {
      if (!count || still()) return;
      gl.useProgram(program);
      // MapLibre 5: mainMatrix projects mercator coordinates in [0, 1], which is what upload() wrote
      gl.uniformMatrix4fv(uMatrix, false, new Float32Array(args.defaultProjectionData?.mainMatrix || args.modelViewProjectionMatrix));
      gl.uniform1f(uTime, (performance.now() / 1000) % 3600);
      gl.uniform1f(uScale, devicePixelRatio * Math.min(1.25, Math.max(0.7, (map.getZoom() - 5) / 5)));
      const c = colour().match(/[\da-f]{2}/gi)?.map((h) => parseInt(h, 16) / 255) || [0.2, 0.4, 0.3];
      gl.uniform4f(uColor, c[0], c[1], c[2], 1);
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      const pos = gl.getAttribLocation(program, "a_pos"), wave = gl.getAttribLocation(program, "a_wave");
      gl.enableVertexAttribArray(pos); gl.vertexAttribPointer(pos, 2, gl.FLOAT, false, 16, 0);
      gl.enableVertexAttribArray(wave); gl.vertexAttribPointer(wave, 2, gl.FLOAT, false, 16, 8);
      gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.drawArrays(gl.POINTS, 0, count);
    },
  };
}

// ---------------------------------------------------------------- the engine
/**
 * Build the atlas in `container`. opts: report, paused, onNode(pk), onPoint(lat, lon) (a click on the
 * empty map in the map view), onNear(near) (the view came close enough for ripples, or left), onAt(codes)
 * (a replay moved or ended: the key counts what the map shows), onArea(code) (a click on a province areas() filled), onError(). Returns the handle the React stage drives.
 */
export function createAtlas(container, { report, paused = false, living = true, onNode, onPoint, onNear, onAt, onArea, onError }) {
  const S = { depth: false, engine: null, lift: 0, home: 0, ground: null, deep: null, living, alive: null, veiled: false, rising: 0, report, data: null, map: null, base: null, view: null, state: { view: null, mode: "simple", params: {} },
    focus: null, filter: null, hover: null, reach: null, reachLabel: null, fitted: false, paused, dead: false, turn: 0, near: false, codes: null, highlight: null, cut: null, inks: null, fills: null, labels: [] };
  const host = document.createElement("div");
  host.className = "atlas-map";
  container.appendChild(host);
  const tip = pointerTip(container);
  const credit = document.createElement("div");
  credit.className = "atlas-credit";
  container.appendChild(credit);
  // the middle of what shows, for whoever checks a point from the keyboard
  const aim = document.createElement("p");
  aim.className = "atlas-aim";
  aim.hidden = true;
  aim.innerHTML = `<i></i><span>${esc(tr("Arrows move the map, Enter checks the middle."))}</span>`;
  container.appendChild(aim);
  const middle = () => { const p = padding(container, true), box = container.getBoundingClientRect(); return [(box.width + p.left - p.right) / 2, (box.height + p.top - p.bottom) / 2]; };
  const motion = reducedMotion();
  const frozen = () => S.paused || motion.matches || !!S.codes;
  const still = () => frozen() || !S.near || S.lift > 0;   // the ripples: they lie flat, and a raised map says it with columns
  const quiet = () => frozen() || !(S.near || S.lift > 0);   // every movement: raised, packets run along the links from afar too

  // ripples need a repaint per frame: about 30 a second is smooth for rings that take 1 to 4 s
  let clock = 0;
  function rippleLoop() {
    cancelAnimationFrame(clock);
    let last = 0;
    const tick = (now) => {
      if (S.dead || !S.map || !S.view || quiet() || document.hidden) { clock = 0; return; }
      if (now - last > 32) { last = now; S.map.triggerRepaint(); }
      clock = requestAnimationFrame(tick);
    };
    clock = requestAnimationFrame(tick);
  }
  const onVisibility = () => { if (!document.hidden) rippleLoop(); };
  document.addEventListener("visibilitychange", onVisibility);
  motion.addEventListener?.("change", rippleLoop);

  function nodeTip(n) {
    const name = `<b class="engine-tip-name">${esc(n.name)}</b>`;
    // replaying: its state at that hour, and none of the present's figures
    if (S.codes) return name + tipRow(tr("State"), esc(st(LETTER[S.codes[n.pk]?.toUpperCase()] || "idle").label));
    return `${name}${tipRow(tr("State"), esc(stateOf(n).label))}${tipRow(tr("Last heard"), ago(n.gap_h))}${tipRow(tr("Relays in the last hour"), fmt(n.relays_1h || 0, 0))}${n.up7 == null ? "" : tipRow(tr("Available, last 7 days"), pct(n.up7, n.up7 > 0.99 && n.up7 < 1 ? 1 : 0))}`;
  }
  // ripples start and stop as the reader comes closer or steps back: from afar nothing redraws on its own
  function nearness() {
    container.toggleAttribute("data-close", S.map.getZoom() >= 8);   // room for the provinces' names (tokens.css)
    const near = S.map.getZoom() >= NEAR;
    if (near === S.near) return;
    S.near = near;
    onNear?.(near);
    rippleLoop();
  }
  const visible = (ids) => ids.filter((id) => S.map.getLayer(id) && S.map.getLayoutProperty(id, "visibility") !== "none");
  function events(map) {
    const nodeLayers = ["focus-nodes", "nodes", "nodes-up", "nodes-calm", "outside"];
    let hovered = null;
    // the graphics chip was taken away and given back: MapLibre redraws its own layers, not ours, and stops half-way
    // when it measures a raised ground whose style has not come back
    map.on("webglcontextlost", () => { map.terrain = null; });
    map.on("webglcontextrestored", () => restyle());
    map.on("mousemove", (ev) => {
      const reach = S.near ? 2 : 4, at = [[ev.point.x - reach, ev.point.y - reach], [ev.point.x + reach, ev.point.y + reach]];   // a country-view dot is small
      const pk = S.deep?.pick(ev.point) || map.queryRenderedFeatures(at, { layers: visible(nodeLayers) })[0]?.properties.pk || null;
      map.getCanvas().style.cursor = pk ? "pointer" : S.view === "map" && S.state.params.reach === "1" ? "crosshair" : "";
      if (pk !== hovered) { hovered = pk; S.over = pk; overlay(); if (!pk) tip.hide(); }
      const n = pk && S.data.byPk.get(pk);
      if (n) tip.show(ev.originalEvent, nodeTip(n));
      else if (!pk) {
        const o = map.queryRenderedFeatures(ev.point, { layers: visible(["observers"]) })[0];
        if (o) tip.show(ev.originalEvent, `<b class="engine-tip-name">${esc(o.properties.name)}</b>${tipRow(tr("Observer"), esc(o.properties.iata))}`);
        else {
          const p = S.alive?.pick(ev.point);
          if (p) tip.show(ev.originalEvent, `<b class="engine-tip-name">${esc(p.name || tr("Aircraft"))}</b>${tipRow(tr("Altitude"), `${fmt(p.alt, 0)} m`)}${tipRow(tr("Speed"), `${fmt(p.speed * 3.6, 0)} km/h`)}`);
          else tip.hide();
        }
      }
    });
    map.getCanvas().addEventListener("mouseleave", () => { hovered = S.over = null; overlay(); tip.hide(); });
    const canvas = map.getCanvas(), aims = () => S.view === "map" && S.state.params.reach === "1";
    canvas.addEventListener("focus", () => {
      if (!aims() || !canvas.matches(":focus-visible")) return;
      const [x, y] = middle();
      aim.style.left = `${x}px`; aim.style.top = `${y}px`;
      aim.hidden = false;
    });
    canvas.addEventListener("blur", () => { aim.hidden = true; });
    canvas.addEventListener("keydown", (ev) => {
      if (ev.key !== "Enter" || !aims()) return;
      ev.preventDefault();
      const at = map.unproject(middle());
      onPoint?.(at.lat, at.lng);
    });
    map.on("click", (ev) => {
      if (S.fills) {
        const over = map.queryRenderedFeatures(ev.point, { layers: ["choro", "choro-none"] }).sort((a, b) => b.properties.z - a.properties.z)[0];
        if (over) onArea?.(over.properties.code);
        return;
      }
      const box = [[ev.point.x - 6, ev.point.y - 6], [ev.point.x + 6, ev.point.y + 6]];
      const hit = S.deep?.pick(ev.point, 9) || map.queryRenderedFeatures(box, { layers: visible(nodeLayers) })[0]?.properties.pk;
      if (hit) { tip.hide(); onNode?.(hit); return; }
      if (S.view === "map") onPoint?.(ev.lngLat.lat, ev.lngLat.lng);
    });
    map.on("movestart", tip.hide);
    map.on("zoom", () => { nearness(); raise(); });
  }
  // status symbols are drawn on demand in the current theme's inks (and again after a new style)
  function images(map) {
    map.on("styleimagemissing", ({ id }) => {
      if (map.hasImage(id)) return;
      if (id === "hatch") map.addImage(id, hatchImage(), { pixelRatio: 2 });
      else if (["outside", "met", "missed"].includes(id)) map.addImage(id, pointImage(id), { pixelRatio: 2 });
      else if (id.startsWith("st-")) map.addImage(id, statusImage(id.slice(3)), { pixelRatio: 2 });
    });
  }
  // ---- the third dimension
  /** What a new style lost: the layers drawn by hand and, in 3D, the raised ground. */
  function dress() {
    const map = S.map;
    map.addLayer(rippleLayer(S.data.ripples, still, () => S.inks.green), "nodes-up");
    S.deep = S.alive = null;   // setDepth() raises a map that has just been built
    if (S.lift > 0) deepen();
  }
  // the ground's makers are named while it is drawn (their licences ask for it)
  function sources() { credit.querySelector("span")?.remove(); credit.insertAdjacentHTML("beforeend", `<span>${S.map?.getTerrain?.() ? " · Digitaal Vlaanderen · SPW · Copernicus" : ""}${(S.report.meta.region.sky && S.alive?.credit) || ""}</span>`); }
  const scale = () => Math.min(1, Math.max(0.45, container.clientHeight / 600)), rise = () => (S.ground ? S.lift * S.engine.exaggeration(S.map.getZoom()) : 0), time = () => (quiet() ? -1 : (performance.now() / 1000) % 3600);
  function deepen() {
    const map = S.map;
    if (S.ground) {
      window.maplibregl.addProtocol("ground", S.engine.groundTile);
      const dem = (times) => ({ type: "raster-dem", tiles: [`ground://${times}/{z}/{x}/{y}`], encoding: "terrarium", tileSize: 256, minzoom: 5, maxzoom: 9 });
      map.addSource("ground", dem(1));
      map.addSource("shade", dem(6));
      map.addLayer({ id: "shade", type: "hillshade", source: "shade", paint: { "hillshade-exaggeration": 0.4, "hillshade-shadow-color": S.inks.ink3, "hillshade-highlight-color": S.inks.land, "hillshade-accent-color": "rgba(0,0,0,0)" } }, floor());
      map.setTerrain({ source: "ground", exaggeration: 0.001 });
    }
    S.deep = S.engine.depthLayer({ size: scale, lift: () => S.lift, rise, time, light: () => S.alive?.light(),
      colours: { arc: cssv("--green"), spark: cssv("--ink"), states: Object.fromEntries(STATUSES.map((s) => [s, cssv(st(s).color)])) }, glyph: glyphCanvas, dark: isDark() });
    map.addLayer(S.deep);
    enliven();
    raise();
  }
  const soil = (land, water) => { S.map.setPaintProperty("land", "fill-color", land); S.map.setPaintProperty("water", "fill-color", water); };
  /** The first layer of the data: the ground goes under it. */
  const floor = () => (S.map.getLayer("coverage") ? "coverage" : "abroad");
  const clear = (...ids) => { for (const id of ids) if (S.map?.getLayer(id)) S.map.removeLayer(id); };
  /** The scenery (living.js), under every symbol and name, or its end. */
  function enliven() {
    const map = S.map, on = S.living && S.lift >= 0 && !!S.deep, vector = S.base === "vector";
    if (on && !S.alive) {
      if (vector) {
        const { land, water, layers } = S.engine.greens(isDark());
        for (const layer of layers) map.addLayer(layer, "water");
        soil(land, water);
      }
      S.alive = S.engine.livingLayer({ ground: S.ground, lift: () => S.lift, rise, time, size: scale, dark: isDark(), tile: vector ? tileOf : async () => null, nodes: [...S.data.pos.values()], outline: S.report.meta.region.outline || [],
        shown: () => !S.veiled && !S.fills && !S.codes, charted: () => ["cov", "links", "fragile", "relief"].some((k) => layerOn(k, S.state)), sky: async (near) => (S.report.meta.region.sky ? (await fetch("api/v1/sky" + near)).json() : null), box: container, tr, locale: locale() });
      map.addLayer(S.alive, "measured");
      map.addLayer(S.alive.under, floor());
      if (vector) map.moveLayer("places", "cities");      // names stay over the woods
    } else if (!on && S.alive) {
      clear("soil", "living", "woods", "greens");
      if (vector) { map.moveLayer("places", floor()); soil(S.inks.land, S.inks.water); }
      S.alive = null;
    }
    sources();
  }
  /** The ground at the height of this zoom; MapLibre reads the property at each frame. */
  function raise() {
    if (!S.map?.terrain) return;
    S.map.terrain.exaggeration = Math.max(0.001, S.lift * S.engine.exaggeration(S.map.getZoom()));
    S.map.painter.terrainFacilitator.depthDirty = true;   // else names and dots are hidden by the ground as it was
  }
  function flatten() {
    const map = S.map;
    S.deep = null;
    enliven();
    map.setTerrain(null);
    sources();
    clear("depth", "shade");
    for (const id of ["shade", "ground"]) if (map.getSource(id)) map.removeSource(id);
  }
  /** Raise or flatten the map, the camera leaning over it or straightening as it does. False when the 3D engine did not load: the map is still flat. */
  async function setDepth(on) {
    if (on === S.depth) return;
    S.depth = on;
    await ready;
    if (on && S.map) S.ground = (S.engine = await depthEngine()) && await S.engine.loadGround();
    const map = S.map;
    if (S.dead || !map || S.depth !== on) return;
    if (on && !S.engine) {      // fit() may have leaned the camera already, and brought it closer
      S.depth = false;
      if (Math.abs(map.getZoom() - S.home - CLOSER) < 0.05) fit(false); else map.easeTo({ pitch: 0, bearing: 0, duration: 0 });
      return false;
    }
    for (const hand of [map.dragRotate, map.touchZoomRotate, map.keyboard]) hand[on ? "enableRotation" : "disableRotation"]?.();
    map.dragRotate[on ? "enable" : "disable"]();
    map.touchPitch[on ? "enable" : "disable"]();
    if (on && !S.deep) { deepen(); apply(); }
    cancelAnimationFrame(S.rising);
    const from = S.lift, start = performance.now(), span = motion.matches ? 0 : on ? 1100 : 500;
    const home = Math.abs(map.getZoom() - S.home - (on ? 0 : CLOSER)) < 0.05;   // the country as it was framed: frame it again
    if (home) fit(true, span);
    else map.easeTo({ pitch: on ? TILT : 0, bearing: on ? TURN : 0, duration: span });
    const step = (now) => {
      if (S.dead || S.depth !== on) return;
      const t = span ? Math.min(1, Math.max(0, (now - start) / span)) : 1;
      S.lift = from + ((on ? 1 : 0) - from) * (1 - (1 - t) ** 3);
      raise();
      map.triggerRepaint();
      if (t < 1) S.rising = requestAnimationFrame(step);
      else { if (!on) flatten(); apply(); rippleLoop(); }
    };
    step(start);
  }
  /** Hand the raised map its columns and arcs: every repeater, or the ones singled out, with their links or the busiest. */
  function stand(singled, links) {
    if (!S.deep) return;
    if (S.fills) { S.deep.set([], []); return; }     // the provinces are the figure
    const { byPk, pos, nodes: drawn } = S.data, now = new Map(drawn.features.map((f) => [f.properties.pk, f.properties]));
    const busiest = Math.max(1, ...drawn.features.map((f) => byPk.get(f.properties.pk).relays_24h || 0));
    const foot = (pk) => { const [lon, lat] = pos.get(pk); return { pk, lon, lat, ground: S.engine.heightAt(S.ground, lat, lon) }; };
    const keep = singled ? new Set(singled) : null, { columnHeight } = S.engine;
    const columns = drawn.features.filter((f) => !keep || keep.has(f.properties.pk)).map(({ properties: { pk, status } }) => ({ status, ...foot(pk),
      // replaying, nothing is known of the traffic of that hour: every column is as tall as another
      height: S.codes ? columnHeight(1, 8) : columnHeight(byPk.get(pk).relays_24h, busiest), head: !["up", "idle"].includes(status) || !!keep }));
    const lines = S.codes ? [] : links || busiestLinks();
    const top = Math.log1p(Math.max(1, ...lines.map((l) => l.w)));
    S.deep.set(columns, lines.map((l) => ({ from: foot(l.a), to: foot(l.b), power: Math.log1p(l.w) / top })));
  }
  /** The country's thousands of links would be a haze: each repeater's busiest one, and those that alone hold a part of the mesh. */
  function busiestLinks() {
    const own = new Map(), inside = (pk) => S.data.byPk.get(pk).region, links = S.data.links.features.map((f) => f.properties).filter((l) => inside(l.a) && inside(l.b));
    for (const l of links) for (const pk of [l.a, l.b]) if (!(own.get(pk)?.w >= l.w)) own.set(pk, l);
    return [...new Set([...own.values(), ...links.filter((l) => l.bridge)])];
  }
  const coverage = () => (S.report.coverage?.ok && S.report.coverage.grid ? coverageCanvas(S.report.coverage.grid).catch(() => null) : null);

  async function build() {
    try {
      S.base = await maplibre();
    } catch (error) {
      console.warn("atlas:", error);
      onError?.();
      return;
    }
    if (S.dead) return;
    // destroy() may come during any await below: each one checks before touching the map again
    try {
      const ml = window.maplibregl;
      const cov = await coverage();
      if (S.dead) return;
      S.data = atlasData(S.report, S.codes);
      const turn = ++S.turn;   // a restyle may start before this style is in: the latest one adds the layers
      const map = new ml.Map({
        container: host, style: atlasStyle((S.inks = palette()), S.report, S.data, cov, S.base), bounds: regionBounds(S.report.meta.region),
        fitBoundsOptions: { padding: padding(container) }, attributionControl: false, dragRotate: false, pitchWithRotate: false,
        touchPitch: false, maxZoom: 16, minZoom: 5, maxPitch: 78, renderWorldCopies: false, fadeDuration: 0,
        canvasContextAttributes: { antialias: S.depth && devicePixelRatio < 2 },   // masts and cables are a pixel wide; a flat map has none to smooth
        locale: { "Map.Title": tr("Network map") },
      });
      map.touchZoomRotate.disableRotation();
      map.keyboard.disableRotation();
      images(map);
      S.map = map;
      map.addControl(new ml.ScaleControl({ unit: "metric", maxWidth: 110 }), "bottom-left");
      // the style, not every tile: layers can be switched before the basemap finishes loading
      await new Promise((ok) => map.once("style.load", ok));
      if (S.dead) return;
      if (turn === S.turn) dress();
      events(map);
      const text = S.base === "vector" ? "© OpenStreetMap · Protomaps" : "© OpenStreetMap";
      const from = (SHELL.credits || []).map((c) => `<a href="${esc(c.href)}" target="_blank" rel="noopener">${esc(c.label)}</a>`).join(", ");
      credit.innerHTML = `${from && tr("Data: {0}").replace("{0}", from) + " · "}<a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">${esc(text)}</a>`;
      sources();
    } catch (error) {
      // the library loaded but the map could not be built (no WebGL context, a bad style): say so
      console.warn("atlas:", error);
      onError?.();
    }
  }
  // nothing is fetched for a map nobody looks at: a view without one never builds it
  let look;
  const ready = new Promise((ok) => { look = ok; }).then(build);

  function apply() {
    const map = S.map;
    if (!map) return;
    const on = (key) => layerOn(key, S.state), vis = (id, v) => map.getLayer(id) && map.setLayoutProperty(id, "visibility", v ? "visible" : "none");
    const terrain = S.report.planner?.terrain;
    if (on("relief") && !map.getSource("elevation") && terrain) {
      const [cols, rows] = terrain.size, [lat, lon] = terrain.origin, [dy, dx] = terrain.step;
      map.addSource("elevation", { type: "canvas", canvas: elevationCanvas(terrain), animate: false, coordinates: gridCorners(lat, lon, lat + (rows - 1) * dy, lon + (cols - 1) * dx) });
      map.addLayer({ id: "elevation", type: "raster", source: "elevation", paint: { "raster-opacity": 0.5, "raster-fade-duration": 0 } }, "areas");
    }
    // the coverage follows the app in the page: a map drawn before it came takes it now
    if (!map.getSource("coverage")) coverage()?.then((canvas) => {
      if (!canvas || S.map !== map || map.getSource("coverage") || !map.getLayer("abroad")) return;
      map.addSource("coverage", coverageSource(canvas, S.report.coverage.grid));
      map.addLayer(COVERAGE, "abroad");
      vis("coverage", layerOn("cov", S.state));
    });
    vis("coverage", on("cov"));
    vis("elevation", on("relief"));
    vis("links", on("links"));
    vis("fragile-links", on("fragile"));
    vis("fragile-nodes", on("fragile"));
    vis("observers", on("obs"));
    vis("measured", on("measured"));
    vis("outside", S.view === "map" && S.state.mode === "expert" || S.view === "repeaters" && S.state.params.scope === "all");
    for (const [id, keep] of Object.entries(NODE_LAYERS)) if (map.getLayer(id)) map.setFilter(id, keep);
    vis("nodes", !S.deep);   // raised, a repeater in trouble carries its symbol on top of its column
    overlay();
    drawReach();
  }
  // MapLibre prints flat layers onto the raised ground in batches, and a batch hides the symbols of the one before:
  // a layer that has nothing to draw must not start one
  const occupy = (ids, on) => { for (const id of ids) if (S.map.getLayer(id)) S.map.setLayoutProperty(id, "visibility", on ? "visible" : "none"); };
  // MapLibre makes every marker a button named "Map marker": these are only figures, and the panel beside the map says them
  const silent = (el) => { el.removeAttribute("role"); el.removeAttribute("aria-label"); el.setAttribute("aria-hidden", "true"); };
  function choropleth() {
    const map = S.map, on = !!S.fills;
    for (const l of S.labels) l.remove();
    S.labels = [];
    if (map.getLayer("cities")) map.setLayoutProperty("cities", "visibility", on ? "none" : "visible");
    // the largest first: Brussels lies over the province around it
    const span = (rings) => { const la = rings.flat().map((p) => p[0]); return Math.max(...la) - Math.min(...la); };
    const shapes = Object.entries(S.fills || {}).map(([code, f]) => ({ code, f, rings: S.report.areas?.[code]?.outline || [] })).filter((x) => x.rings.length).sort((a, b) => span(b.rings) - span(a.rings));
    map.getSource("choro").setData({ type: "FeatureCollection", features: shapes.map(({ code, f, rings }, z) => ({ type: "Feature", properties: { code, z, step: f.step, from: f.from ? 1 : 0 },
      geometry: { type: "MultiPolygon", coordinates: rings.map((ring) => [ring.map(([la, lo]) => [lo, la])]) } })) });
    occupy(["choro", "choro-none", "choro-line"], on);
    for (const { f } of shapes) {
      if (!f.text) continue;
      const el = document.createElement("div");
      el.className = "choro-label";
      el.innerHTML = `<span>${esc(f.name)}</span><b>${esc(f.text)}</b>`;
      S.labels.push(new window.maplibregl.Marker({ element: el }).setLngLat([f.at[1], f.at[0]]).addTo(map));
      silent(el);
    }
  }
  // the veil and what stands above it: the opened repeater with its links and neighbours, a repeater with
  // what it would cut off, an incident's repeaters, or the ones a table keeps; and the one under the pointer
  function overlay() {
    const map = S.map;
    if (!map?.getSource("focus")) return;   // the style is still loading: apply() draws this once it is in
    choropleth();
    const { pos, byPk, neigh, nodes: drawn } = S.data;
    const now = new Map(drawn.features.map((f) => [f.properties.pk, f.properties]));
    const feat = (pk, ring) => {
      const n = byPk.get(pk), p = now.get(pk) || (n && { status: n.status, z: rank(n.status), old: 0 });
      return n && pos.has(pk) ? { type: "Feature", properties: { pk, status: p.status, z: p.z, old: p.old, ...(ring && { ring }) }, geometry: { type: "Point", coordinates: pos.get(pk) } } : null;
    };
    const line = (a, b, w, bridge) => pairs.push({ a, b, w }) && ({ type: "Feature", properties: { w, bridge: bridge ? 1 : 0 }, geometry: { type: "LineString", coordinates: [pos.get(a), pos.get(b)] } });
    let nodes = [], links = [], veil = true;
    const pairs = [];   // the links as pairs of keys, for the arcs
    if (S.focus && pos.has(S.focus)) {
      const near = (neigh.get(S.focus) || []).filter((x) => pos.has(x.pk));
      nodes = [...near.map((x) => feat(x.pk)), feat(S.focus), feat(S.focus, "chosen")];
      links = near.map((x) => line(S.focus, x.pk, x.w));
      veil = near.length > 0;      // with no link known, the repeaters around it are what there is to read
    } else if (S.cut && pos.has(S.cut)) {
      // what hangs on it: the repeaters its failure isolates, and the links that hold them
      const lost = new Set(S.report.resilience?.impact?.[S.cut] || []);
      nodes = [...lost].flatMap((pk) => [feat(pk), feat(pk, "mark")]).concat(feat(S.cut), feat(S.cut, "chosen"));
      for (const e of S.report.edges || []) if (pos.has(e.a) && pos.has(e.b) && (lost.has(e.a) || lost.has(e.b))) links.push(line(e.a, e.b, e.w, e.bridge || e.a === S.cut || e.b === S.cut));
    } else if (S.highlight) {
      nodes = [...S.highlight].flatMap((pk) => [feat(pk), feat(pk, "mark")]);
      // a lone one keeps its neighbours and their links, so that what stands around it can be read
      const [lone] = S.highlight.size === 1 ? S.highlight : [], near = lone && pos.has(lone) ? (neigh.get(lone) || []).filter((x) => pos.has(x.pk)) : [];
      nodes.unshift(...near.map((x) => feat(x.pk)));
      links = near.map((x) => line(lone, x.pk, x.w));
      veil = !lone || near.length > 0;
    }
    else if (S.filter) nodes = [...S.filter].map((pk) => feat(pk));
    else veil = false;
    S.veiled = veil;
    stand(veil ? nodes.filter(Boolean).map((f) => f.properties.pk) : null, veil ? pairs : null);
    for (const pk of new Set([S.hover, S.over])) if (pk && pk !== S.focus) nodes.push(feat(pk), feat(pk, "mark"));
    map.getSource("focus").setData({ type: "FeatureCollection", features: nodes.filter(Boolean) });
    map.getSource("focuslinks").setData({ type: "FeatureCollection", features: links });
    occupy(["focus-links"], links.length > 0);
    map.setLayoutProperty("veil", "visibility", veil ? "visible" : "none");
  }
  const ease = (opts) => ({ ...opts, padding: padding(container), duration: motion.matches ? 0 : opts.duration });
  // to one point, in the middle of what shows: an offset, as a padding given to easeTo stays on the map and
  // the next fitBounds, which adds its own, would find no room left and not move
  function glide(lon, lat, zoom, duration) {
    const p = padding(container, true);
    S.map.easeTo({ center: [lon, lat], zoom: Math.max(S.map.getZoom(), zoom), offset: [(p.left - p.right) / 2, (p.top - p.bottom) / 2], duration: motion.matches ? 0 : duration });
  }
  function toFocus(duration) {
    const at = S.focus && S.data.pos.get(S.focus);
    if (at) glide(at[0], at[1], NEAR + 0.1, duration);
  }
  function fit(animate = true, span = 450) {
    if (!S.map) return;
    const { center, zoom } = S.map.cameraForBounds(regionBounds(S.report.meta.region), { padding: padding(container) });
    S.home = zoom;
    S.map.easeTo({ center, ...(S.depth ? { zoom: zoom + CLOSER, pitch: TILT, bearing: TURN } : { zoom, pitch: 0, bearing: 0 }), duration: animate && !motion.matches ? span : 0 });
  }
  /** Frame repeaters: a lone one at the scale of a province, to see what is left around it; a group with room around it. */
  function frame(pks) {
    const at = [...pks].map((pk) => S.data?.pos.get(pk)).filter(Boolean);
    if (!S.map || !at.length) return;
    const lon = at.map((p) => p[0]), lat = at.map((p) => p[1]);
    S.map.fitBounds([[Math.min(...lon), Math.min(...lat)], [Math.max(...lon), Math.max(...lat)]], ease({ maxZoom: at.length > 1 ? 10.5 : NEAR + 0.1, duration: 320 }));
  }
  // a pin at the point and dashed lines to the repeaters most likely to answer
  function drawReach() {
    const map = S.map, r = S.reach;
    S.reachLabel?.remove();
    S.reachLabel = null;
    if (!map?.getSource("reach")) return;
    occupy(["reach-lines"], !!r);
    if (!r) { map.getSource("reach").setData({ type: "FeatureCollection", features: [] }); return; }
    const [lat, lon] = r.point;
    const lines = r.best.map((b) => ({ type: "Feature", properties: { p: b.p }, geometry: { type: "LineString", coordinates: [[lon, lat], [b.lon, b.lat]] } }));
    map.getSource("reach").setData({ type: "FeatureCollection", features: [...lines, { type: "Feature", properties: {}, geometry: { type: "Point", coordinates: [lon, lat] } }] });
    const label = document.createElement("div");
    label.className = "reach-label";
    label.innerHTML = `<b>${pct(r.p)}</b> ${esc(r.label)}`;
    S.reachLabel = new window.maplibregl.Marker({ element: label, anchor: "bottom", offset: [0, -10] }).setLngLat([lon, lat]).addTo(map);
    silent(label);
  }
  // a new report or a new theme: data and inks are redrawn, the camera stays
  async function restyle() {
    const map = S.map;
    if (!map) return;
    const turn = ++S.turn;
    const cov = await coverage();
    if (S.dead || turn !== S.turn) return;
    S.data = atlasData(S.report, S.codes);
    clear("soil", "living", "depth");      // MapLibre drops the layers of a style without telling them
    map.setStyle(atlasStyle((S.inks = palette()), S.report, S.data, cov, S.base), { diff: false });
    await new Promise((ok) => map.once("style.load", ok));
    if (S.dead || turn !== S.turn) return;
    dress();
    apply();
  }

  function at(codes) {
    S.codes = codes;
    onAt?.(codes);
    const source = S.map?.getSource("nodes");
    if (!source || !S.data) return;   // the style is loading: build() and restyle() read S.codes
    const { nodes, outside } = nodeData(S.report, codes);
    Object.assign(S.data, { nodes, outside });
    source.setData(nodes);
    S.map.getSource("outside").setData(outside);
    overlay();
    rippleLoop();
    S.map.triggerRepaint();
  }

  return {
    ready,
    /** Draw the atlas for a view: state = {view: "home"|"map"|"repeaters", mode, params}. Another view starts from the present, with nothing singled out. */
    show(state) {
      S.state = state;
      if (S.view !== state.view && state.view !== "repeaters") {
        S.filter = S.hover = S.highlight = S.cut = S.fills = null;
        if (S.codes) at(null);
      }
      S.view = state.view;
      look();
      ready.then(() => {
        if (S.view !== state.view || !S.map) return;
        S.map.resize();
        apply();
        if (!S.fitted) { fit(false); S.fitted = true; nearness(); toFocus(0); }   // a link to a repeater opens on it
        rippleLoop();
      });
    },
    hide() { S.view = null; tip.hide(); },
    focus(pk) {
      S.focus = pk;
      if (!S.map) return;
      overlay();
      if (S.view) toFocus(320);
    },
    filter(pks) { S.filter = pks; overlay(); },
    /** Repeaters singled out (an incident's): ringed over a veiled map; null lets go. fit: bring them in view. */
    highlight(pks, { fit: bring = true } = {}) { S.highlight = pks ? new Set(pks) : null; overlay(); if (pks && bring) ready.then(() => frame(pks)); },
    /** What a repeater holds together: itself, the ones its failure cuts off and their links; null lets go. */
    cut(pk) { S.cut = pk; overlay(); if (pk) ready.then(() => frame([pk, ...(S.report.resilience?.impact?.[pk] || [])])); },
    /** The provinces as a figure over the map: {code: {step: 0 (hatched) to 4, name, text, at: [lat, lon] of its label, from: the one chosen}}; null lets go. */
    areas(fills) { S.fills = fills; overlay(); },
    /** Replay: draw every repeater as it was. codes = {pk: "U"|"Q"|"L"|"D"|"I"|"R"}, "l" and "d" for an outage already
     *  more than a day old, a missing pk for one not known then; null comes back to the present. */
    at,
    hover(pk) { if (S.hover === pk) return; S.hover = pk; overlay(); },
    center(lat, lon, zoom) { if (S.map) glide(lon, lat, zoom, 500); },
    /** r = {point: [lat, lon], p, label, best: [{p, lat, lon}]}, or null to clear. */
    reach(r) { S.reach = r; drawReach(); },
    fit,
    zoomIn() { S.map?.zoomIn(); },
    zoomOut() { S.map?.zoomOut(); },
    /** Raise the map in 3D or lay it flat. */
    setDepth,
    /** The scenery around the repeaters in 3D: woods, houses, weather, aircraft. */
    setLiving(on) { S.living = on; if (S.deep) enliven(); S.map?.triggerRepaint(); },
    /** Turn the raised map by a quarter of a right angle, for whoever cannot drag with two fingers or the right button. */
    turn() { S.map?.easeTo({ bearing: S.map.getBearing() + 45, duration: motion.matches ? 0 : 450 }); },
    setPaused(on) { S.paused = on; rippleLoop(); S.map?.triggerRepaint(); },
    refresh(next) { S.report = next; return restyle(); },
    setTheme() { return restyle(); },
    /** A repeater's point in the container, or null when it is not on the map. */
    project(pk) {
      const at = S.map && S.data?.pos.get(pk);
      if (!at) return null;
      const p = S.map.project(at);
      return { x: p.x, y: p.y };
    },
    destroy() {
      S.dead = true;
      cancelAnimationFrame(clock);
      cancelAnimationFrame(S.rising);
      document.removeEventListener("visibilitychange", onVisibility);
      motion.removeEventListener?.("change", rippleLoop);
      S.reachLabel?.remove();
      for (const l of S.labels) l.remove();
      aim.remove();
      clear("soil", "living", "depth");
      S.map?.remove();
      S.map = null;
      tip.remove();
      host.remove();
      credit.remove();
    },
  };
}
