import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { indexReport, type Report } from "@/lib/report";
import { RouteProvider } from "@/app/route";
import { bareModelsReport, modelsReport } from "@/test/fixtures";
import { Radio } from "./Radio";
import { calibrationError } from "./charts";

function show(report: Report, hash = "#radio") {
  history.replaceState(null, "", hash);
  indexReport(report);
  return render(<RouteProvider><Radio report={report} /></RouteProvider>);
}
const figure = (label: string) => screen.getAllByRole("listitem").find((li) => li.firstChild?.textContent === label)!;

afterEach(() => history.replaceState(null, "", "#"));

test("the radio model's key figures, charts and tables read as the legacy view on the production report", () => {
  show(modelsReport(), "#radio?part=model");
  expect(figure("Path-loss exponent")).toHaveTextContent("2.3190% interval 2.28–2.34 · naive fit 0.91");
  expect(figure("Effective decode threshold")).toHaveTextContent("−13 dBdatasheet −10 dB at SF8");
  expect(figure("Shadowing / fading")).toHaveTextContent("8.7 / 3.7 dB");
  expect(figure("Pairs never decoded")).toHaveTextContent("5,2593% put down to blockage · 5,536 links in all");
  expect(figure("Median receiver noise")).toHaveTextContent("−113 dBmkTB + 6 dB noise figure = −120 dBm");
  expect(screen.getByText(/Terrain available for 5,374 fitted links \(5,221 with estimated loss\) · grid 1.5 km/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Belgian landscape grid" })).toBeInTheDocument();
  expect(screen.getByRole("img", { name: /Mean SNR of 40 links against distance; fitted path-loss exponent 2.31/ })).toBeInTheDocument();
  expect(screen.getByText(/^1 left out, stronger than free space allows/)).toBeInTheDocument();
});

test("the view opens on how far the repeaters carry, and the receivers have a part of their own", () => {
  const { unmount } = show(modelsReport());
  expect(screen.getByRole("link", { name: "Range" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByText(/^Half of the \d+ repeaters with a measured link have an even chance of another at/)).toBeInTheDocument();
  const range = screen.getByRole("table", { name: "Range of regional repeaters" });
  expect(within(range).getAllByRole("row")[1]).toHaveTextContent("BE-HEP-SaWoFi-RPT01+6.5 ±3.5 dB97.3 km1.8 km1.0 km");
  expect(screen.queryByRole("table", { name: "Receivers" })).toBeNull();
  unmount();
  show(modelsReport(), "#radio?part=receivers");
  const receivers = screen.getByRole("table", { name: "Receivers" });
  expect(within(receivers).getAllByRole("row")).toHaveLength(11);
  expect(screen.getByText(/Other radio profiles are reported by Erik 🏡 \| 433 \(433.65 MHz, 62.5 kHz, SF8, CR8\)/)).toBeInTheDocument();
});

test("the learned layer shows its scores and the directions that differ most", async () => {
  show(modelsReport(), "#radio?part=learned");
  const learned = screen.getByRole("region", { name: "Learned layer" });
  expect(within(learned).getByText("+0.072")).toBeInTheDocument();
  expect(within(within(learned).getByRole("table", { name: "Where the layer is used" })).getByRole("row", { name: /Links between repeaters/ })).toHaveTextContent("yesbeats the physical model");
  expect(within(learned).getByText("17.6 dB")).toBeInTheDocument();
  expect(within(learned).getByText("27 d")).toBeInTheDocument();
  expect(within(learned).getByText(/^23\.6 dB for the physical model/)).toBeInTheDocument();
  expect(screen.getByText("Between repeaters, the learned layer now corrects the physical model.")).toBeInTheDocument();
  const sectors = within(learned).getByRole("table", { name: "Directions that differ most" });
  await userEvent.click(within(sectors).getByRole("button", { name: "BE-ANR-SenseMeir🌞" }));
  expect(location.hash).toMatch(/^#node=54c0b8ed/);
});

test("hiding never-decoded pairs keeps it in the address and redraws the scatter", async () => {
  show(modelsReport(), "#radio?part=model");
  await userEvent.click(screen.getByRole("checkbox", { name: "show never-decoded pairs" }));
  expect(location.hash).toBe("#radio?part=model&silent=0");
  // the label still counts every link, as the old chart did; the never-decoded dots are gone
  expect(screen.getByRole("img", { name: /Mean SNR of 40 links/ }).querySelectorAll("circle")).toHaveLength(30);
});

test("the signal part keeps its figures and #signal lands on it", () => {
  show(modelsReport(), "#signal");
  const signal = screen.getByRole("region", { name: "Observer-corrected signal" });
  expect(screen.getByRole("link", { name: "Corrected signal" })).toHaveAttribute("aria-current", "page");
  expect(within(signal).getAllByRole("listitem")[0]).toHaveTextContent("Links in the model330");
  expect(signal).toHaveTextContent("Explained variance83%residual σ 3.8 dB");
  expect(signal).toHaveTextContent("Distance slope−9.1 dB/decade");
});

test("a report without radio, signal or learned layer says so instead of throwing", () => {
  const { unmount } = show(bareModelsReport());
  expect(screen.getByText("Radio model unavailable · radio model unavailable")).toBeInTheDocument();
  unmount();
  show(bareModelsReport(), "#signal");
  expect(screen.getByRole("region", { name: "Observer-corrected signal" })).toHaveTextContent("Not enough data.");
});

test("a receiver with no noise floor shows a dash, as the production report has one", () => {
  const report = modelsReport();
  const rx = (report.radio as { receivers: Record<string, unknown>[] }).receivers[0];
  Object.assign(rx, { noise_dbm: null, noise_basis: null, desense_db: null, noise_swing_db: null, rx_index: null, availability: null });
  show(report, "#radio?part=receivers");
  const row = within(screen.getByRole("table", { name: "Receivers" })).getByRole("row", { name: /BE-BRE-ON8AR/ });
  expect(within(row).getAllByRole("cell").slice(3, 6).map((c) => c.textContent)).toEqual(["—", "—", "—"]);
});

test("a repeater no distance gives even odds has no range, ranks last and pulls the median down", () => {
  const report = modelsReport();
  const own = report.nodes.filter((n) => n.region && (n.tx_links as number) > 0 && n.tx_index !== null);
  own.forEach((n) => { n.handheld50_km = null; });
  show(report);
  expect(screen.getByRole("article")).toHaveTextContent(`Half of the ${own.length} repeaters with a measured link`);
  expect(screen.getByRole("article")).toHaveTextContent("half of them never have an even chance.");
  expect(within(screen.getByRole("table", { name: "Range of regional repeaters" })).getAllByText("never 50%")).toHaveLength(own.length);
});

test("a model that says how far it moves from day to day shows that, and warns when it did not settle", () => {
  const report = modelsReport();
  Object.assign((report.radio as { model: object }).model, { exponent_range: [2.1, 2.5], converged: false });
  show(report, "#radio?part=model");
  expect(figure("Path-loss exponent")).toHaveTextContent("2.312.1–2.5 from one day to the next · naive fit 0.91");
  expect(screen.getByText(/read its figures as provisional/)).toBeInTheDocument();
});

test("the calibration error leaves out the pairs nobody expects to work", () => {
  expect(calibrationError([{ calibrated: 0.01, observed: 0.01, attempts: 1e6 }, { calibrated: 0.5, observed: 0.6, attempts: 100 }, { calibrated: null, observed: 1, attempts: 9 }]))
    .toEqual({ points: expect.closeTo(10), attempts: 100 });
  expect(calibrationError([])).toBeNull();
});
