// The Expert overview: is the network well now and is it well built (the score and its pillars), when and
// where it was not (the province matrix), what to look at, and how this week compares with the last.
// Simple mode's overview is the home (views/home).
import { REPORT } from "@/lib/page";
import { local, locale, tr } from "@/lib/i18n";
import { ago, compact, fmt, fmtS, pct, since } from "@/lib/format";
import { nameOf, placeName, type Report } from "@/lib/report";
import { statusOf } from "@/lib/status";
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
import { WhenWhere } from "@/views/traffic/WhenWhere";
import { Weeks } from "./Weeks";

type Num = number | null | undefined;
type Part = { value: Num; ci?: Num[] };
export type Score = { value: Num; prev?: Num; ci: Num[]; method?: string; now?: Part; build?: Part; pillars: (Omit<Pillar, "detail"> & { detail?: string })[];
  history?: { ts: number; score: Num; method?: string; pillars?: Record<string, number> }[] };
type Insight = { severity: "critical" | "warning" | "info" | "good"; title: string; detail: string; title_fr?: string; detail_fr?: string; nodes?: string[] };

import { Pillars, pillarLoss, pillarWeight, type Pillar } from "@/views/regions/Pillars";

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
          <circle cx={68} cy={68} r={R} fill="none" stroke="var(--ink)" strokeWidth={8} transform="rotate(-90 68 68)"
            strokeDasharray={`${C * (v ?? 0) / 100} ${C}`} />
        </svg>
        <div className="text-center">
          <div data-testid="score-value" className="type-title text-xl leading-none tabular-nums">{fmt(v, 1)}</div>
          <div className="text-xs text-ink-2">{tr("out of 100")}</div>
        </div>
      </div>
      <div className="min-w-0 flex-1 text-sm">
        <p className="flex items-center gap-2 font-semibold"><ScoreSwatch value={v} />{state.label}</p>
        <p className="mt-1 text-xs text-ink-2">{ci}{dlt !== null && (ci ? " · " : "") + tr`${fmtS(dlt, 1)} vs previous`}</p>
        <p className="mt-1 text-xs text-ink-2">{v === null ? tr("No measured score in this window.") : tr`${fmt(measured, 1)} of ${total} weight points measured`}</p>
      </div>
    </div>
  );
}

