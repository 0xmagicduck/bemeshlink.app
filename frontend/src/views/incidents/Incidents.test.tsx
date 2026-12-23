import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setLanguage } from "@/lib/i18n";
import { causeText, trafficOf } from "@/lib/outages";
import { indexReport, type AreaReach, type Incident, type Report } from "@/lib/report";
import { RouteProvider } from "@/app/route";
import { resetHistory, type HistoryFile } from "@/views/node/History";
import { stateAt } from "@/views/replay/useReplay";
import { hourName, span, weekHours } from "@/views/replay/Week";
import { fullReport } from "@/test/fixtures";
import { reachOf } from "./Between";
import { Incidents } from "./Incidents";
import { Weeks } from "./Outages";

const map = vi.hoisted(() => ({ at: vi.fn(), highlight: vi.fn(), cut: vi.fn(), fit: vi.fn(), ready: { then: (go: () => void) => go() } }));
vi.mock("@/views/map/Atlas", () => ({ useAtlas: () => ({ atlas: () => map }) }));

const NOW = 1766053800, HOUR = 3600, LAST = NOW - (NOW % HOUR), T0 = LAST - 5 * HOUR;
const incident = (pk: string, over: Partial<Incident>) => ({
  pk, area: "be-vov", last: NOW - 2 * HOUR, start: NOW - HOUR, end: null, status: "down", importance: 0.4,
  cause: { code: "unknown" }, impact: { relays_24h_before: null, n_cut: 0, cut: [] }, action: "check_power_antenna", ...over,
}) as unknown as Incident;

function report(): Report {
  const r = fullReport() as Report & Record<string, unknown>;
  r.nodes.push({ pk: "ff66", name: "Back Again", status: "up", region: "be-vlg", area: "be-vbr" } as never);
  r.incidents = {
    counts: { open: 3, closed_7d: 4 }, groups: [{ from: NOW - 3 * HOUR, area: "be-vov", n: 3, nodes: ["aa11"] }],
    items: [
      incident("ff66", { area: "be-vbr", last: T0 + HOUR, start: T0 + 2 * HOUR, end: T0 + 4 * HOUR }),
      incident("bb22", { area: "be-vbr", last: NOW - 50 * HOUR, impact: { relays_24h_before: 120, n_cut: 1, cut: ["aa11"] } as never, cause: { code: "observer", evidence: {} } as never }),
      incident("aa11", {}), incident("cc33", { area: "be-vbr" }),
    ],
  } as never;
  r.hours = { t0: T0, packets: [5, 5, null, 5, 5, null], out: [1, 1, 2, 2, 1, 2], known: [9, 9, 9, 9, 9, 9], started: [0, 0, 1, 0, 0, 1], relays: [10, 10, null, 10, 10, null] } as never;
  return r;
}
const history_ = (): HistoryFile => ({ generated: NOW, since: 0, day0: "2025-12-01", tz: "Europe/Brussels", nodes: {
  aa11: { days: [], heatmap: "", hours: "UUUUUL", incidents: [{ last: NOW - 2 * HOUR, start: NOW - HOUR, end: null, worst: "down" }] },
  bb22: { days: [], heatmap: "", hours: "DDDDDD", incidents: [{ last: NOW - 50 * HOUR, start: NOW - 49 * HOUR, end: null, worst: "down" }] },
  ff66: { days: [], heatmap: "", hours: "UULL.U", incidents: [{ last: T0 + HOUR, start: T0 + 2 * HOUR, end: T0 + 4 * HOUR, worst: "likely-down" }] },
  cc33: { days: [], heatmap: "", hours: "DDDDDD", incidents: [{ start: T0 - 9 * HOUR, end: null, worst: "down" }] },
} });
const show = (hash = "#incidents", r = report()) => {
  history.replaceState(null, "", hash);
  indexReport(r);
  return render(<RouteProvider><Incidents report={r} /></RouteProvider>);
};
const section = (name: string) => screen.getByRole("heading", { name }).closest("section")!;

