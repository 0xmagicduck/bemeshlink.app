// What stands on the ground of the 3D map, read from the vector tiles of the basemap (Mapbox Vector Tile, Protomaps v4,
// zoom 0 to 14): the class of the ground as a small grid, the trees and houses planted on it, and close up the real
// buildings. No DOM, no WebGL: living.js draws what comes out. Runs between two frames, so it allocates little.
// Everywhere u goes east and v goes south, 0 to 1 across a tile, and `turn` is in radians from u towards v.

// ---------------------------------------------------------------- the tile
const TAGS = new Set(["kind", "kind_detail", "height", "layer", "is_tunnel"]);   // the names, in thirty languages, stay unread
const text = new TextDecoder();

/** The asked layers of a tile, with only the asked tags of their features; type 1 is a point, 2 a line, 3 a polygon, a ring is x0, y0, x1, y1...
 *  Throws on what is not a tile.
 *  @returns {Record<string, {extent: number, features: {type: number, tags: Record<string, any>, rings: Int32Array[]}[]}>} */
export function readTile(bytes, layers, tags = TAGS) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength), out = {};
  let p = 0;
  const bad = () => { throw new Error("tiles: not a vector tile"); };
  const varint = () => {
    let b = bytes[p++], value = b;
    if (b < 128) return b;
    for (let times = 128; !(b < 128); times *= 128) {
      if (p >= bytes.length || times > 2 ** 63) bad();
      b = bytes[p++]; value += (b - 1) * times;       // b - 1: takes back the 128 that said "more follows"
    }
    return value;
  };
  // visit(field, value) of each field up to `end`; the value of a block of bytes is where it ends, `p` being where it starts
  const fields = (end, visit) => {
    while (p < end) {
      const key = varint(), type = key & 7, value = type === 0 || type === 2 ? varint() : 0;
      const next = p + (type === 2 ? value : type === 1 ? 8 : type === 5 ? 4 : 0);
      if (next > end || type === 3 || type === 4 || type > 5) bad();
      visit(key >>> 3, type === 2 ? next : value);
      p = next;
    }
    if (p !== end) bad();
  };
  const string = (end) => text.decode(bytes.subarray(p, end));
  const scalar = (end) => {
    let value = null;
    fields(end, (f, v) => { value = f === 1 ? string(v) : f === 2 ? view.getFloat32(p, true) : f === 3 ? view.getFloat64(p, true) : f === 6 ? (v % 2 ? -(v + 1) / 2 : v / 2) : f === 7 ? !!v : v; });
    return value;
  };
  const shape = (end, type, extent) => {
    const rings = [];
    let x = 0, y = 0;
    const step = () => {
      const a = varint(), b = varint();
      x += (a >>> 1) ^ -(a & 1); y += (b >>> 1) ^ -(b & 1);
      if (Math.abs(x) > 16 * extent || Math.abs(y) > 16 * extent) bad();     // or a line would be painted for minutes
    };
    while (p < end) {
      const command = varint(), n = command >>> 3, what = command & 7;
      if (what === 1) for (let k = 0; k < n; k++) { step(); if (type === 1) rings.push(Int32Array.of(x, y)); }
      else if (what === 2) {
        if (2 * n > end - p) bad();
        const ring = new Int32Array(2 * n + 2);
        ring[0] = x; ring[1] = y;
        for (let k = 1; k <= n; k++) { step(); ring[2 * k] = x; ring[2 * k + 1] = y; }
        rings.push(ring);
      } else if (what !== 7) bad();
    }
    if (p !== end) bad();
    return rings;
  };
  fields(bytes.length, (f, end) => {
    if (f !== 3) return;
    const keys = [], values = [], found = [];
    let name = "", extent = 4096;
    fields(end, (g, v) => {
      if (g === 1) name = string(v);
      else if (g === 2) found.push(p, v);
      else if (g === 3) keys.push(string(v));
      else if (g === 4) values.push(p, v);
      else if (g === 5) extent = v;
    });
    if (!layers.includes(name)) return;
    if (!extent) bad();
    const layer = out[name] = { extent, features: [] };
    for (let k = 0; k < found.length; k += 2) {
      const feature = { type: 0, tags: {}, rings: [] };
      let from = 0, to = 0;
      p = found[k];
      fields(found[k + 1], (g, v) => {
        if (g === 3) feature.type = v;
        else if (g === 4) { from = p; to = v; }
        else if (g === 2) while (p < v) {
          const key = keys[varint()], at = 2 * varint(), next = p;
          if (!tags.has(key)) continue;
          if (at >= values.length) bad();
          if (typeof values[at] === "number") { p = values[at]; values[at] = [scalar(values[at + 1])]; p = next; }     // read once, when first met
          feature.tags[key] = values[at][0];
        }
      });
      p = from; feature.rings = shape(to, feature.type, extent);
      layer.features.push(feature);
    }
  });
  return out;
}

