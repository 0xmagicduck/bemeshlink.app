// The atlas engine against a stand-in MapLibre: its canvas is named in the page language, a map that
// cannot be built says so, and nothing keeps drawing once the stage destroys it.
import { vi } from "vitest";
import { basemapStyle, coverageCanvas, coverageClasses, createAtlas, layerOn } from "./atlas";
import { setLanguage } from "../i18n";
import { STATUSES } from "../status";
import { simpleReport } from "@/test/fixtures";

const make = (opts: { onError?: () => void; onAt?: (codes: unknown) => void; report?: ReturnType<typeof simpleReport> } = {}) =>
  createAtlas(document.createElement("div"), { report: simpleReport(), onNode: undefined, onPoint: undefined, onNear: undefined, onAt: undefined, onArea: undefined, onError: undefined, ...opts });
const flush = () => new Promise((r) => setTimeout(r, 0));
let fail = false, hold = false, queued: (() => void)[] | null = null, last: Record<string, unknown> & { options: Record<string, unknown>; loaded?: () => void };

// every method a no-op spy, except the style load the engine waits for
function FakeMap(this: unknown, options: Record<string, unknown>) {
  if (fail) throw new Error("Failed to initialize WebGL");
  const target: Record<string, unknown> = { options, painter: { terrainFacilitator: {} }, touchZoomRotate: { disableRotation() {} }, keyboard: { disableRotation() {} }, dragRotate: { enable() {}, disable() {} }, touchPitch: { enable() {}, disable() {} }, cameraForBounds: () => ({ center: [4.5, 50.5], zoom: 7 }) };
  target.once = (ev: string, fn: () => void) => { if (ev !== "style.load") return; if (hold) target.loaded = fn; else if (queued) queued.push(fn); else queueMicrotask(fn); };
  target.getCanvas = () => document.createElement("canvas");
  last = new Proxy(target, { get: (t, k: string) => (k in t ? t[k] : (t[k] = vi.fn())) }) as typeof last;
  return last;
}

beforeEach(() => {
  window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} })) as unknown as typeof matchMedia;
  (window as unknown as { maplibregl: unknown }).maplibregl = { Map: FakeMap, ScaleControl: class {} };
  vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("offline"))));
});
afterEach(() => { vi.unstubAllGlobals(); fail = hold = false; queued = null; setLanguage("en", {}); });

test("the map's canvas is named in the page language", async () => {
  setLanguage("fr", { "Network map": "Carte du réseau" });
  const atlas = make();
  atlas.show({ view: "home", mode: "simple", params: {} });
  await atlas.ready;
  expect((last.options.locale as Record<string, string>)["Map.Title"]).toBe("Carte du réseau");
  atlas.destroy();
});

test("a view without a map builds none", async () => {
  const before = last, atlas = make();
  await flush();
  expect(last).toBe(before);
  atlas.show({ view: "home", mode: "simple", params: {} });
  await atlas.ready;
  expect(last).not.toBe(before);
  atlas.destroy();
});

test("a map that cannot be built once the library is in says so", async () => {
  fail = true;
  const onError = vi.fn();
  const quiet = vi.spyOn(console, "warn").mockImplementation(() => {});
  const atlas = make({ onError });
  atlas.show({ view: "home", mode: "simple", params: {} });
  await atlas.ready;
  expect(onError).toHaveBeenCalled();
  quiet.mockRestore();
  atlas.destroy();
});

test("destroyed while its style loads, the atlas adds nothing and stops repainting", async () => {
  hold = true;
  const atlas = make();
  atlas.show({ view: "home", mode: "simple", params: {} });
  await flush();
  const map = last;
  atlas.show({ view: "home", mode: "simple", params: {} });
  atlas.destroy();
  map.loaded!();
  await atlas.ready;
  await flush();
  expect(map.addLayer).not.toHaveBeenCalled();
  expect(map.triggerRepaint).not.toHaveBeenCalled();
});

const rippled = () => (last.addLayer as ReturnType<typeof vi.fn>).mock.calls.filter(([layer]) => layer.id === "ripples").length;

test("overlapping redraws add the ripples once, for the latest style", async () => {
  const atlas = make();
  atlas.show({ view: "home", mode: "simple", params: {} });
  await atlas.ready;
  (last.addLayer as ReturnType<typeof vi.fn>).mockClear();
  await Promise.all([atlas.setTheme(), atlas.refresh(simpleReport()), atlas.setTheme()]);
  expect(rippled()).toBe(1);
  atlas.destroy();
});

