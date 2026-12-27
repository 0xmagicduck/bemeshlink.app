import { footprints, KINDS, LAND, landMask, lanes, pierced, plant, readTile, triangulate } from "./tiles";

// ---------------------------------------------------------------- a tile written by hand
type Value = string | number | boolean;
type Feature = { type: 1 | 2 | 3; tags: Record<string, Value>; rings: number[][] };
const varint = (n: number) => { const out = []; while (n > 127) { out.push((n % 128) + 128); n = Math.floor(n / 128); } return [...out, n]; };
const block = (field: number, bytes: ArrayLike<number>) => [...varint(field * 8 + 2), ...varint(bytes.length), ...Array.from(bytes)];
const text = (s: string) => new TextEncoder().encode(s);
const zigzag = (n: number) => varint(n < 0 ? -2 * n - 1 : 2 * n);
const value = (v: Value) => (typeof v === "string" ? block(1, text(v)) : typeof v === "boolean" ? [56, +v] : Number.isInteger(v) ? [48, ...zigzag(v)] : [25, ...new Uint8Array(new Float64Array([v]).buffer)]);
function encode(layers: Record<string, Feature[]>, extent = 4096) {
  return Uint8Array.from(Object.entries(layers).flatMap(([name, features]) => {
    const keys: string[] = [], values: Value[] = [];
    const index = <T,>(list: T[], x: T) => { if (!list.includes(x)) list.push(x); return list.indexOf(x); };
    const body = features.flatMap(({ type, tags, rings }) => {
      let x = 0, y = 0;
      const shape = rings.flatMap((ring) => {
        const step = (k: number) => { const out = [...zigzag(ring[k] - x), ...zigzag(ring[k + 1] - y)]; x = ring[k]; y = ring[k + 1]; return out; };
        const rest = ring.length / 2 - 1;
        return [9, ...step(0), ...(rest ? varint(rest * 8 + 2) : []), ...Array.from({ length: rest }, (_, k) => step(2 * k + 2)).flat(), ...(type === 3 ? [15] : [])];
      });
      return block(2, [...block(2, Object.entries(tags).flatMap(([k, v]) => [...varint(index(keys, k)), ...varint(index(values, v))])), 24, type, ...block(4, shape)]);
    });
    // the features come before the keys and values they point to, and a field nobody knows lies between
    return block(3, [...block(1, text(name)), ...body, ...block(99, [1, 2, 3]), ...keys.flatMap((k) => block(3, text(k))), ...values.flatMap((v) => block(4, value(v))), 40, ...varint(extent), 120, 2]);
  }));
}
const area = (kind: string, ...rings: number[][]): Feature => ({ type: 3, tags: { kind }, rings });
const way = (kind: string, ring: number[], tags = {}): Feature => ({ type: 2, tags: { kind, ...tags }, rings: [ring] });
const box = (x0: number, y0: number, x1: number, y1: number) => [x0, y0, x1, y0, x1, y1, x0, y1];     // clockwise on the screen: an outer ring
const hole = (x0: number, y0: number, x1: number, y1: number) => [x0, y0, x0, y1, x1, y1, x1, y0];
const ALL = ["landcover", "landuse", "water", "roads", "buildings"];
const read = (layers: Record<string, Feature[]>, extent?: number) => readTile(encode(layers, extent), ALL);
const mask = (layers: Record<string, Feature[]>, z = 14, size = 256) => landMask(read(layers), size, z);
const cell = (m: Uint8Array, x: number, y: number) => m[Math.floor(y / 16) * 256 + Math.floor(x / 16)];     // of a point of the tile
const WHOLE = box(-128, -128, 4224, 4224);
const HERE = { z: 14, x: 8389, y: 5495 };