// ---------------------------------------------------------------- the ground
/** What a cell of the mask holds. ROAD is any bare ground where nothing stands (squares, rails, beaches, pitches);
 *  MEADOW is the grass of the country, where cows are, and GRASS that of parks and gardens. */
export const LAND = { FIELD: 0, WATER: 1, WOOD: 2, GRASS: 3, TOWN: 4, WORKS: 5, ROAD: 6, BUILDING: 7, MEADOW: 8 };
const KIND = {};     // the others say nothing of what is there: nature reserves, military grounds, airfields
for (const [land, kinds] of Object.entries({
  WOOD: "forest wood", MEADOW: "meadow grassland scrub wetland", WORKS: "industrial commercial",
  GRASS: "park grass garden village_green recreation_ground golf_course cemetery allotments orchard zoo dog_park",
  TOWN: "residential urban_area school university college kindergarten hospital", ROAD: "pedestrian platform railway pier pitch playground beach sand",
})) for (const kind of kinds.split(" ")) KIND[kind] = LAND[land];
const BROAD_FIRST = [LAND.TOWN, LAND.WORKS, LAND.MEADOW, LAND.GRASS, LAND.WOOD, LAND.ROAD];    // a park lies in a town, not a town in a park

/** The class of each cell of a tile of zoom z, row 0 in the north. Layers: landcover, landuse, water, roads, buildings.
 *  Below 13, or told so, it holds neither streets nor buildings: a town planted with houses seen from afar needs that room. */
export function landMask(tile, size = 256, z = 14) {
  const mask = new Uint8Array(size * size), wide = size + 1, change = new Int16Array(wide * size);
  // non-zero winding over all the rings of a class: neighbours and overlaps join, holes stay open unless something fills them
  const fill = (layer, land, wanted) => {
    const k = size / layer.extent;
    for (const { type, tags, rings } of layer.features) if (type === 3 && wanted(tags)) for (const ring of rings) {
      let x0 = ring[ring.length - 2] * k - 0.5, y0 = ring[ring.length - 1] * k - 0.5;
      for (let i = 0; i < ring.length; i += 2) {
        const x1 = ring[i] * k - 0.5, y1 = ring[i + 1] * k - 0.5, way = y1 > y0 ? 1 : -1, slope = (x1 - x0) / (y1 - y0);
        const last = Math.min(size, Math.ceil(Math.max(y0, y1)));
        for (let r = Math.max(0, Math.ceil(Math.min(y0, y1))); r < last; r++) change[r * wide + Math.min(size, Math.max(0, Math.ceil(x0 + (r - y0) * slope)))] += way;
        x0 = x1; y0 = y1;
      }
    }
    for (let r = 0, c = 0; r < size; r++, c++) for (let x = 0, inside = 0; x < size; x++, c++) if ((inside += change[c])) mask[c - r] = land;
    change.fill(0);
  };
  const line = (layer, rings, land, reach) => {
    const k = size / layer.extent;
    for (const ring of rings) for (let i = 2; i < ring.length; i += 2) {
      const x = ring[i - 2] * k, y = ring[i - 1] * k, dx = ring[i] * k - x, dy = ring[i + 1] * k - y, n = Math.ceil(Math.max(Math.abs(dx), Math.abs(dy), 1));
      for (let s = 0; s <= n; s++) {
        const cx = Math.floor(x + dx * s / n), cy = Math.floor(y + dy * s / n);
        for (let b = Math.max(0, cy - reach); b <= cy + reach && b < size; b++) for (let a = Math.max(0, cx - reach); a <= cx + reach && a < size; a++) mask[b * size + a] = land;
      }
    }
  };
  for (const layer of [tile.landcover, tile.landuse]) if (layer) for (const land of BROAD_FIRST) fill(layer, land, (tags) => KIND[tags.kind] === land);
  if (tile.water) {
    fill(tile.water, LAND.WATER, () => true);
    for (const { type, tags, rings } of tile.water.features) if (type === 2 && !(tags.layer < 0)) line(tile.water, rings, LAND.WATER, 0);     // below 0: a river under a city
  }
  if (tile.roads) for (const { type, tags: { kind, kind_detail, is_tunnel }, rings } of tile.roads.features) {
    const large = kind === "highway" || (z >= 10 && (kind === "major_road" || kind === "aeroway"));
    if (type === 2 && !is_tunnel && (large || (z >= 13 && (kind === "minor_road" || kind === "rail" || kind === "other" || kind_detail === "pedestrian")))) line(tile.roads, rings, LAND.ROAD, large && z >= 14 ? 1 : 0);
  }
  if (tile.buildings && z >= 13) fill(tile.buildings, LAND.BUILDING, () => true);
  return mask;
}

