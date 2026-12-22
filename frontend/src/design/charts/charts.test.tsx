// Parity with the old charts: the same inputs give the same ticks, labels and data table as
// meshinsight/web/js/10-charts.js (src/test/legacy-charts.json was written by running it under jsdom).
import { vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { setLanguage } from "@/lib/i18n";
import { fmt, pct } from "@/lib/format";
import legacy from "@/test/legacy-charts.json";
import { BarsH, Columns, DotCI, Dumbbell, LineChart, SegBar, Sparkline, niceTicks } from ".";
import { ChartData } from "./frame";
import { fitTicks } from "./scale";

const { inputs: I, expected: E } = legacy;
type Dump = { label: string | null; texts: string[]; head: string[]; rows: string[][]; legend: string[]; empty: string | null; height: string | null };

beforeAll(() => setLanguage("en", {}));

function dump(host: HTMLElement): Dump {
  const svg = host.querySelector("svg");
  return {
    label: svg?.getAttribute("aria-label") ?? null,
    texts: [...host.querySelectorAll("svg text")].map((t) => t.textContent ?? ""),
    head: [...host.querySelectorAll("details th")].map((t) => t.textContent ?? ""),
    rows: [...host.querySelectorAll("details tbody tr")].map((r) => [...(r as HTMLTableRowElement).cells].map((c) => c.textContent ?? "")),
    legend: [...host.querySelectorAll("[data-legend] li")].map((t) => t.textContent ?? ""),
    empty: host.querySelector("[data-empty]")?.textContent ?? null,
    height: svg?.getAttribute("height") ?? null,
  };
}
const draw = (ui: React.ReactElement) => dump(render(ui).container);
const fx = (x: number, long?: boolean) => (long ? `hour ${x}` : `${x}h`);

test("niceTicks steps like the old charts", () => {
  expect(I.ticks.map(([lo, hi, n]) => niceTicks(lo, hi, n))).toEqual(E.ticks);
});

test("line chart: ticks, summary and data table", () => {
  expect(draw(<LineChart x={I.line.x} series={[{ name: "Relays", values: I.line.values, color: "var(--s1)", area: true }]}
    band={I.line.band} bandName="Same hour" fmtX={fx} />)).toEqual(E.line);
  expect(draw(<LineChart x={I.line.x} series={[{ name: "Big", values: I.line.big, color: "var(--s1)" }]} fmtX={fx} height={180} />)).toEqual(E.lineBig);
  expect(draw(<LineChart x={I.line.x} yMin={0} yMaxFixed={1} fmtY={(v) => pct(v)} height={260} fmtX={fx}
    series={[{ name: "A", values: [0.1, 0.5, 0.9, 0.7, 0.3, 0.2], color: "var(--s1)" }, { name: "B", values: [0.2, null, 0.4, 0.6, 0.8, 1], color: "var(--s2)" }]} />)).toEqual(E.linePct);
});

test("line chart without observations says so", () => {
  expect(draw(<LineChart x={[]} series={[{ name: "A", values: [], color: "var(--s1)" }]} fmtX={fx} />)).toEqual(E.lineEmpty);
});

test("horizontal bars", () => {
  expect(draw(<BarsH items={I.bars} unit="Packets" />)).toEqual(E.bars);
  expect(draw(<BarsH items={I.bars.map((b) => ({ ...b, value: b.value / 1000 }))} fmt={(v) => fmt(v, 1) + "%"} />)).toEqual(E.barsFmt);
});

test("columns label every k-th column and fold their table", () => {
  const items = I.columns.map((value, i) => ({ label: i === 20 ? "20+" : String(i), value }));
  expect(draw(<Columns items={items} xName="Hops" unit="Floods" />)).toEqual(E.columns);
});

test("segmented bar legend", () => {
  expect(draw(<SegBar parts={I.seg} />)).toEqual(E.seg);
});

test("dot plot with intervals", () => {
  expect(draw(<DotCI items={I.dot} name="Receiver bias" unit=" dB" />)).toEqual(E.dot);
});

// since the parity run: a true minus, half steps written as such (2.5 read "3"), names cut to what capitals need
test("dumbbell", () => {
  expect(draw(<Dumbbell items={I.dumbbell} aName="Naive" bName="Debiased" />)).toEqual(E.dumbbell);
});

test("sparkline draws the same polyline, named when given a label", () => {
  const { container } = render(<Sparkline values={I.spark} label="Relays per day" />);
  const legacyPoints = E.spark.match(/points="([^"]+)"/)![1];
  expect(container.querySelector("polyline")!.getAttribute("points")).toBe(legacyPoints);
  expect(container.querySelector("svg")).toHaveAttribute("aria-label", "Relays per day");
  expect(render(<Sparkline values={[]} />).container.innerHTML).toBe("");
});

