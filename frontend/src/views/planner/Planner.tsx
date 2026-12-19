// The planner (was web/js/65-planner.js): where a new repeater or observer would help most. The
// published lists come from planner.py; a click on the map (or typed coordinates) scores a repeater
// there with planSite (lib/logic/models.js), the same evaluation, checked against Python by
// tests/test_planner.py.
import { useEffect, useMemo, useState } from "react";
import { REPORT } from "@/lib/page";
import { tr } from "@/lib/i18n";
import { fmt, fmtS, pct } from "@/lib/format";
import { nameOf, type Report } from "@/lib/report";
import { elevation, planContext, planSite } from "@/lib/logic/models.js";
import { regionEdge } from "@/lib/engines/minimap";
import { esc, tipRow } from "@/lib/engines/shared";
import { useRoute } from "@/app/route";
import { Kpis, Section, ViewPage } from "@/design/ViewPage";
import { DataTable } from "@/design/DataTable";
import { useMiniMap, type MiniFeature } from "@/design/MiniMap";
import { Button } from "@/design/ui/button";
import { Cap } from "@/views/radio/charts";

type Near = { name: string; km: number; dir: string } | null;
type Site = { lat: number; lon: number; near?: Near; p_connected: number; coverage_people?: number | null; people_50?: number; coverage_km2: number;
  resilience: number; exposed_fixed: number; joined_main: number; second_neighbour: number; expected_links: number; n_links: number;
  offset_p50_db?: number | null; offset_p90_db?: number | null; links?: [string, number, number][];
  after?: { exposed: number; in_main: number; expected_coverage_km2: number; expected_people?: number | null } };
type Gains = Pick<Site, "resilience" | "exposed_fixed" | "joined_main" | "second_neighbour" | "coverage_people" | "coverage_km2">;
type ObserverSite = { lat: number; lon: number; near?: Near; repeaters: string[] };
type Upgrade = Omit<Site, "lat" | "lon"> & { pk: string; name: string; tx: number; score: number; new_links: [string, number, number][] };
type Plan = { ok: boolean; reason?: string; unit?: string; sigma_db: number; terrain?: unknown; blind: Record<string, number>;
  assumptions: { p_join: number; new_node_offset_db: number; companion_offset_db: number; coverage_floor: number; upgrade_db: number; grid_km: number; blind_observers: number };
  grid: { step_km: number; kx: number; ky: number }; base: { exposed: number; in_main: number; two_neighbours: number };
  coverage: { cells: [number, number, number][]; share_50: number; expected_km2: number; area_km2: number; people_share_50: number; people_expected: number; people_total: number };
  evidence_edges?: [string, string][]; greedy: Site[]; sites: Record<"balanced" | "resilience" | "coverage", Site[]>; observer_sites: ObserverSite[];
  upgrades: Upgrade[]; population?: { dataset: string; license: string } };
type Ctx = { nodes: { pk: string; lat: number; lon: number; tx: number; rx: number; region: boolean }[]; base: { main: Set<string>; exposed: Set<string> } };
type Objective = "greedy" | "balanced" | "resilience" | "coverage" | "observer";
type Chosen = { kind: "site"; s: Site; title: string } | { kind: "observer"; s: ObserverSite; title: string };

const OBJECTIVES: Objective[] = ["greedy", "balanced", "resilience", "coverage", "observer"];
const OBJECTIVE_NAME: Record<Objective, () => string> = {
  greedy: () => tr("Deployment plan"), balanced: () => tr("Balanced"), resilience: () => tr("Resilience"), coverage: () => tr("Coverage"), observer: () => tr("Observer sites"),
};
const OFFSETS: [string, () => string][] = [["-10", () => tr("Window / street level (−10 dB)")], ["0", () => tr("Average rooftop (0 dB)")],
  ["6", () => tr("High roof, good antenna (+6 dB)")], ["12", () => tr("Tower or hilltop (+12 dB)")]];