// ---------------------------------------------------------------- what moves
/** What runs on a line of the tile: "rail", "road" (both ways), "motorway" (one way), "boat", "bike", or null. */
function wayOf({ kind, kind_detail = "", is_tunnel, layer }) {
  if (is_tunnel || layer < 0 || kind_detail.endsWith("_link")) return null;
  if (kind === "rail") return kind_detail === "rail" ? "rail" : null;
  if (kind === "highway") return "motorway";
  if (kind === "major_road") return "road";
  if (kind === "river" || kind === "canal") return "boat";
  return kind_detail === "cycleway" ? "bike" : null;
}
/** The lines things move along on a tile, the pieces of one line joined end to end: {way, points: [u, v, ...] over the tile, long},
 *  the longest first and `most` of each way. Layers: roads, water. */
export function lanes(tile, most = 12) {
  const pieces = {}, out = [];
  for (const layer of [tile.roads, tile.water]) for (const { type, tags, rings } of layer?.features || []) {
    const way = type === 2 && wayOf(tags);
    if (way) for (const ring of rings) if (ring.length >= 4) (pieces[way] ||= []).push(Array.from(ring, (v) => v / layer.extent));
  }
  for (const [way, list] of Object.entries(pieces)) {
    const starts = new Map(), used = new Set(), key = (u, v) => `${Math.round(u * 4096)},${Math.round(v * 4096)}`, made = [];
    list.forEach((points, k) => { const at = key(points[0], points[1]); if (!starts.has(at)) starts.set(at, []); starts.get(at).push(k); });
    const ends = new Set(list.map((points) => key(points.at(-2), points.at(-1))));
    // from where nothing comes first, so that a line is taken from its beginning
    for (const k of [...list.keys()].sort((a, b) => ends.has(key(list[a][0], list[a][1])) - ends.has(key(list[b][0], list[b][1])))) {
      if (used.has(k)) continue;
      used.add(k);
      const points = [...list[k]];
      for (;;) {
        const n = points.length, [x, y] = points.slice(-2), way = Math.atan2(y - points[n - 3], x - points[n - 4]);
        // the straightest piece that goes on from here
        const next = (starts.get(key(x, y)) || []).filter((i) => !used.has(i)).map((i) => [Math.cos(Math.atan2(list[i][3] - list[i][1], list[i][2] - list[i][0]) - way), i]).sort((a, b) => b[0] - a[0])[0];
        if (!next || next[0] < 0.6) break;
        used.add(next[1]); points.push(...list[next[1]].slice(2));
      }
      let long = 0;
      for (let i = 2; i < points.length; i += 2) long += Math.hypot(points[i] - points[i - 2], points[i + 1] - points[i - 1]);
      made.push({ way, points, long });
    }
    out.push(...made.sort((a, b) => b.long - a.long).slice(0, most));
  }
  return out;
}

// ---------------------------------------------------------------- what is planted
/** The things plant() can give; `kind` is an index in this list. */
export const KINDS = ["oak", "poplar", "fir", "bush", "house", "row", "farm", "tower", "cow"];
const [OAK, POPLAR, FIR, BUSH, HOUSE, ROW, FARM, TOWER, COW] = KINDS.keys();

