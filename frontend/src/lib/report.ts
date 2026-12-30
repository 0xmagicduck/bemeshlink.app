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

// ---- What the network suffered and where it gets stuck (incidents.py, areareach.py, history.py). Every section is
// optional: a report published by an older version has none, and all but traffic arrive after the first paint (useSections).
export type CauseCode = "observer" | "radio_settings" | "restart" | "neighbours" | "reboots" | "night" | "busy" | "flapping" | "unknown";
export type ActionCode = "check_observer" | "check_radio" | "check_power" | "check_neighbours" | "check_battery" | "lower_traffic" | "check_power_antenna";
/** `last`: the last sign of life; `start`: when the outage was declared, later. `cut` only while it lasts. */
export interface Incident {
  pk: string; area: string | null; last: number | null; start: number; end: number | null; status: Status; importance: number;
  impact: { cut?: string[]; n_cut?: number; relays_24h_before: number | null };
  cause: { code: CauseCode; evidence?: Record<string, unknown> };   // something seen at that moment, never a proof
  action: ActionCode;
}
export interface IncidentsSection {
  from: number;
  counts: { open: number; open_followed: number; closed_7d: number; started_24h: number; ended_24h: number; listed: number };
  areas_closed?: Record<string, number>;   // outages ended in 7 days, by province
  items: Incident[];
  groups: { area: string; from: number; to: number; nodes: string[]; n: number; chance: number }[];
}
export interface Bottlenecks {
  legal_duty: number;
  busy: { pk: string; duty_1h: number; duty_24h: number; share: number | null; single: boolean; high: boolean; action: "lower_traffic" }[];
  single: { pk: string; cut: string[]; n_cut: number; action: "add_path" }[];
  channel: { median: number | null; observers: { id: string; load: number }[]; measured_at: number;
    areas: Record<string, { load: number | null; repeaters: number; peak: { hour: number; airtime_s: number; ratio: number } | null }> };
  worst_hours: { t: number; airtime_s: number; ratio: number }[];
  by_hour: (number | null)[];   // 24, local hours
}
/** 168 hours from t0, aligned with the `hours` strings of history.json; null: not known. */
export interface WeekHours {
  t0: number; packets: (number | null)[]; relays: (number | null)[]; airtime_s: (number | null)[]; out: (number | null)[]; known: number[]; started: number[];
}
/** traffic.heat[area], aligned with traffic.hours. `seen` near 0: nobody was listening. */
export interface AreaHeat { relays: (number | null)[]; usual: (number | null)[]; seen: number[]; repeaters: number; few: boolean }
export interface ReachCell { sent: number; heard: number; share: number | null; ci95: [number, number] | null }
export type ReachCells = { unscoped?: ReachCell; scoped?: ReachCell };
export interface AreaReach {
  source: string; window_h: number; min_floods: number; floods: number;
  areas: Record<string, { observers: number; measured: boolean; scopes: ("unscoped" | "scoped")[]; reason: null | "deaf" | "no_observer"; sent: number }>;
  pairs: { from: string; to: string; text: ReachCells; all: ReachCells; trend: { now: number; before: number; observers: number; days: number } | null }[];
  observers: { id: string; area: string; heard: number; heard_own_area: number; used: boolean; scopes: ("unscoped" | "scoped")[] }[];
}
/** uptime.week: [this week, the one before] on the same repeaters, absent while `reason` is set. */
type Weeks = { repeaters?: number; up?: [number, number]; outages?: [number, number]; relays?: [number, number] };
export type UptimeWeek = Weeks & { reason: null | "rules" | "history" | "collection"; from: number | null; areas: Record<string, Weeks> };

export interface Report {
  meta: { generated: number; window_h: number; region: Record<string, unknown>; [key: string]: unknown };
  summary?: Summary;
  nodes: Node[];
  edges: Record<string, unknown>[];
  observers: { id: string; name?: string; [key: string]: unknown }[];
  areas?: Record<string, unknown>;
  incidents?: IncidentsSection;
  bottlenecks?: Bottlenecks;
  hours?: WeekHours;
  area_reach?: AreaReach;
  [key: string]: unknown;
}

export interface Shell {
  lang: Lang;
  brand: string;
  region: string;
  links: { href: string; label: string }[];
  about?: { href: string; label: string }[];   // the pages the national home names (render.py: _about_links)
  credits?: { href: string; label: string }[]; // the analyzers the packets come from (config.py: data_credits)
  languages: { code: string; href: string; label: string }[];
  apiPage: string;
  networkLink: { href: string; label: string };
  generated: string;
  generatedIso: string;
  window: string;
  sources: string;
  compute: string;
  parts?: Record<string, string>;   // heavy grids in files beside the page (lib/page.ts: usePart)
  ask?: string;       // the assistant's name, when it answers on this server
  support?: boolean;  // this server has the page /support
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
