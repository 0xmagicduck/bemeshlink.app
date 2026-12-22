// Regions: where the network is not well. The map says how many of an area's followed repeaters are in
// service, and hatches an area with too few of them to judge: few is not sick. Expert can switch the map to
// the health score (health.py), which also weighs coverage and routes: a province borrows from its region in
// proportion to how little it measures. The chosen area is in the address (#regions?area=be-bru), none
// is the whole country.
import { REPORT } from "@/lib/page";
import { fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { placeName, type Report } from "@/lib/report";
import { areaName, fell, inArea, isFollowed, isOut, tally, tallyText, type Repeater } from "@/lib/relays";
import { hashFor, useRoute } from "@/app/route";
import { DataTable, type Column } from "@/design/DataTable";
import { Sparkline } from "@/design/charts";
import { Section, ViewPage } from "@/design/ViewPage";
import { AreaMap } from "@/design/AreaMap";
import { ScoreSwatch, scoreBand } from "@/design/Score";
import { List, ListRow, Tag } from "@/design/List";
import { Empty, Note } from "@/design/States";
import { Since } from "@/design/Since";
import { StatusMark } from "@/design/StatusMark";
import { Button } from "@/design/ui/button";
import { Segmented } from "@/design/ui/toggle-group";
import { Pillars, type Pillar } from "./Pillars";

type AreaPillar = { value: number | null; ci?: [number, number] | null; n_eff?: number; history_share?: number; measured_share?: number; gamma?: number | null; direct?: number | null };
type Area = {
  name: string; parent?: string; value: number | null; ci: [number | null, number | null]; evidence: string;
  up: number; in_service: number; alert?: { baseline: number; threshold: number } | null;
  pillars: Record<string, AreaPillar>; outline?: [number, number][][]; [key: string]: unknown;
};
type ScoreSection = { method?: string; pillars?: { key: string; name: string }[]; history?: { method?: string; areas?: Record<string, number | null> }[] };
type Row = Area & { code: string; parent_name: string; t: ReturnType<typeof tally>; fell: number | null };

const evidence = (k: string) => ({ solid: tr("Measured"), partial: tr("Partly borrowed"), weak: tr("Mostly borrowed"), none: tr("No score") } as Record<string, string>)[k] ?? k;

/** Under this many followed repeaters an area is not judged: one of them down would read as a disaster. */
const FEW = 5;
/** How much of an area is in service, on the score's own ramp: one hue, more ink = healthier. */
function serviceBand(t: ReturnType<typeof tally>) {
  if (t.followed < FEW) return { fill: "var(--page)", ink: "var(--ink)", none: true };
  const share = t.up / t.followed, step = share >= 0.95 ? 1 : share >= 0.85 ? 2 : share >= 0.6 ? 3 : 4;
  return { fill: `var(--score-${step})`, ink: `var(--on-score-${step})`, none: false };
}

const LIST = 6;
const link = "inline-flex items-center underline decoration-ink/30 underline-offset-4 hover:decoration-ink max-sm:min-h-11";

/** What an area is like now: the verdict, what is out and since when, then the ways on. */
function Place({ report, code }: { report: Report; code: string }) {
  const { openNode, setParams } = useRoute();
  const now = report.meta.generated, areas = report.areas;
  const nodes = (report.nodes as Repeater[]).filter((n) => n.region && (!code || inArea(n, code, areas)));
  const t = tally(nodes);
  const out = nodes.filter((n) => isOut(n) && isFollowed(n)).sort((a, b) => fell(b, now) - fell(a, now));
  const inc = report.incidents, all = inc && inc.counts.listed >= inc.counts.open + inc.counts.closed_7d;   // else the list is capped
  const week = all ? inc.items.filter((i) => i.start > now - 7 * 86400 && (!code || inArea(i, code, areas))).length : null;
  const covered = code ? (areas![code] as Area).pillars?.coverage?.value : null;
  const low = code && (report.traffic as { areas?: Record<string, { low?: boolean }> } | undefined)?.areas?.[code]?.low;
  return (
    <>
      <div className="flex min-h-10 flex-wrap items-center justify-between gap-x-3">
        <h2 className="type-title text-xl">{code ? areaName(code, areas) : placeName(report.meta.region)}</h2>
        {code && <Button variant="quiet" className="max-sm:h-11" onClick={() => setParams({ area: "" })}>{tr("Whole country")}</Button>}
      </div>
      <p className="mt-2 flex items-start gap-2 text-base font-semibold">
        {t.followed >= FEW && <span className="mt-1.5 flex"><StatusMark status={out.length ? "down" : "up"} size={14} decorative /></span>}
        {t.followed < FEW ? tr("Too few followed repeaters to judge this area") : !out.length ? tr("No followed repeater is out of service") : out.length === 1 ? tr("One followed repeater is out of service") : tr`${fmt(out.length, 0)} followed repeaters are out of service`}
      </p>
      <p className="mt-1 max-w-[60ch] text-sm text-ink-2">
        {tallyText(t)}{t.quiet > 0 && " " + (t.quiet === 1 ? tr("One is quieter than usual.") : tr`${t.quiet} are quieter than usual.`)}
        {covered != null && " " + tr`A handheld in the street reaches the network for ${pct(covered / 100)} of its residents.`}
      </p>
      {low && <Note tone="warning" className="mt-3">{tr("Traffic here is far under its usual level.")}</Note>}
      {out.length > 0 && (
        <List label={tr("Out of service here")} className="mt-4">
          {out.slice(0, LIST).map((n) => (
            <ListRow key={n.pk} mark={<StatusMark status={n.status} size={14} />} title={n.name} meta={code === n.area ? undefined : areaName(n.area, areas)}
              trailing={<>{tr("since")} <Since ts={fell(n, now)} now={now} /></>} onOpen={() => openNode(n.pk)} />
          ))}
        </List>
      )}
      <p className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-sm">
        {out.length > LIST && <a className={link} href={hashFor("repeaters", { area: code, view: "down" })}>{tr`All ${out.length} out of service`}</a>}
        <a className={link} href={hashFor("incidents", { area: code })}>{week === null ? tr("Its incidents") : tr`Outages over 7 days: ${week}`}</a>
        <a className={link} href={hashFor("repeaters", { area: code })}>{tr`Its repeaters: ${fmt(t.followed + t.rare, 0)}`}</a>
      </p>
    </>
  );
}

function Score({ report, areas, code }: { report: Report; areas: Record<string, Area>; code: string }) {
  const { mode } = useRoute();
  const a = areas[code];
  const up = a.parent && areas[a.parent] ? placeName(areas[a.parent]) : placeName(report.meta.region);
  const state = scoreBand(a.value);
  const score = report.score as ScoreSection | undefined;
  const named = Object.fromEntries((score?.pillars || []).map((p) => [p.key, p.name]));
  const weights = (report.meta.weights || {}) as Record<string, number>;
  const pillars: Pillar[] = Object.entries(a.pillars || {}).map(([key, p]) => ({
    ...p, key, name: named[key] || key, weight: weights[key] ?? 0,
    detail: key === "coverage" ? tr("Mean probability that a resident of the area reaches the mesh with a handheld radio in the street.")
      : (key === "resilience" ? tr("Paths from local relays to the whole network. Two routes with no shared intermediate relay earn full credit.") + " " : "")
      + (p.gamma == null ? tr("Measured on the repeaters of the area.")
        : p.direct == null ? tr`No repeater of the area is measured for this pillar: the level of ${up}.`
          : tr`Measured here: ${fmt(p.direct, 0)}. ${pct(1 - p.gamma)} of the value comes from ${up}, as the area has few repeaters.`),
  }));
  return (
    <details className="mt-6 border-t border-grid pt-2" open={mode === "expert"}>
      <summary className="cursor-pointer py-1 text-sm font-semibold max-sm:py-3">{tr("Health score and what makes it")}</summary>
      <p className="mt-2 text-sm">
        <ScoreSwatch value={a.value} className="mr-2" /><b className="text-lg tabular-nums">{fmt(a.value, 1)}</b>{" "}
        {a.value == null ? evidence("none") : state.label}
        {a.ci[0] != null ? ` · ${tr`Approx. 90% range ${fmt(a.ci[0], 1)}–${fmt(a.ci[1], 1)}`}` : ""}
        {a.value == null ? "" : " · " + evidence(a.evidence)}
      </p>
      {a.alert && (
        <Note tone="critical" className="mt-2">
          {tr`Health dropping: usually ${fmt(a.alert.baseline, 0)}, now below it by more than ${fmt(a.alert.threshold, 0)} points.`}
        </Note>
      )}
      <div className="mt-4"><Pillars pillars={pillars} label={tr("Health pillars")} /></div>
    </details>
  );
}

export function Regions({ report = REPORT }: { report?: Report }) {
  const { params, setParams, mode } = useRoute();
  const expert = mode === "expert", now = report.meta.generated;
  const areas = (report.areas || {}) as Record<string, Area>;
  const codes = Object.keys(areas);
  if (!codes.length) return <ViewPage title={tr("Regions")}><Empty title={tr("No area below this one.")} /></ViewPage>;
  const current = areas[params.area] ? params.area : "";
  const byScore = expert && params.by !== "service";
  const score = report.score as ScoreSection | undefined;
  const history = (score?.history || []).filter((h) => h.method === score?.method);
  const trend = (code: string) => history.map((h) => h.areas?.[code]).filter(Number.isFinite) as number[];
  const pick = (code: string) => setParams({ area: code === current ? "" : code });

  const nodes = (report.nodes as Repeater[]).filter((n) => n.region);
  const rows: Row[] = codes.map((c) => {
    const mine = nodes.filter((n) => inArea(n, c, report.areas)), out = mine.filter((n) => isOut(n) && isFollowed(n));
    return { ...areas[c], code: c, parent_name: areaName(areas[c].parent, report.areas), t: tally(mine), fell: out.length ? Math.max(...out.map((n) => fell(n, now))) : null };
  });
  const of = Object.fromEntries(rows.map((r) => [r.code, r]));
  const columns: Column<Row>[] = [
    { key: "name", name: tr("Area"), value: (r) => placeName(r),
      cell: (r) => <span className="grid"><b>{placeName(r)}</b>{r.parent_name && <span className="text-xs text-ink-2">{r.parent_name}</span>}</span> },
    { key: "out", name: tr("Out of service"), num: true, value: (r) => r.t.out,
      cell: (r) => (r.t.out ? <><StatusMark status="down" decorative />{" "}<b>{r.t.out}</b></> : "0"), title: tr("Followed repeaters out of service now") },
    { key: "latest", name: tr("Latest since"), num: true, value: (r) => r.fell, cell: (r) => (r.fell ? <Since ts={r.fell} now={now} /> : "—"), title: tr("When the last of them fell silent") },
    { key: "in_service", name: tr("Followed, in service"), num: true, value: (r) => (r.t.followed ? r.t.up / r.t.followed : null), cell: (r) => `${r.t.up} / ${r.t.followed}` },
    { key: "rare", name: tr("Rarely heard"), num: true, value: (r) => r.t.rare, cell: (r) => r.t.rare, title: tr("Heard too rarely to measure its outages: a long silence is ordinary for it.") },
  ];
  if (expert) columns.push(
    { key: "value", name: tr("Score"), num: true,
      cell: (r) => r.value == null ? "—" : <><ScoreSwatch value={r.value} className="mr-1.5 align-[-1px]" /><b>{fmt(r.value, 0)}</b> <span className="text-ink-2">{fmt(r.ci[0], 0)}–{fmt(r.ci[1], 0)}</span></> },
    { key: "evidence", name: tr("Evidence"), cell: (r) => evidence(r.evidence) },
    { key: "trend", name: tr("Trend"), value: () => 0, cell: (r) => <Sparkline values={trend(r.code)} domain={[0, 100]} /> },
    { key: "alert", name: tr("Alert"), value: (r) => (r.alert ? 1 : 0),
      cell: (r) => r.alert ? <Tag>{tr`usually ${fmt(r.alert.baseline, 0)}`}</Tag> : "" });
  const legend: [number | null, string][] = byScore
    ? [[75, `${tr("Healthy")} 75–100`], [55, `${tr("Degraded")} 55–74`], [35, `${tr("Impaired")} 35–54`], [0, `${tr("Critical")} 0–34`], [null, tr("Too few followed repeaters to judge")]]
    : [[75, tr`${pct(0.95)} or more`], [55, `${pct(0.85)} – ${pct(0.94)}`], [35, `${pct(0.6)} – ${pct(0.84)}`], [0, tr`under ${pct(0.6)}`], [null, tr("Too few followed repeaters to judge")]];

  return (
    <ViewPage title={tr("Regions")} lede={tr("Where repeaters are out of service, province by province. Few repeaters is not a fault: an area with too few of them to judge is hatched.")}>
      <div className="grid gap-10 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)] expert:gap-7">
        <Section title={byScore ? tr("Health by area") : tr("Followed repeaters in service")}
          aside={expert && <Segmented label={tr("What the map shows")} value={byScore ? "score" : "service"} onChange={(v) => setParams({ by: v === "score" ? "" : v })}
            options={[{ value: "score", label: tr("Score") }, { value: "service", label: tr("In service") }]} />}>
          <AreaMap label={byScore ? tr("Health by area") : tr("Followed repeaters in service")} current={current} onPick={pick} className="max-h-[440px]"
            areas={codes.filter((c) => areas[c].outline).map((c) => {
              const a = areas[c], t = of[c].t, few = serviceBand(t), b = byScore && !few.none ? scoreBand(a.value) : few;
              const text = !byScore ? t.followed ? `${t.up}/${t.followed}` : "–" : a.value == null || few.none ? "–" : fmt(a.value, 0);
              return { code: c, outline: a.outline!, text, fill: b.fill, ink: b.ink, hatched: b.none,
                name: `${placeName(a)} · ${!byScore ? tallyText(t) : a.value == null ? evidence("none") : few.none ? tr("Too few followed repeaters to judge") : text}` };
            })} />
          <ul aria-label={tr("Map key")} className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
            {legend.map(([v, label]) => (
              <li key={label} className="flex items-center gap-1.5">
                <ScoreSwatch value={v} />{label}
              </li>
            ))}
          </ul>
        </Section>
        <section aria-label={tr("Area detail")} aria-live="polite" className="min-w-0">
          <Place report={report} code={current} />
          {current && <Score key={current} report={report} areas={areas} code={current} />}
        </section>
      </div>
      <Section title={tr("Area by area")}>
        {/* Simple compares like with like: the provinces and Brussels, not the regions that add them up */}
        <DataTable label={tr("Area by area")} columns={columns} data={expert ? rows : rows.filter((r) => r.outline)} rowKey={(r) => r.code}
          sort={params.sort || "out"} dir={params.dir === "1" ? 1 : -1} onRow={pick}
          onSort={(key, dir) => setParams({ sort: key, dir: dir > 0 ? "1" : "" })} />
        {expert && <p className="mt-3 max-w-[90ch] text-xs text-ink-2">
          {tr("Each area gets the same score as the whole network, on its own repeaters and residents. A province borrows from its region in proportion to how little it measures: with one repeater it mostly shows its region's level, with a hundred its own. Pillars are combined by a weighted geometric mean, so a collapsed pillar is not bought back by a strong one. Traffic continuity is only scored for the whole network.")}
        </p>}
      </Section>
    </ViewPage>
  );
}
