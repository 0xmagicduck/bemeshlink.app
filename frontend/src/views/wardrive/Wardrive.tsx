// Wardriving (report.wardrive, wardrive.py): MeshMapper and browser pings against "Can I connect
// here?". Only aggregates are published (cells, counts, residuals per repeater), never a track, a
// time or a contributor. Port of the old 65-wardrive.js; the browser client is live.ts.
import { useEffect, useId, useState, type ReactNode } from "react";
import { compact, fmt, fmtS, pct } from "@/lib/format";
import { locale, tr } from "@/lib/i18n";
import { REPORT } from "@/lib/page";
import { nameOf, placeName, type Report } from "@/lib/report";
import { esc, tipRow } from "@/lib/engines/shared";
import { regionEdge } from "@/lib/engines/minimap";
import { useRoute } from "@/app/route";
import { Kpis, Section, ViewPage } from "@/design/ViewPage";
import { DataTable, type Column } from "@/design/DataTable";
import { useMiniMap, type MiniFeature } from "@/design/MiniMap";
import { LineChart } from "@/design/charts";
import { ChartEmpty } from "@/design/charts/frame";
import { Empty } from "@/design/States";
import { TipRow } from "@/design/Tip";
import { Button } from "@/design/ui/button";
import { Cap, Legend, streetNo, Words } from "@/views/radio/charts";
import { Calibration, type Bin } from "./Calibration";
import { LiveCard } from "./LiveCard";
import { Mine } from "./Mine";
import { live, setLiveReport } from "./live";

type Score = { n?: number; log_loss: number; brier?: number; predicted: number; observed: number };
type Rep = { pk: string; name?: string; hearings: number; max_km: number; down_bias_db: number | null; down_se_db?: number | null; up_bias_db: number | null; up_se_db?: number | null };
type Survey = { cell_km: number; residents: number; squares: number; measured_squares: number; measured_share: number; targets: [number, number, number, number, string | null][] };
type Wardrive = {
  ok?: boolean; reason?: string; upload_url?: string; public_key?: string; days?: number; contributors?: number; last_ts?: number; assumed_db?: number;
  tx?: { n?: number; success?: number };
  calibration?: { fitted_offset_db?: number; se_db?: number; reason?: string; external_shift_db?: number | null };
  scores?: { model?: Score; fitted_in_sample?: Score; cross_validated?: { folds: number; model: Score; calibrated: Score } };
  reliability?: { model?: Bin[]; calibrated?: Bin[] };
  cells?: { step_m: number; rows: number[][] };
  learned?: { reason?: string; physical?: Score; learned?: Score; learned_in_sample?: Score };
  field?: { reason?: string; n_cells?: number; step_km?: number; cross_validated?: { model?: Score; corrected?: Score } };
  snr?: { hearings?: { hearings?: number; resolved?: number; ambiguous?: number; unresolved?: number }; down_bias_db?: number | null; down_se_db?: number | null; up_bias_db?: number | null; up_se_db?: number | null; repeaters?: Rep[] };
  history?: { columns: string[]; rows: (number | null)[][] };
  survey?: Survey;
};
type Learned = { device?: { links?: number; heard?: number; repeaters?: number; level_db?: { handheld?: number; external?: number } }; cv?: { device?: { applied?: boolean; gain_per_link?: number; reason?: string } } };
type Region = { lat: number; lon: number; radius_km: number; outline?: [number, number][][] };

const REASON = (): Record<string, string> => ({
  "not-configured": tr("This instance does not read wardriving uploads."),
  "no-radio-model": tr("The radio model is not available in this snapshot, so the pings cannot be compared with it."),
  "no-data": tr("No wardriving upload has been received yet."),
  "no-pings": tr("No ping in the region over the period yet."),
  error: tr("The comparison failed in this run; the uploads are kept."),
});
const CAL = (): Record<string, string> => ({
  applied: tr("applied to the coverage map and the planner"),
  "too-few-pings": tr("not applied yet: too few pings"),
  "prospective-regression": tr("not applied: on the pings that came after, it predicted worse"),
  "no-gain": tr("not applied: it does not predict the squares left out better"),
  "one-fold": tr("not applied: the pings all fall in one group of squares and cannot be checked against others"),
  disabled: tr("not applied: switched off in the configuration"),
});
export const LEARN = (): Record<string, string> => ({
  applied: tr("applied: it predicts the squares left out better"),
  "too-few-pings": tr("waiting: too few pings to judge"),
  "prospective-regression": tr("not applied: on the pings that came after, it predicted worse"),
  "no-gain": tr("not applied: it does not predict the squares left out better"),
  "one-fold": tr("waiting: the pings all fall in one group of squares and cannot be checked against others"),
  "no-held-out": tr("waiting: the street trees have no model left out of each group of squares yet (next training)"),
  unavailable: tr("no learned layer in this snapshot"),
  disabled: tr("switched off in the configuration"),
});

