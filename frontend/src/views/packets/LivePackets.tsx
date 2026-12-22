// Live packets (old web/js/87-live.js card): the receptions the live feed streams, newest first, with
// a type filter, a search over hash, observer and path, and a pause that freezes the rows shown.
import { useState } from "react";
import { liveLabel, liveMatches } from "@/lib/logic/live.js";
import { fmt } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { observerOf } from "@/lib/report";
import { useLive, type LivePacket } from "@/app/live";
import { DataTable, type Column } from "@/design/DataTable";
import { FilterBar, SearchField, SelectField } from "@/design/FilterBar";
import { Section } from "@/design/ViewPage";
import { Button } from "@/design/ui/button";
import { PACKET_TYPES } from "@/lib/packets";
import { clockDay, clockTime, packetType, searchKey } from "./data";

const signal = (value: number | null | undefined, digits: number, unit: string) => (Number.isFinite(value) ? fmt(value, digits) + unit : "—");
const observerName = (p: LivePacket) => p.observer_name || observerOf(p.observer)?.name || p.observer;

export function LivePackets() {
  const live = useLive();
  const [paused, setPaused] = useState<LivePacket[] | null>(null);
  const [type, setType] = useState("");
  const [text, setText] = useState("");
  const packets = paused || live.packets;
  const q = searchKey(text);
  const rows = packets.filter((p) => liveMatches(p, type, q, observerName, searchKey));
  const label = ({
    connecting: () => tr("Connecting to the live feed…"), connected: () => tr("Feed connected"),
    awaiting: () => tr("Feed connected · awaiting traffic"), retrying: () => tr("Connection interrupted · reconnecting…"),
    unavailable: () => tr("Live feed unavailable"),
  } as Record<string, () => string>)[liveLabel(live)]();

  const columns: Column<LivePacket>[] = [
    { key: "ts", name: tr("Time"), cell: (p) => <span title={clockDay(p.ts)}>{clockTime(p.ts)}</span> },
    { key: "type", name: tr("Type"), value: (p) => packetType(p.type || ""), cell: (p) => (
      <>{(p.type && packetType(p.type)) || tr("Packet")}
        <div className="font-key text-xs text-ink-2" title={p.hash}>{String(p.hash || "").slice(0, 12)}{p.direction ? ` · ${p.direction.toUpperCase()}` : ""}</div></>
    ) },
    { key: "observer", name: tr("Observer"), value: observerName, cell: (p) => <span title={p.observer}>{observerName(p)}</span> },
    { key: "path", name: tr("Path"), cell: (p) => (
      <><span className="font-key">{p.path || "—"}</span><div className="text-xs text-ink-2">{fmt(p.hops, 0)} {p.hops === 1 ? tr("hop") : tr("hops")}</div></>
    ) },
    { key: "snr", name: tr("SNR"), num: true, cell: (p) => signal(p.snr, 1, " dB") },
    { key: "rssi", name: tr("RSSI"), num: true, cell: (p) => signal(p.rssi, 0, " dBm") },
    { key: "source", name: tr("Source"), cell: (p) => (p.source === "mqtt" ? "MQTT" : tr("Collector")) },
  ];

  return (
    <Section title={tr("Live packets")}>
      <p className="mb-3 text-xs text-ink-2">
        {/* only the state is a live region: the reception time changes with every batch and stays silent */}
        <span role="status">{label}</span>{" "}
        {live.status === "online" && live.latest ? tr`· last reception ${clockDay(live.latest)}` : ""}
      </p>
      <FilterBar>
        <SelectField label={tr("Packet type")} value={type} onChange={(e) => setType(e.target.value)}>
          <option value="">{tr("All types")}</option>
          {PACKET_TYPES.map((t) => <option key={t} value={t}>{packetType(t)}</option>)}
        </SelectField>
        <SearchField label={tr("Filter live packets")} placeholder={tr("Observer, path or packet hash…")}
            value={text} onChange={(e) => setText(e.target.value)} />
        <Button size="md" aria-pressed={!!paused} onClick={() => setPaused(paused ? null : live.packets)}>{paused ? tr("Resume") : tr("Pause")}</Button>
      </FilterBar>
      <p className="mb-2 text-xs text-ink-2">
        {rows.length ? tr`${rows.length} of ${packets.length} recent receptions`
          : packets.length ? tr("No receptions match this filter.") : tr("Waiting for the first reception.")}
      </p>
      {rows.length > 0 && <DataTable label={tr("Live packet receptions")} columns={columns} data={rows} rowKey={(p) => `${p.feed || "collector"}:${p.id}`} sort="ts" />}
    </Section>
  );
}
