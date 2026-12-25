import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";

vi.mock("@/lib/engines/atlas", async (real) => ({ ...(await real<typeof import("@/lib/engines/atlas")>()), webglAvailable: () => true }));
vi.mock("@/lib/engines/minimap", async (real) => ({ ...(await real<typeof import("@/lib/engines/minimap")>()), createMiniMap: vi.fn() }));

import { createMiniMap } from "@/lib/engines/minimap";
import { RouteProvider } from "@/app/route";
import { indexReport, type Report } from "@/lib/report";
import { fullReport } from "@/test/fixtures";
import wardrive from "@/test/wardrive.json";
import { parseHash } from "@/app/route";
import { viewComponent } from "@/app/views";
import { live } from "./live";
import { WardriveView } from "./Wardrive";

type Feature = { type: string; fill?: string; fillOpacity?: number; opacity?: number; tip?: string };
const engine = () => ({ ready: Promise.resolve(), set: vi.fn(), image: vi.fn(), fit: vi.fn(), center: vi.fn(), setTheme: vi.fn(), setDepth: vi.fn(), turn: vi.fn(), destroy: vi.fn() });

// the production wardrive section (cells, repeaters and history trimmed), plus a survey: prod has none yet,
// so its two targets are made up, in the shape wardrive.survey() writes
function populated() {
  const r = { ...fullReport(), ...structuredClone(wardrive) } as Report & { wardrive: Record<string, unknown> };
  const area = Object.keys(r.areas || {})[0];
  r.wardrive.survey = { cell_km: 1, residents: 1208000, squares: 160, measured_squares: 41, measured_share: 0.3127,
    columns: ["lat", "lon", "residents", "p_model", "area"], targets: [[50.8812, 4.4402, 9100, 0.52, area], [50.7901, 4.2655, 6400, 0.47, null]] };
  return r;
}

function open(report: Report, hash = "#wardrive", mode: "simple" | "expert" = "expert") {
  history.replaceState(null, "", hash);
  document.documentElement.dataset.mode = mode;
  const e = engine();
  vi.mocked(createMiniMap).mockReset().mockReturnValue(e as never);
  indexReport(report);
  render(<RouteProvider><WardriveView report={report} /></RouteProvider>);
  return e;
}

beforeEach(() => {
  localStorage.clear();
  Element.prototype.scrollIntoView = vi.fn();   // jsdom has no layout
  live.state.error = "";
  live.state.status = "";
});

test("the production figures read as on the legacy page", () => {
  const report = populated(), W = report.wardrive as unknown as { scores: Record<string, { n: number }>; snr: { repeaters: object[] } };
  W.scores.model.n = W.scores.fitted_in_sample.n = 435;
  Object.assign(W.snr.repeaters[1], { down_bias_db: -60, down_se_db: null, bound: true });
  const e = open(report);
  const kpis = screen.getByRole("list", { name: "Key figures" });
  expect(kpis).toHaveTextContent("Pings in the region1,371over 30 days · contributors: 5 · last");
  expect(kpis).toHaveTextContent("Answered by a repeater72%with a handheld 78%, where the model expected 75%");
  expect(kpis).toHaveTextContent("Handheld in the street−16.2 dBfitted on the pings (± 1.2 dB), against −20 dB assumed · applied to the coverage map and the planner · external antenna −20.3 dB");
  expect(kpis).toHaveTextContent("Log loss, squares left out0.418 → 0.413model as assumed → corrected");

  const scores = screen.getByRole("table", { name: "Scores" });
  expect(within(scores).getAllByRole("row").map((r) => r.textContent)).toEqual([
    "PredictionPingsLog lossBrierPredictedAnswered",
    "Model as assumed4350.3870.11175%78%",
    "Corrected, fitted on the same pings4350.3910.11468%69%",
    "Model as assumed, 5 groups of squares—0.4180.12861%69%",
    "Corrected, each group of squares predicted from the others—0.4130.12168%69%",
  ]);
  expect(screen.getByText(/37.1k links measured from the street to 45 repeaters, 1,119 of them answered/)).toBeInTheDocument();
  expect(screen.getByText("Latest gain of the street trees on the squares left out: +0.016 nats per link.")).toBeInTheDocument();

  const reps = screen.getByRole("table", { name: "Repeaters heard by wardrivers" });
  expect(reps).toHaveTextContent("2,351 hearings · 2,309 matched to a repeater · 2 ambiguous · 40 unknown. Overall: down +4.2 ± 0.2 dB, up +2.8 ± 0.3 dB.");
  expect(within(reps).getAllByRole("row")[1]).toHaveTextContent("BE-BRU-Chatelain3851.5 km+2 ± 0.4 dB−0.1 ± 0.6 dB");
  expect(within(reps).getByText("≤ −60 dB")).toBeInTheDocument();

  expect(screen.getByText("31.3% of the 1.2M residents live in a square where someone has measured: 41 of 160 inhabited squares.")).toBeInTheDocument();

  // the map: one box per cell, its ring from the model as assumed (column 4)
  const cells = e.set.mock.calls.filter(([g]) => g === "cells").at(-1)![1] as Feature[];
  expect(cells).toHaveLength(12);
  expect(cells[0].opacity).toBeCloseTo(0.12 + 0.6 * 0.164);
  expect(cells[0].tip).toContain("0 of 1 pings answered");
  const rows = (wardrive as { wardrive: { cells: { rows: number[][] } } }).wardrive.cells.rows;
  expect(cells.map((c) => c.fill)).toEqual(rows.map(([, , n, ok]) => (ok / n >= 0.5 ? "--good" : "--ink-2")));
  expect(e.fit.mock.calls.at(-1)![0]).toHaveLength(12);   // it opens on the measured squares
  const survey = e.set.mock.calls.filter(([g]) => g === "survey").at(-1)![1] as Feature[];
  expect(survey.map((f) => f.type)).toEqual(["box", "point", "box", "point"]);
});

