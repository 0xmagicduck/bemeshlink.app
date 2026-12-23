// The Expert overview: is the network well now and is it well built (the score and its pillars), when and
// where it was not (the province matrix), what to look at, and how this week compares with the last.
// Simple mode's overview is the home (views/home).
import { useState } from "react";
import { REPORT } from "@/lib/page";
import { local, locale, tr } from "@/lib/i18n";
import { ago, compact, fmt, fmtS, pct, since } from "@/lib/format";
import { nameOf, type Report } from "@/lib/report";
import { areaName, fell, groupLabel, groupOf, outOf, type Repeater } from "@/lib/relays";
import { StatusMark } from "@/design/StatusMark";
import { hashFor, useRoute } from "@/app/route";
import { Kpis, Section, ViewPage } from "@/design/ViewPage";
import { Fold } from "@/design/Parts";
import { LineChart, SegBar } from "@/design/charts";
import { ChartEmpty } from "@/design/charts/frame";
import { TipRow } from "@/design/Tip";
import { Button } from "@/design/ui/button";
import { ScoreSwatch, scoreBand } from "@/design/Score";
import { AiNote } from "@/views/ask/AiNote";
import { VERDICTS, verdict, worstLine } from "@/lib/outages";
import { WhenWhere, type AreaFlow } from "@/views/traffic/WhenWhere";
import { Weeks } from "./Weeks";

type Num = number | null | undefined;
type Part = { value: Num; ci?: Num[] };
export type Score = { value: Num; prev?: Num; ci: Num[]; method?: string; now?: Part; build?: Part; pillars: (Omit<Pillar, "detail"> & { detail?: string })[];
  history?: { ts: number; score: Num; method?: string; pillars?: Record<string, number> }[] };
type Insight = { severity: "critical" | "warning" | "info" | "good"; title: string; detail: string; title_fr?: string; detail_fr?: string; nodes?: string[] };

import { Pillars, pillarWeight, type Pillar } from "@/views/regions/Pillars";

/** The one composite: a figure without a verdict, beside the pillars that make it. */
function Composite({ score }: { score?: Score }) {
  const v = score?.value ?? null, pillars = score?.pillars || [];
  const dlt = Number.isFinite(v) && Number.isFinite(score?.prev) ? v! - score!.prev! : null;
  const measured = pillars.reduce((sum, p) => sum + pillarWeight(p), 0), total = pillars.reduce((sum, p) => sum + p.weight, 0);
  const said = [score?.ci?.length && score.ci.every(Number.isFinite) && tr`Approx. 90% range ${fmt(score.ci[0], 1)}–${fmt(score.ci[1], 1)}`, dlt !== null && tr`${fmtS(dlt, 1)} vs previous`,
    v === null ? tr("No measured score in this window.") : tr`${fmt(measured, 1)} of ${total} weight points measured`].filter(Boolean).join(" · ");
  return (
    <p className="mb-3 text-xs text-ink-2"><span className="text-sm text-ink">{tr("Both together:")} <b data-testid="score-value" className="tabular-nums">{fmt(v, 1)}</b></span> · {said}</p>
  );
}

const BUILT = ["resilience", "rf", "coverage"];
/** The two halves of the score, equal: what moves from hour to hour, and what only better placed repeaters change. */
function Halves({ score }: { score?: Score }) {
  const weak = (built: boolean) => (score?.pillars || []).filter((p) => p.value != null && BUILT.includes(p.key) === built).sort((a, b) => a.value! - b.value!)[0];
  const rows = ([[tr("Today"), tr("Repeaters heard, outages, airtime, traffic"), score?.now, weak(false)], [tr("How it is built"), tr("Spare paths, radio margin, residents covered"), score?.build, weak(true)]] as const)
    .filter(([, , p]) => p?.value != null);
  if (!rows.length) return score?.value == null ? <ChartEmpty text={tr("No measured score in this window.")} /> : null;
  return (
    <dl className="grid grid-cols-[repeat(auto-fit,minmax(10rem,1fr))] gap-x-8 gap-y-5">
      {rows.map(([name, what, p, low]) => (
        <div key={name} className="grid content-start gap-1">
          <dt className="text-sm font-semibold">{name}</dt>
          <dd className="flex flex-wrap items-baseline gap-2"><span className="type-place text-2xl leading-none tabular-nums">{fmt(p!.value, 0)}</span>
            <span className="flex items-center gap-1.5 text-sm"><ScoreSwatch value={p!.value} />{scoreBand(p!.value).label}</span></dd>
          <dd aria-hidden className="relative h-2 bg-surface-2"><i className="absolute inset-y-0 left-0 bg-ink" style={{ width: `${p!.value}%` }} /></dd>
          <dd className="text-xs text-ink-2">{what}{low && <>. {tr`Weakest: ${tr(low.name)}, ${fmt(low.value, 0)} out of 100.`}</>}</dd>
        </div>
      ))}
    </dl>
  );
}

