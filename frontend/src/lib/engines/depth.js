// The atlas in 3D: the measured ground of Belgium raised under the map (MapLibre terrain), a column per
// repeater as tall as its traffic with its state on top, and the busiest links as arcs along which packets
// run. A custom WebGL2 layer, three draw calls, two more once close; the movement is computed in the shaders from the clock.
// Close to the ground a column becomes a repeater as people build them, whose mast is as tall as the column was; one that its
// owner scanned keeps this mast and wears its own equipment (scanned.js).
// Built with living.js as a script of its own (raised.js, vite.depth.config.ts) that atlas.js loads the first time the map
// is raised: it imports nothing of the page, or the page and this script would each carry a copy.

import { COMMON, PLACE, addressOf, inflated, tools } from "./gl.js";
import { shelf } from "./scanned.js";
export { tools };

// ---------------------------------------------------------------- the ground
// the "ground" of <html data-map-assets> (render.py: MAP_ASSETS), written by scripts/build_ground.py: metres per 250 m cell, rows south to north
const GROUND = { cols: 1118, rows: 935, lat: 49.4511242, lon: 2.5017673, dlat: 0.0022483025315886505, dlon: 0.0035346321567288645 };
export const asset = (name) => inflated(addressOf(name), name);
let ground = null;
/** The elevations, once (a failed download is tried again at the next call); null where they cannot be had: the map tilts flat. */
export const loadGround = () => (ground ||= asset("ground").then((raw) => {
  const { cols, rows } = GROUND, n = cols * rows, z = new Int16Array(n);
  for (let k = 0; k < n; k++) z[k] = (raw[k] | (raw[n + k] << 8)) + (k >= cols ? z[k - cols] : 0);
  return z;
}).catch((error) => { console.warn("atlas:", error); ground = null; return null; }));

/** Metres above the sea at a point, 0 outside the grid. */
export function heightAt(z, lat, lon) {
  if (!z) return 0;
  const { cols, rows } = GROUND, j = (lat - GROUND.lat) / GROUND.dlat, i = (lon - GROUND.lon) / GROUND.dlon;
  if (!(j >= 0 && i >= 0 && j < rows - 1 && i < cols - 1)) return 0;
  const a = Math.floor(j), b = Math.floor(i), v = j - a, u = i - b, k = a * cols + b;
  return (z[k] * (1 - u) + z[k + 1] * u) * (1 - v) + (z[k + cols] * (1 - u) + z[k + cols + 1] * u) * v;
}

const RAD = Math.PI / 180;
export const mercator = (lon, lat) => [(lon + 180) / 360, (1 - Math.asinh(Math.tan(lat * RAD)) / Math.PI) / 2];

/** ground://<times>/<z>/<x>/<y>: the elevations as a terrarium tile, `times` as high (the shading of a country needs steeper hills). */
export async function groundTile({ url }) {
  const [times, tz, tx, ty] = url.slice("ground://".length).split("/").map(Number), z = await loadGround();
  const n = 256, span = 2 ** tz, img = new ImageData(n, n);
  for (let y = 0; y < n; y++) {       // MapLibre reads a pixel at its corner, not at its middle
    const lat = Math.atan(Math.sinh(Math.PI * (1 - 2 * (ty + y / n) / span))) / RAD;
    for (let x = 0; x < n; x++) {
      const v = heightAt(z, lat, ((tx + x / n) / span) * 360 - 180) * times + 32768, k = 4 * (y * n + x);
      img.data[k] = v >> 8; img.data[k + 1] = v & 255; img.data[k + 2] = (v % 1) * 256; img.data[k + 3] = 255;
    }
  }
  return { data: await createImageBitmap(img, { premultiplyAlpha: "none", colorSpaceConversion: "none" }) };
}

/** Belgium is 280 km wide and 694 m high: seen whole its hills are drawn 16 times higher, 2 times at the scale of a town. */
export const exaggeration = (zoom) => Math.max(2, 16 * 2 ** (0.75 * (7 - zoom)));

// ---------------------------------------------------------------- columns, heads, arcs (WebGL2)
/** Pixels of a column: the square root of the relays of the last 24 hours, from a stub to `TALL` for the busiest. */
const STUB = 5, TALL = 84;
export const columnHeight = (relays, busiest) => STUB + (TALL - STUB) * Math.sqrt(Math.max(0, relays || 0) / Math.max(1, busiest));

