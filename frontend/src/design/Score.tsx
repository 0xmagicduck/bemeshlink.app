// A health score's look, wherever one shows (regions, home, overview): green only while healthy,
// then earth, more ink = worse, the figure always beside it. State colours stay for repeaters: a score of 62 is not "uncertain".
import { tr } from "@/lib/i18n";
import { cn } from "./cn";

export type Band = { label: string; fill: string; ink: string; none?: boolean };

/** A score's band: its name, its fill and the ink that reads on that fill. */
export function scoreBand(v: number | null | undefined): Band {
  if (v === null || v === undefined) return { label: tr("No data"), fill: "var(--page)", ink: "var(--ink)", none: true };
  const [step, label] = v >= 75 ? [1, tr("Healthy")] : v >= 55 ? [2, tr("Degraded")] : v >= 35 ? [3, tr("Impaired")] : [4, tr("Critical")];
  return { label, fill: `var(--score-${step})`, ink: `var(--on-score-${step})` };
}

/** The key's sample: a square of the band's fill, hatched when there is no score. */
export function ScoreSwatch({ value, className }: { value: number | null | undefined; className?: string }) {
  const b = scoreBand(value);
  return <i aria-hidden className={cn("inline-block size-3 shrink-0 rounded-[2px] border border-[var(--rule-2)]", b.none && "hatch", className)} style={{ backgroundColor: b.fill }} />;
}
