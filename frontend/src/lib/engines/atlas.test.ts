// The atlas engine against a stand-in MapLibre: its canvas is named in the page language, a map that
// cannot be built says so, and nothing keeps drawing once the stage destroys it.
import { vi } from "vitest";
import { createAtlas } from "./atlas";
import { setLanguage } from "../i18n";
import { simpleReport } from "@/test/fixtures";

const make = (opts: { onError?: () => void } = {}) =>
  createAtlas(document.createElement("div"), { report: simpleReport(), onNode: undefined, onPoint: undefined, onError: undefined, ...opts });
const flush = () => new Promise((r) => setTimeout(r, 0));
let fail = false, hold = false, queued: (() => void)[] | null = null, last: Record<string, unknown> & { options: Record<string, unknown>; loaded?: () => void };

// every method a no-op spy, except the style load the engine waits for
function FakeMap(this: unknown, options: Record<string, unknown>) {
  if (fail) throw new Error("Failed to initialize WebGL");
  const target: Record<string, unknown> = { options, touchZoomRotate: { disableRotation() {} } };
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
  await atlas.ready;
  expect((last.options.locale as Record<string, string>)["Map.Title"]).toBe("Carte du réseau");
  atlas.destroy();
});

test("a map that cannot be built once the library is in says so", async () => {
  fail = true;
  const onError = vi.fn();
  const quiet = vi.spyOn(console, "warn").mockImplementation(() => {});
  const atlas = make({ onError });
  await atlas.ready;
  expect(onError).toHaveBeenCalled();
  quiet.mockRestore();
  atlas.destroy();
});

test("destroyed while its style loads, the atlas adds nothing and stops repainting", async () => {
  hold = true;
  const atlas = make();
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
  await atlas.ready;
  (last.addLayer as ReturnType<typeof vi.fn>).mockClear();
  await Promise.all([atlas.setTheme(), atlas.refresh(simpleReport()), atlas.setTheme()]);
  expect(rippled()).toBe(1);
  atlas.destroy();
});

test("a theme change while the first style loads leaves the ripples to the restyle", async () => {
  queued = [];
  const atlas = make();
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