beforeEach(() => { resetHistory(); vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(history_())))); });
afterEach(() => { vi.unstubAllGlobals(); setLanguage("en", {}); history.replaceState(null, "", "#"); });

test("open outages come first, then the ended ones; the rarely heard wait until asked for, and say so", async () => {
  show();
  const names = screen.getAllByRole("button", { name: /silent since|heard again/ }).map((b) => /Gent Noord|Leuven Oost|Back Again|Rarely Heard/.exec(b.textContent!)![0]);
  expect(names).toEqual(["Gent Noord", "Leuven Oost", "Back Again"]);
  await userEvent.click(screen.getByRole("button", { name: "Also show the rarely heard (1)" }));
  expect(screen.getByRole("button", { name: /Rarely Heard.*rarely heard.*silent since/ })).toBeInTheDocument();
  expect(location.hash).toContain("rare=1");
});

test("a link to a repeater's outage unfolds it, even one heard too rarely", async () => {
  const { unmount } = show("#incidents?repeater=bb22");
  expect(screen.getByRole("button", { name: /Leuven Oost.*silent since/ })).toHaveAttribute("aria-expanded", "true");
  unmount();
  show("#incidents?repeater=cc33");
  expect(screen.getByRole("button", { name: /Rarely Heard.*silent since/ })).toHaveAttribute("aria-expanded", "true");
  await userEvent.click(screen.getByRole("button", { name: "Leave out the rarely heard" }));
  expect(screen.queryByRole("button", { name: /Rarely Heard.*silent since/ })).toBeNull();
});

test("the province and the state are kept in the address and read from it", async () => {
  const { unmount } = show();
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Province" }), "be-vbr");
  await userEvent.click(screen.getByRole("radio", { name: "Under way 1" }));
  expect(location.hash).toBe("#incidents?area=be-vbr&state=open");
  unmount();
  show("#incidents?area=be-vbr&state=open");
  expect(screen.queryByRole("button", { name: /Gent Noord/ })).toBeNull();
  expect(screen.getByRole("button", { name: /Leuven Oost/ })).toBeInTheDocument();
  expect(screen.queryByText("Ended in the last 7 days")).toBeNull();
  expect(screen.getByRole("link", { name: "Atom feed of outages" })).toHaveAttribute("href", "/api/v1/incidents.atom?area=be-vbr&lang=en");
});

test("an outage tells the cause calmly, its effect, what to check and where to share it", async () => {
  show();
  await userEvent.click(screen.getByRole("button", { name: /Gent Noord.*silent since/ }));
  expect(screen.getByText(/^Cause unknown\. That is the usual case/)).toBeInTheDocument();
  expect(screen.queryByText("Effect on the mesh")).toBeNull();   // null: unknown, so nothing is said
  expect(screen.getByText("Check its power and antenna, then restart it.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Page to share" })).toHaveAttribute("href", "/relay/aa11");
  await userEvent.click(screen.getByRole("button", { name: /Leuven Oost.*silent since/ }));
  expect(screen.getByText(/the repeater may still be working/)).toBeInTheDocument();
  expect(screen.getByText(/One repeater lost its only known path/)).toBeInTheDocument();
});

test("repeaters that fell silent together are one group", async () => {
  show();
  await userEvent.click(within(section("Fell silent together")).getByRole("button", { name: /3 repeaters in the same hour/ }));
  expect(screen.getByText(/Chance rarely makes such a group/)).toBeInTheDocument();
});

test("a past hour lists the outages of that hour as they stood, and one button returns to now", async () => {
  show(`#incidents?at=${T0 + 3 * HOUR}`);
  expect(screen.getByRole("status")).toHaveTextContent("You are looking at the past");
  const then = section(`Down on ${hourName(T0 + 3 * HOUR)}`);
  await waitFor(() => expect(within(then).getByRole("button", { name: /Back Again.*silent since/ })).toBeInTheDocument());
  expect(within(then).getByRole("button", { name: /Leuven Oost/ })).toBeInTheDocument();
  expect(within(then).queryByRole("button", { name: /Gent Noord/ })).toBeNull();   // it fell silent later
  expect(document.querySelector("[data-past]")).not.toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Back to now" }));
  expect(screen.queryByText("You are looking at the past")).toBeNull();
  await waitFor(() => expect(location.hash).toBe("#incidents"));
});