const where = (nr?: Near) => (nr ? tr`${fmt(nr.km, 1)} km ${nr.dir} of ${nr.name}` : "");
const siteDb = (v?: number | null) => (v === null || v === undefined ? tr("more than +20 dB") : v <= -10 ? tr("−10 dB or less (window, street level)") : `${fmtS(v, 0)} dB`);
const listOf = (P: Plan, key: Objective) => key === "greedy" ? P.greedy : key === "observer" ? P.observer_sites : P.sites[key] || [];
const titleOf = (key: Objective, i: number) => ({
  greedy: () => tr`Step ${i + 1} of the plan`, balanced: () => tr`Balanced site #${i + 1}`, resilience: () => tr`Resilience site #${i + 1}`,
  coverage: () => tr`Coverage site #${i + 1}`, observer: () => tr`Observer site #${i + 1}`,
})[key]();
const pickOf = (P: Plan, key: Objective, i: number): Chosen | null => {
  const s = listOf(P, key)[i];
  if (!s) return null;
  return key === "observer" ? { kind: "observer", s: s as ObserverSite, title: titleOf(key, i) } : { kind: "site", s: s as Site, title: titleOf(key, i) };
};

function Kv({ k, v }: { k: string; v: React.ReactNode }) {
  return <div className="flex justify-between gap-4 border-b border-grid py-1"><dt className="text-ink-2">{k}</dt><dd className="tabular-nums">{v}</dd></div>;
}

function SiteCard({ pick, P }: { pick: Chosen; P: Plan }) {
  const { openNode } = useRoute();
  const A = P.assumptions;
  if (pick.kind === "observer") {
    const s = pick.s;
    return (
      <>
        <h3 className="type-title text-base">{pick.title}</h3>
        <p className="text-xs text-ink-2">{where(s.near)}</p>
        <p className="mt-2">{tr`An observer here would hear ${s.repeaters.length} repeaters currently heard by at most ${A.blind_observers} observers.`}</p>
        <ul className="mt-2 grid gap-1">
          {s.repeaters.map((pk) => (
            <li key={pk}><button type="button" onClick={() => openNode(pk)} className="rounded border border-[var(--rule-2)] px-1.5 py-0.5 text-xs hover:border-ink max-sm:min-h-11">{nameOf(pk)}</button>
              {" "}<span className="text-xs text-ink-2">{tr`(${P.blind[pk]} observers now)`}</span></li>
          ))}
        </ul>
      </>
    );
  }
  const s = pick.s, height = elevation(P.terrain, s.lat, s.lon) as number | null, links = s.links || [];
  return (
    <>
      <h3 className="type-title text-base">{pick.title}</h3>
      <p className="text-xs text-ink-2">{where(s.near)} · <span className="[font-family:var(--mono)]">{fmt(s.lat, 5)}, {fmt(s.lon, 5)}</span>{height === null ? "" : ` · ${fmt(height, 0)} m`}</p>
      <dl className="mt-2 text-sm">
        <Kv k={tr("P(joins the main mesh)")} v={pct(s.p_connected)} />
        {s.coverage_people != null && <Kv k={tr("Residents gained (expected)")} v={fmt(s.coverage_people, 0)} />}
        {s.coverage_people != null && s.people_50! > 0 && <Kv k={tr("Residents brought above 50%")} v={fmt(s.people_50, 0)} />}
        <Kv k={tr("Handheld coverage gained")} v={`${fmt(s.coverage_km2, 1)} km²`} />
        <Kv k={tr("Resilience gain")} v={fmt(s.resilience, 1)} />
        <Kv k={tr("Repeaters taken off a single point of failure")} v={fmt(s.exposed_fixed, 1)} />
        <Kv k={tr("Repeaters joined to the main mesh")} v={fmt(s.joined_main, 1)} />
        <Kv k={tr("Repeaters given a second neighbour")} v={fmt(s.second_neighbour, 1)} />
        <Kv k={tr("Links expected")} v={tr`${fmt(s.expected_links, 1)} · ${s.n_links} likely`} />
        <Kv k={tr("Site quality to join with 90% probability")} v={siteDb(s.offset_p90_db)} />
      </dl>
      {s.p_connected < A.p_join && <p className="mt-2 text-xs text-ink-2">{tr`Less likely than not to join the main mesh from an average site: aim for ${siteDb(s.offset_p50_db)}.`}</p>}
      {links.length ? (
        <table className="mt-3 w-full border-collapse text-xs">
          <thead><tr className="border-b border-ink"><th className="py-1 text-left font-semibold">{tr("Predicted link")}</th><th className="text-right font-semibold">P</th><th className="text-right font-semibold">km</th></tr></thead>
          <tbody>{links.slice(0, 10).map(([pk, p, d]) => (
            <tr key={pk} className="border-b border-grid"><td className="py-1">{nameOf(pk)}</td><td className="text-right tabular-nums">{pct(p)}</td><td className="text-right tabular-nums">{fmt(d, 1)}</td></tr>
          ))}</tbody>
        </table>
      ) : <p className="mt-3 text-xs text-ink-2">{tr("No link with a chance of at least 5%.")}</p>}
    </>
  );
}

