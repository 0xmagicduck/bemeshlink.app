// What is in the sky over the map in 3D, without drawing any of it: where the sun stands and what light it gives, the
// weather between the points the server knows, the clouds it makes, and where each aircraft is by now.
// The server gives weather and aircraft together (meshinsight/sky.py: /api/v1/sky); the sun is computed here.

const RAD = Math.PI / 180;
const clamp = (x, low = 0, high = 1) => Math.min(high, Math.max(low, x));
/** 0 under `a`, 1 over `b`, without a corner on the way. */
export const ramp = (x, a, b) => { const t = clamp((x - a) / (b - a)); return t * t * (3 - 2 * t); };
const mix = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);

/** Azimuth clockwise from north and height of the sun, degrees, at t (Unix seconds): the equations of solar.js, without the air's bending. */
export function sunAt(t, lat, lon) {
  const sin = (d) => Math.sin(d * RAD), cos = (d) => Math.cos(d * RAD), days = t / 86400 - 10957.5, T = days / 36525;
  const M = 357.52911 + 35999.05029 * T, L = 280.46646 + 36000.76983 * T + sin(M) * 1.914602 + sin(2 * M) * 0.019993 - 0.00569, tilt = 23.439291 - 0.0130042 * T;
  const hour = 280.46061837 + 360.98564736629 * days + lon - Math.atan2(cos(tilt) * sin(L), cos(L)) / RAD, dec = Math.asin(sin(tilt) * sin(L)) / RAD;
  const el = Math.asin(sin(lat) * sin(dec) + cos(lat) * cos(dec) * cos(hour)) / RAD;
  return { az: (Math.atan2(-sin(hour) * cos(dec), sin(dec) * cos(lat) - cos(dec) * sin(lat) * cos(hour)) / RAD + 360) % 360, el };
}
/** East, north, up of a direction given in degrees. */
export const towards = (az, el) => [Math.sin(az * RAD) * Math.cos(el * RAD), Math.cos(az * RAD) * Math.cos(el * RAD), Math.sin(el * RAD)];

// the light by the height of the sun: what it gives itself, what the sky gives, what the ground is multiplied by, and the sky at its top and over the horizon
const LIGHTS = [
  { el: -12, sun: [0.3, 0.34, 0.48], above: [0.37, 0.42, 0.57], ground: [0.6, 0.67, 0.83], top: [0.03, 0.05, 0.12], low: [0.09, 0.12, 0.23] },
  { el: -5, sun: [0.3, 0.26, 0.38], above: [0.46, 0.47, 0.6], ground: [0.8, 0.8, 0.88], top: [0.1, 0.15, 0.33], low: [0.72, 0.56, 0.55] },
  { el: 1, sun: [1.0, 0.55, 0.3], above: [0.55, 0.53, 0.66], ground: [1, 0.92, 0.85], top: [0.27, 0.39, 0.62], low: [0.98, 0.68, 0.45] },
  { el: 9, sun: [1.15, 0.92, 0.66], above: [0.6, 0.65, 0.76], ground: [1, 0.98, 0.93], top: [0.32, 0.52, 0.78], low: [0.9, 0.87, 0.8] },
  { el: 28, sun: [1.12, 1.05, 0.92], above: [0.62, 0.69, 0.8], ground: [1, 1, 1], top: [0.3, 0.53, 0.82], low: [0.77, 0.87, 0.94] },
];
/**
 * The light under a sun `el` degrees high and a sky `cover` (0 to 1) covered: {sun, above, ground, top, low} as colours,
 * `night` 0 to 1 (windows and towns are lit), `cast` 0 to 1 (how dark a shadow is).
 */
