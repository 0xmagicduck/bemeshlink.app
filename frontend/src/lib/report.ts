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
}

/** The JSON of a <script type="application/json"> element; the fallback when absent or unfilled. */
export function readJson<T>(id: string, fallback: T): T {
  const text = document.getElementById(id)?.textContent?.trim();
  if (!text || /^__[A-Z_]+__$/.test(text)) return fallback;
  return JSON.parse(text) as T;
}

let NODES = new Map<string, Node>();
let OBSERVERS = new Map<string, Report["observers"][number]>();

/** Index the current snapshot; called again when the live feed swaps in a newer report. */
export function indexReport(report: Report) {
  NODES = new Map(report.nodes.map((n) => [n.pk, n]));
  OBSERVERS = new Map((report.observers || []).map((o) => [o.id, o]));
}

export const nodeOf = (pk: string) => NODES.get(pk);

export const nameOf = (pk: string) => NODES.get(pk)?.name || OBSERVERS.get(pk)?.name || pk.slice(0, 8) || "?";

/** A place's name in the page language (region, area), as render.py localizes it. */
export const placeName = (o: Record<string, unknown>) =>
  String(o["name_" + document.documentElement.lang] || o.name || "");