/** 0 to 1 from three integers, the same everywhere: Math.sin differs from one machine to another. */
function chance(x, y, salt) {
  let h = Math.imul(x, 0x9e3779b1) ^ Math.imul(y, 0x85ebca6b) ^ Math.imul(salt, 0xc2b2ae35);
  h = Math.imul(h ^ (h >>> 15), 0x2c1b3c6d); h = Math.imul(h ^ (h >>> 12), 0x297a2d39);
  return ((h ^ (h >>> 15)) >>> 0) / 2 ** 32;
}
/** The same, smooth over `step` places of the lattice. */
function drift(x, y, step, salt) {
  const i = Math.floor(x / step), j = Math.floor(y / step), a = x / step - i, b = y / step - j, u = a * a * (3 - 2 * a), v = b * b * (3 - 2 * b);
  return (chance(i, j, salt) * (1 - u) + chance(i + 1, j, salt) * u) * (1 - v) + (chance(i, j + 1, salt) * (1 - u) + chance(i + 1, j + 1, salt) * u) * v;
}

/** From this zoom on, the real houses of footprints() take the place of the planted ones. */
export const HOMES = 15;

/** What stands on the tile `at`, which is `from` (the tile of the mask) or lies in it: one place in each cell of a lattice of
 *  dense x dense, the same whichever mask it is read from. `fir`: share of firs among the trees of a wood; clear(u, v): leave it empty.
 *  Returns columns sorted by kind, those of kind k in [starts[k], starts[k + 1]): a draw per kind is one slice of the buffer.
 *  From HOMES on no house nor tower: footprints() has the real ones; farms from zoom 11, further away a lone cell of town is a village.
 *  @returns {{count: number, starts: Uint16Array, kind: Uint8Array, u: Float32Array, v: Float32Array, turn: Float32Array, size: Float32Array, seed: Float32Array}} */
export function plant(mask, { size, from, at, dense = 24, fir = 0.3, clear = (_u, _v) => false }) {
  const part = 2 ** (from.z - at.z), left = at.x * part - from.x, top = at.y * part - from.y, close = at.z >= HOMES, lots = KINDS.map(() => []);
  const reach = Math.max(1, Math.ceil(size * part / dense / 2));      // half the room of a house, in cells
  const around = (cx, cy, land) => {      // the share of that room which is `land`
    let n = 0;
    for (let y = Math.max(0, cy - reach); y <= cy + reach && y < size; y++) for (let x = Math.max(0, cx - reach); x <= cx + reach && x < size; x++) if (mask[y * size + x] === land) n++;
    return n / (2 * reach + 1) ** 2;
  };
  for (let j = 0; j < dense; j++) for (let i = 0; i < dense; i++) {
    const x = at.x * dense + i, y = at.y * dense + j, r = (salt) => chance(x, y, salt + 16 * at.z);
    const u = (i + 0.08 + 0.84 * r(1)) / dense, v = (j + 0.08 + 0.84 * r(2)) / dense;
    const cx = Math.floor((left + u * part) * size), cy = Math.floor((top + v * part) * size), ground = mask[cy * size + cx];
    if (ground === LAND.WATER || ground === LAND.ROAD || ground === LAND.BUILDING) continue;
    const grove = drift(x, y, 6, at.z), toss = r(3), pick = r(4), tree = pick < 0.65 ? OAK : BUSH;
    let kind = -1, turn = r(5) * 2 * Math.PI;
    if (ground === LAND.WOOD) { if (toss < 0.72 + 0.4 * grove) kind = pick < fir ? FIR : r(6) < 0.85 ? OAK : BUSH; }
    else if (ground === LAND.TOWN) {
      if (close) { if (toss < 0.3 * grove) kind = tree; }
      else if (toss < 0.3 + 0.5 * grove) {
        kind = at.z > 10 && around(cx, cy, LAND.FIELD) + around(cx, cy, LAND.MEADOW) > 0.4 ? FARM : pick < grove && around(cx, cy, LAND.TOWN) > 0.6 ? ROW : HOUSE;
        turn = Math.PI * (4 * drift(x, y, 9, at.z + 32) + (r(6) < 0.3 ? 0.5 : 0));     // neighbours stand along the same street, or across it
      } else if (toss > 0.9) kind = tree;
    } else if (ground === LAND.WORKS) { if (!close && toss < 0.07) kind = TOWER; else if (toss > 0.95) kind = tree; }
    else {
      // in the open: groves where the drift is high, and rows of trees along one of its contours, as between two fields
      const row = Math.abs(grove - 0.45) < 0.018, open = ground === LAND.FIELD;
      if (row && toss < 0.6) kind = r(6) < 0.6 ? POPLAR : tree;
      else if (toss < (open ? 0.004 : 0.03) + (grove > (open ? 0.82 : 0.72) ? 0.45 : 0)) kind = tree;
      else if (close && ground === LAND.MEADOW && toss > 0.8 && drift(x, y, 8, at.z + 64) > 0.6) kind = COW;
    }
    if (kind < 0 || (kind >= HOUSE && kind <= TOWER && around(cx, cy, LAND.WATER) > 0) || clear(u, v)) continue;
    lots[kind].push(u, v, turn, 0.75 + 0.55 * r(7), r(8));
  }
  const starts = new Uint16Array(KINDS.length + 1);
  lots.forEach((lot, k) => { starts[k + 1] = starts[k] + lot.length / 5; });
  const count = starts[KINDS.length], kind = new Uint8Array(count), [us, vs, turn, sizes, seed] = Array.from({ length: 5 }, () => new Float32Array(count));
  lots.forEach((lot, k) => {
    for (let i = starts[k], n = 0; n < lot.length; i++) { kind[i] = k; us[i] = lot[n++]; vs[i] = lot[n++]; turn[i] = lot[n++]; sizes[i] = lot[n++]; seed[i] = lot[n++]; }
  });
  return { count, starts, kind, u: us, v: vs, turn, size: sizes, seed };
}