test("a theme change while the first style loads leaves the ripples to the restyle", async () => {
  queued = [];
  const atlas = make();
  atlas.show({ view: "home", mode: "simple", params: {} });
  await flush();
  const restyled = atlas.setTheme();
  await flush();
  for (const fn of queued) fn();   // both wait for a style, and the new one is in
  await Promise.all([atlas.ready, restyled]);
  expect(rippled()).toBe(1);
  expect(last.on).toHaveBeenCalledWith("click", expect.any(Function));
  atlas.destroy();
});

test("a map library that did not load is fetched again by the next map", async () => {
  delete (window as unknown as { maplibregl?: unknown }).maplibregl;
  const { maplibre } = await vi.importActual<typeof import("./atlas")>("./atlas?again");
  const scripts = vi.spyOn(document.head, "appendChild").mockImplementation((el) => { queueMicrotask(() => (el as HTMLScriptElement).onerror?.("")); return el; });
  await expect(maplibre()).rejects.toThrow("did not load");
  await expect(maplibre()).rejects.toThrow("did not load");
  expect(scripts).toHaveBeenCalledTimes(2);
  scripts.mockRestore();
});

test("the 3D engine is loaded when the map is raised; without it the map stays flat and the next attempt asks again", async () => {
  const { createAtlas: fresh } = await vi.importActual<typeof import("./atlas")>("./atlas?depth");
  document.documentElement.dataset.mapAssets = JSON.stringify({ depth: "vendor/depth-1.0.js" });
  const said = vi.spyOn(console, "warn").mockImplementation(() => {});
  let found = false;
  const layer = { id: "depth", set: vi.fn(), pick: () => null };
  const scenery = { id: "living", chip: null, under: { id: "soil" }, credit: " · the sky", light: () => null, pick: () => null };
  const engine = { livingLayer: vi.fn(() => scenery), greens: () => ({ land: "#fff", water: "#fff", layers: [] }), loadGround: vi.fn(async () => new Int16Array(1)), groundTile: vi.fn(), exaggeration: () => 2, heightAt: () => 0, columnHeight: () => 5, depthLayer: vi.fn((_: Record<string, unknown>) => layer) };
  const scripts = vi.spyOn(document.head, "appendChild").mockImplementation((el) => {
    const s = el as HTMLScriptElement;
    queueMicrotask(() => { if (!found) { s.onerror?.(""); return; } vi.stubGlobal("DEPTH", engine); s.onload?.(new Event("load")); });
    return el;
  });
  const steps: string[] = [];
  Object.assign((window as unknown as { maplibregl: object }).maplibregl, { addProtocol: (name: string, load: unknown) => { expect(load).toBe(engine.groundTile); steps.push(`protocol ${name}`); } });
  const atlas = fresh(document.createElement("div"), { report: simpleReport() } as never);
  atlas.show({ view: "home", mode: "simple", params: {} });
  await atlas.ready;
  await flush();
  expect(scripts).not.toHaveBeenCalled();                       // flat, nobody pays for it
  const map = last as unknown as Record<string, ReturnType<typeof vi.fn>>;
  map.addSource.mockImplementation((id: string) => { steps.push(`source ${id}`); });
  (last as unknown as { getSource: unknown }).getSource = () => ({ setData() {} });

  await atlas.setDepth(true);
  expect(scripts).toHaveBeenCalledTimes(1);
  expect((scripts.mock.lastCall![0] as HTMLScriptElement).getAttribute("src")).toBe("vendor/depth-1.0.js");
  expect(said).toHaveBeenCalledTimes(1);
  expect(steps).toEqual([]);
  expect(map.addLayer).not.toHaveBeenCalledWith(layer);
  expect(map.easeTo.mock.lastCall![0]).toMatchObject({ pitch: 0, bearing: 0 });
  const { getZoom } = map, home = (last as unknown as { cameraForBounds(): { zoom: number } }).cameraForBounds().zoom;
  Object.assign(map, { getZoom: () => home + 0.25 });                                // the camera had come closer for the raised map
  await atlas.setDepth(true);
  expect(map.easeTo.mock.lastCall![0]).toMatchObject({ zoom: home, pitch: 0, bearing: 0 });
  map.getZoom = getZoom; scripts.mockClear(); said.mockClear();
  atlas.fit();
  expect(map.easeTo.mock.lastCall![0]).toMatchObject({ pitch: 0, bearing: 0 });      // flat for whoever moves on

  found = true;
  await atlas.setDepth(true);
  expect(scripts).toHaveBeenCalledTimes(1);
  expect(steps).toEqual(["protocol ground", "source ground", "source shade"]);       // MapLibre asks for tiles as soon as the source is there
  expect(map.addLayer).toHaveBeenCalledWith(layer);
  expect(Object.keys((engine.depthLayer.mock.lastCall![0].colours as { states: object }).states)).toEqual(STATUSES);
  expect(layer.set).toHaveBeenCalled();
  expect(map.addLayer).toHaveBeenCalledWith(scenery, "measured");                    // under every symbol: it hides nothing that is measured
  expect(map.addLayer).toHaveBeenCalledWith(scenery.under, "abroad");                // and its ground is under what is drawn on the ground
  const { shown, charted } = (engine.livingLayer.mock.lastCall as unknown as [{ shown(): boolean; charted(): boolean }])[0];
  expect(shown()).toBe(true);
  expect(charted()).toBe(true);                                                      // the home shows the coverage
  atlas.highlight(simpleReport().nodes.slice(0, 2).map((n) => n.pk), { fit: false });
  expect(shown()).toBe(false);                                                       // a veiled map is a figure, not a landscape
  atlas.highlight(null);
  await atlas.setDepth(false);
  await atlas.setDepth(true);
  expect(scripts).toHaveBeenCalledTimes(1);
  // MapLibre does not tell the layers of a style that it drops them: they are removed before, or their chip and their memory stay
  const { getLayer } = map, order: string[] = [];
  Object.assign(map, { getLayer: () => ({}) });
  map.removeLayer.mockImplementation((id: string) => { order.push(id); });
  map.setStyle.mockImplementationOnce(() => { order.push("style"); });
  const restyled = atlas.setTheme();
  await flush();
  map.getLayer = getLayer;
  expect(order).toEqual(["soil", "living", "depth", "style"]);
  void restyled;
  atlas.destroy();
  delete document.documentElement.dataset.mapAssets;
  scripts.mockRestore();
  said.mockRestore();
});

