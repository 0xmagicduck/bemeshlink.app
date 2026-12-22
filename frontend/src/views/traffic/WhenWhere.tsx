// When and where the mesh went quiet: the relays of every province, hour by hour (traffic.heat, incidents.py),
// each against its own usual level at that hour. A zero is only a zero when somebody was listening.
import { useEffect, useRef } from "react";
import { fmt, pct, pctRange } from "@/lib/format";
import { hourly } from "@/lib/hours";
import { locale, tr } from "@/lib/i18n";
import { placeName, type AreaHeat, type Report } from "@/lib/report";
import { useRoute } from "@/app/route";
import { Heat, type HeatCell } from "@/design/Heat";
import { Section } from "@/design/ViewPage";

export type AreaFlow = Record<string, { relays: number; expected: number | null; ratio: number | null; reason?: null | "history" | "few" | "observer"; low: boolean }>;
const LOW = 0.35;       // analysis.py: AREA_FLOW_LOW
const COMPARABLE = 5;   // usual relays in an hour below which a ratio is only noise
const LISTENING = 0.5;  // the share of the hour somebody listened, below which a zero proves nothing

/** Five steps the eye tells apart, by share of the usual level; the middle one is an ordinary hour. */
const STEPS = [[0.5, 0.04], [0.8, 0.25], [1.25, 0.5], [2, 0.75], [Infinity, 1]] as const;
const scale = () => [tr`under ${pct(0.5)} of usual`, pctRange([0.5, 0.8]), tr("as usual"), pctRange([1.25, 2]), tr("twice or more")].map((label, i) => ({ value: STEPS[i][1], label }));

export function heatCell(relays: number | null, usual: number | null, seen: number, few: boolean): HeatCell {
  if (relays === null || (!relays && seen < LISTENING)) return { value: null, label: relays === null ? tr("not collected") : tr("nobody was listening") };
  const said = tr`${fmt(relays, 0)} relays`;
  // too little traffic to compare: the count alone, with no level
  if (few || usual === null || usual < COMPARABLE) return { value: relays, plain: true, label: said };
  const ratio = relays / usual;
  return { value: relays && STEPS.find(([to]) => ratio < to)![1], low: ratio < LOW && seen >= LISTENING, label: tr`${said}, ${pct(ratio)} of usual` };
}

export function WhenWhere({ report }: { report: Report }) {
  const { navigate } = useRoute();
  const box = useRef<HTMLDivElement>(null);
  const t = report.traffic as { heat?: Record<string, AreaHeat>; areas?: AreaFlow } | undefined;
  const { whole, cutWhole } = hourly(report);
  // the repeaters nobody located are nowhere on this picture: a row of theirs would say when, not where
  const heat = Object.entries(t?.heat || {}).filter(([code]) => code);
  // on a phone the matrix is wider than the screen: it opens on the latest hours
  useEffect(() => { const el = box.current?.querySelector(".scroller > div"); if (el) el.scrollLeft = el.scrollWidth; }, []);
  if (!heat.length || !whole.length) return null;
  const at = (ts: number, long?: boolean) => new Date(ts * 1000).toLocaleString(locale(), { ...(long && { weekday: "short" }), hour: "2-digit", minute: "2-digit" });
  return (
    <Section title={tr("When and where")} aside={tr("Relays per hour, each province against its own usual level at that hour. Faint hours are quieter than usual.")}>
      <div ref={box}>
        <Heat label={tr("Relays by province and hour")} corner={tr("Province")} every={3} scale={scale()}
          cols={whole.map((ts) => ({ key: ts, label: at(ts), title: at(ts, true) }))}
          onRow={(code) => navigate("regions", { area: code })}
          rows={heat.map(([code, h]) => {
            const { ratio, reason: why } = t?.areas?.[code] || {};
            const usual = cutWhole(h.usual), seen = cutWhole(h.seen) as number[];
            return { key: code, name: placeName((report.areas?.[code] || { name: code }) as Record<string, unknown>),
              note: ratio != null ? tr`${pct(ratio)} of usual over 3 h` : why === "observer" ? tr("an observer is missing") : why === "history" ? tr("no usual level yet") : tr("too little traffic"),
              cells: cutWhole(h.relays).map((v, i) => heatCell(v, usual[i], seen[i], h.few || why === "few")) };
          })} />
      </div>
    </Section>
  );
}
