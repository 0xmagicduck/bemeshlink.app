import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { RouteProvider } from "@/app/route";
import { indexReport, type Report } from "@/lib/report";
import data from "@/test/repeaters-report.json";
import { Repeaters } from "./Repeaters";

// eight real repeaters of the production report of 2026-12-18 (seven regional, one German neighbour)
const report = () => structuredClone(data) as unknown as Report;

function open(hash: string, r: Report = report(), mode: "simple" | "expert" = "simple") {
  history.replaceState(null, "", hash);
  document.documentElement.dataset.mode = mode;
  indexReport(r);
  return render(<RouteProvider><Repeaters report={r} /></RouteProvider>);
}
const table = () => screen.getByRole("table", { name: "Repeaters, problems first" });
const rows = () => within(table()).getAllByRole("row").slice(1);
const names = () => rows().map((r) => within(r).getAllByRole("cell")[1].querySelector("b")?.textContent);
const cell = (name: string, col: string) => {
  const heads = within(table()).getAllByRole("columnheader").map((h) => h.textContent);
  const row = rows().find((r) => r.textContent!.includes(name))!;
  return within(row).getAllByRole("cell")[heads.findIndex((h) => h!.startsWith(col))].textContent;
};

afterEach(() => { delete document.documentElement.dataset.mode; });

test("Simple: the regional repeaters, problems first, with their real figures", () => {
  open("#repeaters");
  expect(screen.getByRole("status")).toHaveTextContent("6 repeaters");   // the one no longer heard waits behind its chip
  expect(names()).toEqual(["BE-KJK-ELISABETH", "BE-LEU-SMD-M6-🌞", "BE-BRU-Green Treize🌞", "BE-HAR-Rijksweg",
    "BE-HEP-SaWoFi-RPT01", "Roeselare OBS2"]);
  expect(cell("BE-LEU-SMD-M6", "State")).toBe("Down");
  expect(cell("BE-LEU-SMD-M6", "Last heard")).toBe("8 h 40");
  expect(cell("BE-LEU-SMD-M6", "Relays, 24 h")).toBe("296");
  expect(cell("BE-LEU-SMD-M6", "Up 7 d")).toBe("81%");
  expect(cell("BE-BRU-Green", "Up 7 d")).toBe("99.7%");
  expect(cell("BE-HAR-Rijksweg", "Up 7 d")).toBe("100%");
  // Expert-only columns and tags stay out of Simple
  expect(screen.queryByRole("columnheader", { name: "P(alive)" })).toBeNull();
  expect(screen.queryByText("cut")).toBeNull();
  const group = screen.getByRole("group", { name: "Show repeaters by state" });
  expect(within(group).getByRole("button", { name: /Up/ })).toHaveTextContent("Up2");
  expect(within(group).getByRole("button", { name: /^Out of service/ })).toHaveTextContent("Out of service2");
});

test("Expert: every model column, the clock, and the neighbouring region on request", async () => {
  open("#repeaters", report(), "expert");
  expect(cell("BE-KJK-ELISABETH", "P(alive)")).toBe("0.5");
  expect(cell("BE-HEP-SaWoFi", "Clock")).toMatch(/ahead|behind/);
  expect(within(rows().find((r) => r.textContent!.includes("BE-HAR-Rijksweg"))!).getByText("cut")).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Scope" }), "all");
  expect(location.hash).toBe("#repeaters?scope=all");
  expect(screen.getByRole("status")).toHaveTextContent("7 repeaters");
});

test("a legacy deep link lands on its sort, hidden states and filter", () => {
  open("#repeaters?q=be-&hide=retired,idle&sort=gap_h&dir=1");
  expect(screen.getByRole("searchbox", { name: "Filter repeaters" })).toHaveValue("be-");
  const group = screen.getByRole("group", { name: "Show repeaters by state" });
  expect(within(group).getByRole("button", { name: /^No longer heard.*\d$/ })).toHaveAttribute("aria-pressed", "false");
  expect(within(group).getByRole("button", { name: /Advert only/ })).toHaveAttribute("aria-pressed", "false");
  expect(screen.getByRole("columnheader", { name: /Last heard/ })).toHaveAttribute("aria-sort", "ascending");
  expect(names()).toEqual(["BE-HEP-SaWoFi-RPT01", "BE-HAR-Rijksweg", "BE-KJK-ELISABETH", "BE-LEU-SMD-M6-🌞", "BE-BRU-Green Treize🌞"]);
});

test("the filters write to the address: a state chip, the text, a sort", async () => {
  open("#repeaters");
  await userEvent.click(within(screen.getByRole("group", { name: "Show repeaters by state" })).getByRole("button", { name: /No longer heard/ }));
  expect(location.hash).toBe("#repeaters?hide=none");
  expect(screen.getByRole("status")).toHaveTextContent("7 repeaters");
  await userEvent.type(screen.getByRole("searchbox", { name: "Filter repeaters" }), "12226b");
  expect(location.hash).toBe("#repeaters?hide=none&q=12226b");
  expect(names()).toEqual(["BE-HEP-SaWoFi-RPT01"]);
  await userEvent.click(within(screen.getByRole("columnheader", { name: /Relays, 24 h/ })).getByRole("button"));
  expect(location.hash).toBe("#repeaters?hide=none&q=12226b&sort=relays_24h");
});

