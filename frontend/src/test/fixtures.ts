// Reports for view tests: home-report.json (its first-paint strings are pinned on the Python side
// in tests/test_summary.py), a stripped copy with no summary, areas, coverage or links, and
// simple-report.json: production cut down to what join, prefixes and regions read (the real radio
// preset, hash mix, prefix occupants, areas and score history).
import type { Report } from "@/lib/report";
import home from "./home-report.json";
import expert from "./expert-report.json";
import simple from "./simple-report.json";
import models from "./models-report.json";

export const fullReport = () => structuredClone(home) as unknown as Report;
export const simpleReport = () => structuredClone(simple) as unknown as Report;

export function strippedReport(): Report {
  const r = fullReport() as Record<string, unknown>;
  delete r.summary;
  delete r.areas;
  delete r.coverage;
  r.edges = [];
  return r as unknown as Report;
}

// The Expert data sections (traffic, observers, quality, validation…) cut from a production report
// (data/prod, 2026-12-18): a few rows per list, the nodes they name.

export const expertReport = () => ({ ...fullReport(), ...structuredClone(expert) }) as unknown as Report;

/** A small regional instance or a fresh store: none of the Expert data sections. */
export function bareReport(): Report {
  const r = expertReport() as unknown as Record<string, unknown>;
  for (const k of ["traffic", "quality", "validation", "collisions", "clock", "delivery", "airtime_accounting", "link_margins", "models", "prefixes", "signal"]) delete r[k];
  r.observers = [];
  const meta = r.meta as Record<string, unknown>;
  meta.sources = [];
  delete meta.receptions_excluded;
  return r as unknown as Report;
}

// The production report of 2026-12-18 trimmed to what the Expert overview, radio and planner read
// (frontend fixture script: a few nodes, the planner's lists near Brussels, no terrain grid).
export const modelsReport = () => structuredClone(models) as unknown as Report;

/** A fresh store or a small regional instance: none of the model sections. */
export function bareModelsReport(): Report {
  const r = strippedReport() as Record<string, unknown>;
  for (const k of ["score", "insights", "uptime", "quality", "traffic", "signal", "radio", "planner", "learned", "wardrive"]) delete r[k];
  return r as unknown as Report;
}