// ---------------------------------------------------------------- the repeater, close to the ground
/** From this zoom a column narrows into a mast, and over `BLEND` levels its equipment grows; drawn whole it adds `RIG` pixels, whatever the traffic; the links reach its antenna `MOUNT` metres up. */
const SWITCH = 12, BLEND = 1, RIG = 130, MOUNT = 1.9;
/** How much of the repeater stands: 0 the column alone, 1 the mast with all it carries. */
export const standing = (zoom) => { const t = Math.min(1, Math.max(0, (zoom - SWITCH) / BLEND)); return t * t * (3 - 2 * t); };

/** The model written by scripts/blender/repeater.py, whose docstring gives the format; throws on anything else. */
export function readRepeater(raw) {
  const at = new DataView(raw.buffer, raw.byteOffset, raw.byteLength), head = 36;
  if (raw.length < head || String.fromCharCode(...raw.subarray(0, 6)) !== "BMLREP" || at.getUint16(6, true) !== 1) throw new Error("repeater: not a model");
  const points = at.getUint16(8, true), faces = at.getUint16(10, true), [half, height, wide, ...tip] = [12, 16, 20, 24, 28, 32].map((k) => at.getFloat32(k, true));
  if (!faces || raw.length !== head + 16 * points + 6 * faces || !(half > 0 && height > 0 && wide > 0 && tip.every(Number.isFinite))) throw new Error("repeater: a broken model");
  const vertices = raw.slice(head, head + 16 * points), order = new Uint16Array(raw.slice(head + 16 * points).buffer);
  if (order.some((k) => k >= points)) throw new Error("repeater: a broken model");
  // the bare mast first (its foot, its shaft, the band of the state): all that is drawn of a repeater that shows its own equipment
  const bare = [], gear = [];
  for (let k = 0; k < order.length; k += 3) {
    const tri = order.subarray(k, k + 3), slim = (i) => Math.hypot(at.getInt16(head + 16 * i, true), at.getInt16(head + 16 * i + 2, true)) * half / 32767 < SHAFT;
    (tri.every((i) => vertices[16 * i + 6] === 0) || vertices[16 * tri[0] + 13] === STATE || (vertices[16 * tri[0] + 13] === 0 && tri.every(slim)) ? bare : gear).push(...tri);
  }
  order.set(bare); order.set(gear, bare.length);
  return { vertices, order, bare: bare.length, half, height, wide, tip };
}
/** Half the shaft of the model, a little more, and its top (m); the material of its band. */
const SHAFT = 0.035, MAST = 1.616, STATE = 6;
let model = null, coming = null;
/** The model, once (tried again like the ground); null where it cannot be had: the columns stay at every zoom. */
const loadRepeater = () => (coming ||= asset("repeater").then((raw) => (model = readRepeater(raw))).catch((error) => { console.warn("atlas:", error); coming = null; return null; }));

export const ORIGIN = mercator(4.47, 50.5);   // positions are sent from here: 32 bits hold a metre, not a place on Earth
const SIDES = 14, SEGMENTS = 28, ROW = 8;     // ROW: numbers per repeater in the buffer
const rgb = (colour) => { const c = document.createElement("canvas").getContext("2d", { willReadFrequently: true }); c.fillStyle = colour; c.fillRect(0, 0, 1, 1); return [...c.getImageData(0, 0, 1, 1).data].slice(0, 3).map((v) => v / 255); };

const PRISM = [`${COMMON} attribute vec3 a_at; attribute vec2 a_spot; attribute vec2 a_size; attribute vec3 a_ink; uniform float u_wide; varying vec3 v_ink; varying vec3 v_round;
  void main() { float top = a_at.z; vec2 side = a_at.xy; v_ink = a_ink; v_round = vec3(side, top);
    float z = a_size.x * u_metre + (top > 0.5 ? a_size.y * u_px * u_lift : -4.0 * u_px);
    gl_Position = u_matrix * vec4(a_spot + side * u_wide * u_px, z, 1.0); }`,
`precision mediump float; varying vec3 v_ink; varying vec3 v_round; void main() {
    float lid = step(1.5, v_round.z), day = dot(normalize(v_round.xy + 1e-5), vec2(-0.7, 0.7)), shade = mix(0.72 + 0.2 * day + 0.26 * pow(max(day, 0.0), 6.0), 1.12 - 0.1 * length(v_round.xy), lid);
    gl_FragColor = vec4(mix(v_ink, vec3(1.0), 0.1 * lid + 0.1 * pow(max(day, 0.0), 6.0)) * shade * mix(0.78, 1.0, max(lid, smoothstep(0.0, 0.7, v_round.z))), 1.0); }`];
