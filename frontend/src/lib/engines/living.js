// The living scenery of the map in 3D: woods, houses, churches and wind turbines on the measured ground, clouds, rain and
// aircraft over it, under the sun of this very minute. One custom WebGL2 layer drawn on the ground and under every
// symbol and name; the columns, repeaters and arcs of depth.js come after it, so nothing here ever hides what is measured.
// Where things stand comes from the basemap's tiles (tiles.js) and from OpenStreetMap's landmarks (scripts/build_landmarks.py),
// what they look like from Blender (scripts/blender/scenery.py), the sky from sky.js.
import { ORIGIN, asset, heightAt, mercator, tools } from "./depth.js";
import { ahead, chance, clouds, daylight, drift, outward, ramp, readPlanes, season, feast, sunAt, towards, weatherAt } from "./sky.js";
import { HOMES, KINDS, LAND, footprints, landMask, lanes, pierced, plant, readTile, triangulate } from "./tiles.js";

const RAD = Math.PI / 180, EARTH = 40075016.7;
const lonOf = (x) => x * 360 - 180, latOf = (y) => Math.atan(Math.sinh(Math.PI * (1 - 2 * y))) / RAD;

// ---------------------------------------------------------------- the files
/** The joints a model can have: wings, legs, a head, a flag. */
const JOINTS = 16;
/** The models written by scripts/blender/scenery.py, whose docstring gives the format; throws on anything else. */
export function readScenery(raw) {
  const at = new DataView(raw.buffer, raw.byteOffset, raw.byteLength), text = (from, to) => String.fromCharCode(...raw.subarray(from, to)).replace(/\0+$/, "");
  if (raw.length < 12 || text(0, 6) !== "BMLSCN" || at.getUint16(6, true) !== 1) throw new Error("scenery: not a file of models");
  const n = at.getUint16(8, true), models = {};
  let vertex = 12 + 48 * n, points = 0;
  for (let k = 0; k < n && 60 + 48 * k <= raw.length; k++) points += at.getUint16(24 + 48 * k, true);
  let index = vertex + 16 * points;
  for (let k = 0; k < n; k++) {
    const h = 12 + 48 * k;
    if (h + 48 > raw.length) throw new Error("scenery: a broken file");
    const count = at.getUint16(h + 12, true), faces = at.getUint16(h + 14, true), [half, height, wide, deep, ...hub] = [16, 20, 24, 28, 32, 36, 40].map((d) => at.getFloat32(h + d, true));
    if (!faces || !(half > 0 && height > 0 && wide > 0 && deep > 0) || index + 6 * faces > raw.length) throw new Error("scenery: a broken file");
    for (let i = 0; i < 3 * faces; i++) if (at.getUint16(index + 2 * i, true) >= count) throw new Error("scenery: a broken file");
    models[text(h, h + 12)] = { vertex: vertex - 12 - 48 * n, index: index - 12 - 48 * n - 16 * points, count: 3 * faces, half, height, wide, deep, hub, axis: at.getUint32(h + 44, true) };
    vertex += 16 * count; index += 6 * faces;
  }
  // the joints: model, number, then what the shader reads of each (STAND)
  const joints = at.getUint16(10, true);
  if (index + 52 * joints !== raw.length) throw new Error("scenery: a broken file");
  for (let k = 0; k < joints; k++) {
    const from = index + 52 * k, m = Object.values(models)[at.getUint16(from, true)], number = at.getUint16(from + 2, true), values = Array.from({ length: 12 }, (_, i) => at.getFloat32(from + 4 + 4 * i, true));
    if (!m || number < 1 || number > JOINTS || !values.every(Number.isFinite) || !(values[8] >= 0 && values[8] < number)) throw new Error("scenery: a broken file");
    (m.joints ||= new Float32Array(12 * JOINTS)).set(values, 12 * (number - 1));
  }
  return { models, vertices: raw.slice(12 + 48 * n, 12 + 48 * n + 16 * points), order: raw.slice(12 + 48 * n + 16 * points, index) };
}
/** Two files of models as one. */
function together(a, b) {
  const join = (p, q) => { const out = new Uint8Array(p.length + q.length); out.set(p); out.set(q, p.length); return out; };
  return { models: { ...a.models, ...Object.fromEntries(Object.entries(b.models).map(([name, m]) => [name, { ...m, vertex: m.vertex + a.vertices.length, index: m.index + a.order.length }])) }, vertices: join(a.vertices, b.vertices), order: join(a.order, b.order) };
}
/** The kinds of landmarks.bin, in its order, as models. */
export const MARKS = ["turbine", "mill", "church", "lighthouse", "belfry", "atomium", "lion"];
/** The landmarks written by scripts/build_landmarks.py: [{kind, lon, lat, tall (m, 0 when unknown)}]. */
export function readMarks(raw) {
  const at = new DataView(raw.buffer, raw.byteOffset, raw.byteLength), kinds = raw.length > 10 ? at.getUint16(8, true) : 0, out = [];
  if (String.fromCharCode(...raw.subarray(0, 6)) !== "BMLMRK" || at.getUint16(6, true) !== 1 || kinds !== MARKS.length) throw new Error("landmarks: not a file of landmarks");
  let from = 10 + 2 * kinds;
  for (let k = 0; k < kinds; k++) {
    const n = at.getUint16(10 + 2 * k, true);
    if (from + 5 * n > raw.length) throw new Error("landmarks: a broken file");
    for (let i = 0; i < n; i++) out.push({ kind: MARKS[k], lon: 2.3 + 4.3 * at.getUint16(from + 2 * i, true) / 65535, lat: 49.3 + 2.6 * at.getUint16(from + 2 * n + 2 * i, true) / 65535, tall: raw[from + 4 * n + i] });
    from += 5 * n;
  }
  return out;
}
/** Whether a point is inside rings of [lat, lon] (even-odd, holes and exclaves included), prepared once: the country has thousands of corners. */
export function insideOf(rings, step = 0.004) {
  const rows = new Map();
  for (const ring of rings) for (let i = 0, k = ring.length - 1; i < ring.length; k = i++) {
    const [a, b] = ring[k][0] < ring[i][0] ? [ring[k], ring[i]] : [ring[i], ring[k]];
    for (let j = Math.ceil(a[0] / step - 0.5); (j + 0.5) * step < b[0]; j++) {
      if (!rows.has(j)) rows.set(j, []);
      rows.get(j).push(a[1] + (((j + 0.5) * step - a[0]) / (b[0] - a[0])) * (b[1] - a[1]));
    }
  }
  return (lat, lon) => { let n = 0; for (const x of rows.get(Math.floor(lat / step)) || []) if (x > lon) n++; return n % 2 === 1; };
}

// ---------------------------------------------------------------- sizes
/** Pixels of a model at the scale of a country or a province, where its true size would be a speck; from a town on, the true size takes over. */
const TALL = { oak: 12, poplar: 15, fir: 14, bush: 4, cow: 2, house: 9, row: 11, farm: 8, tower: 17, church: 20, belfry: 27, mill: 19, lighthouse: 25, atomium: 34, lion: 21, turbine: 26,
  xmastree: 23, snowman: 15, gift: 12, egg: 14, rabbit: 17, pumpkin: 14, ghost: 17, nicolas: 25, flag: 27 };
/** Pixels across what crosses the sky on a feast, and the towns where it is kept. */
const CROSS = { sleigh: 74, bell: 34, witch: 40, bats: 44 };
const FAIRS = [[4.352, 50.847], [4.402, 51.22], [3.725, 51.054], [3.224, 51.209], [5.575, 50.645], [4.867, 50.467], [3.952, 50.454], [4.444, 50.411], [5.338, 50.931], [4.7, 50.88], [5.812, 49.684], [5.716, 50.005], [2.92, 51.228], [3.387, 50.607], [5.867, 50.59]];
/** What moves along the lines of the basemap: its models, the zoom it comes at, pixels long, pixels between two, pixels a second and,
 *  once that is faster, the true metres a second. It stands for the traffic there is, and measures none. */
const MOVERS = {
  rail: { kinds: ["train"], from: 11.8, long: 15, gap: 460, pace: 17, true: 28, cars: 5 },
  motorway: { kinds: ["car", "car", "truck", "car"], from: 12.2, long: 9, gap: 85, pace: 15, true: 28 },
  road: { kinds: ["car", "car", "car", "car", "truck"], from: 13, long: 9, gap: 150, pace: 9, true: 16 },
  boat: { kinds: ["barge"], from: 11.5, long: 30, gap: 420, pace: 3, true: 3 },
  bike: { kinds: ["cyclist"], from: 14.2, long: 7, gap: 130, pace: 4, true: 5 },
};
const RUNNING = ["train", "coach", "car", "truck", "barge", "cyclist"];
const BIRDS = ["goose", "duck", "gull"];
/** Pixels across a bird and a balloon. */
const BIRD = 13, BALLOON = 30;
/** From this zoom the weather is asked for the place in view, and named after its town. */
const CLOSE = 10;
/** Close to the ground, how much taller than true: the ground itself is drawn twice as high. */
const TRUE = 1.5;
/** Pixels above the ground of something `m` metres up when a metre is `metre` pixels: true near the ground, never past the eye. */
export const aloft = (m, metre, most = 210) => most * (1 - Math.exp(-Math.max(0, m) * metre / most));
/** How many tiles of the lattice at most. */
const MOST_TILES = 36, CELLS = 256, FOLDS = 24, SPARKS = 130;
const ROW = 15, FIELDS = [["a_spot", 2], ["a_foot", 4], ["a_size", 4], ["a_life", 3], ["a_more", 2]];   // place; ground, turn, seed, snow; scale, 1 when true to size; born, gone, spin; height in the air (px), gloom

// ---------------------------------------------------------------- the programs
const COMMON = `precision highp float; precision highp int; uniform mat4 u_matrix; uniform float u_px; uniform float u_metre; uniform float u_lift; uniform float u_now; uniform float u_time; uniform vec3 u_eye;`;
const LIGHT = `uniform vec3 u_sun; uniform vec3 u_key; uniform vec3 u_above; uniform float u_dim;
  vec3 lit(vec3 ink, vec3 n, float open) { vec3 below = u_above * vec3(0.62, 0.58, 0.5); return ink * (mix(below, u_above, n.z * 0.5 + 0.5) * open * 1.05 + u_key * max(dot(n, u_sun), 0.0) * mix(open, 1.0, 0.5)) * u_dim; }
  vec4 inked(vec3 c) { c = max(c, 0.0); return vec4(sqrt(mix(c, 1.0 - 0.35 * exp((0.65 - c) / 0.35), step(0.65, c))), 1.0); }`;      // full sunlight keeps the folds of a cloud
const INSTANCE = `in vec2 a_spot; in vec4 a_foot; in vec4 a_size; in vec3 a_life; in vec2 a_more; uniform vec2 u_unit; uniform vec2 u_true; uniform float u_show;
  float grown() { float up = clamp((u_now - a_life.x) * 2.2, 0.0, 1.0), down = 1.0 - clamp((u_now - a_life.y) * 3.0, 0.0, 1.0); up = 1.0 - pow(1.0 - up, 3.0); return max(up * (1.0 + 0.35 * (1.0 - up)) * down * u_show * u_lift, 0.0); }
  vec2 turned(vec2 p, float a) { float s = sin(a), c = cos(a); return vec2(p.x * c + p.y * s, p.y * c - p.x * s); }
  vec3 unit() { return a_size.xyz * mix(u_unit.xxy, u_true.xxy, a_size.w); }`;
const NOISE = `float h3(vec3 p) { p = fract(p * vec3(0.1031, 0.103, 0.0973)); p += dot(p, p.yxz + 33.33); return fract((p.x + p.y) * p.z); }
  float smooth3(vec3 p) { vec3 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f); return mix(mix(mix(h3(i), h3(i + vec3(1, 0, 0)), f.x), mix(h3(i + vec3(0, 1, 0)), h3(i + vec3(1, 1, 0)), f.x), f.y), mix(mix(h3(i + vec3(0, 0, 1)), h3(i + vec3(1, 0, 1)), f.x), mix(h3(i + vec3(0, 1, 1)), h3(i + vec3(1, 1, 1)), f.x), f.y), f.z); }
  float billow(vec3 p) { return 0.55 * smooth3(p) + 0.3 * smooth3(p * 2.1 + 7.0) + 0.15 * smooth3(p * 4.3 + 3.0); }`;
