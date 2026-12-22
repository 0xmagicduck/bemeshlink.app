// A repeater's sheet (old web/js/70-node.js), opened by #node=<pk> over whatever view is open: from a
// table row (its name moves into the sheet's title, motion layoutId), from a map marker (the sheet grows
// from the marker's projected point), from the search or a finding. Back, Escape or Close shut it.
import { useCallback, useEffect, useRef, useState } from "react";
import { motion } from "motion/react";
import { HAS_ASK, MERLE, REPORT, useSections } from "@/lib/page";
import { SectionsNote } from "@/design/SectionsNote";
import { LoadFailed } from "@/design/LoadFailed";
import { FAILED, type Failed } from "@/lib/lazy";
import { ago, compact, fmt, fmtS, pct } from "@/lib/format";
import { locale, tr } from "@/lib/i18n";
import { clockOf, nameOf, neighboursOf, nodeOf, observerOf, type Neighbour, type Report } from "@/lib/report";
import { statusOf } from "@/lib/status";
import { avail, relayStory, type Repeater } from "@/lib/relays";
import { clockTime, loadPackets, packetHas, packetType, type Packets } from "@/lib/packets";
import { surfaceOf, useRoute } from "@/app/route";
import { usePwa } from "@/app/pwa";
import { Sheet } from "@/design/ui/sheet";
import { StatusMark } from "@/design/StatusMark";
import { ClockCell, clockTitle } from "@/design/ClockCell";
import { DataTable, type Column } from "@/design/DataTable";
import { LineChart } from "@/design/charts";
import { Note } from "@/design/States";
import { useAtlas } from "@/views/map/Atlas";
import { askAbout } from "@/views/merle/Bubble";
import { BemeshCheck, bemeshOf } from "./bemesh";
import { History } from "./History";

export { resetHistory } from "./History";

const H3 = "type-title mt-6 mb-2 text-base";
const num = (n: Repeater, k: string) => n[k] as number | null | undefined;

function Neighbours({ pk }: { pk: string }) {
  const { openNode } = useRoute();
  const muted = (v: number | null) => (v === null ? "—" : <span className="text-ink-2">~{fmt(v, 0)}</span>);
  const cols: Column<Neighbour>[] = [
    { key: "pk", name: tr("Neighbour"), cell: (r) => nameOf(r.pk), value: (r) => nameOf(r.pk) },
    { key: "w", name: tr("Packets"), num: true, cell: (r) => compact(r.w) },
    { key: "d", name: "km", num: true, cell: (r) => fmt(r.d, 1) },
    { key: "snr_out", name: "SNR →", num: true, cell: (r) => (r.snr_out === null ? muted(r.pred_out) : fmt(r.snr_out, 1)), title: tr("measured median (model estimate in grey)") },
    { key: "snr_in", name: "SNR ←", num: true, cell: (r) => (r.snr_in === null ? muted(r.pred_in) : fmt(r.snr_in, 1)) },
  ];
  const rows = neighboursOf(pk).slice().sort((x, y) => y.w - x.w).slice(0, 25);
  return <DataTable label={tr("Neighbours (from packet paths)")} columns={cols} data={rows} rowKey={(r) => r.pk} sort="w"
    onRow={(k) => nodeOf(k) && openNode(k)} />;
}

/** The latest packets it sent or relayed, from packets.json (Expert). */
function NodePackets({ pk }: { pk: string }) {
  const [P, setP] = useState<Packets | null | undefined | Failed>(undefined);
  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  useEffect(() => {
    let live = true;
    loadPackets().then((x) => live && setP(x));
    return () => { live = false; };
  }, [attempt]);
  if (P === FAILED) return <section><h3 className={H3}>{tr("Latest packets")}</h3><LoadFailed retry={retry} /></section>;
  // no packet list beside this report: the section has nothing to show
  if (P === null || (P && !P.packets)) return null;
  const mine = P ? P.packets.filter((p) => packetHas(P, p, pk)).slice(0, 8) : [];
  return (
    <section>
      <h3 className={H3}>{tr("Latest packets")}</h3>
      {P === undefined ? <p className="text-sm text-ink-2">{tr("Loading the packet list…")}</p>
        : !mine.length ? <p className="text-sm text-ink-2">{tr("None among the latest packets kept.")}</p> : (
          <ul className="grid gap-1 text-sm">
            {mine.map((p) => {
              const own = p.o !== null && P.nodes[p.o][0] === pk;
              const hop = p.tx.find((t) => t[2] !== null && P.nodes[t[2]][0] === pk);
              return (
                <li key={p.h}>
                  <a href={`#packets?h=${encodeURIComponent(p.h)}`} className="underline decoration-ink/30 underline-offset-2 hover:decoration-ink">
                    {clockTime(p.t)} {packetType(p.type)}
                  </a>{" "}
                  <span className="text-ink-2">{own ? tr("sent") : tr`relayed (${pct(hop![3] / 100)})`}</span>
                </li>
              );
            })}
          </ul>
        )}
    </section>
  );
}

