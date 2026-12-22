// The atlas: one MapLibre map behind the views drawn on it (home, map, later repeaters). MapLibre GL
// is loaded from vendor/ the first time a map view opens (paths in <html data-map-assets>, set by
// render.py). React drives it through the handle createAtlas returns; nothing here knows React.
// Ported from web/js/22-atlas.js, without the Leaflet fallback: no WebGL shows a notice instead.
import { tr, locale } from "../i18n";
import { ago, fmt, pct } from "../format";
import { cssv, esc, isDark, gridBytes, located, pointerTip, reducedMotion, st, tipRow } from "./shared";

const OSM = { tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"], attribution: "© OpenStreetMap" };
const PROBLEM = new Set(["down", "likely-down"]);

/**
 * The map layers: key, label, on by default in Simple, in Expert.
 * @returns {[string, string, boolean, boolean][]}
 */
export const atlasLayers = () => [
  ["cov", tr("Predicted coverage"), true, false],
  ["links", tr("Links between repeaters"), false, true],
  ["obs", tr("Observers"), false, true],
  ["measured", tr("Measured field probes"), false, false],
  ["estimated", tr("Predicted repeater positions"), false, false],
  ["relief", tr("Elevation data"), false, false],
];

/**
 * Whether a layer shows: home draws coverage only, the map view follows the URL, else the mode's default.
 * @param {string} key
 * @param {{view: string, mode: string, params?: Record<string, string>}} state
 * @returns {boolean}
 */
export function layerOn(key, { view, mode, params = {} }) {
  if (view === "home") return key === "cov";
  if (view === "repeaters") return false;
  const def = atlasLayers().find((l) => l[0] === key);
  if (!def) return false;
  return params[key] ? params[key] === "1" : mode === "simple" ? def[2] : def[3];
}

export function webglAvailable() {
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || c.getContext("webgl"));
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

let library = null;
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
        window.maplibregl.addProtocol("pmtiles", new window.pmtiles.Protocol().tile);
        return "vector";
      }
    } catch { /* no basemap on this server */ }
    return "raster";
  })().catch((error) => { library = null; throw error; }));
}

// ---------------------------------------------------------------- the data
// Ripple frequency follows the relays of the last hour on a log scale: the busiest repeater ripples
// once per --ripple-fast, one that relayed once per --ripple-slow; silent or failing ones stay still.
const seconds = (name, fallback) => parseFloat(cssv(name)) || fallback;
function phaseOf(pk) { let h = 0; for (let i = 0; i < 8; i++) h = (h * 31 + pk.charCodeAt(i)) >>> 0; return (h % 1000) / 1000; }

