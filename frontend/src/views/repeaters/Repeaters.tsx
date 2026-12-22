// The repeaters (old web/js/61-repeaters.js): one precision table for both modes. Simple reads each
// repeater's state, silence, relays and availability; Expert adds every model column. Problems sort
// first; filters, scope and sort live in the address (#repeaters?q=…&scope=all&hide=retired,idle&sort=gap_h&dir=1).
import { useMemo, useState } from "react";
import { motion } from "motion/react";
import { LocateFixed } from "lucide-react";
import { REPORT } from "@/lib/page";
import { ago, compact, fmt, fmtS, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { clockOf, type Report } from "@/lib/report";
import { STATUSES, statusOf } from "@/lib/status";
import { avail, every, searchKey, SEVERITY, type Repeater } from "@/lib/relays";
import { haversineKm, reachContext, reachProbability } from "@/lib/logic/models.js";
import { useRoute } from "@/app/route";
import { ViewPage } from "@/design/ViewPage";
import { DataTable, type Column } from "@/design/DataTable";
import { Tag } from "@/design/List";
import { Chips, FilterBar, FilterChip, SearchField, SelectField } from "@/design/FilterBar";
import { Button } from "@/design/ui/button";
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

function columns(expert: boolean, near: Near | null): Column<Repeater>[] {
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
            <span className="ml-1.5 font-key text-xs text-ink-2 max-sm:hidden">{r.pk.slice(0, 8)}</span>
            {expert && !!r.articulation && <Tag className="ml-1.5" title={tr("cut vertex: its failure isolates part of the mesh")}>{tr("cut")}</Tag>}
            {expert && String(r.id_source ?? "").startsWith("seed") && <Tag className="ml-1.5" title={tr("identity from the analyzer directory, no advert decoded yet")}>{tr("seed")}</Tag>}
            {b?.state === "warn" && <Tag className="ml-1.5 max-sm:ml-0" title={tr`#BEmesh check, to fix: ${bemeshWarnings(b).join(", ")}`}>#BEmesh</Tag>}
          </span>
        );
      } },
    { key: "gap_h", name: tr("Last relay"), num: true, cell: (r) => ago(r.gap_h), title: tr("Time since the last relayed packet") },
    { key: "relays_24h", name: tr("Relays, 24 h"), num: true,
      cell: (r) => <span className="inline-flex items-baseline justify-end gap-2"><Bars24 values={r.spark} status={r.status} /><span className="min-w-[4ch]">{compact(r.relays_24h)}</span></span> },
    { key: "up7", name: tr("Up 7 d"), num: true, cell: (r) => avail(r.up7), value: (r) => r.up7 ?? -1, title: tr("Share of the last 7 days the repeater was in service; collector gaps are left out") },
  ];
  // Expert also reads the pace, the last hour and every model column
  if (expert) {
    cols.splice(3, 0, { key: "rate_h", name: tr("Usual pace"), num: true, cell: (r) => every(r.rate_h) || "—", value: (r) => r.rate_h ?? -1, title: tr("Usual interval between two relays, from its own history") });
    cols.splice(5, 0, { key: "relays_1h", name: tr("1 h"), num: true, cell: (r) => fmt(r.relays_1h, 0), title: tr("Relays in the last hour") });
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

  const hidden = new Set((P.hide || "").split(",").filter((x) => x in SEVERITY));
  const q = searchKey((P.q || "").trim());
  const scope = expert && P.scope === "all" ? "all" : "region";
  const pool = useMemo(() => nodes.filter((n) => (scope === "all" || n.region) && (!q || searchKey(n.name).includes(q) || n.pk.startsWith(q))), [nodes, scope, q]);
  const rows = useMemo(() => pool.filter((n) => !hidden.has(n.status))
    .sort((a, b) => (SEVERITY[a.status] ?? 9) - (SEVERITY[b.status] ?? 9) || b.importance - a.importance), [pool, P.hide]);
  const count: Record<string, number> = {};
  for (const n of pool) count[n.status] = (count[n.status] || 0) + 1;
  const cols = useMemo(() => columns(expert, near), [expert, near]);

  const toggle = (s: string) => {
    hidden.has(s) ? hidden.delete(s) : hidden.add(s);
    setParams({ hide: [...hidden].join(",") });
  };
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

  return (
    <ViewPage title={tr("Repeaters")}>
      <div>
      <FilterBar status={message || tr`${fmt(rows.length, 0)} results`} chips={
        <Chips label={tr("Show repeaters by state")}>
          {STATUSES.map((s) => (
            <FilterChip key={s} on={!hidden.has(s)} onToggle={() => toggle(s)} mark={<StatusMark status={s} size={14} decorative />} count={count[s] || 0}>{statusOf(s).label}</FilterChip>
          ))}
        </Chips>}>
        <SearchField label={tr("Filter repeaters")} placeholder={tr("Filter by name or key prefix…")} value={text}
          onChange={(e) => { setText(e.target.value); setParams({ q: e.target.value.trim() }); }} />
        {expert && (
          <SelectField label={tr("Scope")} value={scope} onChange={(e) => setParams({ scope: e.target.value === "all" ? "all" : "" })}>
            <option value="region">{tr("Region only")}</option>
            <option value="all">{tr("Region + neighbours")}</option>
          </SelectField>
        )}
        <Button aria-pressed={!!near} onClick={locate} className="max-sm:h-11 aria-pressed:bg-ink aria-pressed:text-page"><LocateFixed size={16} aria-hidden />{tr("Near me")}</Button>
      </FilterBar>
      <DataTable label={tr("Repeaters, problems first")} columns={cols} data={rows} rowKey={(r) => r.pk} virtual={rows.length > VIRTUAL_FROM}
        sort={P.sort} dir={P.dir === "1" ? 1 : -1} onSort={(k, d) => setParams({ sort: k, dir: d > 0 ? "1" : "" })} onRow={(pk) => openNode(pk)} />
      </div>
    </ViewPage>
  );
}