test("a link to an hour no longer kept says so instead of passing the present for it", async () => {
  show(`#incidents?at=${T0 - 30 * HOUR}`);
  expect(screen.getByRole("status")).toHaveTextContent(/is no longer kept.*The map shows the present/);
  expect(screen.queryByText("You are looking at the past")).toBeNull();
});

test("the map frames the province, holds still while the hours pass, and shows the country without one", async () => {
  map.fit.mockClear(); map.highlight.mockClear();
  show(`#incidents?area=be-vbr&at=${T0 + 3 * HOUR}`);
  await waitFor(() => expect(map.at).toHaveBeenCalledWith(expect.objectContaining({ ff66: "L" })));
  await userEvent.click(screen.getByRole("button", { name: "One hour earlier" }));
  await userEvent.click(screen.getByRole("button", { name: "One hour earlier" }));
  expect(map.highlight.mock.calls.filter(([, o]) => o.fit)).toHaveLength(1);
  expect(map.fit).not.toHaveBeenCalled();
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Province" }), "");
  await waitFor(() => expect(map.fit).toHaveBeenCalled());
});

test("when the record cannot be fetched the map keeps the present and is not framed as the past", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("offline"); }));
  const { container } = show(`#incidents?at=${T0 + 3 * HOUR}`);
  expect(await screen.findByRole("button", { name: /try again|retry/i })).toBeInTheDocument();
  expect(container.querySelector("[data-past]")).toBeNull();
  expect(screen.getByRole("button", { name: "Back to now" })).toBeInTheDocument();
});

test("an hour nobody collected is said unknown, not calm", () => {
  show(`#incidents?at=${T0 + 2 * HOUR}`);
  expect(screen.getAllByText("Nothing was collected during this hour.")).toHaveLength(2);
  expect(screen.queryByRole("button", { name: /silent since/ })).toBeNull();
});

test("the replay runs from the first hour, slower with reduced motion, and stops at the last whole one", async () => {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: /reduced-motion/.test(q), media: q, addEventListener() {}, removeEventListener() {} }));
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    show();
    await act(async () => { screen.getByRole("button", { name: "Replay the week" }).click(); });
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(screen.getByText(`Down on ${hourName(T0)}`)).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(12000); });
    expect(screen.getByText(`Down on ${hourName(LAST - HOUR)}`)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Play" })).toBeInTheDocument();
  } finally { vi.useRealTimers(); }
});

test("the state of an hour: letters by repeater, old silences in lower case, the followed ones out", () => {
  indexReport(report());
  const { codes, out } = stateAt(history_(), T0 + 3 * HOUR);
  expect(codes).toMatchObject({ aa11: "U", bb22: "d", ff66: "L" });
  expect(out.map((o) => o.pk)).toEqual(["ff66", "bb22"]);   // cc33 is not followed
  expect(stateAt(history_(), T0 + 4 * HOUR).codes.ff66).toBeUndefined();   // "." is unknown
});

test("the strip hatches an hour without packets, and leaves the hour under way to the present", () => {
  const { hours, peak } = weekHours(report());
  expect(hours.map((h) => h.value)).toEqual([0.5, 0.5, null, 1, 0.5]);
  expect(peak).toBe(3);
});

