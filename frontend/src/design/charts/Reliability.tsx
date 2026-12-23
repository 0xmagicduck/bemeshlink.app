// Is a model right when it is sure? Each class of predicted chances against the share that came true, on the
// diagonal a perfect model would follow: the coverage map, the 24 h forecast and the packet chances read alike.
import { compact, pct, pctRange } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { TipRow, useTip } from "../Tip";
import { Chart, ChartData, frame, useWidth } from "./frame";
import { lin } from "./scale";

export type Dot = { predicted: number; observed: number; n: number; color?: string; ci95?: [number, number]; from?: number };

/** `from` ties a dot to an earlier prediction of the same class; `ci95` is the interval of what was observed;
 *  `cases` names what `n` counts. */
export function Reliability({ dots, cases, label = tr("Predicted against observed reception") }: { dots: Dot[]; cases: string; label?: string }) {
  const [box, W] = useWidth();
  const [tip, bind] = useTip();
  const { H, m, iw, ih } = frame(W, 280, { l: 44, r: 16, t: 10, b: 30 });
  const ci = dots.some((d) => d.ci95);
  const w = Math.min(iw, 2 * ih), X = lin(0, 1, m.l, m.l + w), Y = lin(0, 1, m.t + ih, m.t);
  return (
    <Chart box={box} W={W} H={H} label={label} after={<>
      <ChartData head={[tr("Predicted"), tr("Observed"), ...(ci ? [tr("95% interval")] : []), cases]}
        rows={dots.map((d) => [pct(d.predicted, 1), pct(d.observed, 1), ...(ci ? [d.ci95 ? pctRange(d.ci95) : "—"] : []), compact(d.n)])} />
      {tip}</>}>
      {[0, 0.25, 0.5, 0.75, 1].map((t) => (
        <g key={t}>
          <line x1={X(0)} x2={X(1)} y1={Y(t)} y2={Y(t)} stroke="var(--grid)" />
          <text x={m.l - 6} y={Y(t) + 4} textAnchor="end">{pct(t)}</text>
          <text x={X(t)} y={H - 10} textAnchor="middle">{pct(t)}</text>
        </g>
      ))}
      <line x1={X(0)} x2={X(1)} y1={Y(0)} y2={Y(1)} stroke="var(--ink-2)" strokeDasharray="4 3" />
      <text x={X(0) + 5} y={Y(1) + 12}>{tr("Observed")}</text>
      <text x={X(1)} y={Y(0) - 7} textAnchor="end">{tr("Predicted")}</text>
      {dots.map((d, i) => (
        <g key={i} stroke={d.color || "var(--data)"}>
          {d.ci95 && <line x1={X(d.predicted)} x2={X(d.predicted)} y1={Y(d.ci95[0])} y2={Y(d.ci95[1])} />}
          {d.from != null && <line x1={X(d.from)} x2={X(d.predicted)} y1={Y(d.observed)} y2={Y(d.observed)} stroke="var(--axis)" />}
          <circle cx={X(d.predicted)} cy={Y(d.observed)} r={5} fill={d.color || "var(--data)"} stroke="var(--surface)" strokeWidth={1.5}
            {...bind(() => <><TipRow k={tr("Predicted")} v={pct(d.predicted, 1)} /><TipRow k={tr("Observed")} v={pct(d.observed, 1)} />{d.ci95 && <TipRow k={tr("95% interval")} v={pctRange(d.ci95)} />}<TipRow k={cases} v={compact(d.n)} /></>)} />
        </g>
      ))}
    </Chart>
  );
}