test("a row opens its repeater sheet", async () => {
  open("#repeaters");
  await userEvent.click(screen.getByRole("button", { name: /BE-KJK-ELISABETH/ }));
  expect(location.hash).toBe("#node=08886f272c10b3c5c049d22f0d7b07fd37354a0821024708428c033a6e3675d5");
});

test("a report without repeaters, clocks or #BEmesh says so instead of failing", () => {
  const r = report();
  r.nodes = [];
  delete (r as Record<string, unknown>).clock;
  open("#repeaters", r, "expert");
  expect(screen.getByRole("status")).toHaveTextContent("0 repeaters");
  expect(screen.getByText("No repeater matches these filters.")).toBeInTheDocument();
});

test("5,000 repeaters stay a virtual list", () => {
  for (const side of ["client", "offset"] as const) {
    vi.spyOn(HTMLElement.prototype, `${side}Height`, "get").mockReturnValue(640);
    vi.spyOn(HTMLElement.prototype, `${side}Width`, "get").mockReturnValue(390);
  }
  const r = report();
  const base = r.nodes[0];
  r.nodes = Array.from({ length: 5000 }, (_, i) => ({ ...base, pk: i.toString(16).padStart(8, "0") + base.pk.slice(8), name: `Node ${i}`, importance: i }));
  open("#repeaters", r);
  expect(screen.getByRole("status")).toHaveTextContent("5,000 repeaters");
  expect(table()).toHaveAttribute("aria-rowcount", "5001");
  expect(rows().filter((row) => row.getAttribute("aria-rowindex")).length).toBeLessThan(80);
  vi.restoreAllMocks();
});

test("the filter takes a name with a space, typed key by key", async () => {
  open("#repeaters");
  const box = screen.getByRole("searchbox", { name: "Filter repeaters" });
  await userEvent.type(box, "Roeselare OBS2");
  expect(box).toHaveValue("Roeselare OBS2");
  expect(names()).toEqual(["Roeselare OBS2"]);
  expect(location.hash).toBe("#repeaters?q=Roeselare+OBS2");
});

test("out of service: the followed ones by default, the rarely heard ones on request, the latest first", async () => {
  const r = report(), now = r.meta.generated;
  Object.assign(r.nodes.find((n) => n.name === "BE-KJK-ELISABETH")!, { status: "down", measurable: false, silent_since: now - 3600 });
  Object.assign(r.nodes.find((n) => n.name!.startsWith("BE-LEU"))!, { silent_since: now - 9 * 3600, outage_start: now - 8 * 3600, measurable: true });
  open("#repeaters?view=down", r);
  expect(names()).toEqual(["BE-LEU-SMD-M6-🌞"]);
  expect(screen.getByRole("status")).toHaveTextContent("1 repeater · one more is silent, but heard too rarely to be sure");
  await userEvent.click(screen.getByRole("button", { name: "Show them too" }));
  expect(location.hash).toBe("#repeaters?view=down&rare=1");
  expect(names()).toEqual(["BE-KJK-ELISABETH", "BE-LEU-SMD-M6-🌞"]);
});

test("the chips count each repeater once: a rarely heard one is not among the outages", () => {
  const r = report();
  Object.assign(r.nodes.find((n) => n.name === "BE-KJK-ELISABETH")!, { status: "down", measurable: false });
  Object.assign(r.nodes.find((n) => n.name!.startsWith("BE-LEU"))!, { outage_start: r.meta.generated - 3600 });
  open("#repeaters", r);
  const group = screen.getByRole("group", { name: "Show repeaters by state" });
  expect(within(group).getAllByRole("button").map((b) => b.textContent)).toEqual(["Out of service1", "Uncertain1", "Up2", "Advert only1", "Rarely heard1", "No longer heard1"]);
  expect(names().at(-1)).toBe("BE-KJK-ELISABETH");
});

test("a region holds its provinces; a name finds a repeater no longer heard", async () => {
  const r = report();
  r.areas = { "be-vlg": { name: "Flanders" }, "be-vbr": { name: "Flemish Brabant", parent: "be-vlg" }, "be-bru": { name: "Brussels" } };
  r.nodes.forEach((n) => { n.area = n.name!.startsWith("BE-BRU") ? "be-bru" : "be-vbr"; });
  open("#repeaters", r);
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Area" }), "be-bru");
  expect(location.hash).toBe("#repeaters?area=be-bru");
  expect(names()).toEqual(["BE-BRU-Green Treize🌞"]);
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Area" }), "be-vlg");
  expect(names()).toHaveLength(5);
  await userEvent.type(screen.getByRole("searchbox", { name: "Filter repeaters" }), "LUM");
  expect(names()).toEqual(["BE-LUM-RRY178☀️"]);
});

test("tags say what a reader should know: a moving position, no relay ever seen", () => {
  const r = report();
  Object.assign(r.nodes.find((n) => n.name!.startsWith("BE-HAR"))!, { position_status: "mobile", last_relay: null });
  open("#repeaters", r);
  const row = rows().find((x) => x.textContent!.includes("BE-HAR"))!;
  expect(within(row).getByText("mobile")).toBeInTheDocument();
  expect(within(row).getByText("no relay seen")).toBeInTheDocument();
});
