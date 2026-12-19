// The Expert overview (was web/js/60-overview.js): the composite score and what drives it, the
// network's key figures, the findings, the state of the regional repeaters and the score over time.
// Simple mode's overview is the home (views/home).
import { useState } from "react";
import { REPORT } from "@/lib/page";
import { language, locale, tr } from "@/lib/i18n";
import { ago, compact, fmt, fmtS, pct } from "@/lib/format";
import { nameOf, type Report } from "@/lib/report";
import { statusOf } from "@/lib/status";
import { useRoute } from "@/app/route";
import { Kpis, Section, ViewPage } from "@/design/ViewPage";
import { LineChart, SegBar } from "@/design/charts";
import { ChartEmpty } from "@/design/charts/frame";
import { TipRow } from "@/design/Tip";
import { Button } from "@/design/ui/button";
import { cn } from "@/design/cn";

type Num = number | null | undefined;
export type Pillar = { key: string; name: string; weight: number; value: Num; ci?: [number, number] | null; detail?: string; detail_fr?: string;
  n_eff?: number; history_share?: number | null; measured_share?: number | null };
type Score = { value: Num; prev?: Num; ci: Num[]; method?: string; pillars: Pillar[];
  history?: { ts: number; score: Num; method?: string; pillars?: Record<string, number> }[] };
type Insight = { severity: "critical" | "warning" | "info" | "good"; title: string; detail: string; title_fr?: string; detail_fr?: string; nodes?: string[] };

const french = () => language() === "fr";

/** The state a score reads as, and its colour. */
export const scoreBand = (v: Num): [string, string] => v == null ? [tr("No data"), "--idle"] : v >= 75 ? [tr("Healthy"), "--good"]
  : v >= 55 ? [tr("Degraded"), "--warning"] : v >= 35 ? [tr("Impaired"), "--serious"] : [tr("Critical"), "--critical"];
const pillarWeight = (p: Pillar) => p.value == null ? 0 : Math.max(0, p.weight) * (p.history_share ?? p.measured_share ?? 1);

/** One expandable bar per pillar: its share of the weight, its range, its value; the detail unfolds. */
export function Pillars({ pillars }: { pillars: (Pillar & { detail: string })[] }) {
  const [open, setOpen] = useState<string | null>(null);
  const total = pillars.reduce((sum, p) => sum + pillarWeight(p), 0);
  return (
    <ul className="border-t border-grid">
      {pillars.map((p) => {
        const share = total ? 100 * pillarWeight(p) / total : 0, shown = open === p.key, id = `pillar-${p.key}`;
        let detail = p.detail + (p.n_eff! > 0 ? " " + tr`Effective number of local repeaters after weighting: ${fmt(p.n_eff, 1)}.` : "");
        if (p.history_share != null) detail += " " + tr`The available history covers ${pct(p.history_share, 1)} of the week. The weight reflects that share.`;
        if (p.measured_share != null) detail += " " + tr`Measured on ${pct(p.measured_share, 0)} of the fleet in service. The weight reflects that share.`;
        return (
          <li key={p.key} className="border-b border-grid">
            <button type="button" aria-expanded={shown} aria-controls={id} onClick={() => setOpen(shown ? null : p.key)}
              className={cn("grid w-full grid-cols-[minmax(0,1.25fr)_minmax(38px,1fr)_34px] items-center gap-2 px-2 py-2 text-left hover:bg-surface-2 sm:grid-cols-[minmax(125px,1.1fr)_minmax(60px,1fr)_40px] sm:gap-3.5", shown && "bg-surface-2")}>
              <span className="text-sm font-medium">{tr(p.name)}
                <small className="block text-xs font-normal text-ink-2">{tr`${fmt(share, share < 1 ? 2 : 1)}% weight`}{p.ci ? tr` · range ${fmt(p.ci[0], 0)}–${fmt(p.ci[1], 0)}` : ""}</small>
              </span>
              <svg viewBox="0 0 300 18" width="100%" height={18} preserveAspectRatio="none" aria-hidden className="block">
                <rect x={0} y={5} width={300} height={8} rx={4} fill="var(--s1-wash)" />
                <rect x={0} y={5} width={300 * (p.value || 0) / 100} height={8} rx={4} fill="var(--s1)" />
                {p.ci && <line x1={3 * p.ci[0]} x2={3 * p.ci[1]} y1={9} y2={9} stroke="var(--ink)" strokeWidth={2} opacity={0.55} />}
              </svg>
              <span className="text-right text-base tabular-nums">{fmt(p.value, 0)}</span>
            </button>
            <p id={id} hidden={!shown} className="px-2.5 pt-0.5 pb-2 text-xs text-ink-2">{detail}</p>
          </li>
        );
      })}
    </ul>
  );
}