function CopyLink() {
  const [text, setText] = useState<string | null>(null);
  const copy = async () => {
    const url = location.href;
    try { await navigator.clipboard.writeText(url); setText(tr("Link copied")); } catch { setText(url); }
  };
  return <button type="button" onClick={copy} className="h-10 rounded border border-axis px-3 text-sm font-semibold hover:bg-surface-2">{text || tr("Copy link")}</button>;
}

/** Outage alerts for this repeater (the PWA watch); offered only where alerts can work. */
function Watch({ pk }: { pk: string }) {
  const [pwa, app] = usePwa();
  if (!pwa.supported) return null;
  const on = pwa.watch.includes(pk);
  return (
    <button type="button" aria-pressed={on} onClick={() => app.toggleWatch(pk)}
      className="h-10 rounded border border-axis px-3 text-sm font-semibold hover:bg-surface-2 aria-pressed:border-ink aria-pressed:bg-surface-2">
      {on ? tr("Outage alerts on") : tr("Alert me if it goes down")}
    </button>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return <div><dt className="text-xs text-ink-2">{label}</dt><dd className="type-title text-lg tabular-nums">{children}</dd></div>;
}
function Measure({ label, children }: { label: string; children: React.ReactNode }) {
  return <div className="min-w-0"><dt className="text-xs text-ink-2">{label}</dt><dd className="tabular-nums">{children}</dd></div>;
}

function Record({ n, report }: { n: Repeater; report: Report }) {
  const { mode, leaveNode } = useRoute();
  const expert = mode === "expert";
  const sections = useSections();
  const pk = n.pk;
  const template = report.meta.node_link_template as string | undefined;
  const link = template ? template.replace("{pubkey}", encodeURIComponent(pk)) : null;
  const why = n.basis === "packets"
    ? tr`Last relay ${ago(n.gap_h)} ago; that silence spans ${fmt(n.expected_missing, 1)} of its typical gaps (measured in packets captured by the observers that usually hear it).`
    : n.basis === "advert-only" ? tr("No relay seen in the window, but a recent advert.") : tr("No evidence in the window.");
  const clock = clockOf(pk);
  const cutsOff = (n.cuts_off as string[] | undefined) || [];
  const now = report.meta.generated;
  return (
    <div className="text-sm">
      <p className="font-key break-all text-xs text-ink-2">{pk}</p>
      <p className="mt-3 flex flex-wrap items-center gap-2" data-s={n.status}>
        <StatusMark status={n.status} size={14} /><b>{statusOf(n.status).label}</b>
        {expert && <span className="text-ink-2">{tr("P(alive)")} <data value={String(n.p_alive)}>{fmt(n.p_alive, 3)}</data></span>}
      </p>
      <p className="mt-2 text-base">{relayStory(n)}</p>
      <dl className="mt-4 grid grid-cols-2 gap-3 border-t border-ink pt-3 sm:grid-cols-4">
        <Fact label={tr("Available, last 7 days")}>{avail(n.up7)}</Fact>
        <Fact label={tr("Last 30 days")}>{avail(n.up30)}</Fact>
        <Fact label={tr("Outages in 30 days")}>{n.incidents30 ?? "—"}</Fact>
        <Fact label={tr("Last relay")}>{ago(n.gap_h)}</Fact>
      </dl>
      {sections === "ready" ? <BemeshCheck check={bemeshOf(pk, report)} /> : <div className="mt-6"><SectionsNote /></div>}
      <section><h3 className={H3}>{tr("Availability")}</h3><History pk={pk} /></section>
      <details className="mt-6" open={expert}>
        <summary className="cursor-pointer font-semibold">{tr("All measurements")}</summary>
        <p className="mt-2 text-xs text-ink-2">{why}</p>
        <dl className="mt-3 grid gap-x-6 gap-y-2.5 sm:grid-cols-2">
          <Measure label={tr("Relays 1 h / 24 h")}>{fmt(n.relays_1h, 0)} / {compact(n.relays_24h)}</Measure>
          <Measure label={tr("Observers capturing it")}>{n.observers}</Measure>
          <Measure label={tr("Transmit index")}>{num(n, "tx_index") === null ? "—" : `${fmtS(num(n, "tx_index"), 1)} ±${fmt(1.96 * num(n, "tx_se")!, 1)} dB (${tr`${n.tx_links} links`})`}</Measure>
          <Measure label={tr("Observer SNR (naive)")}>
            {num(n, "naive_snr") === null ? "—" : fmt(num(n, "naive_snr"), 1) + " dB"}{" "}
            {num(n, "observer_bias") !== null && <span className="text-ink-2">({tr("Observer bias")} {fmtS(num(n, "observer_bias"), 1)} dB)</span>}
          </Measure>
          <Measure label={tr("Receive index (repeater-measured)")}>{num(n, "rx_index") === null ? "—" : `${fmtS(num(n, "rx_index"), 1)} dB (${tr`${n.rx_links} links`})`}</Measure>
          <Measure label={tr("Working link at 5 km")}>{num(n, "link5_p") == null ? "—" : pct(num(n, "link5_p"))}</Measure>
          <Measure label={tr("Open-path RF margin at 5 km")}>{num(n, "radio_margin_db") == null ? "—" : fmtS(num(n, "radio_margin_db"), 1) + " dB"}</Measure>
          <Measure label={tr("Range 50% / 90% · handheld 50%")}>{num(n, "range50_km") == null ? "—" : `${fmt(num(n, "range50_km"), 1)} / ${fmt(num(n, "range90_km"), 1)} · ${fmt(num(n, "handheld50_km"), 1)} km`}</Measure>
          <Measure label={tr("Links / centrality / k-core")}>{String(n.degree)} / {fmt(num(n, "betweenness")! * 100, 1)} / {String(n.core)}</Measure>
          <Measure label={tr("TX duty 1 h / 24 h")}>{pct(num(n, "duty_1h"), 2)} / {pct(num(n, "duty_24h"), 2)}</Measure>
          <Measure label={tr("Last advert")}>{ago(n.last_advert_h)}</Measure>
          <Measure label={tr("Clock")}>{sections === "ready" ? <ClockCell clock={clock} /> : "…"}{clock && <div className="text-xs text-ink-2">{clockTitle(clock)}</div>}</Measure>
          <Measure label={tr("Identity")}>{String(n.id_source || "—")}</Measure>
          <Measure label={tr("Type")}>{String(n.type ?? "")}</Measure>
        </dl>
      </details>
      {n.spark && (
        <section>
          <h3 className={H3}>{tr("Relays per hour (24 h)")}</h3>
          <LineChart x={n.spark.map((_, i) => now - (23 - i) * 3600)} series={[{ name: tr("Relays"), values: n.spark, color: "var(--data)", area: true }]}
            fmtX={(t) => new Date(t * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" })} height={140} table={false} />
        </section>
      )}
      {!!n.articulation && (
        <Note className="mt-6">
          <h3 className="type-title text-base">{tr("Single point of failure")}</h3>
          <p>{tr`If it fails, ${cutsOff.length} nodes are cut off: ${cutsOff.map(nameOf).join(", ")}`}</p>
        </Note>
      )}
      <h3 className={H3}>{tr("Neighbours (from packet paths)")}</h3>
      <Neighbours pk={pk} />
      {expert && <NodePackets pk={pk} />}
      <p className="mt-6 flex flex-wrap items-center gap-3">
        <CopyLink />
        <Watch pk={pk} />
        {HAS_ASK && <button type="button" onClick={() => { leaveNode(); askAbout(pk); }} className="h-10 rounded border border-axis px-3 text-sm font-semibold hover:bg-surface-2">{tr`Ask ${MERLE} about this repeater`}</button>}
        {link && <a href={link} target="_blank" rel="noopener noreferrer" className="underline">{tr("Open in the analyzer ↗")}</a>}
      </p>
    </div>
  );
}

export function NodeSheet({ report = REPORT }: { report?: Report }) {
  const { node, view, mode, leaveNode } = useRoute();
  const atlas = useAtlas();
  // the sheet keeps its last repeater while it slides out
  const last = useRef<string | null>(null);
  if (node) last.current = node;
  const pk = node ?? last.current;
  // opened over the map: the sheet grows from the repeater's marker, where the reader's eye already is
  const from = useRef<{ pk: string; at: { x: number; y: number } | null } | null>(null);
  if (node && from.current?.pk !== node) from.current = { pk: node, at: surfaceOf(view, mode) === "map" ? atlas?.projectNode(node) ?? null : null };
  if (!node) from.current = null;

  // the map flies to the repeater and rings its links while the sheet is open
  useEffect(() => {
    if (!node) return;
    const engine = atlas?.atlas();
    engine?.focus(nodeOf(node) ? node : null);
    return () => engine?.focus(null);
  }, [node, atlas]);

  const n = pk ? nodeOf(pk) as Repeater | undefined : undefined;
  const desk = typeof matchMedia !== "function" || matchMedia("(min-width: 1024px)").matches;
  const title = n ? <motion.span layoutId={`node-${n.pk}`} className="inline-block">{n.name}</motion.span>
    : pk ? (observerOf(pk)?.name || pk.slice(0, 12)) : "";
  return (
    <Sheet open={!!node} onOpenChange={(open) => !open && leaveNode()} title={title} side={desk ? "right" : "bottom"} origin={from.current?.at}>
      {n ? <Record key={n.pk} n={n} report={report} /> : <p className="text-sm text-ink-2">{tr("Not a regional repeater in this window.")}</p>}
    </Sheet>
  );
}
