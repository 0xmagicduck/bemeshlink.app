// Traffic & airtime: is the mesh carrying what it usually does, when and where it is not, then what a
// flood costs (types, path length, fan-out, hashes).
import type { ReactNode } from "react";
import { REPORT } from "@/lib/page";
import { compact, fmt, pct } from "@/lib/format";
import { hourly } from "@/lib/hours";
import { packetType } from "@/lib/packets";
import { locale, tr } from "@/lib/i18n";
import { placeName, type Report } from "@/lib/report";
import { Section, ViewPage } from "@/design/ViewPage";
import { Note } from "@/design/States";
import { BarsH, Columns, LineChart, SegBar } from "@/design/charts";
import { Cap } from "@/views/radio/charts";
import { WhenWhere, type AreaFlow } from "./WhenWhere";

type Series = (number | null)[];
type TrafficData = {
  hours: number[];
  series: { region_relays: Series; region_airtime_s: Series; network_packets: Series };
  baseline_region_relays?: Series | null;
  baseline_kind: string;
  last3h_region_relays?: number | null; flow_ratio?: number | null; recent_hours?: number; missing_hours?: number;
  areas?: AreaFlow;
  type_mix: Record<string, number>;
  hops_hist: Record<string, number>;
  hash_size_mix: Record<string, number>;
  fanout_hist: Record<string, number>;
  median_fanout: number; median_hops: number; p90_hops: number; relayed_share: number; region_floods: number;
};

const fx = (ts: number, long?: boolean) => new Date(ts * 1000).toLocaleString(locale(),
  long ? { weekday: "short", hour: "2-digit", minute: "2-digit" } : { hour: "2-digit", minute: "2-digit" });

/** The mesh's flow in one sentence, then the province furthest under its own. */
function flowAnswer(t: TrafficData, report: Report): ReactNode {
  if (t.flow_ratio == null) return null;
  const [code, low] = Object.entries(t.areas || {}).filter(([, a]) => a.ratio !== null).sort(([, a], [, b]) => a.ratio! - b.ratio!)[0] || [];
  return <>
    <b>{tr`${pct(t.flow_ratio)} of the usual traffic`}</b>{" "}{tr`over the last ${t.recent_hours ?? 3} complete hours: ${fmt(t.last3h_region_relays, 0)} relays.`}
    {low && low.ratio! < 1 && <>{" "}{tr`Furthest under its usual level: ${placeName((report.areas?.[code] || { name: code }) as Record<string, unknown>)}, ${pct(low.ratio)}.`}</>}
  </>;
}

/** The types that weigh nothing join one bar: fourteen rows for four that matter hide the four. */
function mainTypes(mix: Record<string, number>) {
  const items = Object.entries(mix).map(([k, v]) => ({ label: packetType(k), value: v })).sort((a, b) => b.value - a.value);
  const floor = items.reduce((n, d) => n + d.value, 0) / 100, rest = items.filter((d) => d.value < floor);
  return rest.length < 2 ? items : [...items.filter((d) => d.value >= floor), { label: tr`${rest.length} other types`, value: rest.reduce((n, d) => n + d.value, 0) }];
}