export function daylight(el, cover = 0) {
  const i = clamp(LIGHTS.findIndex((l) => l.el > el), -1, LIGHTS.length - 1), b = i < 0 ? LIGHTS.at(-1) : LIGHTS[i], a = i < 1 ? b : LIGHTS[i - 1];
  const t = a === b ? 0 : (el - a.el) / (b.el - a.el), at = (key) => mix(a[key], b[key], t), grey = (c, k) => mix(c, Array(3).fill((c[0] + c[1] + c[2]) / 3), k);
  const veil = 0.75 * ramp(cover, 0.4, 1);
  return { sun: grey(at("sun"), 0.7 * veil).map((v) => v * (1 - 0.62 * veil)), above: grey(at("above"), 0.5 * veil).map((v) => v * (1 + 0.16 * veil)), ground: at("ground").map((v) => v * (1 - 0.07 * veil)),
    top: mix(at("top"), at("low").map((v) => v * 0.86), 0.8 * veil), low: grey(at("low"), 0.7 * veil), night: 1 - ramp(el, -7, 1), cast: ramp(el, -3, 6) * (1 - 0.8 * veil) };
}

// the year in Belgium, from the winter solstice: the leaves' own colour and how much of it, how bare the crowns are, how many blossom,
// how many leaves or petals are in the air, and the four crops of the fields
const YEAR = [
  { day: 0, leaf: [0.47, 0.41, 0.35], much: 0.9, bare: 0.6, bloom: 0, fall: 0, crops: [[0.7, 0.76, 0.54], [0.82, 0.77, 0.61], [0.64, 0.72, 0.5], [0.72, 0.64, 0.51]] },
  { day: 80, leaf: [0.52, 0.52, 0.34], much: 0.75, bare: 0.4, bloom: 0.15, fall: 0, crops: [[0.65, 0.78, 0.46], [0.78, 0.74, 0.55], [0.64, 0.76, 0.46], [0.72, 0.62, 0.47]] },
  { day: 122, leaf: [0.54, 0.65, 0.35], much: 0.6, bare: 0.05, bloom: 1, fall: 0.35, crops: [[0.58, 0.78, 0.4], [0.97, 0.87, 0.36], [0.66, 0.82, 0.46], [0.74, 0.65, 0.49]] },
  { day: 160, leaf: [0.44, 0.6, 0.29], much: 0.2, bare: 0, bloom: 0, fall: 0, crops: [[0.68, 0.78, 0.42], [0.86, 0.82, 0.5], [0.58, 0.75, 0.4], [0.62, 0.7, 0.42]] },
  { day: 210, leaf: [0.4, 0.54, 0.26], much: 0, bare: 0, bloom: 0, fall: 0, crops: [[0.95, 0.81, 0.46], [0.89, 0.79, 0.53], [0.68, 0.76, 0.44], [0.5, 0.67, 0.35]] },
  { day: 262, leaf: [0.52, 0.54, 0.26], much: 0.3, bare: 0, bloom: 0, fall: 0, crops: [[0.88, 0.79, 0.54], [0.74, 0.62, 0.46], [0.66, 0.74, 0.44], [0.57, 0.66, 0.36]] },
  { day: 305, leaf: [0.7, 0.45, 0.2], much: 0.95, bare: 0.08, bloom: 0, fall: 1, crops: [[0.68, 0.55, 0.41], [0.84, 0.74, 0.5], [0.66, 0.73, 0.45], [0.74, 0.65, 0.44]] },
  { day: 335, leaf: [0.62, 0.42, 0.24], much: 0.95, bare: 0.4, bloom: 0, fall: 0.6, crops: [[0.69, 0.71, 0.5], [0.8, 0.73, 0.55], [0.64, 0.72, 0.48], [0.68, 0.57, 0.44]] },
];
/** The season at t (Unix seconds): {name, leaf, much, bare, bloom, fall, crops}, between two of the dates above. */
export function season(t) {
  const day = (t / 86400 + 10.5) % 365.2425, i = YEAR.findLastIndex((y) => y.day <= day), a = YEAR[i], b = YEAR[i + 1] || { ...YEAR[0], day: 365.25 }, u = (day - a.day) / (b.day - a.day), at = (key) => a[key] + (b[key] - a[key]) * u;
  // the astronomical seasons, for the name
  return { name: day < 89 ? "Winter" : day < 182 ? "Spring" : day < 276 ? "Summer" : "Autumn", leaf: mix(a.leaf, b.leaf, u), much: at("much"), bare: at("bare"), bloom: at("bloom"), fall: at("fall"), crops: a.crops.map((c, k) => mix(c, b.crops[k], u)) };
}

