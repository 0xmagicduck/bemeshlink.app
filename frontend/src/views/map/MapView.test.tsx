import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";

vi.mock("@/lib/engines/atlas", async (real) => ({
  ...(await real<typeof import("@/lib/engines/atlas")>()),
  webglAvailable: () => true,
  createAtlas: vi.fn(),
}));
vi.mock("@/lib/engines/relief", () => ({ createRelief: vi.fn() }));

import { createAtlas } from "@/lib/engines/atlas";
import { RouteProvider } from "@/app/route";
import { indexReport, type Report } from "@/lib/report";
import { fullReport } from "@/test/fixtures";
import { AtlasStage } from "./Atlas";
import { MapView } from "./MapView";

const engine = () => ({
  ready: Promise.resolve(), show: vi.fn(), hide: vi.fn(), setPaused: vi.fn(), zoomIn: vi.fn(), zoomOut: vi.fn(), fit: vi.fn(),
  destroy: vi.fn(), setTheme: vi.fn(), project: vi.fn(() => null), reach: vi.fn(), center: vi.fn(), focus: vi.fn(),
});

function open(hash: string, report: Report = fullReport()) {
  history.replaceState(null, "", hash);
  const e = engine();
  vi.mocked(createAtlas).mockReset().mockReturnValue(e as never);
  indexReport(report);
  render(<RouteProvider><AtlasStage><MapView report={report} /></AtlasStage></RouteProvider>);
  return e;
}

beforeEach(() => localStorage.clear());

test("a layer switch writes the layer to the address and redraws the map with it", async () => {
  const e = open("#map");
  await userEvent.click(screen.getByRole("checkbox", { name: "Links between repeaters" }));
  expect(location.hash).toBe("#map?links=1");
  expect(e.show).toHaveBeenLastCalledWith({ view: "map", mode: "simple", params: { links: "1" } });
  await userEvent.click(screen.getByRole("checkbox", { name: "Links between repeaters" }));
  expect(location.hash).toBe("#map");
});

test("#map?reach=1 puts the focus on the position button, once", () => {
  const report = fullReport() as Report & { planner?: unknown };
  report.planner = { ok: true, grid: { lat0: 50, lon0: 4, kx: 71, ky: 111 }, nodes: {} };
  (report as unknown as { coverage: Record<string, unknown> }).coverage = { ok: true, main: [] };
  open("#map?reach=1", report);
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "Use my position" }));
});

test("without a radio model the reach check says it is off and the map click does nothing", () => {
  const e = open("#map");
  expect(screen.getByRole("button", { name: "Use my position" })).toBeDisabled();
  expect(screen.getByText("The radio model is not available in this snapshot, so this check is off.")).toBeInTheDocument();
  const { onPoint } = vi.mocked(createAtlas).mock.calls[0][1] as { onPoint: (lat: number, lon: number) => void };
  act(() => onPoint(50.85, 4.35));
  expect(e.reach).not.toHaveBeenCalled();
});

test("the map view names itself with a heading, so a link to it gives focus a place to land", () => {
  open("#map");
  expect(screen.getByRole("heading", { level: 1, name: "Map & topology" })).toBeTruthy();
});