function atlasData(D) {
  const fast = 1 / seconds("--ripple-fast", 1), slow = 1 / seconds("--ripple-slow", 4);
  const regional = D.nodes.filter((n) => n.region && located(n));
  const busiest = Math.max(1, ...regional.filter((n) => n.status === "up").map((n) => n.relays_1h || 0));
  const nodes = [], outside = [], ripples = [];
  for (const n of D.nodes) {
    if (!located(n)) continue;
    const p = { pk: n.pk, status: n.status, imp: n.importance || 0, src: n.source || "declared" };
    const f = { type: "Feature", properties: p, geometry: { type: "Point", coordinates: [n.lon, n.lat] } };
    if (!n.region) { outside.push(f); continue; }
    p.z = (PROBLEM.has(n.status) ? 2e6 : n.status === "uncertain" ? 1e6 : 0) + p.imp;
    nodes.push(f);
    const r = n.relays_1h || 0;
    if (n.status === "up" && r > 0) ripples.push([n.lon, n.lat, slow + (fast - slow) * Math.log1p(r) / Math.log1p(busiest), phaseOf(n.pk)]);
  }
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
    properties: { a: e.a, b: e.b, w: e.w, bridge: e.bridge ? 1 : 0 }, geometry: { type: "LineString", coordinates: [pos.get(e.a), pos.get(e.b)] } }));
  const observers = (D.observers || []).filter((o) => Number.isFinite(o.lat) && Number.isFinite(o.lon) && !byPk.has(o.id)).map((o) => ({ type: "Feature",
    properties: { id: o.id, name: o.name, iata: o.iata || "" }, geometry: { type: "Point", coordinates: [o.lon, o.lat] } }));
  const measured = (D.evidence_layers?.measured?.cells?.rows || []).map((c) => ({ type: "Feature",
    properties: { n: c[2], ok: c[3] }, geometry: { type: "Point", coordinates: [c[1], c[0]] } }));
  const region = D.meta.region;
  const rings = (outline) => (outline || []).map((ring) => ring.map(([la, lo]) => [lo, la]));
  const areas = Object.entries(D.areas || {}).filter(([code]) => code !== region.code).map(([code, a]) => ({ type: "Feature",
    properties: { code, level: a.parent === region.code ? 1 : 2 }, geometry: { type: "MultiLineString", coordinates: rings(a.outline) } }));
  const border = { type: "Feature", properties: {}, geometry: { type: "MultiLineString", coordinates: rings(region.outline) } };
  const fc = (features) => ({ type: "FeatureCollection", features });
  return { nodes: fc(nodes), outside: fc(outside), links: fc(links), observers: fc(observers), measured: fc(measured),
    areas: fc(areas), border: fc(region.outline ? [border] : []), ripples, pos, byPk, neigh };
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
function padding(container) {
  const box = container.getBoundingClientRect(), pad = { top: 32, right: 32, bottom: 32, left: 32 };
  if (!box.width || !box.height) return pad;
  for (const el of document.querySelectorAll("[data-atlas-cover]")) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || r.right <= box.left || r.left >= box.right || r.bottom <= box.top || r.top >= box.bottom) continue;
    if (r.width > box.width * 0.6) pad.bottom = Math.max(pad.bottom, box.bottom - r.top + 16);   // a sheet over the lower part
    else if (r.left - box.left < box.right - r.right) pad.left = Math.max(pad.left, r.right - box.left + 16);
    else pad.right = Math.max(pad.right, box.right - r.left + 16);
  }
  // keep at least 40 % of the map for the region
  const squeeze = (a, b, room) => { const over = pad[a] + pad[b] - room * 0.6; if (over > 0) { const k = (room * 0.6) / (pad[a] + pad[b]); pad[a] *= k; pad[b] *= k; } };
  squeeze("left", "right", box.width);
  squeeze("top", "bottom", box.height);
  return pad;
}