// what stands in the villages, what crosses the sky, and the colours of the lamps at night
const FEASTS = {
  nicholas: { ground: ["nicolas", "gift"], air: [], lamps: [[1, 0.3, 0.2], [1, 0.8, 0.4]] },
  christmas: { ground: ["xmastree", "snowman", "xmastree", "gift"], air: ["sleigh"], lamps: [[1, 0.22, 0.16], [0.25, 1, 0.4]] },
  "new-year": { ground: ["xmastree", "gift"], air: [], lamps: [[1, 0.8, 0.35], [0.5, 0.7, 1]] },
  easter: { ground: ["egg", "rabbit", "egg"], air: ["bell", "bell"], lamps: null },
  national: { ground: ["flag"], air: [], lamps: [[1, 0.8, 0.2], [1, 0.2, 0.15]] },
  halloween: { ground: ["pumpkin", "ghost", "pumpkin"], air: ["witch", "bats"], lamps: [[1, 0.42, 0.05], [0.62, 0.25, 1]] },
};
/** Easter Sunday of a year, in days after 1 March (the Gregorian computus of Meeus, Jones and Butcher). */
function easter(y) {
  const a = y % 19, b = Math.floor(y / 100), c = y % 100, d = b >> 2, e = b % 4, f = Math.floor((b + 8) / 25), g = Math.floor((b - f + 1) / 3), h = (19 * a + b - d - g + 15) % 30, l = (32 + 2 * e + 2 * (c >> 2) - h - (c % 4)) % 7, m = Math.floor((a + 11 * h + 22 * l) / 451);
  return h + l - 7 * m + 21;
}
/** The feast of the day in Belgium at t (Unix seconds): {name, ground, air, lamps, fires (whether there are fireworks at this hour)}, or null. */
export function feast(t) {
  const [y, m, d, hour] = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Brussels", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", hourCycle: "h23" }).format(t * 1000).match(/\d+/g).map(Number), day = 100 * m + d;
  const left = (Date.UTC(y, m - 1, d) - Date.UTC(y, 2, 1)) / 86400000 - easter(y);
  const name = day >= 1201 && day <= 1206 ? "nicholas" : day === 1231 || day === 101 ? "new-year" : day >= 1208 || day <= 106 ? "christmas" : left >= -7 && left <= 1 ? "easter" : day === 720 || day === 721 ? "national" : day >= 1024 || day === 1101 ? (day <= 1101 ? "halloween" : null) : null;
  return name && { name, ...FEASTS[name], fires: (day === 1231 && hour >= 17) || (day === 101 && hour < 6) || (day === 721 && hour >= 21) };
}

/** What the server's weather says at a place, between its points: {low, mid, high (0..1), rain, snow (an hour), depth, wind, gust, from, temp, code, fog}; null without weather.
 *  `places`, asked for up close, take over within some 6 km of each, each as far as its `k` (0 to 1) says, the nearest most, and leave the points alone from 25 km. */
export function weatherAt(w, lat, lon, places = []) {
  if (!w) return null;
  const j = clamp((lat - w.south) / w.step, 0, w.rows - 1), i = clamp((lon - w.west) / w.step, 0, w.cols - 1), a = Math.min(w.rows - 2, Math.floor(j)), b = Math.min(w.cols - 2, Math.floor(i)), v = j - a, u = i - b, k = a * w.cols + b;
  const at = (list) => [[k, (1 - u) * (1 - v)], [k + 1, u * (1 - v)], [k + w.cols, (1 - u) * v], [k + w.cols + 1, u * v]].reduce((sum, [n, part]) => sum + (list[n] ?? 0) * part, 0);
  const near = Math.round(j) * w.cols + Math.round(i);        // a code or a direction has no middle
  /** @type {Record<string, number>} */
  const out = { from: w.from[near] ?? 225, code: w.code[near] ?? 0 };
  let sum = 0, most = 0;
  const parts = places.map((p) => {
    const km = Math.hypot((lat - p.lat) * 111.3, (lon - p.lon) * 70.8), pull = p.k * (1 - ramp(km, 6, 25)), part = pull / (1 + km * km);
    sum += part; if (pull > most) { most = pull; if (pull > 0.5) { out.from = p.from; out.code = p.code; } }
    return part;
  });
  for (const key of ["low", "mid", "high", "rain", "snow", "depth", "wind", "gust", "temp", "fog"]) {
    const far = at(w[key]), here = sum ? parts.reduce((s, part, n) => s + part * places[n][key], 0) / sum : far;
    out[key] = (far + most * (here - far)) / (key === "low" || key === "mid" || key === "high" ? 100 : 1);
  }
  return out;
}
/** The wind over the whole country as one push, east and north (km/h): the clouds move together. */
export function drift(w) {
  if (!w) return [12, 8];
  const n = w.wind.length, sum = (f) => w.wind.reduce((s, speed, k) => s + (speed ?? 0) * f((w.from[k] ?? 0) * RAD), 0) / n;
  return [-sum(Math.sin), -sum(Math.cos)];
}

