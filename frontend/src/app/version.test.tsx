// An open tab follows the reports; it must follow the code too (app/live.ts): a report of another version
// reloads a page nobody uses, once, and asks otherwise.
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { SHELL } from "@/test/shell";

const report = (generated: number, version: string) => ({ meta: { generated, version, window_h: 24, region: {} }, nodes: [], edges: [], observers: [] });

async function open() {
  vi.resetModules();
  document.body.innerHTML = '<script id="report" type="application/json"></script>';
  document.getElementById("report")!.textContent = JSON.stringify(report(1000, "2.71.0"));
  let stream: { [name: string]: (ev: { data: string }) => void } = {};
  vi.stubGlobal("EventSource", class { static CLOSED = 2; addEventListener(name: string, fn: (ev: { data: string }) => void) { stream[name] = fn; } close() {} });
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, status: 200, json: async () => report(2000, "2.72.0") })));
  const live = await import("./live"), { Shell } = await import("./Shell"), { RouteProvider } = await import("./route");
  const reload = vi.spyOn(live.page, "reload").mockImplementation(() => {});
  live.startLive();
  live.enterView(false);
  render(<RouteProvider><Shell shell={SHELL}><input aria-label="filter" /></Shell></RouteProvider>);
  const announce = () => act(async () => { stream.report({ data: JSON.stringify({ generated: 2000 }) }); await new Promise((r) => setTimeout(r, 0)); });
  return { live, reload, announce };
}
beforeEach(() => sessionStorage.clear());
afterEach(() => { vi.unstubAllGlobals(); document.body.innerHTML = ""; });

test("a page nobody uses reloads into the new version, once", async () => {
  const first = await open();
  await first.announce();
  expect(first.reload).toHaveBeenCalledTimes(1);
  first.live.stopLive();
  // the old page came back from a cache: it says so instead of looping
  const again = await open();
  await again.announce();
  expect(again.reload).not.toHaveBeenCalled();
  expect(screen.getAllByText("A new version of this page is ready.").length).toBeGreaterThan(0);
  again.live.stopLive();
});

test("a page in use asks first", async () => {
  const { live, reload, announce } = await open();
  await userEvent.type(screen.getByRole("textbox", { name: "filter" }), "Gent");
  await announce();
  expect(reload).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "Reload" }));
  expect(reload).toHaveBeenCalledTimes(1);
  live.stopLive();
});
