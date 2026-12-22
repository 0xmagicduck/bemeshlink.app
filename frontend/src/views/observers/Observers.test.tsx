import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RouteProvider } from "@/app/route";
import { indexReport, type Report } from "@/lib/report";
import { bareReport, expertReport } from "@/test/fixtures";
import { Observers } from "./Observers";

function show(report: Report) {
  indexReport(report);
  return render(<RouteProvider><Observers report={report} /></RouteProvider>);
}
const rows = () => within(screen.getByRole("table", { name: "Observers" })).getAllByRole("row").slice(1);

test("each observer's contribution, by regional evidence first", async () => {
  show(expertReport());
  expect(rows().map((r) => within(r).getAllByRole("cell")[0].querySelector("b")?.textContent))
    .toEqual(["BE-BRE-ON8AR🔋", "BE-BRU-Bécodok", "BE-DUF-SiSCD-01", "BE-EGM-RRY112-OBS01🔋"]);
  const cells = within(rows()[1]).getAllByRole("cell").map((c) => c.textContent);
  expect(cells).toEqual(["BE-BRU-BécodokBRU · in region · v1.18.0.6-observer-860011d", "15.1k", "331", "35.1k", "14.8k", "3", "3 dB", "−4.7 ±0.8 dB", "-101 dBm", "3 h 31"]);
  expect(within(rows()[0]).getAllByRole("cell")[5]).toHaveTextContent(/^0$/);
  await userEvent.click(screen.getByRole("button", { name: "Observer" }));
  expect(rows()[0]).toHaveTextContent("BE-EGM-RRY112-OBS01🔋");
});

test("a store with no observer says so", () => {
  show(bareReport());
  expect(screen.getByText("Not in this snapshot.")).toBeInTheDocument();
  expect(screen.queryByRole("table")).toBeNull();
});
