import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { CUES, Film } from "./Film";

const FILES = { film: "vendor/wide.mp4", filmTall: "vendor/tall.mp4", filmPoster: "vendor/wide.webp", filmTallPoster: "vendor/tall.webp" };

// the page's box as the browser reports it: about to come into view, in view, gone
let eyes: { margin: string; tell(seen: boolean): void }[] = [];
class Eye {
  constructor(then: (e: { isIntersecting: boolean }[]) => void, { rootMargin }: { rootMargin: string }) { eyes.push({ margin: rootMargin, tell: (seen) => then([{ isIntersecting: seen }]) }); }
  observe() {} disconnect() {}
}
const near = () => act(() => eyes.filter((e) => !e.margin.startsWith("-")).forEach((e) => e.tell(true)));
const see = (seen: boolean) => act(async () => eyes.filter((e) => seen || e.margin.startsWith("-")).forEach((e) => e.tell(seen)));

let on: Record<"reduce" | "width", boolean>, ears: Set<() => void>;
const media = (q: "reduce" | "width", value: boolean) => act(() => { on[q] = value; ears.forEach((f) => f()); });
const play = vi.fn(), pause = vi.fn();
const film = () => document.querySelector("video");
const at = (t: number) => { Object.defineProperty(film()!, "currentTime", { value: t, configurable: true, writable: true }); fireEvent.timeUpdate(film()!); };
const current = () => screen.getAllByRole("listitem").findIndex((li) => li.getAttribute("aria-current") === "step");
const button = () => screen.queryByRole("button", { name: "Pause animation" });

beforeEach(() => {
  eyes = []; ears = new Set(); on = { reduce: false, width: false };
  document.documentElement.dataset.mapAssets = JSON.stringify(FILES);
  vi.stubGlobal("IntersectionObserver", Eye);
  vi.stubGlobal("matchMedia", (q: string) => ({ get matches() { return on[q.includes("reduce") ? "reduce" : "width"]; }, addEventListener: (_: string, f: () => void) => ears.add(f), removeEventListener: (_: string, f: () => void) => ears.delete(f) }));
  vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(play.mockReset().mockResolvedValue(undefined));
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(pause.mockReset());
});
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); delete document.documentElement.dataset.mapAssets; });

test("no video before the film comes near, played in view, paused out of it", async () => {
  render(<Film />);
  expect(screen.getByRole("img")).toHaveAttribute("src", "vendor/wide.webp");
  expect(screen.getByRole("img")).toHaveAttribute("loading", "lazy");
  expect(film()).toBeNull();
  near();
  expect(film()).toHaveAttribute("src", "vendor/wide.mp4");
  expect(film()!.muted && film()!.loop && !film()!.controls).toBe(true);
  expect(play).not.toHaveBeenCalled();
  await see(true);
  expect(play).toHaveBeenCalledTimes(1);
  pause.mockClear();
  await see(false);
  expect(pause).toHaveBeenCalledTimes(1);
});

test("a phone gets the portrait film, and follows a turn of the screen", async () => {
  on.width = true;
  render(<Film />);
  await see(true);
  expect(screen.getByRole("img")).toHaveAttribute("src", "vendor/tall.webp");
  expect(film()).toHaveAttribute("src", "vendor/tall.mp4");
  media("width", false);
  expect(film()).toHaveAttribute("src", "vendor/wide.mp4");
  expect(play).toHaveBeenCalledTimes(2);
});

test("the step follows the film", async () => {
  render(<Film />);
  await see(true);
  expect(current()).toBe(-1);
  CUES.forEach((cue, i) => { at(cue + 0.1); expect(current()).toBe(i); });
  at(0);
  expect(current()).toBe(0);
});

test("a pause from the keyboard holds when the film leaves the screen and comes back", async () => {
  render(<Film />);
  await see(true);
  await userEvent.tab();
  await userEvent.tab();
  expect(button()).toHaveFocus();
  expect(button()).toHaveAttribute("aria-pressed", "false");
  await userEvent.keyboard("{Enter}");
  expect(button()).toHaveAttribute("aria-pressed", "true");
  expect(pause).toHaveBeenCalled();
  await see(false);
  await see(true);
  expect(play).toHaveBeenCalledTimes(1);
  await userEvent.keyboard(" ");
  expect(play).toHaveBeenCalledTimes(2);
});

