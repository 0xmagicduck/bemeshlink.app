import { readFileSync } from "node:fs";
import { inflateSync } from "node:zlib";
import { vi } from "vitest";
import { columnHeight, exaggeration, heightAt, readRepeater, standing } from "./depth";

test("the ground is read between its cells, and is flat outside the grid", () => {
  const z = new Int16Array(1118 * 935);
  z[0] = 100; z[1] = 200; z[1118] = 300; z[1119] = 400;
  expect(heightAt(z, 49.4511242, 2.5017673)).toBe(100);
  expect(heightAt(z, 49.4511242 + 0.0022483025315886505 / 2, 2.5017673 + 0.0035346321567288645 / 2)).toBeCloseTo(250);
  expect(heightAt(z, 48, 2.6)).toBe(0);
  expect(heightAt(z, 60, 2.6)).toBe(0);
  expect(heightAt(null, 50.5, 4.5)).toBe(0);
});

test("a column grows with the traffic, and a silent repeater keeps a stub", () => {
  expect(columnHeight(0, 900)).toBe(columnHeight(undefined, 900));
  expect(columnHeight(0, 900)).toBeGreaterThan(0);
  expect(columnHeight(225, 900) - columnHeight(0, 900)).toBeCloseTo((columnHeight(900, 900) - columnHeight(0, 900)) / 2);
});

test("hills are drawn higher from afar, never lower than twice", () => {
  expect(exaggeration(7)).toBe(16);
  expect(exaggeration(10)).toBeLessThan(exaggeration(8));
  expect(exaggeration(15)).toBe(2);
});

const packed = readFileSync("../meshinsight/web/vendor/repeater-1.bin"), raw = () => new Uint8Array(inflateSync(packed));

test("the published repeater is read as scripts/blender/repeater.py wrote it", () => {
  const model = readRepeater(raw()), points = new DataView(model.vertices.buffer), n = model.vertices.length / 16;
  expect(model.order.length / 3).toBeGreaterThan(500);
  expect(model.order.length / 3).toBeLessThanOrEqual(1500);
  expect(packed.length).toBeLessThan(60_000);
  expect(model.tip[2]).toBeCloseTo(model.height);
  for (let i = 0; i < n; i++) {
    const z = points.getInt16(16 * i + 4, true) / 32767 * model.half;
    expect(z).toBeGreaterThanOrEqual(0);
    expect(points.getInt16(16 * i + 6, true)).toBe(z > 0.31 ? 1 : 0);      // under the cut the foot stays, over it everything moves as it is
    expect(model.vertices[16 * i + 13]).toBeLessThan(7);                   // a material the shader knows
  }
});

test("a file that is not a whole model is refused", () => {
  const broken = (change: (b: Uint8Array) => Uint8Array | void) => { const b = raw(); return () => readRepeater(change(b) || b); };
  expect(broken(() => new Uint8Array(11))).toThrow("not a model");
  expect(broken((b) => { b[0] = 0; })).toThrow("not a model");
  expect(broken((b) => { b[6] = 2; })).toThrow("not a model");                    // another version
  expect(broken((b) => b.slice(0, -6))).toThrow("broken");
  expect(broken((b) => { b.fill(0, 12, 16); })).toThrow("broken");                // no size
  expect(broken((b) => { b.fill(255, b.length - 2); })).toThrow("broken");        // a corner that does not exist
});

test("coming closer, the equipment grows without a jump and never turns the order of the heights around", () => {
  expect([10, 12, 13, 16].map(standing)).toEqual([0, 0, 1, 1]);
  for (let zoom = 11.9; zoom < 13.1; zoom += 0.01) {
    expect(standing(zoom + 0.01) - standing(zoom)).toBeGreaterThanOrEqual(0);
    expect(standing(zoom + 0.01) - standing(zoom)).toBeLessThan(0.02);
  }
});

// a layer on a map seen from the side: a pixel of the model is a pixel of the 800 × 600 canvas, x to the east, y down from the middle
async function side(answer: () => Response, refused = "") {
  const engine = await vi.importActual<typeof import("./depth")>(`./depth?${Math.random()}`), calls: string[] = [];
  document.documentElement.dataset.mapAssets = JSON.stringify({ repeater: "vendor/repeater-1.bin" });
  const fetched = vi.fn(async () => answer());
  vi.stubGlobal("fetch", fetched);
  let latest = "", drawn = 0;                                    // the program being built, by its last source
  const canvas = { width: 800, height: 600, clientWidth: 800, clientHeight: 600 };
  const gl = new Proxy({} as Record<string, unknown>, { get: (_, k: string) => (k === "canvas" ? canvas : k === "getProgramParameter" ? (__: unknown, what: unknown) => (what === "LINK_STATUS" ? !refused || !latest.includes(refused) : 0) : /^[A-Z0-9_]+$/.test(k) ? k : (...a: unknown[]) => { calls.push(k); if (k === "shaderSource") latest = String(a[1]); if (k === "drawElementsInstanced") drawn = a[4] as number; return k.startsWith("create") ? {} : k === "getAttachedShaders" ? [] : a[-1]; }) });
  const map = { zoom: 11, getZoom: () => map.zoom, getCenter: () => ({ lng: 4.5, lat: 50.5 }), getPitch: () => 60, getBearing: () => 0, triggerRepaint: vi.fn() };
  const pen = { getImageData: () => ({ data: [0, 0, 0, 255] }), fillRect() {}, drawImage() {} };
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(pen as never);
  const layer = engine.depthLayer({ lift: () => 1, rise: () => 0, time: () => -1, size: () => 1, colours: { arc: "#000", spark: "#000", states: { up: "#0f0", down: "#f00" } }, glyph: () => pen, dark: false } as never);
  layer.onAdd(map as never, gl as never);
  layer.set([{ pk: "quiet", lon: 4.5, lat: 50.5, ground: 0, height: 5, status: "up", head: false }, { pk: "busy", lon: 4.51, lat: 50.5, ground: 0, height: 84, status: "up", head: false }] as never, []);
  const frame = (zoom: number, shift = 0) => {
    map.zoom = zoom; calls.length = 0;
    const world = 512 * 2 ** zoom, x = (4.5 + 180) / 360;
    layer.render(gl as never, { modelViewProjectionMatrix: [world / 400, 0, 0, 0, 0, 0, 0, 0, 0, world / 300, 0, 0, -x * world / 400 + shift / 400, 0, 0, 1] } as never);
    return [...calls];
  };
  return { layer, frame, fetched, drawn: () => drawn, busy: (zoom: number) => 400 + 0.01 / 360 * 512 * 2 ** zoom };
}
const settle = () => new Promise((ok) => setTimeout(ok, 50));

