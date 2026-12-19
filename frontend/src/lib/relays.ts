// A repeater's state in plain words, from its silence and its usual pace (old web/js/51-relays.js and
// the helpers of 61-repeaters.js): the table rows, the repeater sheet and, later, the PWA watch.
import { ago, fmt, pct } from "./format";
import { locale, tr } from "./i18n";
import type { Node, Status } from "./report";

/** The fields of report.nodes[] the repeater views read (analysis.py). */
export interface Repeater extends Node {
  name: string;
  status: Status;
  region?: string | boolean | null;
  importance: number;
  basis?: string;
  gap_h?: number | null;
  rate_h?: number | null;
  last_advert_h?: number | null;
  up7?: number | null;
  up30?: number | null;
  incidents30?: number | null;
  p_alive?: number | null;
  expected_missing?: number | null;
  relays_1h?: number | null;
  relays_24h?: number | null;
  spark?: number[] | null;
  observers?: number | null;
  [key: string]: unknown;
}

/** Problems first: the table's default order and its State sort. */
export const SEVERITY: Record<string, number> = { down: 0, "likely-down": 1, uncertain: 2, idle: 3, up: 4, retired: 5 };

/** A share of time in service; 99.x % keeps its decimal so it never reads as 100 %. */
export const avail = (v: number | null | undefined) => (v === null || v === undefined ? "—" : pct(v, v > 0.99 && v < 1 ? 1 : 0));

/** Lower case, no accents: what the filters and the search compare. */
export const searchKey = (value: unknown) => String(value ?? "").toLocaleLowerCase(locale()).normalize("NFD").replace(/\p{Diacritic}/gu, "");

/** The usual interval between two relays, from relays per hour. */
export function every(rateH: number | null | undefined) {
  if (!(rateH! > 0)) return null;
  const min = 60 / rateH!;
  return min < 1 ? `${fmt(Math.max(5, Math.round(min * 12) * 5), 0)} s` : min < 90 ? `${fmt(min, 0)} min` : `${fmt(min / 60, 1)} h`;
}

export function relayStory(n: Pick<Repeater, "status" | "rate_h" | "gap_h" | "last_advert_h">) {
  const usual = every(n.rate_h);
  switch (n.status) {
    case "up": return usual ? tr`Relays normally, about every ${usual}. Last relay ${ago(n.gap_h)} ago.` : tr`Relays normally. Last relay ${ago(n.gap_h)} ago.`;
    case "uncertain": return usual ? tr`Quieter than usual: silent for ${ago(n.gap_h)} while it usually relays every ${usual}.` : tr`Quieter than usual: silent for ${ago(n.gap_h)}.`;
    case "likely-down": return usual ? tr`Silent for ${ago(n.gap_h)} while it usually relays every ${usual}: probably out of service.` : tr`Silent for ${ago(n.gap_h)}: probably out of service.`;
    case "down": return usual ? tr`Silent for ${ago(n.gap_h)} while it usually relays every ${usual}: out of service.` : tr`Silent for ${ago(n.gap_h)}: out of service.`;
    case "idle": return tr`Announces itself (last advert ${ago(n.last_advert_h)} ago) but no relayed message has been seen.`;
    default: return tr`No sign of life for ${ago(n.last_advert_h ?? n.gap_h)}.`;
  }
}