// a model where it stands: it sways, turns its rotor, takes its place, and gives the fragment what it needs
const STAND = `${COMMON} ${INSTANCE} in vec4 a_at; in vec4 a_normal; in vec4 a_skin; uniform float u_half; uniform float u_tall; uniform vec3 u_hub; uniform int u_axis; uniform float u_wind; uniform float u_flat; uniform vec3 u_cast; uniform vec4 u_joints[${3 * JOINTS}];
  out vec3 v_normal; out vec4 v_skin; out vec3 v_at; flat out int v_part; flat out vec4 v_way;
  void main() { vec3 p = a_at.xyz / 32767.0 * u_half, n = a_normal.xyz / 127.0; int part = int(a_at.w + 0.5); float g = grown();
    if (part == 4 && u_axis > 0) { float a = u_time * a_life.z + a_foot.z * 6.283, s = sin(a), c = cos(a); mat2 r = mat2(c, s, -s, c); vec3 q = p - u_hub;
      if (u_axis == 1) { q.yz = r * q.yz; n.yz = r * n.yz; } else if (u_axis == 2) { q.xz = r * q.xz; n.xz = r * n.xz; } else { q.xy = r * q.xy; n.xy = r * n.xy; } p = q + u_hub; }
    // a joint: its pivot and phase; its axis, as long as it swings (radians), and its turns a second; the joint it hangs on, its kind, waves a metre
    for (int j = int(a_normal.w + 0.5), k = 0; j > 0 && k < 3; k++) { vec4 at = u_joints[3 * j - 3], axis = u_joints[3 * j - 2], how = u_joints[3 * j - 1]; vec3 q = p - at.xyz; float turn = 6.2832 * (u_time * axis.w + at.w + a_foot.z);
      if (how.y < 0.5) { float a = length(axis.xyz); vec3 e = axis.xyz / max(a, 1e-4); a *= sin(turn); float s = sin(a), c = cos(a); p = at.xyz + q * c + cross(e, q) * s + e * dot(e, q) * (1.0 - c); n = n * c + cross(e, n) * s + e * dot(e, n) * (1.0 - c); }
      else if (how.y < 1.5) p += axis.xyz * length(q) * sin(turn - 6.2832 * length(q) * how.w);
      else p += axis.xyz * abs(sin(0.5 * turn));
      j = int(how.x + 0.5); }
    if (part == 1 || part == 2) { float bend = p.z / u_tall; p.xy += u_tall * u_wind * bend * bend * vec2(sin(u_time * 1.7 + a_foot.z * 40.0 + a_spot.x * 90000.0), cos(u_time * 1.3 + a_foot.z * 23.0)); }
    vec3 k = unit() * g; v_at = p; v_part = part; v_skin = a_skin / 255.0; v_way = vec4(a_foot.z, a_foot.w, a_more.y, a_size.z / max(a_size.x, 1e-4));
    n /= max(a_size.xyz, 1e-4); n.xy = turned(n.xy, a_foot.y); v_normal = n; p *= k; p.xy = turned(p.xy, a_foot.y); float air = a_more.x * u_px * u_lift;
    if (u_flat > 0.5) { p.xy -= u_cast.xy / u_cast.z * (p.z + air); p.z = 0.0; air = 0.0; }
    gl_Position = u_matrix * vec4(a_spot + vec2(p.x, -p.y), a_foot.x * u_metre + air + p.z, 1.0); }`;
const PROPS = [`#version 300 es
  ${STAND}`, `#version 300 es
  ${COMMON} ${LIGHT} in vec3 v_normal; in vec4 v_skin; in vec3 v_at; flat in int v_part; flat in vec4 v_way; uniform vec4 u_season; uniform float u_bare; uniform float u_bloom; uniform float u_night; uniform float u_half; out vec4 colour;
  ${NOISE}
  float h(float n) { return fract(sin(n * 91.17 + v_way.x * 437.3) * 43758.5); }
  void main() { vec3 n = normalize(v_normal), ink = v_skin.rgb; ink *= ink; float seed = v_way.x;
    if (v_part == 1) { float grain = smooth3(v_at * 2.6 + seed * 50.0);      // a crown thins until its branches show, and no two trees turn on the same day
      if (grain * 0.75 + 0.25 * h3(floor(v_at * 9.0)) < u_bare * (0.75 + 0.3 * seed)) discard;
      vec3 leaf = u_season.rgb * u_season.rgb * mix(vec3(1.0), seed < 0.33 ? vec3(1.25, 0.72, 0.6) : seed < 0.66 ? vec3(1.15, 1.35, 0.9) : vec3(0.8, 0.95, 0.9), 0.75 * u_season.a * (1.0 - u_bare)) * (1.0 - 0.6 * u_bare);
      ink = mix(ink * (0.82 + 0.36 * seed), leaf * (0.4 + 1.6 * dot(ink, vec3(0.4, 0.9, 0.3))) * 1.4, u_season.a * mix(1.0, 0.7 + 0.5 * h(5.0), 0.6)); ink *= 0.86 + 0.3 * grain;
      if (h(9.0) < 0.2 * u_bloom) ink = mix(ink, h(2.0) < 0.5 ? vec3(0.9, 0.62, 0.7) : vec3(0.92, 0.9, 0.86), smoothstep(0.3, 0.55, grain)); }
    if (v_part == 2) ink *= 0.75 + 0.5 * seed;
    if (v_part == 5) ink *= seed < 0.42 ? vec3(1.0) : seed < 0.66 ? vec3(1.5, 1.75, 1.85) : seed < 0.85 ? vec3(0.82, 0.72, 0.7) : vec3(1.35, 1.3, 1.1);
    if (v_part == 12) ink *= seed < 0.3 ? vec3(1.0) : seed < 0.45 ? vec3(0.09, 0.1, 0.12) : seed < 0.6 ? vec3(0.42, 0.45, 0.48) : seed < 0.75 ? vec3(0.62, 0.07, 0.06) : seed < 0.9 ? vec3(0.08, 0.2, 0.46) : vec3(0.85, 0.52, 0.08);
    if (v_part == 6) ink *= seed < 0.5 ? vec3(1.0) : seed < 0.8 ? vec3(0.62, 0.75, 0.95) : vec3(1.25, 0.95, 0.8);
    float white = v_way.y * smoothstep(0.25, 0.7, n.z) * (v_part == 3 || v_part == 4 ? 0.0 : 1.0); ink = mix(ink, vec3(0.86, 0.9, 0.95), white);
    vec3 c = lit(ink, n, v_skin.a);
    if (v_part == 3) { float on = step(h(floor(v_at.x * 0.7) + 7.0 * floor(v_at.z * 0.45)), 0.62) * u_night; c = mix(c + 0.12 * u_above * max(reflect(-u_eye, n).z, 0.0), vec3(1.0, 0.72, 0.34) * 1.05, on); }
    if (v_part >= 7 && v_part != 12) { float blink = u_time < 0.0 ? 1.0 : v_part == 9 ? step(0.92, fract(u_time * 0.9 + seed)) : v_part == 10 ? smoothstep(0.55, 0.7, fract(u_time * 0.5 + seed)) : 1.0;
      vec3 lamp = v_part == 7 || v_part == 10 ? vec3(1.0, 0.13, 0.1) : v_part == 8 ? vec3(0.15, 1.0, 0.4) : v_part == 11 ? vec3(1.0, 0.86, 0.6) : vec3(1.0); c = mix(c, lamp, blink * mix(0.35, 1.0, u_night)); }
    colour = inked(c); }`];
// a cloud is the same model: solid in a picture of its own, that is laid over the map blurred, so that it has no edge
const CLOUDS = [PROPS[0], `#version 300 es
  ${COMMON} ${LIGHT} in vec3 v_normal; in vec4 v_skin; in vec3 v_at; flat in vec4 v_way; uniform float u_flash; uniform float u_night; uniform float u_half; out vec4 colour;
  ${NOISE}
  void main() { vec3 n = normalize(v_normal), q = v_at / u_half * 4.5 + v_way.x * 31.0, e = vec3(0.09, 0.0, 0.0); float f = billow(q);
    n = normalize(n - 0.75 * vec3(billow(q + e.xyy) - f, billow(q + e.yxy) - f, billow(q + e.yyx) - f) / e.x); float gloom = v_way.z, high = clamp(v_at.z / u_half * 0.9 + 0.5, 0.0, 1.0), wrap = clamp(dot(n, u_sun) * 0.55 + 0.45, 0.0, 1.0);
    vec3 c = (u_above * mix(0.86, 1.3, n.z * 0.5 + 0.5) * mix(0.8, 1.0, high) * mix(0.75, 1.0, v_skin.a) * mix(0.9, 1.06, f) + u_key * wrap * wrap * 0.55) * mix(1.0, 0.62, gloom) * u_dim + u_flash * gloom * vec3(0.8, 0.85, 1.0); c *= mix(1.0, 0.42, u_night);
    colour = inked(c); }`];
// what stands or flies, laid flat on the ground away from the sun: in a picture of its own too, where two shadows are no darker than one
const SHADES = [PROPS[0], `#version 300 es
  ${COMMON} in vec3 v_normal; uniform float u_alpha; uniform float u_round; out vec4 colour;
  void main() { colour = vec4(u_alpha * mix(1.0, smoothstep(0.0, 0.75, abs(normalize(v_normal).z)), u_round)); }`];
// such a picture over the map, blurred
const PICTURE = [`#version 300 es
  in vec2 a_corner; out vec2 v_at; void main() { v_at = a_corner * 0.5 + 0.5; gl_Position = vec4(a_corner, 0.0, 1.0); }`, `#version 300 es
  precision highp float; in vec2 v_at; uniform sampler2D u_picture; uniform vec2 u_reach; uniform vec4 u_ink; out vec4 colour;
  void main() { vec4 c = texture(u_picture, v_at) * 0.16; for (int i = 0; i < 6; i++) { float a = float(i) * 1.0472; vec2 d = vec2(cos(a), sin(a)); c += texture(u_picture, v_at + d * u_reach) * 0.09; c += texture(u_picture, v_at + vec2(-d.y, d.x) * u_reach * 2.0) * 0.05; }
    colour = u_ink.a < 0.0 ? c * -u_ink.a : vec4(u_ink.rgb, 1.0) * c.a * u_ink.a; }`];
// the ground itself, over the basemap and by the land of each tile: water that moves and glitters, fields in parcels, towns alight at night, snow.
// u_land: water, wood and grass, town, field, a share each
const SOIL = [`#version 300 es
  ${COMMON} in vec2 a_cell; in float a_high; uniform vec3 u_place; out vec2 v_at; out vec3 v_eye;
  void main() { v_at = a_cell; vec3 at = vec3(u_place.xy + a_cell * u_place.z, a_high * u_metre); vec4 q = u_matrix * vec4(at, 1.0), r = u_matrix * vec4(at + vec3(u_eye.x, -u_eye.y, u_eye.z) * 16.0 * u_px, 1.0); q.z = r.z / r.w * q.w; v_eye = u_eye; gl_Position = q; }`,
`#version 300 es
  ${COMMON} in vec2 v_at; in vec3 v_eye; uniform sampler2D u_land; uniform vec2 u_corner; uniform float u_alpha; uniform float u_night; uniform float u_snow; uniform float u_wet; uniform float u_dark; uniform float u_fine; uniform vec3 u_crop0; uniform vec3 u_crop1; uniform vec3 u_crop2; uniform vec3 u_crop3; uniform vec3 u_sun; uniform vec3 u_key; uniform vec3 u_above; uniform vec3 u_low; uniform vec3 u_ground; uniform vec4 u_lamp0; uniform vec3 u_lamp1; out vec4 colour;
  ${NOISE}
  float hash(vec2 p) { return h3(vec3(p, 1.7)); }
  float wave(vec2 p, float t) { return smooth3(vec3(p, t)) + 0.5 * smooth3(vec3(p * 2.3 + 4.0, t * 1.6)); }
  void main() { vec4 land = texture(u_land, v_at); vec2 p = u_corner + v_at; float t = max(u_time, 0.0); vec3 ink = vec3(0.0), glow = vec3(0.0); float a = 0.0;
    // parcels: the nearest of scattered points, each field with its crop, its furrows and a thin edge
    if (land.a > 0.02 && u_dark < 0.5) { vec2 q = p * 15.0, i = floor(q), f = fract(q), best = vec2(0.0); float d1 = 9.0, d2 = 9.0;
      for (int y = -1; y <= 1; y++) for (int x = -1; x <= 1; x++) { vec2 c = vec2(x, y), o = c + 0.15 + 0.7 * vec2(hash(i + c), hash(i + c + 57.0)) - f; float d = abs(o.x + 0.35 * o.y) + abs(o.y - 0.35 * o.x); if (d < d1) { d2 = d1; d1 = d; best = i + c; } else if (d < d2) d2 = d; }
      float crop = hash(best + 11.0), turn = hash(best + 23.0) * 3.1416; vec3 field = crop < 0.32 ? u_crop0 : crop < 0.56 ? u_crop1 : crop < 0.8 ? u_crop2 : u_crop3;
      float furrow = sin(dot(p, vec2(cos(turn), sin(turn))) * 900.0) * 0.05 * smoothstep(0.7, 1.0, u_fine), edge = smoothstep(0.09, 0.02, d2 - d1); float b = land.a * (0.46 + furrow + 0.08 * edge), patch_ = smooth3(vec3(p * 7.0, 9.0)); ink += mix(mix(mix(u_crop0, u_crop2, 0.5), mix(u_crop1, vec3(0.9, 0.88, 0.7), 0.35), patch_), mix(field, vec3(0.5, 0.59, 0.4), edge * 0.45), u_fine) * b; a += b; }
    float grain = land.g * (0.10 + 0.16 * smooth3(vec3(p * 90.0, 2.0))) * (1.0 - u_dark); ink += vec3(0.42, 0.55, 0.32) * grain; a += grain;
    if (u_snow > 0.0) { float b = u_snow * (1.0 - land.r) * min(1.0, land.g + land.a + land.b) * (0.8 + 0.18 * smooth3(vec3(p * 30.0, 5.0))); ink = mix(ink, vec3(0.95, 0.97, 1.0), b); a = mix(a, 1.0, b); }
    ink *= u_ground;
    if (land.r > 0.02) { vec2 q = p * 70.0; float e = 0.06, w = wave(q, t * 0.5); vec3 n = normalize(vec3(-(wave(q + vec2(e, 0.0), t * 0.5) - w) / e * 0.16, (wave(q + vec2(0.0, e), t * 0.5) - w) / e * 0.16, 1.0));
      vec3 up = reflect(-v_eye, n), deep = mix(vec3(0.33, 0.55, 0.64), vec3(0.09, 0.17, 0.24), u_dark) * mix(vec3(1.0), u_ground, 0.8); float sheen = pow(1.0 - max(dot(n, v_eye), 0.0), 3.0), spark = pow(max(dot(up, normalize(u_sun + vec3(0.0, 0.0, 0.25))), 0.0), 90.0);
      vec3 water = mix(deep * (0.86 + 0.28 * w), u_low, 0.18 + 0.6 * sheen); float b = land.r * mix(0.72, 0.6, u_dark); ink = ink * (1.0 - b) + water * b; a = a * (1.0 - b) + b; glow += u_key * spark * land.r * (1.0 - 0.75 * u_night) * 0.9; }
    ink = mix(ink, ink * 0.86, u_wet);
    // towns at night: lamps along streets, by thousands, some of them trembling
    if (u_night > 0.0 && land.b > 0.02) { vec2 q = p * 58.0, i = floor(q), f = fract(q) - 0.5; float s = hash(i), r = length(f - 0.5 * vec2(hash(i + 3.0) - 0.5, hash(i + 7.0) - 0.5)), lamp = step(0.35, s) * exp(-r * r * 26.0) * (0.75 + 0.25 * sin(t * (1.0 + 3.0 * s) + s * 40.0));
      vec3 bulb = mix(vec3(1.0, 0.62, 0.24), vec3(1.0, 0.86, 0.62), hash(i + 13.0)); if (hash(i + 31.0) < 0.55 * u_lamp0.a) bulb = hash(i + 37.0) < 0.5 ? u_lamp0.rgb : u_lamp1;
      glow += (bulb * lamp * 0.85 + vec3(1.0, 0.55, 0.2) * 0.16) * land.b * u_night; }
    colour = vec4(ink + glow, min(a, 1.0)) * u_alpha; }`];