// ---------------------------------------------------------------- the real buildings
/** Twice the area of a ring, above 0 for an outer ring and below for a hole. */
const twice = (ring) => {
  let sum = 0;
  for (let i = 0, j = ring.length - 2; i < ring.length; j = i, i += 2) sum += ring[j] * ring[i + 1] - ring[i] * ring[j + 1];
  return sum;
};
/** The smallest rectangle round a ring that lies along one of its sides: {x, y (centre), turn (of the long side, 0 to pi), long, broad}. */
function rectangle(ring) {
  let best = null, least = Infinity;
  for (let i = 0, j = ring.length - 2; i < ring.length; j = i, i += 2) {
    const dx = ring[i] - ring[j], dy = ring[i + 1] - ring[j + 1], length = Math.hypot(dx, dy), c = dx / length, s = dy / length;
    if (!length) continue;
    let a0 = Infinity, a1 = -Infinity, b0 = Infinity, b1 = -Infinity;
    for (let k = 0; k < ring.length; k += 2) {
      const a = ring[k] * c + ring[k + 1] * s, b = ring[k + 1] * c - ring[k] * s;
      if (a < a0) a0 = a; if (a > a1) a1 = a; if (b < b0) b0 = b; if (b > b1) b1 = b;
    }
    const wide = a1 - a0, deep = b1 - b0, a = (a0 + a1) / 2, b = (b0 + b1) / 2;
    if (wide * deep >= least) continue;
    least = wide * deep;
    best = { x: a * c - b * s, y: a * s + b * c, turn: (Math.atan2(s, c) + (wide < deep ? 2.5 : 2) * Math.PI) % Math.PI, long: Math.max(wide, deep), broad: Math.min(wide, deep) };
  }
  return best;
}
/** A ring without the points that stand less than `slack` from the line between those around them. */
function simple(ring, slack) {
  const n = ring.length, kept = [];
  let ax = ring[n - 2], ay = ring[n - 1];
  for (let i = 0; i < n; i += 2) {
    const x = ring[i], y = ring[i + 1], dx = ring[(i + 2) % n] - ax, dy = ring[(i + 3) % n] - ay;
    if (Math.abs((x - ax) * dy - (y - ay) * dx) <= slack * Math.hypot(dx, dy)) continue;
    kept.push(ax = x, ay = y);
  }
  return kept;
}

