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
  expect(within(sheet).getByText("Not a regional repeater in this window.")).toBeInTheDocument();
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
  expect(outage).toHaveTextContent("Repeaters left with no known path to the rest of the mesh: 1. BE-HEP-SaWoFi-RPT01");
  expect(outage).toHaveTextContent("Check its power and antenna, then restart it.");
  expect(screen.queryByText("If this is your repeater")).toBeNull();   // its settings are not the cause
});

test("the sheet leads on: its page to share, its badge, the live check", () => {
  open(`#node=${HAR}`);
  const href = (name: string) => screen.getByRole("link", { name }).getAttribute("href");
  expect(href("Its page, to share")).toBe(`/relay/${HAR}`);
  expect(href("Its state as a picture, for your site")).toBe(`/badge/${HAR}.svg?lang=en`);
  expect(href("Check who hears it, live")).toBe(`#heard?node=${HAR}`);
  expect(screen.queryByRole("link", { name: "Is it yours? Hide it or erase its data" })).toBeNull();   // only where the page exists
});
