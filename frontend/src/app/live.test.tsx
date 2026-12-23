// The live feed wired to the page (lib/logic/live.js through app/live.ts): the packets card lists the
// streamed receptions and pauses, « Am I heard? » takes the node's adverts from the feed instead of
// polling, the header says how fresh the data is, and a newer analysis makes the home figures move.
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { RouteProvider } from "@/app/route";
import { REPORT, swapReport } from "@/lib/page";
import { indexReport, type Report } from "@/lib/report";
import { fullReport } from "@/test/fixtures";
import { SHELL } from "@/test/shell";
import { Heard } from "@/views/heard/Heard";
import { Home } from "@/views/home/Home";
import { LivePackets } from "@/views/packets/LivePackets";
import { Shell } from "./Shell";
import { enterView, startLive, stopLive } from "./live";

class FakeEventSource {
  static last: FakeEventSource;
  static CLOSED = 2;
  handlers: Record<string, (ev: { data: string }) => void> = {};
  readyState = 1;
  constructor(public url: string) { FakeEventSource.last = this; }
  addEventListener(name: string, fn: (ev: { data: string }) => void) { this.handlers[name] = fn; }
  close() {}
  emit(name: string, data: unknown) { act(() => this.handlers[name]({ data: JSON.stringify(data) })); }
}
const ME = "1234abcd5678ef90";
const now = () => Date.now() / 1000;
const reception = (id: number, extra: Record<string, unknown> = {}) =>
  ({ id, feed: "mqtt", ts: now() - 10 + id, hash: `${id}`.repeat(16), type: "ADVERT", observer: "obs1", hops: 1, path: "4e", snr: 6.5, rssi: -92, source: "mqtt", ...extra });

function report(): Report {
  const r = fullReport();
  r.nodes = [{ pk: ME, name: "BE-BRU-Mine", status: "up", region: "be-bru" }];
  r.observers = [{ id: "obs1", name: "Observer Ixelles" }];
  return r;
}

beforeEach(() => {
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 404, json: async () => ({}) })));
  indexReport(report());
  startLive();
});
afterEach(() => { stopLive(); vi.unstubAllGlobals(); localStorage.clear(); history.replaceState(null, "", "#"); });

