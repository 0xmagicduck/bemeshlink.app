// The observer-corrected signal (was web/js/63-signal.js): the earlier fixed-effects model on decoded
// links only, kept beside the radio model to compare what an analyzer shows with what a repeater is worth.
// #signal lands here.
import type { ReactNode } from "react";
import { compact, fmt, fmtS, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import type { Report } from "@/lib/report";
import { useRoute } from "@/app/route";
import { Kpis, Section } from "@/design/ViewPage";
import { DotCI, Dumbbell, Grouped, Scatter } from "@/design/charts";
import { ChartEmpty } from "@/design/charts/frame";
import { TipRow } from "@/design/Tip";
import { Cap, Legend } from "./charts";

type Model = { ok: boolean; mu: number; beta: number; xbar: number; sigma: number; r2: number; n_links: number };
type SignalData = { model: Model; links_by_kind: Record<string, number>; samples_by_kind?: Record<string, number>;
  scatter: [number, number, number, number | boolean][]; loo: { items?: LooItem[] } };
type LooItem = { name?: string; observer: string; naive_snr_delta: number | null; rf_delta_db: number | null; repeaters_degraded: number; liveness_delta: number };
type N = { pk: string; name?: string; region?: boolean; naive_snr: number | null; radio_margin_db: number | null; naive_n: number;
  observer_bias: number | null; tx_index: number | null; tx_se: number | null; tx_links: number };
type Obs = { name?: string; region?: boolean; rx_index: number | null; rx_se: number | null; median_snr: number | null; observations: number };

const notEnough = <ChartEmpty text={tr("Not enough data.")} />;

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return <div className="min-w-0"><h3 className="mb-1 text-sm font-semibold">{title}</h3>{children}</div>;
}

