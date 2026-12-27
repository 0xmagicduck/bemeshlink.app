import { existsSync, readFileSync } from "node:fs";
import { inflateSync } from "node:zlib";
import { MARKS, aloft, insideOf, livingLayer, readMarks, readScenery, skyName } from "./living";

const vendor = "../meshinsight/web/vendor/", raw = (name: string) => new Uint8Array(inflateSync(readFileSync(vendor + name)));
// what the map asks of each file (living.js: TALL, CROSS; sky.js: FEASTS)
const SCENERY = ["oak", "poplar", "fir", "bush", "house", "row", "farm", "tower", "church", "belfry", "mill", "lighthouse", "atomium", "lion", "turbine", "airliner", "prop", "heli", "cloud1", "cloud2", "cloud3"];
const MOVERS = ["goose", "duck", "gull", "car", "truck", "train", "coach", "barge", "cyclist", "balloon", "cow"];
const FESTIVE = ["xmastree", "snowman", "gift", "sleigh", "egg", "rabbit", "bell", "pumpkin", "ghost", "witch", "bats", "nicolas", "flag"];

test.each([["scenery-1.bin", SCENERY, 230_000], ["festive-1.bin", FESTIVE, 125_000], ["movers-1.bin", MOVERS, 115_000]] as const)("the models of %s are read as Blender wrote them", (name, wanted, most) => {
  expect(existsSync(vendor + name)).toBe(true);
  expect(readFileSync(vendor + name).length).toBeLessThan(most);
  const { models, vertices, order } = readScenery(raw(name));
  expect(Object.keys(models)).toEqual(expect.arrayContaining([...wanted]));
  for (const m of Object.values(models) as { vertex: number; index: number; count: number; height: number }[]) {
    expect(m.vertex % 16).toBe(0);
    expect(m.vertex).toBeLessThan(vertices.length);
    expect(m.index + 2 * m.count).toBeLessThanOrEqual(order.length);
    expect(m.height).toBeGreaterThan(0);
  }
});

test("the joints of a model are read with it, and a broken one is refused", () => {
  const models = readScenery(raw("movers-1.bin")).models as Record<string, { joints?: Float32Array }>;
  for (const kind of ["goose", "duck", "gull", "cyclist", "cow"]) expect(models[kind].joints).toHaveLength(192);
  const swing = models.duck.joints!;
  expect(Math.max(...Array.from({ length: 16 }, (_, k) => Math.hypot(...swing.subarray(12 * k + 4, 12 * k + 7))))).toBeGreaterThan(0.2);       // its wings do beat
  const broken = (at: number, value: number) => { const b = raw("movers-1.bin"); new DataView(b.buffer, b.byteOffset).setUint16(b.length - 52 + at, value, true); return () => readScenery(b); };
  expect(broken(0, 99)).toThrow("broken");
  expect(broken(2, 17)).toThrow("broken");
  expect(broken(6, 0x7f80)).toThrow("broken");                                     // an endless pivot
});

test("a file that is not whole is refused", () => {
  const broken = (change: (b: Uint8Array) => Uint8Array | void) => { const b = raw("scenery-1.bin"); return () => readScenery(change(b) || b); };
  expect(broken(() => new Uint8Array(4))).toThrow("not a file");
  expect(broken((b) => { b[0] = 0; })).toThrow("not a file");
  expect(broken((b) => b.slice(0, -6))).toThrow("broken");
  expect(broken((b) => { b.fill(255, b.length - 2); })).toThrow("broken");
  expect(() => readMarks(raw("landmarks-1.bin").slice(0, -1))).toThrow("broken");
  expect(() => readMarks(new Uint8Array(40))).toThrow("not a file");
});

test("the landmarks stand where they stand", () => {
  const marks = readMarks(raw("landmarks-1.bin")), only = (kind: string) => marks.filter((m) => m.kind === kind);
  expect(new Set(marks.map((m) => m.kind))).toEqual(new Set(MARKS));
  expect(only("atomium")).toHaveLength(1);
  expect(only("atomium")[0].lat).toBeCloseTo(50.8949, 3);
  expect(only("atomium")[0].lon).toBeCloseTo(4.3415, 3);
  expect(only("lion")[0].lat).toBeCloseTo(50.678, 2);
});

