// The score's pillars, one expandable bar each (pillarRows in web/js/60-overview.js): its share of the
// weight, its value and range, and what it measures once opened.
import { useId, useState } from "react";
import { fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";

export type Pillar = {
  key: string; name: string; weight: number; value: number | null; ci?: [number, number] | null; detail: string; detail_fr?: string;
  n_eff?: number; history_share?: number | null; measured_share?: number | null;
};

/** A health score's band: its name and colour. */
export const scoreBand = (v: number | null | undefined): [string, string] =>
  v == null ? [tr("No data"), "--idle"] : v >= 75 ? [tr("Healthy"), "--good"] : v >= 55 ? [tr("Degraded"), "--warning"]
    : v >= 35 ? [tr("Impaired"), "--serious"] : [tr("Critical"), "--critical"];

/** A pillar's effective weight: none without a value, scaled by the share it covers. */
export const pillarWeight = (p: Pick<Pillar, "value" | "weight" | "history_share" | "measured_share">) => p.value == null ? 0 : Math.max(0, p.weight) * (p.history_share ?? p.measured_share ?? 1);

function Row({ p, share }: { p: Pillar; share: number }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const W = 300;
  let detail = p.detail + ((p.n_eff ?? 0) > 0 ? " " + tr`Effective number of local repeaters after weighting: ${fmt(p.n_eff, 1)}.` : "");
  if (p.history_share != null) detail += " " + tr`The available history covers ${pct(p.history_share, 1)} of the week. The weight reflects that share.`;
  if (p.measured_share != null) detail += " " + tr`Measured on ${pct(p.measured_share, 0)} of the fleet in service. The weight reflects that share.`;
  return (
    <li className="border-b border-grid">
      <button type="button" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}
        className="grid min-h-11 w-full grid-cols-[minmax(9rem,14rem)_1fr_3rem] items-center gap-3 py-1.5 text-left hover:bg-surface-2">
        <span className="grid text-sm font-semibold">
          {tr(p.name)}
          <small className="text-xs font-normal text-ink-2">
            {tr`${fmt(share, share < 1 ? 2 : 1)}% weight`}{p.ci ? tr` · range ${fmt(p.ci[0], 0)}–${fmt(p.ci[1], 0)}` : ""}
          </small>
        </span>
        <svg aria-hidden viewBox={`0 0 ${W} 18`} width="100%" height={18} preserveAspectRatio="none">
          <rect x={0} y={5} width={W} height={8} fill="var(--s1-wash)" />
          <rect x={0} y={5} width={(W * (p.value || 0)) / 100} height={8} fill="var(--s1)" />
          {p.ci && <line x1={(W * p.ci[0]) / 100} x2={(W * p.ci[1]) / 100} y1={9} y2={9} stroke="var(--ink)" strokeWidth={2} opacity={0.55} />}
        </svg>
        <span className="text-right text-base font-bold tabular-nums">{fmt(p.value, 0)}</span>
      </button>
      <p id={id} hidden={!open} className="pb-3 text-sm text-ink-2">{detail}</p>
    </li>
  );
}

export function Pillars({ pillars, label }: { pillars: Pillar[]; label: string }) {
  const total = pillars.reduce((sum, p) => sum + pillarWeight(p), 0);
  return (
    <ul aria-label={label} className="border-t border-ink">
      {pillars.map((p) => <Row key={p.key} p={p} share={total ? (100 * pillarWeight(p)) / total : 0} />)}
    </ul>
  );
}
