// Partial hours: a report rarely starts or ends on the hour (lib/hours.ts), and no chart may show that as an outage.
import { render, screen } from "@testing-library/react";
import { HourBars } from "@/views/home/HourBars";
import { LineChart } from "@/design/charts";
import { hourly } from "./hours";
import type { Report } from "./report";

const H = 3600, NOON = 1797940800;
/** 24 h up to `now`: every clock hour touched, the first and the last with what they really cover. */
function report(now: number) {
  const first = Math.floor((now - 24 * H) / H) * H, hours: number[] = [];
  for (let t = first; t < now; t += H) hours.push(t);
  const share = (t: number) => (Math.min(now, t + H) - Math.max(now - 24 * H, t)) / H;
  return { meta: { generated: now, window_h: 24, region: {} }, nodes: [], edges: [], observers: [],
    traffic: { hours, series: { region_relays: hours.map((t) => Math.round(9000 * share(t))) }, baseline_region_relays: hours.map((_, i) => (i % 5 ? 8000 : null)) } } as unknown as Report;
}

test("at hh:15 the first hour goes and the last is still filling; on the hour every hour is whole", () => {
  const late = hourly(report(NOON + 900));
  expect([late.hours.length, late.partialLast, late.whole.length]).toEqual([24, true, 23]);
  const sharp = hourly(report(NOON));
  expect([sharp.hours.length, sharp.partialLast, sharp.whole.length]).toEqual([24, false, 24]);
  expect(hourly({ meta: { generated: 0, window_h: 24, region: {} } } as unknown as Report).hours).toEqual([]);
});

test.each([[NOON + 900, 23], [NOON, 24], [NOON - 14, 23]])("the home's bars are all whole hours (report at %i)", (now, bars) => {
  const { container } = render(<HourBars report={report(now)} />);
  const heights = [...container.querySelectorAll("rect")].map((r) => Number(r.getAttribute("height")));
  expect(heights).toHaveLength(bars);
  expect(Math.min(...heights)).toBe(Math.max(...heights));
  expect(screen.getByRole("img")).toHaveAccessibleName(`Relays per hour over the last ${bars} hours, peak 9,000`);
});

test("a chart sets the hour in progress apart and does not call it the latest", () => {
  const x = [0, 1, 2, 3].map((i) => NOON + i * H);
  const chart = (partialLast: boolean) => render(<LineChart x={x} partialLast={partialLast} fmtX={(t) => String((t - NOON) / H)}
    series={[{ name: "Relays", values: [900, 910, 920, 100], color: "red" }]} />);
  const { container, unmount } = chart(true);
  expect(screen.getByRole("img")).toHaveAccessibleName("Relays: latest 920, max 920");
  expect(container.querySelectorAll("polyline[stroke-dasharray]")).toHaveLength(1);
  expect(container).toHaveTextContent("3 (hour in progress)");
  unmount();
  chart(false);
  expect(screen.getByRole("img")).toHaveAccessibleName("Relays: latest 100, max 920");
});
