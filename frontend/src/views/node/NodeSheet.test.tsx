import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { RouteProvider } from "@/app/route";
import { indexReport, type Report } from "@/lib/report";
import { resetPackets } from "@/lib/packets";
import data from "@/test/repeaters-report.json";
import { NodeSheet, resetHistory } from "./NodeSheet";

const report = () => structuredClone(data) as unknown as Report;
const HEP = "12226b61c8d960183435474c0b77eb38b4f413ba9dad822f93a555998cce7c38";
const HAR = "093fb12259441f640b643151a61b30cb2a56d7d9f6261822689ea94a19c1a766";
const generated = 1797590061;

// history.json as history.py writes it: one repeater, 30 days, a two-hour outage that ended
const record = {
  generated, since: generated - 40 * 86400, day0: "2026-11-19", tz: "Europe/Brussels",
  nodes: { [HEP]: { days: [...Array(29).fill(1), 0.917], hours: "U".repeat(166) + "DD", heatmap: ".".repeat(168),
    incidents: [{ start: generated - 3 * 3600, end: generated - 3600, runs: 12, worst: "down" }] } },
};
const packets = {
  nodes: [[HEP, "BE-HEP-SaWoFi-RPT01", 51, 5], ["ff00", "Other", 51, 4]],
  packets: [{ h: "a1b2c3d4e5f6", t: generated - 60, type: "GRP_TXT", o: 1, tx: [[-1, "12", 0, 97]] }],
};

function serve(files: Record<string, unknown>) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => (url in files ? { ok: true, json: async () => files[url] } : { ok: false, status: 404 })));
}

function open(hash: string, r: Report = report(), mode: "simple" | "expert" = "simple") {
  history.replaceState(null, "", hash);
  document.documentElement.dataset.mode = mode;
  indexReport(r);
  return render(<RouteProvider><NodeSheet report={r} /></RouteProvider>);
}

beforeEach(() => { resetHistory(); resetPackets(); serve({}); });
afterEach(() => { vi.unstubAllGlobals(); delete document.documentElement.dataset.mode; });

test("#node=<pk> opens the repeater's sheet with its real figures and its record", async () => {
  serve({ "history.json": record });
  open(`#node=${HAR}`);
  const sheet = screen.getByRole("dialog", { name: "BE-HAR-Rijksweg" });
  expect(within(sheet).getByText(HAR)).toBeInTheDocument();
  expect(within(sheet).getByText("Relays normally, about every 11 min. Last heard 10 min ago.")).toBeInTheDocument();
  expect(within(sheet).getByText("Available, last 7 days").nextSibling).toHaveTextContent("100%");
  expect(within(sheet).getByText("Outages in 30 days").nextSibling).toHaveTextContent("0");
  expect(within(sheet).getByText(/Without it, no path is known to: .+/)).toBeInTheDocument();
  expect(within(sheet).getByRole("link", { name: "Open in the analyzer ↗" })).toHaveAttribute("href", `https://analyzer.on8ar.eu/#/nodes/${HAR}`);
  // HAR has no record in this history.json
  expect(await within(sheet).findByText("No availability record for this repeater yet.")).toBeInTheDocument();
});

test("the availability record, the neighbours and (Expert) the latest packets", async () => {
  serve({ "history.json": record, "packets.json": packets });
  open(`#node=${HEP}`, report(), "expert");
  const sheet = screen.getByRole("dialog", { name: "BE-HEP-SaWoFi-RPT01" });
  expect(await within(sheet).findByRole("list", { name: "Availability per day over 30 days" })).toBeInTheDocument();
  expect(within(within(sheet).getByRole("list", { name: "Availability per day over 30 days" })).getAllByRole("listitem")).toHaveLength(30);
  expect(within(sheet).getByText(/silent for 2 h/)).toBeInTheDocument();
  const neighbours = within(sheet).getByRole("table", { name: "Neighbours (from packet paths)" });
  const first = within(neighbours).getAllByRole("row")[1];
  expect(within(first).getAllByRole("cell").map((c) => c.textContent)).toEqual(["f4b1ddaa", "4,223", "0", "~19", "13"]);
  expect(await within(sheet).findByText(/relayed \(97%\)/)).toBeInTheDocument();
  expect(within(sheet).getByRole("link", { name: /Channel message/ })).toHaveAttribute("href", "#packets?h=a1b2c3d4e5f6");
});

