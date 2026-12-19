import { render, screen, within } from "@testing-library/react";
import { RouteProvider } from "@/app/route";
import { indexReport, type Report } from "@/lib/report";
import { bareReport, expertReport } from "@/test/fixtures";
import { Validation } from "./Validation";

function show(report: Report) {
  indexReport(report);
  return render(<RouteProvider><Validation report={report} /></RouteProvider>);
}
const cells = (row: HTMLElement) => within(row).getAllByRole("cell").map((c) => c.textContent);
const rowOf = (table: string, name: RegExp) => within(screen.getByRole("table", { name: table })).getByRole("row", { name });

test("prospective scores, delivery, margins and airtime read the report", () => {
  show(expertReport());
  expect(cells(rowOf("Prospective scores", /All prospective probes/))).toEqual(["All prospective probes", "71", "54", "0.374", "1.103", "0.396", "0.479"]);
  expect(cells(rowOf("Prospective scores", /Window/))).toEqual(["Window", "0", "0", "—", "—", "—", "—"]);
  expect(cells(rowOf("Prospective scores", /2026-12-14/))).toEqual(["2026-12-14", "15", "15", "0.227", expect.any(String), expect.any(String), expect.any(String)]);
  expect(cells(rowOf("Reliability and sample sizes", /^0%–10%/))).toEqual(["0%–10%", "100%", "14", "9", "70.1%–100%"]);
  expect(screen.getByRole("img", { name: "Predicted against observed reception" })).toBeInTheDocument();
  expect(within(screen.getByRole("table", { name: "Distance to nearest main-mesh repeater" })).getAllByRole("row").slice(1).map((r) => cells(r)[0]))
    .toEqual(["0–1 km", "1–3 km", "3–10 km", "10+ km"]);
  expect(cells(rowOf("Delivery and redundancy", /RRY316/))).toEqual(["BE-KSD-RRY316-RPT → BE-BGS-RRY120-OBS", "46", "0%", "0%–7.7%"]);
  expect(cells(rowOf("Emitter delivery and receiver redundancy", /TMGEEL01/))).toEqual(["🇧🇪TMGEEL01", "0%", "0 / 13"]);
  expect(screen.getByText(/successfully received packets only\. -10 dB$/)).toBeInTheDocument();
  expect(cells(rowOf("Measured link margins", /PerksMC/))).toEqual(["NL-ZAK-RP01-PerksMC → NL-MRN-RP Meerssen", "5 dB", "3 dB", "1202"]);
  const air = screen.getByRole("region", { name: "Flood airtime accounting" });
  expect(air).toHaveTextContent("Floods12986Total airtime270,206.2 sMean airtime per flood20.807 sRelay overhead share96%Sub-band869.4-869.65 MHz");
  expect(cells(rowOf("Duty cycle by repeater", /BO-Center/))).toEqual(["DE-NW-BO-Center", "869.4-869.65 MHz", "0%", "0.02%"]);
});

test("a store without validation, delivery, margins or airtime says so for each", () => {
  show(bareReport());
  expect(screen.getByText("Validation unavailable in this snapshot.")).toBeInTheDocument();
  expect(screen.getAllByText("Not in this snapshot.")).toHaveLength(3);
  expect(screen.queryByRole("table")).toBeNull();
});