function CopyButton({ value }: { value: string }) {
  const [done, setDone] = useState(false);
  const copy = async () => {
    try { await navigator.clipboard.writeText(value); setDone(true); } catch { /* the text stays on screen */ }
  };
  return <Button size="sm" className="max-sm:h-11" onClick={copy}>{done ? tr("Copied") : tr("Copy")}</Button>;
}

const Url = ({ value }: { value: string }) => (
  <span className="mt-1 flex flex-wrap items-center gap-2"><code className="break-all font-mono text-xs">{value}</code><CopyButton value={value} /></span>
);

function Join({ W }: { W: Wardrive }) {
  const url = W.upload_url || "", key = W.public_key || "";
  const link = key ? `meshmapper://custom-api?url=${encodeURIComponent(url.replace(/^https:\/\//, ""))}&key=${encodeURIComponent(key)}` : "";
  return (
    <Section title={tr("Or with the MeshMapper app")}>
      <p className="max-w-[70ch] text-sm">{tr("MeshMapper (Android, iPhone) can send a copy of each upload here. Each ping tells whether a repeater answered from that spot; these answers check the coverage model and correct it.")}</p>
      <ol className="mt-3 grid max-w-[70ch] list-decimal gap-2 pl-5 text-sm">
        <li>{tr("In MeshMapper, open Settings > API Endpoints and turn on the Custom API Endpoint.")}</li>
        {link && <li>{tr("Copy this link, then tap Import from Clipboard:")} <Url value={link} /></li>}
        <li>{key ? tr("Or type the URL and the public key:") : tr("Or type the URL, with the key you were given:")} <Url value={url} />{key && <Url value={key} />}</li>
        <li>{tr("Leave Include Contact Key on, and map as usual. Every upload MeshMapper accepts is also sent here.")}</li>
        <li>{tr("Discovery pings are the most useful: each answer names the repeater and the SNR it was heard at, and the learned model trains on them directly.")}</li>
      </ol>
      <p className="mt-3 max-w-[70ch] text-xs text-ink-2">{tr("The app forwards an upload only after meshmapper.net accepts it, so you have to be inside an active MeshMapper region. Positions stay on the server: this page only shows squares of a few hundred metres, without times or names. Offline sessions can be imported from the JSON export.")} {tr("Measurements appear on this page the next morning, never the same day, so that nobody can follow a drive as it happens.")}</p>
    </Section>
  );
}

const scoreCols = (first: string, brier: boolean): Column<{ k: string; s: Score }>[] => [
  { key: "k", name: first, cell: (r) => r.k },
  { key: "n", name: tr("Pings"), num: true, cell: (r) => compact(r.s.n), value: (r) => r.s.n },
  { key: "log_loss", name: tr("Log loss"), num: true, cell: (r) => fmt(r.s.log_loss, 3, 3), value: (r) => r.s.log_loss },
  ...(brier ? [{ key: "brier", name: tr("Brier"), num: true, cell: (r: { s: Score }) => fmt(r.s.brier, 3, 3), value: (r: { s: Score }) => r.s.brier }] : []),
  { key: "predicted", name: tr("Predicted"), num: true, cell: (r) => pct(r.s.predicted), value: (r) => r.s.predicted },
  { key: "observed", name: tr("Answered"), num: true, cell: (r) => pct(r.s.observed), value: (r) => r.s.observed },
];
const scoreRows = (rows: [string, Score | undefined][]) => rows.filter((r): r is [string, Score] => !!r[1]).map(([k, s]) => ({ k, s }));