/** What the home and the shared status page count too: the repeaters heard often enough to judge. */
type Followed = { repeaters_followed?: number; repeaters_followed_up?: number; repeaters_rarely_heard?: number };

function keyFigures(D: Report) {
  const reg = D.nodes.filter((n) => n.region);
  const up = reg.filter((n) => n.status === "up").length, svc = reg.filter((n) => n.basis !== "none").length;
  const t = D.traffic as { series?: { region_relays?: number[] }; last3h_region_relays?: number; recent_hours?: number } | undefined;
  const q = D.quality as { share_confident?: number; mean_posterior?: number } | undefined;
  const c = (D.meta.counts || {}) as { packets?: number; observations?: number; observers?: number; region_observers?: number; region_relays?: number; region_relays_identity?: Record<string, number> };
  const S = (D.summary || {}) as Followed;
  const ids = c.region_relays_identity || {}, identified = Object.values(ids).reduce((a, b) => a + b, 0);   // a share of its own breakdown never passes 100%
  const rel = t?.series?.region_relays?.reduce((a, b) => a + b, 0);
  const k = [
    S.repeaters_followed ? { label: tr("Followed repeaters in service"), value: `${S.repeaters_followed_up} / ${S.repeaters_followed}`, note: tr`${S.repeaters_rarely_heard ?? 0} others are heard too rarely to judge` }
      : { label: tr("Repeaters up"), value: `${up} / ${svc}`, note: tr`${reg.length - svc} retired · ${reg.filter((n) => n.status === "uncertain").length} uncertain` },
    { label: tr("Packets analysed"), value: compact(c.packets), note: c.packets == null ? undefined : tr`${compact(c.observations)} observations · ${D.meta.window_h} h` },
    { label: tr("Regional relays"), value: compact(rel), note: t ? tr`${fmt(t.last3h_region_relays, 0)} relays over ${t.recent_hours ?? 3} complete h` : undefined },
    { label: tr("Hops resolved ≥90%"), value: pct(q?.share_confident), note: q ? tr`mean posterior ${fmt(q.mean_posterior, 2)}` : undefined },
    { label: tr("Observers"), value: c.observers == null ? "—" : `${c.observers}`, note: c.observers == null ? undefined : tr`${c.region_observers} inside the region` },
    { label: tr("Identities from own adverts"), value: identified ? pct((ids.advert || 0) / identified) : "—", note: tr("Ed25519-verified locally") },
  ];
  const U = D.uptime as { mean_up7: number | null; history_h: number; mtbf_h: number | null; mttr_median_h: number | null; open: number; measured: number } | undefined;
  if (U) k.push(U.mean_up7 === null ? { label: tr("Availability, 7 days"), value: "—", note: tr`record started ${ago(U.history_h)} ago` }
    : { label: tr("Availability, 7 days"), value: pct(U.mean_up7, 1), note: U.mtbf_h === null ? tr`no outage in 7 days · ${U.measured} repeaters`
      : U.mttr_median_h == null ? tr`one outage every ${fmt(U.mtbf_h / 24, 1)} days per repeater · fewer than half are over, ${U.open} still down`
        : tr`one outage every ${fmt(U.mtbf_h / 24, 1)} days per repeater · half are back within ${ago(U.mttr_median_h)}, ${U.open} still down` });
  return k;
}

