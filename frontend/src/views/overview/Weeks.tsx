// This week against the one before, for the country and each province, on the same repeaters (uptime.week,
// history.py). While the two weeks cannot be compared it says why and from when, never a figure.
import { compact, fmt, fmtS, pct, pctS } from "@/lib/format";
import { locale, tr } from "@/lib/i18n";
import { placeName, type Report, type UptimeWeek } from "@/lib/report";
import { DataTable } from "@/design/DataTable";
import { Section } from "@/design/ViewPage";

type Row = Pick<UptimeWeek, "repeaters" | "up" | "outages" | "relays"> & { key: string; name: string };

/** The figure, then how far it moved; a move under what the eye can trust is "stable". */
const moved = (now: string, change: string, still: boolean) => <>{now} <span className="text-xs text-ink-2 max-sm:block">{still ? tr("stable") : change}</span></>;

export function Weeks({ report }: { report: Report }) {
  const w = (report.uptime as { week?: UptimeWeek } | undefined)?.week;
  if (!w) return null;
  const title = tr("This week against last week");
  if (w.reason || !w.up) {
    const from = w.from == null ? "" : " " + tr`First comparison from ${new Date(w.from * 1000).toLocaleDateString(locale(), { day: "numeric", month: "long" })}.`;
    return (
      <Section title={title}>
        <p className="max-w-[60ch] text-sm text-ink-2">{(w.reason === "rules" ? tr("The way an outage is judged changed less than two weeks ago: figures from before and after do not compare.")
          : w.reason === "collection" ? tr("Too many hours were not collected in one of the two weeks to compare them.")
            : tr("The record does not hold two full weeks yet.")) + from}</p>
      </Section>
    );
  }
  const country = { ...w, key: "", name: placeName(report.meta.region) };
  const rows: Row[] = [country, ...Object.entries(w.areas).filter(([, a]) => a.up)
    .map(([key, a]) => ({ ...a, key, name: placeName((report.areas?.[key] || { name: key }) as Record<string, unknown>) }))];
  const change = (r: Row, k: "up" | "outages" | "relays") => (r[k] ? r[k]![0] - r[k]![1] : null);
  return (
    <Section title={title} aside={tr`On the ${w.repeaters ?? 0} repeaters followed in both weeks.`}>
      <DataTable label={title} data={rows} rowKey={(r) => r.key} className="max-h-none" columns={[
        { key: "name", name: tr("Place"), cell: (r) => (r.key ? r.name : <b>{r.name}</b>) },
        { key: "up", name: tr("Availability"), num: true, value: (r) => change(r, "up"),
          cell: (r) => (r.up ? moved(pct(r.up[0], 1, 1), tr`${fmtS(100 * change(r, "up")!, 1)} pt`, Math.abs(change(r, "up")!) < 0.01) : "—") },
        { key: "outages", name: tr("Outages"), num: true, value: (r) => change(r, "outages"), cell: (r) => (r.outages ? moved(fmt(r.outages[0], 0), fmtS(change(r, "outages"), 0), !change(r, "outages")) : "—") },
        { key: "relays", name: tr("Relays"), num: true, value: (r) => (r.relays?.[1] ? r.relays[0] / r.relays[1] : null),
          cell: (r) => (r.relays?.[1] ? moved(compact(r.relays[0]), pctS(r.relays[0] / r.relays[1] - 1), Math.abs(r.relays[0] / r.relays[1] - 1) < 0.01) : "—") },
      ]} />
    </Section>
  );
}
