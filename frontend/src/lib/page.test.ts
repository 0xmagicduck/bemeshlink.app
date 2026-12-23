// The report arrives in two parts (render.py: split_view): the first ones before the app, the others after it.
import { vi } from "vitest";

const key = "ab".repeat(32);
const embed = (late?: string) => {
  document.body.innerHTML = '<script id="report" type="application/json"></script>' + (late === undefined ? "" : '<script id="report-late" type="application/json"></script>');
  document.getElementById("report")!.textContent = JSON.stringify({ "~": [key], late: true, view: {
    meta: { generated: 5, window_h: 24, region: {} }, nodes: [{ pk: "~0", name: "~~odd" }], edges: [], observers: [], coverage: { ok: true } } });
  if (late !== undefined) document.getElementById("report-late")!.textContent = late;
};
const LATE = JSON.stringify({ coverage: { main: ["~0"] }, clock: { nodes: { "~": ["pk", "category"], c: [["~0"], ["ok"]] } } });

beforeEach(() => { vi.resetModules(); });
afterEach(() => { vi.restoreAllMocks(); document.body.innerHTML = ""; });

test("the late sections join the same report once the page is in, without counting as a new one", async () => {
  embed(LATE);
  const state = vi.spyOn(document, "readyState", "get").mockReturnValue("loading");
  const page = await import("./page");
  const { clockOf } = await import("./report");
  const first = page.REPORT;
  expect(first.nodes[0]).toEqual({ pk: key, name: "~odd" });
  expect(first.clock).toBeUndefined();
  state.mockReturnValue("interactive");
  document.dispatchEvent(new Event("DOMContentLoaded"));
  expect(page.REPORT).toBe(first);
  expect(first.coverage).toEqual({ ok: true, main: [key] });
  expect(clockOf(key)).toMatchObject({ category: "ok" });
});

test("a newer report wins over the late sections of the page's own", async () => {
  embed(LATE);
  vi.spyOn(document, "readyState", "get").mockReturnValue("loading");
  const page = await import("./page");
  const next = { meta: { generated: 9, window_h: 24, region: {} }, nodes: [], edges: [], observers: [] };
  page.swapReport(next);
  document.dispatchEvent(new Event("DOMContentLoaded"));
  expect(page.REPORT).toBe(next);
  expect(page.REPORT.clock).toBeUndefined();
});

test("a heavy grid is fetched when first needed and joins the report", async () => {
  embed(LATE);
  document.body.insertAdjacentHTML("beforeend", `<script id="shell" type="application/json">{"parts":{"reach":"vendor/reach-1.0.js"}}</script>`);
  const { act, renderHook } = await import("@testing-library/react");
  const page = await import("./page");
  const part = renderHook(() => page.usePart("reach"));
  expect(part.result.current).toBe("loading");
  expect(renderHook(() => page.usePart("grid")).result.current).toBe("ready");   // a report with no such part
  const script = document.head.querySelector<HTMLScriptElement>('script[src="vendor/reach-1.0.js"]')!;
  (globalThis as { PARTS?: unknown }).PARTS = { reach: { coverage: { field: { cells: [1] } } } };
  act(() => { script.onload!(new Event("load")); });
  expect(part.result.current).toBe("ready");
  expect(page.REPORT.coverage).toEqual({ ok: true, main: [key], field: { cells: [1] } });
});

test("a page cut short keeps its first sections and says the rest is missing", async () => {
  embed(LATE.slice(0, 40));
  vi.spyOn(console, "warn").mockImplementation(() => {});
  const { renderHook } = await import("@testing-library/react");
  const page = await import("./page");
  expect(renderHook(() => page.useSections()).result.current).toBe("failed");
  expect(page.REPORT.nodes).toHaveLength(1);
});
