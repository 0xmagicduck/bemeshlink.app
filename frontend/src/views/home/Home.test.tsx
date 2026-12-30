import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setLanguage, type Lang } from "@/lib/i18n";
import { SHELL } from "@/lib/page";
import { indexReport, type Report } from "@/lib/report";
import { RouteProvider } from "@/app/route";
import { fullReport, strippedReport } from "@/test/fixtures";
import expected from "@/test/home-first-paint.json";
import fr from "../../../../meshinsight/web/fr.json";
import { Home } from "./Home";

function show(report: Report) {
  indexReport(report);
  return render(<RouteProvider><Home report={report} /></RouteProvider>);
}
const figures = () => screen.getAllByTestId("home-figure").map((el) => el.textContent);

afterEach(() => {
  setLanguage("en", {});
  document.documentElement.lang = "en";
  history.replaceState(null, "", "#");
});

test.each(["en", "fr"] as Lang[])("the state and the figures read as the server first paint (%s)", (lang) => {
  setLanguage(lang, lang === "fr" ? fr : {});
  document.documentElement.lang = lang;
  const paint = expected[lang as "en" | "fr"];
  show(fullReport());
  expect(screen.getByTestId("home-state").textContent).toBe(paint.__HOME_STATE__);
  expect(figures()).toEqual([paint.__HOME_UP__, paint.__HOME_IN_SERVICE__, paint.__HOME_COVERAGE__, paint.__HOME_TRAFFIC__]);
  expect(screen.getByTestId("home-sentence").textContent).toBe(paint.__HOME_SENTENCE__.replace(/<[^>]+>/g, ""));
  const outages = screen.getByRole("list", { name: lang === "fr" ? "Les pannes qui comptent le plus" : "The outages that matter most" });
  expect(within(outages).getAllByRole("button").map((b) => `<li>${/Gent Noord|Leuven Oost/.exec(b.textContent!)![0]}</li>`).join("")).toBe(paint.__HOME_FINDINGS__);
});

test("the home names the analyzer its packets come from, with a link", () => {
  const view = show(fullReport());
  expect(screen.queryByTestId("home-credits")).toBeNull();
  view.unmount();
  SHELL.credits = [{ href: "https://analyzer.on8ar.eu", label: "ON8AR" }];
  show(fullReport());
  expect(screen.getByTestId("home-credits")).toHaveTextContent("Data: ON8AR");
  expect(screen.getByRole("link", { name: "ON8AR" })).toHaveAttribute("href", "https://analyzer.on8ar.eu");
  delete SHELL.credits;
});

test("the national home says what it is and links its pages, another site does not", () => {
  const view = show(fullReport());
  expect(screen.queryByTestId("home-about")).toBeNull();
  view.unmount();
  SHELL.about = [{ href: "/join", label: "Get started with MeshCore" }];
  show(fullReport());
  expect(within(screen.getByTestId("home-about")).getByRole("link", { name: "Get started with MeshCore" })).toHaveAttribute("href", "/join");
  delete SHELL.about;
});

test("the outages come with their place, and a name opens the record", async () => {
  show(fullReport());
  const row = screen.getByRole("button", { name: /Gent Noord/ });
  expect(row).toHaveTextContent("East Flanders");
  await userEvent.click(row);
  expect(location.hash).toBe("#node=aa11");
});

test("only followed repeaters count as out, and each province with outages leads to them", () => {
  show(fullReport());
  for (const name of ["Rarely Heard", "Abroad", "Gone"]) expect(screen.queryByText(name)).toBeNull();
  expect(screen.getByRole("link", { name: "East Flanders 1 down" })).toHaveAttribute("href", "#incidents?area=be-vov");
});

test("the outages by province add up: a repeater without a position has its own entry", () => {
  const report = fullReport();
  report.nodes.find((n) => n.pk === "bb22")!.area = null;
  show(report);
  expect(screen.getByText("No position in Belgium")).toHaveTextContent("No position in Belgium 1");
});

test("with no outage the home says so and lists nothing", () => {
  const report = fullReport();
  for (const n of report.nodes) n.outage_start = null;
  show(report);
  expect(screen.getByTestId("home-sentence")).toHaveTextContent("None is down.");
  expect(screen.queryByText("The outages that matter most")).toBeNull();
});

test("a report without summary, areas or coverage still renders, with empty figures", () => {
  show(strippedReport());
  expect(screen.getByTestId("home-state").textContent).toBe("No summary in this report.");
  expect(figures()).toEqual(["—", "—", "—", "—"]);
  expect(screen.queryByText("The outages that matter most")).toBeNull();
});

// was test_home_map_links_have_localized_labels_and_routes (the map's own name: lib/engines/atlas.test.ts)
test.each([
  ["en", "Can I connect here?"],
  ["fr", "Puis-je me connecter ici\u00a0?"],
] as [Lang, string][])("the home's ways into the map are labelled in the page language (%s)", (lang, reach) => {
  setLanguage(lang, lang === "fr" ? fr : {});
  show(fullReport());
  expect(screen.getByRole("link", { name: reach })).toHaveAttribute("href", "#map?reach=1");
  expect(screen.getByRole("link", { name: lang === "fr" ? "Suis-je entendu\u00a0?" : "Am I heard?" })).toHaveAttribute("href", "#heard");
});
