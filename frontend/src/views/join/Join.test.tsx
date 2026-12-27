import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";

vi.mock("@/lib/engines/atlas", async (real) => ({ ...(await real<typeof import("@/lib/engines/atlas")>()), webglAvailable: () => true }));
vi.mock("@/lib/engines/minimap", () => ({ createMiniMap: vi.fn() }));

import { createMiniMap } from "@/lib/engines/minimap";
import { setLanguage } from "@/lib/i18n";
import { indexReport, type Report } from "@/lib/report";
import { RouteProvider } from "@/app/route";
import { simpleReport } from "@/test/fixtures";
import fr from "../../../../meshinsight/web/fr.json";
import { Join } from "./Join";

const engine = () => ({ ready: Promise.resolve(), set: vi.fn(), image: vi.fn(), fit: vi.fn(), center: vi.fn(), setTheme: vi.fn(), setDepth: vi.fn(), turn: vi.fn(), destroy: vi.fn() });

function show(report: Report) {
  const e = engine();
  vi.mocked(createMiniMap).mockReset().mockReturnValue(e as never);
  indexReport(report);
  render(<RouteProvider><Join report={report} /></RouteProvider>);
  return e;
}
const clickMap = (lat: number, lon: number) => act(() => vi.mocked(createMiniMap).mock.calls[0][1].onPoint!(lat, lon));

afterEach(() => { setLanguage("en", {}); document.documentElement.lang = "en"; history.replaceState(null, "", "#"); });

test("the region's radio preset, the naming habit and the share of 2-byte path hashes", async () => {
  const writeText = vi.fn(() => Promise.resolve());
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
  show(simpleReport());
  expect(screen.getAllByRole("heading", { level: 2 }).slice(0, 4).map((h) => h.textContent)).toEqual(["What is MeshCore?", "Get a radio", "Set it up", "Check that you are heard"]);
  const preset = screen.getByRole("heading", { name: "Set it up" }).closest("li")!;
  expect(within(preset).getAllByRole("definition").map((d) => d.textContent)).toEqual(["869.618 MHz", "62.5 kHz", "SF8", "CR8"]);
  expect(preset).toHaveTextContent("Measured on 97% of the receptions in the window.");
  await userEvent.click(within(preset).getByRole("button", { name: "Copy the settings" }));
  expect(writeText).toHaveBeenCalledWith("869.618 MHz · 62.5 kHz · SF8 · CR8");
  expect(within(preset).getByRole("button", { name: "Copied" })).toBeInTheDocument();
  expect(screen.getByText(/like BE-BRU-1140-roof-solar: 395 of the 559 repeaters in the region do/)).toBeInTheDocument();
  expect(screen.getByText("64%")).toBeInTheDocument();
  expect(screen.getByText("set radio 869.618,62.5,8,8", { exact: false })).toBeInTheDocument();
});

test("the film sits in the first section, once the page names its files", () => {
  document.documentElement.dataset.mapAssets = JSON.stringify({ film: "vendor/film.mp4", filmPoster: "vendor/film.webp" });
  vi.stubGlobal("IntersectionObserver", class { observe() {} disconnect() {} });
  show(simpleReport());
  const section = screen.getByRole("region", { name: "What is MeshCore?" });
  expect(within(section).getByRole("figure", { name: "The journey of a message" })).toBeInTheDocument();
  vi.unstubAllGlobals();
  delete document.documentElement.dataset.mapAssets;
});

test("figures follow the page language", () => {
  setLanguage("fr", fr);
  document.documentElement.lang = "fr";
  show(simpleReport());
  const preset = screen.getByRole("heading", { name: fr["Set it up"] }).closest("li")!;
  expect(within(preset).getAllByRole("definition").map((d) => d.textContent)).toEqual(["869,618 MHz", "62,5 kHz", "SF8", "CR8"]);
});

test("free prefixes at the region's centre, then at a site picked on the map", async () => {
  const writeText = vi.fn(() => Promise.resolve());
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
  const e = show(simpleReport());
  const panel = screen.getByRole("region", { name: "Pick a free prefix for a new repeater" });
  expect(panel).toHaveTextContent("Here, 125 of the 254 usable first bytes are free and 85 more carry a low risk.");
  const chips = within(panel).getAllByRole("button", { name: /first byte/ });
  expect(chips.map((c) => c.querySelector("b")!.textContent)).toEqual(["8A29", "7950", "307F", "8897"]);
  await userEvent.click(chips[0]);
  expect(writeText).toHaveBeenCalledWith("8A29");
  // the grid: 256 first bytes, one opens who holds it
  const grid = within(panel).getByRole("group", { name: "All first bytes at this site" });
  expect(within(grid).getAllByRole("button")).toHaveLength(256);
  await userEvent.click(within(grid).getByRole("button", { name: "01" }));
  expect(panel).toHaveTextContent("01 · Free · risk 0.3%");
  expect(panel).toHaveTextContent("BE-LG-PPW-DS16");
  expect(e.set).toHaveBeenLastCalledWith("holders", expect.arrayContaining([expect.objectContaining({ fill: "--ink" })]));
  // a key already owned
  await userEvent.type(within(panel).getByLabelText("Check a key you already have"), "zz");
  await userEvent.click(within(panel).getByRole("button", { name: "Check" }));
  expect(panel).toHaveTextContent("Type at least the first two hexadecimal characters of the public key.");
  // a site too far out is not checked
  clickMap(51.5, 6.5);
  expect(panel).toHaveTextContent("This site is 180 km from the centre of the region. Prefixes are only checked up to 172 km");
});

test("a fresh store without radio model, traffic or prefixes: explicit notes, no prefix panel", () => {
  const r = simpleReport() as Record<string, unknown>;
  delete (r.meta as Record<string, unknown>).radio;
  delete r.traffic;
  delete r.prefixes;
  show(r as unknown as Report);
  expect(screen.getByText("The radio settings are not in this snapshot yet.")).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Pick a free prefix for a new repeater" })).toBeNull();
  expect(screen.getByRole("region", { name: "#BEmesh repeater settings" })).toBeInTheDocument();
});
