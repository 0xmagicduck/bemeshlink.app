// Parity with the old charts: the same inputs give the same ticks, labels and data table as
// meshinsight/web/js/10-charts.js (src/test/legacy-charts.json was written by running it under jsdom).
import { render } from "@testing-library/react";
import { setLanguage } from "@/lib/i18n";
import { fmt, pct } from "@/lib/format";
import legacy from "@/test/legacy-charts.json";
import { BarsH, Columns, DotCI, Dumbbell, Grouped, LineChart, Scatter, SegBar, Sparkline, niceTicks } from ".";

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
  expect(draw(<BarsH items={I.bars.map((b) => ({ ...b, value: b.value / 1000 }))} fmt={(v) => fmt(v, 1) + "%"} labelW={100} />)).toEqual(E.barsFmt);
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

test("dumbbell", () => {
  expect(draw(<Dumbbell items={I.dumbbell} aName="Naive" bName="Debiased" />)).toEqual(E.dumbbell);
});

test("scatter with the model line and the demodulation floor", () => {
  expect(draw(<Scatter points={I.scatter as [number, number, number, number][]} model={I.model} floor={{ snr: -12.5, sf: 8 }} />)).toEqual(E.scatter);
});

test("grouped bars", () => {
  expect(draw(<Grouped items={I.grouped} names={["Naive median", "Debiased margin"]} />)).toEqual(E.grouped);
});

test("sparkline draws the same polyline, named when given a label", () => {
  const { container } = render(<Sparkline values={I.spark} label="Relays per day" />);
  const legacyPoints = E.spark.match(/points="([^"]+)"/)![1];
  expect(container.querySelector("polyline")!.getAttribute("points")).toBe(legacyPoints);
  expect(container.querySelector("svg")).toHaveAttribute("aria-label", "Relays per day");
  expect(render(<Sparkline values={[]} />).container.innerHTML).toBe("");
});