/** The two halves of the score: what moves from hour to hour, and what only better placed repeaters change. */
function Halves({ score }: { score?: Score }) {
  const rows = ([[tr("Today"), tr("Repeaters heard, outages, airtime, traffic"), score?.now], [tr("How it is built"), tr("Spare paths, radio margin, residents covered"), score?.build]] as const)
    .filter(([, , p]) => p?.value != null);
  if (!rows.length) return null;
  return (
    <dl className="mt-5 grid gap-4">
      {rows.map(([name, what, p]) => (
        <div key={name} className="grid grid-cols-[1fr_auto] items-baseline gap-x-3">
          <dt className="text-sm font-semibold">{name}<span className="ml-2 text-xs font-normal text-ink-2">{what}</span></dt>
          <dd className="type-title text-lg tabular-nums">{fmt(p!.value, 0)}</dd>
          <dd aria-hidden className="relative col-span-2 h-2 bg-surface-2"><i className="absolute inset-y-0 left-0 bg-ink" style={{ width: `${p!.value}%` }} /></dd>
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
  const c = (D.meta.counts || {}) as { packets?: number; observations?: number; observers?: number; region_observers?: number; region_relays?: number; region_relays_identity?: { advert?: number } };
  const S = (D.summary || {}) as Followed;
  const rel = t?.series?.region_relays?.reduce((a, b) => a + b, 0);
  const k = [
    S.repeaters_followed ? { label: tr("Followed repeaters in service"), value: `${S.repeaters_followed_up} / ${S.repeaters_followed}`, note: tr`${S.repeaters_rarely_heard ?? 0} others are heard too rarely to judge` }
      : { label: tr("Repeaters up"), value: `${up} / ${svc}`, note: tr`${reg.length - svc} retired · ${reg.filter((n) => n.status === "uncertain").length} uncertain` },
    { label: tr("Packets analysed"), value: compact(c.packets), note: c.packets == null ? undefined : tr`${compact(c.observations)} observations · ${D.meta.window_h} h` },
    { label: tr("Regional relays"), value: compact(rel), note: t ? tr`${fmt(t.last3h_region_relays, 0)} relays over ${t.recent_hours ?? 3} complete h` : undefined },
    { label: tr("Hops resolved ≥90%"), value: pct(q?.share_confident), note: q ? tr`mean posterior ${fmt(q.mean_posterior, 2)}` : undefined },
    { label: tr("Observers"), value: c.observers == null ? "—" : `${c.observers}`, note: c.observers == null ? undefined : tr`${c.region_observers} inside the region` },
    { label: tr("Identities from own adverts"), value: c.region_relays ? pct((c.region_relays_identity?.advert || 0) / c.region_relays) : "—", note: tr("Ed25519-verified locally") },
  ];
  const U = D.uptime as { mean_up7: number | null; history_h: number; mtbf_h: number | null; mttr_h: number | null; measured: number } | undefined;
  if (U) k.push(U.mean_up7 === null ? { label: tr("Availability, 7 days"), value: "—", note: tr`record started ${ago(U.history_h)} ago` }
    : { label: tr("Availability, 7 days"), value: pct(U.mean_up7, 1), note: U.mtbf_h === null ? tr`no outage in 7 days · ${U.measured} repeaters`
      : tr`one outage every ${fmt(U.mtbf_h / 24, 1)} days per repeater · repaired in ${fmt(U.mttr_h ?? 0, 1)} h on average` });
  return k;
}

const SEVERITY: Record<Insight["severity"], [() => string, string]> = {
  critical: [() => tr("Critical"), "down"], warning: [() => tr("Warning"), "uncertain"],
  info: [() => tr("Information"), "idle"], good: [() => tr("Good news"), "up"],
};

function Finding({ i }: { i: Insight }) {
  const { openNode } = useRoute();
  const [label, status] = SEVERITY[i.severity] || SEVERITY.info;
  return (
    <li className="grid grid-cols-[1rem_1fr] gap-3 border-b border-grid py-2">
      <span role="img" aria-label={label()} className="pt-[3px]"><StatusMark status={status} size={14} decorative /></span>
      <div className="min-w-0">
        <b className="mb-0.5 block font-semibold">{local(i, "title")}</b>
        <span className="text-xs text-ink-2">{local(i, "detail")}</span>
        {!!i.nodes?.length && (
          <div className="mt-1.5 flex flex-wrap gap-1">
            {i.nodes.slice(0, 8).map((pk) => (
              <button key={pk} type="button" onClick={() => openNode(pk)}
                className="rounded border border-[var(--rule-2)] px-2 py-1 text-xs hover:border-ink max-sm:min-h-11">{nameOf(pk)}</button>
            ))}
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

/** The followed repeaters whose outage is declared, the last to go silent first: the home counts the same ones. */
function outages(report: Report) {
  type Out = { name?: string; pk: string; area?: string | null; silent_since?: number | null; outage_start: number };
  const at = (n: Out) => n.silent_since ?? n.outage_start;
  const out = report.nodes.filter((n) => n.region && n.status !== "retired" && n.measurable !== false && n.outage_start != null) as unknown as Out[];
  const last = out.sort((a, b) => at(b) - at(a))[0];
  return last && { n: out.length, name: last.name || last.pk.slice(0, 8), since: at(last),
    where: last.area ? placeName((report.areas?.[last.area] || { name: last.area }) as Record<string, unknown>) : null };
}

const ORDER = ["up", "uncertain", "idle", "likely-down", "down", "retired"];

export function Overview({ report = REPORT }: { report?: Report }) {
  const { navigate } = useRoute();
  const score = report.score as Score | undefined;
  const insights = (report.insights || []) as Insight[];
  const counts: Record<string, number> = {};
  report.nodes.filter((n) => n.region).forEach((n) => (counts[n.status!] = (counts[n.status!] || 0) + 1));
  const pillars = (score?.pillars || []).map((p) => ({ ...p,
    detail: p.value == null ? tr("Not available for this window.") : local(p, "detail") }));
  const S = (report.summary || {}) as Followed, known = report.nodes.filter((n) => n.region).length;
  const out = outages(report);
  const worst = pillars.filter((p) => p.value != null).sort((a, b) => pillarLoss(b) - pillarLoss(a))[0];
  return (
    <ViewPage title={tr("Overview")} answer={S.repeaters_followed ? <>
      <b>{tr`${S.repeaters_followed_up} of the ${S.repeaters_followed} followed repeaters are in service.`}</b>
      {out && <>{" "}<a href={hashFor("incidents")} className="underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{out.n === 1 ? tr("One is out") : tr`${out.n} are out`}</a>
        {", "}{tr`the last to go silent being ${out.name + (out.where ? ` (${out.where})` : "")} since ${since(out.since, report.meta.generated)}.`}</>}
      {worst && worst.value! < 75 && <>{" "}{tr`What holds the score back most: ${tr(worst.name)}, ${fmt(worst.value, 0)} out of 100.`}</>}
    </> : undefined}>
      <AiNote generated={report.meta.generated} className="max-w-[80ch] border-t-0 pt-0" />
      <div className="grid gap-x-10 gap-y-8 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <div className="grid content-start gap-8">
          <Section title={tr("Network health")}><ScoreTile score={score} /><Halves score={score} /></Section>
          <Section title={tr("Repeater status")} aside={tr`All ${known} repeaters known in the region, even those rarely heard.`}>
            <SegBar parts={ORDER.filter((k) => counts[k]).map((k) => ({ label: statusOf(k).label, value: counts[k], status: k }))} />
            <Button size="sm" className="mt-2 max-sm:h-11" onClick={() => navigate("repeaters")}>{tr("View repeaters")}</Button>
          </Section>
        </div>
        <Section title={tr("What drives the score")}>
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
