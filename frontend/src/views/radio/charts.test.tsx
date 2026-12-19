// The SNR histogram's threshold marks: their labels never sit on each other, even when the
// thresholds are close (effective −7.5 dB and datasheet −7 dB on a production report).
import { render } from "@testing-library/react";
import { Histogram } from "./charts";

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
