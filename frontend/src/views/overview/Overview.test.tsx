import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setLanguage } from "@/lib/i18n";
import { indexReport, type Report } from "@/lib/report";
import { RouteProvider } from "@/app/route";
import { bareModelsReport, modelsReport } from "@/test/fixtures";
import fr from "../../../../meshinsight/web/fr.json";
import { Overview } from "./Overview";

function show(report: Report) {
  indexReport(report);
  return render(<RouteProvider><Overview report={report} /></RouteProvider>);
}
const figure = (label: string) => screen.getAllByRole("listitem").find((li) => li.firstChild?.textContent === label)!;

afterEach(() => {
  setLanguage("en", {});
  document.documentElement.lang = "en";
  history.replaceState(null, "", "#");
});

test("the score, its pillars and the key figures read as the legacy overview on the production report", async () => {
  const report = modelsReport();
  Object.assign(report.uptime as object, { mttr_median_h: 12.3, open: 37 });
  show(report);
  const health = screen.getByRole("region", { name: "What drives the score" });      // the blend stands beside its pillars, without a verdict
  expect(within(health).getByTestId("score-value")).toHaveTextContent("63.8");
  expect(health).toHaveTextContent("Approx. 90% range 62.9–64.8 · −0.9 vs previous");
  expect(health).toHaveTextContent("99 of 100 weight points measured");
  const pillar = screen.getByRole("button", { name: /Repeater reliability/ });
  expect(pillar).toHaveTextContent("14.1% weight · range 93–95");
  expect(pillar).toHaveTextContent(/94$/);
  expect(pillar).toHaveAttribute("aria-expanded", "false");
  await userEvent.click(pillar);
  expect(pillar).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByText(/The available history covers 93.2% of the week/)).toBeVisible();

  expect(figure("Repeaters up")).toHaveTextContent("Repeaters up81 / 923 retired · 2 uncertain");
  expect(figure("Packets analysed")).toHaveTextContent("24.3k237.4k observations · 24 h");
  expect(figure("Regional relays")).toHaveTextContent("219.3k23,393 relays over 3 complete h");
  expect(figure("Hops resolved ≥90%")).toHaveTextContent("93%mean posterior 0.96");
  expect(figure("Identities from own adverts")).toHaveTextContent("98%");
  expect(figure("Availability, 7 days")).toHaveTextContent("92%one outage every 5.4 days per repeater · half are back within 12 h, 37 still down");
});

test("four findings show, the rest fold away, and a named repeater opens its record", async () => {
  show(modelsReport());
  const findings = screen.getByRole("region", { name: "Network findings" });
  const shown = within(findings).getAllByRole("listitem");
  expect(shown[0]).toHaveTextContent("3 important repeater(s) probably down");
  expect(within(findings).getByText("More findings")).toBeInTheDocument();
  expect(within(findings).getAllByRole("img", { name: "Critical" })).toHaveLength(1);
  await userEvent.click(within(shown[0]).getByRole("button", { name: "2e25f39b" }));
  expect(location.hash).toMatch(/^#node=2e25f39b/);
});

test("a finding with many repeaters says how many more there are and shows them all on demand", async () => {
  const report = modelsReport(), nodes = report.nodes.slice(0, 12).map((n) => n.pk);
  show({ ...report, insights: [{ severity: "warning", title: "12 repeaters", detail: "", nodes }] } as unknown as Report);
  const findings = screen.getByRole("region", { name: "Network findings" });
  expect(within(findings).getAllByRole("button")).toHaveLength(9);
  await userEvent.click(within(findings).getByRole("button", { name: "4 more" }));
  expect(within(findings).getAllByRole("button")).toHaveLength(12);
});

test("findings read in French when the page is French", () => {
  setLanguage("fr", fr);
  document.documentElement.lang = "fr";
  show(modelsReport());
  expect(screen.getByRole("region", { name: "Constats sur le réseau" })).toHaveTextContent(/probablement/);
});

test("findings read in Dutch when the report carries it, and in English before that", () => {
  setLanguage("nl", {});
  const report = modelsReport();
  const [first, ...rest] = report.insights as { title_nl?: string }[];
  show({ ...report, insights: [{ ...first, title_nl: "3 belangrijke repeaters waarschijnlijk uitgevallen" }, ...rest] } as Report);
  const findings = screen.getByRole("region", { name: "Network findings" });
  expect(findings).toHaveTextContent("3 belangrijke repeaters waarschijnlijk uitgevallen");
  expect(findings).not.toHaveTextContent("3 important repeater(s) probably down");
  expect(findings).not.toHaveTextContent("probablement");
});

test("the status bar counts the regional repeaters and the history charts each method", () => {
  show(modelsReport());
  const status = screen.getByRole("region", { name: "Repeater status" });
  expect(status).toHaveTextContent("Up · 81 (85%)");
  expect(status).toHaveTextContent("No longer heard · 3");
  const history = screen.getByRole("region", { name: "Composite score over time" });
  expect(within(history).getAllByText("Observed paths")[0]).toBeInTheDocument();
});

test("a fresh store without score, findings or traffic shows each part's empty state", () => {
  show(bareModelsReport());
  expect(screen.getByRole("region", { name: "Network health" })).toHaveTextContent("No measured score in this window.");
  expect(screen.getByRole("region", { name: "What drives the score" })).toHaveTextContent("Not available for this window.");
  expect(screen.getByRole("region", { name: "Network findings" })).toHaveTextContent("No notable event.");
  expect(screen.getByRole("region", { name: "Composite score over time" })).toHaveTextContent("History appears after the second run (0 so far).");
  expect(figure("Packets analysed")).toHaveTextContent("Packets analysed—");
});

test("the answer counts the declared outages and names the last to go silent, where and since when", () => {
  const report = modelsReport(), now = report.meta.generated;
  report.areas = { "be-van": { name: "Antwerp" } } as unknown as Report["areas"];
  report.summary = { repeaters_followed: 5, repeaters_followed_up: 2 } as unknown as Report["summary"];
  const node = (name: string, more: object) => ({ pk: name, name, region: true, status: "down", area: "be-van", outage_start: now - 3000, ...more });
  report.nodes = [node("Old", { silent_since: now - 90000 }), node("Last", { silent_since: now - 7200 }), node("Gone", { status: "retired", silent_since: now - 60 }),
    node("Too rare", { measurable: false }), node("Abroad", { region: false }), node("Fine", { status: "up", outage_start: null })] as unknown as Report["nodes"];
  const { unmount } = show(report);
  const time = new Date((now - 7200) * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  expect(screen.getByRole("article")).toHaveTextContent(`2 of the 5 followed repeaters are in service. 2 are down, the last to go silent being Last (Antwerp) since ${time}.`);
  expect(screen.getByRole("link", { name: "2 are down" })).toHaveAttribute("href", "#incidents");
  unmount();
  report.nodes = report.nodes.filter((n) => n.status === "up");
  show(report);
  expect(screen.queryByRole("link", { name: /down$/ })).toBeNull();
});
