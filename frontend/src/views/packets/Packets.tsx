// Packets (web/js/69-packets.js): the latest packets that touched the region, filtered by type and by
// repeater name, key or packet hash; one opens with its path. Type, filter, sort and the open packet
// live in the address (#packets?type=…&q=…&h=…) so a shared link lands on the same packet.
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { REPORT } from "@/lib/page";
import { pct } from "@/lib/format";
import { locale, tr } from "@/lib/i18n";
import type { Report } from "@/lib/report";
import { FAILED } from "@/lib/lazy";
import { useRoute } from "@/app/route";
import { LoadFailed } from "@/design/LoadFailed";
import { DataTable, type Column } from "@/design/DataTable";
import { Empty, Loading } from "@/design/States";
import { FilterBar, SearchField, SelectField } from "@/design/FilterBar";
import { Section, ViewPage } from "@/design/ViewPage";
import { Parts, usePart } from "@/design/Parts";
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


export function Packets({ report = REPORT }: { report?: Report }) {
  const [P, retry] = usePackets();
  const live = usePart(["", "live"]) === "live";
  if (live) return <Page part="live"><LivePackets /></Page>;
  if (P === undefined) return <Page><Loading rows={6}>{tr("Loading the packet list…")}</Loading></Page>;
  if (P === FAILED) return <Page><LoadFailed retry={retry} /></Page>;
  if (!P) return <Page><Empty title={tr("The packet list is not available in this snapshot.")} /></Page>;
  return <PacketList P={P} report={report} />;
}

const Page = ({ part = "", answer, children }: { part?: string; answer?: ReactNode; children: ReactNode }) => (
  <ViewPage title={tr("Packets")} answer={answer}>
    <Parts view="packets" at={part} items={[{ id: "", label: tr("Recent packets") }, { id: "live", label: tr("Live packets") }]} />
    {children}
  </ViewPage>
);

function PacketList({ P, report }: { P: PacketsDoc; report: Report }) {
  const { params, setParams } = useRoute();
  const [text, setText] = useState(params.q || "");
  const types = useMemo(() => [...new Set(P.packets.map((p) => p.type))].sort((a, b) => packetType(a).localeCompare(packetType(b), locale())), [P]);
  const type = types.includes(params.type) ? params.type : "";
  const q = searchKey(text.trim());
  const rows = useMemo(() => P.packets.filter((p) => (!type || p.type === type) && packetMatches(P, p, q)).map((p) => packetRow(P, p)), [P, type, q]);
  const open = params.h ? P.packets.find((p) => p.h === params.h) : undefined;
  // the list fills the screen: what a row opens sits under it, so it is brought up
  const detail = useRef<HTMLDivElement>(null);
  useEffect(() => { if (open) { detail.current?.focus({ preventScroll: true }); detail.current?.scrollIntoView?.({ block: "start" }); } }, [open]);
  const common = useMemo(() => {
    const n = new Map<string, number>();
    for (const p of P.packets) n.set(p.type, (n.get(p.type) || 0) + 1);
    return [...n].sort((a, b) => b[1] - a[1])[0];
  }, [P]);
  const covered = P.packets.length ? Math.max(60, P.generated - P.packets[P.packets.length - 1].t) : 60;

  const columns: Column<Row>[] = [
    { key: "t", name: tr("Time"), className: "max-sm:min-w-0 whitespace-nowrap", cell: (r) => clockTime(r.t) },
    { key: "type", name: tr("Type"), value: (r) => packetType(r.type), cell: (r) => (
      <>{packetType(r.type)}<div className="font-key text-xs text-ink-2">{`${r.route === "direct" ? tr("direct") : tr("flood")} · ${r.h.slice(0, 8)}`}</div></>
    ) },
    { key: "origin", name: tr("Sent by"), value: (r) => (r.origin ? r.origin.name.toLowerCase() : ""),
      cell: (r) => (r.origin ? r.origin.name : <span className="text-ink-2">{tr("not stated")}</span>) },
    { key: "hops", name: tr("Hops"), num: true },
    { key: "rx", name: tr("Receptions"), num: true },
    { key: "hs", name: tr("Hash"), num: true, cell: (r) => tr`${r.hs} B`, title: tr("Bytes of each repeater's key written in the path") },
    { key: "conf", name: tr("Weakest hop"), num: true, cell: (r) => (r.conf === null ? "—" : pct(r.conf)), title: tr("Lowest confidence among the hops of the path shown") },
  ];

  return (
    <Page answer={common && <><b>{tr`The ${P.count} latest packets that touched the region, over the last ${span(covered)}.`}</b>{" "}
      {tr`The most common type: ${packetType(common[0])} (${common[1]}).`}</>}>
      <Section title={tr("Recent packets")}>
        <p className="mb-3 max-w-[80ch] text-xs text-ink-2">{tr("Traces are always kept, adverts make up at most a third. Each hop shows the repeater on the most probable path, its confidence and the runner-up.")}</p>
        <FilterBar>
          <SelectField label={tr("Packet type")} value={type} onChange={(e) => setParams({ type: e.target.value })}>
            <option value="">{tr("All types")}</option>
            {types.map((t) => <option key={t} value={t}>{packetType(t)}</option>)}
          </SelectField>
          <SearchField label={tr("Filter packets")} placeholder={tr("Repeater name, key or packet hash…")}
            value={text} onChange={(e) => { setText(e.target.value); setParams({ q: e.target.value.trim() }); }} />
        </FilterBar>
        <DataTable label={tr("Recent packets")} columns={columns} data={rows} rowKey={(r) => r.h} virtual
          sort={params.sort || "t"} dir={params.dir === "1" ? 1 : -1} onSort={(k, d) => setParams({ sort: k === "t" ? "" : k, dir: d > 0 ? "1" : "" })}
          onRow={(h) => setParams({ h })} />
      </Section>
      {open && <div ref={detail} tabIndex={-1} className="scroll-mt-20 outline-none"><PacketDetail key={open.h} P={P} p={open} region={report.meta.region as never} /></div>}
    </Page>
  );
}
