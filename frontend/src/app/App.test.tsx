import { render, screen } from "@testing-library/react";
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
