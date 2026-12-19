import { act, render, screen } from "@testing-library/react";
import { App } from "./App";

test("the app renders its main landmark", () => {
  render(<App />);
  expect(screen.getByRole("main")).toBeInTheDocument();
});

test("a view that throws leaves the shell standing with a way back", async () => {
  const { vi } = await import("vitest");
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
