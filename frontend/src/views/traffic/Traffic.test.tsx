import { render, screen } from "@testing-library/react";
import { RouteProvider } from "@/app/route";
import { indexReport, type Report } from "@/lib/report";
import { bareReport, expertReport } from "@/test/fixtures";
import { Traffic } from "./Traffic";
import { heatCell, WhenWhere } from "./WhenWhere";

function show(report: Report) {
  indexReport(report);
  return render(<RouteProvider><Traffic report={report} /></RouteProvider>);
}

test("the hourly series, the mixes and the flood notes read the report's numbers", () => {
  show(expertReport());
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Traffic & airtime");
  expect(screen.getByRole("region", { name: "Relays by regional repeaters per hour" })).toHaveTextContent("Median of the same hour on previous days (dashed)");
  expect(screen.getByRole("img", { name: /^Request: 5,936 · Channel message: 3,143 · Direct message: 2,526/ })).toBeInTheDocument();
  expect(screen.getByRole("img", { name: /^Hops 0: 295 · 1: 589 .* 20\+: 571$/ })).toBeInTheDocument();
  expect(screen.getByText("1-byte path hashes · 4,651 (36%)")).toBeInTheDocument();
  expect(screen.getByText("Median fan-out 19 observed transmissions per flood; median flood path 8 hops (p90 15); 98% of 13k regional floods were relayed at least once.")).toBeInTheDocument();
});

test("a cell of the matrix never takes silence, or too little traffic, for a fault", () => {
  expect(heatCell(null, 100, 1, false)).toEqual({ value: null, label: "not collected" });
  expect(heatCell(0, 100, 0.2, false)).toEqual({ value: null, label: "nobody was listening" });
  expect(heatCell(0, 100, 1, false)).toMatchObject({ value: 0, step: -2 });
  expect(heatCell(3, 4, 1, false)).toEqual({ value: 3, plain: true, label: "3 relays" });
  expect(heatCell(3, 100, 1, true).step).toBeUndefined();
  expect(heatCell(30, 100, 1, false)).toMatchObject({ value: 30, step: -2, label: "30 relays, 30% of usual" });
  expect(heatCell(30, 100, 0.4, false).step).toBe(0);
  // an ordinary hour is the page itself; under and over it do not look alike
  expect([70, 95, 120, 150, 300].map((v) => heatCell(v, 100, 1, false).step)).toEqual([-1, 0, 0, 1, 2]);
});

test("a province nobody listens to is not observed, never a province with little traffic", () => {
  const report = expertReport(), t = report.traffic as { hours: number[] }, all = (v: number | null) => t.hours.map(() => v);
  const heat = { quiet: { relays: all(0), usual: all(0), seen: all(1), few: true }, deaf: { relays: all(0), usual: all(0), seen: all(0), few: true } };
  const few = { ratio: null, reason: "few" };
  render(<RouteProvider><WhenWhere report={{ ...report, traffic: { ...t, heat, areas: { quiet: few, deaf: few } } } as unknown as Report} /></RouteProvider>);
  expect(screen.getByRole("rowheader", { name: /quiet/ })).toHaveTextContent("too little traffic");
  expect(screen.getByRole("rowheader", { name: /deaf/ })).toHaveTextContent("Not observed");
});

test("a report without traffic says so instead of drawing empty charts", () => {
  show(bareReport());
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Traffic & airtime");
  expect(screen.getByText("Not in this snapshot.")).toBeInTheDocument();
  expect(screen.queryByRole("img")).toBeNull();
});
