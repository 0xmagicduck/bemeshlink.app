import { render, screen } from "@testing-library/react";
import { RouteProvider } from "@/app/route";
import { indexReport, type Report } from "@/lib/report";
import { bareReport, expertReport } from "@/test/fixtures";
import { Traffic } from "./Traffic";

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
  expect(screen.getByText("Median fan-out 19 observed transmissions per flood; median flood path 8 hops (p90 15); 98% of 13k regional floods were relayed at least once. Baseline: the same hours of the previous days.")).toBeInTheDocument();
});

test("a report without traffic says so instead of drawing empty charts", () => {
  show(bareReport());
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Traffic & airtime");
  expect(screen.getByText("Not in this snapshot.")).toBeInTheDocument();
  expect(screen.queryByRole("img")).toBeNull();
});
