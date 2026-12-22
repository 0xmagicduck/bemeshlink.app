import { render, screen, within } from "@testing-library/react";
import { RouteProvider } from "@/app/route";
import { indexReport, type Report } from "@/lib/report";
import { expertReport } from "@/test/fixtures";
import { Weeks } from "./Weeks";

function show(week: unknown) {
  const report = { ...expertReport(), uptime: { week } } as unknown as Report;
  indexReport(report);
  return render(<RouteProvider><Weeks report={report} /></RouteProvider>);
}

test("each place reads this week, then how far it moved; an area nobody could compare is left out", () => {
  show({ reason: null, from: null, repeaters: 412, up: [0.945, 0.921], outages: [31, 44], relays: [1200, 1000],
    areas: { "BE-WLG": { repeaters: 20, up: [0.9, 0.902], outages: [4, 4], relays: [100, 0] }, "BE-WLX": { repeaters: 0, up: null, outages: null, relays: null } } });
  expect(screen.getByText("On the 412 repeaters followed in both weeks.")).toBeInTheDocument();
  const rows = within(screen.getByRole("table")).getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell").slice(1).map((c) => c.textContent));
  expect(rows).toEqual([["94.5% +2.4 pt", "31 −13", "1,200 +20%"], ["90.0% stable", "4 stable", "—"]]);
});

test.each([["rules", /^The way an outage is judged changed.*First comparison from /], ["history", /^The record does not hold two full weeks yet\./], ["collection", /^Too many hours were not collected/]])(
  "weeks that do not compare say why (%s) and show no figure", (reason, text) => {
    show({ reason, from: reason === "rules" ? 1798000000 : null, repeaters: null, up: null, outages: null, relays: null, areas: {} });
    expect(screen.getByText(text)).toBeInTheDocument();
    expect(screen.queryByRole("table")).toBeNull();
  });
