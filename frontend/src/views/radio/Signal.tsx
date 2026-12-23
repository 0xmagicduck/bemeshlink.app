// The observer-corrected signal (was web/js/63-signal.js): the earlier fixed-effects model on decoded
// links only, kept beside the radio model to compare what an analyzer shows with what a repeater is worth.
// #signal lands here.
import { fmt, fmtS, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import type { Report } from "@/lib/report";
import { useRoute } from "@/app/route";
import { Kpis, Section } from "@/design/ViewPage";
import { Dumbbell } from "@/design/charts";
import { ChartEmpty } from "@/design/charts/frame";
import { TipRow } from "@/design/Tip";
import { Cap, Legend } from "./charts";

type Model = { ok: boolean; mu: number; beta: number; xbar: number; sigma: number; r2: number; n_links: number };
type SignalData = { model: Model; links_by_kind: Record<string, number>; samples_by_kind?: Record<string, number>;
  loo: { items?: LooItem[] } };
type LooItem = { naive_snr_delta: number | null; rf_delta_db: number | null };
type N = { pk: string; name?: string; region?: boolean; naive_snr: number | null; radio_margin_db: number | null; naive_n: number;
  observer_bias: number | null };
const SHOWN = 20;   // rows a chart draws; the widest gaps: where the display misleads
const notEnough = <ChartEmpty text={tr("Not enough data.")} />;

/** The repeaters shown farthest from what they are worth first. */
function gaps(report: Report) {
  const fl = (report.meta.radio as { snr_floor: number }).snr_floor;
  return (report.nodes.filter((n) => n.region) as unknown as N[]).filter((n) => n.naive_snr !== null && n.radio_margin_db !== null && n.naive_n >= 3)
    .map((n) => ({ pk: n.pk, label: n.name || "", a: n.naive_snr! - fl, b: n.radio_margin_db!,
      tip: <><TipRow k={tr("Observer bias")} v={fmtS(n.observer_bias, 1) + " dB"} /><TipRow k={tr("Samples")} v={n.naive_n} /></> }))
    .sort((x, y) => Math.abs(y.a - y.b) - Math.abs(x.a - x.b));
}

export function signalAnswer(report: Report) {
  const S = report.signal as SignalData | undefined;
  if (!S?.model) return null;
  const db = gaps(report), gap = db[db.length >> 1], loo = S.loo?.items || [];   // sorted by gap: the middle one is the median
  const worst = (k: "naive_snr_delta" | "rf_delta_db") => Math.max(0, ...loo.map((x) => Math.abs(x[k] ?? 0)));
  return gap && <><b>{tr`Half of the ${db.length} repeaters compared are shown at least ${fmt(Math.abs(gap.a - gap.b), 0)} dB away from what they are worth.`}</b>
    {!!loo.length && <>{" "}{tr`Taking one observer away moves the raw signal by up to ${fmt(worst("naive_snr_delta"), 1)} dB, and the corrected margin by up to ${fmt(worst("rf_delta_db"), 1)} dB.`}</>}</>;
}

export function Signal({ report }: { report: Report }) {
  const { openNode } = useRoute();
  const S = report.signal as SignalData | undefined;
  const intro = <Cap>{tr("The earlier signal model (fixed effects on decoded links only), kept to compare what an analyzer shows with what a repeater is worth.")}</Cap>;
  if (!S?.model) return <Section id="signal" title={tr("Observer-corrected signal")}>{intro}{notEnough}</Section>;
  const m = S.model, sk = S.samples_by_kind || {};
  const db = gaps(report);
  return (
    <Section id="signal" title={tr("Observer-corrected signal")}>
      {intro}
      <Kpis items={[
        { label: tr("Links in the model"), value: fmt(m.n_links, 0), note: tr`${fmt(S.links_by_kind.obs || 0, 0)} observer · ${fmt(S.links_by_kind.discover || 0, 0)} discovery · ${fmt(S.links_by_kind.trace || 0, 0)} trace` },
        { label: tr("Repeater-measured samples"), value: fmt((sk.discover || 0) + (sk.trace || 0), 0), note: tr("SNR written by repeaters into DISCOVER_RESP / TRACE packets") },
        { label: tr("Explained variance"), value: m.ok ? pct(m.r2) : "—", note: tr`residual σ ${fmt(m.sigma, 1)} dB` },
        { label: tr("Distance slope"), value: m.ok ? fmtS(m.beta, 1) + tr(" dB/decade") : "—", note: tr("flattened by survivorship: links below the floor are never decoded") },
      ]} />
      <div className="mt-6 max-w-3xl">
        <Section sub title={tr("What the observers show vs what the repeater is worth")}>
          <Cap>{tr("Median margin over the demod floor at the observers that heard it, which is what an analyzer displays, against the debiased margin for an average receiver 5 km away. A long bar means the displayed signal was mostly the observer's placement or distance.")}{db.length > SHOWN && " " + tr`The ${SHOWN} widest gaps of ${db.length}.`}</Cap>
          <Legend items={[[tr("At observers (naive)"), "var(--s2)"], [tr("Debiased @5 km"), "var(--s3)"]]} />
          {db.length ? <Dumbbell items={db.slice(0, SHOWN).sort((x, y) => y.b - x.b)} aName={tr("Margin at observers (naive)")} bName={tr("Debiased margin @5 km")} onItem={openNode} /> : notEnough}
        </Section>
      </div>
    </Section>
  );
}
