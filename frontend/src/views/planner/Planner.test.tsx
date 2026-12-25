import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";

vi.mock("@/lib/engines/atlas", async (real) => ({ ...(await real<typeof import("@/lib/engines/atlas")>()), webglAvailable: () => true }));
vi.mock("@/lib/engines/minimap", async (real) => ({ ...(await real<typeof import("@/lib/engines/minimap")>()), createMiniMap: vi.fn() }));

import { createMiniMap } from "@/lib/engines/minimap";
import { indexReport, type Report } from "@/lib/report";
import { RouteProvider } from "@/app/route";
import { bareModelsReport, modelsReport } from "@/test/fixtures";
import { Planner } from "./Planner";

const engine = () => ({ ready: Promise.resolve(), set: vi.fn(), image: vi.fn(() => Promise.resolve()), fit: vi.fn(), center: vi.fn(), setTheme: vi.fn(), setDepth: vi.fn(), turn: vi.fn(), destroy: vi.fn() });

function show(report: Report = modelsReport(), hash = "#planner") {
  history.replaceState(null, "", hash);
  const e = engine();
  vi.mocked(createMiniMap).mockReset().mockReturnValue(e as never);
  indexReport(report);
  render(<RouteProvider><Planner report={report} /></RouteProvider>);
  return e;
}
const figure = (label: string) => screen.getAllByRole("listitem").find((li) => li.firstChild?.textContent === label)!;
const objective = (name: string) => within(screen.getByRole("region", { name: "Where a new repeater or observer would help most" })).getByRole("button", { name });
const side = () => screen.getByRole("region", { name: "Selected site" });
const lastSet = (e: ReturnType<typeof engine>, group: string) => e.set.mock.calls.filter(([g]) => g === group).at(-1)![1];

afterEach(() => history.replaceState(null, "", "#"));

test("the key figures, the plan and the first step read as the legacy planner on the production report", () => {
  const e = show();
  expect(figure("Residents within handheld reach")).toHaveTextContent("16%");
  expect(figure("Residents within handheld reach")).toHaveTextContent("about 2.3M residents expected");
  expect(figure("Hanging on one repeater")).toHaveTextContent("71 / 476");
  expect(figure("Outside the main mesh")).toHaveTextContent("60");
  expect(figure("A single neighbour")).toHaveTextContent("115");
  expect(side()).toHaveTextContent("Step 1 of the plan");
  expect(side()).toHaveTextContent("0.5 km W of BE-BRU-1140-roof-solar");
  expect(objective("Deployment plan")).toHaveAttribute("aria-pressed", "true");
  expect(lastSet(e, "sites").map((f: { pin: { text: string } }) => f.pin.text)).toEqual(["1", "2", "3"]);
  const plan = screen.getByRole("table", { name: "Repeater deployment sequence" });
  expect(within(plan).getAllByRole("row")).toHaveLength(4);
  expect(within(plan).getAllByRole("row")[1]).toHaveTextContent("70 hanging on one repeater · 476 in the main mesh · 2,361,111 residents reached");
  expect(within(screen.getByRole("table", { name: "Upgrades that pay off" })).getAllByRole("row")).toHaveLength(7);
});

test("the planner's coverage is green where a handheld gets through at least one time in two, grey under", () => {
  const cells = (modelsReport().planner as { coverage: { cells: [number, number, number][] } }).coverage.cells;
  const drawn = lastSet(show(), "coverage") as { fill: string }[];
  expect(drawn.filter((c) => c.fill === "--green")).toHaveLength(cells.filter(([, , p]) => p >= 0.5).length);
  expect(drawn.filter((c) => c.fill !== "--green").map((c) => c.fill)).toEqual(cells.filter(([, , p]) => p >= 0.2 && p < 0.5).map(() => "--ink-2"));
});

test("with a site for every province, the planner opens on them and says which one helps most", () => {
  const report = modelsReport();
  const P = report.planner as { coverage: Record<string, unknown>[]; provinces?: unknown };
  P.provinces = [{ ...P.coverage[0], area: "BE-WLG" }, { ...P.coverage[1], area: "BE-WNA" }];
  show(report);
  expect(objective("By province")).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByText(/^The new repeater that would help most: /)).toBeInTheDocument();
  expect(within(screen.getByRole("table", { name: "Best site of each province" })).getAllByRole("row")).toHaveLength(3);
});

test("placing a site on the map scores it there and draws its links", () => {
  const e = show();
  const { onPoint } = vi.mocked(createMiniMap).mock.calls[0][1] as { onPoint: (lat: number, lon: number) => void };
  act(() => onPoint(50.86, 4.39));
  expect(side()).toHaveTextContent("Site simulation · Average rooftop (0 dB)");
  expect(side()).toHaveTextContent("P(joins the main mesh)100%");
  expect(side()).toHaveTextContent("Residents gained (expected)17,901");
  expect(side()).toHaveTextContent("Handheld coverage gained2.1 km²");
  expect(side()).toHaveTextContent("Resilience gain14.5");
  expect(side()).toHaveTextContent("Links expected22.5 · 11 likely");
  expect(screen.getByRole("spinbutton", { name: "Latitude" })).toHaveValue(50.86);
  expect(lastSet(e, "pick")).toHaveLength(11);   // ten link lines and the ring
});

test("a site typed in by its coordinates is scored with the chosen site quality", async () => {
  const e = show();
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Site tested on click" }), "12");
  const lat = screen.getByRole("spinbutton", { name: "Latitude" }), lon = screen.getByRole("spinbutton", { name: "Longitude" });
  await userEvent.clear(lat); await userEvent.type(lat, "50.86");
  await userEvent.clear(lon); await userEvent.type(lon, "4.39");
  await userEvent.click(screen.getByRole("button", { name: "Test site" }));
  expect(side()).toHaveTextContent("Site simulation · Tower or hilltop (+12 dB)");
  expect(e.center).toHaveBeenCalledWith(50.86, 4.39);
});

test("an objective is kept in the address and observer sites list the repeaters they would hear", async () => {
  show(modelsReport(), "#planner?obj=coverage");
  expect(objective("Coverage")).toHaveAttribute("aria-pressed", "true");
  expect(side()).toHaveTextContent("Coverage site #1");
  await userEvent.click(objective("Observer sites"));
  expect(location.hash).toBe("#planner?obj=observer");
  expect(side()).toHaveTextContent("Observer site #1");
  expect(side()).toHaveTextContent("An observer here would hear 5 repeaters currently heard by at most 2 observers.");
  await userEvent.click(objective("Deployment plan"));
  expect(location.hash).toBe("#planner");
});

test("a report without a planner says so instead of throwing", () => {
  show(bareModelsReport());
  expect(screen.getByText("Planner unavailable · radio model unavailable")).toBeInTheDocument();
  expect(createMiniMap).not.toHaveBeenCalled();
});