// ---------------------------------------------------------------- reading
test("a tile gives the asked layers with their tags and rings", () => {
  const bytes = encode({ water: [way("river", [0, 0, -64, 5000, 7, 8], { layer: -1, "name:fr": "La Senne" })], places: [{ type: 1, tags: { kind: "city" }, rings: [[5, 6]] }],
    buildings: [{ type: 3, tags: { kind: "building", height: 12.5 }, rings: [box(0, 0, 9, 9), hole(2, 2, 4, 4)] }] });
  const tile = readTile(bytes, ["water", "buildings"]);
  expect(Object.keys(tile)).toEqual(["water", "buildings"]);
  expect(tile.water).toEqual({ extent: 4096, features: [{ type: 2, tags: { kind: "river", layer: -1 }, rings: [Int32Array.of(0, 0, -64, 5000, 7, 8)] }] });
  expect(tile.buildings.features[0]).toEqual({ type: 3, tags: { kind: "building", height: 12.5 }, rings: [Int32Array.from(box(0, 0, 9, 9)), Int32Array.from(hole(2, 2, 4, 4))] });
  const at = new Uint8Array(bytes.length + 7); at.set(bytes, 7);
  expect(readTile(at.subarray(7), ["water", "buildings"])).toEqual(tile);     // a view into a larger buffer
  expect(readTile(new Uint8Array(), ALL)).toEqual({});
});

test("what is not a tile is refused, and never read for ever", () => {
  for (const bytes of [[255], Array(40).fill(255), [26, 200, 1], [27, 0], Array.from(text("<html><body>404</body></html>"))]) expect(() => readTile(Uint8Array.from(bytes), ALL)).toThrow();
  const good = encode({ landuse: [area("forest", WHOLE)], buildings: [area("building", box(0, 0, 60, 60))] });
  expect(() => readTile(good.subarray(0, good.length - 3), ALL)).toThrow("not a vector tile");
  expect(() => read({ water: [way("river", [0, 0, 1e8, 0])] })).toThrow("not a vector tile");
  for (let k = 0; k < good.length; k++) for (const b of [0, 127, 255]) {
    const bytes = good.slice(); bytes[k] = b;
    try { landMask(readTile(bytes, ALL)); } catch (error) { expect((error as Error).message).toBe("tiles: not a vector tile"); }
  }
});

// ---------------------------------------------------------------- the ground
test("each cell takes the class of its ground, the most precise one on top", () => {
  const m = mask({
    landcover: [area("farmland", WHOLE)],
    landuse: [area("park", box(1000, 1000, 2000, 2000)), area("nature_reserve", WHOLE), area("residential", box(0, 0, 2048, 2048)), area("forest", box(2048, 0, 4096, 1024)), area("industrial", box(0, 3000, 500, 4096)), area("meadow", box(3000, 3000, 4096, 4096))],
    water: [area("water", box(1400, 1400, 1600, 1600)), way("canal", [2100, 2100, 2100, 4000]), way("river", [2500, 2100, 2500, 4000], { layer: -1 })],
    roads: [way("minor_road", [0, 500, 4096, 500]), way("highway", [600, 2100, 600, 4096]), way("path", [100, 0, 100, 400]), way("minor_road", [0, 700, 4096, 700], { is_tunnel: true })],
    buildings: [area("building", box(200, 200, 300, 300))],
  });
  const at = (x: number, y: number) => cell(m, x, y);
  expect([at(800, 800), at(1200, 1200), at(1500, 1500), at(3000, 200), at(100, 3500), at(3500, 3500), at(1000, 2500)]).toEqual([LAND.TOWN, LAND.GRASS, LAND.WATER, LAND.WOOD, LAND.WORKS, LAND.MEADOW, LAND.FIELD]);
  expect([at(800, 500), at(3000, 500), at(616, 3000), at(584, 3000), at(250, 250), at(2100, 3000)]).toEqual([LAND.ROAD, LAND.ROAD, LAND.ROAD, LAND.ROAD, LAND.BUILDING, LAND.WATER]);
  expect([at(100, 200), at(2500, 3000), at(3000, 700)]).toEqual([LAND.TOWN, LAND.FIELD, LAND.WOOD]);      // a path, a river under the city, a tunnel
});