/** The buildings of the tile `from` whose centre lies in `at`, that tile or one inside it: `houses`, small and close to a rectangle,
 *  {u, v, turn, long, broad (metres), height (metres or null), attached}, and `blocks`, {ring (Float32Array of u, v), holes (such rings, the other way round), area (m2),
 *  height}, largest first. */
export function footprints(tile, { from, at, most = 1200 }) {
  const houses = [], blocks = [], near = [], corners = new Map(), layer = tile.buildings;
  if (!layer) return { houses, blocks };
  const { extent } = layer, parts = 2 ** (at.z - from.z), side = extent / parts, left = at.x * side - from.x * extent, top = at.y * side - from.y * extent;
  const metre = 40075016.686 / 2 ** from.z / extent / Math.cosh(Math.PI * (1 - 2 * (from.y + 0.5) / 2 ** from.z));
  const cell = (x, y) => Math.floor(x / 4) * 65536 + Math.floor(y / 4);
  for (const { type, tags, rings } of layer.features) if (type === 3 && tags.kind === "building") for (let r = 0; r < rings.length; r++) {
    const ring = rings[r], area = twice(ring) / 2 * metre ** 2;
    if (!(area > 0)) continue;
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
    for (let i = 0; i < ring.length; i += 2) { const x = ring[i], y = ring[i + 1]; if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; }
    if (x1 < left - 4 || y1 < top - 4 || x0 > left + side + 4 || y0 > top + side + 4) continue;
    for (let i = 0; i < ring.length; i += 2) { const c = cell(ring[i], ring[i + 1]), other = corners.get(c); corners.set(c, other === undefined || other === ring ? ring : null); }
    // the middle of the box, not of the surface: a building cut by the buffer of both tiles is then always drawn by one of them at least
    const x = (x0 + x1) / 2 - left, y = (y0 + y1) / 2 - top;
    if (area >= 45 && x >= 0 && y >= 0 && x < side && y < side) {
      const holes = [];         // they follow their outline
      for (let h = r + 1; h < rings.length && !(twice(rings[h]) > 0); h++) if (twice(rings[h]) / 2 * metre ** 2 < -10) holes.push(rings[h]);
      near.push({ ring, holes, area, height: tags.height ?? null });
    }
  }
  const drawn = (ring, slack) => Float32Array.from(simple(ring, slack / metre), (c, i) => (c - (i % 2 ? top : left)) / side);
  for (const { ring, holes, area, height } of near) {
    const box = area <= 320 ? rectangle(ring) : null;
    if (box && area > 0.8 * box.long * box.broad * metre ** 2) {
      let attached = false;       // a corner of another building within a metre or so of one of its own
      for (let i = 0; i < ring.length && !attached; i += 2) for (const [a, b] of [[-2, -2], [2, -2], [-2, 2], [2, 2]]) { const other = corners.get(cell(ring[i] + a, ring[i + 1] + b)); if (other !== undefined && other !== ring) attached = true; }
      houses.push({ u: (box.x - left) / side, v: (box.y - top) / side, turn: box.turn, long: box.long * metre, broad: box.broad * metre, height, attached });
    } else {
      const slack = holes.length ? 0 : 0.3, outline = drawn(ring, slack);      // rings that touch would cross if each lost its own points
      if (outline.length >= 6) blocks.push({ ring: outline, holes: holes.map((hole) => drawn(hole, slack)).filter((hole) => hole.length >= 6), area, height });
    }
  }
  blocks.sort((a, b) => b.area - a.area);
  if (houses.length + blocks.length > most) {
    blocks.length = Math.min(blocks.length, Math.max(most >> 1, most - houses.length));
    const draw = new Map(houses.map((h) => [h, chance(Math.round(h.u * 65536), Math.round(h.v * 65536), 0)]));
    houses.sort((a, b) => draw.get(a) - draw.get(b)).length = Math.min(houses.length, most - blocks.length);
  }
  return { houses, blocks };
}

