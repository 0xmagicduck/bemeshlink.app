import { readFileSync } from "node:fs";
import { deflateSync } from "node:zlib";
import { vi } from "vitest";
import { front, readScan, viewer } from "./scanned";

/** A triangle and four bytes of a JPEG, as the server writes them. */
function file(change?: (d: DataView, b: Uint8Array) => void) {
  const b = new Uint8Array(36 + 48 + 6 + 4), d = new DataView(b.buffer);
  b.set(new TextEncoder().encode("BMLOWN")); d.setUint16(6, 1, true); d.setUint16(8, 3, true); d.setUint16(10, 1, true);
  [1.5, 1.5, 0.3, 0.05, 0].forEach((v, k) => d.setFloat32(12 + 4 * k, v, true)); d.setUint32(32, 4, true);
  [0, 1, 2].forEach((v, k) => d.setUint16(84 + 2 * k, v, true)); b.set([0xff, 0xd8, 0xff, 0xd9], 90);
  change?.(d, b);
  return b;
}
test("a scan is read as the server wrote it, and refused when it is not whole", () => {
  const model = readScan(file());
  expect([...model.order]).toEqual([0, 1, 2]);
  expect(model.tip[0]).toBeCloseTo(0.05);
  expect(model.skin).toHaveLength(4);
  expect(() => readScan(file().slice(0, -1))).toThrow("broken");
  expect(() => readScan(new Uint8Array(12))).toThrow("not a model");
  expect(() => readScan(file((d) => d.setUint16(84, 3, true)))).toThrow("broken");
  expect(() => readScan(file((d) => d.setFloat32(12, NaN, true)))).toThrow("broken");
  expect(() => readScan(file((d) => d.setUint16(8, 60000, true)))).toThrow("broken");
  expect(() => readScan(file((d) => d.setUint16(10, 60000, true)))).toThrow("broken");
  expect(() => readScan(file((_, b) => { b[90] = 0x3c; }))).toThrow("broken");      // no JPEG
});

test("a model is first seen from the side that carries the equipment", () => {
  const facing = (x: number, y: number) => front(readScan(file((d) => [[0, 0], [100, 0], [0, 100]].forEach(([w, z], k) => [x + w, y, z].forEach((v, i) => d.setInt16(36 + 16 * k + 2 * i, v, true))))));
  expect(facing(-33, -900)).toBeCloseTo(0, 1);            // it hangs south of its mast: seen from there
  expect(facing(20000, 0)).toBeCloseTo(Math.PI / 2, 1);
});

const packed = readFileSync("../meshinsight/web/vendor/repeater-1.bin");
async function map(n: number, models: () => Record<string, string> | null, scan: (url: string) => Response = () => new Response(deflateSync(file())), refused = "") {
  const { depthLayer } = await vi.importActual<typeof import("./depth")>(`./depth?${Math.random()}`);
  document.documentElement.dataset.mapAssets = JSON.stringify({ repeater: "repeater", models: "models" });
  let latest = ""; const asked: string[] = [], draws: [number, number][] = [], freed: string[] = [];
  vi.stubGlobal("fetch", async (url: string) => { asked.push(url); const m = models(); return url === "repeater" ? new Response(packed) : url === "models" ? (m ? new Response(JSON.stringify({ models: m })) : new Response("", { status: 503 })) : scan(url); });
  const closed = vi.fn();
  vi.stubGlobal("createImageBitmap", async () => ({ width: 1, close: closed }));
  const canvas = { width: 800, height: 600, clientWidth: 800, clientHeight: 600 };
  const gl = new Proxy({} as Record<string, unknown>, { get: (_, k: string) => (k === "canvas" ? canvas : k === "isContextLost" ? () => false : k === "getProgramParameter" ? (__: unknown, what: unknown) => (what === "LINK_STATUS" ? !refused || !latest.includes(refused) : 0) : /^[A-Z0-9_]+$/.test(k) ? k : (...a: unknown[]) => { if (k === "shaderSource") latest = String(a[1]); if (k === "drawElementsInstanced") draws.push([a[1] as number, a[4] as number]); if (k === "deleteTexture") freed.push(k); return k.startsWith("create") ? {} : k === "getAttachedShaders" ? [] : a[a.length - 1]; }) });
  const m = { zoom: 11, getZoom: () => m.zoom, getCenter: () => ({ lng: 4.5, lat: 50.5 }), getPitch: () => 60, getBearing: () => 0, triggerRepaint: vi.fn() };
  const pen = { getImageData: () => ({ data: [0, 0, 0, 255] }), fillRect() {}, drawImage() {} };
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(pen as never);
  const layer = depthLayer({ lift: () => 1, rise: () => 0, time: () => -1, size: () => 1, colours: { arc: "#000", spark: "#000", states: { up: "#0f0" } }, glyph: () => pen, dark: false } as never);
  layer.onAdd(m as never, gl as never);
  layer.set(Array.from({ length: n }, (_, k) => ({ pk: `r${k}`, lon: 4.5 + k * 1e-4, lat: 50.5, ground: 0, height: 5, status: "up", head: false })) as never, []);
  const frame = (zoom: number) => { m.zoom = zoom; draws.length = 0; const world = 512 * 2 ** zoom, x = (4.5 + 180) / 360; layer.render(gl as never, { modelViewProjectionMatrix: [world / 400, 0, 0, 0, 0, 0, 0, 0, 0, world / 300, 0, 0, -x * world / 400, 0, 0, 1] } as never); return [...draws]; };
  const settle = async (zoom = 13) => { for (let i = 0; i < 30; i++) { await new Promise((ok) => setTimeout(ok, 4)); frame(zoom); } return frame(zoom); };
  return { layer, frame, settle, asked, freed, closed };
}
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); delete document.documentElement.dataset.mapAssets; });