test("streets and buildings wait for zoom 13, main roads for zoom 10", () => {
  const layers = { roads: [way("minor_road", [0, 500, 4096, 500]), way("major_road", [0, 900, 4096, 900]), way("highway", [0, 1300, 4096, 1300])], buildings: [area("building", box(0, 2000, 500, 2500))] };
  const seen = (z: number) => { const m = mask(layers, z); return [500, 900, 1300, 2200].map((y) => cell(m, 100, y)); };
  expect(seen(13)).toEqual([LAND.ROAD, LAND.ROAD, LAND.ROAD, LAND.BUILDING]);
  expect(seen(12)).toEqual([0, LAND.ROAD, LAND.ROAD, 0]);
  expect(seen(9)).toEqual([0, 0, LAND.ROAD, 0]);
});

test("rings joined in one feature keep their holes, their overlaps and their exact surface", () => {
  const m = mask({ landuse: [area("forest", box(0, 0, 2048, 2048), hole(512, 512, 1024, 1024), box(1536, 0, 3072, 2048), box(640, 640, 768, 768))] });
  const at = (x: number, y: number) => cell(m, x, y);
  expect([at(100, 100), at(600, 600), at(700, 700), at(1800, 100), at(3000, 100), at(3100, 100)]).toEqual([LAND.WOOD, 0, LAND.WOOD, LAND.WOOD, LAND.WOOD, 0]);
  expect(m.filter((c) => c === LAND.WOOD).length).toBe((3072 * 2048 - 512 * 512 + 128 * 128) / 256);
  // a slope, half in the buffer: half the cells, row 0 being the north
  const slope = mask({ water: [area("ocean", [-128, -128, 4224, -128, -128, 4224])] });
  expect(slope.filter((c) => c).length / 65536).toBeCloseTo(0.5, 1);
  expect([cell(slope, 10, 10), cell(slope, 4000, 4000)]).toEqual([LAND.WATER, 0]);
});

// ---------------------------------------------------------------- planting
type Planted = ReturnType<typeof plant>;
test("the pieces of a line are joined end to end, and only what runs in the open is kept", () => {
  const rail = { kind_detail: "rail" };
  const got = lanes(read({
    roads: [way("rail", [2048, 0, 4096, 0], rail), way("rail", [0, 0, 1024, 0], rail), way("rail", [1024, 0, 2048, 0], rail), way("rail", [1024, 0, 1024, 900], rail),
      way("rail", [0, 50, 4096, 50], { ...rail, is_tunnel: true }), way("rail", [0, 60, 4096, 60], { kind_detail: "tram" }), way("highway", [0, 9, 9, 9], { kind_detail: "motorway_link" }),
      way("highway", [0, 100, 512, 100], { kind_detail: "motorway" }), way("minor_road", [0, 7, 7, 7]), way("path", [0, 200, 2048, 200], { kind_detail: "cycleway" })],
    water: [way("canal", [0, 300, 0, 4096]), way("river", [9, 0, 9, 4096], { layer: -1 }), way("stream", [5, 0, 5, 4096])],
  }));
  expect(got.map((l) => [l.way, l.points.map((v: number) => v * 4096), l.long * 4096])).toEqual([
    ["rail", [0, 0, 1024, 0, 2048, 0, 4096, 0], 4096],          // straight on at the junction
    ["rail", [1024, 0, 1024, 900], 900],
    ["motorway", [0, 100, 512, 100], 512],
    ["bike", [0, 200, 2048, 200], 2048],
    ["boat", [0, 300, 0, 4096], 3796],
  ]);
  const ring = lanes(read({ roads: [way("rail", [0, 0, 100, 10, 200, 0], rail), way("rail", [200, 0, 300, 10, 0, 0], rail)] }));
  expect(ring.length).toBeLessThanOrEqual(2);                    // a loop ends
  expect(lanes(read({}))).toEqual([]);
  expect(lanes(read({ roads: Array.from({ length: 30 }, (_, k) => way("highway", [0, 9 * k, 10 + k, 9 * k])) }), 5).map((l) => Math.round(l.long * 4096))).toEqual([39, 38, 37, 36, 35]);
});

