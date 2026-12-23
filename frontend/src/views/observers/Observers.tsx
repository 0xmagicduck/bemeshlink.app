// Observers: who is listening and who went silent, what each contributes, how many repeaters would lose their
// 'up' status without it (signal.loo), and the repeaters none of them has identified (report.unheard).
import { REPORT } from "@/lib/page";
import { ago, compact, fmt, fmtS, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { placeName, type Report } from "@/lib/report";
import { StatusMark } from "@/design/StatusMark";
import { Empty } from "@/design/States";
import { DataTable, type Column } from "@/design/DataTable";
import { Section, ViewPage } from "@/design/ViewPage";
import { Words } from "@/views/radio/charts";

type Observer = {
  id: string; name: string; iata?: string; firmware?: string; region?: boolean; silent?: boolean; usual_rate_h?: number | null; sources?: string[];
  observations: number; unique_packets: number; region_evidence: number; unique_region_evidence: number;
  median_snr: number | null; rx_index: number | null; rx_se: number; noise_floor?: number | null; noise_declared?: boolean; last_seen_h: number;
};
type Row = Observer & { deg: number | null; load: number | null };
type Loo = { observer: string; repeaters_degraded?: number | null };
type Unheard = { link: string; days: number; listed: number; count: number; items: { pk: string; name: string; advert_h: number; area: string | null }[] };

const dash = (v: number | null | undefined, f: (v: number) => string) => (v === null || v === undefined ? "—" : f(v));

// built when drawn: the names follow the page language
const columns = (severalSources: boolean): Column<Row>[] => [
  { key: "name", name: tr("Observer"), value: (r) => r.name.toLowerCase(), cell: (r) => (
    <>
      <b>{r.name}</b>
      <div className="text-xs text-ink-2">{[r.iata, r.region && tr("in region"), (r.firmware || "").split(/[ (]/)[0]].filter(Boolean).join(" · ")}</div>
    </>
  ) },
  { key: "last_seen_h", name: tr("Last packet"), num: true, cell: (r) => (
    <span className="inline-flex items-center gap-1.5">{r.silent && <StatusMark status="likely-down" decorative />}{ago(r.last_seen_h)}{r.silent && <span className="sr-only">{tr("silent")}</span>}</span>
  ) },
  { key: "observations", name: tr("Observations"), num: true, cell: (r) => compact(r.observations) },
  { key: "unique_packets", name: tr("Only it saw"), num: true, cell: (r) => compact(r.unique_packets), title: tr("Packets no other observer captured") },
  { key: "region_evidence", name: tr("Regional relay evidence"), num: true, cell: (r) => compact(r.region_evidence) },
  { key: "unique_region_evidence", name: tr("Unique evidence"), num: true, cell: (r) => compact(r.unique_region_evidence) },
  { key: "deg", name: tr("Repeaters relying on it"), num: true, cell: (r) => dash(r.deg, String), title: tr("Repeaters that would lose 'up' status without this observer") },
  { key: "load", name: tr("Channel busy"), num: true, cell: (r) => dash(r.load, (v) => pct(v)), title: tr("Share of the time it hears the channel occupied") },
  { key: "median_snr", name: tr("Median SNR"), num: true, cell: (r) => dash(r.median_snr, (v) => fmt(v, 1, 1) + " dB") },
  { key: "rx_index", name: tr("Receiver bias"), num: true, cell: (r) => dash(r.rx_index, (v) => `${fmtS(v, 1, 1)} ±${fmt(1.96 * r.rx_se, 1, 1)} dB`) },
  { key: "noise_floor", name: tr("Noise floor"), num: true, cell: (r) => dash(r.noise_floor, (v) => fmt(v, 0) + " dBm" + (r.noise_declared ? ` (${tr("reported")})` : "")) },
  ...(severalSources ? [{ key: "sources", name: tr("Sources"), value: (r: Row) => (r.sources || []).join(), cell: (r: Row) => (r.sources || []).map((s) => s.replace(/^\w+:/, "")).join(", ") || "—" }] : []),
];

function NeverIdentified({ U, report }: { U: Unheard; report: Report }) {
  return (
    <Section title={tr("Repeaters no observer has identified")}>
      <p className="mb-3 max-w-[80ch] text-sm text-ink-2">
        {tr`${U.count} of the ${U.listed} repeaters announced on the MeshCore map in the last ${U.days} days were never identified here. That does not make them silent: a repeater that relays with 1-byte hashes can work and still be listed. Where they gather, an observer is missing.`}{" "}
        <a className="underline" href={U.link} target="_blank" rel="noopener noreferrer">{tr("MeshCore map")}</a>
      </p>
      <DataTable label={tr("Repeaters no observer has identified")} data={U.items} rowKey={(r) => r.pk} sort="area" dir={1} virtual columns={[
        { key: "name", name: tr("Repeater"), value: (r) => r.name.toLowerCase() },
        { key: "area", name: tr("Province"), cell: (r) => (r.area ? placeName((report.areas?.[r.area] || { name: r.area }) as Record<string, unknown>) : "—") },
        { key: "advert_h", name: tr("Last advert"), num: true, cell: (r) => ago(r.advert_h) },
      ]} />
    </Section>
  );
}

export function Observers({ report = REPORT }: { report?: Report }) {
  const loo = new Map(((report.signal as { loo?: { items?: Loo[] } } | undefined)?.loo?.items || []).map((x) => [x.observer, x]));
  const load = new Map((report.bottlenecks?.channel.observers || []).map((x) => [x.id, x.load]));
  // the floor measured from its RSSI where there is one, as on the Radio page: the firmware's own can be 30 dB off
  const noise = new Map((report.radio as { receivers?: { id: string; noise_dbm: number | null; noise_basis: string | null }[] } | undefined)?.receivers?.filter((r) => r.noise_basis === "rssi").map((r) => [r.id, r.noise_dbm]));
  const all = report.observers as unknown as Observer[];
  const rows = all.map((o): Row => ({ ...o, deg: loo.get(o.id)?.repeaters_degraded ?? null, load: load.get(o.id) ?? null, noise_floor: noise.get(o.id) ?? o.noise_floor, noise_declared: noise.get(o.id) == null }));
  const heard = all.filter((o) => o.observations > 0).length, silent = rows.filter((o) => o.silent).sort((a, b) => a.last_seen_h - b.last_seen_h);
  const U = report.unheard as Unheard | undefined;
  return (
    <ViewPage title={tr("Observers")}
      answer={rows.length ? <>
        <b>{tr`${heard} of ${all.length} observers received packets in the last ${report.meta.window_h} h.`}</b>{" "}
        {silent.length === 1 ? tr`One went silent although others still receive: ${silent[0].name.trim()} (${ago(silent[0].last_seen_h)}).` : silent.length ? tr`${silent.length} went silent although others still receive: ${silent.slice(0, 3).map((o) => `${o.name.trim()} (${ago(o.last_seen_h)})`).join(", ")}${silent.length > 3 ? "…" : "."}` : tr("None went silent unexpectedly.")}
      </> : undefined}
      lede={tr("What each observer contributes and how much the analysis leans on it. \"Repeaters relying on it\" = repeaters that would lose their 'up' status if it disappeared (top contributors only).")}>
      {rows.length
        ? <div><Words ids={["snr", "observer"]} /><DataTable label={tr("Observers")} columns={columns(new Set(all.flatMap((o) => o.sources || [])).size > 1)} data={rows} rowKey={(r) => r.id} sort="region_evidence" /></div>
        : <Empty title={tr("Not in this snapshot.")} />}
      {!!U?.count && <NeverIdentified U={U} report={report} />}
    </ViewPage>
  );
}
