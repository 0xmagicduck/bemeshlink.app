// A repeater's clock in a table cell or a sheet (old web/js/15-clock.js): its category from the whole
// advert series (clock.py), offset = signed time − reception (+ = ahead); the detail is in the title.
import { ago, fmt, fmtS } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { StatusMark } from "./StatusMark";
import type { Clock } from "@/lib/report";

// the state marks double as severity: a drifting clock is doubtful, a wrong one failing, one never set out
const MARK: Record<string, string> = { drift: "uncertain", wrong: "likely-down", reset: "idle", unset: "down" };
/** A category's label in the page language. */
export const clockLabel = (category: string) =>
  ({ ok: tr("ok"), drift: tr("drift"), wrong: tr("wrong"), reset: tr("reset at reboot"), unset: tr("never set") } as Record<string, string>)[category] ?? category;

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

export function ClockCell({ clock: c }: { clock: Clock | null | undefined }) {
  if (!c) return <span className="text-ink-2" title={tr("No signed advert in the last 7 days")}>—</span>;
  const text = c.category === "drift" || c.category === "wrong" ? fmtOffset(c.offset_s) : clockLabel(c.category);
  const reboots = (c.reboots ?? 0) >= 2 && (
    <span className="ml-1 rounded-sm border border-grid px-1 text-xs text-ink-2" title={tr("reboots seen this week through clock resets")}>{tr`${c.reboots}× reboot`}</span>
  );
  return (
    <span className="whitespace-nowrap">
      {c.category === "ok" ? <span className="text-ink-2" title={clockTitle(c)}>{text}</span> : (
        <span className="inline-flex items-center gap-1.5" title={clockTitle(c)}>
          <StatusMark status={MARK[c.category] || "idle"} decorative />{text}
        </span>
      )}
      {reboots}
    </span>
  );
}