const tally = (p: Planted) => Object.fromEntries(KINDS.map((kind, k) => [kind, p.starts[k + 1] - p.starts[k]]));
const full = (land: number) => new Uint8Array(65536).fill(land);
const sixteen = (from: typeof HERE) => Array.from({ length: 16 }, (_, k) => ({ z: from.z + 2, x: from.x * 4 + (k % 4), y: from.y * 4 + (k >> 2) }));
const sum = (all: Planted[]) => all.map(tally).reduce((a, b) => Object.fromEntries(KINDS.map((k) => [k, a[k] + b[k]])));

test("a place holds the same thing whichever tile its mask came from", () => {
  const parent = { z: 13, x: HERE.x >> 1, y: HERE.y >> 1 }, at = { z: 15, x: HERE.x * 2 + 1, y: HERE.y * 2 };
  const first = plant(full(LAND.WOOD), { size: 256, from: HERE, at });
  expect(first.count).toBeGreaterThan(300);
  expect(plant(full(LAND.WOOD), { size: 256, from: parent, at })).toEqual(first);
  expect(plant(full(LAND.WOOD), { size: 256, from: at, at })).toEqual(first);
  expect(plant(full(LAND.WOOD), { size: 256, from: HERE, at: { ...at, x: at.x - 1 } })).not.toEqual(first);
});

test("a tile inside another reads its own part of the mask", () => {
  const m = mask({ landuse: [area("forest", box(1024, 2048, 2048, 3072))] });      // the second column, third row, of four
  const counts = sixteen(HERE).map((at) => plant(m, { size: 256, from: HERE, at }).starts[4]);
  expect(counts[9]).toBeGreaterThan(300);
  expect(Math.max(...counts.filter((_, k) => k !== 9))).toBeLessThan(80);
  const p = plant(m, { size: 256, from: HERE, at: HERE });      // and v goes south
  const inside = Array.from(p.u, (u, i) => u > 0.25 && u < 0.5 && p.v[i] > 0.5 && p.v[i] < 0.75).filter(Boolean).length;
  expect(inside).toBeGreaterThan(20);
});

test("the columns are sorted by kind and within their bounds", () => {
  const p = plant(mask({ landuse: [area("residential", box(0, 0, 2048, 4096)), area("forest", box(2048, 0, 4096, 4096))] }), { size: 256, from: HERE, at: HERE });
  expect(p.starts[KINDS.length]).toBe(p.count);
  for (let i = 0; i < p.count; i++) {
    expect(i >= p.starts[p.kind[i]] && i < p.starts[p.kind[i] + 1]).toBe(true);
    expect(p.u[i] > 0 && p.u[i] < 1 && p.v[i] > 0 && p.v[i] < 1 && p.size[i] >= 0.75 && p.size[i] <= 1.3 && p.seed[i] >= 0 && p.seed[i] < 1).toBe(true);
  }
});

test("each ground has its own things", () => {
  const near = (land: number, options = {}) => sum(sixteen(HERE).map((at) => plant(full(land), { size: 256, from: HERE, at, ...options })));
  const far = (land: number) => sum(sixteen({ ...HERE, z: 12 }).map((at) => plant(full(land), { size: 256, from: { ...HERE, z: 12 }, at })));
  const places = 16 * 24 * 24, trees = (t: Record<string, number>) => t.oak + t.poplar + t.fir + t.bush, built = (t: Record<string, number>) => t.house + t.row + t.farm + t.tower;
  const wood = near(LAND.WOOD, { fir: 0.5 });
  expect(trees(wood) / places).toBeGreaterThan(0.7);
  expect(wood.fir / trees(wood)).toBeCloseTo(0.5, 1);
  expect(near(LAND.WOOD, { fir: 0 }).fir).toBe(0);
  expect(trees(near(LAND.FIELD)) / places).toBeLessThan(0.15);
  expect(trees(near(LAND.FIELD))).toBeGreaterThan(50);
  expect(near(LAND.MEADOW).cow).toBeGreaterThan(50);
  expect([near(LAND.GRASS).cow, near(LAND.FIELD).cow, far(LAND.MEADOW).cow]).toEqual([0, 0, 0]);
  expect(far(LAND.TOWN).house + far(LAND.TOWN).row).toBeGreaterThan(0.35 * places);
  expect(trees(far(LAND.TOWN))).toBeGreaterThan(100);
  expect(far(LAND.WORKS).tower).toBeGreaterThan(100);
  expect([near(LAND.TOWN), near(LAND.WORKS), far(LAND.WOOD), far(LAND.FIELD)].map(built)).toEqual([0, 0, 0, 0]);
  for (const land of [LAND.WATER, LAND.ROAD, LAND.BUILDING]) expect([near(land), far(land)].map((t) => trees(t) + built(t) + t.cow)).toEqual([0, 0]);
});