function ScoreTile({ score }: { score?: Score }) {
  const v = score?.value ?? null, state = scoreBand(v);
  const dlt = Number.isFinite(v) && Number.isFinite(score?.prev) ? v! - score!.prev! : null;
  const pillars = score?.pillars || [];
  const measured = pillars.reduce((sum, p) => sum + pillarWeight(p), 0), total = pillars.reduce((sum, p) => sum + p.weight, 0);
  const ci = score?.ci?.length && score.ci.every(Number.isFinite) ? tr`Approx. 90% range ${fmt(score.ci[0], 1)}–${fmt(score.ci[1], 1)}` : "";
  const R = 60, C = 2 * Math.PI * R;
  return (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
      <div className="relative grid size-34 place-items-center">
        <svg viewBox="0 0 136 136" className="absolute inset-0" aria-hidden>
          <circle cx={68} cy={68} r={R} fill="none" stroke="var(--grid)" strokeWidth={8} />
          <circle cx={68} cy={68} r={R} fill="none" stroke={`var(${state[1]})`} strokeWidth={8} transform="rotate(-90 68 68)"
            strokeDasharray={`${C * (v ?? 0) / 100} ${C}`} />
        </svg>
        <div className="text-center">
          <div data-testid="score-value" className="type-title text-2xl leading-none tabular-nums">{fmt(v, 1)}</div>
          <div className="text-xs text-ink-2">{tr("out of 100")}</div>
        </div>
      </div>
      <div className="min-w-0 flex-1 text-sm">
        <p className="flex items-center gap-2 font-semibold"><i aria-hidden className="size-2.5 rounded-full" style={{ background: `var(${state[1]})` }} />{state[0]}</p>
        <p className="mt-1 text-xs text-ink-2">{ci}{dlt !== null && <>{ci && " · "}<span className={dlt > 0.05 ? "text-good" : dlt < -0.05 ? "text-critical" : undefined}>{tr`${fmtS(dlt, 1)} vs previous`}</span></>}</p>
        <p className="mt-1 text-xs text-ink-2">{v === null ? tr("No measured score in this window.") : tr`${fmt(measured, 1)} of ${total} weight points measured`}</p>
      </div>
    </div>
  );
}

function keyFigures(D: Report) {
  const reg = D.nodes.filter((n) => n.region);
  const up = reg.filter((n) => n.status === "up").length, svc = reg.filter((n) => n.basis !== "none").length;
  const t = D.traffic as { series?: { region_relays?: number[] }; last3h_region_relays?: number; recent_hours?: number } | undefined;
  const q = D.quality as { share_confident?: number; mean_posterior?: number } | undefined;
  const c = (D.meta.counts || {}) as { packets?: number; observations?: number; observers?: number; region_observers?: number; region_relays?: number; region_relays_identity?: { advert?: number } };
  const rel = t?.series?.region_relays?.reduce((a, b) => a + b, 0);
  const k = [
    { label: tr("Repeaters up"), value: `${up} / ${svc}`, note: tr`${reg.length - svc} retired · ${reg.filter((n) => n.status === "uncertain").length} uncertain` },
    { label: tr("Packets analysed"), value: compact(c.packets), note: c.packets == null ? undefined : tr`${compact(c.observations)} observations · ${D.meta.window_h} h` },
    { label: tr("Regional relays"), value: compact(rel), note: t ? tr`${fmt(t.last3h_region_relays, 0)} relays over ${t.recent_hours ?? 3} complete h` : undefined },
    { label: tr("Hops resolved ≥90%"), value: pct(q?.share_confident), note: q ? tr`mean posterior ${fmt(q.mean_posterior, 2)}` : undefined },
    { label: tr("Observers"), value: c.observers == null ? "—" : `${c.observers}`, note: c.observers == null ? undefined : tr`${c.region_observers} inside the region` },
    { label: tr("Identities from own adverts"), value: c.region_relays == null ? "—" : pct((c.region_relays_identity?.advert || 0) / Math.max(1, c.region_relays)), note: tr("Ed25519-verified locally") },
  ];
  const U = D.uptime as { mean_up7: number | null; history_h: number; mtbf_h: number | null; mttr_h: number | null; measured: number } | undefined;
  if (U) k.push(U.mean_up7 === null ? { label: tr("Availability, 7 days"), value: "—", note: tr`record started ${ago(U.history_h)} ago` }
    : { label: tr("Availability, 7 days"), value: pct(U.mean_up7, 1), note: U.mtbf_h === null ? tr`no outage in 7 days · ${U.measured} repeaters`
      : tr`one outage every ${fmt(U.mtbf_h / 24, 1)} days per repeater · repaired in ${fmt(U.mttr_h ?? 0, 1)} h on average` });
  return k;
}

const SEVERITY: Record<Insight["severity"], [() => string, string]> = {
  critical: [() => tr("Critical"), "var(--signal)"], warning: [() => tr("Warning"), "var(--brown)"],
  info: [() => tr("Information"), "var(--ink-2)"], good: [() => tr("Good news"), "var(--green)"],
};

