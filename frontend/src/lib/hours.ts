// The report's hourly traffic series (traffic.hours: the clock hours the window touches). The window rarely
// starts or ends on the hour, so the first bucket can hold a few seconds and the last one is still filling:
// drawn like the others, both look like a network that stopped.
import type { Report } from "./report";

type Values = (number | null)[] | null | undefined;

export function hourly(report: Report) {
  const hours = (report.traffic as { hours?: number[] } | undefined)?.hours ?? [];
  const { generated, window_h } = report.meta;
  const from = hours.length && hours[0] < generated - window_h * 3600 ? 1 : 0;
  const partialLast = hours.length > from && generated < hours[hours.length - 1] + 3600;
  const to = hours.length - (partialLast ? 1 : 0);
  return {
    /** The hours to draw, without a first one the window only touches. */
    hours: hours.slice(from),
    /** Whether the last of them is still filling. */
    partialLast,
    /** A series of the report (region_relays, its baseline…) cut to `hours`. */
    cut: (values: Values) => (values ?? []).slice(from),
    /** The hours covered from start to end, and a series cut to them. */
    whole: hours.slice(from, to),
    cutWhole: (values: Values) => (values ?? []).slice(from, to),
  };
}