const HEAD = [`${COMMON} attribute vec2 a_spot; attribute vec2 a_size; attribute float a_state; uniform float u_dot; uniform vec3 u_tip; varying float v_state;
  void main() { v_state = a_state; gl_Position = u_matrix * vec4(a_spot + u_tip.xy * u_px, a_size.x * u_metre + (a_size.y * u_lift + u_tip.z + 5.0) * u_px, 1.0); gl_PointSize = a_state < 0.0 ? 0.0 : u_dot; }`,
`precision mediump float; uniform sampler2D u_glyphs; uniform float u_states; varying float v_state;
  void main() { vec4 c = texture2D(u_glyphs, vec2((v_state + gl_PointCoord.x) / u_states, gl_PointCoord.y)); if (c.a < 0.35) discard; gl_FragColor = c; }`];
const ARC = [`${COMMON} attribute vec2 a_t; attribute vec4 a_ends; attribute vec4 a_bow; attribute vec2 a_tops; uniform vec2 u_view; uniform vec4 u_mount; uniform float u_width; varying float v_t; varying float v_wave; varying float v_power; varying float v_edge;
  float mount(float height) { return height < 0.0 ? 0.0 : u_mount.x * height + u_mount.y; }     // up the mast to the antenna, once there is one
  vec4 at(float t) { float lift = 4.0 * t * (1.0 - t) * a_bow.z * u_lift; return u_matrix * vec4(mix(a_ends.xy, a_ends.zw, t) + u_mount.zw * u_px, mix(a_bow.x, a_bow.y, t) * u_metre + lift + (2.0 + mix(mount(a_tops.x), mount(a_tops.y), t)) * u_px, 1.0); }
  void main() { vec4 p = at(a_t.x), q = at(a_t.x + (a_t.x > 0.5 ? -0.02 : 0.02)); vec2 d = (q.xy / q.w - p.xy / p.w) * u_view * (a_t.x > 0.5 ? -1.0 : 1.0); d = normalize(d + 1e-6);
    p.xy += vec2(-d.y, d.x) * a_t.y * (u_width + 0.9 * a_bow.w) / u_view * p.w; gl_Position = p; v_t = a_t.x; v_edge = a_t.y; v_power = a_bow.w; v_wave = fract(a_ends.x * 91357.0 + a_ends.w * 53791.0); }`,
`precision highp float; uniform vec3 u_ink; uniform vec3 u_spark; uniform float u_time; uniform float u_lift; varying float v_t; varying float v_wave; varying float v_power; varying float v_edge;
  void main() { float way = v_wave > 0.5 ? v_t : 1.0 - v_t, head = fract(u_time * (0.1 + 0.16 * v_power) + v_wave * 7.0) * 1.5 - 0.25, behind = head - way;
    float spark = u_time < 0.0 ? 0.0 : step(0.0, behind) * smoothstep(0.16, 0.0, behind);
    float a = (0.2 + 0.4 * v_power) * u_lift * smoothstep(1.0, 0.45, abs(v_edge)); a = max(a, 0.85 * spark * u_lift * smoothstep(1.0, 0.1, abs(v_edge)));
    gl_FragColor = vec4(mix(u_ink, u_spark, spark) * a, a); }`];

