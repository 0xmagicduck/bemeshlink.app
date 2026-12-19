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
const detail = () => screen.getByRole("region", { name: "Area detail" });

afterEach(() => history.replaceState(null, "", "#"));

test("the weakest area opens first, with what it borrows from its region", async () => {
  show("#regions");
  expect(within(detail()).getByRole("heading", { level: 2 })).toHaveTextContent("Luxembourg (province)");
  expect(detail()).toHaveTextContent("35 Impaired · Approx. 90% range 28.6–40.3 · Mostly borrowed");
  const pillars = within(detail()).getAllByRole("button", { expanded: false });
  expect(pillars).toHaveLength(6);
  await userEvent.click(within(detail()).getByRole("button", { name: /Repeater reliability/ }));
  expect(detail()).toHaveTextContent("Measured here: 12. 64% of the value comes from Wallonia, as the area has few repeaters.");
  expect(detail()).toHaveTextContent("No repeater of the area is measured for this pillar: the level of Wallonia.");
});

test("the ranked table: best first, its order and the chosen area kept in the address", async () => {
  show("#regions");
  const table = screen.getByRole("table", { name: "Areas ranked" });
  const first = within(table).getAllByRole("row")[1];
  expect(within(first).getAllByRole("cell").map((c) => c.textContent)).toEqual(
    ["Brussels", "74 71–77", "Measured", "51 / 54", "", ""]);
  await userEvent.click(within(table).getByRole("button", { name: /Walloon Brabant/ }));
  expect(location.hash).toBe("#regions?area=be-wbr");
  expect(within(detail()).getByRole("heading", { level: 2 })).toHaveTextContent("Walloon Brabant");
  await userEvent.click(within(table).getByRole("button", { name: "Evidence" }));
  expect(location.hash).toBe("#regions?area=be-wbr&sort=evidence");
});

test("#regions?area=… (the home's links) opens that area; the map selects too", async () => {
  const r = simpleReport();
  (r.areas as Record<string, { alert: unknown }>)["be-bru"].alert = { baseline: 80, threshold: 5 };
  show("#regions?area=be-bru", r);
  expect(within(detail()).getByRole("heading", { level: 2 })).toHaveTextContent("Brussels");
  expect(detail()).toHaveTextContent("Health dropping: usually 80, now below it by more than 5 points.");
  const map = screen.getByRole("group", { name: "Health by area" });
  expect(within(map).getAllByRole("button")).toHaveLength(11)   // the provinces and Brussels: Flanders and Wallonia have no outline of their own;
  await userEvent.click(within(map).getByRole("button", { name: "Namur · No score" }));
  expect(location.hash).toBe("#regions?area=be-wna");
  expect(detail()).toHaveTextContent("No score");
});

test("a report without areas or score: an explicit note, no map, no throw", () => {
  const r = simpleReport() as Record<string, unknown>;
  delete r.areas;
  delete r.score;
  show("#regions", r as unknown as Report);
  expect(screen.getByText("No area below this one.")).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "Health by area" })).toBeNull();
});