export function Traffic({ report = REPORT }: { report?: Report }) {
  const t = report.traffic as TrafficData | undefined;
  if (!t) return <ViewPage title={tr("Traffic & airtime")}><p className="text-sm text-ink-2">{tr("Not in this snapshot.")}</p></ViewPage>;
  const base = t.baseline_region_relays?.some((v) => v !== null) ? t.baseline_region_relays : undefined;
  const { hours, partialLast, cut } = hourly(report);
  const hs = t.hash_size_mix;
  const grid = "grid gap-10 expert:gap-7";
  return (
    <ViewPage title={tr("Traffic & airtime")} answer={flowAnswer(t, report)}>
      {!!t.missing_hours && <Note tone="warning">{tr`${t.missing_hours} of the last hours were not collected: the comparison leaves them out.`}</Note>}
      <WhenWhere report={report} />
      <Section title={tr("Relays by regional repeaters per hour")} aside={tr("Distinct packets relayed by a regional repeater (posterior-weighted).")}>
        {base && (
          <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
            <li><i aria-hidden className="mr-1.5 inline-block size-2.5 bg-data" />{tr("This window")}</li>
            <li><i aria-hidden className="mr-1.5 inline-block w-3 border-t-2 border-dashed border-ink-2 align-middle" />{t.baseline_kind === "window-mean" ? tr("Mean of this window (dashed)") : tr("Median of the same hour on previous days (dashed)")}</li>
          </ul>
        )}
        <LineChart x={hours} partialLast={partialLast} series={[{ name: tr("Regional relays"), values: cut(t.series.region_relays), color: "var(--data)", area: true }]}
          band={base && cut(base)} bandName={t.baseline_kind === "window-mean" ? tr("Mean of this window") : tr("Same hour, previous days")} fmtX={fx} />
      </Section>
      <div className={`${grid} lg:grid-cols-2`}>
        <Section title={tr("Regional transmit airtime per hour")}>
          <Cap>{tr("Time on air of every transmission observed: relays nobody heard are missing.")}</Cap>
          <LineChart x={hours} partialLast={partialLast} series={[{ name: tr("Airtime"), values: cut(t.series.region_airtime_s), color: "var(--data)", area: true }]}
            fmtX={fx} fmtY={(v) => fmt(v, 0) + " s"} height={180} />
        </Section>
        <Section title={tr("Unique packets per hour, whole feed")}>
          <Cap>{tr("All packets in the store, for context.")}</Cap>
          <LineChart x={hours} partialLast={partialLast} series={[{ name: tr("Unique packets"), values: cut(t.series.network_packets), color: "var(--data)", area: true }]} fmtX={fx} height={180} />
        </Section>
      </div>
      {t.region_floods > 0 && <Section title={tr("What one message costs")}>
        <p className="mb-5 max-w-[80ch] text-sm">
          {tr`Median fan-out ${fmt(t.median_fanout, 0)} observed transmissions per flood; median flood path ${fmt(t.median_hops, 0)} hops (p90 ${fmt(t.p90_hops, 0)}); ${pct(t.relayed_share)} of ${compact(t.region_floods)} regional floods were relayed at least once.`}
        </p>
        <div className={`${grid} lg:grid-cols-3`}>
          <Section sub title={tr("Packet types")} aside={tr("Packets touching the region.")} className="lg:row-span-2">
            <BarsH items={mainTypes(t.type_mix)} unit={tr("Packets")} />
          </Section>
          <Section sub title={tr("Flood path length")} aside={tr("Longest observed path per regional flood.")}>
            <Columns items={Object.entries(t.hops_hist).map(([k, v]) => ({ label: k === "20" ? "20+" : k, value: v }))} xName={tr("Hops")} unit={tr("Floods")} height={170} />
          </Section>
          <Section sub title={tr("Flood fan-out")} aside={tr("Distinct transmissions observed per flood (cost of one message).")}>
            <Columns items={Object.entries(t.fanout_hist).map(([k, v]) => ({ label: k, value: v }))} xName={tr("Transmissions per flood:")} unit={tr("Floods")} height={170} />
          </Section>
          <Section sub title={tr("Path hash size in regional floods")} aside={tr("A 1-byte hash often fits several nodes; one of 2 or 3 bytes seldom does.")} className="lg:col-span-2">
            {/* one ink, paler as the hash gets longer: sizes are an order, not three kinds */}
            <SegBar parts={([["1", tr("1-byte path hashes"), 100], ["2", tr("2-byte"), 45], ["3", tr("3-byte"), 20]] as const)
              .filter(([k]) => hs[k]).map(([k, label, ink]) => ({ label, value: hs[k], color: `color-mix(in oklab, var(--data) ${ink}%, var(--page))` }))} />
          </Section>
        </div>
      </Section>}
    </ViewPage>
  );
}