/** A ring and its holes as one ring, x0, y0, x1, y1...: a cut goes from the easternmost point of each hole to a corner it sees, and back. */
export function pierced(ring, holes) {
  let out = Array.from(ring);
  const from = holes.map((hole) => { let k = 0; for (let i = 2; i < hole.length; i += 2) if (hole[i] > hole[k]) k = i; return { hole, k }; });
  for (const { hole, k } of from.sort((a, b) => b.hole[b.k] - a.hole[a.k])) {
    const x = hole[k], y = hole[k + 1], n = out.length;
    let wall = Infinity, to = -1;         // the first side due east, and its end further east
    for (let i = 0; i < n; i += 2) {
      const j = (i + 2) % n, ax = out[i], ay = out[i + 1], bx = out[j], by = out[j + 1];
      if ((ay > y) === (by > y)) continue;
      const at = ax + (y - ay) / (by - ay) * (bx - ax);
      if (at >= x && at < wall) { wall = at; to = ax > bx ? i : j; }
    }
    if (to < 0) continue;
    // a corner between the two hides that end: the one closest to due east is in sight
    const ex = out[to], ey = out[to + 1], side = Math.sign(ey - y) || 1, far = Math.abs(ey - y);
    let px = ex, py = ey, slope = ex > x ? far / (ex - x) : Infinity;
    for (let i = 0; i < n; i += 2) {
      const dx = out[i] - x, dy = (out[i + 1] - y) * side;
      if (!(dx > 0) || dy < 0 || dy > far || dx * far > (wall - x) * (far - dy) + (ex - x) * dy) continue;      // out of the triangle: hole, wall, end
      if (dy / dx < slope || (dy / dx === slope && out[i] < px)) { slope = dy / dx; px = out[i]; py = out[i + 1]; }
    }
    // earlier cuts pass twice by a corner: the pass that has the hole on its inner side
    const turn = (ax, ay, bx, by, cx, cy) => (bx - ax) * (cy - ay) - (by - ay) * (cx - ax);
    let v = -1;
    for (let i = 0; i < n; i += 2) if (out[i] === px && out[i + 1] === py) {
      const a = (i + n - 2) % n, c = (i + 2) % n, before = turn(out[a], out[a + 1], px, py, x, y) >= 0, after = turn(px, py, out[c], out[c + 1], x, y) >= 0;
      if (v < 0 || (turn(out[a], out[a + 1], px, py, out[c], out[c + 1]) > 0 ? before && after : before || after)) v = i;
    }
    out = [...out.slice(0, v + 2), ...hole.slice(k), ...hole.slice(0, k + 2), px, py, ...out.slice(v + 2)];
  }
  return out;
}

/** The triangles of a simple polygon (x0, y0, x1, y1..., either way round), as indices of its points, by cutting ears; all turn from x towards y. */
export function triangulate(ring) {
  const left = Array.from({ length: ring.length >> 1 }, (_, k) => k), out = [];
  if (twice(ring) < 0) left.reverse();
  const turn = (a, b, c) => (ring[2 * b] - ring[2 * a]) * (ring[2 * c + 1] - ring[2 * a + 1]) - (ring[2 * b + 1] - ring[2 * a + 1]) * (ring[2 * c] - ring[2 * a]);
  const same = (a, b) => ring[2 * a] === ring[2 * b] && ring[2 * a + 1] === ring[2 * b + 1];
  for (let i = 0, idle = 0; left.length > 2 && idle <= 2 * left.length;) {
    const n = left.length, a = left[(i + n - 1) % n], b = left[i % n], c = left[(i + 1) % n], bend = turn(a, b, c);
    // an ear holds no other corner of the ring; after a whole round without one (a ring that crosses itself) any convex corner goes
    const ear = bend > 0 && (idle > n || !left.some((p, k) => {
      if (p === a || p === b || p === c || turn(a, b, p) < 0 || turn(b, c, p) < 0 || turn(c, a, p) < 0) return false;
      const q = left[(k + n - 1) % n], r = left[(k + 1) % n], at = same(p, a) ? [c, a, b] : same(p, b) ? [a, b, c] : same(p, c) ? [b, c, a] : null;
      return at ? [q, r].some((e) => turn(at[0], at[1], e) > 0 && turn(at[1], at[2], e) > 0) : turn(q, p, r) <= 0;     // where two rings touch: the one whose side runs into the ear
    }));
    if (ear) out.push(a, b, c);
    if (ear || bend === 0) { left.splice(i % n, 1); idle = 0; } else idle++;
    i = (i + 1) % left.length;
  }
  return Uint16Array.from(out);
}