test("nothing stands on water, a road, a building or where it must stay clear, and houses keep off the banks", () => {
  const m = mask({ landuse: [area("residential", box(0, 0, 4096, 2048)), area("forest", box(0, 2048, 4096, 4096))], water: [way("river", [0, 300, 4096, 3700])],
    roads: [way("major_road", [0, 3000, 4096, 100])], buildings: [area("building", box(1000, 1000, 1500, 1500))] });
  const clear = (u: number, v: number) => Math.hypot(u - 0.75, v - 0.75) < 0.1;
  const p = plant(m, { size: 256, from: HERE, at: HERE, dense: 64, clear });
  expect(p.count).toBeGreaterThan(1000);
  for (let i = 0; i < p.count; i++) {
    const x = Math.floor(p.u[i] * 256), y = Math.floor(p.v[i] * 256);
    expect([LAND.WATER, LAND.ROAD, LAND.BUILDING]).not.toContain(m[y * 256 + x]);
    expect(clear(p.u[i], p.v[i])).toBe(false);
    if (p.kind[i] >= KINDS.indexOf("house")) for (let b = -2; b <= 2; b++) for (let a = -2; a <= 2; a++) if (y + b >= 0 && y + b < 256 && x + a >= 0 && x + a < 256) expect(m[(y + b) * 256 + x + a]).not.toBe(LAND.WATER);
  }
});

// ---------------------------------------------------------------- the real buildings
const FINE = 2 ** 20;      // an extent this fine keeps the corners of a house within 2 mm
const METRE = FINE / (40075016.686 / 2 ** 14 / Math.cosh(Math.PI * (1 - (2 * (HERE.y + 0.5)) / 2 ** 14)));      // units of the tile
/** A ring in metres from the middle of the tile, turned from east towards south. */
const drawn = (points: number[], turn = 0, x = 0, y = 0) => points.map((_, i) => {
  const a = points[i - (i % 2)], b = points[i - (i % 2) + 1], c = Math.cos(turn), s = Math.sin(turn);
  return Math.round(FINE / 2 + (i % 2 ? y + a * s + b * c : x + a * c - b * s) * METRE);
});
const built = (rings: number[][], tags = {}, options = {}) => footprints(read({ buildings: [{ type: 3, tags: { kind: "building", ...tags }, rings }] }, FINE), { from: HERE, at: HERE, ...options });

test("a small rectangle is a house with its place, direction and size", () => {
  for (const turn of [0, 0.4, Math.PI / 2, 2.5]) {
    const { houses: [house], blocks } = built([drawn(box(-7, -4, 7, 4), turn, 100, -50)], { height: 6 });
    expect(blocks).toEqual([]);
    expect(Math.abs(house.long / 14 - 1)).toBeLessThan(0.01);
    expect(Math.abs(house.broad / 8 - 1)).toBeLessThan(0.01);
    expect(house.turn).toBeCloseTo(turn, 2);
    expect(house.u).toBeCloseTo(0.5 + (100 * METRE) / FINE, 4);
    expect(house.v).toBeCloseTo(0.5 - (50 * METRE) / FINE, 4);
    expect([house.height, house.attached]).toEqual([6, false]);
  }
});