test("the live card lists the streamed receptions, newest first, and pause freezes them", async () => {
  render(<RouteProvider><LivePackets /></RouteProvider>);
  expect(screen.getByRole("status")).toHaveTextContent("Connecting to the live feed…");
  FakeEventSource.last.emit("hello", { generated: 0, reset: true, packets: [reception(1)] });
  expect(screen.getByRole("status")).toHaveTextContent("Feed connected");
  const table = () => screen.getByRole("table", { name: "Live packet receptions" });
  expect(within(table()).getByText("Observer Ixelles")).toBeInTheDocument();
  expect(within(table()).getByText("−92 dBm")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Pause" }));
  FakeEventSource.last.emit("packets", { packets: [reception(2, { type: "TXT_MSG", observer: "obs9", observer_name: "New monitor" })] });
  expect(within(table()).queryByText("New monitor")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Resume" }));
  expect(within(table()).getAllByRole("row")[1]).toHaveTextContent("New monitor");
  await userEvent.type(screen.getByRole("searchbox", { name: "Filter live packets" }), "ixelles");
  expect(screen.getByText("1 of 2 recent receptions")).toBeInTheDocument();
});

test("« Am I heard? » adds the node's adverts from the feed, without polling the endpoint", async () => {
  const fetch = vi.fn(async () => ({ status: 200, ok: true, json: async () => ({ data: { items: [] } }) }));
  vi.stubGlobal("fetch", fetch);
  history.replaceState(null, "", `#heard?node=${ME}`);
  render(<RouteProvider><Heard report={report()} /></RouteProvider>);
  expect(await screen.findByText(/No advert from BE-BRU-Mine/)).toBeInTheDocument();
  FakeEventSource.last.emit("hello", { generated: 0, reset: true, packets: [] });
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  await userEvent.click(screen.getByRole("button", { name: "I just sent an advert" }));
  FakeEventSource.last.emit("packets", { packets: [reception(3, { origin: ME }), reception(4, { origin: "ffff" })] });
  expect(screen.getByText("BE-BRU-Mine is heard. Since you sent it: 1 observers, 1 receptions.")).toBeInTheDocument();
  act(() => { vi.advanceTimersByTime(20000); });
  vi.useRealTimers();
  expect(fetch).toHaveBeenCalledTimes(1);   // the first load only: the feed is up
});

test("live receptions do not make an old analysis current: its age and its banner stay", () => {
  const r = report();
  r.meta.last_reception = now() - 3 * 3600;
  swapReport(r);
  render(<RouteProvider><Shell shell={SHELL}><p>view</p></Shell></RouteProvider>);
  expect(screen.getByText("Data delayed")).toBeInTheDocument();
  expect(screen.getByText(/The latest reception is 3 h old/)).toBeInTheDocument();
  FakeEventSource.last.emit("hello", { generated: 0, reset: true, packets: [reception(1)] });
  expect(screen.getByText("Data delayed")).toBeInTheDocument();
  expect(screen.getByText(/The latest reception is 3 h old.*Only the live packets are current\./)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Live" })).toHaveAttribute("href", "#packets?part=live");
});

test("a newer analysis from the feed makes the home figures move to its values", async () => {
  const r = report();
  r.meta.generated = 1000;
  r.summary = { ...r.summary, repeaters_followed_up: 40 };
  swapReport(r);
  const next = structuredClone(r);
  next.meta.generated = 2000;
  next.summary!.repeaters_followed_up = 44;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => (url === "dashboard.json" ? { ok: true, status: 200, json: async () => next } : { ok: false, status: 404 })));
  render(<RouteProvider><Home /></RouteProvider>);
  expect(screen.getAllByTestId("home-figure")[0]).toHaveTextContent("40");
  FakeEventSource.last.emit("report", { generated: 2000 });
  await waitFor(() => expect(screen.getAllByTestId("home-figure")[0]).toHaveTextContent("44"), { timeout: 2000 });
});

/** The page shows the analysis of 1000 and the server has the one of 2000. */
function newer(meta: Record<string, unknown> = {}) {
  const r = report();
  r.meta.generated = 1000;
  act(() => swapReport(r));
  const next = structuredClone(r);
  Object.assign(next.meta, { generated: 2000 }, meta);
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, status: 200, json: async () => next })));
  return () => FakeEventSource.last.emit("report", { generated: 2000 });
}
const shell = () => render(<RouteProvider><Shell shell={SHELL}><input aria-label="filter" /></Shell></RouteProvider>);

test("a newer analysis waits while the reader uses the view, and shows on demand or in the next view", async () => {
  const announce = newer();
  shell();
  act(() => enterView(false));
  await userEvent.type(screen.getByRole("textbox", { name: "filter" }), "Gent");
  announce();
  expect(await screen.findByText(/^New analysis of /)).toBeInTheDocument();
  expect(REPORT.meta.generated).toBe(1000);
  announce();   // what is held is not downloaded again
  expect(fetch).toHaveBeenCalledTimes(1);
  await userEvent.click(screen.getByRole("button", { name: "Show" }));
  expect(REPORT.meta.generated).toBe(2000);
  expect(screen.queryByText(/^New analysis of /)).toBeNull();

  newer()();
  await screen.findByText(/^New analysis of /);
  act(() => enterView(false));
  expect(REPORT.meta.generated).toBe(2000);
});

test("a view nobody touched, and the home, take a newer analysis at once", async () => {
  shell();
  const announce = newer();
  act(() => enterView(false));
  announce();
  await waitFor(() => expect(REPORT.meta.generated).toBe(2000));
  act(() => enterView(true));
  await userEvent.type(screen.getByRole("textbox", { name: "filter" }), "x");
  newer()();
  await waitFor(() => expect(REPORT.meta.generated).toBe(2000));
});