// ≈ 6.5 px a character at the charts' 10.5 px mono figures (tokens.css .chart svg text)
const extent = (t: Element) => {
  const x = Number(t.getAttribute("x")), w = (t.textContent || "").length * 6.5, a = t.getAttribute("text-anchor");
  return a === "end" ? [x - w, x] : a === "middle" ? [x - w / 2, x + w / 2] : [x, x + w];
};

test("the left margin fits the longest tick label (no clipped \"10,000 s\")", () => {
  const { container } = render(<LineChart x={[0, 1, 2]} series={[{ name: "Airtime", values: [0, 5000, 10000], color: "var(--s1)" }]}
    fmtX={fx} fmtY={(v) => `${fmt(v, 0)} s`} />);
  const tick = [...container.querySelectorAll("svg text")].find((t) => t.textContent === "10,000 s")!;
  expect(extent(tick)[0]).toBeGreaterThanOrEqual(0);
});

test("a day of hours is labelled on a regular step, and thousands are written one way on an axis", () => {
  const { container } = render(<LineChart x={Array.from({ length: 24 }, (_, i) => i)} series={[{ name: "Relays", values: Array.from({ length: 24 }, (_, i) => 600 * i), color: "red" }]} fmtX={(h) => `${h}:00`} />);
  const texts = [...container.querySelectorAll("svg text")].map((t) => t.textContent);
  expect(texts).toEqual(["0", "5k", "10k", "0:00", "4:00", "8:00", "12:00", "16:00", "20:00", "23:00"]);
});

test("date labels on the x axis never overlap at 540 px", () => {
  const width = vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(540);
  const xs = Array.from({ length: 40 }, (_, i) => 1797590061 + i * 3600);
  const { container } = render(<LineChart x={xs} series={[{ name: "Score", values: xs.map((_, i) => 60 + (i % 5)), color: "var(--s1)" }]}
    fmtX={() => "18/12, 11:40"} yMin={0} yMaxFixed={100} />);
  width.mockRestore();
  const labels = [...container.querySelectorAll("svg text")].filter((t) => t.textContent === "18/12, 11:40").map(extent);
  expect(labels.length).toBeGreaterThanOrEqual(2);
  for (let i = 1; i < labels.length; i++) expect(labels[i][0]).toBeGreaterThan(labels[i - 1][1]);
});

test("crowded ticks drop the labels that would touch the one before", () => {
  expect(fitTicks(["1 km", "2 km", "5 km", "10 km"], [0, 20, 60, 62])).toEqual([true, false, true, false]);
});

test("a chart's rows open from its table, for who cannot click a mark", () => {
  const open = vi.fn();
  render(<ChartData head={["Repeater", "dB"]} rows={[["A", "1"], ["B", "2"]]} onRow={open} />);
  fireEvent.click(screen.getByText("B"));
  expect(open).toHaveBeenCalledWith(1);
});

test("a chart of counts has no tick at half a packet, and a series of zeros no scale at all", () => {
  const labels = (values: number[]) => {
    const { container, unmount } = render(<LineChart x={[0, 1, 2]} fmtX={(x) => `x${x}`} series={[{ name: "n", values, color: "red" }]} />);
    const out = [...container.querySelectorAll("svg text")].map((e) => e.textContent!).filter((s) => !s.startsWith("x"));
    unmount();
    return out;
  };
  expect(labels([0, 1, 0])).toEqual(["0", "1"]);
  expect(labels([0, 0, 0])).toEqual(["0"]);
});