// the street links the learned layer trained on (learn.py street_stage): MeshMapper discoveries
function Street({ learned }: { learned?: Learned }) {
  const dev = learned?.device, cvd = learned?.cv?.device;
  if (!dev || !dev.links) return null;
  const lv = dev.level_db || {};
  const state = cvd && cvd.applied ? tr`learned: ${fmtS(cvd.gain_per_link, 3)} nats per link on the squares left out` : streetNo(cvd?.reason);
  return (
    <p><b>{tr("Street links (discoveries)")}</b> · {tr`${compact(dev.links)} links measured from the street to ${dev.repeaters} repeaters, ${compact(dev.heard)} of them answered`} · {state} · {tr`handheld ${fmtS(lv.handheld, 1)} dB, external antenna ${fmtS(lv.external, 1)} dB over the assumed offset`}</p>
  );
}

function Learn({ W, learned }: { W: Wardrive; learned?: Learned }) {
  const L = W.learned || {}, F = W.field || {}, why = LEARN();
  return (
    <div className="grid gap-2 text-sm">
      <Street learned={learned} />
      <p><b>{tr("Learned layer for handhelds")}</b> · {why[L.reason || ""] || L.reason || "—"}</p>
      <p><b>{tr("Local correction")}</b> · {why[F.reason || ""] || F.reason || "—"}{F.n_cells ? " · " + tr`${compact(F.n_cells)} cells of ${fmt((F.step_km || 0) * 1000, 0)} m` : ""}</p>
      <DataTable label={tr("Prediction, squares left out")} columns={scoreCols(tr("Prediction, squares left out"), false)} rowKey={(r) => r.k}
        data={scoreRows([[tr("Physical model"), L.physical], [tr("With the learned layer"), L.learned],
          [tr("With the learned layer, trained on these pings (for reference)"), L.learned_in_sample],
          [tr("Before the local correction"), F.cross_validated?.model], [tr("After the local correction"), F.cross_validated?.corrected]])} />
    </div>
  );
}

// the held-out scores over time (analysis._wardrive_history): does the model get better as the pings accumulate?
function History({ W }: { W: Wardrive }) {
  const H = W.history;
  if (!H || !H.rows || H.rows.length < 2) return <ChartEmpty text={tr`History appears after the second run (${H?.rows?.length || 0} so far).`} />;
  const col = (name: string) => { const k = H.columns.indexOf(name); return H.rows.map((r) => (r[k] === null || r[k] === undefined ? null : r[k])); };
  const fx = (t: number, long?: boolean) => new Date(t * 1000).toLocaleString(locale(), long ? { dateStyle: "medium", timeStyle: "short" } : { day: "2-digit", month: "2-digit" });
  const pings = col("pings"), street = col("street_links");
  const g = [...col("street_gain")].reverse().find((v): v is number => Number.isFinite(v));
  return (
    <>
      <Legend items={[[tr("Physical model"), "var(--ink-2)"], [tr("With the learned layer"), "var(--s3)"]]} />
      <LineChart x={col("t") as number[]} height={200} yMin={0} fmtX={fx} fmtY={(v) => fmt(v, 3)}
        series={[{ name: tr("Physical model"), values: col("ll_physical"), color: "var(--ink-2)" },
          { name: tr("With the learned layer"), values: col("ll_learned"), color: "var(--s3)" }]}
        extra={(k) => <><TipRow k={tr("Pings")} v={compact(pings[k] ?? 0)} /><TipRow k={tr("Street links (discoveries)")} v={compact(street[k] ?? 0)} /></>} />
      {g !== undefined && <p className="mt-2 text-xs text-ink-2">{tr`Latest gain of the street trees on the squares left out: ${fmtS(g, 3)} nats per link.`}</p>}
    </>
  );
}

// green says "works more often than it fails", as on the coverage map (atlas.js: coverageClasses)
const fillOf = (share: number) => (share >= 0.5 ? "--good" : "--ink-2");

// a square never counts past 10 pings (wardrive.CELL_PINGS): there, only the share is right
function cellBoxes(W: Wardrive, ring: 4 | 5, lat0: number): MiniFeature[] {
  const cells = W.cells || { rows: [], step_m: 300 };
  const dlat = cells.step_m / 2 / 110574, dlon = cells.step_m / 2 / (111320 * Math.cos((lat0 * Math.PI) / 180));
  return cells.rows.map((r) => {
    const [la, lo, n, ok] = r, share = ok / n, p = r[ring];
    return {
      type: "box", south: la - dlat, west: lo - dlon, north: la + dlat, east: lo + dlon,
      color: "--ink", width: 0.6 + 2 * p, opacity: 0.12 + 0.6 * p, fill: fillOf(share), fillOpacity: 0.06 + 0.7 * share,
      tip: `<b>${esc(n >= 10 ? tr("10 pings or more") : tr`${ok} of ${n} pings answered`)}</b>${tipRow(tr("Answered"), pct(share))}${tipRow(tr("Model as assumed"), pct(r[4]))}${tipRow(tr("Corrected"), pct(r[5]))}`,
    };
  });
}

