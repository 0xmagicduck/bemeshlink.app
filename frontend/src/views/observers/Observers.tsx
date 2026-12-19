// Observers (web/js/67-observers.js): what each observer contributes, and how many repeaters would
// lose their 'up' status without it (signal.loo, the leave-one-out run on the top contributors).
import { REPORT } from "@/lib/page";
import { ago, compact, fmt, fmtS } from "@/lib/format";
import { tr } from "@/lib/i18n";
import type { Report } from "@/lib/report";
import { DataTable, type Column } from "@/design/DataTable";
import { ViewPage } from "@/design/ViewPage";

type Observer = {
  id: string; name: string; iata?: string; firmware?: string; region?: boolean;
  observations: number; unique_packets: number; region_evidence: number; unique_region_evidence: number;
  median_snr: number | null; rx_index: number | null; rx_se: number; noise_floor?: number | null; last_seen_h: number;
};
type Row = Observer & { deg: number | null };
type Loo = { observer: string; repeaters_degraded?: number | null };

const dash = (v: number | null | undefined, f: (v: number) => string) => (v === null || v === undefined ? "—" : f(v));

// built when drawn: the names follow the page language
const columns = (): Column<Row>[] => [
  { key: "name", name: tr("Observer"), value: (r) => r.name.toLowerCase(), cell: (r) => (
    <>
      <b>{r.name}</b>
      {r.region && <span className="ml-1.5 inline-block whitespace-nowrap rounded border border-grid px-1 text-xs text-ink-2">{tr("in region")}</span>}
      <div className="text-xs text-ink-2 [font-family:var(--mono)]">{`${r.iata || ""} · ${(r.firmware || "").slice(0, 32)}`}</div>
    </>
  ) },
  { key: "observations", name: tr("Observations"), num: true, cell: (r) => compact(r.observations) },
  { key: "unique_packets", name: tr("Only it saw"), num: true, cell: (r) => compact(r.unique_packets), title: tr("Packets no other observer captured") },
  { key: "region_evidence", name: tr("Regional relay evidence"), num: true, cell: (r) => compact(r.region_evidence) },
  { key: "unique_region_evidence", name: tr("Unique evidence"), num: true, cell: (r) => compact(r.unique_region_evidence) },
  { key: "deg", name: tr("Repeaters relying on it"), num: true, cell: (r) => dash(r.deg, String), title: tr("Repeaters that would lose 'up' status without this observer") },
  { key: "median_snr", name: tr("Median SNR"), num: true, cell: (r) => dash(r.median_snr, (v) => fmt(v, 1) + " dB") },
  { key: "rx_index", name: tr("Receiver bias"), num: true, cell: (r) => dash(r.rx_index, (v) => `${fmtS(v, 1)} ±${fmt(1.96 * r.rx_se, 1)} dB`) },
  { key: "noise_floor", name: tr("Noise floor"), num: true, cell: (r) => dash(r.noise_floor, (v) => fmt(v, 0) + " dBm") },
  { key: "last_seen_h", name: tr("Last packet"), num: true, cell: (r) => ago(r.last_seen_h) },
];

export function Observers({ report = REPORT }: { report?: Report }) {
  const loo = new Map(((report.signal as { loo?: { items?: Loo[] } } | undefined)?.loo?.items || []).map((x) => [x.observer, x]));
  const rows = (report.observers as unknown as Observer[]).map((o): Row => ({ ...o, deg: loo.get(o.id)?.repeaters_degraded ?? null }));
  return (
    <ViewPage title={tr("Observers")}
      lede={tr("What each observer contributes and how much the analysis leans on it. \"Repeaters relying on it\" = repeaters that would lose their 'up' status if it disappeared (top contributors only).")}>
      {rows.length
        ? <DataTable label={tr("Observers")} columns={columns()} data={rows} rowKey={(r) => r.id} sort="region_evidence" />
        : <p className="text-sm text-ink-2">{tr("Not in this snapshot.")}</p>}
    </ViewPage>
  );
}
