// The installable app and its alerts (lib/logic/pwa.js wired in app/pwa.ts): the repeater sheet offers
// to watch a repeater where alerts can work, one tap asks for notifications and follows it, and
// "My alerts" lists it with a way to stop. Without a service worker nothing is offered.
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { RouteProvider } from "@/app/route";
import { indexReport, type Report } from "@/lib/report";
import data from "@/test/repeaters-report.json";
import { SHELL } from "@/test/shell";
import { NodeSheet } from "@/views/node/NodeSheet";
import { Shell } from "./Shell";
import { resetPwa } from "./pwa";

const HAR = "093fb12259441f640b643151a61b30cb2a56d7d9f6261822689ea94a19c1a766";
const report = () => structuredClone(data) as unknown as Report;

function page(state: Partial<Report["nodes"][number]> = {}) {
  history.replaceState(null, "", `#node=${HAR}`);
  const r = report();
  Object.assign(r.nodes.find((n) => n.pk === HAR)!, state);
  indexReport(r);
  return render(<RouteProvider><Shell shell={SHELL}><NodeSheet report={r} /></Shell></RouteProvider>);
}

function browserWithAlerts() {
  const showNotification = vi.fn();
  vi.stubGlobal("isSecureContext", true);
  Object.defineProperty(navigator, "serviceWorker", { configurable: true, value: { register: vi.fn(async () => ({ showNotification })) } });
  const permission = { permission: "default", requestPermission: vi.fn(async () => (permission.permission = "granted")) };
  vi.stubGlobal("Notification", permission);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => (url === "alerts.json"
    ? { ok: true, json: async () => ({ last_reception: Date.now() / 1000, stale_after: 3600, alerts: [], repeaters: { [HAR]: ["down", 3] } }) }
    : { ok: false, status: 404 })));
}

beforeEach(() => { resetPwa(); localStorage.clear(); });
afterEach(() => {
  vi.unstubAllGlobals();
  delete (navigator as unknown as Record<string, unknown>).serviceWorker;
  history.replaceState(null, "", "#");
});

test("without a service worker the sheet offers no watch", () => {
  page();
  expect(screen.getByRole("dialog", { name: "BE-HAR-Rijksweg" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Alert me if it goes down" })).toBeNull();
});

test("a repeater already down is watched for its return", async () => {
  browserWithAlerts();
  page({ status: "down", outage_start: 1 });
  await userEvent.click(screen.getByRole("button", { name: "Alert me when it is back" }));
  expect(await screen.findByRole("button", { name: "You will be told when it is back" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByText("You will be notified when BE-HAR-Rijksweg is back, then if it goes down again.")).toBeInTheDocument();
});

test("watching a repeater asks for notifications, follows it and lists it in My alerts", async () => {
  browserWithAlerts();
  page();
  const sheet = screen.getByRole("dialog", { name: "BE-HAR-Rijksweg" });
  await userEvent.click(within(sheet).getByRole("button", { name: "Alert me if it goes down" }));
  expect(await within(sheet).findByRole("button", { name: "Outage alerts on" })).toHaveAttribute("aria-pressed", "true");
  expect(Notification.requestPermission).toHaveBeenCalled();
  expect(JSON.parse(localStorage.getItem("mi-alerts:/")!)).toMatchObject({ enabled: true, watch: [HAR], seenWatch: [HAR] });
  expect(screen.getByText("You will be notified if BE-HAR-Rijksweg goes down.")).toBeInTheDocument();

  await userEvent.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await userEvent.click(within(screen.getByRole("banner")).getByRole("button", { name: "More" }));
  expect(screen.getByRole("menuitemcheckbox", { name: "Alerts" })).toHaveAttribute("aria-checked", "true");
  await userEvent.click(screen.getByRole("menuitem", { name: "My alerts" }));
  const list = await screen.findByRole("dialog", { name: "My alerts" });
  expect(within(list).getByRole("link", { name: "BE-HAR-Rijksweg" })).toHaveAttribute("href", `#node=${HAR}`);
  expect(within(list).getByRole("img", { name: "Down" })).toBeInTheDocument();   // the poll's state, not the snapshot's
  await userEvent.click(within(list).getByRole("button", { name: "Stop alerts for BE-HAR-Rijksweg" }));
  await waitFor(() => expect(within(list).getByText(/No repeater watched yet/)).toBeInTheDocument());
});

test("the subscription made for a request's answers never turns mesh alerts on, and outlives them", async () => {
  const { startPwa } = await import("./pwa");
  let sub: any = null;
  const unsubscribe = vi.fn(async () => { sub = null; });
  const pushManager = { getSubscription: async () => sub, subscribe: async () => (sub = { toJSON: () => ({ endpoint: "https://push.example/1", keys: {} }), unsubscribe }) };
  vi.stubGlobal("isSecureContext", true);
  Object.defineProperty(navigator, "serviceWorker", { configurable: true, value: { register: async () => ({ pushManager, showNotification() {} }) } });
  vi.stubGlobal("Notification", { permission: "granted", requestPermission: async () => "granted" });
  const fetch = vi.fn(async (_url: string, _init?: RequestInit) => ({ ok: true, json: async () => ({ public_key: "k" }) }));
  vi.stubGlobal("fetch", fetch);
  const load = async () => { resetPwa(); const app = startPwa(); await waitFor(() => expect(app.get().push).toBe(true)); return app; };
  const registered = () => fetch.mock.calls.filter(([url, init]) => String(url).endsWith("/subscriptions") && init!.method === "POST").length;

  let app = await load();
  expect(await app.pushSubscription()).toMatchObject({ endpoint: "https://push.example/1" });
  app = await load();
  expect(app.get().enabled).toBe(false);
  expect(registered()).toBe(0);
  await app.toggleAlerts();
  expect(app.get().enabled).toBe(true);
  expect((await load()).get().enabled).toBe(true);
  await app.toggleAlerts();
  expect(unsubscribe).not.toHaveBeenCalled();
  expect((await load()).get().enabled).toBe(false);
});
