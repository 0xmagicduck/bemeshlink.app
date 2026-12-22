// Regions: one health score per Belgian area (health.py). A province borrows from its region in
// proportion to how little it measures, and says how much it borrowed. The chosen area is in the
// address (#regions?area=be-bru): the home's area lines link to it.
import { REPORT } from "@/lib/page";
import { fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { placeName, type Report } from "@/lib/report";
import { useRoute } from "@/app/route";
import { DataTable, type Column } from "@/design/DataTable";
import { Sparkline } from "@/design/charts";
import { Section, ViewPage } from "@/design/ViewPage";
import { AreaMap } from "@/design/AreaMap";
import { ScoreSwatch, scoreBand } from "@/design/Score";
import { Note } from "@/design/States";
import { Pillars, type Pillar } from "./Pillars";

type AreaPillar = { value: number | null; ci?: [number, number] | null; n_eff?: number; history_share?: number; measured_share?: number; gamma?: number | null; direct?: number | null };
type Area = {
  name: string; parent?: string; value: number | null; ci: [number | null, number | null]; evidence: string;
  up: number; in_service: number; alert?: { baseline: number; threshold: number } | null;
  pillars: Record<string, AreaPillar>; outline?: [number, number][][]; [key: string]: unknown;
};
type Score = { method?: string; pillars?: { key: string; name: string }[]; history?: { method?: string; areas?: Record<string, number | null> }[] };
type Row = Area & { code: string; parent_name: string };

const evidence = (k: string) => ({ solid: tr("Measured"), partial: tr("Partly borrowed"), weak: tr("Mostly borrowed"), none: tr("No score") } as Record<string, string>)[k] ?? k;

function Detail({ report, areas, code }: { report: Report; areas: Record<string, Area>; code: string }) {
  const a = areas[code];
  if (!a) return <p className="text-sm text-ink-2">{tr("No area below this one.")}</p>;
  const up = a.parent && areas[a.parent] ? placeName(areas[a.parent]) : placeName(report.meta.region);
  const state = scoreBand(a.value);
  const score = report.score as Score | undefined;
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
    <>
      <h2 className="type-title text-xl">{placeName(a)}</h2>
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
    </>
  );
}

export function Regions({ report = REPORT }: { report?: Report }) {
  const { params, setParams } = useRoute();
  const areas = (report.areas || {}) as Record<string, Area>;
  const codes = Object.keys(areas);
  const current = areas[params.area] ? params.area
    : codes.filter((c) => areas[c].value != null).sort((a, b) => areas[a].value! - areas[b].value!)[0] || codes[0];
  const score = report.score as Score | undefined;
  const history = (score?.history || []).filter((h) => h.method === score?.method);
  const trend = (code: string) => history.map((h) => h.areas?.[code]).filter(Number.isFinite) as number[];
  const pick = (code: string) => setParams({ area: code });

  const rows: Row[] = codes.map((c) => ({ ...areas[c], code: c, parent_name: areas[c].parent && areas[areas[c].parent!] ? placeName(areas[areas[c].parent!]) : "" }));
  const columns: Column<Row>[] = [
    { key: "name", name: tr("Area"), value: (r) => placeName(r),
      cell: (r) => <span className="grid"><b>{placeName(r)}</b>{r.parent_name && <span className="text-xs text-ink-2">{r.parent_name}</span>}</span> },
    { key: "value", name: tr("Score"), num: true,
      cell: (r) => r.value == null ? "—" : <><ScoreSwatch value={r.value} className="mr-1.5 align-[-1px]" /><b>{fmt(r.value, 0)}</b> <span className="text-ink-2">{fmt(r.ci[0], 0)}–{fmt(r.ci[1], 0)}</span></> },
    { key: "evidence", name: tr("Evidence"), cell: (r) => evidence(r.evidence) },
    { key: "in_service", name: tr("Repeaters up"), num: true, cell: (r) => `${r.up} / ${r.in_service}` },
    { key: "trend", name: tr("Trend"), value: () => 0, cell: (r) => <Sparkline values={trend(r.code)} domain={[0, 100]} /> },
    { key: "alert", name: tr("Alert"), value: (r) => (r.alert ? 1 : 0),
      cell: (r) => r.alert ? <span className="rounded border border-critical px-1.5 text-xs">{tr`usually ${fmt(r.alert.baseline, 0)}`}</span> : "" },
  ];
  const legend: [number | null, string][] = [[75, `${tr("Healthy")} 75–100`], [55, `${tr("Degraded")} 55–74`], [35, `${tr("Impaired")} 35–54`], [0, `${tr("Critical")} 0–34`], [null, evidence("none")]];

  return (
    <ViewPage title={tr("Regions")}>
      <div className="grid gap-10 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)] expert:gap-7">
        {codes.length > 0 && (
          <Section title={tr("Health by area")}>
            <AreaMap label={tr("Health by area")} current={current} onPick={pick} className="max-h-[440px]"
              areas={codes.filter((c) => areas[c].outline).map((c) => {
                const a = areas[c], b = scoreBand(a.value), text = a.value == null ? "–" : fmt(a.value, 0);
                return { code: c, outline: a.outline!, text, fill: b.fill, ink: b.ink, hatched: b.none, name: `${placeName(a)} · ${a.value == null ? evidence("none") : text}` };
              })} />
            <ul aria-label={tr("Map key")} className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
              {legend.map(([v, label]) => (
                <li key={label} className="flex items-center gap-1.5">
                  <ScoreSwatch value={v} />{label}
                </li>
              ))}
            </ul>
          </Section>
        )}
        <section aria-label={tr("Area detail")} aria-live="polite" className="min-w-0">
          <Detail report={report} areas={areas} code={current} />
        </section>
      </div>
      <Section title={tr("Areas ranked")}>
        <DataTable label={tr("Areas ranked")} columns={columns} data={rows} rowKey={(r) => r.code}
          sort={params.sort || "value"} dir={params.dir === "1" ? 1 : -1} onRow={pick}
          onSort={(key, dir) => setParams({ sort: key, dir: dir > 0 ? "1" : "" })} />
        <p className="mt-3 max-w-[90ch] text-xs text-ink-2">
          {tr("Each area gets the same score as the whole network, on its own repeaters and residents. A province borrows from its region in proportion to how little it measures: with one repeater it mostly shows its region's level, with a hundred its own. Pillars are combined by a weighted geometric mean, so a collapsed pillar is not bought back by a strong one. Traffic continuity is only scored for the whole network.")}
        </p>
      </Section>
    </ViewPage>
  );
}