test("what is not a small rectangle is a block with its courtyards, without its needless points; a shed is nothing", () => {
  const corner = [0, 0, 15, 0, 15, 5, 5, 5, 5, 15, 0, 15];
  const { houses, blocks } = built([drawn(corner), drawn(box(100, 0, 105, 5)), drawn([200, 0, 220, 0, 240, 0.1, 240, 0.2, 240, 30, 200, 30, 200, 15]), drawn(hole(210, 10, 220, 20)), drawn([300, 0, 320, 0, 340, 0.1, 340, 0.2, 340, 25, 300, 25, 300, 15])]);
  expect(houses).toEqual([]);
  expect(blocks.map((b) => b.ring.length / 2)).toEqual([5, 4, 6]);      // the largest first; one with a courtyard keeps every point that is off the line
  expect(blocks[0].area / 1200).toBeCloseTo(1, 1);
  expect(blocks[2].area).toBeCloseTo(125, 0);
  expect(blocks[2].height).toBeNull();
  expect(blocks.map((b) => b.holes.length)).toEqual([1, 0, 0]);         // a hole belongs to the outline before it
  expect(blocks[0].holes[0].length / 2).toBe(4);
});

test("two houses that share a wall say so, a detached one does not, and the parts of a building are left out", () => {
  const { houses } = built([drawn(box(0, 0, 8, 10)), drawn(box(8, 0, 16, 10)), drawn(box(30, 0, 38, 10))]);
  expect(houses.map((h) => h.attached)).toEqual([true, true, false]);
  expect(built([drawn(box(0, 0, 8, 10))], { kind: "building_part" }).houses).toEqual([]);
  expect(footprints({}, { from: HERE, at: HERE })).toEqual({ houses: [], blocks: [] });
});

test("a building belongs to the one tile that holds its middle, and the tiles inside share those of their parent", () => {
  const middle = FINE / 2 / METRE;
  expect(built([drawn(box(middle - 9, 0, middle + 5, 9))]).houses).toHaveLength(1);
  expect(built([drawn(box(middle - 5, 0, middle + 9, 9))]).houses).toHaveLength(0);
  const rings = Array.from({ length: 300 }, (_, k) => drawn(box(0, 0, 9, 9 + (k % 40)), k, 60 * (k % 20) - 600, 60 * Math.floor(k / 20) - 450)), whole = built(rings);
  const parts = sixteen(HERE).map((at) => built(rings, {}, { at }));
  expect(whole.houses.length + whole.blocks.length).toBe(300);
  expect(parts.reduce((n, p) => n + p.houses.length, 0)).toBe(whole.houses.length);
  expect(parts.reduce((n, p) => n + p.blocks.length, 0)).toBe(whole.blocks.length);
  for (const { houses } of parts) for (const h of houses) expect(h.u >= 0 && h.u < 1 && h.v >= 0 && h.v < 1).toBe(true);
});

test("above the most allowed, the largest blocks and always the same houses remain", () => {
  const rings = Array.from({ length: 200 }, (_, k) => drawn(k < 60 ? box(0, 0, 20, 20 + k) : box(0, 0, 9, 9), 0, 60 * (k % 20) - 600, 90 * Math.floor(k / 20) - 450));
  const few = built(rings, {}, { most: 100 });
  expect([few.houses.length, few.blocks.length]).toEqual([50, 50]);
  expect(Math.min(...few.blocks.map((b) => b.area))).toBeGreaterThan(20 * 29);
  expect(built(rings.slice().reverse(), {}, { most: 100 }).houses.map((h) => h.u)).toEqual(few.houses.map((h) => h.u));
  expect(built(rings, {}, { most: 180 }).houses).toHaveLength(120);
});

// ---------------------------------------------------------------- triangles
const surface = (ring: ArrayLike<number>, order: ArrayLike<number>) => {
  let whole = 0, sum = 0;
  for (let i = 0, j = ring.length - 2; i < ring.length; j = i, i += 2) whole += ring[j] * ring[i + 1] - ring[i] * ring[j + 1];
  for (let k = 0; k < order.length; k += 3) {
    const [ax, ay, bx, by, cx, cy] = [0, 1, 2].flatMap((n) => [ring[2 * order[k + n]], ring[2 * order[k + n] + 1]]), twice = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax);
    expect(twice).toBeGreaterThan(0);
    sum += twice;
  }
  return [Math.abs(whole) / 2, sum / 2];
};