test("Escape closes the sheet and the address returns to the view", async () => {
  open(`#node=${HAR}`);
  await userEvent.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(location.hash).toBe("#overview");
});

test("an observer or an unknown key: its name, and a plain notice", () => {
  const r = report();
  open(`#node=${r.observers[0].id}`, r);
  const sheet = screen.getByRole("dialog", { name: "BOC-myst HA" });
  expect(sheet).toHaveTextContent("It is an observer");
  open("#node=deadbeef", r);
  expect(screen.getByRole("dialog", { name: "Repeater not found" })).toHaveTextContent("deadbeef");
  expect(screen.getByRole("dialog", { name: "Repeater not found" })).toHaveTextContent("No repeater here has this key");
});

test("without history.json the record says where it is served", async () => {
  open(`#node=${HAR}`);
  expect(await screen.findByText("The availability record is served with the dashboard over http(s).")).toBeInTheDocument();
});

test("a record whose download broke says so and is asked for again when the network returns", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("offline"); }));
  open(`#node=${HEP}`, report(), "expert");
  expect((await screen.findAllByRole("button", { name: "Try again" }))[0]).toBeInTheDocument();
  serve({ "history.json": record });
  act(() => { dispatchEvent(new Event("online")); });
  expect(await screen.findByRole("list", { name: "Availability per day over 30 days" })).toBeInTheDocument();
});

test("an outage comes first: since when, why, its effect, and one thing to do", () => {
  const r = report(), now = r.meta.generated;
  const n = r.nodes.find((x) => x.pk === HAR)!;
  Object.assign(n, { status: "down", silent_since: now - 7200, gap_h: 2, area: null });
  r.incidents = { from: 0, counts: { open: 1, open_followed: 1, closed_7d: 0, started_24h: 1, ended_24h: 0, listed: 1 }, groups: [],
    items: [{ pk: HAR, area: null, last: now - 7200, start: now - 3600, end: null, status: "down", importance: 1, impact: { cut: [HEP], n_cut: 1, relays_24h_before: 40 },
      cause: { code: "unknown" }, action: "check_power_antenna" }] } as unknown as Report["incidents"];
  open(`#node=${HAR}`, r);
  const outage = screen.getByRole("region", { name: "This outage" });
  expect(within(outage).getAllByRole("term").map((t) => t.textContent)).toEqual(["Last sign of life", "Cause", "Effect", "What to do"]);
  expect(outage).toHaveTextContent("(2 h ago)");
  expect(outage).toHaveTextContent("Cause unknown. That is the usual case");
  expect(outage).toHaveTextContent("One repeater lost its only known path: BE-HEP-SaWoFi-RPT01");
  expect(outage).toHaveTextContent("Check its power and antenna, then restart it.");
  expect(screen.queryByText("If this is your repeater")).toBeNull();   // its settings are not the cause
});

test("a phone's radio is not judged as a repeater: when it was last heard, no state, no alert, no record", () => {
  const r = report();
  Object.assign(r.nodes.find((x) => x.pk === HAR)!, { type: "chat", region: false, gap_h: 2 });
  open(`#node=${HAR}`, r);
  const sheet = screen.getByRole("dialog");
  expect(sheet).toHaveTextContent("companion radio");
  expect(sheet).toHaveTextContent("Last heard 2 h ago.");
  for (const gone of ["Up", "Its activity", "If this is your repeater", "Its page, to share", "Share it"]) expect(within(sheet).queryByText(gone)).toBeNull();
});

