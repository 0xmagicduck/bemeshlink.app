import { cleanup, render, screen, within } from "@testing-library/react";
import { RouteProvider } from "@/app/route";
import { indexReport, type Report } from "@/lib/report";
import { bareReport, expertReport } from "@/test/fixtures";
import { Validation } from "./Validation";

function show(report: Report, part = "") {
  cleanup();
  history.replaceState(null, "", part ? `#validation?part=${part}` : "#validation");
  indexReport(report);
  return render(<RouteProvider><Validation report={report} /></RouteProvider>);
}
const cells = (row: HTMLElement) => within(row).getAllByRole("cell").map((c) => c.textContent);
const rowOf = (table: string, name: RegExp) => within(screen.getByRole("table", { name: table })).getByRole("row", { name });

test("prospective scores, delivery, margins and airtime read the report", () => {
  show(expertReport(), "coverage");
  expect(cells(rowOf("Prospective scores", /All prospective probes/))).toEqual(["All prospective probes", "71", "54.0", "0.374", "1.103", "0.396", "0.479"]);
  expect(cells(rowOf("Prospective scores", /Window/))).toEqual(["Window", "0", "0.0", "—", "—", "—", "—"]);
  expect(cells(rowOf("Prospective scores", /2026-12-14/))).toEqual(["2026-12-14", "15", "15.0", "0.227", expect.any(String), expect.any(String), expect.any(String)]);
  expect(screen.getByRole("article")).toHaveTextContent("71 pings sent after the map have tested it.");
  expect(screen.getByRole("img", { name: "Predicted against observed reception" })).toBeInTheDocument();
  expect(rowOf("Distance to nearest main-mesh repeater", /^Distance/)).toBeInTheDocument();
  expect(within(screen.getByRole("table", { name: "Distance to nearest main-mesh repeater" })).getAllByRole("row").slice(1).map((r) => cells(r)[0]))
    .toEqual(["0–1 km", "1–3 km", "3–10 km", "10+ km"]);
  show(expertReport(), "links");
  expect(cells(rowOf("Delivery and redundancy", /RRY316/))).toEqual(["BE-KSD-RRY316-RPT → BE-BGS-RRY120-OBS", "46", "0%", "0–7.7%", "—", "—"]);
  expect(cells(rowOf("Emitter delivery and receiver redundancy", /TMGEEL01/))).toEqual(["🇧🇪TMGEEL01", "0%", "0 / 13"]);
  expect(screen.getByText(/^How far above the −10 dB decode threshold/)).toBeInTheDocument();
  expect(cells(rowOf("Measured link margins", /PerksMC/))).toEqual(["NL-ZAK-RP01-PerksMC → NL-MRN-RP Meerssen", "5.0 dB", "3.0 dB", "1,202"]);
  show(expertReport(), "airtime");
  const air = screen.getByRole("region", { name: "Flood airtime accounting" });
  expect(air).toHaveTextContent("Floods12,986Total airtime3.1 dMean airtime per flood20.8 sRelay overhead share96%Sub-band869.4–869.65 MHz");
  expect(cells(rowOf("Duty cycle by repeater", /BO-Center/))).toEqual(["DE-NW-BO-Center", "869.4–869.65 MHz", "0%", "0.02%"]);
});

test("a store without validation, delivery, margins or airtime says so for each", () => {
  show(bareReport());
  expect(screen.getAllByText("not checked yet")).toHaveLength(4);
  show(bareReport(), "coverage");
  expect(screen.getByText("Validation unavailable in this snapshot.")).toBeInTheDocument();
  expect(screen.queryByRole("table")).toBeNull();
  show(bareReport(), "links");
  expect(screen.getAllByText("Not in this snapshot.")).toHaveLength(2);
  show(bareReport(), "airtime");
  expect(screen.getByText("Not in this snapshot.")).toBeInTheDocument();
});

test("the summary says what each model is worth, and a handful of pings proves nothing either way", () => {
  const report = expertReport();
  const v = report.validation as { overall: object; heard_24h?: object };
  const bin = { bin: [0.7, 0.8], n: 84, n_effective: 84, predicted: 0.76, observed: 0.83, ci95: [0.74, 0.9] };
  v.heard_24h = { ok: true, days: 3, forecast: { n: 2079, n_effective: 2079, brier: 0.08, log_loss: 0.26, auc: 0.94, ece: 0.03, skill: 0.571, reliability: [bin] } };
  v.overall = { ...v.overall, n: 12, n_effective: 9, skill: -0.4 };
  show(report);
  expect(screen.getByText("The forecast of which repeaters will be heard tomorrow makes 57% less error than a constant guess.")).toBeInTheDocument();
  const T = "What each model is worth";
  expect(cells(rowOf(T, /24 hours/)).slice(1)).toEqual(["57% less error than a constant guess", "2,079 forecasts over 3 days"]);
  expect(cells(rowOf(T, /this street/)).slice(1)).toEqual(["too few pings", "12 pings sent after the map"]);
  expect(screen.getByRole("link", { name: "Is there coverage in this street?" })).toHaveAttribute("href", "#validation?part=coverage");
  expect(screen.getByRole("img", { name: "Predicted against observed reception" })).toBeInTheDocument();
  show(report, "coverage");
  expect(screen.getByRole("article")).toHaveTextContent("12 pings sent after the map have tested it. That is too few to judge it.");
  v.overall = { ...v.overall, n: 640, n_effective: 500, skill: 0.23 };
  show(report, "coverage");
  expect(screen.getByRole("article")).toHaveTextContent("Result: 23% less error than a constant guess.");
});

test("the links part names the one that falls shortest of its distance", () => {
  const report = expertReport();
  const l = (report.delivery as { links: { predicted?: number; kind?: string }[] }).links[0];
  Object.assign(l, { predicted: 0.75, kind: "observer" });
  show(report, "links");
  expect(screen.getByRole("article")).toHaveTextContent("0% of packets get through, against 75% usual at this distance.");
});