// a real building: walls straight up from its outline, a flat roof, windows by the metre
const BLOCKS = [`#version 300 es
  ${COMMON} in vec2 a_spot; in vec4 a_wall; in vec3 a_face; uniform vec2 u_true; uniform float u_show; uniform vec2 u_life; uniform float u_flat; uniform vec3 u_cast; out vec3 v_normal; out vec3 v_wall; flat out float v_seed;
  void main() { float g = clamp((u_now - u_life.x) * 1.6, 0.0, 1.0); g = 1.0 - pow(1.0 - g, 3.0); g *= (1.0 - clamp((u_now - u_life.y) * 3.0, 0.0, 1.0)) * u_show * u_lift;
    v_normal = a_face; v_wall = vec3(a_wall.z, a_wall.y, a_wall.y); v_seed = a_wall.w; float up = a_wall.y * u_true.y * g; vec2 off = u_flat > 0.5 ? u_cast.xy / u_cast.z * up * vec2(-1.0, 1.0) : vec2(0.0);
    gl_Position = u_matrix * vec4(a_spot + off, a_wall.x * u_metre + (u_flat > 0.5 ? 0.0 : up) - (g < 0.01 ? 4.0 * u_px : 0.0), 1.0); }`,
`#version 300 es
  ${COMMON} ${LIGHT} in vec3 v_normal; in vec3 v_wall; flat in float v_seed; uniform float u_night; uniform float u_snow; out vec4 colour;
  float h(vec2 p) { return fract(sin(dot(p, vec2(12.99, 78.23)) + v_seed * 311.7) * 43758.5); }
  void main() { vec3 n = normalize(v_normal), ink = v_seed < 0.3 ? vec3(0.34, 0.17, 0.12) : v_seed < 0.55 ? vec3(0.55, 0.5, 0.42) : v_seed < 0.8 ? vec3(0.42, 0.42, 0.42) : vec3(0.62, 0.6, 0.55); bool roof = n.z > 0.5; vec3 glow = vec3(0.0);
    if (roof) ink = mix((h(vec2(5.0)) < 0.3 ? vec3(0.36, 0.17, 0.12) : h(vec2(5.0)) < 0.62 ? vec3(0.23, 0.24, 0.27) : vec3(0.42, 0.41, 0.39)) * (0.85 + 0.4 * h(vec2(3.0))), vec3(0.86, 0.9, 0.95), u_snow);
    else { vec2 at = v_wall.xy / vec2(2.7, 3.1), cell = floor(at), in_ = fract(at); vec2 soft = fwidth(at); float shown = 1.0 - smoothstep(0.35, 0.9, max(soft.x, soft.y));
      float pane = smoothstep(0.24 - soft.x, 0.24 + soft.x, in_.x) * smoothstep(0.76 + soft.x, 0.76 - soft.x, in_.x) * smoothstep(0.28 - soft.y, 0.28 + soft.y, in_.y) * smoothstep(0.8 + soft.y, 0.8 - soft.y, in_.y);
      pane = mix(0.26, pane, shown); float on = mix(0.4, step(h(cell), 0.45), shown) * u_night; ink = mix(ink, vec3(0.08, 0.11, 0.15), pane * 0.85); glow = vec3(1.0, 0.7, 0.32) * pane * on; }
    float low = roof ? 1.0 : mix(0.62, 1.0, smoothstep(0.0, 6.0, v_wall.z)); vec3 c = lit(ink, n, low) + glow; colour = inked(c); }`];
const BASES = [BLOCKS[0], SHADES[1]];
// the light of the hour laid over the ground already drawn (only where there is ground: the sky has its own colours), then the haze of the distance
const TINT = [`#version 300 es
  in vec2 a_corner; out float v_up; void main() { v_up = a_corner.y * 0.5 + 0.5; gl_Position = vec4(a_corner, 1.0, 1.0); }`, `#version 300 es
  precision mediump float; in float v_up; uniform vec4 u_ink; out vec4 colour; void main() { float a = smoothstep(0.45, 1.0, v_up) * u_ink.a; colour = u_ink.a < 0.0 ? vec4(u_ink.rgb, 1.0) : vec4(u_ink.rgb * a, a); }`];
// a town at night, from afar: every house adds a little warm light around it
const GLOWS = [`#version 300 es
  ${COMMON} ${INSTANCE} uniform float u_dot; void main() { gl_Position = u_matrix * vec4(a_spot, a_foot.x * u_metre + 3.0 * u_px, 1.0); gl_PointSize = u_dot * grown() * (0.7 + 0.6 * a_foot.z); }`, `#version 300 es
  precision mediump float; uniform float u_alpha; out vec4 colour; void main() { float r = length(gl_PointCoord - 0.5) * 2.0, a = pow(max(1.0 - r, 0.0), 2.0) * u_alpha; colour = vec4(vec3(1.0, 0.66, 0.3) * a, 0.0); }`];
// what falls from a cloud: its row again, with drops spread under it. u_snow: flakes instead
const FALLS = [`#version 300 es
  ${COMMON} ${INSTANCE} in vec4 a_drop; uniform float u_snow; uniform float u_leaf; uniform float u_span; uniform float u_dpr; uniform vec2 u_push; out float v_a;
  void main() { float amount = (u_snow > 0.5 ? a_size.w : a_life.z) * min(1.0, a_size.x * 1.6), keep = step(a_drop.z, clamp(amount, 0.0, 1.0)) * step(0.001, amount), high = u_leaf > 0.0 ? 16.0 : max(a_more.x, 30.0); if (u_leaf > 0.0) keep = step(fract(a_foot.z * 7.0 + a_drop.z * 3.0), u_leaf);
    float t = fract(a_drop.z * 17.0 + a_foot.z + max(u_time, 0.0) * (u_snow > 0.5 ? 0.1 : 0.85) * (0.8 + 0.4 * a_drop.z)), z = high * (1.0 - t) + a_drop.w * (u_snow > 0.5 ? 0.0 : 9.0);
    vec2 p = a_drop.xy * (u_leaf > 0.0 ? 5.0 : u_span * max(a_size.x, 0.7)) + u_push * (z - high) * (u_leaf > 0.0 ? 1.4 : 0.4); if (u_snow > 0.5) p += 3.0 * vec2(sin(t * 20.0 + a_drop.z * 50.0), cos(t * 17.0 + a_drop.x * 9.0));
    v_a = keep * smoothstep(0.0, 0.12, t) * smoothstep(1.0, 0.9, t) * u_show * u_lift; gl_PointSize = (u_leaf > 0.0 ? 1.7 : 2.4) * u_dpr; gl_Position = u_matrix * vec4(a_spot + vec2(p.x, -p.y) * u_px, a_foot.x * u_metre + z * u_px * u_lift, 1.0); }`, `#version 300 es
  precision mediump float; in float v_a; uniform vec4 u_ink; out vec4 colour; void main() { colour = vec4(u_ink.rgb, 1.0) * u_ink.a * v_a; }`];
// fireworks: sparks that leave one point, slow down and fall; the first third of a life is the shell going up
const FIRES = [`#version 300 es
  ${COMMON} in vec4 a_spark; uniform vec4 u_spot; uniform float u_life; uniform float u_dpr; uniform vec3 u_hue; uniform float u_wide; out vec4 v_ink;
  void main() { float high = u_spot.w, tail = float(gl_VertexID % 2), life = u_life - tail * 0.045; vec3 p = vec3(0.0, 0.0, high); float a = 1.0;      // a spark is a line, from where it is to where it was
    if (u_life < 0.3) { float t = clamp(life / 0.3, 0.0, 1.0); p.z = high * (1.0 - (1.0 - t) * (1.0 - t)); a = step(a_spark.w, 0.06); }
    else { float t = clamp((life - 0.3) / 0.7, 0.0, 1.0), out_ = 1.0 - pow(1.0 - t, 3.0); p += a_spark.xyz * u_wide * out_ * (0.7 + 0.4 * a_spark.w); p.z -= u_wide * 0.6 * t * t; t = (u_life - 0.3) / 0.7; a = pow(1.0 - t, 1.2) * (0.75 + 0.25 * sin(t * 60.0 + a_spark.w * 40.0)); }
    v_ink = vec4(mix(u_hue, vec3(1.0, 0.95, 0.8), a_spark.w > 0.75 ? 0.75 : 0.1), a * (1.0 - tail * 0.9)); gl_PointSize = 5.0 * u_dpr; gl_Position = u_matrix * vec4(u_spot.xy + vec2(p.x, -p.y) * u_px, u_spot.z * u_metre + p.z * u_px * u_lift, 1.0); }`, `#version 300 es
  precision mediump float; in vec4 v_ink; uniform float u_alpha; uniform float u_round; out vec4 colour; void main() { float r = length(gl_PointCoord - 0.5) * 2.0, a = (u_round > 0.5 ? smoothstep(0.35, 0.1, r) + 0.4 * pow(max(1.0 - r, 0.0), 2.0) : 1.0) * v_ink.a * u_alpha; colour = vec4(v_ink.rgb * a, a * 0.35); }`];
// the white line an aircraft leaves high up
const TRAILS = [`#version 300 es
  ${COMMON} ${INSTANCE} in vec2 a_corner; uniform float u_long; out vec2 v_at; void main() { float back = a_corner.x * 0.5 + 0.5; vec2 p = turned(vec2(a_corner.y * (0.7 + 2.2 * back), -(4.0 + back * u_long * a_size.w)), a_foot.y);
    v_at = vec2(back, a_corner.y); gl_Position = u_matrix * vec4(a_spot + vec2(p.x, -p.y) * u_px, a_foot.x * u_metre + a_more.x * u_px * u_lift, 1.0); }`, `#version 300 es
  precision mediump float; in vec2 v_at; uniform vec4 u_ink; out vec4 colour; void main() { float a = (1.0 - v_at.x) * smoothstep(1.0, 0.3, abs(v_at.y)) * smoothstep(0.0, 0.03, v_at.x) * u_ink.a; colour = vec4(u_ink.rgb * a, a); }`];
// the sun itself, over the horizon of a map that leans far enough
const SUNS = [`#version 300 es
  in vec2 a_corner; uniform vec4 u_at; uniform vec2 u_size; out vec2 v_at; void main() { v_at = a_corner; gl_Position = vec4(u_at.xy + a_corner * u_size, 1.0, 1.0); }`, `#version 300 es
  precision highp float; in vec2 v_at; uniform vec3 u_ink; uniform float u_alpha; out vec4 colour; void main() { float r = length(v_at), a = smoothstep(0.105, 0.085, r) + 0.55 * pow(max(1.0 - r, 0.0), 3.0); colour = vec4(u_ink * a * u_alpha, a * u_alpha * 0.6); }`];

const css = (c) => `rgb(${c.map((v) => Math.round(255 * Math.min(1, Math.max(0, v)))).join(" ")})`;
const SKIN = [["a_at", 4, 0x1402 /* SHORT */, 8], ["a_normal", 4, 0x1400 /* BYTE */, 4], ["a_skin", 4, 0x1401 /* UNSIGNED_BYTE */, 4]];
const NEVER = 1e9;