const SEVERITY: Record<Insight["severity"], [() => string, string]> = {
  critical: [() => tr("Critical"), "down"], warning: [() => tr("Warning"), "uncertain"],
  info: [() => tr("Information"), "idle"], good: [() => tr("Good news"), "up"],
};

function Finding({ i }: { i: Insight }) {
  const { openNode } = useRoute();
  const nodes = i.nodes || [], [all, setAll] = useState(nodes.length < 11);   // never a button for one or two names
  const [label, status] = SEVERITY[i.severity] || SEVERITY.info;
  return (
    <li className="grid grid-cols-[1rem_1fr] gap-3 border-b border-grid py-2">
      <span role="img" aria-label={label()} className="pt-[3px]"><StatusMark status={status} size={14} decorative /></span>
      <div className="min-w-0">
        <b className="mb-0.5 block font-semibold">{local(i, "title")}</b>
        <span className="text-xs text-ink-2">{local(i, "detail")}</span>
        {!!nodes.length && (
          <div className="mt-1.5 flex flex-wrap gap-1">
            {(all ? nodes : nodes.slice(0, 8)).map((pk) => (
              <button key={pk} type="button" onClick={() => openNode(pk)}
                className="rounded border border-[var(--rule-2)] px-2 py-1 text-xs hover:border-ink max-sm:min-h-11">{nameOf(pk)}</button>
            ))}
            {!all && <button type="button" onClick={() => setAll(true)} className="px-2 py-1 text-xs font-semibold underline underline-offset-2 max-sm:min-h-11">{tr`${nodes.length - 8} more`}</button>}
          </div>
        )}
      </div>
    </li>
  );
}

const METHODS: [string, () => string][] = [
  ["hierarchical-evidence", () => tr("Weighted by evidence")],
  ["hierarchical-paths", () => tr("Observed paths")],
  ["hierarchical", () => tr("Hierarchical score")],
  ["link-probability", () => tr("Link probability")],
  ["terrain-radio", () => tr("Terrain-adjusted radio")],
  ["censored-radio", () => tr("Censored radio")],
  ["legacy-signal", () => tr("Legacy signal")],
];

