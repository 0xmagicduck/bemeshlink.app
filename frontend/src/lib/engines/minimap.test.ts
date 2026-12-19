// The mini-map's handle against a stand-in MapLibre: what the views call (set, image, fit, center,
// setTheme, destroy) reaches the map, survives a new style, and leaves nothing behind.
import { vi } from "vitest";
import { createMiniMap, regionEdge } from "./minimap";
import { setLanguage } from "../i18n";

type Handler = (arg?: unknown) => void;
class FakeMap {
  static last: FakeMap;
  static hold = false;   // the style stays loading until the test fires style.load
  static fail = false;   // the constructor throws, as MapLibre does without a WebGL context
  handlers: Record<string, Handler[]> = {};
  sources: Record<string, { data?: unknown; setData: (d: unknown) => void }> = {};
  layers: { id: string }[] = [];
  canvas = document.createElement("canvas");
  touchZoomRotate = { disableRotation: vi.fn() };
  scrollZoom = { enable: vi.fn(), disable: vi.fn() };
  fitBounds = vi.fn(); jumpTo = vi.fn(); easeTo = vi.fn(); zoomIn = vi.fn(); zoomOut = vi.fn(); resize = vi.fn(); remove = vi.fn();
  setStyle = vi.fn((style: { layers: { id: string }[] }) => { this.load(style); });
  queryRenderedFeatures = vi.fn((): unknown[] => []);
  constructor(public options: { style: { layers: { id: string }[] }; locale?: Record<string, string> }) {
    if (FakeMap.fail) throw new Error("Failed to initialize WebGL");
    FakeMap.last = this;
    this.load(options.style);
  }
  load(style: { layers: { id: string }[] }) {
    this.sources = {};
    this.layers = [...style.layers];
    if (!FakeMap.hold) queueMicrotask(() => this.fire("style.load"));
  }
  on(ev: string, fn: Handler) { (this.handlers[ev] ||= []).push(fn); return this; }
  once(ev: string, fn: Handler) { const once = (a?: unknown) => { this.handlers[ev] = this.handlers[ev].filter((h) => h !== once); fn(a); }; return this.on(ev, once); }
  fire(ev: string, arg?: unknown) { for (const h of [...(this.handlers[ev] || [])]) h(arg); }
  addSource(id: string, src: { data?: unknown }) { const s = { ...src, setData: (d: unknown) => { s.data = d; } }; this.sources[id] = s; }
  getSource(id: string) { return this.sources[id]; }
  addLayer(layer: { id: string }, before?: string) {
    const at = before ? this.layers.findIndex((l) => l.id === before) : -1;
    if (at < 0) this.layers.push(layer); else this.layers.splice(at, 0, layer);
  }
  getLayer(id: string) { return this.layers.find((l) => l.id === id); }
  getStyle() { return { layers: this.layers }; }
  getCanvas() { return this.canvas; }
  getZoom() { return 10; }
  hasImage() { return false; }
  addImage() {}
}

const region = { code: "be-bru", lat: 50.85, lon: 4.35, radius_km: 20 };
const flush = () => new Promise((r) => setTimeout(r, 0));

function host() {
  const el = document.createElement("div");
  Object.defineProperty(el, "clientWidth", { value: 600 });
  Object.defineProperty(el, "clientHeight", { value: 400 });
  document.body.appendChild(el);
  return el;
}

beforeEach(() => {
  window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} })) as unknown as typeof matchMedia;
  (window as unknown as { maplibregl: unknown }).maplibregl = { Map: FakeMap };
  vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("offline"))));   // no vector basemap
});
afterEach(() => { vi.unstubAllGlobals(); FakeMap.hold = FakeMap.fail = false; setLanguage("en", {}); });