/** The ground of the country under the scenery, over which the basemap's water and roads stay: [the land, the water, the layers of woods, meadows and towns]. Muted, and never the green of a state. */
export function greens(dark) {
  const { leaf, much } = season(Date.now() / 1000), turn = (hex, k) => css([1, 3, 5].map((i, n) => (parseInt(hex.slice(i, i + 2), 16) / 255) * (1 - k * much) + Math.min(1, leaf[n] * (dark ? 0.35 : 1.35)) * k * much));
  const [land, water, wood, grass, field, town] = dark ? ["#262c27", "#141d24", "#222d25", "#29322a", "#282d27", "#2b2d2c"] : ["#e8ebd8", "#b9d0dc", "#b3c49c", "#d0dcb4", "#e6e8ca", "#e6e0d5"];
  const kinds = [["wood", "forest"], ["meadow", "grassland", "grass", "park", "garden", "recreation_ground", "golf_course", "village_green", "cemetery", "scrub", "pitch"], ["residential", "urban_area", "industrial", "commercial"]];
  const ink = ["match", ["get", "kind"], kinds[0], turn(wood, 0.45), kinds[1], turn(grass, 0.12), kinds[2], town, field];
  return { land, water, layers: [["woods", "landcover"], ["greens", "landuse"]].map(([id, layer]) => ({ id, type: "fill", source: "base", "source-layer": layer, filter: ["in", ["get", "kind"], ["literal", [...kinds.flat(), "farmland"]]], ...(layer === "landcover" && { maxzoom: 8 }), paint: { "fill-color": ink, "fill-antialias": false } })) };
}

/** What the sky is called, by its WMO code. */
export function skyName(code, tr) {
  return code >= 95 ? tr("Thunderstorm") : code >= 85 || (code >= 71 && code <= 77) ? tr("Snow") : code >= 80 || (code >= 61 && code <= 67) ? tr("Rain") : code >= 51 ? tr("Drizzle") : code >= 45 ? tr("Fog") : code >= 3 ? tr("Overcast") : code >= 2 ? tr("Partly cloudy") : tr("Clear sky");
}

// ---------------------------------------------------------------- the layer
/**
 * The scenery, as a MapLibre layer. opts: ground (the elevations), lift(), rise(), time(), size() as depthLayer(); dark (the theme);
 * tile(z, x, y): the bytes of a basemap tile, null where there is none; nodes: [[lon, lat]] kept clear of trees; outline: the
 * country's rings of [lat, lon]; shown(): whether the map is a landscape now and not a figure; charted(): whether data lie on the ground; sky(): what the server says of the
 * sky (given "?near=50.8,4.4" up close), null when it says nothing; box: the map's container; tr, locale: the words of the page. Its `under` is a second layer, for
 * the ground itself: it goes below the coverage and the links, so that no field, water or snow is ever painted over them.
 */