// The repeater. u_rig: pixels of a metre of the model; u_drop: metres that the shaft loses above its cut, so that a scan stands on it; the sun stands in the south-west, where it does in the afternoon, and the panel looks south.
const SUN = [-0.5, -0.62, 0.605];
const RIGGED = [`#version 300 es
  ${COMMON} ${PLACE} in vec4 a_at; in vec4 a_normal; in vec4 a_skin; in vec2 a_spot; in vec2 a_size; in vec3 a_ink; uniform float u_rig; uniform float u_half; uniform float u_drop;
  out vec3 v_at; out vec3 v_normal; out vec2 v_uv; out float v_open; flat out int v_kind; flat out vec3 v_ink;
  void main() { v_at = a_at.xyz / 32767.0 * u_half; v_at.z -= a_at.w * min(u_drop, v_at.z - 0.311); v_normal = a_normal.xyz; v_uv = a_skin.zw / 255.0; v_open = a_skin.x / 255.0; v_kind = int(a_skin.y); v_ink = a_ink;
    vec3 p = v_at * u_rig; gl_Position = place(vec3(a_spot + vec2(p.x, -p.y) * u_px, a_size.x * u_metre + (p.z + a_at.w * a_size.y * u_lift) * u_px)); }`,
`#version 300 es
  precision highp float; precision highp int; in vec3 v_at; in vec3 v_normal; in vec2 v_uv; in float v_open; flat in int v_kind; flat in vec3 v_ink; uniform vec3 u_eye; uniform vec3 u_sun; uniform float u_dark; out vec4 colour;
  // by material (repeater.py: MATERIALS): colour in linear light, how metallic, how glossy
  const vec4 INK[7] = vec4[7](vec4(0.47, 0.51, 0.55, 0.7), vec4(0.47, 0.5, 0.5, 0.0), vec4(0.006, 0.012, 0.032, 0.0), vec4(0.55, 0.57, 0.56, 0.0), vec4(0.018, 0.019, 0.021, 0.0), vec4(0.72, 0.73, 0.75, 0.85), vec4(0.0));
  const float GLOSS[7] = float[7](18.0, 26.0, 1000.0, 40.0, 22.0, 50.0, 30.0);
  float grain(vec3 p) { p = floor(p); return fract(sin(dot(p, vec3(12.99, 78.23, 37.72))) * 43758.5); }
  float line(float x, float times, float width) { float w = fwidth(x * times), d = 0.5 - abs(fract(x * times) - 0.5); return min(1.0, width / max(w, 1e-4)) * (1.0 - smoothstep(width, width + w, d)); }
  void main() {     // the glass bows a little: the sun crosses it as a streak, not all at once
    vec3 n = normalize(normalize(v_normal) + (v_kind == 2 ? vec3(0.4, 0.12, 0.16) * (v_uv.xyy - 0.5) : vec3(0.0))), r = reflect(-u_eye, n), h = normalize(u_sun + u_eye), ink = INK[v_kind].rgb; float metal = INK[v_kind].a, gloss = GLOSS[v_kind];
    if (v_kind == 6) ink = v_ink * v_ink;
    if (v_kind == 0) { float g = grain(v_at * 90.0 + 0.5 * grain(v_at * 55.0)); ink *= 0.88 + 0.24 * g; n = normalize(n + 0.07 * (g - 0.5)); }
    if (v_kind == 2) ink = mix(ink, vec3(0.3, 0.32, 0.36), max(0.75 * line(v_uv.x, 18.0, 0.035), max(line(v_uv.x, 6.0, 0.02), line(v_uv.y, 4.0, 0.02))));
    float facing = clamp(dot(n, u_eye), 0.0, 1.0), edge = pow(1.0 - facing, 5.0), key = max(dot(n, u_sun), 0.0) * mix(v_open, 1.0, 0.45);
    float light = mix(1.0, 0.62, u_dark), day = mix(1.0, 0.36, u_dark);
    vec3 above = vec3(0.62, 0.72, 0.86) * day, below = vec3(0.26, 0.28, 0.3) * day, sun = vec3(1.3, 1.22, 1.08) * light;
    vec3 round = mix(below, above, n.z * 0.5 + 0.5) * v_open, seen = mix(below, mix(vec3(0.95, 0.95, 0.93) * day, above, smoothstep(0.0, 0.8, r.z)), smoothstep(-0.25, 0.1, r.z)) * v_open;
    vec3 mirror = mix(vec3(0.04), ink, metal); mirror += (1.0 - mirror) * edge * (v_kind == 0 ? 0.3 : 0.7);
    float glint = pow(max(dot(n, h), 0.0), gloss) * (gloss + 8.0) / 60.0 * step(0.0, dot(n, u_sun));
    vec3 c = ink * (1.0 - metal) * (round + sun * key) + mirror * (seen + sun * (glint + metal * key * 0.7));
    if (v_kind == 6) c = ink * (0.62 + 0.38 * key + 0.25 * v_open) + 0.05 * glint;
    colour = vec4(sqrt(c), 1.0); }`];