test("the ring follows the address and the corrected model", async () => {
  const e = open(populated());
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Ring" }), "calibrated");
  expect(location.hash).toBe("#wardrive?ring=calibrated");
  const cells = e.set.mock.calls.filter(([g]) => g === "cells").at(-1)![1] as Feature[];
  expect(cells[0].opacity).toBeCloseTo(0.12 + 0.6 * 0.28);
});

test("a repeater row opens its sheet, a survey row centres the map on its square", async () => {
  const e = open(populated());
  await userEvent.click(screen.getByRole("button", { name: "BE-BRU-Chatelain" }));
  expect(location.hash).toBe("#node=4a447357469759e3e46ab27d451e77f709a0fbdf9c096ebfe977da91c95299bd");
  await userEvent.click(within(screen.getByRole("table", { name: "Where to measure next" })).getAllByRole("button", { name: /\d/ })[0]);
  expect(e.center).toHaveBeenCalledWith(50.8812, 4.4402, 14);
});

test("Simple mode keeps the figures a reader needs and leaves the model checks to Expert", () => {
  open(populated(), "#wardrive", "simple");
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Measure");
  expect(screen.getByText("Pings in the region")).toBeInTheDocument();
  expect(screen.queryByText("Handheld in the street")).toBeNull();
  expect(screen.queryByRole("table", { name: "Scores" })).toBeNull();
  expect(screen.queryByRole("table", { name: "Repeaters heard by wardrivers" })).toBeNull();
  expect(screen.getByRole("table", { name: "Where to measure next" })).toBeInTheDocument();
});

test("a report without wardriving says why, and shows no live card nor door", () => {
  const r = fullReport();
  const e = open(r);
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Wardriving");
  expect(screen.getByText("This instance does not read wardriving uploads.")).toBeInTheDocument();
  expect(screen.queryByRole("list", { name: "Key figures" })).toBeNull();
  expect(screen.queryByText("Wardrive from this phone")).toBeNull();
  expect(screen.queryByText("Or with the MeshMapper app")).toBeNull();
  expect(screen.queryByText("Where to measure next")).toBeNull();
  expect(e.set).not.toHaveBeenCalled();
});

test("an instance with a door but no pings yet: the reason, the live card and the app instructions", () => {
  const r = fullReport() as Report & { wardrive: unknown };
  r.wardrive = { ok: false, reason: "no-data", upload_url: "https://bemeshlink.app/api/v1/wardrive", public_key: "mesh" };
  open(r);
  expect(screen.getByText("No wardriving upload has been received yet.")).toBeInTheDocument();
  expect(screen.getByText("Wardrive from this phone")).toBeInTheDocument();
  expect(screen.getByText("meshmapper://custom-api?url=bemeshlink.app%2Fapi%2Fv1%2Fwardrive&key=mesh")).toBeInTheDocument();
});