export function Signal({ report }: { report: Report }) {
  const { openNode } = useRoute();
  const S = report.signal as SignalData | undefined;
  const intro = <Cap>{tr("The earlier signal model (fixed effects on decoded links only), kept to compare what an analyzer shows with what a repeater is worth.")}</Cap>;
  if (!S?.model) return <Section id="signal" title={tr("Observer-corrected signal")}>{intro}{notEnough}</Section>;
  const m = S.model, sk = S.samples_by_kind || {};
  const reg = report.nodes.filter((n) => n.region) as unknown as N[];
  const radio = report.meta.radio as { snr_floor: number; sf: number };
  const fl = radio.snr_floor;
  const db = reg.filter((n) => n.naive_snr !== null && n.radio_margin_db !== null && n.naive_n >= 3)
    .map((n) => ({ pk: n.pk, label: n.name || "", a: n.naive_snr! - fl, b: n.radio_margin_db!,
      tip: <><TipRow k={tr("Observer bias")} v={fmtS(n.observer_bias, 1) + " dB"} /><TipRow k={tr("Samples")} v={n.naive_n} /></> }))
    .sort((x, y) => y.b - x.b);
  const obs = (report.observers as unknown as Obs[]).filter((o) => o.rx_index !== null).sort((a, b) => b.rx_index! - a.rx_index!).slice(0, 30)
    .map((o) => ({ label: (o.name || "") + (o.region ? " ●" : ""), v: o.rx_index!, se: o.rx_se,
      tip: <><TipRow k={tr("Median SNR it reports")} v={fmt(o.median_snr, 1) + " dB"} /><TipRow k={tr("Observations")} v={compact(o.observations)} /></> }));
  const tx = reg.filter((n) => n.tx_index !== null && n.tx_links >= 1).sort((a, b) => b.tx_index! - a.tx_index!)
    .map((n) => ({ pk: n.pk, label: n.name || "", v: n.tx_index!, se: n.tx_se, tip: <TipRow k={tr("Links")} v={n.tx_links} /> }));
  const loo = (S.loo?.items || []).filter((x) => x.naive_snr_delta !== null || x.rf_delta_db !== null);
  return (
    <Section id="signal" title={tr("Observer-corrected signal")}>
      {intro}
      <Kpis items={[
        { label: tr("Links in the model"), value: fmt(m.n_links, 0), note: tr`${fmt(S.links_by_kind.obs || 0, 0)} observer · ${fmt(S.links_by_kind.discover || 0, 0)} discovery · ${fmt(S.links_by_kind.trace || 0, 0)} trace` },
        { label: tr("Repeater-measured samples"), value: fmt((sk.discover || 0) + (sk.trace || 0), 0), note: tr("SNR written by repeaters into DISCOVER_RESP / TRACE packets") },
        { label: tr("Explained variance"), value: m.ok ? pct(m.r2) : "—", note: tr`residual σ ${fmt(m.sigma, 1)} dB` },
        { label: tr("Distance slope"), value: m.ok ? fmt(m.beta, 1) + tr(" dB/decade") : "—", note: tr("flattened by survivorship: links below the floor are never decoded") },
      ]} />
      <div className="mt-6 grid gap-x-10 gap-y-8 lg:grid-cols-2">
        <Panel title={tr("What the observers show vs what the repeater is worth")}>
          <Cap>{tr("Purple: median margin over the demod floor at the observers that heard it, which is what an analyzer displays. Green: the debiased margin for an average receiver 5 km away. A long bar means the displayed signal was mostly the observer's placement or distance.")}</Cap>
          <Legend items={[[tr("At observers (naive)"), "var(--s2)"], [tr("Debiased @5 km"), "var(--s1)"]]} />
          {db.length ? <Dumbbell items={db} aName={tr("Margin at observers (naive)")} bName={tr("Debiased margin @5 km")} onItem={openNode} /> : notEnough}
        </Panel>
        <Panel title={tr("Receiver bias of each observer")}>
          <Cap>{tr("How many dB an observer adds to (or removes from) every signal it reports, compared with an average receiver at the same distance. ● marks observers in the region. Whiskers: 95% interval.")}</Cap>
          {obs.length ? <DotCI items={obs} name={tr("Receiver bias")} unit=" dB" /> : notEnough}
        </Panel>
        <Panel title={tr("Transmit index of regional repeaters")}>
          <Cap>{tr("dB above or below an average node at the same distance, heard by the same receivers. Negative values point to the antenna, cable, height or TX power. Click a row for the detail.")}</Cap>
          {tx.length ? <DotCI items={tx} name={tr("Transmit index")} unit=" dB" onItem={openNode} /> : notEnough}
        </Panel>
        <div className="grid content-start gap-8">
          <Panel title={tr("Link SNR vs distance")}>
            <Cap>{tr("Median SNR per link touching the region. Green: measured at observers. Purple: measured by repeaters (discovery/trace). Line: fitted distance trend.")}</Cap>
            <Legend items={[[tr("Observer-measured"), "var(--s1)"], [tr("Repeater-measured"), "var(--s2)"]]} />
            {S.scatter.length ? <Scatter points={S.scatter} model={m} floor={{ snr: fl, sf: radio.sf }} /> : notEnough}
          </Panel>
          <Panel title={tr("Sensitivity to one observer (leave-one-out)")}>
            <Cap>{tr("|shift| when the observer is removed and everything recomputed. Purple: naive median SNR at observers. Green: debiased margin. Hover for the liveness impact.")}</Cap>
            <Legend items={[[tr("Naive observer SNR"), "var(--s2)"], [tr("Debiased margin"), "var(--s1)"]]} />
            {loo.length ? <Grouped names={[tr("Naive observer-SNR median"), tr("Debiased margin (weighted median)")]}
              items={loo.map((x) => ({ label: x.name || x.observer.slice(0, 8), a: x.naive_snr_delta, b: x.rf_delta_db,
                tip: <><TipRow k={tr("Repeaters losing 'up'")} v={x.repeaters_degraded} /><TipRow k={tr("Liveness pillar Δ")} v={fmtS(x.liveness_delta, 1)} /></> }))} /> : notEnough}
          </Panel>
        </div>
      </div>
    </Section>
  );
}
