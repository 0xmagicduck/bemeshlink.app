// packets.json (about 200 KB, written beside the report) is fetched once, the first time the search
// meets a packet hash or a repeater sheet lists its packets (old web/js/69-packets.js helpers).
import { locale, tr } from "./i18n";

/** packets.json: nodes as [pk, name, lat, lon]; each packet's transmissions as [parent, hash, node, confidence %]. */
export interface Packets {
  nodes: [string, string, number | null, number | null][];
  packets: { h: string; t: number; type: string; o: number | null; tx: [number, string, number | null, number][] }[];
}

let pending: Promise<Packets | null> | null = null;
let arrived: Packets | null = null;

export const loadPackets = () => (pending ||= fetch("packets.json", { cache: "no-cache" }).then((r) => (r.ok ? r.json() : null)).catch(() => null)
  .then((P: Packets | null) => (arrived = P)));
/** The packet list once it arrived, without fetching it. */
export const packetsLoaded = () => arrived;
/** Forget the list (a newer report came in, or a test starts over). */
export const resetPackets = () => { pending = null; arrived = null; };

const PACKET_TYPE = (): Record<string, string> => ({
  ADVERT: tr("Advert"), GRP_TXT: tr("Channel message"), GRP_DATA: tr("Channel data"), TXT_MSG: tr("Direct message"),
  ACK: tr("Acknowledgement"), PATH: tr("Path return"), REQ: tr("Request"), RESPONSE: tr("Response"),
  ANON_REQ: tr("Anonymous request"), TRACE: tr("Trace"), CONTROL: tr("Control"), MULTIPART: tr("Multipart"), RAW_CUSTOM: tr("Custom"),
});
/** Every MeshCore payload type, by its wire name. */
export const PACKET_TYPES = Object.keys(PACKET_TYPE());
export const packetType = (t: string) => PACKET_TYPE()[t] || t;

export const clockTime = (t: number) => new Date(t * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit", second: "2-digit" });

/** A repeater took part: it sent the packet, or the joint path puts it on a transmission. */
export const packetHas = (P: Packets, p: Packets["packets"][number], pk: string) =>
  [p.o, ...p.tx.map((t) => t[2])].some((i) => i !== null && i !== undefined && P.nodes[i][0] === pk);
