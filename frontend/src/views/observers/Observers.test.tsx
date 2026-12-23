import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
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
  expect(cells).toEqual(["BE-BRU-BécodokBRU · in region · v1.18.0.6-observer-860011d", "3 h 31", "15.1k", "331", "35.1k", "14.8k", "3", "—", "3.0 dB", "−4.7 ±0.8 dB", "−101 dBm (reported)"]);
  expect(within(rows()[0]).getAllByRole("cell")[6]).toHaveTextContent(/^0$/);
  await userEvent.click(screen.getByRole("button", { name: "Observer" }));
  expect(rows()[0]).toHaveTextContent("BE-EGM-RRY112-OBS01🔋");
});

test("the noise floor is the one measured from the RSSI, as on the Radio page, and one silent observer reads in the singular", () => {
  const report = expertReport(), all = report.observers as unknown as { id: string; name: string; silent: boolean; last_seen_h: number }[];
  all.forEach((o, i) => { o.silent = i === 0; o.last_seen_h = 5; });
  show({ ...report, radio: { receivers: [{ id: all[0].id, noise_dbm: -86.5, noise_basis: "rssi" }] } } as unknown as Report);
  expect(rows().find((r) => r.textContent!.includes(all[0].name.trim()))).toHaveTextContent(/−8[67] dBm$/);
  expect(screen.getByRole("article")).toHaveTextContent("One went silent although others still receive:");
});

// the list is virtual: jsdom has no layout, so give its scrolling box a height
const layout = () => { for (const side of ["client", "offset"] as const) vi.spyOn(HTMLElement.prototype, `${side}Height`, "get").mockReturnValue(640); };
afterEach(() => { vi.restoreAllMocks(); });

test("the repeaters nobody identified are listed with what that proves, and only when the map was read", () => {
  layout();
  const report = expertReport();
  const { unmount } = show(report);
  expect(screen.queryByRole("region", { name: "Repeaters no observer has identified" })).toBeNull();
  unmount();
  show({ ...report, unheard: { source: "map.meshcore", link: "https://map.example", fetched: report.meta.now, days: 7, listed: 40, count: 1, areas: {},
    items: [{ pk: "ab".repeat(32), name: "BE-ARL-Quiet", type: 2, lat: 49.7, lon: 5.8, advert_h: 12, area: null }] } } as unknown as Report);
  const region = screen.getByRole("region", { name: "Repeaters no observer has identified" });
  expect(region).toHaveTextContent("1 of the 40 repeaters announced on the MeshCore map in the last 7 days were never identified here. That does not make them silent");
  expect(within(region).getByRole("row", { name: /BE-ARL-Quiet/ })).toBeInTheDocument();
});

test("a store with no observer says so", () => {
  show(bareReport());
  expect(screen.getByText("Not in this snapshot.")).toBeInTheDocument();
  expect(screen.queryByRole("table")).toBeNull();
});
