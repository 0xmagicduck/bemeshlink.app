import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setLanguage, type Lang } from "@/lib/i18n";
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
  expect(figures()).toEqual([paint.__HOME_UP__, paint.__HOME_IN_SERVICE__, paint.__HOME_COVERAGE__, paint.__HOME_RELAYS__]);
});

test("critical findings come first and a named repeater opens its record", async () => {
  show(fullReport());
  const findings = screen.getByRole("region", { name: "What needs attention" });
  const heads = within(findings).getAllByRole("button");
  expect(heads[0]).toHaveTextContent("3 important repeaters seem to be down");
  expect(heads[1]).toHaveTextContent("5 repeaters are quieter than usual");
  await userEvent.click(heads[0]);
  await userEvent.click(within(findings).getByRole("button", { name: /Gent Noord/ }));
  expect(location.hash).toBe("#node=aa11");
});

test("with no problem the home says nothing needs attention", () => {
  const report = fullReport();
  report.summary!.problems = [];
  show(report);
  expect(screen.getByText("Nothing needs attention")).toBeInTheDocument();
});

test("a report without summary, areas or coverage still renders, with empty figures", () => {
  show(strippedReport());
  expect(screen.getByTestId("home-state").textContent).toBe("No summary in this report.");
  expect(figures()).toEqual(["—", "—", "—", "—"]);
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.queryByRole("region", { name: "What needs attention" })).toBeNull();
});

test("the region lines show each region's repeaters up out of in service", () => {
  show(fullReport());
  const table = screen.getByRole("table", { name: "Repeaters up by region" });
  const flanders = within(table).getByRole("row", { name: /Flanders/ });
  expect(flanders).toHaveTextContent("403/ 465");
  expect(within(flanders).getByRole("link", { name: /70/ })).toHaveAttribute("href", "#regions?area=be-vlg");
});

// was test_home_map_links_have_localized_labels_and_routes (the map's own name: lib/engines/atlas.test.ts)
test.each([
  ["en", "Open the map", "Can I connect here?"],
  ["fr", "Ouvrir la carte", "Puis-je me connecter ici ?"],
] as [Lang, string, string][])("the home's ways into the map are labelled in the page language (%s)", (lang, open, reach) => {
  setLanguage(lang, lang === "fr" ? fr : {});
  show(fullReport());
  expect(screen.getByRole("link", { name: open })).toHaveAttribute("href", "#map");
  expect(screen.getByRole("link", { name: reach })).toHaveAttribute("href", "#map?reach=1");
  expect(screen.getByRole("link", { name: lang === "fr" ? "Suis-je entendu ?" : "Am I heard?" })).toHaveAttribute("href", "#heard");
});
