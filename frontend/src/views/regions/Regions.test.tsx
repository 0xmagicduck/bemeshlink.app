import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { indexReport, type Report } from "@/lib/report";
import { RouteProvider } from "@/app/route";
import { simpleReport } from "@/test/fixtures";
import { Regions } from "./Regions";

function show(hash: string, report: Report = simpleReport()) {
  history.replaceState(null, "", hash);
  indexReport(report);
  return render(<RouteProvider><Regions report={report} /></RouteProvider>);
}
const detail = () => screen.getByRole("region", { name: "Province in detail" });

afterEach(() => { delete document.documentElement.dataset.mode; }); afterEach(() => history.replaceState(null, "", "#"));

test("the whole country opens first: what is out, and nothing chosen", () => {
  show("#regions");
  expect(within(detail()).getByRole("heading", { level: 2 })).toHaveTextContent("Belgium");
  expect(within(detail()).queryByText("Health score and what makes it")).toBeNull();
  expect(within(detail()).getByRole("link", { name: /Its repeaters/ })).toHaveAttribute("href", "#repeaters");
});

test("an area with too few followed repeaters is not judged, and its score says what it borrows", async () => {
  show("#regions?area=be-wlx");
  expect(within(detail()).getByRole("heading", { level: 2 })).toHaveTextContent("Luxembourg (province)");
  expect(detail()).toHaveTextContent("Too few followed repeaters to judge this area");
  expect(within(detail()).getByRole("link", { name: /incidents|Outages/ })).toHaveAttribute("href", "#incidents?area=be-wlx");
  await userEvent.click(within(detail()).getByText("Health score and what makes it"));
  expect(detail()).toHaveTextContent("Approx. 90% range 28.6–40.3 · Mostly borrowed");
  await userEvent.click(within(detail()).getByRole("button", { name: /Repeater reliability/ }));
  expect(detail()).toHaveTextContent("Measured here: 12. 64% of the value comes from Wallonia, as the area has few repeaters.");
});

test("the table: an area picked and an order kept in the address", async () => {
  show("#regions");
  const table = screen.getByRole("table", { name: "Province by province" });
  await userEvent.click(within(table).getByRole("button", { name: /Walloon Brabant/ }));
  expect(location.hash).toBe("#regions?area=be-wbr");
  expect(within(detail()).getByRole("heading", { level: 2 })).toHaveTextContent("Walloon Brabant");
  await userEvent.click(within(table).getByRole("button", { name: "Rarely heard" }));
  expect(location.hash).toBe("#regions?area=be-wbr&sort=rare");
  await userEvent.click(within(detail()).getByRole("button", { name: "Whole country" }));
  expect(location.hash).toBe("#regions?sort=rare");
});

test("what no province holds is said under the table, so the totals add up", () => {
  const r = simpleReport();
  r.nodes = [...r.nodes, { pk: "ffff01", name: "Nowhere", status: "down", region: "be", area: null, measurable: true, importance: 0, outage_start: 1 }];
  const before = r.nodes.filter((n) => n.region && n.status !== "retired" && !(n.area as string in (r.areas ?? {})));
  show("#regions", r);
  expect(screen.getByText(/Counted in the totals without a position in Belgium/)).toHaveTextContent(`${before.filter((n) => n.measurable !== false).length} followed`);
});

test("the map selects an area; Expert reads it by score, with its alert", async () => {
  document.documentElement.dataset.mode = "expert";
  const r = simpleReport();
  (r.areas as Record<string, { alert: unknown }>)["be-bru"].alert = { baseline: 80, threshold: 5 };
  show("#regions?area=be-bru", r);
  expect(detail()).toHaveTextContent("Health dropping: usually 80, now below it by more than 5 points.");
  const map = screen.getByRole("group", { name: "Health by province" });
  expect(within(map).getAllByRole("button")).toHaveLength(11);   // the provinces and Brussels: Flanders and Wallonia have no outline of their own
  await userEvent.click(within(map).getByRole("button", { name: "Namur · No score" }));
  expect(location.hash).toBe("#regions?area=be-wna");
  await userEvent.click(screen.getByRole("radio", { name: "Outages" }));
  expect(location.hash).toBe("#regions?area=be-wna&by=service");
});

test("Expert: a score on too few followed repeaters does not colour the map", () => {
  document.documentElement.dataset.mode = "expert";
  const r = simpleReport();
  Object.assign((r.areas as Record<string, object>)["be-wna"], { value: 12 });
  show("#regions", r);
  expect(within(screen.getByRole("group", { name: "Health by province" })).getByRole("button", { name: "Namur · Too few followed repeaters to judge" })).toBeInTheDocument();
});

test("a report without areas or score: an explicit note, no map, no throw", () => {
  const r = simpleReport() as Record<string, unknown>;
  delete r.areas;
  delete r.score;
  show("#regions", r as unknown as Report);
  expect(screen.getByText("No area below this one.")).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "Health by province" })).toBeNull();
});
