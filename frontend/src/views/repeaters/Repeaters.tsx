// The repeaters: one precision table for both modes. Simple reads each repeater's state, place, silence,
// relays and availability; Expert adds every model column. Which ones (all, out of service, out for less
// than a day), where, the key ones only and the order live in the address:
// #repeaters?view=down&area=be-vov&key=1&q=…&scope=all&hide=retired,idle&sort=gap_h&dir=1.
import { useMemo, useState } from "react";
import { motion } from "motion/react";
import { LocateFixed } from "lucide-react";
import { REPORT } from "@/lib/page";
import { ago, compact, fmt, fmtS, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { clockOf, placeName, type Report } from "@/lib/report";
import { statusOf } from "@/lib/status";
import { areaName, availOf, every, fell, groupOf, inArea, inService, isFollowed, isOut, relayTags, searchKey, SEVERITY, tally, tallyText, type Repeater } from "@/lib/relays";
import { haversineKm, reachContext, reachProbability } from "@/lib/logic/models.js";
import { useRoute } from "@/app/route";
import { ViewPage } from "@/design/ViewPage";
import { DataTable, type Column } from "@/design/DataTable";
import { Tag } from "@/design/List";
import { Chips, FilterBar, FilterChip, SearchField, SelectField } from "@/design/FilterBar";
import { Button } from "@/design/ui/button";
import { Segmented } from "@/design/ui/toggle-group";
import { Empty } from "@/design/States";
import { Since } from "@/design/Since";
import { StatusMark } from "@/design/StatusMark";
import { ClockCell } from "@/design/ClockCell";
import { cn } from "@/design/cn";
import { useAtlas } from "@/views/map/Atlas";
import { bemeshOf, bemeshWarnings } from "@/views/node/bemesh";

type Near = { lat: number; lon: number; chance: Map<string, number> | null };

const BAR_FILL: Record<string, string> = { down: "fill-critical", "likely-down": "fill-serious", uncertain: "fill-warning" };

/** Relays per hour over 24 h, each row on its own scale: the shape shows when it relays, the figure beside it how much. */
function Bars24({ values, status }: { values?: number[] | null; status: string }) {
  if (!values?.length) return null;
  const peak = Math.max(1, ...values);
  return (
    <svg viewBox={`0 0 ${values.length * 3 - 1} 14`} preserveAspectRatio="none" aria-hidden
      className={cn("block h-3.5 w-[60px] border-b border-grid", BAR_FILL[status] || "fill-ink-2")}>
      {values.map((v, i) => v > 0 && <rect key={i} x={i * 3} y={(14 - 14 * v / peak).toFixed(1)} width="2" height={(14 * v / peak).toFixed(1)} />)}
    </svg>
  );
}

// a few hundred rows draw at once; past that only the rows in view are in the DOM (phones, the national list)
const VIRTUAL_FROM = 200;

// the chips, and the order of the list: the followed ones with the problems first, then the rarely heard
const GROUPS = ["down", "uncertain", "up", "idle", "rare", "retired"];
const rankOf = (n: Repeater) => GROUPS.indexOf(groupOf(n));

function columns(expert: boolean, near: Near | null, report: Report): Column<Repeater>[] {
  const now = report.meta.generated;
  const cols: Column<Repeater>[] = [
    // on a phone the mark moves into the name's cell: the pinned column then says who and how it is
    { key: "status", name: tr("State"), className: "max-sm:hidden", value: (r) => SEVERITY[r.status] ?? 9,
      cell: (r) => <span className="whitespace-nowrap" data-s={r.status}><StatusMark status={r.status} size={14} decorative /><span className="ml-1.5">{statusOf(r.status).label}</span></span> },
    { key: "name", name: tr("Repeater"), open: true, className: "sm:min-w-56", value: (r) => r.name.toLowerCase(),
      cell: (r) => {
        const b = bemeshOf(r.pk);
        return (
          <span className="max-sm:relative max-sm:block max-sm:pl-5">
            <span className="absolute top-[3px] left-0 sm:hidden"><StatusMark status={r.status} size={14} /></span>
            <motion.b layoutId={`node-${r.pk}`} className="inline-block font-semibold">{r.name}</motion.b>
            <span className="block text-xs text-ink-2 sm:hidden">{areaName(r.area, report.areas)}</span>
            {expert && <span className="ml-1.5 font-key text-xs text-ink-2 max-sm:hidden">{r.pk.slice(0, 8)}</span>}
            {expert && !!r.articulation && <Tag className="ml-1.5" title={tr("cut vertex: its failure isolates part of the mesh")}>{tr("cut")}</Tag>}
            {expert && String(r.id_source ?? "").startsWith("seed") && <Tag className="ml-1.5" title={tr("identity from the analyzer directory, no advert decoded yet")}>{tr("seed")}</Tag>}
            {relayTags(r).map(([label, title]) => <Tag key={label} className="ml-1.5 max-sm:ml-0 max-sm:mr-1" title={title}>{label}</Tag>)}
            {expert && b?.state === "warn" && <Tag className="ml-1.5 max-sm:ml-0" title={tr`#BEmesh check, to fix: ${bemeshWarnings(b).join(", ")}`}>#BEmesh</Tag>}
          </span>
        );
      } },
    { key: "area", name: tr("Area"), className: "max-sm:hidden", value: (r) => areaName(r.area, report.areas) || null, cell: (r) => areaName(r.area, report.areas) || "—" },
    { key: "gap_h", name: tr("Last heard"), num: true, cell: (r) => (r.silent_since ? <Since ts={r.silent_since} now={now} as="duration" /> : ago(r.gap_h)), title: tr("Time since its last sign of life: a relayed packet or an advert") },
    { key: "relays_24h", name: tr("Relays, 24 h"), num: true, className: expert ? "" : "max-sm:hidden",
      cell: (r) => <span className="inline-flex items-baseline justify-end gap-2"><span className="max-sm:hidden"><Bars24 values={r.spark} status={r.status} /></span><span className="min-w-[4ch]">{compact(r.relays_24h)}</span></span> },
    { key: "up7", name: tr("Up 7 d"), num: true, cell: (r) => availOf(r, r.up7), value: (r) => r.up7 ?? -1, title: tr("Share of the last 7 days the repeater was in service; collector gaps are left out") },
  ];
  // Expert also reads the pace, the last hour and every model column
  if (expert) {
    cols.splice(4, 0, { key: "last_relay", name: tr("Last relay"), num: true, cell: (r) => (r.last_relay ? <Since ts={r.last_relay} now={now} as="duration" /> : "—"), title: tr("Time since the last relayed packet") });
    cols.splice(5, 0, { key: "rate_h", name: tr("Usual pace"), num: true, cell: (r) => every(r.rate_h) || "—", value: (r) => r.rate_h ?? -1, title: tr("Usual interval between two relays, from its own history") });
    cols.splice(7, 0, { key: "relays_1h", name: tr("1 h"), num: true, cell: (r) => fmt(r.relays_1h, 0), title: tr("Relays in the last hour") });
    cols.splice(2, 0, { key: "p_alive", name: tr("P(alive)"), num: true, cell: (r) => fmt(r.p_alive, 2), title: tr("Posterior probability the repeater is working, from its own burstiness and the activity of the observers that usually hear it") });
    const n = (r: Repeater, k: string) => r[k] as number | null | undefined;
    cols.push(
      { key: "observers", name: tr("Seen by"), num: true, title: tr("Distinct observers that captured its relays") },
      { key: "radio_margin_db", name: tr("Margin @5 km"), num: true, cell: (r) => (n(r, "radio_margin_db") === null ? "—" : fmtS(n(r, "radio_margin_db"), 1) + " dB"), title: tr("Debiased expected SNR margin over the demod floor for an average receiver 5 km away") },
      { key: "range50_km", name: tr("Range 50%"), num: true, cell: (r) => (n(r, "range50_km") == null ? "—" : fmt(n(r, "range50_km"), 1) + " km"), title: tr("Distance at which a link to an average node works with probability 50% (censored radio model)") },
      { key: "naive_snr", name: tr("Observer SNR"), num: true, cell: (r) => (n(r, "naive_snr") === null ? "—" : fmt(n(r, "naive_snr"), 1) + " dB"), title: tr("Median SNR at the observers that heard it directly — what an analyzer shows") },
      { key: "degree", name: tr("Links"), num: true },
      { key: "betweenness", name: tr("Centrality"), num: true, cell: (r) => fmt(n(r, "betweenness")! * 100, 1) },
      { key: "duty_1h", name: tr("TX duty 1 h"), num: true, cell: (r) => pct(n(r, "duty_1h"), 2), title: tr("Observed lower bound of transmit airtime share") },
      { key: "clock", name: tr("Clock"), cell: (r) => <ClockCell clock={clockOf(r.pk)} />, title: tr("From the time signed in its adverts over the last 7 days (observer clocks calibrated). Hover for the detail."),
        value: (r) => { const c = clockOf(r.pk); return c ? ["ok", "drift", "reset", "wrong", "unset"].indexOf(c.category) * 1e10 + Math.abs(c.offset_s ?? 0) : -1; } },
    );
  }
  if (near) {
    const km = (r: Repeater) => (Number.isFinite(r.lat) && Number.isFinite(r.lon) ? haversineKm(near.lat, near.lon, r.lat, r.lon) as number : null);
    cols.splice(2, 0, { key: "km", name: tr("Distance"), num: true, value: km, cell: (r) => (km(r) === null ? "—" : `${fmt(km(r), 1)} km`), title: tr("Straight-line distance from your position") });
    if (near.chance) cols.splice(3, 0, { key: "chance", name: tr("Chance from here"), num: true, value: (r) => near.chance!.get(r.pk) ?? null,
      cell: (r) => pct(near.chance!.get(r.pk)), title: tr("Chance that a handheld in the street at your position reaches this repeater, from the radio model") });
  }
  return cols;
}

export function Repeaters({ report = REPORT }: { report?: Report }) {
  const { mode, params: P, setParams, openNode } = useRoute();
  const atlas = useAtlas();
  const expert = mode === "expert";
  // "Near me": the reader's position and the radio model's chance from there; like the reach check it
  // stays in this browser, out of the address
  const [near, setNear] = useState<Near | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  // the box keeps what is typed (a space included), the address keeps it trimmed
  const [text, setText] = useState(P.q || "");
  const nodes = report.nodes as Repeater[];

  const areas = report.areas, now = report.meta.generated;
  const view = P.view === "down" || P.view === "new" ? P.view : "all";
  // what is no longer heard waits behind its chip, unless it is searched by name; hide= in the address says otherwise (hide=none shows everything)
  const usual = P.q ? "" : "retired";
  const hidden = new Set((P.hide ?? usual).split(",").map((x) => (x === "likely-down" ? "down" : x)).filter((x) => GROUPS.includes(x)));
  const q = searchKey((P.q || "").trim());
  const scope = expert && P.scope === "all" ? "all" : "region";
  const sum = tally(nodes);
  // the key ones as the home counts them (summary.py): the top quarter of what is in service, by importance
  const keyFrom = useMemo(() => { const w = nodes.filter(inService).map((n) => n.importance).sort((a, b) => a - b); return w[Math.floor((w.length - 1) * 3 / 4)] ?? 0; }, [nodes]);
  const pool = useMemo(() => nodes.filter((n) => (scope === "all" || n.region) && (!q || searchKey(n.name).includes(q) || n.pk.startsWith(q))
    && (!P.area || inArea(n, P.area, areas)) && (!P.key || isFollowed(n) && n.importance >= keyFrom)), [nodes, scope, q, P.area, P.key, keyFrom, areas]);
  const out = pool.filter((n) => isOut(n) && n.region), fresh = (n: Repeater) => now - fell(n, now) < 86400;
  const sure = out.filter(isFollowed), unsure = out.filter((n) => !isFollowed(n));
  const rows = useMemo(() => view === "all"
    ? pool.filter((n) => !hidden.has(groupOf(n))).sort((a, b) => rankOf(a) - rankOf(b) || (rankOf(a) ? b.importance - a.importance : fell(b, now) - fell(a, now)))
    : (P.rare ? out : sure).filter((n) => view === "down" || fresh(n)).sort((a, b) => fell(b, now) - fell(a, now)), [pool, P.hide, usual, P.rare, view, now]);
  const more = view === "down" ? unsure.length : unsure.filter(fresh).length;
  const count: Record<string, number> = {};
  for (const n of pool) count[groupOf(n)] = (count[groupOf(n)] || 0) + 1;
  const cols = useMemo(() => columns(expert, near, report), [expert, near, report]);

  const toggle = (s: string) => {
    hidden.has(s) ? hidden.delete(s) : hidden.add(s);
    const hide = [...hidden].join(",");
    setParams({ hide: hide === usual ? "" : hide || "none" });
  };
  const clear = () => { setText(""); setParams({ q: "", area: "", key: "", view: "", hide: "", rare: "" }); };
  const locate = () => {
    if (near) { setNear(null); setParams({ sort: "", dir: "" }); return; }
    if (!navigator.geolocation) { setMessage(tr("This browser cannot give your position.")); return; }
    setMessage(tr("Looking for your position…"));
    navigator.geolocation.getCurrentPosition((pos) => {
      const { latitude: lat, longitude: lon } = pos.coords;
      const R = reachContext((report as { planner?: unknown }).planner, (report as { coverage?: unknown }).coverage) as { nodes: { pk: string }[] } | null;
      let chance: Map<string, number> | null = null;
      if (R) {
        chance = new Map(R.nodes.map((n) => [n.pk, 0]));
        for (const b of (reachProbability(R, lat, lon, "street", 5, Infinity) as { best: { pk: string; p: number }[] }).best) chance.set(b.pk, b.p);
      }
      setMessage(null);
      setNear({ lat, lon, chance });
      atlas?.atlas()?.center(lat, lon, 11);
      setParams({ sort: "km", dir: "1" });
    }, () => setMessage(tr("Your position is not available (permission refused or no signal).")),
    { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
  };

  // regions, each with its provinces under it: the codes the home and the regions link with
  const parents = Object.keys(areas || {}).filter((c) => !Object.keys(areas!).includes(String((areas![c] as { parent?: string }).parent)));
  const place = (c: string, deep = false) => <option key={c} value={c}>{(deep ? "\u2003" : "") + areaName(c, areas)}</option>;
  return (
    <ViewPage title={tr("Repeaters")} lede={tallyText(sum)}>
      <div>
      <FilterBar status={message || <>
          {rows.length === 1 ? tr("1 repeater") : tr`${fmt(rows.length, 0)} repeaters`}{view === "new" && " · " + tr("Out for under 24 h").toLowerCase()}
          {view !== "all" && more > 0 && !P.rare && <>{" · "}{more === 1 ? tr("one more is silent, but heard too rarely to be sure") : tr`${fmt(more, 0)} more are silent, but heard too rarely to be sure`}{" "}
            <button type="button" onClick={() => setParams({ rare: 1 })} className="underline max-sm:min-h-11">{tr("Show them too")}</button></>}
        </>} chips={<>
        <div className="flex">
          <Segmented label={tr("Which repeaters")} value={view} onChange={(v) => setParams({ view: v === "all" ? "" : v })} className="max-w-full max-sm:grow max-sm:[&>*]:min-h-11 max-sm:[&>*]:h-auto max-sm:[&>*]:flex-1 max-sm:[&>*]:px-1.5" options={[
            { value: "all", label: tr("All") },
            { value: "down", label: <>{tr("Out of service")} <span className="ml-0.5 font-normal tabular-nums">{sure.length}</span></> },
            { value: "new", label: <>{tr("Recently out")} <span className="ml-0.5 font-normal tabular-nums">{sure.filter(fresh).length}</span></> }]} />
        </div>
        <div className="flex flex-wrap gap-2 max-sm:gap-1.5 [&>div]:contents">
          {view === "all" && <Chips label={tr("Show repeaters by state")}>
            {GROUPS.filter((g) => count[g] || hidden.has(g)).map((g) => (
              <FilterChip key={g} on={!hidden.has(g)} onToggle={() => toggle(g)} mark={g !== "rare" && <StatusMark status={g} size={14} decorative />} count={count[g] || 0}>
                {g === "rare" ? tr("Rarely heard") : g === "down" ? tr("Out of service") : statusOf(g).label}</FilterChip>
            ))}
          </Chips>}
          <Button aria-pressed={!!P.key} title={tr("The quarter of the repeaters that carry the most of the network")} onClick={() => setParams({ key: P.key ? "" : 1 })}
            className="h-8 max-sm:h-10 aria-pressed:bg-ink aria-pressed:text-page">{tr("Key repeaters only")}</Button>
        </div></>}>
        <SearchField label={tr("Filter repeaters")} className="max-sm:basis-full" placeholder={tr("Filter by name or key prefix…")} value={text}
          onChange={(e) => { setText(e.target.value); setParams({ q: e.target.value.trim() }); }} />
        {parents.length > 0 && (
          <SelectField label={tr("Area")} className="max-sm:basis-32" value={P.area || ""} onChange={(e) => setParams({ area: e.target.value })}>
            <option value="">{placeName(report.meta.region)}</option>
            {parents.flatMap((c) => [place(c), ...Object.keys(areas!).filter((k) => (areas![k] as { parent?: string }).parent === c).map((k) => place(k, true))])}
          </SelectField>
        )}
        {expert && (
          <SelectField label={tr("Scope")} value={scope} onChange={(e) => setParams({ scope: e.target.value === "all" ? "all" : "" })}>
            <option value="region">{tr("Region only")}</option>
            <option value="all">{tr("Region + neighbours")}</option>
          </SelectField>
        )}
        <Button aria-pressed={!!near} onClick={locate} className="max-sm:h-11 aria-pressed:bg-ink aria-pressed:text-page"><LocateFixed size={16} aria-hidden />{tr("Near me")}</Button>
      </FilterBar>
      {rows.length ? (
        <DataTable label={tr("Repeaters, problems first")} columns={cols} data={rows} rowKey={(r) => r.pk} virtual={rows.length > VIRTUAL_FROM}
          sort={P.sort} dir={P.dir === "1" ? 1 : -1} onSort={(k, d) => setParams({ sort: k, dir: d > 0 ? "1" : "" })} onRow={(pk) => openNode(pk)} />
      ) : view !== "all" && !q && !P.key ? <Empty good title={view === "new" ? tr("No followed repeater went silent in the last 24 hours.") : tr("No followed repeater is out of service here.")}
        action={<Button onClick={clear}>{tr("Show all repeaters")}</Button>} />
        : <Empty title={tr("No repeater matches these filters.")} action={<Button onClick={clear}>{tr("Clear the filters")}</Button>} />}
      </div>
    </ViewPage>
  );
}