test("close to the ground the repeater is drawn, asked for once, and is picked where it stands", async () => {
  const { layer, frame, fetched, busy } = await side(() => new Response(packed));
  expect(frame(11)).not.toContain("drawElementsInstanced");
  expect(fetched).not.toHaveBeenCalled();                            // a country view does not pay for it
  expect(layer.pick({ x: 400, y: 300 - 60 })).toBeNull();            // over a column of 5 pixels
  frame(13);
  await settle();
  const calls = frame(13);
  expect(calls).toContain("drawElementsInstanced");
  expect(fetched).toHaveBeenCalledTimes(1);
  expect(layer.pick({ x: 400, y: 300 - 60 })).toBe("quiet");
  expect(layer.pick({ x: 400 + 12, y: 300 - 60 }, 7)).toBe("quiet");  // on its panel, wider than the reach
  expect(layer.pick({ x: 400 + 40, y: 300 - 60 }, 7)).toBeNull();
  expect(layer.pick({ x: 400, y: 300 - 5 - 130 - 20 })).toBeNull();
  expect(layer.pick({ x: busy(13), y: 300 - 84 - 125 })).toBe("busy");  // its antenna, as much higher as its column was
  expect(layer.pick({ x: busy(13) + 12, y: 300 - 40 }, 7)).toBeNull();  // beside the bare mast
  expect(frame(11)).not.toContain("drawElementsInstanced");
});

test("a graphics chip that refuses the model's shaders keeps the columns, their height and their links", async () => {
  const said = vi.spyOn(console, "warn").mockImplementation(() => {});
  const { layer, frame } = await side(() => new Response(packed), "#version 300 es");
  frame(13); await settle();
  expect(frame(14)).not.toContain("drawElementsInstanced");
  expect(frame(14).filter((c) => c === "drawArraysInstanced")).toHaveLength(2);
  expect(layer.pick({ x: 400, y: 300 - 60 })).toBeNull();
  expect(said).toHaveBeenCalledTimes(2);                              // once for each program, not at each frame
  said.mockRestore();
});

test("a repeater that left the screen stays as long as its shadow is on it", async () => {
  const { frame, drawn } = await side(() => new Response(packed));
  frame(13); await settle();
  const left = (by: number) => { frame(13, -by); return drawn(); };   // both, the busy one 116 pixels to the right of the quiet one
  expect(left(0)).toBe(2);
  expect(left(520)).toBe(2);                                          // the quiet one is out by 120 pixels, its shadow 111 long
  expect(left(600)).toBe(1);
  expect(left(900)).toBe(0);
});

test("without the model the columns stay at every zoom, one warning is given, and the next approach asks again", async () => {
  const said = vi.spyOn(console, "warn").mockImplementation(() => {});
  let answer = () => new Response("", { status: 404 });
  const { layer, frame, fetched } = await side(() => answer());
  frame(13); await settle(); frame(13); await settle();
  expect(frame(14)).not.toContain("drawElementsInstanced");
  expect(frame(14).filter((c) => c === "drawArraysInstanced")).toHaveLength(2);     // the columns and the links
  expect(layer.pick({ x: 400, y: 300 - 60 })).toBeNull();
  expect(fetched).toHaveBeenCalledTimes(1);
  expect(said).toHaveBeenCalledTimes(1);
  answer = () => new Response(packed.subarray(0, 900));                              // cut short on its way
  frame(11); frame(13); await settle();
  expect(frame(13)).not.toContain("drawElementsInstanced");
  expect(said).toHaveBeenCalledTimes(2);
  answer = () => new Response(packed);
  frame(11); frame(13); await settle();
  expect(frame(13)).toContain("drawElementsInstanced");
  expect(fetched).toHaveBeenCalledTimes(3);
  expect(said).toHaveBeenCalledTimes(2);
  said.mockRestore();
});

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); delete document.documentElement.dataset.mapAssets; });
