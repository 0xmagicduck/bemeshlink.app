// One packet: its path on the mini-map (replayable hop by hop), the hop tree with each hop's
// repeater, confidence and runner-up, and the receptions in time order (drawPacket in 69-packets.js).
import { useEffect, useRef } from "react";
import { fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { esc } from "@/lib/engines/shared.js";
import { useRoute } from "@/app/route";
import { DataTable, type Column } from "@/design/DataTable";
import { useMiniMap, type MiniFeature, type MiniMapHandle } from "@/design/MiniMap";
import { useCalm } from "@/design/motion";
import { Section } from "@/design/ViewPage";
import { clockDay, packetDepths, packetType, pNode, pObs, type Packet, type PacketsDoc, type Place, type Rx } from "./data";

type Region = Parameters<typeof useMiniMap>[0]["region"];
const STEP_MS = 650;
// a translated sentence with a button inside: the mark stands for it, then the text splits around it
const MARK = "\u0000";
const around = (text: string, node: React.ReactNode) => { const [a, b] = text.split(MARK); return <>{a}{node}{b}</>; };

/** The map's features in replay steps: the sender and each depth of the tree, then the observers. */
function mapSteps(P: PacketsDoc, p: Packet, depth: number[]) {
  const at = (n: Place | null): [number, number] | null => (n && n.lat !== null && n.lon !== null ? [n.lat, n.lon] : null);
  const origin = pNode(P, p.o);
  // where each transmission came from: its parent's repeater, or the sender for the first hop
  const from = (k: number) => (p.tx[k][0] >= 0 ? at(pNode(P, p.tx[p.tx[k][0]][2])) : at(origin));
  const heard = (k: number) => p.rx.filter((x) => x[0] === k).length;
  const bounds: [number, number][] = [];
  const steps: MiniFeature[][] = [];
  const add = (d: number, f: MiniFeature) => (steps[d] ||= []).push(f);
  const o = at(origin);
  if (o) {
    bounds.push(o);
    add(0, { type: "point", lat: o[0], lon: o[1], radius: 8, color: "--surface", weight: 3, fill: "--s2", fillOpacity: 1, tip: tr`Sender: ${esc(origin!.name)}` });
  }
  p.tx.forEach((t, k) => {
    const a = from(k), node = pNode(P, t[2]), b = at(node), alt = at(pNode(P, t[5])), conf = t[3] / 100;
    if (b) {
      bounds.push(b);
      if (a) add(depth[k], { type: "line", path: [a, b], color: "--s1", width: 2 + 3 * conf, opacity: 0.25 + 0.7 * conf });
      add(depth[k], { type: "point", lat: b[0], lon: b[1], radius: 6, color: "--surface", weight: 2, fill: "--s1", fillOpacity: 0.35 + 0.65 * conf,
        tip: `${esc(node!.name)} · ${t[1].toUpperCase()} · ${pct(conf)}${heard(k) ? " · " + tr`heard by ${heard(k)} observers` : ""}` });
    }
    if (a && alt) add(depth[k], { type: "line", path: [a, alt], color: "--s1", width: 1.5, opacity: 0.25 + (0.6 * t[6]) / 100, dash: [4 / 1.5, 5 / 1.5] });
  });
  const last = Math.max(0, ...depth);
  const seen = new Set<string>();
  p.rx.forEach((x) => {
    const obs = pObs(P, x[1]);
    if (obs.lat === null || obs.lon === null || seen.has(obs.pk)) return;
    seen.add(obs.pk);
    const src = x[0] === -1 ? o : at(pNode(P, p.tx[x[0]][2]));
    if (src) add(last + 1, { type: "line", path: [src, [obs.lat, obs.lon]], color: "--ink-2", width: 1, opacity: 0.4, dash: [2, 4] });
    add(last + 1, { type: "point", lat: obs.lat, lon: obs.lon, pin: { text: "", color: "--ink-2", square: true },
      tip: `${esc(obs.name)}${x[3] === null ? "" : " · " + fmt(x[3], 1) + " dB"}` });
  });
  return { steps: Array.from(steps, (s) => s || []), bounds };
}

export function PacketDetail({ P, p, region }: { P: PacketsDoc; p: Packet; region: Region }) {
  const { openNode } = useRoute();
  const calm = useCalm();
  const [box, map] = useMiniMap({ region, className: "h-80 lg:h-96" });
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const depth = packetDepths(p);
  const origin = pNode(P, p.o);
  const { steps, bounds } = mapSteps(P, p, depth);

  useEffect(() => {
    if (!map) return;
    map.set("packet", steps.flat());
    map.fit(bounds.length ? bounds : undefined, { maxZoom: 13 });
    return () => clearTimeout(timer.current);
  }, [map]);   // the detail remounts per packet (key), so the map only waits for its engine

  const replay = (m: MiniMapHandle) => {
    clearTimeout(timer.current);
    if (calm) { m.set("packet", steps.flat()); return; }
    let d = 0;
    const next = () => {
      d += 1;
      m.set("packet", steps.slice(0, d).flat());
      if (d < steps.length) timer.current = setTimeout(next, STEP_MS);
    };
    next();
  };

  const parts = [
    origin ? tr`Sent by ${origin.name}` : tr("Sender not stated in the packet"),
    tr`${p.tx.length} transmissions over ${depth.length ? Math.max(...depth) : 0} hops`,
    tr`${p.nobs} receptions`,
    tr`path hash: ${p.hs} B`,
    tr`${p.len} payload bytes`,
  ];
  if (p.cut) parts.push(tr`${p.cut} transmissions far from the region not shown`);
  if (p.scope) parts.push(tr("region-scoped flood"));

  const name = (i: number | null) => {
    const n = pNode(P, i);
    return n ? <button type="button" onClick={() => openNode(n.pk)} className="font-semibold underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{n.name}</button>
      : <span className="text-ink-2">{tr("unknown repeater")}</span>;
  };
  const firstRx = p.rx.filter((x) => x[0] === -1).length;
  type R = Rx & { k: number };
  const rxColumns: Column<R>[] = [
    { key: "2", name: tr("After"), cell: (x) => <span className="[font-family:var(--mono)]">{x[2] < 1000 ? fmt(x[2], 0) + " ms" : fmt(x[2] / 1000, 1) + " s"}</span> },
    { key: "1", name: tr("Observer"), cell: (x) => pObs(P, x[1]).name, value: (x) => pObs(P, x[1]).name },
    { key: "0", name: tr("Heard from"), value: (x) => x[0], cell: (x) => {
      if (x[0] === -1) return origin ? origin.name : tr("the sender");
      const n = pNode(P, p.tx[x[0]][2]);
      return n ? n.name : <span className="[font-family:var(--mono)]">{p.tx[x[0]][1].toUpperCase()}</span>;
    } },
    { key: "3", name: "SNR", num: true, cell: (x) => (x[3] === null ? "—" : fmt(x[3], 1) + " dB") },
    { key: "4", name: "RSSI", num: true, cell: (x) => (x[4] === null ? "—" : fmt(x[4], 0) + " dBm") },
  ];

  return (
    <Section title={`${packetType(p.type)} · ${clockDay(p.t)}`} className="border-t border-ink pt-5">
      <p className="mb-3 text-xs text-ink-2">{parts.join(" · ")} · <span className="[font-family:var(--mono)]">{p.h}</span></p>
      <div className="grid gap-6 lg:grid-cols-2">
        <div>
          {box}
          <p className="mt-2 text-xs text-ink-2">
            <button type="button" disabled={!map || steps.length < 2} onClick={() => map && replay(map)}
              className="mr-2 min-h-9 rounded border border-ink px-3 text-sm font-semibold text-ink disabled:opacity-40 max-sm:min-h-11">{tr("Replay hop by hop")}</button>{" "}
            {tr("Solid line: repeater on the most probable path, more opaque when surer. Dashed: runner-up. Squares: observers.")}
          </p>
        </div>
        <div>
          <h3 className="type-title mb-2 text-base">{tr("Hops")}</h3>
          {p.tx.length ? (
            <ol aria-label={tr("Hops")} className="max-h-[420px] overflow-auto">
              {p.tx.map((t, k) => (
                <li key={k} className="border-b border-grid py-1.5 text-sm" style={{ paddingLeft: 14 * (depth[k] - 1) }}>
                  <span className="inline-block min-w-[3.2em] text-ink-2 [font-family:var(--mono)]">{t[1].toUpperCase()}</span> {name(t[2])}
                  {t[2] !== null && <>{" "}
                    <span className="rounded-full px-1.5 text-xs tabular-nums"
                      style={{ background: `linear-gradient(90deg, color-mix(in srgb, var(--s1) 28%, transparent) ${t[3]}%, transparent ${t[3]}%)` }}>{pct(t[3] / 100)}</span>
                  </>}
                  <div className="text-xs text-ink-2">{t[4] === 0 ? tr("no repeater in the directory has this hash") : t[4] === 1 ? tr("one candidate") : tr`${t[4]} candidates`}</div>
                  {t[5] !== null && <div className="text-xs text-ink-2">{around(tr`or ${MARK} (${pct(t[6] / 100)})`, name(t[5]))}</div>}
                </li>
              ))}
            </ol>
          ) : <p className="text-sm text-ink-2">{tr("Heard directly from the sender: no repeater in between.")}</p>}
          {firstRx > 0 && <p className="mt-2 text-xs text-ink-2">{tr`${firstRx} receptions straight from the sender`}</p>}
        </div>
      </div>
      <h3 className="type-title mt-6 mb-2 text-base">{tr("Receptions")}</h3>
      {p.trace_snr?.length ? <p className="mb-2 text-xs text-ink-2">{tr`SNR measured at each hop of the trace: ${p.trace_snr.map((v) => fmt(v, 1) + " dB").join(", ")}`}</p> : null}
      <DataTable label={tr("Receptions")} columns={rxColumns} data={p.rx.map((x, k) => Object.assign([...x], { k }) as R)} rowKey={(x) => String(x.k)} />
      {p.rx.length < p.nobs && <p className="mt-2 text-xs text-ink-2">{tr`${p.nobs - p.rx.length} receptions far from the region not shown`}</p>}
    </Section>
  );
}