// ---------------------------------------------------------------- colours and symbols
export function palette() {
  const c = (name) => cssv(name);
  return { paper: c("--paper"), paper2: c("--paper-2"), ink: c("--ink"), ink2: c("--ink-2"), ink3: c("--ink-3"), rule: c("--rule"),
    rule2: c("--rule-2"), green: c("--green"), brown: c("--brown"), blue: c("--blue"), signal: c("--signal"), water: c("--water") };
}
// the status symbols, drawn once per theme at twice the pixel density
export function statusImage(status) {
  const s = st(status), size = 32, k = size / 16, cv = document.createElement("canvas");
  cv.width = cv.height = size;
  const x = cv.getContext("2d"), col = cssv(s.color), paper = cssv("--paper");
  x.scale(k, k);
  x.lineJoin = "round";
  const halo = () => { x.lineWidth = 1.6; x.strokeStyle = paper; x.stroke(); };
  if (s.shape === "circle") { x.beginPath(); x.arc(8, 8, 4.6, 0, 7); x.fillStyle = col; x.fill(); halo(); }
  else if (s.shape === "diamond") { x.beginPath(); x.moveTo(8, 3); x.lineTo(13, 8); x.lineTo(8, 13); x.lineTo(3, 8); x.closePath(); x.fillStyle = paper; x.fill(); x.lineWidth = 1.7; x.strokeStyle = col; x.stroke(); }
  else if (s.shape === "tri") { x.beginPath(); x.moveTo(2.6, 4); x.lineTo(13.4, 4); x.lineTo(8, 13.2); x.closePath(); x.fillStyle = col; x.fill(); halo(); }
  else if (s.shape === "cross") { x.beginPath(); x.moveTo(4, 4); x.lineTo(12, 12); x.moveTo(12, 4); x.lineTo(4, 12); x.lineCap = "square"; x.lineWidth = 4.4; x.strokeStyle = paper; x.stroke(); x.lineWidth = 2.4; x.strokeStyle = col; x.stroke(); }
  else if (s.shape === "ring") { x.beginPath(); x.arc(8, 8, 4, 0, 7); x.fillStyle = paper; x.fill(); x.lineWidth = 1.6; x.strokeStyle = col; x.stroke(); }
  else { x.beginPath(); x.arc(8, 8, 2.2, 0, 7); x.fillStyle = col; x.fill(); }
  return { width: size, height: size, data: x.getImageData(0, 0, size, size).data };
}
function outsideImage() {
  const size = 32, cv = document.createElement("canvas");
  cv.width = cv.height = size;
  const x = cv.getContext("2d");
  x.scale(2, 2);
  x.beginPath(); x.arc(8, 8, 2.6, 0, 7); x.fillStyle = cssv("--paper"); x.fill(); x.lineWidth = 1.1; x.strokeStyle = cssv("--ink-2"); x.stroke();
  return { width: size, height: size, data: x.getImageData(0, 0, size, size).data };
}
// P(reach the main mesh) for a handheld in the street, in three classes of the coverage ink
export async function coverageCanvas(grid) {
  const bytes = await gridBytes(grid), n = grid.size, cv = document.createElement("canvas");
  cv.width = cv.height = n;
  const x = cv.getContext("2d");
  x.fillStyle = cssv("--coverage");
  x.fillRect(0, 0, 1, 1);
  const rgb = x.getImageData(0, 0, 1, 1).data, img = x.createImageData(n, n), alpha = isDark() ? [0.42, 0.26, 0.13] : [0.38, 0.22, 0.1];
  for (let k = 0; k < n * n; k++) {
    const b = bytes[k];
    if (b === 255) continue;
    const v = b / 250, a = v >= 0.8 ? alpha[0] : v >= 0.5 ? alpha[1] : v >= 0.2 ? alpha[2] : 0;
    if (!a) continue;
    img.data[4 * k] = rgb[0]; img.data[4 * k + 1] = rgb[1]; img.data[4 * k + 2] = rgb[2]; img.data[4 * k + 3] = Math.round(a * 255);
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
    { id: "water", type: "fill", source: "base", "source-layer": "water", paint: { "fill-color": C.water } },
    { id: "waterways", type: "line", source: "base", "source-layer": "physical_line", filter: ["in", ["get", "kind"], ["literal", ["river", "canal"]]],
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
    sources.base = { type: "vector", url: "pmtiles://" + new URL("tiles/belgium.pmtiles", location.href).href, attribution: "© OpenStreetMap · Protomaps" };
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
function atlasStyle(C, D, data, cov, base) {
  const geo = (d) => ({ type: "geojson", data: d });
  const empty = { type: "FeatureCollection", features: [] };
  const style = basemapStyle(C, base), { sources, layers } = style;
  Object.assign(sources, { nodes: geo(data.nodes), outside: geo(data.outside), links: geo(data.links), observers: geo(data.observers),
    measured: geo(data.measured), areas: geo(data.areas), border: geo(data.border), focus: geo(empty), focuslinks: geo(empty), reach: geo(empty),
    veil: geo({ type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [[[-180, -85], [180, -85], [180, 85], [-180, 85], [-180, -85]]] } }) });
  if (cov) {
    sources.coverage = { type: "canvas", canvas: cov, animate: false, coordinates: gridCorners(...D.coverage.grid.bounds[0], ...D.coverage.grid.bounds[1]) };
    layers.push({ id: "coverage", type: "raster", source: "coverage", paint: { "raster-opacity": 1, "raster-fade-duration": 0, "raster-resampling": "nearest" } });
  }
  layers.push(
    { id: "areas", type: "line", source: "areas", paint: { "line-color": C.ink2, "line-opacity": ["match", ["get", "level"], 1, 0.7, 0.35],
      "line-width": ["match", ["get", "level"], 1, 0.9, 0.6], "line-dasharray": [3, 2] } },
    { id: "border", type: "line", source: "border", paint: { "line-color": C.ink, "line-width": 1.1 } },
    { id: "links", type: "line", source: "links", layout: { "line-cap": "round" },
      paint: { "line-color": ["case", ["==", ["get", "bridge"], 1], C.signal, C.ink2], "line-opacity": ["case", ["==", ["get", "bridge"], 1], 0.9, 0.32],
        "line-width": ["interpolate", ["linear"], ["ln", ["+", 1, ["get", "w"]]], 0, 0.5, 8, 2.6] } },
    { id: "measured", type: "circle", source: "measured", paint: { "circle-radius": 5, "circle-color": C.green, "circle-opacity": 0.55, "circle-stroke-color": C.paper, "circle-stroke-width": 1 } },
    { id: "observers", type: "circle", source: "observers", paint: { "circle-radius": 3.4, "circle-color": C.paper, "circle-stroke-color": C.blue, "circle-stroke-width": 1.6 } },
    { id: "outside", type: "symbol", source: "outside", layout: { "icon-image": "outside", "icon-allow-overlap": true, "icon-ignore-placement": true,
      "icon-size": ["interpolate", ["linear"], ["zoom"], 6, 0.55, 12, 0.9] } },
    { id: "nodes", type: "symbol", source: "nodes", layout: { "icon-image": ["concat", "st-", ["get", "status"]], "icon-allow-overlap": true,
      "icon-ignore-placement": true, "symbol-sort-key": ["get", "z"], "icon-size": ["interpolate", ["linear"], ["zoom"], 6, 0.62, 9, 0.85, 13, 1.15] } },
    { id: "veil", type: "fill", source: "veil", layout: { visibility: "none" }, paint: { "fill-color": C.paper, "fill-opacity": 0.72 } },
    { id: "focus-links", type: "line", source: "focuslinks", layout: { "line-cap": "round" },
      paint: { "line-color": C.ink, "line-opacity": 0.55, "line-width": ["interpolate", ["linear"], ["ln", ["+", 1, ["get", "w"]]], 0, 0.5, 8, 2.4] } },
    { id: "focus-nodes", type: "symbol", source: "focus", filter: ["!=", ["get", "ring"], 1], layout: { "icon-image": ["concat", "st-", ["get", "status"]],
      "icon-allow-overlap": true, "icon-ignore-placement": true, "symbol-sort-key": ["get", "z"], "icon-size": ["interpolate", ["linear"], ["zoom"], 6, 0.75, 13, 1.2] } },
    { id: "focus-ring", type: "circle", source: "focus", filter: ["==", ["get", "ring"], 1],
      paint: { "circle-radius": 11, "circle-color": "rgba(0,0,0,0)", "circle-stroke-color": C.ink, "circle-stroke-width": 1.6 } },
    { id: "reach-lines", type: "line", source: "reach", filter: ["==", ["geometry-type"], "LineString"],
      paint: { "line-color": C.ink, "line-width": ["+", 1, ["*", 3, ["get", "p"]]], "line-dasharray": [2, 1.5] } },
    { id: "reach-point", type: "circle", source: "reach", filter: ["==", ["geometry-type"], "Point"],
      paint: { "circle-radius": 6, "circle-color": C.ink, "circle-stroke-color": C.paper, "circle-stroke-width": 2.5 } },
  );
  return style;
}

// ---------------------------------------------------------------- ripples (WebGL)
// One draw call for every relaying repeater: a ring grows from the node and fades, at the node's
// own frequency (atlasData). The phase comes from the clock in the shader, so a frame costs the
// GPU a few hundred points and the main thread nothing but a repaint.
function rippleLayer(points, still) {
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
      const c = cssv("--green").match(/[\da-f]{2}/gi)?.map((h) => parseInt(h, 16) / 255) || [0.2, 0.4, 0.3];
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
 * empty map in the map view), onError(). Returns the handle the React stage drives.
 */
export function createAtlas(container, { report, paused = false, onNode, onPoint, onError }) {
  const S = { report, data: null, map: null, base: null, view: null, state: { view: null, mode: "simple", params: {} },
    focus: null, filter: null, hover: null, reach: null, reachLabel: null, fitted: false, paused, dead: false, turn: 0 };
  const host = document.createElement("div");
  host.className = "atlas-map";
  container.appendChild(host);
  const tip = pointerTip(container);
  const credit = document.createElement("div");
  credit.className = "atlas-credit";
  container.appendChild(credit);
  const motion = reducedMotion();
  const still = () => S.paused || motion.matches;

  // ripples need a repaint per frame: about 30 a second is smooth for rings that take 1 to 4 s
  let clock = 0;
  function rippleLoop() {
    cancelAnimationFrame(clock);
    let last = 0;
    const tick = (now) => {
      if (S.dead || !S.map || !S.view || still() || document.hidden) { clock = 0; return; }
      if (now - last > 32) { last = now; S.map.triggerRepaint(); }
      clock = requestAnimationFrame(tick);
    };
    clock = requestAnimationFrame(tick);
  }
  const onVisibility = () => { if (!document.hidden) rippleLoop(); };
  document.addEventListener("visibilitychange", onVisibility);
  motion.addEventListener?.("change", rippleLoop);

  function nodeTip(n) {
    const s = st(n.status);
    return `<b class="engine-tip-name">${esc(n.name)}</b>${tipRow(tr("State"), esc(s.label))}${tipRow(tr("Last relay"), ago(n.gap_h))}${tipRow(tr("Relays in the last hour"), fmt(n.relays_1h || 0, 0))}${n.up7 == null ? "" : tipRow(tr("Available, last 7 days"), pct(n.up7, n.up7 > 0.99 && n.up7 < 1 ? 1 : 0))}`;
  }
  const visible = (ids) => ids.filter((id) => S.map.getLayer(id) && S.map.getLayoutProperty(id, "visibility") !== "none");
  function events(map) {
    const nodeLayers = ["focus-nodes", "nodes", "outside"];
    let hovered = null;
    map.on("mousemove", (ev) => {
      const pk = map.queryRenderedFeatures(ev.point, { layers: visible(nodeLayers) })[0]?.properties.pk || null;
      map.getCanvas().style.cursor = pk ? "pointer" : S.view === "map" ? "crosshair" : "";
      if (pk !== hovered) { hovered = pk; if (!pk) tip.hide(); }
      const n = pk && S.data.byPk.get(pk);
      if (n) tip.show(ev.originalEvent, nodeTip(n));
      else if (!pk) {
        const o = map.queryRenderedFeatures(ev.point, { layers: visible(["observers"]) })[0];
        if (o) tip.show(ev.originalEvent, `<b class="engine-tip-name">${esc(o.properties.name)}</b>${tipRow(tr("Observer"), esc(o.properties.iata))}`);
        else tip.hide();
      }
    });
    map.getCanvas().addEventListener("mouseleave", () => { hovered = null; tip.hide(); });
    map.on("click", (ev) => {
      const box = [[ev.point.x - 6, ev.point.y - 6], [ev.point.x + 6, ev.point.y + 6]];
      const hit = map.queryRenderedFeatures(box, { layers: visible(nodeLayers) })[0];
      if (hit) { tip.hide(); onNode?.(hit.properties.pk); return; }
      if (S.view === "map") onPoint?.(ev.lngLat.lat, ev.lngLat.lng);
    });
    map.on("movestart", tip.hide);
  }
  // status symbols are drawn on demand in the current theme's inks (and again after a new style)
  function images(map) {
    map.on("styleimagemissing", ({ id }) => {
      if (map.hasImage(id)) return;
      if (id === "outside") map.addImage(id, outsideImage(), { pixelRatio: 2 });
      else if (id.startsWith("st-")) map.addImage(id, statusImage(id.slice(3)), { pixelRatio: 2 });
    });
  }
  const coverage = () => (S.report.coverage?.ok ? coverageCanvas(S.report.coverage.grid).catch(() => null) : null);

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
      S.data = atlasData(S.report);
      const turn = ++S.turn;   // a restyle may start before this style is in: the latest one adds the layers
      const map = new ml.Map({
        container: host, style: atlasStyle(palette(), S.report, S.data, cov, S.base), bounds: regionBounds(S.report.meta.region),
        fitBoundsOptions: { padding: padding(container) }, attributionControl: false, dragRotate: false, pitchWithRotate: false,
        touchPitch: false, maxZoom: 16, minZoom: 5, renderWorldCopies: false, fadeDuration: 0,
        locale: { "Map.Title": tr("Network map") },
      });
      map.touchZoomRotate.disableRotation();
      images(map);
      S.map = map;
      map.addControl(new ml.ScaleControl({ unit: "metric", maxWidth: 110 }), "bottom-left");
      // the style, not every tile: layers can be switched before the basemap finishes loading
      await new Promise((ok) => map.once("style.load", ok));
      if (S.dead) return;
      if (turn === S.turn) map.addLayer(rippleLayer(S.data.ripples, still), "nodes");
      events(map);
      const text = S.base === "vector" ? "© OpenStreetMap · Protomaps" : "© OpenStreetMap";
      credit.innerHTML = `<a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">${esc(text)}</a>`;
    } catch (error) {
      // the library loaded but the map could not be built (no WebGL context, a bad style): say so
      console.warn("atlas:", error);
      onError?.();
    }
  }
  const ready = build();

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
    vis("coverage", on("cov"));
    vis("elevation", on("relief"));
    vis("links", on("links"));
    vis("observers", on("obs"));
    vis("measured", on("measured"));
    vis("outside", S.view === "map" && S.state.mode === "expert" || S.view === "repeaters" && S.state.params.scope === "all");
    map.setFilter("nodes", on("estimated") ? null : ["!=", ["get", "src"], "predicted"]);
    overlay();
  }
  // the veil and what stands above it: the opened repeater with its links and neighbours, or the
  // repeaters a table keeps, or the one under the pointer in a table
  function overlay() {
    const map = S.map;
    if (!map?.getSource("focus")) return;   // the style is still loading: apply() draws this once it is in
    const { pos, byPk, neigh } = S.data;
    const feat = (pk, extra = {}) => {
      const n = byPk.get(pk);
      return n && pos.has(pk) ? { type: "Feature", properties: { pk, status: n.status, z: (PROBLEM.has(n.status) ? 2e6 : 0) + (n.importance || 0), ...extra }, geometry: { type: "Point", coordinates: pos.get(pk) } } : null;
    };
    let nodes = [], links = [];
    const focused = S.focus && pos.has(S.focus);
    if (focused) {
      const near = (neigh.get(S.focus) || []).filter((x) => pos.has(x.pk));
      nodes = [...near.map((x) => feat(x.pk)), feat(S.focus), feat(S.focus, { ring: 1 })];
      links = near.map((x) => ({ type: "Feature", properties: { w: x.w }, geometry: { type: "LineString", coordinates: [pos.get(S.focus), pos.get(x.pk)] } }));
    } else if (S.filter) {
      nodes = [...S.filter].map((pk) => feat(pk));
    }
    if (S.hover && S.hover !== S.focus) nodes.push(feat(S.hover), feat(S.hover, { ring: 1 }));
    map.getSource("focus").setData({ type: "FeatureCollection", features: nodes.filter(Boolean) });
    map.getSource("focuslinks").setData({ type: "FeatureCollection", features: links });
    map.setLayoutProperty("veil", "visibility", focused || S.filter ? "visible" : "none");
  }
  function fit(animate = true) {
    S.map?.fitBounds(regionBounds(S.report.meta.region), { padding: padding(container), animate, duration: animate ? 450 : 0 });
  }
  // a pin at the point and dashed lines to the repeaters most likely to answer
  function drawReach() {
    const map = S.map, r = S.reach;
    S.reachLabel?.remove();
    S.reachLabel = null;
    if (!map?.getSource("reach")) return;
    if (!r) { map.getSource("reach").setData({ type: "FeatureCollection", features: [] }); return; }
    const [lat, lon] = r.point;
    const lines = r.best.map((b) => ({ type: "Feature", properties: { p: b.p }, geometry: { type: "LineString", coordinates: [[lon, lat], [b.lon, b.lat]] } }));
    map.getSource("reach").setData({ type: "FeatureCollection", features: [...lines, { type: "Feature", properties: {}, geometry: { type: "Point", coordinates: [lon, lat] } }] });
    const label = document.createElement("div");
    label.className = "reach-label";
    label.innerHTML = `<b>${pct(r.p)}</b> ${esc(r.label)}`;
    S.reachLabel = new window.maplibregl.Marker({ element: label, anchor: "bottom", offset: [0, -10] }).setLngLat([lon, lat]).addTo(map);
  }
  // a new report or a new theme: data and inks are redrawn, the camera stays
  async function restyle() {
    const map = S.map;
    if (!map) return;
    const turn = ++S.turn;
    const cov = await coverage();
    if (S.dead || turn !== S.turn) return;
    S.data = atlasData(S.report);
    map.setStyle(atlasStyle(palette(), S.report, S.data, cov, S.base), { diff: false });
    await new Promise((ok) => map.once("style.load", ok));
    if (S.dead || turn !== S.turn) return;
    map.addLayer(rippleLayer(S.data.ripples, still), "nodes");
    apply();
    drawReach();
  }
  const ease = (opts) => ({ ...opts, padding: padding(container), duration: motion.matches ? 0 : opts.duration });

  return {
    ready,
    /** Draw the atlas for a view: state = {view: "home"|"map"|"repeaters", mode, params}. */
    show(state) {
      S.state = state;
      if (S.view !== state.view && state.view !== "repeaters") S.filter = S.hover = null;
      S.view = state.view;
      ready.then(() => {
        if (S.view !== state.view || !S.map) return;
        S.map.resize();
        apply();
        if (!S.fitted) { fit(false); S.fitted = true; }
        rippleLoop();
      });
    },
    hide() { S.view = null; tip.hide(); },
    focus(pk) {
      S.focus = pk;
      if (!S.map) return;
      overlay();
      const at = pk && S.data.pos.get(pk);
      if (at && S.view) S.map.easeTo(ease({ center: at, zoom: Math.max(S.map.getZoom(), 10.5), duration: 600 }));
    },
    filter(pks) { S.filter = pks; overlay(); },
    hover(pk) { if (S.hover === pk) return; S.hover = pk; overlay(); },
    center(lat, lon, zoom) { S.map?.easeTo(ease({ center: [lon, lat], zoom: Math.max(S.map.getZoom(), zoom), duration: 500 })); },
    /** r = {point: [lat, lon], p, label, best: [{p, lat, lon}]}, or null to clear. */
    reach(r) { S.reach = r; drawReach(); },
    fit,
    zoomIn() { S.map?.zoomIn(); },
    zoomOut() { S.map?.zoomOut(); },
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
      document.removeEventListener("visibilitychange", onVisibility);
      motion.removeEventListener?.("change", rippleLoop);
      S.reachLabel?.remove();
      S.map?.remove();
      S.map = null;
      tip.remove();
      host.remove();
      credit.remove();
    },
  };
}
