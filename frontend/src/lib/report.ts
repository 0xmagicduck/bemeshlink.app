// The report the page embeds (<script id="report">, render.py: dashboard_view) and the shell
// settings render.py adds (<script id="shell">). Read once; the live feed may swap the report later.
import type { Lang } from "./i18n";

export type Status = "up" | "uncertain" | "likely-down" | "down" | "idle" | "retired";

export interface Node {
  pk: string;
  name?: string;
  status?: Status;
  lat?: number | null;
  lon?: number | null;
  [key: string]: unknown;
}

export interface Problem {
  severity?: "critical" | "warning";
  simple_title?: string;
  simple_title_fr?: string;
  simple_title_nl?: string;
  simple_detail?: string;
  simple_detail_fr?: string;
  simple_detail_nl?: string;
  nodes?: string[];
  [key: string]: unknown;
}

export interface Summary {
  level?: "ok" | "warn" | "bad";
  repeaters_up?: number | null;
  repeaters_in_service?: number | null;
  coverage_people?: number | null;
  coverage_share?: number | null;
  relays_1h?: number | null;
  problems?: Problem[];
  [key: string]: unknown;
}

export interface Report {
  meta: { generated: number; window_h: number; region: Record<string, unknown>; [key: string]: unknown };
  summary?: Summary;
  nodes: Node[];
  edges: Record<string, unknown>[];
  observers: { id: string; name?: string; [key: string]: unknown }[];
  areas?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface Shell {
  lang: Lang;
  brand: string;
  region: string;
  links: { href: string; label: string }[];
  languages: { code: string; href: string; label: string }[];
  apiPage: string;
  networkLink: { href: string; label: string };
  generated: string;
  generatedIso: string;
  window: string;
  sources: string;
  compute: string;
  ask?: string;       // the assistant's name, when it answers on this server
  support?: boolean;  // a person can be written to on this server
}

/** The JSON of a <script type="application/json"> element; the fallback when absent or unfilled. */
export function readJson<T>(id: string, fallback: T): T {
  const text = document.getElementById(id)?.textContent?.trim();
  if (!text || /^__[A-Z_]+__$/.test(text)) return fallback;
  return JSON.parse(text) as T;
}

/** A repeater's clock from its signed adverts (report.clock.nodes[], clock.py). */
export interface Clock {
  pk: string;
  category: string;
  offset_s: number | null;
  drift_s_day?: number | null;
  reboots?: number;
  uptime_h?: number | null;
  good_before?: number | null;
}

/** A link seen from one end: out = from that node (report.edges[], both ways). */
export interface Neighbour { pk: string; w: number; d: number; snr_out: number | null; snr_in: number | null; pred_out: number | null; pred_in: number | null }

let NODES = new Map<string, Node>();
let OBSERVERS = new Map<string, Report["observers"][number]>();
let CLOCKS = new Map<string, Clock>();
let NEIGH = new Map<string, Neighbour[]>();

/** Index the current snapshot; called again when the live feed swaps in a newer report. */
export function indexReport(report: Report) {
  NODES = new Map(report.nodes.map((n) => [n.pk, n]));
  OBSERVERS = new Map((report.observers || []).map((o) => [o.id, o]));
  CLOCKS = new Map(((report.clock as { nodes?: Clock[] } | undefined)?.nodes || []).map((c) => [c.pk, c]));
  NEIGH = new Map();
  const add = (pk: string, n: Neighbour) => { if (!NEIGH.has(pk)) NEIGH.set(pk, []); NEIGH.get(pk)!.push(n); };
  for (const e of report.edges as { a: string; b: string; w: number; d: number; [k: string]: number | null | string }[]) {
    const n = (pk: string, out: string, inn: string) => ({ pk, w: e.w, d: e.d, snr_out: e["snr_" + out] as number | null, snr_in: e["snr_" + inn] as number | null,
      pred_out: e["pred_" + out] as number | null, pred_in: e["pred_" + inn] as number | null });
    add(e.a, n(e.b, "ab", "ba"));
    add(e.b, n(e.a, "ba", "ab"));
  }
}

export const clockOf = (pk: string) => CLOCKS.get(pk) || null;
export const neighboursOf = (pk: string) => NEIGH.get(pk) || [];
export const observerOf = (pk: string) => OBSERVERS.get(pk);

export const nodeOf = (pk: string) => NODES.get(pk);

export const nameOf = (pk: string) => NODES.get(pk)?.name || OBSERVERS.get(pk)?.name || pk.slice(0, 8) || "?";

/** A place's name in the page language (region, area), as render.py localizes it. */
export const placeName = (o: Record<string, unknown>) =>
  String(o["name_" + document.documentElement.lang] || o.name || "");
