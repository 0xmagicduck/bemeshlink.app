import { act, render, screen } from "@testing-library/react";
import { vi } from "vitest";

vi.hoisted(() => { document.title = "BeMeshLink · Belgium"; });   // render.py's title, read when the app loads
import { App } from "./App";

test("the app renders its main landmark", () => {
  render(<App />);
  expect(screen.getByRole("main")).toBeInTheDocument();
});

test("a view that throws leaves the shell standing with a way back", async () => {
  const views = await import("./views");
  const spy = vi.spyOn(views, "viewComponent").mockReturnValue(() => { throw new Error("boom"); });
  const quiet = vi.spyOn(console, "error").mockImplementation(() => {});
  render(<App />);
  expect(screen.getByRole("main")).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("This view could not be drawn.");
  spy.mockRestore(); quiet.mockRestore();
});

test("#node=<pk> opens the repeater sheet over the view, whoever set it (a finding, a cut, a marker)", () => {
  history.replaceState(null, "", "#node=feedc0ffee01");
  render(<App />);
  expect(screen.getByRole("dialog", { name: "feedc0ffee01" })).toHaveTextContent("Not a regional repeater in this window.");
  history.replaceState(null, "", "#");
});

const go = (hash: string) => act(() => { history.pushState(null, "", hash); dispatchEvent(new HashChangeEvent("hashchange")); });
const settle = (ms = 60) => act(() => new Promise((r) => setTimeout(r, ms)));

test("under reduced motion a view change is instant: the old view is gone at once", async () => {
  const before = window.matchMedia;
  window.matchMedia = ((q: string) => ({ matches: q.includes("reduce"), media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof matchMedia;
  try {
    history.replaceState(null, "", "#help");
    render(<App />);
    go("#join");
    await settle();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  } finally {
    window.matchMedia = before;
    history.replaceState(null, "", "#");
  }
});

test("after a hash navigation the focus lands on the new view's title", async () => {
  history.replaceState(null, "", "#help");
  render(<App />);
  expect(document.activeElement).toBe(document.body);   // the first view keeps the page's own focus
  go("#join");
  await settle(400);
  expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1, name: "Join" }));
  history.replaceState(null, "", "#");
});

test("the tab names the open view, the open repeater and its state, and the home keeps the server's title", async () => {
  const { indexReport } = await import("@/lib/report");
  indexReport({ meta: { generated: 0, window_h: 24, region: {} }, nodes: [{ pk: "aa11", name: "Gent Noord", status: "down" }], edges: [], observers: [] });
  history.replaceState(null, "", "#repeaters");
  const { unmount } = render(<App />);
  expect(document.title).toBe("Repeaters · BeMeshLink");
  go("#node=aa11");
  expect(document.title).toBe("Gent Noord · Down · BeMeshLink");
  go("#overview");
  expect(document.title).toBe("BeMeshLink · Belgium");
  unmount();
  history.replaceState(null, "", "#node=aa11");   // a shared link
  render(<App />);
  expect(document.title).toBe("Gent Noord · Down · BeMeshLink");
  history.replaceState(null, "", "#");
});
