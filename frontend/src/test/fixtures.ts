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