test("a browser without Web Bluetooth explains which one to use and cannot connect", () => {
  open(populated());
  expect(screen.getByText(/This browser cannot reach a radio over Bluetooth/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Connect the radio" })).toBeNull();
  expect(screen.queryByRole("checkbox", { name: "Smart ping" })).toBeNull();
});

test("connecting drives the client: a closed picker says nothing, a failure is shown", async () => {
  const fail = { name: "NotFoundError", message: "User cancelled the requestDevice() chooser." };
  const requestDevice = vi.fn().mockRejectedValueOnce(fail).mockRejectedValueOnce(new Error("GATT Server is disconnected."));
  Object.defineProperty(navigator, "bluetooth", { value: { requestDevice }, configurable: true });
  vi.stubGlobal("isSecureContext", true);
  try {
    open(populated());
    expect(screen.queryByText(/This browser cannot reach a radio/)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Connect the radio" }));
    expect(screen.queryByRole("alert")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Connect the radio" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("GATT Server is disconnected.");
    expect(requestDevice).toHaveBeenCalledWith({ filters: [{ services: ["6e400001-b5a3-f393-e0a9-e50e24dcca9e"] }] });
  } finally {
    delete (navigator as { bluetooth?: unknown }).bluetooth;
    vi.unstubAllGlobals();
  }
});

test("an individual key erases after a confirmation and leaves the ranking; a shared key is refused in plain words", async () => {
  const answers = [new Response("{}", { status: 403 }), Response.json({ erased: { samples: 12, sessions: 1 } }), Response.json({ ok: true })];
  const fetched = vi.fn(async () => answers.shift()!);
  const confirm = vi.fn().mockReturnValue(true).mockReturnValueOnce(false);
  vi.stubGlobal("fetch", fetched);
  vi.stubGlobal("confirm", confirm);
  try {
    const r = fullReport() as Report & { wardrive: unknown };
    r.wardrive = { ok: false, reason: "no-data", upload_url: "https://bemeshlink.app/api/v1/wardrive", public_key: "mesh" };
    open(r);
    const erase = screen.getByRole("button", { name: "Erase my measurements" });
    expect(erase).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Individual upload key"), "k".repeat(20));
    await userEvent.click(erase);
    expect(fetched).not.toHaveBeenCalled();   // not confirmed
    await userEvent.click(erase);
    expect(await screen.findByRole("alert")).toHaveTextContent("This key is shared");
    await userEvent.click(erase);
    expect(await screen.findByText(/12 measurements erased/)).toBeInTheDocument();
    const [url, init] = fetched.mock.calls.at(-1) as unknown as [URL, RequestInit];
    expect([String(url), init.method, (init.headers as Record<string, string>)["X-API-Key"]])
      .toEqual(["https://bemeshlink.app/api/v1/wardrive/mine", "DELETE", "k".repeat(20)]);
    await userEvent.click(screen.getByRole("button", { name: "Leave the ranking" }));
    expect(await screen.findByText(/no longer in the wardriving ranking/)).toBeInTheDocument();
    const [to, post] = fetched.mock.calls.at(-1) as unknown as [URL, RequestInit];
    expect([String(to), post.body]).toEqual(["https://bemeshlink.app/api/community/v1/wardrive/profile", '{"withdraw":true}']);
  } finally {
    vi.unstubAllGlobals();
  }
});

test("the smart ping switch is remembered as the legacy page stored it", async () => {
  vi.spyOn(live, "available").mockReturnValue(true);
  open(populated());
  await userEvent.click(screen.getByRole("checkbox", { name: "Smart ping" }));
  expect(localStorage.getItem("mi-wd-smart")).toBe("0");
  expect(screen.getByText("Smart ping off: an automatic ping every 100 m, even in places already measured.")).toBeInTheDocument();
  vi.restoreAllMocks();
});

test("a shared #wardrive link lands on this view, its ring kept", () => {
  const to = parseHash("#wardrive?ring=calibrated");
  expect(to).toEqual({ view: "wardrive", params: { ring: "calibrated" }, anchor: null });
  expect(viewComponent("wardrive", "simple")).toBe(WardriveView);
  expect(viewComponent("wardrive", "expert")).toBe(WardriveView);
  const e = open(populated(), "#wardrive?ring=calibrated");
  const cells = e.set.mock.calls.filter(([g]) => g === "cells").at(-1)![1] as Feature[];
  expect(cells[0].opacity).toBeCloseTo(0.12 + 0.6 * 0.28);
});