test("the handle draws groups, frames the region, follows the theme and cleans up", async () => {
  const container = host();
  const onFeature = vi.fn(), onPoint = vi.fn();
  const listen = vi.spyOn(document, "addEventListener"), unlisten = vi.spyOn(document, "removeEventListener");
  const map = createMiniMap(container, { region, onFeature, onPoint });
  map.set("sites", [
    { type: "point", lat: 50.8, lon: 4.3, id: "pk1", status: "up", tip: "<b>A</b>" },
    { type: "point", lat: 50.9, lon: 4.4, pin: { text: "1", color: "--s2" } },
    { type: "line", path: [[50.8, 4.3], [50.9, 4.4]], dash: [2, 2], color: "--s1" },
  ]);
  await map.ready;
  await flush();
  const fake = FakeMap.last;
  const data = fake.getSource("g:sites")!.data as { features: { geometry: { coordinates: unknown } ; properties: Record<string, unknown> }[] };
  expect(data.features).toHaveLength(3);
  expect(data.features[0].geometry.coordinates).toEqual([4.3, 50.8]);
  expect(data.features[0].properties).toMatchObject({ id: "pk1", icon: "st-up" });
  expect(data.features[1].properties.icon).toBe("pin|--s2|0|1");
  expect(fake.getLayer("g:sites:line:2 2")).toBeTruthy();
  // drawn first, framed once the map has a size
  expect(fake.fitBounds).toHaveBeenCalledTimes(1);

  // a group set again replaces its features; a later group stacks above it
  map.set("sites", [{ type: "point", lat: 50.8, lon: 4.3 }]);
  map.set("cells", [{ type: "box", south: 50.8, west: 4.3, north: 50.81, east: 4.31, fill: "--good", fillOpacity: 0.4 }]);
  expect((fake.getSource("g:sites")!.data as { features: unknown[] }).features).toHaveLength(1);
  const ids = fake.layers.map((l) => l.id);
  expect(ids.indexOf("g:cells:fill")).toBeGreaterThan(ids.indexOf("g:sites:icon"));

  // a click on a feature with an id opens it; elsewhere it is a point on the map
  fake.queryRenderedFeatures.mockReturnValueOnce([{ properties: { id: "pk1" } }]);
  fake.fire("click", { point: { x: 1, y: 1 }, lngLat: { lat: 50.8, lng: 4.3 }, originalEvent: {} });
  expect(onFeature).toHaveBeenCalledWith("pk1");
  fake.fire("click", { point: { x: 9, y: 9 }, lngLat: { lat: 50.7, lng: 4.2 }, originalEvent: {} });
  expect(onPoint).toHaveBeenCalledWith(50.7, 4.2);

  map.fit([[50.8, 4.3], [50.9, 4.5]]);
  expect(fake.fitBounds).toHaveBeenLastCalledWith([[4.3, 50.8], [4.5, 50.9]], expect.objectContaining({ maxZoom: 13 }));
  map.center(50.85, 4.35, 12);
  expect(fake.easeTo).toHaveBeenLastCalledWith(expect.objectContaining({ center: [4.35, 50.85], zoom: 12 }));

  // a new theme rebuilds the style and draws every group again
  await map.setTheme();
  expect(fake.setStyle).toHaveBeenCalledTimes(1);
  expect((fake.getSource("g:cells")!.data as { features: unknown[] }).features).toHaveLength(1);
  expect(fake.getLayer("g:sites:circle")).toBeTruthy();

  const added = listen.mock.calls.map(([type, fn]) => [type, fn]);
  map.destroy();
  expect(fake.remove).toHaveBeenCalled();
  expect(container.children).toHaveLength(0);
  for (const [type, fn] of added) expect(unlisten).toHaveBeenCalledWith(type, fn);
});

test("a hidden map is framed once it gets a size", async () => {
  let observed: (() => void) | null = null;
  vi.stubGlobal("ResizeObserver", class { constructor(cb: () => void) { observed = cb; } observe() {} disconnect() {} });
  const container = document.createElement("div");
  let width = 0;
  Object.defineProperty(container, "clientWidth", { get: () => width });
  Object.defineProperty(container, "clientHeight", { get: () => width });
  const map = createMiniMap(container, { region });
  await map.ready;
  await flush();
  expect(FakeMap.last.fitBounds).not.toHaveBeenCalled();
  width = 300;
  observed!();
  expect(FakeMap.last.resize).toHaveBeenCalled();
  expect(FakeMap.last.fitBounds).toHaveBeenCalledTimes(1);
  map.destroy();
});

test("the region's edge is its outline, else its analysis disc", () => {
  expect(regionEdge({ ...region, outline: [[[50, 4], [51, 4], [51, 5]]] })).toEqual([{ type: "line", path: [[50, 4], [51, 4], [51, 5]] }]);
  const disc = regionEdge(region)[0];
  expect(disc.path).toHaveLength(65);
  expect(disc.path[0][0]).toBeCloseTo(50.85 + 20 / 111, 3);
});

test("the map's canvas is named in the page language", async () => {
  setLanguage("fr", { Map: "Carte" });
  const map = createMiniMap(host(), { region });
  await map.ready;
  expect(FakeMap.last.options.locale?.["Map.Title"]).toBe("Carte");
  map.destroy();
});

test("a map that cannot be built once the library is in says so", async () => {
  FakeMap.fail = true;
  const onError = vi.fn();
  const quiet = vi.spyOn(console, "warn").mockImplementation(() => {});
  const map = createMiniMap(host(), { region, onError });
  await map.ready;
  expect(onError).toHaveBeenCalled();
  quiet.mockRestore();
  map.destroy();
});

test("destroyed while a new theme loads, the map draws nothing more", async () => {
  const map = createMiniMap(host(), { region });
  map.set("sites", [{ type: "point", lat: 50.8, lon: 4.3 }]);
  await map.ready;
  await flush();
  const fake = FakeMap.last;
  FakeMap.hold = true;
  const restyled = map.setTheme();
  map.destroy();
  const added = vi.spyOn(fake, "addSource");
  fake.fire("style.load");
  await restyled;
  map.set("sites", [{ type: "point", lat: 50.9, lon: 4.4 }]);
  expect(added).not.toHaveBeenCalled();
});