test("less motion: the poster and the four steps alone, as soon as the reader asks", async () => {
  render(<Film />);
  await see(true);
  at(4);
  media("reduce", true);
  expect(film()).toBeNull();
  expect(button()).toBeNull();
  expect(screen.getByRole("img")).toBeInTheDocument();
  expect(screen.getAllByRole("listitem")).toHaveLength(4);
  expect(current()).toBe(-1);
  media("reduce", false);
  expect(film()).not.toBeNull();
});

test("less motion from the start: nothing even watches for the film", () => {
  on.reduce = true;
  render(<Film />);
  expect(eyes).toHaveLength(0);
  expect(film()).toBeNull();
});

test("a file that fails leaves the poster and the steps; a refused play offers the button", async () => {
  play.mockRejectedValueOnce(new DOMException("", "NotAllowedError"));
  render(<Film />);
  await see(true);
  expect(button()).toHaveAttribute("aria-pressed", "true");
  play.mockRejectedValueOnce(new DOMException("", "NotSupportedError"));
  await userEvent.click(button()!);
  expect(button()).toHaveAttribute("aria-pressed", "false");
  fireEvent.error(film()!);
  expect(film()).toBeNull();
  expect(button()).toBeNull();
  expect(screen.getByRole("img")).toBeInTheDocument();
  expect(current()).toBe(-1);
});

test("a page without the film's files draws nothing", () => {
  document.documentElement.dataset.mapAssets = "__MAP_ASSETS__";
  const { container } = render(<Film />);
  expect(container).toBeEmptyDOMElement();
});

test("a reader who saves data loads the film only by asking for it", async () => {
  vi.stubGlobal("navigator", Object.assign(Object.create(navigator), { connection: { saveData: true } }));
  render(<Film />);
  await see(true);
  expect(film()).toBeNull();
  await act(async () => button()!.click());
  expect(film()).toHaveAttribute("src", "vendor/wide.mp4");
  expect(play).toHaveBeenCalled();
});

test("muted until the reader asks for the sound, which also starts a held film", async () => {
  render(<Film />);
  await see(true);
  const sound = screen.getByRole("button", { name: "Sound" });
  expect(sound).toHaveAttribute("aria-pressed", "false");
  await userEvent.click(button()!);
  await userEvent.tab({ shift: true });
  expect(sound).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  expect(sound).toHaveAttribute("aria-pressed", "true");
  expect(film()!.muted).toBe(false);
  expect(button()).toHaveAttribute("aria-pressed", "false");
  await userEvent.keyboard("{Enter}");
  expect(film()!.muted).toBe(true);
  expect(button()).toHaveAttribute("aria-pressed", "false");
});

test("a hidden tab stops the film, and the reader's own choice is kept", async () => {
  let hidden = false;
  vi.spyOn(document, "hidden", "get").mockImplementation(() => hidden);
  const turn = (away: boolean) => act(() => { hidden = away; document.dispatchEvent(new Event("visibilitychange")); });
  render(<Film />);
  await see(true);
  pause.mockClear();
  turn(true);
  expect(pause).toHaveBeenCalled();
  fireEvent.pause(film()!);
  expect(button()).toHaveAttribute("aria-pressed", "false");
  turn(false);
  expect(play).toHaveBeenCalledTimes(2);
});

test("a pause from the headset or the system shows on the button", async () => {
  render(<Film />);
  await see(true);
  fireEvent.pause(film()!);
  expect(button()).toHaveAttribute("aria-pressed", "true");
  fireEvent.play(film()!);
  expect(button()).toHaveAttribute("aria-pressed", "false");
});

test("a turned phone goes on where the film was, in the same player", async () => {
  render(<Film />);
  await see(true);
  const player = film()!;
  at(7.2);
  media("width", true);
  expect(film()).toBe(player);
  at(0);                                                             // the new file, before it is read
  fireEvent.loadedMetadata(player);
  expect(player.currentTime).toBe(7.2);
});
