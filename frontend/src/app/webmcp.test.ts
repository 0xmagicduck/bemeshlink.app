// The WebMCP tools: both shapes of the draft API, and what each tool answers from the page's own report.
import { vi } from "vitest";
import simple from "@/test/simple-report.json";
import models from "@/test/models-report.json";
import { swapReport } from "@/lib/page";
import { outOf } from "@/lib/relays";
import type { Report } from "@/lib/report";
import { TOOLS, offerTools } from "./webmcp";

type Any = Record<string, any>;
const run = (name: string, input: Any = {}) => TOOLS.find((t) => t.name === name)!.execute(input) as Promise<Any>;
const doc = document as unknown as Any, win = window as unknown as Any;

afterEach(() => { delete doc.modelContext; delete win.toolManager; location.hash = ""; vi.restoreAllMocks(); });

test("without the API nothing happens", async () => { await expect(offerTools()).resolves.toBeUndefined(); });

test("the current draft gets the nested shape, and wins over the older one", async () => {
  const registerTool = vi.fn(async (_tool: Any) => {});
  win.toolManager = { registerTool };
  doc.modelContext = { registerTool: vi.fn() };
  await offerTools();
  expect(doc.modelContext.registerTool).not.toHaveBeenCalled();
  expect(registerTool.mock.calls.map(([t]) => t.name)).toEqual(TOOLS.map((t) => t.name));
  for (const [tool] of registerTool.mock.calls) {
    expect(tool.name).toMatch(/^[\w.-]{1,128}$/);
    expect(tool.naturalLanguageProperties).toMatchObject({ description: expect.stringMatching(/./), inputSchema: { type: "object" }, outputSchema: { type: "object" },
      annotations: { outputTrustHint: "untrusted", effectHint: tool.name === "open_view" ? "modifies" : "none" } });
  }
});

test("Chrome's flat shape answers an error as a value, and one refused tool does not stop the others", async () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  const registerTool = vi.fn((tool: Any) => { if (tool.name === "get_mesh_status") throw new Error("duplicate"); });
  doc.modelContext = { registerTool };
  await offerTools();
  expect(warn).toHaveBeenCalledOnce();
  expect(registerTool).toHaveBeenCalledTimes(TOOLS.length);
  const open = registerTool.mock.calls.map(([t]) => t).find((t) => t.name === "open_view")!;
  expect(open).toMatchObject({ title: "Open a view", annotations: { readOnlyHint: false, untrustedContentHint: true } });
  expect(await open.execute({ view: "nowhere" })).toEqual({ error: expect.stringContaining("overview") });
});

test("find_repeaters searches names and keys, and lists the declared outages", async () => {
  const report = structuredClone(simple) as unknown as Report;
  const [a, b] = report.nodes.filter((n) => n.region && n.status === "up");
  Object.assign(b, { status: "down", measurable: true, outage_start: report.meta.generated - 7200, silent_since: report.meta.generated - 9000 });
  swapReport(report);
  const byKey = await run("find_repeaters", { query: a.pk.slice(0, 12).toUpperCase() });
  expect(byKey).toMatchObject({ total: 1, repeaters: [{ public_key: a.pk, name: a.name, status: "up", silent_since: null }] });
  expect((await run("find_repeaters", { query: a.name })).repeaters.map((n: Any) => n.public_key)).toContain(a.pk);
  const out = await run("find_repeaters", { outages: true });
  expect(out.repeaters).toContainEqual(expect.objectContaining({ public_key: b.pk, silent_since: new Date((report.meta.generated - 9000) * 1000).toISOString() }));
  expect(out.total).toBe(outOf(report.nodes).length);
  const all = await run("find_repeaters");
  expect(all.total).toBeGreaterThan(20);
  expect(all.repeaters).toHaveLength(20);
  expect((await run("find_repeaters", { query: "…" })).total).toBe(0);     // nothing to compare is not everything
  expect(await run("get_mesh_status")).toMatchObject({ region: report.meta.region.name, generated: expect.stringMatching(/Z$/) });
});

test("open_view moves the page, and only to what exists", async () => {
  swapReport(structuredClone(simple) as unknown as Report);
  const scrolled = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  await run("open_view", { view: "incidents" });
  expect(location.hash).toBe("#incidents");
  expect(scrolled).toHaveBeenCalledWith(0, 0);
  await run("open_view", { public_key: simple.nodes[0].pk });
  expect(location.hash).toBe("#node=" + simple.nodes[0].pk);
  await expect(run("open_view", { public_key: "ab" })).rejects.toThrow("find_repeaters");
});

test("check_reach computes here, sends nothing, and says when it cannot", async () => {
  const fetched = vi.spyOn(globalThis, "fetch");
  swapReport(structuredClone(simple) as unknown as Report);
  await expect(run("check_reach", { lat: 50.85, lon: 4.35 })).rejects.toThrow("not available");
  await expect(run("check_reach", { lat: "50.85", lon: 4.35 })).rejects.toThrow("decimal degrees");
  const device = (db: number, height_m: number) => ({ db, height_m, spread_db: 0 });
  swapReport({ ...structuredClone(models), coverage: { ok: true, main: models.planner.main, sigma_db: 6,
    devices: { street: device(-20, 1.5), window: device(-14, 4), roof: device(0, 12) } } } as unknown as Report);
  const r = await run("check_reach", { lat: 50.85, lon: 4.35, device: "roof" });
  expect(r.probability).toBe(r.by_device.roof);
  expect(r.probability).toBeGreaterThan(r.by_device.street);
  expect(r).toMatchObject({ outside_region: false, best_repeaters: { length: 3 } });
  expect(r.best_repeaters[0].name).toMatch(/./);
  await expect(run("check_reach", { lat: 50.85, lon: 4.35, device: "boat" })).rejects.toThrow("street");
  expect(fetched).not.toHaveBeenCalled();
});