// what the repeater leaves on the ground: the dark at its foot, and its shadow, softer the further it falls
const SHADE = [`#version 300 es
  ${COMMON} ${PLACE} in vec2 a_corner; in vec2 a_spot; in vec2 a_size; uniform float u_rig; uniform vec3 u_sun; uniform float u_tall; out vec2 v_at; flat out float v_mast;
  void main() { vec2 way = -normalize(u_sun.xy); v_mast = a_size.y * u_lift / max(u_rig, 0.01); float far = (u_tall + v_mast) * length(u_sun.xy) / u_sun.z;
    v_at = vec2(mix(-0.45, far, a_corner.x), a_corner.y * 0.5); vec2 p = (v_at.x * way + v_at.y * vec2(-way.y, way.x)) * u_rig;
    gl_Position = place(vec3(a_spot + vec2(p.x, -p.y) * u_px, a_size.x * u_metre + u_px)); }`,
`#version 300 es
  precision highp float; in vec2 v_at; flat in float v_mast; uniform vec3 u_sun; uniform float u_tall; uniform float u_dark; out vec4 colour;
  float slab(vec2 p, vec2 half_, float soft) { vec2 d = smoothstep(half_ + soft, half_ - soft, abs(p)); return d.x * d.y; }
  void main() { float k = length(u_sun.xy) / u_sun.z, far = (u_tall + v_mast) * k, s = max(v_at.x, 0.0), soft = 0.015 + 0.03 * s, up = v_mast * k;
    float foot = exp(-dot(v_at, v_at) * 22.0), mast = step(0.0, v_at.x) * smoothstep(0.03 + soft, 0.0, abs(v_at.y)) * 0.04 / (0.04 + soft * 0.4);
    float rig = max(slab(v_at - vec2(0.62 * k + up, 0.0), vec2(0.17, 0.2), soft), slab(v_at - vec2(1.14 * k + up, 0.0), vec2(0.17, 0.11), soft));
    float a = max(0.6 * foot, max(mast, 0.7 * rig) * 0.45 * (1.0 - 0.8 * s / far)); colour = vec4(vec3(0.0), a * mix(0.8, 1.0, u_dark)); }`];

// a column: SIDES faces and a lid; z is 0 at the foot, 1 at the rim, 2 on the lid
function prism() {
  const out = [], p = (k, z) => [Math.cos((k / SIDES) * 2 * Math.PI), Math.sin((k / SIDES) * 2 * Math.PI), z];
  for (let k = 0; k < SIDES; k++) out.push(p(k, 0), p(k + 1, 0), p(k + 1, 1), p(k, 0), p(k + 1, 1), p(k, 1), [0, 0, 2], p(k, 2), p(k + 1, 2));
  return new Float32Array(out.flat());
}
const strip = () => new Float32Array(Array.from({ length: SEGMENTS + 1 }, (_, i) => [i / SEGMENTS, 1, i / SEGMENTS, -1]).flat());

/**
 * The layer over the raised ground. opts: lift() (0 flat to 1 raised), rise() (the exaggeration in use), time() (seconds, negative when still),
 * size() (1 on a large map, less on a small one), colours ({arc, spark, states: {status: its colour}}, in CSS),
 * glyph(status) (its symbol as an image), dark (the theme: a repeater stands in the evening, not in the day),
 * light() ({sun, dark}: the light of the scenery around the repeaters, null for the usual one).
 */
