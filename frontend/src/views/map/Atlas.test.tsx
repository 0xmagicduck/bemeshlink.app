import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useEffect } from "react";
import { vi } from "vitest";

vi.mock("@/lib/engines/atlas", async (real) => ({
  ...(await real<typeof import("@/lib/engines/atlas")>()),
  webglAvailable: vi.fn(() => false),
  createAtlas: vi.fn(),
}));

import { coverageClasses, createAtlas, webglAvailable } from "@/lib/engines/atlas";
import { AtlasStage, useAtlas } from "./Atlas";
import { AtlasLegend } from "./AtlasLegend";
import { RouteProvider } from "@/app/route";
import type { Report } from "@/lib/report";

const fakeEngine = () => ({
  ready: Promise.resolve(), show: vi.fn(), hide: vi.fn(), setPaused: vi.fn(), zoomIn: vi.fn(), zoomOut: vi.fn(), fit: vi.fn(),
  destroy: vi.fn(), setTheme: vi.fn(), setDepth: vi.fn(), setLiving: vi.fn(), turn: vi.fn(), project: vi.fn(() => null),
});

beforeEach(() => {
  localStorage.clear();
  vi.mocked(webglAvailable).mockReturnValue(false);
  vi.mocked(createAtlas).mockReset();
});

test("without WebGL the map says so and the engine never starts", () => {
  render(<RouteProvider><AtlasStage /></RouteProvider>);
  expect(screen.getByRole("status")).toHaveTextContent("This browser cannot draw the map (WebGL is off).");
  expect(createAtlas).not.toHaveBeenCalled();
});

test("the pause control freezes the ripples and is remembered", async () => {
  localStorage.setItem("mi-stage", "plan");
  const engine = fakeEngine();
  vi.mocked(webglAvailable).mockReturnValue(true);
  let near = (_: boolean) => {};
  vi.mocked(createAtlas).mockImplementation(((_el: unknown, o: { onNear(on: boolean): void }) => { near = o.onNear; return engine; }) as never);
  render(<RouteProvider><AtlasStage /></RouteProvider>);
  expect(screen.queryByRole("button", { name: "Pause animation" })).toBeNull();   // seen from afar nothing moves
  act(() => near(true));
  await userEvent.click(screen.getByRole("button", { name: "Pause animation" }));
  const play = screen.getByRole("button", { name: "Play animation" });
  expect(play).toHaveAttribute("aria-pressed", "true");
  expect(engine.setPaused).toHaveBeenLastCalledWith(true);
  expect(localStorage.getItem("mi-motion")).toBe("paused");
});

test("a map that could not load is built again on demand, for the view that is open", async () => {
  const engine = fakeEngine();
  vi.mocked(webglAvailable).mockReturnValue(true);
  vi.mocked(createAtlas).mockImplementationOnce(((_el: unknown, o: { onError(): void }) => { queueMicrotask(o.onError); return fakeEngine(); }) as never).mockReturnValue(engine as never);
  render(<RouteProvider><AtlasStage /></RouteProvider>);
  await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
  expect(createAtlas).toHaveBeenCalledTimes(2);
  expect(engine.show).toHaveBeenCalledWith(expect.objectContaining({ view: "home" }));
  expect(screen.queryByText(/did not load/)).toBeNull();
});

test("the map key names the states drawn and leaves the counting to the pages", () => {
  const node = (pk: string, status: string, region = "be") => ({ pk, status, region, lat: 50.8, lon: 4.3 });
  const report = {
    meta: { generated: 0, window_h: 24, region: {} },
    nodes: [node("a", "up"), node("b", "up"), node("c", "down"), node("d", "retired"), node("e", "up", "")],
    edges: [], observers: [],
  } as unknown as Report;
  render(<AtlasLegend report={report} state={{ view: "home", mode: "simple", params: {} }} ripples={false} />);
  const key = screen.getByRole("group", { name: "Map key" });
  expect(key).toHaveTextContent(/^UpDown/);
  expect(key).not.toHaveTextContent(/No longer heard|2/);
  expect(screen.getByText("Followed repeaters in service: 2 of 3.")).toBeInTheDocument();
});