test("this week against the last: figures once comparable, before that the date from which they will be", () => {
  const week = { reason: null, from: null, outages: [12, 20], up: [0.981, 0.975], relays: [1000, 900], areas: {} };
  const { rerender } = render(<Weeks area="" report={{ uptime: { week } } as unknown as Report} />);
  expect(screen.getByRole("row", { name: "Outages 12 20" })).toBeInTheDocument();
  rerender(<Weeks area="be-vov" report={{ uptime: { week } } as unknown as Report} />);
  expect(screen.getByText("Not enough was collected to compare.")).toBeInTheDocument();
  rerender(<Weeks area="" report={{ uptime: { week: { reason: "history", from: NOW, areas: {} } } } as unknown as Report} />);
  expect(screen.getByText(/Two weeks measured by the same rule are needed/)).toBeInTheDocument();
});

test("between provinces: a share, too few, nothing sent or not measured are four answers", () => {
  const cell = (sent: number, share: number | null) => ({ text: { unscoped: { sent, heard: 0, share, ci95: null } } });
  const area = (over = {}) => ({ observers: 1, measured: true, scopes: ["unscoped"], reason: null, sent: 1, ...over });
  const reach = { areas: { a: area(), b: area(), c: area(), d: area({ measured: false, reason: "no_observer" }) },
    pairs: [{ from: "a", to: "a", ...cell(40, 0) }, { from: "a", to: "b", ...cell(3, null) }, { from: "a", to: "c", ...cell(0, null) }] } as unknown as AreaReach;
  const of = (to: string, scope: "scoped" | "unscoped" = "unscoped") => reachOf(reach, "a", to, "text", scope);
  expect(of("a").cell?.share).toBe(0);
  expect(of("b").why).toBe("too few to say (3 sent)");
  expect(of("c").why).toBe("nothing was sent");
  expect(of("d").why).toBe("not measured: no observer there");
  expect(of("a", "scoped").why).toMatch(/^not measured/);
});

test("the strip compares only the hours measured by the rule of today, and not under a day of them", () => {
  const week = (cut: number) => weekHours({ nodes: [], uptime: { breaks: [T0 + cut * HOUR - 60] },
    hours: { t0: T0, packets: Array(61).fill(5), out: Array.from({ length: 61 }, (_, i) => (i === 5 ? 9 : i === 50 ? 4 : 2)), known: Array(61).fill(9), started: Array(61).fill(0), relays: Array(61).fill(1) } } as unknown as Report);
  expect(week(0)).toMatchObject({ since: 0, peak: 5, usual: 2, most: 9 });
  expect(week(30)).toMatchObject({ since: 30, peak: 50, usual: 2, most: 9, run: { from: 50, to: 50 } });
  expect(week(40)).toMatchObject({ peak: -1, run: undefined, most: 9 });
  expect(span(T0, T0 + 2 * HOUR)).toMatch(/^\w+ \d\d:\d\d – \d\d:\d\d$/);   // one day, named once
  expect(span(T0, T0 + 26 * HOUR)).toMatch(/^\w+ \d\d:\d\d – \w+ \d\d:\d\d$/);
});

test("the outages that ended are counted in full, in the country and in a province, however many the report lists", async () => {
  const r = report();
  Object.assign(r.incidents!, { areas_closed: { "be-vbr": 3 } });
  show("#incidents", r);
  expect(screen.getByRole("radio", { name: "Ended 4" })).toBeInTheDocument();
  expect(screen.getByText("3 lesser ones are not listed.")).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Province" }), "be-vbr");
  expect(screen.getByRole("radio", { name: "Ended 3" })).toBeInTheDocument();
  expect(screen.getByText("2 lesser ones are not listed.")).toBeInTheDocument();
});

test("the traffic of a province is the one figure the report gives, or nothing", () => {
  const r = { traffic: { areas: { x: { ratio: 0.44, reason: null }, y: { ratio: null, reason: "observer" } } } } as unknown as Report;
  expect(["x", "y", "z"].map((code) => trafficOf(r, code))).toEqual([0.44, null, null]);
  expect(causeText({ code: "neighbours", evidence: { n: 2, of: 3 } } as never)).toBe("2 of its 3 known neighbours were silent at the same moment: it may only be out of earshot.");
});