function PlannerBody({ report, P }: { report: Report; P: Plan }) {
  const { params, setParams, openNode } = useRoute();
  const A = P.assumptions, gr = P.grid, reg = report.meta.region as { lat: number; lon: number; radius_km: number };
  const live = useMemo(() => report.edges.filter((e) => e.live).map((e) => [e.a, e.b] as [string, string]), [report]);
  const C = useMemo(() => planContext(P, live) as Ctx, [P, live]);
  const pos = useMemo(() => new Map(C.nodes.map((n) => [n.pk, [n.lat, n.lon] as [number, number]])), [C]);
  const objective = (OBJECTIVES as string[]).includes(params.obj) ? params.obj as Objective : "greedy";
  const [pick, setPick] = useState<Chosen | null>(() => pickOf(P, objective, 0));
  const configured = String(A.new_node_offset_db);
  const offsets = OFFSETS.some(([v]) => v === configured) ? OFFSETS : [...OFFSETS, [configured, () => tr`Configured site (${fmtS(A.new_node_offset_db)} dB)`] as [string, () => string]];
  const [offset, setOffset] = useState(configured);
  const [coords, setCoords] = useState({ lat: String(reg.lat), lon: String(reg.lon) });
  const [layers, setLayers] = useState({ coverage: true, terrain: false });

  const choose = (key: Objective, i = 0) => {
    setParams({ obj: key === "greedy" ? "" : key });
    setPick(pickOf(P, key, i));
  };
  const testSite = (lat: number, lon: number) => {
    setCoords({ lat: lat.toFixed(5), lon: lon.toFixed(5) });
    const label = offsets.find(([v]) => v === offset)![1]();
    setPick({ kind: "site", s: planSite(C, lat, lon, Number(offset)) as Site, title: tr`Site simulation · ${label}` });
  };
  const [box, map] = useMiniMap({
    region: reg, className: "h-[min(62vh,560px)]",
    onPoint: testSite,
    onFeature: (id) => {
      if (id.startsWith("site:")) setPick(pickOf(P, objective, Number(id.slice(5))));
      else openNode(id);
    },
  });

  // groups stack in the order first set: coverage, the region's edge, links, repeaters, the selection, the sites
  useEffect(() => {
    if (!map) return;
    const dlat = gr.step_km / 2 / gr.ky, dlon = gr.step_km / 2 / gr.kx;
    map.set("coverage", layers.coverage ? P.coverage.cells.filter(([, , p]) => p >= 0.02).map(([la, lo, p]): MiniFeature =>
      ({ type: "box", south: la - dlat, west: lo - dlon, north: la + dlat, east: lo + dlon, fill: "--good", fillOpacity: 0.55 * p })) : []);
    map.image("terrain", layers.terrain ? P.terrain : null);
  }, [map, P, gr, layers]);
  useEffect(() => {
    if (!map) return;
    map.set("region", regionEdge({ lat: reg.lat, lon: reg.lon, radius_km: reg.radius_km }, { color: "--s1", width: 1.2, dash: [3, 3] }) as MiniFeature[]);
    const line = (u: string, v: string, dash?: number[]): MiniFeature[] => pos.has(u) && pos.has(v)
      ? [{ type: "line", path: [pos.get(u)!, pos.get(v)!], color: "--ink-2", width: 1, opacity: 0.35, dash }] : [];
    map.set("links", [...live.flatMap(([u, v]) => line(u, v)), ...(P.evidence_edges || []).flatMap(([u, v]) => line(u, v, [2, 4]))]);
    const { main, exposed } = C.base;
    map.set("nodes", C.nodes.map((n): MiniFeature => {
      const state = !n.region ? null : !main.has(n.pk) ? tr("outside the main mesh") : exposed.has(n.pk) ? tr("hangs on one repeater") : tr("well connected");
      return { type: "point", lat: n.lat, lon: n.lon, id: n.pk, radius: n.region ? 4.5 : 3, color: "--surface", weight: 1, fillOpacity: n.region ? 0.95 : 0.6,
        fill: !n.region ? "--ink-2" : !main.has(n.pk) ? "--critical" : exposed.has(n.pk) ? "--warning" : "--good",
        tip: `<b>${esc(nameOf(n.pk))}</b>${tipRow(tr("Transmit effect"), fmtS(n.tx, 1) + " dB")}${tipRow(tr("Receive effect"), fmtS(n.rx, 1) + " dB")}${state ? tipRow(tr("State"), esc(state)) : ""}` };
    }));
    map.fit();
  }, [map, C, P, pos, live, reg]);
  useEffect(() => {
    if (!map) return;
    if (!pick) { map.set("pick", []); return; }
    const s = pick.s;
    map.set("pick", pick.kind === "observer"
      ? pick.s.repeaters.filter((pk) => pos.has(pk)).map((pk): MiniFeature => ({ type: "line", path: [[s.lat, s.lon], pos.get(pk)!], color: "--s3", width: 2, dash: [2.5, 2] }))
      : [...(pick.s.links || []).filter(([pk]) => pos.has(pk)).map(([pk, p]): MiniFeature => {
        const w = 1 + 2.5 * p;
        return { type: "line", path: [[s.lat, s.lon], pos.get(pk)!], color: "--s1", width: w, opacity: 0.85, dash: [5 / w, 4 / w] };
      }), { type: "point", lat: s.lat, lon: s.lon, radius: 9, color: "--s1", weight: 2.5, fillOpacity: 0 }]);
  }, [map, pick, pos]);
  useEffect(() => {
    if (!map) return;
    map.set("sites", listOf(P, objective).map((s, i): MiniFeature => ({ type: "point", lat: s.lat, lon: s.lon, id: `site:${i}`, tip: esc(titleOf(objective, i)),
      pin: { text: String(i + 1), color: objective === "observer" ? "--s3" : objective === "greedy" ? "--s2" : "--s1", square: objective === "observer" } })));
  }, [map, P, objective]);

  const cov = P.coverage, nR = (P as unknown as { region_alive: string[] }).region_alive.length, ppl = P.unit === "people";
  // the fine coverage map inside the border, as on the home page; the planner's coarse grid over the circle otherwise
  const ins = (report.coverage as { inside?: { people_50: number | null; people_expected: number; residents: number } } | undefined)?.inside;
  const near = ins?.people_50 != null ? { share: ins.people_50, expected: ins.people_expected * ins.residents, total: ins.residents }
    : { share: cov.people_share_50, expected: cov.people_expected, total: cov.people_total };
  const resilienceCell = (r: Gains) => <>{fmt(r.resilience, 1)} <span className="text-ink-2">({fmt(r.exposed_fixed, 1)} / {fmt(r.joined_main, 1)} / {fmt(r.second_neighbour, 1)})</span></>;
  const coverageCell = (r: Gains) => (r.coverage_people == null ? "" : tr`${fmt(r.coverage_people, 0)} residents · `) + fmt(r.coverage_km2, 1) + " km²";
  return (
    <ViewPage title={tr("Planner")}>
      <Kpis items={[
        ppl ? { label: tr("Residents within handheld reach"), value: pct(near.share),
          note: tr`live in a cell where a handheld at street level reaches the main mesh with P ≥ 50% · expected ${fmt(near.expected, 0)} of ${fmt(near.total, 0)}` }
          : { label: tr("Handheld coverage"), value: pct(cov.share_50), note: tr`of the region with P(link) ≥ 50% · expected ${fmt(cov.expected_km2, 0)} of ${fmt(cov.area_km2, 0)} km²` },
        { label: tr("Hanging on one repeater"), value: `${P.base.exposed} / ${nR}`, note: tr("live regional repeaters in the main mesh cut off if a single repeater fails") },
        { label: tr("Outside the main mesh"), value: `${nR - P.base.in_main}`, note: tr("live regional repeaters with no path to the largest component") },
        { label: tr("A single neighbour"), value: `${nR - P.base.two_neighbours}`, note: tr("live regional repeaters with fewer than 2 live links") },
      ]} />
      <div className="grid gap-x-8 gap-y-6 lg:grid-cols-[minmax(0,2fr)_minmax(280px,1fr)]">
        <Section title={tr("Where a new repeater or observer would help most")}>
          <Cap>{tr("Green wash: chance that a handheld at street level reaches the main mesh today. Dot colours:")} <span className="text-good">●</span> {tr("well connected,")}{" "}
            <span className="text-warning">●</span> {tr("hangs on a single repeater,")} <span className="text-critical">●</span> {tr("outside the main mesh. Numbered pins: the sites ranked for the chosen objective.")}{" "}
            <b>{tr("Click anywhere on the map")}</b> {tr("to test a repeater there.")}</Cap>
          <div className="mb-2 flex flex-wrap items-center gap-2">
            {OBJECTIVES.map((key) => <Button key={key} size="sm" aria-pressed={objective === key} onClick={() => choose(key)}
              className="aria-pressed:bg-ink aria-pressed:text-page max-sm:h-11">{OBJECTIVE_NAME[key]()}</Button>)}
            <label className="ml-auto inline-flex items-center gap-2 text-xs text-ink-2">{tr("Site tested on click")}
              <select value={offset} onChange={(e) => setOffset(e.target.value)} className="h-8 rounded border border-[var(--rule-2)] bg-page px-2 text-xs text-ink max-sm:h-11">
                {offsets.map(([v, label]) => <option key={v} value={v}>{label()}</option>)}
              </select>
            </label>
          </div>
          {!!P.terrain && (
            <div className="mb-2 flex gap-4 text-xs">
              <label className="inline-flex items-center gap-1.5 max-sm:min-h-11"><input type="checkbox" checked={layers.coverage} onChange={(e) => setLayers({ ...layers, coverage: e.target.checked })} />{tr("Coverage")}</label>
              <label className="inline-flex items-center gap-1.5 max-sm:min-h-11"><input type="checkbox" checked={layers.terrain} onChange={(e) => setLayers({ ...layers, terrain: e.target.checked })} />{tr("Elevation data")}</label>
            </div>
          )}
          {box}
          <form className="mt-2 flex flex-wrap items-end gap-3 text-xs" onSubmit={(e) => {
            e.preventDefault();
            const f = e.currentTarget.elements as unknown as { lat: HTMLInputElement; lon: HTMLInputElement };
            const lat = f.lat.valueAsNumber, lon = f.lon.valueAsNumber;
            testSite(lat, lon);
            map?.center(lat, lon);
          }}>
            <label className="grid gap-1">{tr("Latitude")}<input name="lat" type="number" step="any" min={-90} max={90} required value={coords.lat}
              onChange={(e) => setCoords({ ...coords, lat: e.target.value })} className="h-8 w-32 rounded border border-[var(--rule-2)] bg-page px-2 max-sm:h-11" /></label>
            <label className="grid gap-1">{tr("Longitude")}<input name="lon" type="number" step="any" min={-180} max={180} required value={coords.lon}
              onChange={(e) => setCoords({ ...coords, lon: e.target.value })} className="h-8 w-32 rounded border border-[var(--rule-2)] bg-page px-2 max-sm:h-11" /></label>
            <Button type="submit" size="sm" className="max-sm:h-11">{tr("Test site")}</Button>
          </form>
        </Section>
        <section aria-label={tr("Selected site")} aria-live="polite" className="min-w-0 self-start border-t border-ink pt-3 text-sm">
          {pick ? <SiteCard pick={pick} P={P} />
            : <p className="text-ink-2">{objective === "observer" ? tr`Every live regional repeater is captured by more than ${A.blind_observers} observers.` : tr("No site improves this objective.")}</p>}
        </section>
      </div>
      <Section title={tr("Repeater deployment sequence")}>
        <Cap>{tr("Each step adds the best balanced site (resilience and residents newly reached), then re-scores the remaining candidates. A site is proposed when it joins the main mesh more likely than not, even with no single strong link. Resilience figures are expected values: freed dependencies, joins to the main mesh and second neighbours.")}</Cap>
        <DataTable label={tr("Repeater deployment sequence")} data={P.greedy.map((g, k) => ({ ...g, k }))} rowKey={(r) => String(r.k)} sort="k" dir={1}
          onRow={(_, r) => { choose("greedy", r.k); map?.center(r.lat, r.lon); }} columns={[
            { key: "k", name: tr("Step"), num: true, cell: (r) => r.k + 1 },
            { key: "near", name: tr("Where"), open: true, className: "min-w-44", value: (r) => r.k, cell: (r) => <>{where(r.near)}<div className="[font-family:var(--mono)] text-xs text-ink-2">{fmt(r.lat, 5)}, {fmt(r.lon, 5)}</div></> },
            { key: "p_connected", name: tr("P(joins)"), num: true, cell: (r) => pct(r.p_connected) },
            { key: "resilience", name: tr("Resilience"), num: true, cell: resilienceCell, title: tr("Expected 3 × repeaters off a single point of failure + 4 × joined to the main mesh + 1 × given a second neighbour") },
            { key: "coverage_people", name: tr("Coverage"), num: true, cell: coverageCell, value: (r) => r.coverage_people ?? r.coverage_km2 },
            { key: "offset_p90_db", name: tr("Site for 90%"), num: true, cell: (r) => siteDb(r.offset_p90_db), value: (r) => r.offset_p90_db ?? 99 },
            { key: "after", name: tr("Afterwards"), className: "min-w-64", value: (r) => r.k, cell: (r) => tr`${r.after!.exposed} hanging on one repeater · ${r.after!.in_main} in the main mesh · ${fmt(r.after!.expected_coverage_km2, 0)} km² covered`
              + (r.after!.expected_people == null ? "" : tr` · ${fmt(r.after!.expected_people, 0)} residents reached`) },
          ]} />
      </Section>
      <Section title={tr("Upgrades that pay off")}>
        <Cap>{tr("Each live regional repeater scored as if it gained the upgrade (better antenna, low-loss cable, more height): new links it would make, repeaters it would secure, handheld coverage it would add. Click a row for the repeater.")}</Cap>
        <DataTable label={tr("Upgrades that pay off")} data={P.upgrades} rowKey={(r) => r.pk} sort="score" onRow={(pk) => openNode(pk)} columns={[
          { key: "name", name: tr("Repeater"), cell: (r) => <b>{r.name}</b>, value: (r) => (r.name || "").toLowerCase() },
          { key: "tx", name: tr("Transmit effect now"), num: true, cell: (r) => fmtS(r.tx, 1) + " dB" },
          { key: "score", name: tr("Score"), num: true, cell: (r) => fmt(r.score, 2) },
          { key: "resilience", name: tr("Resilience"), num: true, cell: resilienceCell },
          { key: "coverage_people", name: tr("Coverage"), num: true, cell: coverageCell, value: (r) => r.coverage_people ?? r.coverage_km2 },
          { key: "new_links", name: tr("New links"), className: "min-w-64", value: (r) => r.new_links.length, cell: (r) => r.new_links.length
            ? <>{r.new_links.slice(0, 4).map(([pk, p], i) => <span key={pk}>{i ? ", " : ""}{nameOf(pk)} <span className="text-ink-2">{pct(p)}</span></span>)}{r.new_links.length > 4 ? ` +${r.new_links.length - 4}` : ""}</>
            : <span className="text-ink-2">{tr("none")}</span> },
        ]} />
      </Section>
      {!!P.terrain && <p className="text-xs text-ink-2">{tr("Terrain-adjusted predictions within the elevation grid.")}</p>}
      <p className="text-xs text-ink-2">
        {tr`Assumptions: a site is proposed when it joins the main mesh with P ≥ ${pct(A.p_join)}; a new repeater is ${fmtS(A.new_node_offset_db, 0)} dB vs an average node, ± ${fmt(P.sigma_db, 0)} dB for its unknown site; a handheld ${fmtS(A.companion_offset_db, 0)} dB, counted where its link has P ≥ ${pct(A.coverage_floor)}; an upgrade +${fmt(A.upgrade_db, 0)} dB; ${fmt(A.grid_km, 1)} km grid. Local obstructions and exact antenna heights still need a site visit.`
          + (P.population ? " " + tr`Residents: ${P.population.dataset} (${P.population.license}).` : "")}
      </p>
    </ViewPage>
  );
}

export function Planner({ report = REPORT }: { report?: Report }) {
  const P = report.planner as Plan | undefined;
  if (!P?.ok) {
    return <ViewPage title={tr("Planner")}><p className="text-sm text-ink-2">{tr`Planner unavailable · ${tr(P?.reason || "radio model unavailable")}`}</p></ViewPage>;
  }
  return <PlannerBody report={report} P={P} />;
}