test("the key paints the coverage as the map does, and tells what was tested from what is calculated", () => {
  const report = { meta: { generated: 0, window_h: 24, region: {} }, nodes: [{ pk: "a", status: "up", region: "be", lat: 50.8, lon: 4.3 }], edges: [], observers: [],
    coverage: { ok: true }, evidence_layers: { measured: { cells: { rows: [[50.8, 4.3, 2, 1]] } } } } as unknown as Report;
  render(<AtlasLegend report={report} state={{ view: "map", mode: "simple", params: { reach: "1" } }} ripples={false} />);
  const key = screen.getByRole("group", { name: "Map key" });
  expect(key).toHaveTextContent("Works most of the time · ≥ 80%Works more often than it fails · ≥ 50%Uncertain: often fails · ≥ 20%Tested in the street");
  expect([...key.querySelectorAll<HTMLElement>(".atlas-key-coverage")].map((i) => i.style.getPropertyValue("--wash")))
    .toEqual(coverageClasses().map(([, ink, opacity]) => `color-mix(in srgb, var(${ink}) ${100 * opacity}%, transparent)`));
});

test("during a replay the key shows the states of that hour", () => {
  const node = (pk: string, status: string) => ({ pk, status, region: "be", lat: 50.8, lon: 4.3 });
  const report = { meta: { generated: 0, window_h: 24, region: {} }, nodes: [node("a", "up"), node("b", "up"), node("c", "up")], edges: [], observers: [] } as unknown as Report;
  render(<AtlasLegend report={report} state={{ view: "map", mode: "simple", params: {} }} ripples={false} codes={{ a: "D", b: "d" }} />);
  expect(screen.getAllByText("Down").length).toBeGreaterThan(0);
  expect(screen.queryByText("Up")).toBeNull();
});

test("a view can call the engine as it mounts, after the engine has turned to it", async () => {
  const calls: string[] = [];
  const engine = { ...fakeEngine(), show: vi.fn(() => { calls.push("show"); }), highlight: vi.fn(() => { calls.push("highlight"); }) };
  vi.mocked(webglAvailable).mockReturnValue(true);
  vi.mocked(createAtlas).mockReturnValue(engine as never);
  function View() { const atlas = useAtlas(); useEffect(() => { atlas?.atlas()?.highlight(["a"]); }, []); return null; }
  render(<RouteProvider><AtlasStage><View /></AtlasStage></RouteProvider>);
  expect(calls).toEqual(["show", "highlight"]);
});

test("the map is raised or laid flat on demand, and stays as chosen", async () => {
  localStorage.setItem("mi-stage", "plan");
  const engine = fakeEngine();
  vi.mocked(webglAvailable).mockReturnValue(true);
  vi.mocked(createAtlas).mockReturnValue(engine as never);
  render(<RouteProvider><AtlasStage /></RouteProvider>);
  expect(engine.setDepth).toHaveBeenLastCalledWith(false);
  expect(screen.queryByRole("button", { name: "Turn the map" })).toBeNull();
  await userEvent.click(screen.getByRole("radio", { name: "3D" }));
  expect(engine.setDepth).toHaveBeenLastCalledWith(true);
  expect(localStorage.getItem("mi-stage")).toBe("relief");
  await userEvent.click(screen.getByRole("button", { name: "Turn the map" }));
  expect(engine.turn).toHaveBeenCalled();
});

test("when the 3D engine does not load, the switch says what is drawn and 3D can be asked for again", async () => {
  localStorage.setItem("mi-stage", "relief");
  const engine = { ...fakeEngine(), setDepth: vi.fn(async (on: boolean) => (on ? false : undefined)) };
  vi.mocked(webglAvailable).mockReturnValue(true);
  vi.mocked(createAtlas).mockReturnValue(engine as never);
  render(<RouteProvider><AtlasStage /></RouteProvider>);
  expect(await screen.findByRole("radio", { name: "Plan", checked: true })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Turn the map" })).toBeNull();
  expect(localStorage.getItem("mi-stage")).toBe("relief");
  engine.setDepth.mockClear();
  await userEvent.click(screen.getByRole("radio", { name: "3D" }));
  expect(engine.setDepth).toHaveBeenCalledWith(true);
});

test("the scenery comes with the map in 3D, can be put away, and stays as chosen", async () => {
  localStorage.setItem("mi-stage", "relief");
  const engine = fakeEngine();
  vi.mocked(webglAvailable).mockReturnValue(true);
  vi.mocked(createAtlas).mockReturnValue(engine as never);
  render(<RouteProvider><AtlasStage /></RouteProvider>);
  expect(engine.setLiving).toHaveBeenLastCalledWith(true);
  await userEvent.click(screen.getByRole("button", { name: "Scenery", pressed: true }));
  expect(engine.setLiving).toHaveBeenLastCalledWith(false);
  expect(localStorage.getItem("mi-scenery")).toBe("off");
  expect(screen.getByRole("button", { name: "Scenery", pressed: false })).toBeInTheDocument();
  await userEvent.click(screen.getByRole("radio", { name: "Plan" }));
  expect(screen.queryByRole("button", { name: "Scenery" })).toBeNull();
});
