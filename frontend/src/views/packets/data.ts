// packets.json (meshinsight/packets.py, about 200 KB): fetched the first time the packet list opens,
// shared with whoever else reads it (search, a repeater's sheet). Each packet carries its propagation
// tree as the resolver sees it: per transmission the hash, the repeater on the most probable joint
// path, its confidence and the runner-up.
import { useEffect, useState } from "react";
import { fmt } from "@/lib/format";
import { locale, tr } from "@/lib/i18n";

type Row = [string, string, number | null, number | null];   // key or id, name, lat, lon
/** [parent, hash, node, confidence %, candidates, runner-up node, runner-up %] */
export type Tx = [number, string, number | null, number, number, number | null, number];
/** [transmission (-1: the sender), observer, ms after the first reception, SNR, RSSI] */
export type Rx = [number, number, number, number | null, number | null];
export type Packet = {
  h: string; t: number; type: string; route: string; scope?: boolean; hs: number; o: number | null; len: number;
  tx: Tx[]; rx: Rx[]; nobs: number; cut?: number; trace_snr?: number[];
};
export type PacketsDoc = { generated: number; count: number; nodes: Row[]; observers: Row[]; packets: Packet[] };
export type Place = { pk: string; name: string; lat: number | null; lon: number | null };

let loading: Promise<PacketsDoc | null> | null = null;
/** The packet list, fetched once; `fresh` fetches it again (a newer snapshot). */
export function loadPackets(fresh = false) {
  if (fresh || !loading) {
    loading = fetch("packets.json", { cache: "no-cache" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  }
  return loading;
}

/** The packet list once loaded: undefined while it loads, null when there is none. */
export function usePackets() {
  const [doc, setDoc] = useState<PacketsDoc | null | undefined>(undefined);
  useEffect(() => {
    let live = true;
    loadPackets().then((d) => { if (live) setDoc(d?.packets ? d : null); });
    return () => { live = false; };
  }, []);
  return doc;
}

const PACKET_TYPE = (): Record<string, string> => ({
  ADVERT: tr("Advert"), GRP_TXT: tr("Channel message"), GRP_DATA: tr("Channel data"), TXT_MSG: tr("Direct message"),
  ACK: tr("Acknowledgement"), PATH: tr("Path return"), REQ: tr("Request"), RESPONSE: tr("Response"),
  ANON_REQ: tr("Anonymous request"), TRACE: tr("Trace"), CONTROL: tr("Control"), MULTIPART: tr("Multipart"), RAW_CUSTOM: tr("Custom"),
});
export const packetType = (t: string) => PACKET_TYPE()[t] || t;

export const pNode = (P: PacketsDoc, i: number | null | undefined): Place | null =>
  i === null || i === undefined ? null : { pk: P.nodes[i][0], name: P.nodes[i][1], lat: P.nodes[i][2], lon: P.nodes[i][3] };
export const pObs = (P: PacketsDoc, i: number): Place => ({ pk: P.observers[i][0], name: P.observers[i][1], lat: P.observers[i][2], lon: P.observers[i][3] });

/** Each transmission's depth in the flood tree, 1 for the sender's first hop. */
export function packetDepths(p: Packet) {
  const depth: number[] = [];
  p.tx.forEach((t) => depth.push(t[0] >= 0 ? depth[t[0]] + 1 : 1));
  return depth;
}

export const searchKey = (value: unknown) => String(value ?? "").toLocaleLowerCase(locale()).normalize("NFD").replace(/\p{Diacritic}/gu, "");

/** The hash starts with q, or a repeater that sent or relayed it has a key or name that does. */
export function packetMatches(P: PacketsDoc, p: Packet, q: string) {
  if (!q || p.h.startsWith(q)) return true;
  return [p.o, ...p.tx.map((t) => t[2])].some((i) => i !== null && i !== undefined && (P.nodes[i][0].startsWith(q) || searchKey(P.nodes[i][1]).includes(q)));
}

export const clockTime = (t: number) => new Date(t * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit", second: "2-digit" });
export const clockDay = (t: number) => new Date(t * 1000).toLocaleString(locale(), { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });

/** A time span given in seconds (span() in web/js/70-node.js). */
export function span(seconds: number) {
  if (seconds < 3600) return tr`${fmt(seconds / 60, 0)} min`;
  if (seconds < 2 * 86400) return tr`${fmt(seconds / 3600, 1)} h`;
  return tr`${fmt(seconds / 86400, 1)} days`;
}
