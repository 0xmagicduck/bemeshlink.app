// Traffic & airtime (web/js/66-traffic.js): regional relays per hour against the same hours of the
// previous days, airtime, the whole feed, and what a flood costs (types, path length, fan-out, hashes).
import { REPORT } from "@/lib/page";
import { compact, fmt, pct } from "@/lib/format";
import { hourly } from "@/lib/hours";
import { packetType } from "@/lib/packets";
import { locale, tr } from "@/lib/i18n";
import type { Report } from "@/lib/report";
import { Section, ViewPage } from "@/design/ViewPage";
import { BarsH, Columns, LineChart, SegBar } from "@/design/charts";

type Series = (number | null)[];
type TrafficData = {
  hours: number[];
  series: { region_relays: Series; region_airtime_s: Series; network_packets: Series };
  baseline_region_relays?: Series | null;
  baseline_kind: string;
  type_mix: Record<string, number>;
  hops_hist: Record<string, number>;
  hash_size_mix: Record<string, number>;
  fanout_hist: Record<string, number>;
  median_fanout: number; median_hops: number; p90_hops: number; relayed_share: number; region_floods: number;
};

const fx = (ts: number, long?: boolean) => new Date(ts * 1000).toLocaleString(locale(),
  long ? { weekday: "short", hour: "2-digit", minute: "2-digit" } : { hour: "2-digit", minute: "2-digit" });

// analysis.py names what the dashed line stands on
const BASELINE = (): Record<string, string> => ({ "same-hours-previous-days": tr("the same hours of the previous days"), "window-mean": tr("the mean of this window") });

export function Traffic({ report = REPORT }: { report?: Report }) {
  const t = report.traffic as TrafficData | undefined;
  if (!t) return <ViewPage title={tr("Traffic & airtime")}><p className="text-sm text-ink-2">{tr("Not in this snapshot.")}</p></ViewPage>;
  const base = t.baseline_region_relays?.some((v) => v !== null) ? t.baseline_region_relays : undefined;
  const { hours, partialLast, cut } = hourly(report);
  const hs = t.hash_size_mix;
  const grid = "grid gap-10 expert:gap-7";
  return (
    <ViewPage title={tr("Traffic & airtime")}>
      <Section title={tr("Relays by regional repeaters per hour")} aside={tr("Distinct packets relayed by a regional repeater (posterior-weighted).")}>
        {base && (
          <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
            <li><i aria-hidden className="mr-1.5 inline-block size-2.5 bg-data" />{tr("This window")}</li>
            <li><i aria-hidden className="mr-1.5 inline-block w-3 border-t-2 border-dashed border-ink-2 align-middle" />{tr("Median of the same hour on previous days (dashed)")}</li>
          </ul>
        )}
        <LineChart x={hours} partialLast={partialLast} series={[{ name: tr("Regional relays"), values: cut(t.series.region_relays), color: "var(--data)", area: true }]}
          band={base && cut(base)} bandName={tr("Same hour, previous days")} fmtX={fx} />
      </Section>
      <div className={`${grid} lg:grid-cols-2`}>
        <Section title={tr("Regional transmit airtime per hour")} aside={tr("LoRa time-on-air of every observed regional transmission (SF/BW/CR of the selected profile). Lower bound: unseen relays are missing.")}>
          <LineChart x={hours} partialLast={partialLast} series={[{ name: tr("Airtime"), values: cut(t.series.region_airtime_s), color: "var(--data)", area: true }]}
            fmtX={fx} fmtY={(v) => fmt(v, 0) + " s"} height={180} />
        </Section>
        <Section title={tr("Unique packets per hour, whole feed")} aside={tr("All packets in the store, for context.")}>
          <LineChart x={hours} partialLast={partialLast} series={[{ name: tr("Unique packets"), values: cut(t.series.network_packets), color: "var(--data)", area: true }]} fmtX={fx} height={180} />
        </Section>
      </div>
      <div className={`${grid} lg:grid-cols-3`}>
        <Section title={tr("Packet types")} aside={tr("Packets touching the region.")}>
          <BarsH items={Object.entries(t.type_mix).map(([k, v]) => ({ label: packetType(k), value: v }))} unit={tr("Packets")} />
        </Section>
        <Section title={tr("Flood path length")} aside={tr("Longest observed path per regional flood.")}>
          <Columns items={Object.entries(t.hops_hist).map(([k, v]) => ({ label: k === "20" ? "20+" : k, value: v }))} xName={tr("Hops")} unit={tr("Floods")} />
        </Section>
        <Section title={tr("Flood fan-out")} aside={tr("Distinct transmissions observed per flood (cost of one message).")}>
          <Columns items={Object.entries(t.fanout_hist).map(([k, v]) => ({ label: k, value: v }))} xName={tr("Transmissions per flood:")} unit={tr("Floods")} />
        </Section>
      </div>
      <Section title={tr("Path hash size in regional floods")} aside={tr("1-byte hashes are ambiguous (about 7 candidate nodes per hop in this mesh).")}>
        <SegBar parts={([["1", tr("1-byte path hashes"), "var(--s2)"], ["2", tr("2-byte"), "var(--s1)"], ["3", tr("3-byte"), "var(--s3)"]] as const)
          .filter(([k]) => hs[k]).map(([k, label, color]) => ({ label, value: hs[k], color }))} />
        <p className="mt-3 max-w-[80ch] text-sm text-ink-2">
          {tr`Median fan-out ${fmt(t.median_fanout, 0)} observed transmissions per flood; median flood path ${fmt(t.median_hops, 0)} hops (p90 ${fmt(t.p90_hops, 0)}); ${pct(t.relayed_share)} of ${compact(t.region_floods)} regional floods were relayed at least once. Baseline: ${BASELINE()[t.baseline_kind] ?? t.baseline_kind}.`}
        </p>
      </Section>
    </ViewPage>
  );
}
