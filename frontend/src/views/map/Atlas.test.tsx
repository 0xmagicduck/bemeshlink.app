import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useEffect } from "react";
import { vi } from "vitest";

vi.mock("@/lib/engines/atlas", async (real) => ({
  ...(await real<typeof import("@/lib/engines/atlas")>()),
  webglAvailable: vi.fn(() => false),
  createAtlas: vi.fn(),
}));
vi.mock("@/lib/engines/relief", () => ({ createRelief: vi.fn() }));

import { createAtlas, webglAvailable } from "@/lib/engines/atlas";
import { AtlasStage, useAtlas } from "./Atlas";
import { AtlasLegend } from "./AtlasLegend";
import { RouteProvider } from "@/app/route";
import type { Report } from "@/lib/report";

const fakeEngine = () => ({
  ready: Promise.resolve(), show: vi.fn(), hide: vi.fn(), setPaused: vi.fn(), zoomIn: vi.fn(), zoomOut: vi.fn(), fit: vi.fn(),
  destroy: vi.fn(), setTheme: vi.fn(), project: vi.fn(() => null),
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

test("the map key counts the region's repeaters in service by state", () => {
  const node = (pk: string, status: string, region = "be") => ({ pk, status, region, lat: 50.8, lon: 4.3 });
  const report = {
    meta: { generated: 0, window_h: 24, region: {} },
    nodes: [node("a", "up"), node("b", "up"), node("c", "down"), node("d", "retired"), node("e", "up", "")],
    edges: [], observers: [],
  } as unknown as Report;
  render(<AtlasLegend report={report} state={{ view: "home", mode: "simple", params: {} }} ripples={false} />);
  const up = screen.getByRole("img", { name: "Up" }).closest("li")!;
  expect(up).toHaveTextContent("2");
  expect(screen.getByRole("img", { name: "Down" }).closest("li")).toHaveTextContent("1");
  expect(screen.queryByRole("img", { name: /Retired/ })).toBeNull();
  expect(screen.getByText("2 of 3 repeaters relay normally. Open the Repeaters view for the full list.")).toBeInTheDocument();
});

test("during a replay the key counts the hour the map shows", () => {
  const node = (pk: string, status: string) => ({ pk, status, region: "be", lat: 50.8, lon: 4.3 });
  const report = { meta: { generated: 0, window_h: 24, region: {} }, nodes: [node("a", "up"), node("b", "up"), node("c", "up")], edges: [], observers: [] } as unknown as Report;
  render(<AtlasLegend report={report} state={{ view: "map", mode: "simple", params: {} }} ripples={false} codes={{ a: "D", b: "d" }} />);
  expect(screen.getByRole("img", { name: "Down" }).closest("li")).toHaveTextContent("2");
  expect(screen.queryByRole("img", { name: "Up" })).toBeNull();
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