function surveyMarks(S?: Survey): MiniFeature[] {
  if (!S) return [];
  const half = S.cell_km * 500;
  return S.targets.flatMap(([la, lo, people, p]): MiniFeature[] => {
    const dy = half / 110574, dx = half / (111320 * Math.cos((la * Math.PI) / 180));
    const tip = `<b>${esc(tr("To measure"))}</b>${tipRow(tr("Residents"), compact(people))}${tipRow(tr("Predicted chance"), pct(p))}`;
    // the square is a dot from afar: a marker of fixed size keeps it in sight at every zoom
    return [
      { type: "box", south: la - dy, west: lo - dx, north: la + dy, east: lo + dx, color: "--s2", width: 1.5, dash: [3, 3], fill: "--s2", fillOpacity: 0.04, tip },
      { type: "point", lat: la, lon: lo, radius: 5, color: "--s2", weight: 1.5, fill: "--s2", fillOpacity: 0.15, tip },
    ];
  });
}

type Target = { lat: number; lon: number; residents: number; p_model: number; area: string | null; k: string };

export function WardriveView({ report = REPORT }: { report?: Report }) {
  setLiveReport(report);
  const { mode, params, setParams, openNode } = useRoute();
  const expert = mode === "expert";
  const W: Wardrive = (report as { wardrive?: Wardrive }).wardrive || { ok: false, reason: "not-configured" };
  const region = report.meta.region as unknown as Region;
  const ring = params.ring === "calibrated" ? 5 : 4;
  const [box, map] = useMiniMap({ region, className: "h-[26rem]" });
  const ringId = useId();

  // the squares are specks at the scale of the country: the map opens on them, its home button shows the rest
  useEffect(() => { if (map && W.cells?.rows.length) map.fit(W.cells.rows.map(([la, lo]) => [la, lo])); }, [map, W]);

  useEffect(() => {
    if (!map || !W.ok) return;
    map.set("edge", regionEdge(region, { color: "--ink", width: 1.2 }) as MiniFeature[]);
    map.set("cells", cellBoxes(W, ring, region.lat));
    map.set("survey", surveyMarks(W.survey));
  }, [map, W, ring, region]);

  const T = W.tx || {}, C = W.calibration || {}, S = W.scores || {}, cv = S.cross_validated;
  const days = (ts?: number) => (ts ? new Date(ts * 1000).toLocaleDateString(locale(), { day: "numeric", month: "short" }) : "—");
  const kpis: { label: ReactNode; value: ReactNode; note?: ReactNode }[] = [
    { label: tr("Pings in the region"), value: compact(T.n || 0), note: tr`over ${W.days} days · contributors: ${W.contributors} · last ${days(W.last_ts)}` },
    { label: tr("Answered by a repeater"), value: pct(T.n ? (T.success || 0) / T.n : NaN), note: S.model && tr`with a handheld ${pct(S.model.observed)}, where the model expected ${pct(S.model.predicted)}` },
  ];
  // the calibration figures: Expert mode only
  if (expert) kpis.push(
    { label: tr("Handheld in the street"), value: `${fmtS(C.fitted_offset_db, 1)} dB`,
      note: tr`fitted on the pings (± ${fmt(C.se_db, 1)} dB), against ${fmtS(W.assumed_db, 0)} dB assumed · ${CAL()[C.reason || ""] || C.reason}`
        + (C.external_shift_db != null ? " · " + tr`external antenna ${fmtS((W.assumed_db as number) + C.external_shift_db, 1)} dB` : "") },
    { label: tr("Log loss, squares left out"), value: cv ? `${fmt(cv.model.log_loss, 3)} → ${fmt(cv.calibrated.log_loss, 3)}` : "—", note: tr("model as assumed → corrected") },
  );

  const N = W.snr || {}, h = N.hearings || {};
  // no error bar: the hearings only bound the figure (wardrive.py: _truncated_bias)
  const bias = (b?: number | null, se?: number | null) => (b == null ? "—" : se == null ? `${b < 60 ? "≤" : "≥"} ${fmtS(b, 1)} dB` : `${fmtS(b, 1)} ± ${fmt(se, 1)} dB`);
  const repCols: Column<Rep>[] = [
    { key: "name", name: tr("Repeater"), cell: (r) => r.name || nameOf(r.pk), value: (r) => (r.name || "").toLowerCase() },
    { key: "hearings", name: tr("Hearings"), num: true, cell: (r) => fmt(r.hearings, 0) },
    { key: "max_km", name: tr("Farthest"), num: true, cell: (r) => fmt(r.max_km, 1) + " km" },
    { key: "down_bias_db", name: tr("Down vs model"), num: true, cell: (r) => bias(r.down_bias_db, r.down_se_db), title: tr("Repeater heard by the handheld, against the model, cut-off taken into account") },
    { key: "up_bias_db", name: tr("Up vs model"), num: true, cell: (r) => bias(r.up_bias_db, r.up_se_db), title: tr("Handheld heard by the repeater (discovery, trace)") },
  ];

  // where a ping would teach the most (wardrive.survey): squares nobody measured, by residents x p (1 - p)
  const SV = W.survey, A = (report.areas || {}) as Record<string, Record<string, unknown>>;
  const targets: Target[] = SV ? SV.targets.map(([lat, lon, residents, p_model, area], k) => ({ lat, lon, residents, p_model, area, k: String(k) })) : [];
  const goTo = (t: Target) => {
    if (!map) return;
    map.center(t.lat, t.lon, 14);
    document.getElementById("wd-map")?.scrollIntoView({ block: "center" });
  };

  const reps = (
    <Section title={tr("Repeaters heard by wardrivers")}>
      <Cap>{tr("SNR heard on the ground against the SNR the model expects for a handheld at that point. A hearing is only uploaded when it decoded, so a plain average leans high: the bias is estimated with that cut-off taken into account. Down: the repeater heard by the handheld. Up: the handheld heard by the repeater (discovery and trace). Click a row for the repeater.")} {tr("≤ or ≥: the hearings only give a bound.")}</Cap>
      <DataTable label={tr("Repeaters heard by wardrivers")} columns={repCols} data={N.repeaters || []} rowKey={(r) => r.pk}
        sort={params.sort || "hearings"} dir={params.dir === "1" ? 1 : -1} onSort={(k, d) => setParams({ sort: k, dir: d > 0 ? "1" : "" })}
        onRow={(pk) => openNode(pk)}
        caption={tr`${compact(h.hearings || 0)} hearings · ${compact(h.resolved || 0)} matched to a repeater · ${compact(h.ambiguous || 0)} ambiguous · ${compact(h.unresolved || 0)} unknown. Overall: down ${bias(N.down_bias_db, N.down_se_db)}, up ${bias(N.up_bias_db, N.up_se_db)}.`} />
    </Section>
  );

  const phone = !!(W.public_key && W.upload_url);   // a browser that can measure is offered it first
  return (
    <ViewPage title={expert ? tr("Wardriving") : tr("Measure")} lede={tr("Where people went to check on the ground what the coverage map predicts.")}>
      {phone && live.available() && <LiveCard />}
      {W.ok ? <>
        <Kpis items={kpis} />
        <div className="grid gap-10 expert:gap-7 expert:lg:grid-cols-2">
          <Section title={tr("Prediction against reality, on the ground")} id="wd-map">
            <Cap>{tr("One square per place where someone tested the network from the street.")}
              {expert && <>{" "}{tr("A dark fill in a pale ring is a place the model underrates; a pale fill in a dark ring, one it overrates.")}</>}</Cap>
            {expert && <div className="mb-2 flex items-center gap-2 text-sm">
              <label htmlFor={ringId} className="text-ink-2">{tr("Ring")}</label>
              <select id={ringId} value={ring === 5 ? "calibrated" : "model"} onChange={(ev) => setParams({ ring: ev.target.value === "calibrated" ? "calibrated" : "" })}
                className="h-10 rounded border border-ink/80 bg-page px-2 text-sm max-sm:h-11">
                <option value="model">{tr("Model as assumed")}</option>
                <option value="calibrated">{tr("Model corrected by the pings")}</option>
              </select>
            </div>}
            {box}
            <ul aria-label={tr("Map key")} className="mt-2 flex flex-wrap gap-x-5 gap-y-1.5 text-xs text-ink-2">
              {[[<span key="a" className="flex gap-0.5">{[0, 0.4, 0.5, 1].map((s) => <i key={s} className="size-3" style={{ background: `color-mix(in srgb, var(${fillOf(s)}) ${6 + 70 * s}%, var(--page))` }} />)}</span>, tr("Fill: share of tests answered, green from one in two")],
                [<span key="b" className="flex gap-0.5">{[0.2, 0.7].map((o) => <i key={o} className="size-3 border-2" style={{ borderColor: `color-mix(in srgb, var(--ink) ${100 * o}%, var(--page))` }} />)}</span>, tr("Outline: predicted chance")],
                ...(SV ? [[<i key="c" className="block size-3 rounded-full border-[1.5px] border-[var(--s2)]" />, tr("To measure: nobody has yet")]] : [])]
                .map(([mark, label], i) => <li key={i} className="flex items-center gap-1.5"><span aria-hidden>{mark}</span>{label}</li>)}
            </ul>
          </Section>
          {expert && (
            <div className="contents">
              <Section title={tr("Is the predicted chance right?")}>
                <Cap>{tr("Pings grouped by predicted chance. On the dashed line, a prediction of 30% is answered 30% of the time. Corrected: each group of squares predicted from the others.")}</Cap>
                <Legend items={[[tr("Model as assumed"), "var(--ink-2)"], [tr("Corrected"), "var(--s3)"]]} />
                <Calibration model={W.reliability?.model} corrected={W.reliability?.calibrated} />
              </Section>
              <Section title={tr("Scores")}>
                <Words ids={["log_loss", "brier"]} />
                <Cap>{tr("Lower is better. Every row scores handheld pings. The first two use all of them, the correction being fitted on the same pings; the others only pings of 1.5 km squares left out of the fit.")}</Cap>
                <DataTable label={tr("Scores")} columns={scoreCols(tr("Prediction"), true)} rowKey={(r) => r.k}
                  data={scoreRows([[tr("Model as assumed"), S.model], [tr("Corrected, fitted on the same pings"), S.fitted_in_sample],
                    ...(cv ? [[tr`Model as assumed, ${cv.folds} groups of squares`, cv.model], [tr("Corrected, each group of squares predicted from the others"), cv.calibrated]] as [string, Score][] : [])])} />
              </Section>
              <Section title={tr("What the pings correct")}>
                <Cap>{tr("Each correction switches itself on once there are enough pings and it predicts the squares left out better: the learned layer for handhelds, then a local correction of what the model still gets wrong where people measured, smoothed over a few hundred metres.")}</Cap>
                <Learn W={W} learned={(report as { learned?: Learned }).learned} />
              </Section>
              <Section title={tr("Over time")}>
                <Cap>{tr("Log loss of the pings of each group of squares, predicted without them, one point an hour (one a day after a week). Lower is better: the learned layer should drop below the physical model as the pings accumulate.")}</Cap>
                <History W={W} />
              </Section>
            </div>
          )}
        </div>
        {expert && reps}
      </> : <Empty title={REASON()[W.reason || ""] || W.reason || ""} />}
      {SV && (
        <Section title={tr("Where to measure next")}>
          <Cap>{tr("Squares of 1 km where nobody has measured yet, ranked by what a ping there would teach: many residents, and a model that hesitates between yes and no. They are far enough apart not to be one town, and circled on the map above. Click a row to go there.")}</Cap>
          <p className="mb-2 text-sm">{tr`${pct(SV.measured_share, 1)} of the ${compact(SV.residents)} residents live in a square where someone has measured: ${compact(SV.measured_squares)} of ${compact(SV.squares)} inhabited squares.`}</p>
          <DataTable label={tr("Where to measure next")} data={targets} rowKey={(r) => r.k} onRow={(_, t) => goTo(t)} columns={[
            { key: "area", name: tr("Area"), cell: (r) => (r.area && A[r.area] ? placeName(A[r.area]) : "—") },
            { key: "where", name: tr("Centre of the square"), open: true, cell: (r) => `${fmt(r.lat, 4)}, ${fmt(r.lon, 4)}` },
            { key: "residents", name: tr("Residents"), num: true, cell: (r) => compact(r.residents) },
            { key: "p_model", name: tr("Predicted chance"), num: true, cell: (r) => pct(r.p_model) },
          ]} />
        </Section>
      )}
      {phone && !live.available() && <LiveCard />}
      {W.upload_url && <Join W={W} />}
      {W.upload_url && <Mine door={W.upload_url} />}
    </ViewPage>
  );
}
