import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { RouteProvider } from "./route";
import { indexReport, type Report } from "@/lib/report";
import { resetPackets } from "@/lib/packets";
import data from "@/test/repeaters-report.json";
import { Search } from "./Search";

const report = () => structuredClone(data) as unknown as Report;
const HAR = "093fb12259441f640b643151a61b30cb2a56d7d9f6261822689ea94a19c1a766";
const HEP = "12226b61c8d960183435474c0b77eb38b4f413ba9dad822f93a555998cce7c38";

function open(r: Report = report()) {
  history.replaceState(null, "", "#overview");
  indexReport(r);
  return render(<RouteProvider><Search report={r} /></RouteProvider>);
}
const options = () => within(screen.getByRole("listbox")).queryAllByRole("option").map((o) => o.textContent);

beforeEach(() => { resetPackets(); vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false }))); });
afterEach(() => vi.unstubAllGlobals());

test("Ctrl+K opens the search; a repeater's name finds it and Enter opens its sheet", async () => {
  open();
  await userEvent.keyboard("{Control>}k{/Control}");
  const box = screen.getByRole("combobox", { name: "Search" });
  expect(box).toHaveFocus();
  await userEvent.type(box, "rijks");
  expect(options()[0]).toMatch(/^BE-HAR-Rijksweg/);
  await userEvent.keyboard("{Enter}");
  expect(location.hash).toBe(`#node=${HAR}`);
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

test("/ opens it too; a key prefix finds the repeater, a click opens it", async () => {
  open();
  await userEvent.keyboard("/");
  await userEvent.type(screen.getByRole("combobox", { name: "Search" }), "12226b");
  expect(options()).toHaveLength(1);
  expect(options()[0]).toContain("BE-HEP-SaWoFi-RPT01");
  expect(options()[0]).toContain("Up · 12226b61");
  await userEvent.click(screen.getByRole("option", { name: /BE-HEP-SaWoFi-RPT01/ }));
  expect(location.hash).toBe(`#node=${HEP}`);
});

test("an empty search lists the views; a neighbour says it is outside the region; nothing found says so", async () => {
  open();
  await userEvent.click(screen.getByRole("button", { name: "Search a repeater or a view" }));
  expect(options()).toContain("RepeatersView");
  const box = screen.getByRole("combobox", { name: "Search" });
  await userEvent.type(box, "de-nw");
  expect(options()[0]).toBe("DE-NW-BO-CenterUp · 010bb100 · outside the region");
  await userEvent.clear(box);
  await userEvent.type(box, "zzzz");
  expect(screen.getByText("No results")).toBeInTheDocument();
});

test("a view opens from the search", async () => {
  open();
  await userEvent.keyboard("{Control>}k{/Control}");
  await userEvent.type(screen.getByRole("combobox", { name: "Search" }), "packets");
  await userEvent.keyboard("{Enter}");
  expect(location.hash).toBe("#packets");
});

test("every word typed counts, in any order, with a space for a dash; a page is found by what people call it", async () => {
  const r = report();
  (r.meta.region as { node_page?: boolean }).node_page = true;
  open(r);
  await userEvent.keyboard("/");
  const box = screen.getByRole("combobox", { name: "Search" });
  await userEvent.type(box, "erase");
  expect(options()[0]).toMatch(/^My node/);
  await userEvent.clear(box);
  await userEvent.type(box, "rpt01 hep");
  expect(options()[0]).toMatch(/^BE-HEP-SaWoFi-RPT01/);
  await userEvent.clear(box);
  await userEvent.type(box, "personal data");
  expect(options()[0]).toMatch(/^Privacy/);
});