test("inside the country is told ring by ring, holes and exclaves included", () => {
  const square = (s: number, w: number, d: number): [number, number][] => [[s, w], [s, w + d], [s + d, w + d], [s + d, w]], inside = insideOf([square(50, 4, 1), square(50.4, 4.4, 0.2), square(51.5, 5, 0.1)]);
  expect(inside(50.2, 4.2)).toBe(true);
  expect(inside(50.5, 4.5)).toBe(false);       // the hole
  expect(inside(51.55, 5.05)).toBe(true);
  expect(inside(51.2, 4.5)).toBe(false);
  expect(insideOf([])(50, 4)).toBe(false);
});

test("what flies is true to height near the ground and never leaves the view", () => {
  expect(aloft(0, 1)).toBe(0);
  expect(aloft(10, 0.1)).toBeCloseTo(1, 1);
  expect(aloft(12000, 1)).toBeLessThanOrEqual(210);
  expect(aloft(12000, 0.01)).toBeGreaterThan(aloft(3000, 0.01));
});

test("each weather code has its word", () => {
  const says = (code: number) => skyName(code, (s: string) => s);
  expect([0, 2, 3, 45, 53, 63, 73, 81, 86, 95].map(says)).toEqual(["Clear sky", "Partly cloudy", "Overcast", "Fog", "Drizzle", "Rain", "Snow", "Rain", "Snow", "Thunderstorm"]);
});

// the scenery on a map without a screen, at noon on a summer's day; `lost`: a file the server does not have
function landscape({ sky, lost = "", still = false }: { sky: (near: string) => Promise<unknown>; lost?: string; still?: boolean }) {
  vi.useFakeTimers({ now: Date.UTC(2026, 6, 14, 11), toFake: ["Date", "performance", "setInterval", "clearInterval"] });
  document.documentElement.dataset.mapAssets = JSON.stringify(Object.fromEntries(["scenery", "movers", "landmarks"].map((name) => [name, name])));
  vi.stubGlobal("fetch", async (name: string) => (name === lost ? new Response("", { status: 404 }) : new Response(readFileSync(`${vendor}${name}-1.bin`))));
  const canvas = { width: 800, height: 600, clientWidth: 800, clientHeight: 600 };
  const gl = new Proxy({}, { get: (_, k: string) => (k === "canvas" ? canvas : k === "getProgramParameter" ? (__: unknown, what: unknown) => (what === "LINK_STATUS" ? true : 0) : k === "getParameter" ? () => [0, 0, 800, 600] : /^[A-Z0-9_]+$/.test(k) ? k : () => ({})) });
  const map = { x: 33, zoom: 6, lat: 50.8, terrain: null, getZoom: () => map.zoom, getCenter: () => ({ lng: 4.5, lat: map.lat }), getPitch: () => 50, getBearing: () => 0, getLayer: () => null, setSky() {}, on() {}, off() {}, triggerRepaint: vi.fn(), coveringTiles: () => [{ canonical: { z: 6, x: map.x, y: 21 } }] };
  const box = document.createElement("div"), asked = vi.fn(sky);
  const layer = livingLayer({ ground: null, lift: () => 1, rise: () => 0, time: () => (still ? -1 : performance.now() / 1000), size: () => 1, dark: false, tile: async (z: number) => (z === 10 ? names : null), nodes: [], outline: [[[49, 2], [49, 7], [52, 7], [52, 2]]], shown: () => true, charted: () => true, sky: asked, box, tr: (s: string) => s, locale: "en" } as never);
  layer.onAdd(map as never, gl as never);
  const frames = (n: number) => { for (let i = 0; i < n; i++) { vi.advanceTimersByTime(100); layer.under.render(gl, { modelViewProjectionMatrix: Array.from({ length: 16 }, (_, k) => (k % 5 ? 0 : 1)) } as never); layer.render(); } };
  return { layer, map, box, asked, frames, close: () => { layer.onRemove(); vi.useRealTimers(); } };
}
/** A tile that holds one town in its middle. */
const block = (field: number, body: string | number[]): number[] => { const bytes = typeof body === "string" ? [...new TextEncoder().encode(body)] : body; return [(field << 3) | 2, bytes.length, ...bytes]; };
const names = Uint8Array.from(block(3, [...block(1, "places"), ...block(2, [...block(2, [0, 0, 1, 1]), 0x18, 1, ...block(4, [9, 0x80, 0x20, 0x80, 0x20])]), ...block(3, "name"), ...block(3, "kind_detail"), ...block(4, block(1, "Here")), ...block(4, block(1, "city")), 0x28, 0x80, 0x20])).buffer;
const settle = () => new Promise((ok) => setTimeout(ok, 120));

