// Reports for view tests: home-report.json (its first-paint strings are pinned on the Python side
// in tests/test_summary.py) and a stripped copy with no summary, areas, coverage or links.
import type { Report } from "@/lib/report";
import home from "./home-report.json";

export const fullReport = () => structuredClone(home) as unknown as Report;

export function strippedReport(): Report {
  const r = fullReport() as Record<string, unknown>;
  delete r.summary;
  delete r.areas;
  delete r.coverage;
  r.edges = [];
  return r as unknown as Report;
}

// The production report of 2026-12-18 trimmed to what the Expert overview, radio and planner read
// (frontend fixture script: a few nodes, the planner's lists near Brussels, no terrain grid).
import expert from "./expert-report.json";
export const expertReport = () => structuredClone(expert) as unknown as Report;

/** A fresh store or a small regional instance: none of the model sections. */
export function bareReport(): Report {
  const r = strippedReport() as Record<string, unknown>;
  for (const k of ["score", "insights", "uptime", "quality", "traffic", "signal", "radio", "planner", "learned", "wardrive"]) delete r[k];
  return r as unknown as Report;
}