test("replaying an hour redraws the repeaters as they were, and highlight rings an incident's over a veil", async () => {
  const sent: Record<string, { features: { properties: Record<string, unknown> }[] }> = {};
  const base = simpleReport(), report = { ...base, nodes: base.nodes.slice(0, 3).map((n, i) => ({ ...n, region: true, lat: 50.5 + i / 10, lon: 4.5 })) };
  const onAt = vi.fn();
  const atlas = make({ report, onAt });
  atlas.show({ view: "home", mode: "simple", params: {} });
  await atlas.ready;
  (last as unknown as { getSource: unknown }).getSource = (id: string) => ({ setData: (d: never) => { sent[id] = d; } });
  const [a, b] = report.nodes;
  atlas.at({ [a.pk]: "D", [b.pk]: "d" });
  expect(sent.nodes.features.map((f) => [f.properties.pk, f.properties.status, f.properties.old])).toEqual([[a.pk, "down", 0], [b.pk, "down", 1]]);
  atlas.highlight([a.pk], { fit: false });
  expect(last.setLayoutProperty).toHaveBeenLastCalledWith("veil", "visibility", "none");      // alone, with no link known: what stands around it stays readable
  atlas.highlight([a.pk, b.pk], { fit: false });
  expect(sent.focus.features.map((f) => f.properties.ring)).toEqual([undefined, "mark", undefined, "mark"]);
  expect(sent.focus.features[0].properties.status).toBe("down");   // as it was that hour, not as it is
  expect(last.setLayoutProperty).toHaveBeenLastCalledWith("veil", "visibility", "visible");
  atlas.at(null);
  expect(sent.nodes.features.length).toBe(3);
  // another view starts from the present: a replay left on would pass for now
  atlas.show({ view: "incidents", mode: "simple", params: {} });
  atlas.at({ [a.pk]: "D" });
  expect(sent.nodes.features.length).toBe(1);
  expect(sent.outside.features).toEqual([]);
  atlas.show({ view: "map", mode: "simple", params: {} });
  expect(sent.nodes.features.length).toBe(3);
  expect(onAt).toHaveBeenLastCalledWith(null);
  atlas.destroy();
});