test("the sky is asked for once however long it takes, and a missing file of models takes nothing else away", async () => {
  const said = vi.spyOn(console, "warn").mockImplementation(() => {});
  const { layer, box, asked, frames, close } = landscape({ sky: () => new Promise(() => {}), lost: "movers" });
  await settle();
  frames(100);
  expect(asked).toHaveBeenCalledTimes(1);
  expect(said.mock.calls.map(([, error]) => String(error))).toEqual(["Error: movers: 404"]);
  expect(layer.light()).not.toBeNull();
  expect(box.querySelectorAll(".atlas-sky:not([hidden])")).toHaveLength(1);
  close();
  expect(box.childElementCount).toBe(0);
  said.mockRestore();
});

test("up close the weather is asked for the place in view, once, and the words name its town", async () => {
  const time = Date.UTC(2026, 6, 14, 11) / 1000, flat = (v: number) => Array(60).fill(v), values = { rain: 0, snow: 0, depth: 0, wind: 9, from: 90, gust: 9, code: 3, fog: 9000, low: 50, mid: 0, high: 0 };
  const country = { time, south: 49.25, west: 2.25, step: 0.5, rows: 6, cols: 10, temp: flat(20), ...Object.fromEntries(Object.entries(values).map(([k, v]) => [k, flat(v)])) };
  const { map, box, asked, frames, close } = landscape({ sky: async (near) => ({ weather: country, aircraft: { time, every: 60, planes: [] }, ...(near ? { near: { time, lat: +near.slice(6, 10), lon: 4.5, temp: 12, ...values } } : {}) }) });
  await settle(); frames(5); await settle();
  expect(asked.mock.calls).toEqual([[""]]);
  expect(box.textContent).toMatch(/· 20\s°C/);
  map.zoom = 11; frames(30); await settle(); frames(30);
  expect(asked.mock.calls).toEqual([[""], ["?near=50.8,4.5"]]);
  expect(box.textContent).toMatch(/· Here\s12\s°C/);
  for (const lat of [50.5, 50.6, 50.7, 51]) { map.lat = lat; frames(9); }       // passed over, less than a second each
  frames(30); await settle();
  expect(asked.mock.calls.slice(2)).toEqual([["?near=51.0,4.5"]]);
  map.zoom = 8; frames(30); await settle();
  expect(asked).toHaveBeenCalledTimes(3);                           // from afar the points of the country do
  close();
});

test("a still map stops drawing once a tile has left, and wakes each minute for the hour", async () => {
  const { map, box, frames, close } = landscape({ sky: async () => ({ weather: null, aircraft: { time: Date.now() / 1000, every: 60, planes: [["ab", 50.8, 4.5, 9000, 90, 200, 0, 0, "BEL1"]] } }), still: true });
  await settle();
  frames(5); await settle();
  map.x = 34;
  frames(20); await settle(); frames(20);
  map.triggerRepaint.mockClear();
  frames(3);
  expect(map.triggerRepaint).not.toHaveBeenCalled();
  expect(box.textContent).toMatch(/· 1\saircraft/);
  vi.advanceTimersByTime(60_000);
  expect(map.triggerRepaint).toHaveBeenCalledTimes(1);
  close();
});
