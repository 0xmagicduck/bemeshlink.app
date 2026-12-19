// A repeater's clock (web/js/15-clock.js): category from its whole advert series (clock.py), offset =
// signed time − reception (+ = ahead). The repeater table and sheet show the same cell.
import { ago, fmt, fmtS } from "@/lib/format";
import { tr } from "@/lib/i18n";

export type Clock = {
  category: string; offset_s: number | null; drift_s_day?: number | null; reboots?: number;
  uptime_h?: number | null; good_before?: number | null;
};

const CLOCK: Record<string, { label: () => string; color: string }> = {
  ok: { label: () => tr("ok"), color: "--good" }, drift: { label: () => tr("drift"), color: "--warning" },
  wrong: { label: () => tr("wrong"), color: "--serious" }, reset: { label: () => tr("reset at reboot"), color: "--idle" },
  unset: { label: () => tr("never set"), color: "--critical" },
};
/** Categories in their sort order, best first. */
export const CLOCK_ORDER = ["ok", "drift", "reset", "wrong", "unset"];

export function fmtOffset(s: number | null | undefined) {
  if (s === null || s === undefined) return "—";
  const a = Math.abs(s), side = s > 0 ? tr("ahead") : tr("behind");
  if (a >= 365 * 86400) return `${fmt(a / 86400 / 365, 1)}${tr(" y")} ${side}`;
  if (a >= 2 * 86400) return `${fmt(a / 86400, 0)}${tr(" d")} ${side}`;
  if (a >= 3600) return `${fmt(a / 3600, 0)} h ${side}`;
  if (a >= 60) return `${fmt(a / 60, 0)} min ${side}`;
  return `${fmt(a, 0)} s ${side}`;
}

export function clockTitle(c: Clock) {
  if (c.category === "reset") return tr`Rebooted and the clock restarted at the firmware's default date; it was ${fmtOffset(c.good_before)} before the reboot. Usually set again soon.`;
  if (c.category === "unset") return tr`Clock never set since boot (${fmtOffset(c.offset_s)})${c.uptime_h !== null && c.uptime_h !== undefined ? `; up ${ago(c.uptime_h)} at its last advert` : ""}.`;
  return tr`Median of its last adverts: ${fmtOffset(c.offset_s)}${c.drift_s_day !== null && c.drift_s_day !== undefined ? ` · drift ${fmtS(c.drift_s_day, 1)} s/day` : ""}`;
}

export function ClockCell({ c }: { c: Clock | null | undefined }) {
  if (!c) return <span className="text-ink-2" title={tr("No signed advert in the last 7 days")}>—</span>;
  const k = CLOCK[c.category] || { label: () => c.category, color: "--idle" };
  const text = c.category === "drift" || c.category === "wrong" ? fmtOffset(c.offset_s) : k.label();
  const reboots = (c.reboots || 0) >= 2 && (
    <>{" "}<span className="ml-1 rounded border border-grid px-1 text-xs text-ink-2" title={tr("reboots seen this week through clock resets")}>{tr`${c.reboots}× reboot`}</span></>
  );
  if (c.category === "ok") return <><span className="text-ink-2" title={clockTitle(c)}>{text}</span>{reboots}</>;
  return (
    <>
      <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-xs" title={clockTitle(c)}>
        <span aria-hidden className="inline-block size-2 shrink-0 rounded-full" style={{ background: `var(${k.color})` }} />{text}
      </span>
      {reboots}
    </>
  );
}