test("a scanned repeater keeps the bare mast and shows its own equipment, the others the usual one", async () => {
  const { layer, settle, frame, asked } = await map(3, () => ({ r1: "scan-1", gone: "scan-2" }));
  frame(11);
  expect(asked).toEqual([]);
  expect(await settle()).toEqual([[4344, 2], [1368, 1], [3, 1]]);      // two whole; its mast alone; its scan
  expect(asked.sort()).toEqual(["models", "repeater", "scan-1"]);
  expect(layer.pick({ x: 400, y: 300 - 60 })).toBe("r0");
});
test("no more than 16 scans at a time, and a list that no longer names one takes it down at the next approach", async () => {
  let list = Object.fromEntries(Array.from({ length: 20 }, (_, k) => [`r${k}`, `s${k}`]));
  const { settle, frame, freed, layer } = await map(20, () => list);
  expect((await settle())[0]).toEqual([4344, 4]);
  expect(await settle()).toHaveLength(1 + 2 * 16);
  list = { r0: "s0" };
  frame(11);
  expect(await settle()).toEqual([[4344, 19], [1368, 1], [3, 1]]);
  expect(freed).toHaveLength(15);
  layer.onRemove();
  expect(freed).toHaveLength(17);                 // the last scan, and the symbols
});
test("without the list, or with a broken scan, every repeater keeps the usual equipment", async () => {
  const said = vi.spyOn(console, "warn").mockImplementation(() => {});
  const none = await map(2, () => null);
  expect(await none.settle()).toEqual([[4344, 2]]);
  expect(said).not.toHaveBeenCalled();
  const broken = await map(2, () => ({ r0: "s" }), () => new Response("", { status: 404 }));
  expect(await broken.settle()).toEqual([[4344, 2]]);
  expect(broken.asked.filter((u) => u === "s")).toHaveLength(1);
  expect(said).toHaveBeenCalledTimes(1);
});
test("a scan that arrives after the map is gone is let go", async () => {
  let give = (_: Response) => {};
  const { layer, frame, closed } = await map(1, () => ({ r0: "s" }), (() => new Promise((ok) => { give = ok; })) as never);
  for (let i = 0; i < 20; i++) { await new Promise((ok) => setTimeout(ok, 4)); frame(13); }
  layer.onRemove();
  give(new Response(deflateSync(file())));
  await new Promise((ok) => setTimeout(ok, 40));
  expect(closed).toHaveBeenCalledTimes(1);
});

test("a graphics chip that refuses the shader of a scan keeps the usual equipment", async () => {
  const said = vi.spyOn(console, "warn").mockImplementation(() => {});
  const { settle, asked } = await map(2, () => ({ r0: "s" }), undefined, "u_skin");
  expect(await settle()).toEqual([[4344, 2]]);
  expect(asked.filter((u) => u === "s")).toHaveLength(1);
  expect(said).toHaveBeenCalledTimes(1);
});

// ---- one model alone, in a page
async function alone({ still = true, refused = false } = {}) {
  const canvas = document.createElement("canvas"), turns: number[][] = [], calls: string[] = [], queue: FrameRequestCallback[] = [], seen: ((e: unknown[]) => void)[] = [], left = vi.fn();
  Object.defineProperties(canvas, { clientWidth: { value: 300 }, clientHeight: { value: 200 }, setPointerCapture: { value: () => {} } });
  const lose = vi.fn(), gl = new Proxy({} as Record<string, unknown>, { get: (_, k: string) => (k === "isContextLost" ? () => false : k === "getExtension" ? () => ({ loseContext: lose }) : k === "getProgramParameter" ? (__: unknown, what: unknown) => (what === "LINK_STATUS" ? !refused : 0) : /^[A-Z0-9_]+$/.test(k) ? k
    : (...a: unknown[]) => { calls.push(k); if (k === "uniformMatrix4fv") turns.push([...(a[2] as Float32Array)]); return k.startsWith("create") ? {} : k === "getAttachedShaders" ? [] : undefined; }) });
  canvas.getContext = (() => gl) as never;
  vi.stubGlobal("fetch", async () => new Response(deflateSync(file())));
  vi.stubGlobal("createImageBitmap", async () => ({ close() {} }));
  vi.stubGlobal("matchMedia", () => ({ matches: still }));
  vi.stubGlobal("requestAnimationFrame", (f: FrameRequestCallback) => queue.push(f));
  vi.stubGlobal("cancelAnimationFrame", () => { queue.length = 0; });
  vi.stubGlobal("IntersectionObserver", class { constructor(f: never) { seen.push(f); } observe() {} disconnect() { left(); } });
  const made = await viewer(canvas, "scan").catch((error: Error) => error);
  /** The next frame, `ms` after the start; how many frames are asked for after it. */
  let clock = 0;
  const frame = (ms = clock) => { clock = ms; queue.splice(0).forEach((f) => f(1000 + ms)); return queue.length; };
  // the way to the eye and how far it is, read back from the matrix
  const eye = () => { const m = turns[turns.length - 1]; return { turn: Math.atan2(-m[3], -m[7]), lean: Math.asin(Math.min(1, -m[11])), far: m[15] }; };
  const key = (name: string, more = {}) => { const e = new KeyboardEvent("keydown", { key: name, cancelable: true, ...more }); canvas.dispatchEvent(e); frame(); return e.defaultPrevented; };
  const finger = (type: string, pointerId: number, clientX: number, clientY: number) => { canvas.dispatchEvent(Object.assign(new MouseEvent(type, { clientX, clientY }), { pointerId })); frame(); };
  return { made, canvas, calls, frame, eye, key, finger, lose, left, look: () => seen[0]([{ isIntersecting: true }]) };
}
const running = async (options = {}) => { const page = await alone(options); if (page.made instanceof Error) throw page.made; return { ...page, ...page.made }; };