/** A number in [0, 1) for a cell of a lattice, always the same. */
export function chance(i, j, n = 0) {
  let h = Math.imul(i, 0x27d4eb2d) ^ Math.imul(j, 0x165667b1) ^ Math.imul(n + 1, 0x9e3779b1);
  h = Math.imul(h ^ (h >>> 15), 0x85ebca6b); h = Math.imul(h ^ (h >>> 13), 0xc2b2ae35);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}
/** The cells of a lattice from its middle outwards: whoever stops early keeps what the reader looks at. */
export function* outward(west, north, east, south) {
  const x = (west + east) >> 1, y = (north + south) >> 1, far = Math.max(east - x, x - west, south - y, y - north);
  for (let r = 0; r <= far; r++) for (let j = Math.max(north, y - r); j <= Math.min(south, y + r); j++) {
    const side = r === 0 || Math.abs(j - y) === r;
    for (let i = x - r; i <= x + r; i += side ? 1 : 2 * r) if (i >= west && i <= east) yield [i, j];
  }
}
/**
 * The clouds over a rectangle, on a lattice that the wind carries: `cell` is its step and `away` how far it has gone, in
 * the unit of the rectangle [west, north, east, south]; at(x, y) gives the weather there. A cloud grows where the
 * lattice drifts under a covered sky and melts where it leaves it. most: how many at most.
 * @returns {{x: number, y: number, size: number, kind: number, seed: number, rain: number, snow: number, storm: boolean}[]}
 */
export function clouds([west, north, east, south], cell, away, at, most = 400) {
  const out = [], from = Math.floor((west - away[0]) / cell) - 1, to = Math.ceil((east - away[0]) / cell), top = Math.floor((north - away[1]) / cell) - 1, bottom = Math.ceil((south - away[1]) / cell);
  for (const [i, j] of outward(from, top, to, bottom)) {
    if (out.length >= most) return out;
    const x = (i + 0.15 + 0.7 * chance(i, j)) * cell + away[0], y = (j + 0.15 + 0.7 * chance(i, j, 1)) * cell + away[1], w = at(x, y);
    if (!w) continue;
    const cover = clamp(Math.max(w.low, 0.75 * w.mid, 0.3 * w.high, w.rain + w.snow > 0.05 ? 0.7 : 0)), size = ramp(0.8 * cover - chance(i, j, 2), 0, 0.22);
    if (size > 0) out.push({ x, y, size: size * (0.7 + 0.5 * chance(i, j, 3)), kind: Math.floor(3 * chance(i, j, 4)), seed: chance(i, j, 5), rain: w.rain, snow: w.snow, storm: w.code >= 95 });
  }
  return out;
}

/** The aircraft of the server's list, by name. */
export const readPlanes = (list) => (list || []).map(([id, lat, lon, alt, track, speed, climb, kind, name]) => ({ id, lat, lon, alt, track, speed, climb, kind, name }));
/** Where an aircraft is `after` seconds later if it holds its course: what the map shows between two reports. */
export function ahead(p, after) {
  const s = clamp(after, 0, 400), m = p.speed * s;
  return { ...p, lat: p.lat + m * Math.cos(p.track * RAD) / 111320, lon: p.lon + m * Math.sin(p.track * RAD) / (111320 * Math.cos(p.lat * RAD)), alt: Math.max(0, p.alt + p.climb * Math.min(s, 60)) };
}