test("the triangles of a ring cover it, whatever its shape", () => {
  const comb = [0, 0, 100, 0, ...Array.from({ length: 50 }, (_, k) => [99 - 2 * k, 10, 98 - 2 * k, 1]).flat()];
  const star = Array.from({ length: 200 }, (_, k) => (1 + (k % 2)) * (k % 2 ? 1 : 0.4)).flatMap((r, k) => [r * Math.cos((k * Math.PI) / 100), r * Math.sin((k * Math.PI) / 100)]);
  const shapes = [[0, 0, 1, 0, 0, 1], [0, 0, 4, 0, 4, 4, 2, 1, 0, 4], [0, 0, 2, 0, 2, 0, 4, 0, 4, 4, 4, 2, 4, 4, 0, 4, 0, 2], comb, star];
  for (const ring of shapes) for (const way of [ring, Array.from({ length: ring.length / 2 }, (_, k) => ring.slice(ring.length - 2 * k - 2, ring.length - 2 * k)).flat()]) {
    const order = triangulate(Float32Array.from(way)), [whole, covered] = surface(Float32Array.from(way), order);
    expect(covered / whole).toBeCloseTo(1, 6);
    expect(order.length).toBeLessThanOrEqual(3 * (ring.length / 2 - 2));
  }
});

test("courtyards are cut out of a roof, wherever they stand", () => {
  const box = (x: number, y: number, wide = 6) => [x, y, x, y + wide, x + wide, y + wide, x + wide, y];       // the other way round
  const outline = [0, 0, 100, 0, 100, 60, 70, 60, 60, 30, 55, 60, 0, 60], wells = [box(10, 10), box(30, 10), box(50, 10), box(80, 10), box(10, 40), box(30, 41, 3), box(40, 38, 9), [70, 20, 65, 25, 75, 28]];
  const area = (ring: number[]) => Math.abs(surface(ring, [])[0]);
  for (const holes of [[], wells.slice(0, 1), wells.slice(0, 4), wells, wells.toReversed()]) {
    const roof = pierced(outline, holes), order = triangulate(roof), [, covered] = surface(roof, order);
    expect(roof.length).toBe(outline.length + holes.reduce((n, h) => n + h.length + 4, 0));
    expect(covered).toBeCloseTo(area(outline) - holes.reduce((n, h) => n + area(h), 0), 6);
    for (let k = 0; k < order.length; k += 3) {
      const [x, y] = [0, 1].map((c) => (roof[2 * order[k] + c] + roof[2 * order[k + 1] + c] + roof[2 * order[k + 2] + c]) / 3);
      for (const [a, b, , top, right] of holes.slice(0, 7)) if (holes.length < 8 || holes === wells) expect(x > a && x < right && y > b && y < top).toBe(false);
    }
  }
  expect(pierced(outline, [box(200, 10)])).toEqual(outline);     // a hole outside is none
  // level with the corner due east; touching the outline at a corner (a block of Belgium); a cut that carries on a wall
  for (const [ring, well] of [[[0, 0, 60, 0, 40, 10, 100, 50, 0, 100], [50, 50, 20, 40, 20, 60]], [[62, 74, 50, 66, 40, 80, 0, 53, 42, 0, 86, 41], [45, 20, 23, 48, 50, 66, 70, 38, 54, 24]], [[0, 0, 15, 5, 19, 13, 16, 12, 17, 14, 20, 15, 21, 17, 6, 12], [9, 8, 6, 7, 7, 9, 10, 10]]]) {
    const roof = pierced(ring, [well]);
    expect(surface(roof, triangulate(roof))[1]).toBeCloseTo(area(ring) - area(well), 6);
  }
});

test("a ring without a surface, or that crosses itself, ends all the same", () => {
  for (const ring of [[], [1, 1], [0, 0, 1, 1, 2, 2, 3, 3], [5, 5, 5, 5, 5, 5, 5, 5]]) expect(triangulate(ring)).toHaveLength(0);
  expect(triangulate([0, 0, 4, 4, 4, 0, 0, 4]).length).toBeLessThanOrEqual(6);
  expect(triangulate([0, 0, 9, 9, 9, 0, 0, 9, 5, -3, 2, 12]).length).toBeLessThanOrEqual(12);
});
