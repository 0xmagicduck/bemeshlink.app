// When and where the mesh went quiet: the relays of every province, hour by hour (traffic.heat, incidents.py),
// each against its own usual level at that hour. A zero is only a zero when somebody was listening.
import { useEffect, useRef } from "react";
import { fmt, pct, pctRange } from "@/lib/format";
import { hourly } from "@/lib/hours";
import { locale, tr } from "@/lib/i18n";
import { placeName, type AreaHeat, type Report } from "@/lib/report";
import { areaName } from "@/lib/relays";
import { useRoute } from "@/app/route";
import { Heat, type HeatCell } from "@/design/Heat";
import { Section } from "@/design/ViewPage";

export type AreaFlow = Record<string, { relays: number; expected: number | null; ratio: number | null; reason?: null | "history" | "few" | "observer"; low: boolean }>;
const COMPARABLE = 5;   // usual relays in an hour below which a ratio is only noise
const LISTENING = 0.5;  // the share of the hour somebody listened, below which a zero proves nothing

/** Five steps by share of the usual level; an ordinary hour is the page itself. */
const STEPS = [[0.5, -2], [0.8, -1], [1.25, 0], [2, 1], [Infinity, 2]] as const;
const scale = () => [tr`under ${pct(0.5)} of usual`, pctRange([0.5, 0.8]), tr("as usual"), pctRange([1.25, 2]), tr("twice or more")].map((label, i) => ({ step: STEPS[i][1], label }));

export function heatCell(relays: number | null, usual: number | null, seen: number, few: boolean): HeatCell {
  if (relays === null || (!relays && seen < LISTENING)) return { value: null, label: relays === null ? tr("not collected") : tr("nobody was listening") };
  const said = tr`${fmt(relays, 0)} relays`;
  // too little traffic to compare: the count alone, with no level
  if (few || usual === null || usual < COMPARABLE) return { value: relays, plain: true, label: said };
  const ratio = relays / usual, step = STEPS.find(([to]) => ratio < to)![1];
  // half an hour heard proves no shortfall
  return { value: relays, step: seen < LISTENING ? Math.max(0, step) : step, label: tr`${said}, ${pct(ratio)} of usual` };
}

export function WhenWhere({ report }: { report: Report }) {
  const { navigate } = useRoute();
  const box = useRef<HTMLDivElement>(null);
  const t = report.traffic as { heat?: Record<string, AreaHeat>; areas?: AreaFlow } | undefined;
  const { whole, cutWhole } = hourly(report);
  // today's worst shortfall first: the row to read is the first one
  const judged = (h: AreaHeat) => { const u = cutWhole(h.usual), seen = cutWhole(h.seen); return h.few ? [] : cutWhole(h.relays).map((v, i) => ({ v, u: u[i] ?? 0, i, ok: v !== null && (u[i] ?? 0) >= COMPARABLE && seen[i]! >= LISTENING })).filter((c) => c.ok); };
  const share = (h: AreaHeat) => { const day = judged(h).slice(-24), usual = day.reduce((s, c) => s + c.u, 0); return usual ? day.reduce((s, c) => s + c.v!, 0) / usual : Infinity; };
  // the repeaters nobody located are nowhere on this picture: a row of theirs would say when, not where
  const heat = Object.entries(t?.heat || {}).filter(([code]) => code).sort(([, a], [, b]) => share(a) - share(b));
  const worst = heat.flatMap(([code, h]) => judged(h).filter((c) => c.u >= 30).map((c) => ({ ...c, code, r: c.v! / c.u }))).sort((a, b) => a.r - b.r)[0];
  // on a phone the matrix is wider than the screen: it opens on the latest hours
  useEffect(() => { const el = box.current?.querySelector(".scroller > div"); if (el) el.scrollLeft = el.scrollWidth; }, []);
  if (!heat.length || !whole.length) return null;
  const at = (ts: number, long?: boolean) => new Date(ts * 1000).toLocaleString(locale(), { ...(long && { weekday: "short" }), hour: "2-digit", minute: "2-digit" });
  return (
    <Section title={tr("When and where")} aside={tr("Relays per hour, each province against its own usual level at that hour.")}>
      {worst && worst.r < 0.8 && <p className="mb-3 max-w-[62ch] text-base font-semibold text-pretty">{tr`The worst hour: ${areaName(worst.code, report.areas)}, ${at(whole[worst.i], true)}, ${fmt(worst.v, 0)} relays where ${fmt(worst.u, 0)} are usual.`}</p>}
      <div ref={box}>
        <Heat label={tr("Relays by province and hour")} corner={tr("Province")} every={3} scale={scale()}
          cols={whole.map((ts) => ({ key: ts, label: at(ts), title: at(ts, true) }))}
          onRow={(code) => navigate("regions", { area: code })}
          rows={heat.map(([code, h]) => {
            const { ratio, reason: why } = t?.areas?.[code] || {};
            const usual = cutWhole(h.usual), seen = cutWhole(h.seen) as number[];
            const cells = cutWhole(h.relays).map((v, i) => heatCell(v, usual[i], seen[i], h.few || why === "few"));
            return { key: code, name: placeName((report.areas?.[code] || { name: code }) as Record<string, unknown>),
              cells,
              note: cells.every((c) => c.value === null) ? tr("Not observed") : ratio != null ? tr`${pct(ratio)} of usual over 3 h` : why === "observer" ? tr("an observer is missing") : why === "history" ? tr("no usual level yet") : tr("too little traffic") };
          })} />
      </div>
    </Section>
  );
}