function Finding({ i }: { i: Insight }) {
  const { openNode } = useRoute();
  const [label, color] = SEVERITY[i.severity] || SEVERITY.info;
  return (
    <li className="grid grid-cols-[3px_1fr] gap-3 border-b border-grid py-2">
      <span role="img" aria-label={label()} style={{ background: color }} />
      <div className="min-w-0">
        <b className="mb-0.5 block font-semibold">{french() ? i.title_fr || i.title : i.title}</b>
        <span className="text-xs text-ink-2">{french() ? i.detail_fr || i.detail : i.detail}</span>
        {!!i.nodes?.length && (
          <div className="mt-1.5 flex flex-wrap gap-1">
            {i.nodes.slice(0, 8).map((pk) => (
              <button key={pk} type="button" onClick={() => openNode(pk)}
                className="rounded border border-[var(--rule-2)] px-1.5 py-0.5 text-xs hover:border-ink max-sm:min-h-11">{nameOf(pk)}</button>
            ))}
          </div>
        )}
      </div>
    </li>
  );
}

const METHODS: [string, string, () => string][] = [
  ["hierarchical-evidence", "--ink", () => tr("Weighted by evidence")],
  ["hierarchical-paths", "--s2", () => tr("Observed paths")],
  ["hierarchical", "--s1", () => tr("Hierarchical score")],
  ["link-probability", "--s2", () => tr("Link probability")],
  ["terrain-radio", "--s3", () => tr("Terrain-adjusted radio")],
  ["censored-radio", "--s1", () => tr("Censored radio")],
  ["legacy-signal", "--ink-2", () => tr("Legacy signal")],
];

function History({ score }: { score?: Score }) {
  const h = score?.history || [];
  if (h.length < 2) return <ChartEmpty text={tr`History appears after the second run (${h.length} so far).`} />;
  const methods = METHODS.filter(([method]) => h.some((r) => r.score != null && (r.method || "legacy-signal") === method));
  const pillarName = (pk: string) => tr(score!.pillars.find((p) => p.key === pk)?.name || pk);
  return (
    <>
      <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
        {methods.map(([m, color, label]) => <li key={m}><i aria-hidden className="mr-1.5 inline-block size-2.5 align-[-1px]" style={{ background: `var(${color})` }} />{label()}</li>)}
      </ul>
      <LineChart x={h.map((r) => r.ts)} yMin={0} yMaxFixed={100} fmtY={(v) => fmt(v, 0)} height={200}
        series={methods.map(([method, color, label]) => ({ name: label(), color: `var(${color})`, area: method === score!.method,
          values: h.map((r) => (r.method || "legacy-signal") === method ? r.score : null) }))}
        fmtX={(t, long) => new Date(t * 1000).toLocaleString(locale(), long ? { dateStyle: "medium", timeStyle: "short" } : { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}
        extra={(k) => Object.entries(h[k].pillars || {}).map(([pk, pv]) => <TipRow key={pk} k={pillarName(pk)} v={fmt(pv, 0)} />)} />
    </>
  );
}

const ORDER = ["up", "uncertain", "idle", "likely-down", "down", "retired"];

export function Overview({ report = REPORT }: { report?: Report }) {
  const { navigate } = useRoute();
  const score = report.score as Score | undefined;
  const insights = (report.insights || []) as Insight[];
  const counts: Record<string, number> = {};
  report.nodes.filter((n) => n.region).forEach((n) => (counts[n.status!] = (counts[n.status!] || 0) + 1));
  const pillars = (score?.pillars || []).map((p) => ({ ...p,
    detail: p.value == null ? tr("Not available for this window.") : (french() ? p.detail_fr || p.detail : p.detail) || "" }));
  return (
    <ViewPage title={tr("Overview")}>
      <div className="grid gap-x-10 gap-y-8 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <Section title={tr("Network health")}><ScoreTile score={score} /></Section>
        <Section title={tr("What drives the score")}>
          {pillars.length ? <Pillars pillars={pillars} /> : <ChartEmpty text={tr("Not available for this window.")} />}
        </Section>
      </div>
      <Section title={tr("Network indicators")}><Kpis items={keyFigures(report)} /></Section>
      <div className="grid gap-x-10 gap-y-8 lg:grid-cols-2">
        <Section title={tr("Network findings")}>
          {insights.length ? (
            <>
              <ul className="border-t border-grid">{insights.slice(0, 4).map((i, k) => <Finding key={k} i={i} />)}</ul>
              {insights.length > 4 && (
                <details className="mt-2">
                  <summary className="cursor-pointer text-sm text-ink-2">{tr("More findings")}</summary>
                  <ul>{insights.slice(4).map((i, k) => <Finding key={k} i={i} />)}</ul>
                </details>
              )}
            </>
          ) : <ChartEmpty text={tr("No notable event.")} />}
        </Section>
        <div className="grid content-start gap-8">
          <Section title={tr("Repeater status")} aside={<Button size="sm" onClick={() => navigate("repeaters")}>{tr("View repeaters")}</Button>}>
            <SegBar parts={ORDER.filter((k) => counts[k]).map((k) => ({ label: statusOf(k).label, value: counts[k], color: `var(${statusOf(k).color})` }))} />
          </Section>
          <Section title={tr("Composite score over time")}><History score={score} /></Section>
        </div>
      </div>
    </ViewPage>
  );
}
