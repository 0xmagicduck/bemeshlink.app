// Model validation (web/js/68-assurance.js): the public evidence. Prospective scores of the frozen
// coverage map against later wardriving probes (never an in-sample fit), delivery and redundancy,
// measured link margins and the flood airtime accounting. Lists are the report's first 200 rows.
import type { ReactNode } from "react";
import { REPORT } from "@/lib/page";
import { fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { nameOf, type Report } from "@/lib/report";
import { DataTable, type Column } from "@/design/DataTable";
import { Section, ViewPage } from "@/design/ViewPage";
import { TipRow, useTip } from "@/design/Tip";
import { Chart, frame, useWidth } from "@/design/charts/frame";
import { lin } from "@/design/charts/scale";

type Bin = { bin: [number, number]; n: number; n_effective: number; predicted: number; observed: number; ci95: [number, number] };
type Score = { n: number; n_effective: number; brier: number | null; log_loss: number | null; auc: number | null; ece: number | null; reliability: Bin[] };
type ValidationData = {
  ok: boolean; reason?: string | null; overall: Score; by_device: Record<"street" | "window" | "roof", Score>;
  by_distance: (Score & { km: [number, number | null] })[]; campaigns: (Score & { day: string })[];
};
type Link = { tx: string; rx: string };
type Delivery = { links?: (Link & { attempts: number; pdr: number; ci95: number[] })[]; emitters?: { tx: string; pdr: number; receivers: number; redundancy_receivers: number }[] };
type Margins = { threshold_db?: number; links?: (Link & { median_db: number; p10_db: number; n: number })[] };
type Airtime = { floods?: number; total_s?: number; mean_flood_s?: number; relay_share?: number | null; subband?: string; repeaters?: { pk: string; subband: string; duty_1h: number; duty_window: number }[] };

const SHOWN = 200;   // render.py: dashboard_view caps these lists at 200 rows
const cap = "text-xs text-ink-2";
const Missing = () => <p className="text-sm text-ink-2">{tr("Not in this snapshot.")}</p>;
const interval = (ci: number[]) => ci.map((x) => pct(x, 1)).join("–");
const link = (l: Link) => `${nameOf(l.tx)} → ${nameOf(l.rx)}`;

function scoreTable(label: string, rows: [string, Score][]) {
  const columns: Column<[string, Score]>[] = [
    { key: "label", name: tr("Campaign / posture"), cell: ([l]) => l, value: ([l]) => l },
    { key: "n", name: tr("Pings"), num: true, cell: ([, m]) => String(m.n), value: ([, m]) => m.n },
    { key: "eff", name: tr("Effective pings"), num: true, cell: ([, m]) => fmt(m.n_effective, 1), value: ([, m]) => m.n_effective },
    ...(["brier", "log_loss", "auc", "ece"] as const).map((k, i): Column<[string, Score]> => ({
      key: k, name: ["Brier", "Log-loss", "AUC", "ECE"][i], num: true,
      cell: ([, m]) => (m[k] == null ? "—" : fmt(m[k], 3)), value: ([, m]) => m[k],
    })),
  ];
  return <DataTable label={label} columns={columns} data={rows} rowKey={([l]) => l} />;
}

/** Predicted against observed reception per probability bin, with its 95% interval. */
function ReliabilityChart({ bins }: { bins: Bin[] }) {
  const [box, W] = useWidth();
  const [tip, bind] = useTip();
  const { H, m, iw, ih } = frame(W, 280, { l: 44, r: 16, t: 12, b: 30 });
  const X = lin(0, 1, m.l, m.l + iw), Y = lin(0, 1, m.t + ih, m.t);
  return (
    <Chart box={box} W={W} H={H} label={tr("Predicted against observed reception")} after={tip}>
      {[0, 0.25, 0.5, 0.75, 1].map((t) => (
        <g key={t}>
          <line x1={X(0)} x2={X(1)} y1={Y(t)} y2={Y(t)} stroke="var(--grid)" />
          <text x={m.l - 6} y={Y(t) + 4} textAnchor="end">{pct(t)}</text>
          <text x={X(t)} y={H - 10} textAnchor="middle">{pct(t)}</text>
        </g>
      ))}
      <line x1={X(0)} x2={X(1)} y1={Y(0)} y2={Y(1)} stroke="var(--ink-2)" strokeDasharray="4 3" />
      {bins.map((b, i) => (
        <g key={i}>
          <line x1={X(b.predicted)} x2={X(b.predicted)} y1={Y(b.ci95[0])} y2={Y(b.ci95[1])} stroke="var(--s1)" />
          <circle cx={X(b.predicted)} cy={Y(b.observed)} r={5} fill="var(--s1)" {...bind(() => (
            <>
              <TipRow k={tr("Predicted")} v={pct(b.predicted, 1)} /><TipRow k={tr("Observed")} v={pct(b.observed, 1)} />
              <TipRow k={tr("Pings")} v={b.n} /><TipRow k={tr("Effective pings")} v={fmt(b.n_effective, 1)} />
            </>
          ))} />
        </g>
      ))}
      <text x={X(0) + 5} y={Y(1) + 12}>{tr("Observed")}</text>
      <text x={X(1)} y={Y(0) - 7} textAnchor="end">{tr("Predicted")}</text>
    </Chart>
  );
}

function Coverage({ v }: { v?: ValidationData }) {
  if (!v) return <p className="text-sm text-ink-2">{tr("Validation unavailable in this snapshot.")}</p>;
  const bins = v.overall.reliability;
  const binColumns: Column<Bin>[] = [
    { key: "bin", name: tr("Predicted"), cell: (b) => `${pct(b.bin[0])}–${pct(b.bin[1])}`, value: (b) => b.bin[0] },
    { key: "observed", name: tr("Observed"), num: true, cell: (b) => pct(b.observed) },
    { key: "n", name: tr("Pings"), num: true },
    { key: "n_effective", name: tr("Effective pings"), num: true, cell: (b) => fmt(b.n_effective, 1) },
    { key: "ci95", name: tr("95% interval"), num: true, cell: (b) => interval(b.ci95), value: (b) => b.ci95[0] },
  ];
  return (
    <div className="grid gap-4">
      <p className={cap}>{tr("Only probes sent after the frozen coverage map was computed are scored. Campaigns are UTC days; empty postures have no measured validation.")}</p>
      {!v.ok && <p className="text-sm">{v.reason === "no-frozen-grid" ? tr("No coverage map is available to freeze yet.") : tr("Waiting for future wardriving probes. No accuracy claim is available yet.")}</p>}
      {scoreTable(tr("Prospective scores"), [[tr("All prospective probes"), v.overall], [tr("Street"), v.by_device.street], [tr("Window"), v.by_device.window],
        [tr("Roof"), v.by_device.roof], ...v.campaigns.map((c): [string, Score] => [c.day, c])])}
      <h3 className="type-title text-base">{tr("Reliability and sample sizes")}</h3>
      {bins.length > 0 && <>
        <ReliabilityChart bins={bins} />
        <DataTable label={tr("Reliability and sample sizes")} columns={binColumns} data={bins} rowKey={(b) => String(b.bin[0])} />
      </>}
      <h3 className="type-title text-base">{tr("Distance to nearest main-mesh repeater")}</h3>
      {scoreTable(tr("Distance to nearest main-mesh repeater"), v.by_distance.map((m): [string, Score] => [m.km[1] == null ? `${m.km[0]}+ km` : `${m.km[0]}–${m.km[1]} km`, m]))}
      <p className={cap}>{tr("Grid probabilities are spatially quantized. Counts are deduplicated by contributor, 100 m square and UTC day. Confidence intervals are descriptive; nearby probes can remain correlated.")}</p>
    </div>
  );
}

const More = ({ summary, children }: { summary: string; children: ReactNode }) => (
  <details className="mt-3"><summary className="w-max cursor-pointer text-sm text-ink-2">{summary}</summary><div className="mt-2">{children}</div></details>
);

function DeliveryPart({ dl }: { dl?: Delivery }) {
  if (!dl) return <Missing />;
  type L = NonNullable<Delivery["links"]>[number];
  type E = NonNullable<Delivery["emitters"]>[number];
  const links: Column<L>[] = [
    { key: "link", name: tr("Link"), cell: link, value: link },
    { key: "attempts", name: tr("Attempts"), num: true },
    { key: "pdr", name: "PDR", num: true, cell: (l) => pct(l.pdr) },
    { key: "ci95", name: tr("95% interval"), num: true, cell: (l) => interval(l.ci95), value: (l) => l.ci95[0] },
  ];
  const emitters: Column<E>[] = [
    { key: "tx", name: tr("Repeater"), cell: (e) => nameOf(e.tx), value: (e) => nameOf(e.tx) },
    { key: "pdr", name: "PDR", num: true, cell: (e) => pct(e.pdr, 1) },
    { key: "receivers", name: tr("Receivers"), num: true, cell: (e) => `${e.redundancy_receivers} / ${e.receivers}` },
  ];
  return (
    <>
      <p className={`${cap} mb-2`}>{tr("PDR is conditional on another observer witnessing the transmission and on receiver activity. Transmissions missed by every observer are unknown. Receiver redundancy does not imply independent paths.")}</p>
      <DataTable label={tr("Delivery and redundancy")} columns={links} data={(dl.links || []).slice(0, SHOWN)} rowKey={(l) => l.tx + l.rx} />
      <p className={`${cap} mt-2`}>{tr("Up to 200 links shown, the most packets missing for their distance first. The API has every link that delivered a packet or was expected to.")}</p>
      <More summary={tr("Emitter delivery and receiver redundancy")}>
        <DataTable label={tr("Emitter delivery and receiver redundancy")} columns={emitters} data={(dl.emitters || []).slice(0, SHOWN)} rowKey={(e) => e.tx} />
      </More>
    </>
  );
}

function MarginPart({ margins }: { margins?: Margins }) {
  if (!margins) return <Missing />;
  type L = NonNullable<Margins["links"]>[number];
  const columns: Column<L>[] = [
    { key: "link", name: tr("Link"), cell: link, value: link },
    { key: "median_db", name: tr("Median margin"), num: true, cell: (l) => fmt(l.median_db, 1) + " dB" },
    { key: "p10_db", name: tr("Lower decile"), num: true, cell: (l) => fmt(l.p10_db, 1) + " dB" },
    { key: "n", name: tr("Receptions"), num: true },
  ];
  return (
    <>
      <p className="mb-2 text-sm">{tr("Received SNR minus the configured spreading-factor threshold; successfully received packets only.")} {fmt(margins.threshold_db, 1)} dB</p>
      <DataTable label={tr("Measured link margins")} columns={columns} data={(margins.links || []).slice(0, SHOWN)} rowKey={(l) => l.tx + l.rx} />
    </>
  );
}

function AirtimePart({ air }: { air?: Airtime }) {
  if (!air) return <Missing />;
  type R = NonNullable<Airtime["repeaters"]>[number];
  const columns: Column<R>[] = [
    { key: "pk", name: tr("Repeater"), cell: (n) => nameOf(n.pk), value: (n) => nameOf(n.pk) },
    { key: "subband", name: tr("Sub-band") },
    { key: "duty_1h", name: tr("Last hour"), num: true, cell: (n) => pct(n.duty_1h, 2) },
    { key: "duty_window", name: tr("Analysis window"), num: true, cell: (n) => pct(n.duty_window, 2) },
  ];
  return (
    <>
      <p className="mb-2 text-sm">{tr("Observed lower bound, including relays. Unseen transmissions are missing.")}</p>
      <div className="max-w-md text-sm">
        <TipRow k={tr("Floods")} v={air.floods || 0} />
        <TipRow k={tr("Total airtime")} v={fmt(air.total_s, 1) + " s"} />
        <TipRow k={tr("Mean airtime per flood")} v={fmt(air.mean_flood_s, 3) + " s"} />
        <TipRow k={tr("Relay overhead share")} v={air.relay_share == null ? "—" : pct(air.relay_share)} />
        <TipRow k={tr("Sub-band")} v={air.subband || "—"} />
      </div>
      <p className={`${cap} mt-2`}>{tr("Per-repeater duty and packet-type costs are available in the airtime_accounting API section. Relay overhead is separate from application traffic.")}</p>
      <More summary={tr("Duty cycle by repeater")}>
        <DataTable label={tr("Duty cycle by repeater")} columns={columns} data={(air.repeaters || []).slice(0, SHOWN)} rowKey={(n) => n.pk} />
      </More>
    </>
  );
}

export function Validation({ report = REPORT }: { report?: Report }) {
  return (
    <ViewPage title={tr("Model validation")}
      lede={<a className="font-semibold text-ink underline decoration-ink/30 underline-offset-2 hover:decoration-ink"
        href="https://huggingface.co/spaces/evil2root/bemeshlink-validation" target="_blank" rel="noopener">{tr("Compare model versions on Hugging Face")}</a>}>
      <Section title={tr("Public coverage validation")}><Coverage v={report.validation as ValidationData | undefined} /></Section>
      <Section title={tr("Delivery and redundancy")}><DeliveryPart dl={report.delivery as Delivery | undefined} /></Section>
      <Section title={tr("Measured link margins")}><MarginPart margins={report.link_margins as Margins | undefined} /></Section>
      <Section title={tr("Flood airtime accounting")}><AirtimePart air={report.airtime_accounting as Airtime | undefined} /></Section>
    </ViewPage>
  );
}
