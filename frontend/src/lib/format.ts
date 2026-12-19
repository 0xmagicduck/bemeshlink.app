// Number and time formatting, identical to the old 00-core.js so figures match the server first paint.
import { locale, tr } from "./i18n";

type Maybe = number | null | undefined;
const finite = (v: Maybe): v is number => typeof v === "number" && Number.isFinite(v);

export const fmt = (v: Maybe, digits = 1) =>
  finite(v) ? v.toLocaleString(locale(), { maximumFractionDigits: digits }) : "—";

export const fmtS = (v: Maybe, digits = 1) =>
  finite(v) ? (v > 0 ? "+" : v < 0 ? "−" : "") + fmt(Math.abs(v), digits) : "—";

export const pct = (v: Maybe, digits = 0) =>
  finite(v) ? v.toLocaleString(locale(), { style: "percent", maximumFractionDigits: digits }) : "—";

export const compact = (v: Maybe) =>
  finite(v) && v >= 1e4
    ? new Intl.NumberFormat(locale(), { notation: "compact", maximumFractionDigits: 1 }).format(v)
    : fmt(v, 0);

/** A duration given in hours. */
export function ago(hours: Maybe) {
  if (!finite(hours)) return "—";
  if (hours < 1 / 60) return "<1 min";
  if (hours < 1) return fmt(hours * 60, 0) + " min";
  if (hours < 48) return fmt(hours, 1) + " h";
  return fmt(hours / 24, 1) + tr(" d");
}
