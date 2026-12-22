// When and where the mesh went quiet: the relays of every province, hour by hour (traffic.heat, incidents.py),
// each against its own usual level at that hour. A zero is only a zero when somebody was listening.
import { useEffect, useRef } from "react";
import { fmt, pct } from "@/lib/format";
import { hourly } from "@/lib/hours";
import { locale, tr } from "@/lib/i18n";
import { placeName, type AreaHeat, type Report } from "@/lib/report";
import { useRoute } from "@/app/route";
import { Heat, type HeatCell } from "@/design/Heat";
import { Section } from "@/design/ViewPage";

export type AreaFlow = Record<string, { relays: number; expected: number | null; ratio: number | null; low: boolean }>;
const LOW = 0.35;       // analysis.py: AREA_FLOW_LOW
const COMPARABLE = 5;   // usual relays in an hour below which a ratio is only noise
const LISTENING = 0.5;  // the share of the hour somebody listened, below which a zero proves nothing

export function heatCell(relays: number | null, usual: number | null, seen: number, few: boolean): HeatCell {
  if (relays === null || (!relays && seen < LISTENING)) return { value: null, label: relays === null ? tr("not collected") : tr("nobody was listening") };
  const said = tr`${fmt(relays, 0)} relays`;
  // too little traffic to compare: the count alone, in one pale ink
  if (few || usual === null || usual < COMPARABLE) return { value: relays && 0.12, label: said };
  const ratio = relays / usual;
  return { value: relays && Math.max(0.01, Math.min(1, ratio / 2)), low: ratio < LOW && seen >= LISTENING, label: tr`${said}, ${pct(ratio)} of usual` };
}

export function WhenWhere({ report }: { report: Report }) {
  const { navigate } = useRoute();
  const box = useRef<HTMLDivElement>(null);
  const t = report.traffic as { heat?: Record<string, AreaHeat>; areas?: AreaFlow } | undefined;
  const { whole, cutWhole } = hourly(report);
  const heat = Object.entries(t?.heat || {}).sort(([a], [b]) => Number(!a) - Number(!b));
  // on a phone the matrix is wider than the screen: it opens on the latest hours
  useEffect(() => { const el = box.current?.querySelector(".scroller > div"); if (el) el.scrollLeft = el.scrollWidth; }, []);
  if (!heat.length || !whole.length) return null;
  const at = (ts: number, long?: boolean) => new Date(ts * 1000).toLocaleString(locale(), { ...(long && { weekday: "short" }), hour: "2-digit", minute: "2-digit" });
  return (
    <Section title={tr("When and where")} aside={tr("Relays per hour, each province against its own usual level at that hour: faint is under it, strong above.")}>
      <div ref={box}>
        <Heat label={tr("Relays by province and hour")} corner={tr("Province")} every={3}
          cols={whole.map((ts) => ({ key: ts, label: at(ts), title: at(ts, true) }))}
          onRow={(code) => code ? navigate("regions", { area: code }) : navigate("repeaters")}
          rows={heat.map(([code, h]) => {
            const ratio = t?.areas?.[code]?.ratio;
            const usual = cutWhole(h.usual), seen = cutWhole(h.seen) as number[];
            return { key: code, name: code ? placeName((report.areas?.[code] || { name: code }) as Record<string, unknown>) : tr("No province"),
              note: ratio != null ? tr`${pct(ratio)} of usual over 3 h` : tr("too little traffic"),
              cells: cutWhole(h.relays).map((v, i) => heatCell(v, usual[i], seen[i], h.few)) };
          })} />
      </div>
    </Section>
  );
}