function History({ score }: { score?: Score }) {
  const h = score?.history || [];
  if (h.length < 2) return <ChartEmpty text={tr`History appears after the second run (${h.length} so far).`} />;
  const methods = METHODS.filter(([method]) => h.some((r) => r.score != null && (r.method || "legacy-signal") === method));
  // the method in use in ink; what earlier ones gave stays readable but does not compete, nor compare
  const now = score!.method, colour = (m: string) => (m === now ? "var(--data)" : "var(--rule-2)");
  const pillarName = (pk: string) => tr(score!.pillars.find((p) => p.key === pk)?.name || pk);
  return (
    <>
      <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
        {[...methods.filter(([m]) => m === now).map(([m, label]) => [m, label()]), ...(methods.some(([m]) => m !== now) ? [["", tr("Earlier methods, not comparable")]] : [])]
          .map(([m, label]) => <li key={m} className="flex items-center gap-1.5"><i aria-hidden className="w-3 border-t-2" style={{ borderColor: colour(m) }} />{label}</li>)}
      </ul>
      <LineChart x={h.map((r) => r.ts)} yMin={0} yMaxFixed={100} fmtY={(v) => fmt(v, 0)} height={200}
        series={methods.map(([method, label]) => ({ name: label(), color: colour(method), area: method === now,
          values: h.map((r) => (r.method || "legacy-signal") === method ? r.score : null) }))}
        fmtX={(t, long) => new Date(t * 1000).toLocaleString(locale(), long ? { dateStyle: "medium", timeStyle: "short" } : { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}
        extra={(k) => Object.entries(h[k].pillars || {}).map(([pk, pv]) => <TipRow key={pk} k={pillarName(pk)} v={fmt(pv, 0)} />)} />
    </>
  );
}

const GROUPS = ["up", "uncertain", "idle", "down", "rare", "retired"];

export function Overview({ report = REPORT }: { report?: Report }) {
  const { navigate } = useRoute();
  const score = report.score as Score | undefined;
  const insights = (report.insights || []) as Insight[];
  const counts: Record<string, number> = {};
  report.nodes.filter((n) => n.region).forEach((n) => { const g = groupOf(n as Repeater); counts[g] = (counts[g] || 0) + 1; });
  // relays at 80% of usual already earn this pillar in full: the figures behind it stand beside it
  const flow = report.traffic as { flow_ratio?: number | null; areas?: AreaFlow } | undefined;
  const low = Object.entries(flow?.areas || {}).filter(([, a]) => a.ratio !== null).sort(([, a], [, b]) => a.ratio! - b.ratio!)[0];
  const pillars = (score?.pillars || []).map((p) => ({ ...p,
    note: p.key !== "flow" || flow?.flow_ratio == null ? undefined : low ? tr`${pct(flow.flow_ratio)} of usual, ${areaName(low[0], report.areas)} ${pct(low[1].ratio)}` : tr`${pct(flow.flow_ratio)} of usual`,
    detail: p.value == null ? tr("Not available for this window.") : local(p, "detail") }));
  const S = (report.summary || {}) as Followed, known = report.nodes.filter((n) => n.region).length;
  const out = outOf(report.nodes), last = out[0], where = last && areaName(last.area, report.areas);
  const [verdictText, state] = VERDICTS[verdict(report)] ?? VERDICTS.warn;
  return (
    <ViewPage title={tr("Overview")} answer={S.repeaters_followed ? <>
      <span className="mb-1 flex items-start gap-2.5"><span className="mt-1.5 flex"><StatusMark status={state} size={18} decorative /></span><b>{verdictText()}. {worstLine(report)}</b></span>
      {tr`${S.repeaters_followed_up} of the ${S.repeaters_followed} followed repeaters are in service.`}
      {last && <>{" "}<a href={hashFor("incidents")} className="underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{out.length === 1 ? tr("One is down") : tr`${out.length} are down`}</a>
        {", "}{tr`the last to go silent being ${last.name + (where ? ` (${where})` : "")} since ${since(fell(last), report.meta.generated)}.`}</>}
    </> : undefined}>
      <AiNote generated={report.meta.generated} className="max-w-[80ch] border-t-0 pt-0" />
      <div className="grid gap-x-10 gap-y-8 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <div className="grid content-start gap-8">
          <Section title={tr("Network health")}><Halves score={score} /></Section>
          <Section title={tr("Repeater status")} aside={tr`All ${known} repeaters known in the region, even those rarely heard.`}>
            <SegBar parts={GROUPS.filter((k) => counts[k]).map((k) => ({ label: groupLabel(k), value: counts[k], ...(k === "rare" ? { color: "var(--idle)" } : { status: k }) }))} />
            <Button size="sm" className="mt-2 max-sm:h-11" onClick={() => navigate("repeaters")}>{tr("View repeaters")}</Button>
          </Section>
        </div>
        <Section title={tr("What drives the score")}>
          <Composite score={score} />
          {pillars.length ? <Pillars pillars={pillars} label={tr("Health pillars")} /> : <ChartEmpty text={tr("Not available for this window.")} />}
        </Section>
      </div>
      <WhenWhere report={report} />
      <div className="grid gap-x-10 gap-y-8 lg:grid-cols-2">
        <Section title={tr("Network findings")}>
          {insights.length ? (
            <>
              <ul className="border-t border-grid">{insights.slice(0, 4).map((i, k) => <Finding key={k} i={i} />)}</ul>
              {insights.length > 4 && <div className="mt-2"><Fold summary={tr("More findings")}><ul>{insights.slice(4).map((i, k) => <Finding key={k} i={i} />)}</ul></Fold></div>}
            </>
          ) : <ChartEmpty text={tr("No notable event.")} />}
        </Section>
        <div className="grid content-start gap-8">
          <Section title={tr("Composite score over time")}><History score={score} /></Section>
          <Weeks report={report} />
        </div>
      </div>
      <Section title={tr("Network indicators")}><Kpis items={keyFigures(report)} /></Section>
    </ViewPage>
  );
}
