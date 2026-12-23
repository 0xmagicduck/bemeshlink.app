// The SNR histogram's threshold marks: their labels never sit on each other, even when the
// thresholds are close (effective −7.5 dB and datasheet −7 dB on a production report).
import { render } from "@testing-library/react";
import { Histogram, PathLoss, streetNo } from "./charts";

const extent = (t: Element) => {
  const x = Number(t.getAttribute("x")), w = (t.textContent || "").length * 6.5, a = t.getAttribute("text-anchor");
  return { y: Number(t.getAttribute("y")), lo: a === "end" ? x - w : x, hi: a === "end" ? x : x + w };
};

test("close threshold marks keep their labels apart and inside the chart", () => {
  const bins = Array.from({ length: 60 }, (_, i) => [-15 + i * 0.5, 10 + i] as [number, number]);
  const marks = [
    { x: -7.5, label: "effective threshold −7.5 dB", color: "red", right: true },
    { x: -7, label: "datasheet −7 dB", color: "grey", right: true },
    { x: -6.5, label: "RSSI takes over above −6 dB", color: "brown" },
  ];
  const { container } = render(<Histogram bins={bins} marks={marks} />);
  const width = Number(container.querySelector("svg")!.getAttribute("viewBox")!.split(" ")[2]);
  const labels = [...container.querySelectorAll("svg text")].filter((t) => marks.some((m) => m.label === t.textContent)).map(extent);
  expect(labels).toHaveLength(3);
  for (const a of labels) {
    expect(a.lo).toBeGreaterThanOrEqual(0);
    expect(a.hi).toBeLessThanOrEqual(width);
    expect(a.y).toBeGreaterThan(8);
    for (const b of labels) if (a !== b && a.y === b.y) expect(a.hi < b.lo || b.hi < a.lo).toBe(true);
  }
});

test("the fitted law keeps its slope where it leaves the plot", () => {
  const { container } = render(<PathLoss rows={[[0.2, 5, 1, 0, 9, -1, 0, 0, null], [20, -10, 1, 0, 9, -1, 0, 0, null]]}
    model={{ mu: 10, beta: -40, xbar: 0, c: -13, path_loss_exponent: 4 }} showSilent />);
  const at = (l: Element, k: string) => Number(l.getAttribute(k)), law = container.querySelector("g[clip-path] line")!;
  const frame = container.querySelector("clipPath rect")!;
  expect(at(law, "y1")).toBeLessThan(at(frame, "y"));      // starts above the plot: cut, not bent
  expect(at(law, "y2")).toBeGreaterThan(at(frame, "y") + at(frame, "height"));
});

test("street trees left out for the links heard are not said to bring no gain", () => {
  expect(streetNo("heard-links")).toContain("signal of heard links");
  expect(streetNo("no-gain")).toContain("no gain");
});