test("rarely heard: said once, and none of its silences is called an outage", async () => {
  const r = report(), n = r.nodes.find((x) => x.pk === HEP)!;
  Object.assign(n, { status: "uncertain", measurable: false, gap_h: 70, last_relay: null });
  serve({ "history.json": { ...record, nodes: { [HEP]: { ...record.nodes[HEP], measurable: false } } } });
  open(`#node=${HEP}`, r);
  const sheet = screen.getByRole("dialog");
  expect((await within(sheet).findByText(/silent for 2 h/)).textContent).toBe("silent for 2 h");
  expect(within(sheet).queryByText("rarely heard")).toBeNull();
  expect(within(sheet).getByText("Last relay seen").nextSibling).toHaveTextContent("none in 24 h");
});

test("a range its model never reaches says never, not zero", () => {
  const r = report();
  Object.assign(r.nodes.find((x) => x.pk === HAR)!, { tx_index: -9, tx_se: 1, range50_km: 2.4, range90_km: null, handheld50_km: null });
  open(`#node=${HAR}`, r);
  expect(screen.getByText("Range 50% / 90% · handheld 50%").nextSibling).toHaveTextContent("2.4 km / never 90% · never 50%");
});

test("the sheet leads on: its page to share, its badge, the live check", () => {
  open(`#node=${HAR}`);
  const href = (name: string) => screen.getByRole("link", { name }).getAttribute("href");
  expect(href("Its page, to share")).toBe(`/relay/${HAR}`);
  expect(href("Its state as a picture, for your site")).toBe(`/badge/${HAR}.svg?lang=en`);
  expect(href("Check who hears it, live")).toBe(`#heard?node=${HAR}`);
  expect(screen.queryByRole("link", { name: "Is it yours? Hide it or erase its data" })).toBeNull();   // only where the page exists
});

test("what its owner says of a repeater, and the link to claim it, only where the service is on", async () => {
  const r = report(), claim = "Is it yours? Describe it", asked = `/api/v1/repeaters/${HAR}?lang=en`;
  serve({ [asked]: { key: HAR, claimed: true, rows: [["Hardware", "Heltec V3"], ["Notes", "On the mast\nof the barn"]], updated: 1 } });
  const { unmount } = open(`#node=${HAR}`, r);
  expect(screen.queryByRole("link", { name: claim })).toBeNull();
  expect(fetch).not.toHaveBeenCalledWith(asked, expect.anything());
  unmount();

  r.meta.region.repeater_page = true;
  open(`#node=${HAR}`, r);
  const section = (await screen.findByRole("heading", { name: "Described by its owner" })).closest("section")!;
  expect(within(section).getAllByRole("term").map((t) => t.textContent)).toEqual(["Hardware", "Notes"]);
  expect(within(section).getAllByRole("definition").map((d) => d.textContent)).toEqual(["Heltec V3", "On the mast\nof the barn"]);
  expect(within(section).getByRole("link", { name: "Report this description" })).toHaveAttribute("href", `/relay/${HAR}#rl-described`);
  expect(fetch).toHaveBeenCalledWith(asked, { cache: "no-store" });      // one reported meanwhile is hidden
  expect(screen.getByRole("link", { name: claim })).toHaveAttribute("href", `/my-repeater#key=${HAR}`);
});

test("a repeater nobody described, one without a page of its own, and a phone's radio", async () => {
  const r = report();
  r.meta.region.repeater_page = true;
  serve({ [`/api/v1/repeaters/${HAR}?lang=en`]: { key: HAR, claimed: false, sheet: null, rows: [], updated: null } });
  const { unmount } = open(`#node=${HAR}`, r);
  await waitFor(() => expect(fetch).toHaveBeenCalledWith(expect.stringContaining("/api/v1/repeaters/"), expect.anything()));
  expect(screen.getByRole("link", { name: "Is it yours? Describe it" })).toBeInTheDocument();
  expect(screen.queryByText("Described by its owner")).toBeNull();
  unmount();
  for (const other of [{ type: "repeater", region: false }, { type: "chat", region: true }]) {      // without its page, nobody could report it
    Object.assign(r.nodes.find((x) => x.pk === HAR)!, other);
    const { unmount: close } = open(`#node=${HAR}`, r);
    expect(screen.queryByRole("link", { name: "Is it yours? Describe it" })).toBeNull();
    close();
  }
});