export function livingLayer({ ground, lift, rise, time, size, dark, tile, nodes, outline, shown, charted, sky, box, tr, locale }) {
  let gl, map, kit, programs = {}, buffers = {}, picture = null, scenery = null, marks = [], matrix = null, dead = false;
  const inside = insideOf(outline), standing = new Map(), sources = new Map(), towns = new Map(), spots = nodes.map(([lon, lat]) => mercator(lon, lat));
  let rows = {}, stale = true, regather = NEVER, show = 0, told = 0, tended = -NEVER, busy = null, queue = [];
  let weather = null, nearby = [], askedFor = "", toldFor = "", planes = [], planesAt = 0, asked = 0, wait = 300, beat = 0, sun = null, light = null, leaves = null, away = [0, 0], cloudy = [], flying = [], lastFrame = 0, puffsOf = null, puffed = 0, crossings = [], flocks = [], ducks = null, wings = [], typed = "", gone = {}, fires = false, broken = false, pace = 0, spare = 0, elapsed = 0, strength = 0;
  const party = feast(Date.now() / 1000), fairs = FAIRS.map(([lon, lat], i) => { const [x, y] = mercator(lon, lat); return { x, y, i }; });
  const started = performance.now(), now = () => (performance.now() - started) / 1000, unix = () => Date.now() / 1000;
  const chip = document.createElement("p");
  chip.className = "atlas-sky";
  const program = (name, source) => { const p = (programs[name] ||= kit.compile(source)); broken ||= !p.linked; return p; };
  const px = () => size() / (512 * 2 ** map.getZoom()), metre = () => 1 / (EARTH * Math.cos(map.getCenter().lat * RAD));
  const buffer = (name, data) => { const b = (buffers[name] ||= gl.createBuffer()); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, data, gl.DYNAMIC_DRAW); return b; };

  // ---- what stands on the ground
  /** The tile the server has over a virtual one. */
  const over = ({ z, x, y }) => { const up = Math.max(0, z - 14); return { z: z - up, x: x >> up, y: y >> up }; };
  /** Such a tile, read once: its mask, and the tile itself where real houses are needed. */
  function source({ z, x, y }) {
    const key = `${z}/${x}/${y}`;
    if (!sources.has(key)) {
      if (sources.size > 48) sources.delete(sources.keys().next().value);
      sources.set(key, tile(z, x, y).then((bytes) => {
        if (!bytes) return null;
        const read = readTile(new Uint8Array(bytes), ["landcover", "landuse", "water", "roads", ...(z >= 13 ? ["buildings"] : [])]);
        return { read, lines: z >= 11 ? lanes(read).map((l) => along(l, z, x, y)) : [], mask: landMask(read, CELLS, z), sketch: z >= 13 ? landMask(read, CELLS, 12) : null };
      }).catch((error) => { sources.delete(key); throw error; }));
    }
    return sources.get(key);
  }
  /** A line of a tile on the map, and how far each of its points is along it. */
  function along({ way, points }, z, x, y) {
    const scale = 2 ** z, at = [], far = [0];
    for (let i = 0; i < points.length; i += 2) at.push((x + points[i]) / scale - ORIGIN[0], (y + points[i + 1]) / scale - ORIGIN[1]);
    for (let i = 2; i < at.length; i += 2) far.push(far.at(-1) + Math.hypot(at[i] - at[i - 2], at[i + 1] - at[i - 1]));
    return { way, at, far, long: far.at(-1), seed: chance(Math.round(points[0] * 4096), Math.round(points[1] * 4096), x + y) };
  }
  /** Everything on one virtual tile: rows by model, and the outlines of the buildings that are no houses. */
  async function furnish(at) {
    const from = over(at), got = await source(from);
    const scale = 2 ** at.z, place = (u, v) => [(at.x + u) / scale, (at.y + v) / scale], out = {}, taken = [];
    const put = (kind, u, v, turn, seed, sx, sy, sz, real = 0) => {
      const [x, y] = place(u, v), lon = lonOf(x), lat = latOf(y);
      if (!inside(lat, lon)) return false;
      (out[kind] ||= []).push({ x: x - ORIGIN[0], y: y - ORIGIN[1], lat, lon, high: heightAt(ground, lat, lon), turn, seed, sx, sy, sz, real });
      return true;
    };
    const within = (x, y, edge) => x > -edge && x < 1 + edge && y > -edge && y < 1 + edge;
    const near = spots.map(([x, y]) => [x * scale - at.x, y * scale - at.y]).filter(([u, v]) => within(u, v, 0.1));
    // landmarks: the rare ones first, and no two on each other
    const gap = at.z >= 13 ? 0 : 0.12, rare = (m) => ["atomium", "lion", "belfry", "lighthouse", "mill", "turbine", "church"].indexOf(m.kind), edge = 1 / scale;
    const here = marks.filter((m) => (at.z >= 11 || m.kind !== "church") && m.x >= at.x * edge && m.x < (at.x + 1) * edge && m.y >= at.y * edge && m.y < (at.y + 1) * edge).sort((a, b) => rare(a) - rare(b) || a.seed - b.seed);
    for (const m of here) {
      const u = m.x * scale - at.x, v = m.y * scale - at.y;
      if (gap && (taken.some(([a, b]) => Math.hypot(a - u, b - v) < gap) || near.some(([a, b]) => Math.hypot(a - u, b - v) < 0.03))) continue;
      taken.push([u, v]);
      const tall = m.tall && m.kind === "turbine" ? Math.min(1.5, Math.max(0.6, m.tall / 100)) : 1;
      put(m.kind, u, v, m.kind === "turbine" ? null : m.kind === "church" ? Math.PI / 2 : 0, m.seed, tall, tall, tall);
    }
    const treat = (n) => party.ground[Math.floor(n * party.ground.length) % party.ground.length];
    if (party && at.z < 11) for (const f of fairs) {
      const u = f.x * scale - at.x, v = f.y * scale - at.y;
      if (within(u, v, 0)) { const spot = [u + 0.045, v + 0.03]; taken.push(spot); put(treat(f.i * 0.37 % 1), ...spot, 0.35, chance(f.i, 21), 1.15, 1.15, 1.15); }
    }
    if (!got) return { out, blocks: null };
    const { lines } = got;
    const under = soil(at, from, got.mask);
    const clearing = [...near.map(([a, b]) => [a, b, at.z < 9 ? 0.012 : 0.032]), ...taken.map(([a, b]) => [a, b, 0.03])];
    const clear = (u, v) => clearing.some(([a, b, r]) => Math.abs(a - u) < r && Math.abs(b - v) < r);
    const middle = latOf((at.y + 0.5) / scale), hill = heightAt(ground, middle, lonOf((at.x + 0.5) / scale));
    const grown = plant(at.z < HOMES && got.sketch || got.mask, { size: CELLS, from, at, dense: 40, clear, fir: 0.12 + 0.6 * ramp(hill, 180, 480) });
    // on a feast, a house in eight leaves its place to what is put on the square, and near the ground a town's trees do
    const dressed = (kind, k) => {
      const n = chance(Math.round(grown.u[k] * 9999), Math.round(grown.v[k] * 9999), at.x + at.y), part = 2 ** (from.z - at.z);
      const here = !party ? 0 : at.z < HOMES ? (kind === "house" || kind === "row" ? 0.13 : 0) : (kind === "oak" || kind === "bush") && got.mask[Math.floor(((at.y + grown.v[k]) * part - from.y) * CELLS) * CELLS + Math.floor(((at.x + grown.u[k]) * part - from.x) * CELLS)] === LAND.TOWN ? 0.45 : 0;
      return n < here ? treat(n / here) : kind;
    };
    for (let k = 0; k < grown.count; k++) put(dressed(KINDS[grown.kind[k]], k), grown.u[k], grown.v[k], grown.turn[k], grown.seed[k], grown.size[k], grown.size[k], grown.size[k]);
    if (at.z < HOMES) return { out, under, lines, blocks: null };
    const real = footprints(got.read, { from, at }), { models } = scenery;
    const kept = (u, v) => !taken.some(([a, b]) => Math.hypot(a - u, b - v) * EARTH * Math.cos(middle * RAD) / scale < 22);
    for (const h of real.houses) {
      const seed = chance(Math.round(h.u * 9999), Math.round(h.v * 9999)), kind = h.long > 17 && !h.attached ? "farm" : h.attached ? "row" : "house", m = models[kind];
      if (!m || !kept(h.u, h.v)) continue;
      // a terraced house shows the street its narrow side
      const [w, d, turn] = kind === "row" ? [h.broad, h.long, h.turn + Math.PI / 2] : [h.long, h.broad, h.turn];
      put(kind, h.u, h.v, turn, seed, w / 2 / m.wide, d / 2 / m.deep, Math.min(1.6, (h.height || (kind === "row" ? 9.5 : 7) + 2.5 * seed) / m.height), 1);
    }
    return { out, under, lines, blocks: walls(real.blocks.filter((b) => kept(b.ring[0], b.ring[1])), place) };
  }
  /** The land of a virtual tile as a picture, a share of each kind by cell and nothing abroad, and the heights under it. */
  function soil(at, from, mask) {
    const part = 2 ** (from.z - at.z), n = Math.max(32, Math.round(CELLS * part)), left = Math.round((at.x * part - from.x) * CELLS), top = Math.round((at.y * part - from.y) * CELLS), scale = 2 ** at.z, land = new Uint8Array(4 * n * n), step = CELLS * part / n;
    const share = { [LAND.WATER]: 0, [LAND.WOOD]: 1, [LAND.GRASS]: 1, [LAND.MEADOW]: 1, [LAND.TOWN]: 2, [LAND.WORKS]: 2, [LAND.BUILDING]: 2, [LAND.FIELD]: 3 };
    for (let j = 0; j < n; j++) for (let i = 0; i < n; i++) {
      const kind = share[mask[(top + Math.floor((j + 0.5) * step)) * CELLS + left + Math.floor((i + 0.5) * step)]];
      if (kind !== undefined && inside(latOf((at.y + (j + 0.5) / n) / scale), lonOf((at.x + (i + 0.5) / n) / scale))) land[4 * (j * n + i) + kind] = 255;
    }
    const highs = new Float32Array((FOLDS + 1) ** 2);
    for (let j = 0, k = 0; j <= FOLDS; j++) for (let i = 0; i <= FOLDS; i++) highs[k++] = heightAt(ground, latOf((at.y + j / FOLDS) / scale), lonOf((at.x + i / FOLDS) / scale));
    return { n, land, highs, place: [at.x / scale - ORIGIN[0], at.y / scale - ORIGIN[1], 1 / scale], corner: [at.x % 64, at.y % 64], fine: ramp(at.z, 8.5, 13.5) };
  }
  /** The larger buildings as triangles: x, y, ground, height, metres along the wall, seed, normal. */
  function walls(blocks, place) {
    const data = [];
    const corners = (ring) => Array.from({ length: ring.length / 2 }, (_, i) => place(ring[2 * i], ring[2 * i + 1]));
    for (const { ring, holes, height } of blocks) {
      const outline = corners(ring), [[x0, y0]] = outline, lat = latOf(y0), lon = lonOf(x0);
      if (!inside(lat, lon)) continue;
      const seed = chance(Math.round(x0 * 4e8), Math.round(y0 * 4e8)), high = height || 5 + 6 * seed, foot = heightAt(ground, lat, lon), wide = EARTH * Math.cos(lat * RAD);
      const spin = outline.reduce((s, [x, y], i) => { const [p, q] = outline[(i + 1) % outline.length]; return s + x * q - p * y; }, 0) > 0 ? 1 : -1;
      const p = ([x, y], h, along, normal) => data.push(x - ORIGIN[0], y - ORIGIN[1], foot, h, along, seed, ...normal);
      for (const at of [outline, ...holes.map(corners)]) for (let i = 0, along = 0; i < at.length; i++) {        // a courtyard turns the other way: its walls face it
        const a = at[i], b = at[(i + 1) % at.length], dx = (b[0] - a[0]) * wide, dy = (b[1] - a[1]) * wide, long = Math.hypot(dx, dy), normal = [spin * dy / long, spin * dx / long, 0];
        if (!(long > 0)) continue;
        p(a, 0, along, normal); p(b, 0, along + long, normal); p(b, high, along + long, normal); p(a, 0, along, normal); p(b, high, along + long, normal); p(a, high, along, normal);
        along += long;
      }
      const roof = pierced(ring, holes), top = corners(roof);
      for (const i of triangulate(roof)) p(top[i], high, 0, [0, 0, 1]);
    }
    return data.length ? new Float32Array(data) : null;
  }
  /** The tiles to furnish: what the camera sees, finer near the eye. */
  function wanted() {
    const zoom = map.getZoom(), { lng, lat } = map.getCenter(), [cx, cy] = mercator(lng, lat);
    return map.coveringTiles({ tileSize: 512, minzoom: 5, maxzoom: 16, terrain: map.terrain }).map(({ canonical: { z, x, y } }) => ({ z, x, y, key: `${z}/${x}/${y}`, far: Math.hypot((x + 0.5) / 2 ** z - cx, (y + 0.5) / 2 ** z - cy) }))
      .filter((t) => t.z >= Math.floor(zoom) - 2).sort((a, b) => a.far - b.far).slice(0, spare ? MOST_TILES / 3 : MOST_TILES);
  }
  function tend() {
    const list = wanted(), keys = new Set(list.map((t) => t.key)), t = now();
    for (const [key, s] of standing) if (!keys.has(key) && s.gone === NEVER) { s.gone = t; stale = true; regather = t + 0.4; }
    for (const at of list) {
      const s = standing.get(at.key);
      if (s && t < s.lost) { if (s.gone !== NEVER) { s.gone = NEVER; s.born = t; stale = true; } }
      else if (busy !== at.key && !queue.some((q) => q.key === at.key)) queue.push(at);
    }
    queue = queue.filter((q) => keys.has(q.key));
    for (const at of queue.slice(0, 12)) source(over(at)).catch(() => {});      // on their way while the first ones are planted
    work();
  }
  /** One tile at a time, between frames. */
  async function work() {
    if (busy || !scenery) return;
    while (queue.length && !dead) {
      const at = queue.shift();
      busy = at.key;
      const { out, under, lines, blocks, lost = NEVER } = await furnish(at).catch((error) => { console.warn("atlas:", error); return { out: {}, blocks: null, lost: now() + 10 }; });
      if (dead) return;
      standing.set(at.key, { lost, out, under, lines, blocks, buffer: null, highs: null, land: null, born: time() < 0 ? -9 : now(), gone: NEVER });
      stale = true;
      map?.triggerRepaint();
      await new Promise((ok) => setTimeout(ok, 0));
    }
    busy = null;
  }
  const drop = (s) => { if (s.buffer) gl.deleteBuffer(s.buffer); if (s.highs) gl.deleteBuffer(s.highs); if (s.land) gl.deleteTexture(s.land); s.buffer = s.highs = s.land = null; };
  /** The rows of every model, over all the tiles, as the graphics chip reads them. */
  function gather() {
    const t = now(), by = {};
    for (const [key, s] of standing) if (s.gone !== NEVER && t > s.gone + 0.4) { drop(s); standing.delete(key); }
    for (const s of standing.values()) for (const [kind, list] of Object.entries(s.out)) for (const p of list) {
      const w = airAt(p.lat, p.lon), wind = w?.wind ?? 15, spin = kind === "turbine" ? (wind < 9 ? 0 : Math.min(2.2, 0.5 + wind / 22)) : kind === "mill" ? (wind < 12 ? 0 : 0.7) : 0;
      (by[kind] ||= []).push(p.x, p.y, p.high, p.turn ?? ((w?.from ?? 225) + 180) * RAD, p.seed, w ? ramp(w.depth, 0.004, 0.04) : 0, p.sx, p.sy, p.sz, p.real, s.born + 0.35 * p.seed, s.gone, spin, 0, 0);
    }
    for (const kind of Object.keys(rows)) if (!by[kind]) rows[kind] = 0;
    for (const [kind, list] of Object.entries(by)) { buffer("rows-" + kind, new Float32Array(list)); rows[kind] = list.length / ROW; }
    stale = false;
  }

  // ---- the sky
  const airAt = (lat, lon) => weatherAt(weather, lat, lon, nearby);
  /** The tenth of a degree the reader looks at: the server is told nothing finer. */
  const tenth = () => { const { lng, lat } = map.getCenter(); return `${lat.toFixed(1)},${lng.toFixed(1)}`; };
  const closer = () => { const { lng, lat } = map.getCenter(); return map.getZoom() >= CLOSE && inside(lat, lng) ? tenth() : ""; };
  async function ask() {
    asked = now(); askedFor = closer();
    const got = await sky(askedFor && `?near=${askedFor}`).catch(() => null);
    if (dead) return;
    const is = got?.near, was = is && nearby.find((p) => p.lat === is.lat && p.lon === is.lon);
    nearby = [...(is ? [{ ...is, k: was ? was.k : time() < 0 ? 1 : 0 }] : []), ...nearby.filter((p) => p !== was && !(got?.weather?.time - p.time > 3600))].slice(0, 9);     // past an hour the country's points know better
    // an answer that did not come leaves what is known until it is too old
    wait = !got ? 300 : !got.weather || !got.aircraft ? 45 : Math.min(300, Math.max(30, got.aircraft.every || 60));
    if (got) { weather = got.weather; stale = true; } else if (weather && unix() - weather.time > 3 * 3600) { weather = null; stale = true; }
    if (!got && unix() - planesAt < 300) return;
    const t = unix(), shownAt = new Map(planes.map((p) => [p.id, whereabouts(p, t)])), next = readPlanes(got?.aircraft?.planes);
    planesAt = got?.aircraft ? got.aircraft.time + t - (got.now ?? t) : t;       // by the clock of the reader, which may be wrong
    // a new report rarely lands where the course led: the aircraft glides from one to the other
    planes = next.map((p) => { const was = shownAt.get(p.id), is = ahead(p, t - planesAt); return { ...p, slip: was && Math.hypot(was.lat - is.lat, was.lon - is.lon) < 0.3 ? [was.lat - is.lat, was.lon - is.lon, was.alt - is.alt] : [0, 0, 0], since: t }; });
    tell(); map?.triggerRepaint();
  }
  function whereabouts(p, t) {
    const is = ahead(p, t - planesAt), k = Math.exp(-(t - p.since) / 2.5);
    return { ...is, lat: is.lat + p.slip[0] * k, lon: is.lon + p.slip[1] * k, alt: is.alt + p.slip[2] * k };
  }
  const lit = (w) => daylight(sun.el, w ? Math.max(w.low, 0.8 * w.mid, 0.35 * w.high) : 0.15);
  /** The sun of this minute, the light it gives and the words that say so. */
  function tell() {
    const { lng, lat } = map.getCenter(), t = unix(), { az, el } = sunAt(t, lat, lng), w = airAt(lat, lng);
    told = now(); toldFor = tenth() + closer(); leaves = season(t); fires = !!feast(t)?.fires;
    sun = { az, el, way: el > 4 ? towards(az, el) : towards(el > -4 ? az : 200, el > -4 ? 4 : 38), true: towards(az, el) };   // under the horizon, a moonlight that nobody has to believe
    light = lit(w);
    if (map.getLayer("shade")) for (const [name, v] of [["direction", Math.round(el > 0 ? az : 335)], ["anchor", el > 0 ? "map" : "viewport"]]) map.setPaintProperty("shade", "hillshade-illumination-" + name, v);
    map.setSky({ "sky-color": css(light.top), "horizon-color": css(light.low), "fog-color": css(light.low), "sky-horizon-blend": 0.7, "horizon-fog-blend": 0.6, "fog-ground-blend": w && w.fog < 4000 ? 0.4 : 0.85, "atmosphere-blend": 0 });
    const clock = new Intl.DateTimeFormat(locale, { timeZone: "Europe/Brussels", hour: "2-digit", minute: "2-digit" }).format(t * 1000);
    chip.textContent = ducks ? tr("Duck migration: quack quack!") : [clock, { Winter: tr("Winter"), Spring: tr("Spring"), Summer: tr("Summer"), Autumn: tr("Autumn") }[leaves.name], party && { nicholas: tr("Saint Nicholas"), christmas: tr("Christmas"), "new-year": tr("New Year"), easter: tr("Easter"), national: tr("National Day"), halloween: tr("Halloween") }[party.name], w && `${town()} ${Math.round(w.temp)} °C`.trim(), w ? skyName(w.code, tr) : el > 0 ? tr("Day") : tr("Night"), planes.length > 0 && (planes.length > 1 ? tr("{n} aircraft").replace("{n}", planes.length) : "1 " + tr("Aircraft").toLowerCase())].filter(Boolean).map((words) => words.replaceAll(" ", "\u00a0")).join(" · ");
    place();
  }
  /** The town nearest to the middle of the map, up close: the weather told is that of there. A city counts from further than a village. */
  function town() {
    if (map.getZoom() < CLOSE) return "";
    const { lng, lat } = map.getCenter(), [x, y] = mercator(lng, lat).map((v) => Math.floor(v * 1024)), key = `${x}/${y}`, word = "name:" + locale.slice(0, 2);
    if (!towns.has(key)) {
      towns.set(key, []);
      tile(10, x, y).then((bytes) => {
        const { places } = bytes ? readTile(new Uint8Array(bytes), ["places"], new Set(["kind_detail", "name", word])) : {};
        towns.set(key, (places?.features || []).map(({ tags, rings: [[u, v]] }) => ({ name: tags[word] || tags.name, lon: lonOf((x + u / places.extent) / 1024), lat: latOf((y + v / places.extent) / 1024), reach: { city: 2.5, town: 1.6, village: 1 }[tags.kind_detail] })).filter((p) => p.name && p.reach));
        told = -NEVER; map?.triggerRepaint();
      }).catch(() => towns.delete(key));
    }
    const far = (p) => Math.hypot((p.lon - lng) * 0.63, p.lat - lat) / p.reach, [first] = towns.get(key).toSorted((p, q) => far(p) - far(q));
    return first && far(first) < 0.06 ? first.name : "";
  }
  /** The words of the sky stand beside the panel that covers the left of the map, stop before the key on its right, and never hide the credits. */
  function place() {
    const map = box.getBoundingClientRect(), covers = innerWidth < 1024 ? [] : [...document.querySelectorAll("[data-atlas-cover]")].map((el) => el.getBoundingClientRect()).filter((c) => c.width > 0 && c.width < map.width / 2 && c.bottom > map.bottom - 120);
    const left = covers.filter((c) => c.left < map.left + 40).map((c) => c.right), right = covers.filter((c) => c.right > map.right - 40).map((c) => c.left);
    chip.style.left = left.length ? `${Math.max(...left) - map.left + 8}px` : "";
    chip.style.maxWidth = right.length ? `${Math.max(120, Math.min(...right) - map.left - chip.offsetLeft - 8)}px` : "";
    const credit = innerWidth < 1024 ? null : box.querySelector(".atlas-credit")?.getBoundingClientRect();
    chip.style.bottom = credit?.width && credit.left < map.left + chip.offsetLeft + chip.offsetWidth ? `${map.bottom - credit.top + 4}px` : "";
  }
  /** The rectangle of the ground in view, in mercator from ORIGIN, not further than what a cloud can be told apart at. */
  function view() {
    const { lng, lat } = map.getCenter(), [x, y] = mercator(lng, lat), reach = (0.75 * Math.max(gl.canvas.clientWidth, gl.canvas.clientHeight) * (1 + map.getPitch() / 60)) / (512 * 2 ** map.getZoom());
    return [x - reach - ORIGIN[0], y - reach - ORIGIN[1], x + reach - ORIGIN[0], y + reach - ORIGIN[1]];
  }
  const near = (x, y) => { const lat = latOf(y + ORIGIN[1]), lon = lonOf(x + ORIGIN[0]); return inside(lat, lon) ? airAt(lat, lon) : null; };
  function overcast(passed) {
    const zoom = map.getZoom(), level = Math.floor(zoom);
    // each zoom has its own clouds: those of the one before melt first
    if (puffsOf === null || !passed) { puffsOf = level; puffed = 1; }
    else if (puffsOf !== level) { puffed -= 5 * passed; if (puffed <= 0) { puffsOf = level; puffed = 0; } } else puffed = Math.min(1, puffed + 2.5 * passed);
    const cell = (puffsOf < 8 ? 58 : 104) / (512 * 2 ** puffsOf) * Math.max(0.6, size()), [east, north] = drift(weather), pace = 0.055 / (512 * 2 ** zoom);     // pixels a second for each km/h
    away[0] += east * pace * passed; away[1] -= north * pace * passed;
    const m = rise() * metre() / px(), out = { cloud1: [], cloud2: [], cloud3: [] };
    cloudy = weather ? clouds(view(), cell, away, near) : [];
    for (const c of cloudy) {
      const wet = c.rain + c.snow > 0.05, lat = latOf(c.y + ORIGIN[1]), lon = lonOf(c.x + ORIGIN[0]), s = Math.max(0.01, puffed) * c.size * 2 ** (0.6 * (zoom - puffsOf));
      out[`cloud${c.kind + 1}`].push(c.x, c.y, heightAt(ground, lat, lon), 6.28 * c.seed, c.seed, 0, s, s, s * (wet ? 1.25 : 1), c.snow > 0.02 ? 0.25 + c.snow : 0, -9, NEVER, c.rain > 0.03 ? 0.2 + 0.35 * c.rain : 0, aloft(1200 + 700 * c.seed, m, 170), wet || c.storm ? 1 : 0.15 * c.seed);
    }
    for (const [kind, list] of Object.entries(out)) { rows[kind] = list.length / ROW; if (list.length) buffer("rows-" + kind, new Float32Array(list)); }
  }
  function traffic() {
    const t = unix(), m = rise() * metre() / px(), out = { airliner: [], prop: [], heli: [] };
    flying = planes.map((p) => whereabouts(p, t));
    for (const p of flying) {
      const [x, y] = mercator(p.lon, p.lat), kind = ["airliner", "prop", "heli"][p.kind] || "airliner";
      out[kind].push(x - ORIGIN[0], y - ORIGIN[1], 0, p.track * RAD, parseInt(p.id.slice(0, 4), 16) / 65536 || 0, 0, 1, 1, 1, p.alt > 7500 && p.kind === 0 ? 1 : 0, -9, NEVER, p.kind ? 14 : 0, (p.up = 6 + aloft(p.alt, m)), 0);
    }
    for (const [kind, list] of Object.entries(out)) { rows[kind] = list.length / ROW; if (list.length) buffer("rows-" + kind, new Float32Array(list)); }
  }
  const fill = (out, kinds) => { for (const kind of kinds) { rows[kind] = (scenery.models[kind] && out[kind]?.length || 0) / ROW; if (rows[kind]) buffer("rows-" + kind, new Float32Array(out[kind])); } };
  /** Trains, cars, boats and bicycles, each on its line: out of nothing at one end, into nothing at the other. */
  function move(passed) {
    const zoom = map.getZoom(), one = 1 / (512 * 2 ** zoom), step = 1 / (512 * 2 ** Math.floor(zoom)), out = {}, seen = new Set();
    for (const way of Object.keys(MOVERS)) gone[way] = (gone[way] || 0) + Math.max(MOVERS[way].pace * one, MOVERS[way].true * metre()) * passed;
    for (const s of standing.values()) if (s.lines && s.gone === NEVER && !seen.has(s.lines)) {
      seen.add(s.lines);
      for (const line of s.lines) {
        const m = MOVERS[line.way], n = zoom < m.from ? 0 : Math.floor(line.long / (m.gap * step) + line.seed);
        for (let i = 0; i < n; i++) {
          const luck = chance(i, Math.round(line.seed * 1e6)), kind = m.kinds[Math.floor(luck * m.kinds.length)], model = scenery.models[kind];
          if (!model) continue;
          const span = Math.max(m.long * Math.max(0.6, size()) * one, 2 * model.deep * TRUE * metre()), unit = span / 2 / model.deep, broad = m.cars ? 1.7 - 0.7 * ramp(zoom, 14, 15.5) : 1, back = line.way !== "motorway" && line.way !== "rail" && chance(i, 3, Math.round(line.seed * 1e6)) < 0.5;
          const lead = ((i + 0.6 * luck) / n * line.long + gone[line.way] * (0.85 + 0.3 * luck)) % line.long, aside = { road: 0.62, bike: 0.9, boat: 0.55 }[line.way] * model.wide * 2 * unit || 0;
          for (let car = 0; car < (m.cars || 1); car++) {
            const far = lead - car * span, here = back ? line.long - far : far;
            if (far < 0) continue;
            const [ax, ay] = spot(line, here - span * 0.4), [bx, by] = spot(line, here + span * 0.4), sign = back ? -1 : 1, dx = (bx - ax) * sign, dy = (by - ay) * sign, d = Math.hypot(dx, dy) || 1;
            const x = (ax + bx) / 2 - dy / d * aside, y = (ay + by) / 2 + dx / d * aside, fade = ramp(Math.min(far, line.long - far), 0, span * 1.2);
            const last = m.cars && car === m.cars - 1, name = m.cars && car && !last ? "coach" : kind;
            if (fade > 0.02 && scenery.models[name]) (out[name] ||= []).push(x, y, heightAt(ground, latOf(y + ORIGIN[1]), lonOf(x + ORIGIN[0])), Math.atan2(dx, -dy) + (last ? Math.PI : 0), m.cars ? line.seed : luck, 0, unit * fade * broad, unit * fade, unit * fade * broad, 1, -9, NEVER, 0, 0, 0);
          }
        }
      }
    }
    fill(out, ["train", "coach", "car", "truck", "barge", "cyclist"]);
  }
  /** The point at `far` along a line. */
  function spot({ at, far }, d) {
    let low = 0, high = far.length - 1;
    while (high - low > 1) { const k = (low + high) >> 1; if (far[k] <= d) low = k; else high = k; }
    const t = Math.min(1, Math.max(0, (d - far[low]) / (far[high] - far[low] || 1)));
    return [at[2 * low] + t * (at[2 * high] - at[2 * low]), at[2 * low + 1] + t * (at[2 * high + 1] - at[2 * low + 1])];
  }
  /** A flock on its straight line over the view: a wedge with its head at the front, or birds each on their own. */
  function flock(out, f, t, one) {
    const s = Math.sin(f.way * RAD), c = -Math.cos(f.way * RAD);
    for (let k = 0; k < f.many; k++) {
      const row = Math.ceil(k / 2), side = k % 2 ? 1 : -1, sway = 3 * Math.sin(t * 0.5 + k * 2.1);
      const behind = f.wedge ? row * 12 + sway * 0.4 : 70 * (chance(k, f.n, 36) - 0.5) + 2 * sway, off = f.wedge ? side * row * 10 : 60 * (chance(k, f.n, 37) - 0.5) + 3 * sway;
      const far = f.at * f.long - behind * f.big * one, x = f.x + s * far - c * off * f.big * one, y = f.y + c * far + s * off * f.big * one, up = 52 + 10 * chance(k, f.n, 39) + (f.wedge ? 0 : 2 * sway) + (14 * f.n) % 30;
      (out[f.kind] ||= []).push(x, y, 0, f.way * RAD + (f.wedge ? 0 : 0.12 * Math.sin(t * 0.7 + k)), chance(k, f.n, 38), 0, f.big, f.big, f.big, 0, -9, f.at < 0 ? -9 : NEVER, 0, up, 0);
      wings.push([x, y, up]);
    }
  }
  /** Birds by day, geese and ducks in a wedge when the season sends them north or south; balloons when the air is dry and calm. */
  function soar(passed) {
    const zoom = map.getZoom(), t = Math.max(0, time()), out = {}, one = px(), { lng, lat } = map.getCenter(), w = airAt(lat, lng), [cx, cy] = mercator(lng, lat), x = cx - ORIGIN[0], y = cy - ORIGIN[1];
    const day = light.night < 0.5 && !(w?.rain > 1), wide = 0.6 * gl.canvas.clientWidth * one, tall = gl.canvas.clientHeight * one, month = new Date(unix() * 1000).getMonth();
    const south = month > 7 && month < 11, leaving = south || (month > 1 && month < 5), from = (way, across) => { const s = Math.sin(way * RAD), c = -Math.cos(way * RAD); return { way, x: x - s * wide - c * across, y: y - c * wide + s * across, long: 2 * wide }; };
    wings = [];
    flocks = !day ? [] : [0, 1, 2].map((i) => {
      let f = flocks[i];
      if (!f || f.at > 1.2 || Math.abs(f.zoom - zoom) > 0.8) {
        const n = (f?.n ?? i * 7) + 1, wedge = leaving && i < 2;
        f = { ...from(wedge ? (south ? 215 : 35) + 20 * chance(n, 31) : 360 * chance(n, 32), (chance(n, 33) - 0.5) * 0.9 * tall), n, zoom, wedge, kind: wedge ? ["goose", "duck"][i] : i === 1 ? "duck" : "gull", at: f ? -0.1 : 0.2 + 0.25 * i, pace: 1 / (38 + 16 * chance(n, 34)), many: 6 + Math.floor(6 * chance(n, 35)), big: 1 };
      }
      f.at += f.pace * passed;
      flock(out, f, t, one);
      return f;
    });
    // for a friend: whoever touches a bird, or writes "canard" over the map, sees them all leave
    if (ducks) {
      for (const f of ducks) { f.at += f.pace * passed; flock(out, f, t, one); }
      if (!passed || ducks.every((f) => f.at > 1.3)) { ducks = null; tell(); }
    }
    if (day && zoom < 13.5 && leaves.bare < 0.3) {
      const calm = (x, y) => { const w = near(x, y); return w && w.wind < 20 && w.rain + w.snow < 0.02 && w.low < 0.8 ? { low: 0.42, mid: 0, high: 0, rain: 0, snow: 0 } : null; };
      for (const b of clouds(view(), 330 / (512 * 2 ** puffsOf), away, calm, 8)) (out.balloon ||= []).push(b.x, b.y, heightAt(ground, latOf(b.y + ORIGIN[1]), lonOf(b.x + ORIGIN[0])), 6.28 * b.seed, b.seed, 0, puffed, puffed, puffed, 0, -9, NEVER, 0, 34 + 26 * b.seed + 3 * Math.sin(t * 0.4 + 9 * b.seed), 0);
    }
    fill(out, [...BIRDS, "balloon"]);
  }
  function migrate() {
    if (ducks || !scenery || !matrix || time() < 0) return;
    const { lng, lat } = map.getCenter(), [cx, cy] = mercator(lng, lat), one = px(), wide = 0.75 * gl.canvas.clientWidth * one, tall = gl.canvas.clientHeight * one, month = new Date(unix() * 1000).getMonth(), way = month > 1 && month < 7 ? 40 : 250, s = Math.sin(way * RAD), c = -Math.cos(way * RAD);
    ducks = [0, -0.34, 0.3, -0.12, 0.12].map((aside, i) => ({ way, x: cx - ORIGIN[0] - s * wide - c * aside * tall, y: cy - ORIGIN[1] - c * wide + s * aside * tall, long: 2 * wide, n: 50 + i, wedge: true, kind: "duck", at: [0.12, 0, -0.04, -0.3, -0.36][i], pace: 1 / 17, many: [23, 15, 17, 11, 13][i], big: 2.4 }));
    tell(); map.triggerRepaint();
  }
  const touched = ({ point }) => { if (wings.some(([x, y, up]) => { const [a, b, , w] = clip(x, y, up * px() * lift()); return w > 0 && Math.hypot((a / w + 1) * gl.canvas.clientWidth / 2 - point.x, (1 - b / w) * gl.canvas.clientHeight / 2 - point.y) < 16; })) migrate(); };
  const written = ({ key, target }) => { if (key.length > 1 || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName) || target.isContentEditable) return; typed = (typed + key.toLowerCase()).slice(-6); if (/(canard|eend|duck)$/.test(typed)) migrate(); };
  /** What crosses the sky on a feast: a straight line over the view, then another from where the reader looks by then. */
  function cross(passed) {
    const zoom = map.getZoom(), out = {}, still = !passed;
    crossings = (party?.air || []).filter((kind) => scenery.models[kind]).map((kind, i) => {
      let c = crossings[i];
      if (!c || c.at > 1 || Math.abs(c.zoom - zoom) > 0.8) {
        const n = (c?.n ?? i * 5) + 1, way = (chance(n, 1) < 0.5 ? 90 : 270) + 50 * (chance(n, 2) - 0.5), wide = 0.62 * gl.canvas.clientWidth * px(), { lng, lat } = map.getCenter(), [x, y] = mercator(lng, lat), aside = (chance(n, 3) - 0.35) * 0.4 * gl.canvas.clientHeight * px();
        c = { n, zoom, way, x: x - ORIGIN[0] - Math.sin(way * RAD) * wide, y: y - ORIGIN[1] + Math.cos(way * RAD) * wide - aside, wide: 2 * wide, at: still ? 0.55 : c ? -0.25 : 0.1 + 0.3 * i, pace: 1 / (26 + 10 * chance(n, 4)) };
      }
      c.at += c.pace * passed;
      const s = Math.max(0, c.at), t = Math.max(0, time());
      (out[kind] ||= []).push(c.x + Math.sin(c.way * RAD) * c.wide * s, c.y - Math.cos(c.way * RAD) * c.wide * s, 0, c.way * RAD + 0.12 * Math.sin(t * 0.7 + i), chance(c.n, 5), 0, 1, 1, 1, 0, -9, c.at < 0 ? -9 : NEVER, 0, 74 + 9 * Math.sin(t * 1.3 + 2 * i), 0);
      return c;
    });
    fill(out, Object.keys(CROSS));
  }
  /** Fireworks over the towns, or over the villages in view once the reader is among them. */
  function fire(k) {
    const zoom = map.getZoom(), p = program("fires", FIRES), cell = 230 / (512 * 2 ** Math.floor(zoom)), [west, north, east, south] = view(), spots = [];
    if (zoom < 9) for (const f of fairs) spots.push([f.x - ORIGIN[0], f.y - ORIGIN[1], f.i]);
    else for (const [i, j] of outward(Math.floor(west / cell), Math.floor(north / cell), Math.floor(east / cell), Math.floor(south / cell))) { if (spots.length >= 30) break; const x = (i + chance(i, j)) * cell, y = (j + chance(i, j, 1)) * cell; if (inside(latOf(y + ORIGIN[1]), lonOf(x + ORIGIN[0]))) spots.push([x, y, 7 * i + 13 * j]); }
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    for (const [x, y, n] of spots) {
      const beat = time() * (0.24 + 0.1 * chance(n, 1)) + 9 * chance(n, 2), turn = Math.floor(beat), hue = [[1, 0.35, 0.25], [1, 0.75, 0.25], [0.4, 0.9, 0.5], [0.45, 0.65, 1], [0.95, 0.5, 0.95]][Math.floor(5 * chance(n, turn, 3))];
      if (chance(n, turn, 4) < 0.25) continue;
      use(p, { u_spot: [x + (chance(n, turn, 5) - 0.5) * 40 * px(), y + (chance(n, turn, 6) - 0.5) * 24 * px(), heightAt(ground, latOf(y + ORIGIN[1]), lonOf(x + ORIGIN[0])), 90 + 60 * chance(n, turn, 7)], u_life: beat - turn, u_hue: hue, u_wide: 34 + 34 * chance(n, turn, 8), u_alpha: k, u_round: 0 });
      kit.bind(p, buffers.sparks, [["a_spark", 4]], 0); gl.drawArrays(gl.LINES, 0, 2 * SPARKS); gl.uniform1f(p.uniforms.u_round, 1); gl.drawArrays(gl.POINTS, 0, 2 * SPARKS); kit.release(p);
    }
  }
  /** Pixels of an aircraft: a sign from afar, larger as the reader comes down. */
  const span = () => 13 + 5 * Math.min(6, Math.max(0, map.getZoom() - 7));

  // ---- the drawing
  function use(p, extra = {}) {
    gl.useProgram(p.program);
    const { uniforms: u } = p, lean = map.getPitch() * RAD, way = map.getBearing() * RAD, still = time() < 0;
    gl.uniformMatrix4fv(u.u_matrix, false, matrix);
    const w = light.night, all = { u_px: px(), u_metre: rise() * metre(), u_lift: lift(), u_now: now(), u_time: still ? -1 : time(), u_eye: [-Math.sin(lean) * Math.sin(way), -Math.sin(lean) * Math.cos(way), Math.cos(lean)],
      u_sun: sun.way, u_key: light.sun, u_above: light.above, u_dim: dark ? 0.78 - 0.33 * light.night : 1, u_night: w, u_show: show, u_true: [metre(), metre() * TRUE], u_season: [...leaves.leaf, leaves.much], u_bare: leaves.bare, u_bloom: leaves.bloom, ...Object.fromEntries(leaves.crops.map((c, i) => ["u_crop" + i, c])), u_dpr: gl.canvas.width / gl.canvas.clientWidth, ...extra };
    for (const [name, v] of Object.entries(all)) {
      const at = u[name];
      if (at === undefined) continue;
      if (typeof v === "number") gl.uniform1f(at, v); else gl[`uniform${v.length}f`](at, ...v);
    }
  }
  /** The scale of a model, in mercator units a metre: its size as a sign, or its true size once that is larger. */
  const unit = (kind) => Math.max((TALL[kind] || 10) * 2 ** (0.5 * (map.getZoom() % 1) - 0.2) / scenery.models[kind].height * px(), TRUE * metre());
  function draw(p, kind, units, extra) {
    const m = scenery.models[kind], n = rows[kind];
    if (!m || !n) return;
    use(p, { u_unit: units, u_half: m.half, u_tall: m.height, u_hub: m.hub, u_wind: 0.012 * Math.min(3, (airAt(map.getCenter().lat, map.getCenter().lng)?.gust ?? 20) / 18), ...extra });
    if (p.uniforms.u_axis) gl.uniform1i(p.uniforms.u_axis, m.axis);
    if (m.joints) gl.uniform4fv(p.uniforms["u_joints[0]"], m.joints);
    kit.bind(p, buffers.vertices, SKIN, 0, m.vertex); kit.bind(p, buffers["rows-" + kind], FIELDS, 1);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, buffers.order);
    gl.drawElementsInstanced(gl.TRIANGLES, m.count, gl.UNSIGNED_SHORT, m.index, n);
    kit.release(p);
  }
  function earth(k) {
    const p = program("soil", SOIL), { lng, lat } = map.getCenter(), w = airAt(lat, lng), t = now();
    for (const s of standing.values()) {
      const u = s.under, a = k * ramp(t - s.born, 0, 0.6) * (1 - ramp(t - s.gone, 0, 0.35));
      if (!u || a <= 0) continue;
      if (!s.highs) {
        gl.bindBuffer(gl.ARRAY_BUFFER, s.highs = gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, u.highs, gl.STATIC_DRAW);
        gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, s.land = gl.createTexture());
        gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false); gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, u.n, u.n, 0, gl.RGBA, gl.UNSIGNED_BYTE, u.land); gl.generateMipmap(gl.TEXTURE_2D);
        for (const [key, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, v);
      }
      use(p, { u_place: u.place, u_corner: u.corner, u_fine: u.fine, u_alpha: a, u_dark: dark ? 1 : 0, u_low: light.low, u_ground: light.ground, u_snow: ramp(w?.depth ?? 0, 0.004, 0.04), u_wet: ramp(w?.rain ?? 0, 0.05, 0.6), u_lamp0: [...(party?.lamps?.[0] || [0, 0, 0]), party?.lamps ? 1 : 0], u_lamp1: party?.lamps?.[1] || [0, 0, 0] });
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, s.land); gl.uniform1i(p.uniforms.u_land, 0);
      kit.bind(p, buffers.cells, [["a_cell", 2]], 0); kit.bind(p, s.highs, [["a_high", 1]], 0);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, buffers.folds);
      gl.drawElements(gl.TRIANGLES, 6 * FOLDS * FOLDS, gl.UNSIGNED_SHORT, 0);
      kit.release(p);
    }
  }
  /** The larger buildings, or their shadows. */
  function build(p, extra) {
    const { lng, lat } = map.getCenter(), snow = ramp(airAt(lat, lng)?.depth ?? 0, 0.004, 0.04);
    for (const s of standing.values()) {
      if (!s.blocks) continue;
      if (!s.buffer) { s.buffer = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, s.buffer); gl.bufferData(gl.ARRAY_BUFFER, s.blocks, gl.STATIC_DRAW); }
      use(p, { u_life: [s.born, s.gone], u_snow: snow, ...extra });
      kit.bind(p, s.buffer, [["a_spot", 2], ["a_wall", 4], ["a_face", 3]], 0);
      gl.drawArrays(gl.TRIANGLES, 0, s.blocks.length / 9);
      kit.release(p);
    }
  }
  /** Something drawn in a picture of its own, half as fine as the map, then laid over it: ink, or its own colours at -alpha. */
  function apart(paint, reach, ink) {
    const wide = gl.canvas.width >> 1, high = gl.canvas.height >> 1, back = gl.getParameter(gl.FRAMEBUFFER_BINDING), view = gl.getParameter(gl.VIEWPORT);
    if (!picture) picture = { frame: gl.createFramebuffer(), ink: gl.createTexture(), depth: gl.createRenderbuffer() };
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, picture.ink); gl.bindFramebuffer(gl.FRAMEBUFFER, picture.frame);
    if (picture.wide !== wide || picture.high !== high) {
      Object.assign(picture, { wide, high });
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, wide, high, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
      gl.bindRenderbuffer(gl.RENDERBUFFER, picture.depth); gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT16, wide, high);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, picture.ink, 0); gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, picture.depth);
    }
    gl.viewport(0, 0, wide, high); gl.depthMask(true); gl.clearColor(0, 0, 0, 0); gl.clearDepth(1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    paint();
    gl.bindFramebuffer(gl.FRAMEBUFFER, back); gl.viewport(...view);
    gl.disable(gl.DEPTH_TEST); gl.depthMask(false); gl.disable(gl.CULL_FACE); gl.enable(gl.BLEND); gl.blendEquation(gl.FUNC_ADD); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    const p = program("picture", PICTURE), dots = gl.canvas.width / gl.canvas.clientWidth;
    gl.useProgram(p.program); gl.bindTexture(gl.TEXTURE_2D, picture.ink); gl.uniform1i(p.uniforms.u_picture, 0); gl.uniform2f(p.uniforms.u_reach, reach * dots / gl.canvas.width, reach * dots / gl.canvas.height); gl.uniform4f(p.uniforms.u_ink, ...ink);
    kit.bind(p, buffers.corners, [["a_corner", 2]], 0); gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4); kit.release(p);
    gl.enable(gl.DEPTH_TEST);
  }
  function trail(p, kind, units, extra) {
    if (!rows[kind]) return;
    use(p, { u_unit: units, u_true: units, ...extra });
    kit.bind(p, buffers.corners, [["a_corner", 2]], 0); kit.bind(p, buffers["rows-" + kind], FIELDS, 1);
    gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, rows[kind]);
    kit.release(p);
  }
  function screen(ink) {
    const p = program("tint", TINT);
    gl.useProgram(p.program); gl.uniform4f(p.uniforms.u_ink, ...ink);
    kit.bind(p, buffers.corners, [["a_corner", 2]], 0); gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4); kit.release(p);
  }
  const clip = (x, y, z, w = 1) => [0, 1, 2, 3].map((i) => matrix[i] * x + matrix[4 + i] * y + matrix[8 + i] * z + matrix[12 + i] * w);

  /** What a frame needs before anything is drawn; how much of the scenery shows, 0 when nothing does. */
  function begin(args) {
    const t = now(), passed = Math.min(0.1, t - lastFrame), still = time() < 0;
    lastFrame = t;
    const goal = shown() ? 1 : 0;
    chip.hidden = !goal || broken;                        // the hour and the weather are those of now: a replayed week has others
    show = still ? goal : show + Math.sign(goal - show) * Math.min(Math.abs(goal - show), passed * 2.5);
    if (show !== goal) map.triggerRepaint();
    if (lift() <= 0 || show <= 0 || broken) return 0;     // a graphics chip that refuses one of the programs gets the bare map
    // a machine that cannot follow gets less to draw: first no shadows and fewer tiles, then no clouds either
    if (!still && spare < 2 && passed < 0.1) { pace += (passed - pace) * 0.02; if (pace > 0.045) { spare++; pace = 0; } }
    for (const p of nearby) if (p.k < 1) { p.k = still ? 1 : Math.min(1, p.k + passed / 2); if (p.k === 1) { told = -NEVER; stale = true; } }      // the sky of a place comes in without a jump
    const { lng, lat } = map.getCenter(), near = closer(), strange = near && near !== askedFor, moved = toldFor !== tenth() + near;
    if (t - told > 30 || !light || (moved && t - told > 0.5)) tell(); else light = lit(airAt(lat, lng));
    if (!document.hidden && (t - asked > wait || (strange && t - asked > 2 && t - told > 1))) ask();        // a second in the same place: not for those merely passed over
    if (still && (moved || strange)) map.triggerRepaint();        // a still map has no other frame to come
    if (scenery && t - tended > 0.25) { tended = t; tend(); }
    if (t > regather) { regather = NEVER; stale = true; }
    if (stale) gather();
    if ([...standing.values()].some((s) => t - s.born < 1 || s.gone !== NEVER)) map.triggerRepaint();
    matrix = Array.from(args.defaultProjectionData?.mainMatrix || args.modelViewProjectionMatrix);
    for (let i = 0; i < 4; i++) matrix[12 + i] += matrix[i] * ORIGIN[0] + matrix[4 + i] * ORIGIN[1];
    elapsed = still ? 0 : passed;
    return show * lift();
  }
  function ready() {
    gl.enable(gl.DEPTH_TEST); gl.enable(gl.BLEND); gl.disable(gl.CULL_FACE); gl.disable(gl.STENCIL_TEST); gl.depthMask(false); gl.colorMask(true, true, true, true);
    gl.depthFunc(gl.LEQUAL); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  }
  function frame() {
    const t = now(), still = time() < 0, passed = elapsed, k = strength, zoom = map.getZoom(), figures = charted();
    ready();
    // the hour over the ground: half of it where colours carry a value
    gl.depthFunc(gl.GREATER); gl.blendFunc(gl.DST_COLOR, gl.ZERO);
    screen([...light.ground.map((v) => 1 + (v - 1) * k * (dark ? 0.45 : figures ? 0.42 : 1)), -1]);
    gl.depthFunc(gl.LEQUAL); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    if (sun.el > -3) {
      const [e, n, up] = sun.true, [x, y, , w] = clip(e, -n, up, 0), p = program("sun", SUNS), wide = 260 * size();
      if (w > 0) {
        gl.useProgram(p.program);
        gl.uniform4f(p.uniforms.u_at, x / w, y / w, 0, 0); gl.uniform2f(p.uniforms.u_size, 2 * wide / gl.canvas.clientWidth, 2 * wide / gl.canvas.clientHeight); gl.uniform3f(p.uniforms.u_ink, 1, 0.8 + 0.15 * ramp(sun.el, 0, 20), 0.45 + 0.4 * ramp(sun.el, 0, 25)); gl.uniform1f(p.uniforms.u_alpha, k * (0.35 + 0.65 * light.cast));
        kit.bind(p, buffers.corners, [["a_corner", 2]], 0); gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4); kit.release(p);
      }
    }
    if (!scenery) return;
    overcast(passed); traffic(); cross(passed); move(passed); soar(passed);
    const kinds = Object.keys(TALL).filter((kind) => rows[kind] && scenery.models[kind]), puffs = ["cloud1", "cloud2", "cloud3"], both = (u) => [u, u], props = program("props", PROPS);
    const cloud = both((zoom < 8 ? 27 : 46) * size() / Math.max(0.6, size()) * px()), craft = (kind) => both(span() * [1, 0.62, 0.62][["airliner", "prop", "heli"].indexOf(kind)] / 2 / Math.max(scenery.models[kind].wide, scenery.models[kind].deep) * px()), crafts = ["airliner", "prop", "heli"].filter((kind) => scenery.models[kind]);
    // under a covered sky a shadow only gathers at the foot; under a low sun it runs, but not for ever
    const lean = towards(sun.az, Math.max(34, sun.el)), clear = Math.min(1, light.cast * 1.6), cast = [lean[0] * clear, lean[1] * clear, lean[2]], shades = program("shades", SHADES);
    if (!spare) apart(() => {
      gl.disable(gl.DEPTH_TEST); gl.enable(gl.BLEND); gl.blendEquation(gl.MAX);
      for (const kind of puffs) draw(shades, kind, cloud, { u_true: cloud, u_flat: 1, u_cast: cast.map((v, i) => (i < 2 ? v * 0.8 : v)), u_round: 1, u_alpha: 0.4 * (1 - ramp(zoom, 11, 12.6)) });
      for (const kind of kinds) draw(shades, kind, both(unit(kind)), { u_flat: 1, u_cast: cast, u_round: 0, u_alpha: 1 });
      for (const kind of RUNNING) draw(shades, kind, [1, 1], { u_true: [1, 1], u_flat: 1, u_cast: cast, u_round: 0, u_alpha: 1 });
      build(program("bases", BASES), { u_flat: 1, u_cast: cast, u_round: 0, u_alpha: 1 });
    }, 1.3, [0.05, 0.08, 0.16, k * (0.16 + 0.2 * light.cast) * (0.6 + 0.4 * ramp(zoom, 8, 11))]);
    // buildings, everything that stands and what runs among it
    gl.depthMask(true); gl.enable(gl.CULL_FACE); gl.cullFace(gl.BACK); gl.frontFace(gl.CCW);
    for (const kind of kinds) draw(props, kind, both(unit(kind)));
    for (const kind of RUNNING) draw(props, kind, [1, 1], { u_true: [1, 1] });
    gl.disable(gl.CULL_FACE);
    build(program("blocks", BLOCKS), { u_flat: 0 });
    gl.depthMask(false);
    gl.depthFunc(gl.ALWAYS); screen([...light.low, k * (dark ? 0.12 : 0.34)]); gl.depthFunc(gl.LEQUAL);
    if (light.night > 0) {
      const p = program("glows", GLOWS);
      gl.blendFunc(gl.ONE, gl.ONE);
      for (const kind of ["house", "row", "farm", "tower", "church"]) if (rows[kind]) {
        use(p, { u_unit: both(0), u_dot: 34 * size() * gl.canvas.width / gl.canvas.clientWidth, u_alpha: k * light.night * 0.2 * (1 - 0.8 * ramp(zoom, 13, 15)) });
        kit.bind(p, buffers["rows-" + kind], FIELDS, 0); gl.drawArrays(gl.POINTS, 0, rows[kind]); kit.release(p);
      }
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    }
    // the air: what falls, the clouds until the reader comes down under them, the aircraft
    const [east, north] = drift(weather), falls = program("falls", FALLS);
    for (const [snow, any] of [[0, cloudy.some((c) => c.rain > 0.03)], [1, cloudy.some((c) => c.snow > 0.02)]]) if (any) for (const kind of puffs) if (rows[kind]) {
      use(falls, { u_unit: cloud, u_true: cloud, u_snow: snow, u_span: 62, u_push: [east / 40, north / 40], u_ink: snow ? [1, 1, 1, dark ? 0.8 : 0.95] : dark || light.night > 0.5 ? [0.62, 0.74, 0.92, 0.55] : [0.24, 0.38, 0.56, 0.6] });
      kit.bind(falls, buffers.drops, [["a_drop", 4]], 0); kit.bind(falls, buffers["rows-" + kind], FIELDS, 1);
      gl.drawArraysInstanced(snow ? gl.POINTS : gl.LINES, 0, 80, rows[kind]); kit.release(falls);
    }
    if (leaves.fall > 0.02 && !still && zoom > 9) for (const kind of ["oak", "poplar"]) if (rows[kind]) {
      use(falls, { u_unit: both(0), u_leaf: 0.5 * leaves.fall, u_snow: 1, u_push: [east / 20, north / 20], u_ink: [...(leaves.bloom > 0.1 ? [0.96, 0.8, 0.86] : leaves.leaf.map((v, i) => v * [1.1, 0.95, 0.8][i])), 0.9 * (1 - 0.5 * light.night)] });
      kit.bind(falls, buffers.drops, [["a_drop", 4]], 0); kit.bind(falls, buffers["rows-" + kind], FIELDS, 1);
      gl.drawArraysInstanced(gl.POINTS, 0, 6, rows[kind]); kit.release(falls);
    }
    const veil = k * (1 - ramp(zoom, 11, 12.6));
    if (veil > 0 && cloudy.length && spare < 2) apart(() => {
      const flash = still || !cloudy.some((c) => c.storm) ? 0 : ramp(chance(Math.floor(t * 9), 3), 0.94, 1), p = program("clouds", CLOUDS);
      gl.enable(gl.DEPTH_TEST); gl.enable(gl.CULL_FACE); gl.disable(gl.BLEND);
      for (const kind of puffs) draw(p, kind, cloud, { u_true: cloud, u_flash: flash });
    }, 2.2, [0, 0, 0, -(figures ? 0.5 : 0.88) * veil]);
    gl.disable(gl.CULL_FACE);
    for (const kind of crafts) if (kind === "airliner") trail(program("trails", TRAILS), kind, craft(kind), { u_long: 1.4 * span() + 12, u_ink: [1, 1, 1, 0.5 * k * (1 - 0.75 * light.night)] });
    if (fires && !still && light.night > 0.6) fire(k);
    gl.enable(gl.CULL_FACE); gl.depthMask(true);
    for (const kind of crafts) draw(props, kind, craft(kind), { u_true: craft(kind) });
    for (const [kind, wide] of [["balloon", BALLOON], ...BIRDS.map((kind) => [kind, BIRD])]) if (rows[kind]) { const one = both(wide * Math.max(0.6, size()) / 2 / scenery.models[kind].wide * px() / size()); draw(props, kind, one, { u_true: one }); }
    for (const kind of Object.keys(CROSS)) if (rows[kind]) { const m = scenery.models[kind], one = both(CROSS[kind] * size() / 2 / Math.max(m.wide, m.deep) * px()); draw(props, kind, one, { u_true: one }); }
    gl.disable(gl.CULL_FACE); gl.depthMask(false);
  }

  /** The scenery never takes the map down with it: at the first thing that goes wrong, the map goes on without. */
  const safely = (paint) => { try { paint(); } catch (error) { broken = chip.hidden = true; strength = 0; console.warn("atlas:", error); } };
  return {
    under: { id: "soil", type: "custom", renderingMode: "3d", render: (_, args) => safely(() => { strength = begin(args); if (strength > 0) { ready(); earth(strength * (charted() ? 0.7 : 1)); } }) },
    id: "living", type: "custom", renderingMode: "3d", chip,
    onAdd(m, context) {
      map = m; gl = context; kit = tools(gl); dead = false; programs = {}; buffers = {}; picture = null; rows = {}; stale = true;
      buffer("corners", new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]));
      const drops = 40;
      buffer("drops", new Float32Array(Array.from({ length: 2 * drops }, (_, k) => [2 * chance(k >> 1, 1) - 1, 2 * chance(k >> 1, 2) - 1, (0.5 + (k >> 1)) / drops, k % 2]).flat()));
      buffer("sparks", new Float32Array(Array.from({ length: 2 * SPARKS }, (_, i) => { const k = i >> 1, z = 1 - (2 * k + 1) / SPARKS, a = k * 2.399963, w = Math.sqrt(1 - z * z); return [w * Math.cos(a), w * Math.sin(a), z, chance(k, 17)]; }).flat()));
      const cells = Array.from({ length: (FOLDS + 1) ** 2 }, (_, k) => [(k % (FOLDS + 1)) / FOLDS, Math.floor(k / (FOLDS + 1)) / FOLDS]), folds = [];
      for (let j = 0; j < FOLDS; j++) for (let i = 0; i < FOLDS; i++) { const k = j * (FOLDS + 1) + i; folds.push(k, k + 1, k + FOLDS + 1, k + 1, k + FOLDS + 2, k + FOLDS + 1); }
      buffer("cells", new Float32Array(cells.flat()));
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, buffers.folds = gl.createBuffer()); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(folds), gl.STATIC_DRAW);
      const model = (got) => { scenery = got; if (!dead && got) { gl.bindBuffer(gl.ARRAY_BUFFER, buffers.vertices = gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, got.vertices, gl.STATIC_DRAW); gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, buffers.order = gl.createBuffer()); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, got.order, gl.STATIC_DRAW); tended = -NEVER; map.triggerRepaint(); } };
      const without = (error) => { console.warn("atlas:", error); return null; };
      if (scenery) model(scenery);
      else Promise.all([asset("scenery").then(readScenery), party ? asset("festive").then(readScenery).catch(without) : null, asset("movers").then(readScenery).catch(without), asset("landmarks").then(readMarks).catch((error) => { console.warn("atlas:", error); return []; })]).then(([got, feasts, movers, list]) => {
        marks = list.map((k, i) => { const [x, y] = mercator(k.lon, k.lat); return { ...k, x, y, seed: chance(i, 7) }; });
        model([feasts, movers].reduce((all, more) => (more ? together(all, more) : all), got));
      }).catch((error) => console.warn("atlas:", error));
      box.append(chip);
      map.on("click", touched); map.on("resize", place); addEventListener("keydown", written);
      ask();
      beat = setInterval(() => map.triggerRepaint(), 60000);       // a paused map still tells the right hour
    },
    onRemove() {
      dead = true; busy = null; clearInterval(beat);
      map.off("click", touched); map.off("resize", place); removeEventListener("keydown", written);
      for (const b of Object.values(buffers)) gl.deleteBuffer(b);
      for (const s of standing.values()) drop(s);
      for (const p of Object.values(programs)) gl.deleteProgram(p.program);
      if (picture) { gl.deleteFramebuffer(picture.frame); gl.deleteTexture(picture.ink); gl.deleteRenderbuffer(picture.depth); }
      chip.remove();
      map.setSky(undefined);
      if (map.getLayer("shade")) for (const name of ["direction", "anchor"]) map.setPaintProperty("shade", "hillshade-illumination-" + name, undefined);
      map = null;
    },
    /** The makers of the sky and their licences, as links. */
    credit: [["open-meteo.com", tr("Weather data by Open-Meteo.com")], ["creativecommons.org/licenses/by/4.0", "CC BY 4.0"], ["www.adsb.lol", "adsb.lol"], ["opendatacommons.org/licenses/odbl/1-0", "ODbL"]].map(([to, name], i) => `${i % 2 ? " (" : " · "}<a href="https://${to}/" target="_blank" rel="noopener">${name}</a>${i % 2 ? ")" : ""}`).join(""),
    /** The day's light, for the repeaters that depth.js draws: where the sun stands and how dark it is. */
    light: () => (light && show > 0.5 && !broken ? { sun: sun.way[2] > 0.34 ? sun.way : towards(sun.az, 20), dark: Math.max(light.night, dark ? 1 : 0) } : null),
    /** The aircraft within `reach` pixels of a point of the canvas: {name, alt, speed, kind}, or null. */
    pick(point, reach = 14) {
      if (!map || !matrix || broken || show < 0.5) return null;
      let best = null;
      for (const p of flying) {
        const [x, y] = mercator(p.lon, p.lat), [a, b, , w] = clip(x - ORIGIN[0], y - ORIGIN[1], p.up * px() * lift()), d = Math.hypot((a / w + 1) * gl.canvas.clientWidth / 2 - point.x, (1 - b / w) * gl.canvas.clientHeight / 2 - point.y);
        if (w > 0 && d < reach && (!best || d < best.d)) best = { d, name: p.name, alt: p.alt, speed: p.speed, kind: p.kind };
      }
      return best;
    },
    render() { if (strength > 0) safely(frame); },
  };
}
