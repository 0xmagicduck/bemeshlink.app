// Number and time formatting, identical to the old 00-core.js so figures match the server first paint.
import { locale, tr } from "./i18n";

type Maybe = number | null | undefined;
const finite = (v: Maybe): v is number => typeof v === "number" && Number.isFinite(v);

// a real minus sign, as wide as the plus; `least`: decimals kept even when zero, so a column lines up
export const fmt = (v: Maybe, digits = 1, least = 0) =>
  finite(v) ? v.toLocaleString(locale(), { maximumFractionDigits: digits, minimumFractionDigits: least }).replace("-", "−") : "—";

export const fmtS = (v: Maybe, digits = 1, least = 0) =>
  finite(v) ? (v > 0 ? "+" : v < 0 ? "−" : "") + fmt(Math.abs(v), digits, least) : "—";

export const pct = (v: Maybe, digits = 0, least = 0) =>
  finite(v) ? v.toLocaleString(locale(), { style: "percent", maximumFractionDigits: digits, minimumFractionDigits: least }) : "—";

export const compact = (v: Maybe, from = 1e4) =>
  finite(v) && v >= from
    // British English writes a million "m", which reads as metres here
    ? new Intl.NumberFormat(locale(), { notation: "compact", maximumFractionDigits: 1 }).format(v).replace(/(\d)m$/, "$1M")
    : fmt(v, 0);

/** A length of time as people say it: "42 min", "8 h 20", "14 h", "2.5 d". */
export function duration(seconds: Maybe) {
  if (!finite(seconds)) return "—";
  if (seconds < 60) return "<1 min";
  const min = Math.round(seconds / 60);
  if (min < 60) return tr`${min} min`;
  if (min < 600) return min % 60 ? tr`${Math.floor(min / 60)} h ${String(min % 60).padStart(2, "0")}` : tr`${min / 60} h`;
  if (min < 48 * 60) return tr`${Math.round(min / 60)} h`;
  const days = min / 1440;
  return fmt(days, days < 10 ? 1 : 0) + tr(" d");
}
/** A duration given in hours, as most of the report's fields are. */
export const ago = (hours: Maybe) => duration(finite(hours) ? hours * 3600 : null);

/** When something began, as short as it stays clear: the hour within a day, the weekday within a week, then the date. */
export function since(ts: number, now: number) {
  const age = now - ts, time = { hour: "2-digit", minute: "2-digit" } as const;
  return new Date(ts * 1000).toLocaleString(locale(), age < 86400 ? time
    : age < 6 * 86400 ? { weekday: "short", ...time } : { day: "numeric", month: "short", ...(age > 300 * 86400 && { year: "numeric" }) });
}

/** A share that went up or down: +21%, −4%. */
export const pctS = (v: number, d = 0) => (v > 0 ? "+" : v < 0 ? "−" : "") + pct(Math.abs(v), d);

/** An interval of shares with one sign at its end: 0.3–1.1%. */
export const pctRange = ([a, b]: number[], d = 1) => `${fmt(100 * a, d)}–${pct(b, d)}`;

/** A compass point of the report (N, NE…) in the page's language. */
export const compass = (d: string) => ({ NE: tr("NE"), E: tr("E"), SE: tr("SE"), S: tr("S"), SW: tr("SW"), W: tr("W"), NW: tr("NW") } as Record<string, string>)[d] || d;