test("a model alone turns with a finger and the arrows, comes closer with two fingers, + and the page's buttons, and draws only then", async () => {
  const { frame, eye, key, finger, zoom } = await running();
  expect(frame()).toBe(0);
  const from = eye();
  expect(key("ArrowRight")).toBe(true);
  expect(eye().turn).toBeCloseTo(from.turn + 0.2);
  key("ArrowUp");
  expect(eye().lean).toBeCloseTo(from.lean + 0.12);
  finger("pointerdown", 1, 100, 100); finger("pointermove", 1, 124, 100);
  expect(eye().turn).toBeCloseTo(from.turn);
  const far = eye().far;
  finger("pointerdown", 2, 164, 100); finger("pointermove", 2, 184, 100);      // from 40 pixels apart to 60
  expect(eye().far).toBeLessThan(0.8 * far);
  finger("pointerup", 2, 184, 100); finger("pointercancel", 1, 124, 100);
  const near = eye().far;
  finger("pointermove", 1, 300, 100);                                          // no finger is down any more
  expect(eye().far).toBe(near);
  zoom(0.5); frame();
  expect(eye().far).toBeGreaterThan(near);
  key("+");
  const closer = eye().far;
  expect(key("+", { ctrlKey: true })).toBe(false);                             // the browser's own zoom
  expect(eye().far).toBe(closer);
  expect(key("Tab")).toBe(false);
  expect(frame()).toBe(0);
});
test("it turns by itself once when it is first seen, until a hand is on it, and never for who wants less movement", async () => {
  const one = await running({ still: false });
  expect(one.frame()).toBe(0);                      // drawn, waiting to be seen
  const start = one.eye().turn;
  one.look(); one.frame();
  expect(one.frame(2500)).toBe(1);
  expect(Math.cos(one.eye().turn - start)).toBeCloseTo(-1, 5);     // its back at half time
  one.frame(5000); one.frame(5016);
  expect(one.frame(5033)).toBe(0);
  expect(Math.cos(one.eye().turn - start)).toBeCloseTo(1, 5);       // and it stops where it began: on its front
  const two = await running({ still: false });
  two.frame(); two.look(); two.frame(); two.frame(2500);
  const there = two.eye().turn;
  two.finger("pointerdown", 1, 0, 0); two.finger("pointermove", 1, 0, 0);
  expect(two.frame(4000)).toBe(0);
  expect(two.eye().turn).toBeCloseTo(there);
  const calm = await running({ still: true });
  calm.frame(); calm.look();
  expect(calm.frame()).toBe(0);
});
test("stopped, it hands its context back and answers nothing more; a context the browser takes back is drawn again", async () => {
  const { canvas, calls, frame, key, stop, zoom, lose, left } = await running();
  frame();
  const lost = new Event("webglcontextlost", { cancelable: true });
  canvas.dispatchEvent(lost);
  expect(lost.defaultPrevented).toBe(true);         // or the browser would not give it again
  calls.length = 0;
  canvas.dispatchEvent(new Event("webglcontextrestored"));
  await vi.waitFor(() => { frame(); expect(calls).toContain("drawElementsInstanced"); });
  stop();
  calls.length = 0;
  key("ArrowLeft"); zoom(2); frame();
  expect(calls).toEqual([]);
  expect(lose).toHaveBeenCalledTimes(1);
  expect(left).toHaveBeenCalledTimes(1);
  const said = vi.spyOn(console, "warn").mockImplementation(() => {}), { made, lose: gone } = await alone({ refused: true });
  expect(made).toBeInstanceOf(Error);
  expect(gone).toHaveBeenCalledTimes(1);
  expect(said).toHaveBeenCalledTimes(1);
});