test("the rivers of the basemap are lines, never filled as lakes", () => {
  const water = (basemapStyle(new Proxy({}, { get: () => "#000" }), "vector").layers as { type: string; filter?: unknown; "source-layer"?: string }[]).filter((l) => l["source-layer"] === "water");
  expect(water.map((l) => l.type)).toEqual(["fill", "line"]);
  expect(water[0].filter).toEqual(["==", ["geometry-type"], "Polygon"]);
});

test("a repeater glides to the middle of the gap between a panel and its sheet", async () => {
  const box = (left: number, right: number) => ({ left, right, top: 0, bottom: 800, width: right - left, height: 800 }) as DOMRect;
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    return this.id === "panel" ? box(0, 384) : this.id === "sheet" ? box(726, 1270) : box(0, 1270);
  });
  document.body.innerHTML = '<div id="panel" data-atlas-cover></div><div id="sheet" data-atlas-cover></div>';
  const atlas = make();
  atlas.show({ view: "home", mode: "simple", params: {} });
  await atlas.ready;
  atlas.center(50.8, 4.3, 10);
  const { offset } = (last.easeTo as ReturnType<typeof vi.fn>).mock.lastCall![0];
  expect(1270 / 2 + offset[0]).toBe((384 + 726) / 2);
  atlas.destroy();
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

test("a link to a repeater opens the map on it", async () => {
  const n = { pk: "aa11", name: "Gent", status: "up", region: "be", lat: 51.05, lon: 3.72 };
  const report = { ...simpleReport(), nodes: [n] } as unknown as ReturnType<typeof simpleReport>;
  const atlas = make({ report });
  atlas.focus(n.pk);
  atlas.show({ view: "home", mode: "simple", params: {} });
  await atlas.ready;
  await flush();
  expect((last.easeTo as ReturnType<typeof vi.fn>).mock.lastCall![0].center).toEqual([n.lon, n.lat]);
  atlas.destroy();
});

test("the coverage map is green from one chance in two and never under", async () => {
  const root = document.documentElement.style, ink: Record<string, number[]> = { "#006b4f": [0, 107, 79, 255], "#3d464c": [61, 70, 76, 255] };
  root.setProperty("--green", "#006b4f");
  root.setProperty("--ink-2", "#3d464c");
  let painted: Uint8ClampedArray = new Uint8ClampedArray();
  const context = { fillStyle: "", fillRect() {}, getImageData() { return { data: ink[this.fillStyle] }; }, createImageData: (w: number, h: number) => ({ data: new Uint8ClampedArray(4 * w * h) }), putImageData: (img: { data: Uint8ClampedArray }) => { painted = img.data; } };
  const spy = vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(context as never);
  const bytes = Array.from({ length: 256 }, (_, b) => b);   // 0..250: the chance × 250, 255: no data
  await coverageCanvas({ size: 16, data: btoa(String.fromCharCode(...bytes)) });
  spy.mockRestore();
  root.removeProperty("--green");
  root.removeProperty("--ink-2");
  const at = (p: number) => [...painted.slice(1000 * p, 1000 * p + 4)];
  for (let b = 0; b <= 250; b++) {
    const [r, g, , alpha] = at(b / 250), green = alpha > 0 && g > r + 20;
    expect([b, green, alpha > 0]).toEqual([b, b >= 125, b >= 50]);
  }
  expect(at(0.8)[3]).toBeGreaterThan(at(0.5)[3]);
  expect(painted[4 * 255 + 3]).toBe(0);
  // no state colour but green, whatever a class is called tomorrow
  expect(coverageClasses().map(([from, name]) => [name === "--green", from >= 0.5, /^--(green|ink)/.test(name)])).toEqual([[true, true, true], [true, true, true], [false, false, true]]);
});

test("the field tests come with the coverage they checked, unless the reader hides them", () => {
  const map = (params: Record<string, string>) => layerOn("measured", { view: "map", mode: "simple", params });
  expect(layerOn("measured", { view: "home", mode: "simple" })).toBe(true);
  expect([map({}), map({ reach: "1" }), map({ cov: "1" }), map({ cov: "1", measured: "0" }), map({ measured: "1" })]).toEqual([false, true, true, false, true]);
});