export function depthLayer({ lift, rise, time, size, colours, glyph, dark, light = () => null }) {
  const STATUSES = Object.keys(colours.states);
  let gl, map, programs, buffers, glyphs, compile, bind, release, matrix = null, columns = [], arcs = [], stale = true, inks = null;
  let stands = null, seen = null, rig = 0, asked = false, since = -Infinity, scans = null;   // the repeaters, those on screen, how much of them is drawn
  function upload() {
    const spot = (lon, lat) => { const [x, y] = mercator(lon, lat); return [x - ORIGIN[0], y - ORIGIN[1]]; };
    const head = (c) => (c.head ? STATUSES.indexOf(c.status) : -1);
    const send = (buffer, rows) => { const data = new Float32Array(rows.flat()); gl.bindBuffer(gl.ARRAY_BUFFER, buffer); gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW); return data; };
    stands = send(buffers.columns, columns.map((c) => [...spot(c.lon, c.lat), c.ground, c.height, ...inks.states[c.status], head(c)]));
    const tops = new Map(columns.map((c) => [c.pk, c.height]));
    send(buffers.arcs, arcs.map((a) => { const p = spot(a.from.lon, a.from.lat), q = spot(a.to.lon, a.to.lat); return [...p, ...q, a.from.ground, a.to.ground, 0.32 * Math.hypot(q[0] - p[0], q[1] - p[1]), a.power, tops.get(a.from.pk) ?? -1, tops.get(a.to.pk) ?? -1]; }));
    seen = new Float32Array(stands.length);
    stale = false;
  }
  const project = (x, y, z) => [0, 1, 3].map((i) => matrix[i] * x + matrix[4 + i] * y + matrix[8 + i] * z + matrix[12 + i]);
  /** How much of the repeaters stands in this frame; the model is asked for when the map first comes close, and again at each approach until it is there. */
  function grown() {
    const zoom = map.getZoom();
    if (zoom < SWITCH - 0.5) asked = false;
    else if (!asked) { asked = true; scans.ask(); if (!model) loadRepeater().then(() => { if (time() >= 0) since = performance.now(); map?.triggerRepaint(); }); }
    const here = Math.min(1, (performance.now() - since) / 400);     // it came late: it grows instead of appearing
    if (model && here < 1) map.triggerRepaint();
    return model ? standing(zoom) * here : 0;
  }
  /** The repeaters on screen, handed to the graphics chip: how many wear the usual equipment, then the scans of the others. */
  function gather(unit, m, up, sun) {
    const own = [];
    let n = 0;
    for (let i = 0; i < stands.length; i += ROW) {
      const x = stands[i], y = stands[i + 1], z = stands[i + 2] * m, tall = (stands[i + 3] * up + RIG * rig) * unit;
      const ends = [project(x, y, z), project(x, y, z + tall), project(x - sun[0] / sun[2] * tall, y + sun[1] / sun[2] * tall, z)];   // its foot, its top, the end of its shadow
      if (ends[0][2] <= 0 || [[0, 1, 1.12], [0, -1, 1.12], [1, 1, 1.15], [1, -1, 1.15]].some(([axis, way, edge]) => ends.every((p) => way * p[axis] > edge * p[2]))) continue;
      const { pk } = columns[i / ROW], scan = scans.get(pk, ends[0][2]);
      if (scan) own.push([scan, i]); else { seen.set(stands.subarray(i, i + ROW), n); n += ROW; }
    }
    own.forEach(([scan, i], k) => {      // after the others: those are drawn at once, these one by one
      const row = n + k * ROW, one = rig * up * RIG / model.height * unit;
      seen.set(stands.subarray(i, i + ROW), row);
      seen[row] += (model.tip[0] - scan.tip[0]) * one; seen[row + 1] -= (model.tip[1] - scan.tip[1]) * one;      // its antenna ends where the links and the symbol look for it
    });
    gl.bindBuffer(gl.ARRAY_BUFFER, buffers.seen); gl.bufferData(gl.ARRAY_BUFFER, seen.subarray(0, n + own.length * ROW), gl.DYNAMIC_DRAW);
    return [n / ROW, own.map(([scan]) => scan)];
  }
  function ink() {
    inks = { arc: rgb(colours.arc), spark: rgb(colours.spark), states: Object.fromEntries(STATUSES.map((s) => [s, rgb(colours.states[s])])) };
    const size = 64, cv = document.createElement("canvas"), x = cv.getContext("2d");
    cv.width = size * STATUSES.length; cv.height = size;
    STATUSES.forEach((s, i) => x.drawImage(glyph(s), i * size, 0, size, size));
    gl.bindTexture(gl.TEXTURE_2D, glyphs);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false); gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, cv);
    for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
  }
  const px = () => size() / (512 * 2 ** map.getZoom());            // a pixel at the middle of the map, in mercator units
  const metre = () => rise() / (40075016.7 * Math.cos(map.getCenter().lat * RAD));   // a metre of ground as it is drawn
  return {
    id: "depth", type: "custom", renderingMode: "3d",
    /** columns: [{pk, lon, lat, ground (m), height (px), status, head: its symbol stands on top}]; arcs: [{from, to: {pk, lon, lat, ground}, power 0..1}] */
    set(nextColumns, nextArcs) { columns = nextColumns; arcs = nextArcs; stale = true; map?.triggerRepaint(); },
    onAdd(m, context) {
      map = m; gl = context; ({ compile, bind, release } = tools(gl));
      scans = shelf(gl, compile, () => map?.triggerRepaint());
      programs = [PRISM, HEAD, ARC].map(compile);
      buffers = { prism: gl.createBuffer(), strip: gl.createBuffer(), columns: gl.createBuffer(), arcs: gl.createBuffer(), seen: gl.createBuffer(), corners: gl.createBuffer() };
      gl.bindBuffer(gl.ARRAY_BUFFER, buffers.prism); gl.bufferData(gl.ARRAY_BUFFER, prism(), gl.STATIC_DRAW);
      gl.bindBuffer(gl.ARRAY_BUFFER, buffers.strip); gl.bufferData(gl.ARRAY_BUFFER, strip(), gl.STATIC_DRAW);
      gl.bindBuffer(gl.ARRAY_BUFFER, buffers.corners); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, -1, 1, -1, 0, 1, 1, 1]), gl.STATIC_DRAW);
      glyphs = gl.createTexture();
      ink();
      stale = true;
    },
    onRemove() { scans.empty(); for (const b of Object.values(buffers)) gl.deleteBuffer(b); for (const p of programs) gl.deleteProgram(p.program); gl.deleteTexture(glyphs); map = null; },
    render(_, args) {
      const up = lift();
      if (up <= 0) return;
      if (stale) upload();
      const m = Array.from(args.defaultProjectionData?.mainMatrix || args.modelViewProjectionMatrix);
      for (let i = 0; i < 4; i++) m[12 + i] += m[i] * ORIGIN[0] + m[4 + i] * ORIGIN[1];
      matrix = m;
      const canvas = gl.canvas, dpr = canvas.width / canvas.clientWidth, close = Math.min(1, Math.max(0, (map.getZoom() - 6) / 5));
      const [prisms, heads, bows] = programs, spot = [["a_spot", 2], ["a_size", 2], ["a_ink", 3], ["a_state", 1]];
      const use = (p) => {
        gl.useProgram(p.program);
        gl.uniformMatrix4fv(p.uniforms.u_matrix, false, new Float32Array(m));
        gl.uniform1f(p.uniforms.u_px, px()); gl.uniform1f(p.uniforms.u_metre, metre()); gl.uniform1f(p.uniforms.u_lift, up);
      };
      gl.enable(gl.DEPTH_TEST); gl.depthFunc(gl.LEQUAL); gl.depthMask(true);
      gl.disable(gl.CULL_FACE); gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      rig = grown();
      if (rig > 0 && !buffers.mesh) {      // nothing of this is prepared for a reader who stays far
        programs.push(...[SHADE, RIGGED].map(compile));
        buffers.mesh = gl.createBuffer(); buffers.order = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, buffers.mesh); gl.bufferData(gl.ARRAY_BUFFER, model.vertices, gl.STATIC_DRAW);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, buffers.order); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, model.order, gl.STATIC_DRAW);
      }
      if (programs.some((p) => !p.linked)) rig = 0;      // a graphics chip that refuses the model keeps the columns
      if (rig < 1) {
        use(prisms);
        gl.uniform1f(prisms.uniforms.u_wide, (1.5 + 2.6 * close) * (1 - rig));
        bind(prisms, buffers.prism, [["a_at", 3]], 0); bind(prisms, buffers.columns, spot, 1);
        gl.drawArraysInstanced(gl.TRIANGLES, 0, SIDES * 9, columns.length);
        release(prisms);
      }
      const k = model ? rig * up * RIG / model.height : 0, tip = k ? [k * model.tip[0], -k * model.tip[1], k * model.tip[2]] : [0, 0, 0];     // pixels of a metre of the model; where its antenna ends
      if (k > 0) {
        const { sun, dark: dim } = light() || { sun: SUN, dark: dark ? 1 : 0 }, [, , , shades, rigs] = programs, [n, own] = gather(px(), metre(), up, sun), lean = map.getPitch() * RAD, way = map.getBearing() * RAD, eye = [-Math.sin(lean) * Math.sin(way), -Math.sin(lean) * Math.cos(way), Math.cos(lean)];
        gl.depthMask(false);
        use(shades);
        gl.uniform1f(shades.uniforms.u_rig, k); gl.uniform3f(shades.uniforms.u_eye, ...eye); gl.uniform3f(shades.uniforms.u_sun, ...sun); gl.uniform1f(shades.uniforms.u_tall, model.height); gl.uniform1f(shades.uniforms.u_dark, dim);
        bind(shades, buffers.corners, [["a_corner", 2]], 0); bind(shades, buffers.seen, spot, 1);
        gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, n + own.length);
        release(shades);
        gl.depthMask(true); gl.enable(gl.CULL_FACE); gl.cullFace(gl.BACK); gl.frontFace(gl.CCW);
        use(rigs);
        gl.uniform1f(rigs.uniforms.u_rig, k); gl.uniform1f(rigs.uniforms.u_half, model.half); gl.uniform1f(rigs.uniforms.u_dark, dim); gl.uniform3f(rigs.uniforms.u_sun, ...sun);
        gl.uniform3f(rigs.uniforms.u_eye, ...eye);
        gl.uniform1f(rigs.uniforms.u_drop, 0);
        bind(rigs, buffers.mesh, [["a_at", 4, gl.SHORT, 8], ["a_normal", 4, gl.BYTE, 4], ["a_skin", 4, gl.UNSIGNED_BYTE, 4]], 0); bind(rigs, buffers.seen, spot, 1);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, buffers.order);
        gl.drawElementsInstanced(gl.TRIANGLES, model.order.length, gl.UNSIGNED_SHORT, 0, n);
        const row = (k) => 4 * ROW * (n + k), fits = own.map((scan) => scan.fit(model.height));
        fits.forEach(([, foot], k) => {      // the mast alone, ending where its own equipment begins
          gl.uniform1f(rigs.uniforms.u_drop, MAST - foot);
          bind(rigs, buffers.seen, spot, 1, row(k));
          gl.drawElementsInstanced(gl.TRIANGLES, model.bare, gl.UNSIGNED_SHORT, 0, 1);
        });
        release(rigs);
        if (own.length) {
          const worn = scans.program;
          use(worn);
          gl.uniform1f(worn.uniforms.u_rig, k); gl.uniform1f(worn.uniforms.u_dark, dim); gl.uniform3f(worn.uniforms.u_sun, ...sun); gl.uniform3f(worn.uniforms.u_eye, ...eye);
          own.forEach((scan, i) => { gl.uniform2f(worn.uniforms.u_fit, ...fits[i]); bind(worn, buffers.seen, spot, 1, row(i)); scan.draw(worn, bind); });
          release(worn);
        }
        gl.disable(gl.CULL_FACE);
        scans.load();
      }
      gl.depthMask(false);
      use(bows);
      gl.uniform2f(bows.uniforms.u_view, canvas.width / 2, canvas.height / 2); gl.uniform1f(bows.uniforms.u_width, (0.8 + 0.5 * close) * dpr);
      gl.uniform1f(bows.uniforms.u_time, time()); gl.uniform3f(bows.uniforms.u_ink, ...inks.arc); gl.uniform3f(bows.uniforms.u_spark, ...inks.spark);
      gl.uniform4f(bows.uniforms.u_mount, rig * up, k * MOUNT, tip[0], tip[1]);
      bind(bows, buffers.strip, [["a_t", 2]], 0); bind(bows, buffers.arcs, [["a_ends", 4], ["a_bow", 4], ["a_tops", 2]], 1);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 2 * (SEGMENTS + 1), arcs.length);
      release(bows);
      use(heads);
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, glyphs);
      gl.uniform1i(heads.uniforms.u_glyphs, 0); gl.uniform1f(heads.uniforms.u_states, STATUSES.length); gl.uniform1f(heads.uniforms.u_dot, (10 + 6 * close) * dpr * (0.4 + 0.6 * size()));
      gl.uniform3f(heads.uniforms.u_tip, ...tip);
      bind(heads, buffers.columns, spot, 0);
      gl.drawArrays(gl.POINTS, 0, columns.length);
      release(heads);
    },
    /** The repeater whose column passes within `reach` pixels of a point of the canvas, the nearest to the eye first; null when none does. */
    pick(point, reach = 7) {
      if (!map || !matrix || lift() < 1) return null;
      const { clientWidth: w, clientHeight: h } = gl.canvas, unit = px(), m = metre();
      const screen = (...at) => { const [x, y, k] = project(...at); return [(x / k + 1) * w / 2, (1 - y / k) * h / 2, k]; };
      const [cx, cy] = mercator(map.getCenter().lng, map.getCenter().lat), middle = project(cx - ORIGIN[0], cy - ORIGIN[1], 0)[2], broad = (wide) => (rig ? rig * RIG * wide / model.height * size() : 0);
      let best = null;
      for (const c of columns) {
        const [mx, my] = mercator(c.lon, c.lat), x = mx - ORIGIN[0], y = my - ORIGIN[1];
        const tall = c.height + rig * RIG;
        const [ax, ay] = screen(x, y, c.ground * m), [bx, by, far] = screen(x, y, c.ground * m + (tall + (c.head ? 5 : 0)) * unit);
        const t = Math.min(1, Math.max(0, ((point.x - ax) * (bx - ax) + (point.y - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2 || 1)));
        if (Math.hypot(point.x - ax - t * (bx - ax), point.y - ay - t * (by - ay)) <= (t * tall > c.height ? Math.max(reach, broad(scans.wide(c.pk) ?? model.wide) * middle / far) : reach) && (!best || far < best.far)) best = { pk: c.pk, far };
      }
      return best?.pk ?? null;
    },
  };
}
