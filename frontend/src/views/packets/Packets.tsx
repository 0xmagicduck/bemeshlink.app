// Packets (web/js/69-packets.js): the latest packets that touched the region, filtered by type and by
// repeater name, key or packet hash; one opens with its path. Type, filter, sort and the open packet
// live in the address (#packets?type=…&q=…&h=…) so a shared link lands on the same packet.
import { useMemo, useState } from "react";
import { REPORT } from "@/lib/page";
import { pct } from "@/lib/format";
import { locale, tr } from "@/lib/i18n";
import type { Report } from "@/lib/report";
import { FAILED } from "@/lib/lazy";
import { useRoute } from "@/app/route";
import { LoadFailed } from "@/design/LoadFailed";
import { DataTable, type Column } from "@/design/DataTable";
import { Section, ViewPage } from "@/design/ViewPage";
import { clockTime, packetDepths, packetMatches, packetType, pNode, searchKey, span, usePackets, type Packet, type PacketsDoc, type Place } from "./data";
import { PacketDetail } from "./PacketDetail";
import { LivePackets } from "./LivePackets";

type Row = { h: string; t: number; type: string; route: string; origin: Place | null; hops: number; tx: number; rx: number; hs: number; conf: number | null };

function packetRow(P: PacketsDoc, p: Packet): Row {
  const depth = packetDepths(p);
  const named = p.tx.filter((t) => t[2] !== null);
  return {
    h: p.h, t: p.t, type: p.type, route: p.route, origin: pNode(P, p.o), hops: depth.length ? Math.max(...depth) : 0,
    tx: p.tx.length, rx: p.nobs, hs: p.hs, conf: named.length ? Math.min(...named.map((t) => t[3])) / 100 : null,
  };
}

const field = "min-h-10 rounded border border-[var(--rule-2)] bg-surface px-2 text-sm max-sm:min-h-11";

export function Packets({ report = REPORT }: { report?: Report }) {
  const [P, retry] = usePackets();
  const title = tr("Packets");
  if (P === undefined) return <ViewPage title={title}><LivePackets /><p role="status" className="text-sm text-ink-2">{tr("Loading the packet list…")}</p></ViewPage>;
  if (P === FAILED) return <ViewPage title={title}><LivePackets /><LoadFailed retry={retry} /></ViewPage>;
  if (!P) return <ViewPage title={title}><LivePackets /><p className="text-sm text-ink-2">{tr("The packet list is not available in this snapshot.")}</p></ViewPage>;
  return <PacketList P={P} report={report} />;
}

function PacketList({ P, report }: { P: PacketsDoc; report: Report }) {
  const { params, setParams } = useRoute();
  const [text, setText] = useState(params.q || "");
  const types = useMemo(() => [...new Set(P.packets.map((p) => p.type))].sort((a, b) => packetType(a).localeCompare(packetType(b), locale())), [P]);
  const type = types.includes(params.type) ? params.type : "";
  const q = searchKey(text.trim());
  const rows = useMemo(() => P.packets.filter((p) => (!type || p.type === type) && packetMatches(P, p, q)).map((p) => packetRow(P, p)), [P, type, q]);
  const open = params.h ? P.packets.find((p) => p.h === params.h) : undefined;
  const covered = P.packets.length ? Math.max(60, P.generated - P.packets[P.packets.length - 1].t) : 60;

  const columns: Column<Row>[] = [
    { key: "t", name: tr("Time"), cell: (r) => <span className="[font-family:var(--mono)]">{clockTime(r.t)}</span> },
    { key: "type", name: tr("Type"), value: (r) => packetType(r.type), cell: (r) => (
      <>{packetType(r.type)}<div className="text-xs text-ink-2 [font-family:var(--mono)]">{`${r.route === "direct" ? tr("direct") : tr("flood")} · ${r.h.slice(0, 8)}`}</div></>
    ) },
    { key: "origin", name: tr("Sent by"), value: (r) => (r.origin ? r.origin.name.toLowerCase() : ""),
      cell: (r) => (r.origin ? r.origin.name : <span className="text-ink-2">{tr("not stated")}</span>) },
    { key: "hops", name: tr("Hops"), num: true },
    { key: "rx", name: tr("Receptions"), num: true },
    { key: "hs", name: tr("Hash"), num: true, cell: (r) => tr`${r.hs} B`, title: tr("Bytes of each repeater's key written in the path") },
    { key: "conf", name: tr("Weakest hop"), num: true, cell: (r) => (r.conf === null ? "—" : pct(r.conf)), title: tr("Lowest confidence among the hops of the path shown") },
  ];

  return (
    <ViewPage title={tr("Packets")}>
      <LivePackets />
      <Section title={tr("Recent packets")}>
        <p className="mb-3 max-w-[80ch] text-xs text-ink-2">{tr`The ${P.count} latest packets that touched the region, over the last ${span(covered)}. Traces are always kept, adverts make up at most a third. Each hop shows the repeater on the most probable path, its confidence and the runner-up.`}</p>
        <div className="mb-3 flex flex-wrap gap-2">
          <select aria-label={tr("Packet type")} className={field} value={type} onChange={(e) => setParams({ type: e.target.value })}>
            <option value="">{tr("All types")}</option>
            {types.map((t) => <option key={t} value={t}>{packetType(t)}</option>)}
          </select>
          <input type="search" aria-label={tr("Filter packets")} placeholder={tr("Repeater name, key or packet hash…")} className={`${field} min-w-0 flex-1 sm:max-w-sm`}
            value={text} onChange={(e) => { setText(e.target.value); setParams({ q: e.target.value.trim() }); }} />
        </div>
        <DataTable label={tr("Recent packets")} columns={columns} data={rows} rowKey={(r) => r.h} virtual
          sort={params.sort || "t"} dir={params.dir === "1" ? 1 : -1} onSort={(k, d) => setParams({ sort: k === "t" ? "" : k, dir: d > 0 ? "1" : "" })}
          onRow={(h) => setParams({ h })} />
      </Section>
      {open && <PacketDetail key={open.h} P={P} p={open} region={report.meta.region as never} />}
    </ViewPage>
  );
}
