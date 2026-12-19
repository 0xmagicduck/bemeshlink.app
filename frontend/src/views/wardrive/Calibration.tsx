// Reliability diagram (wdCalib in the old 65-wardrive.js): pings grouped by predicted chance, the
// share answered against the prediction, a square plot with the diagonal of a perfect model.
import { compact, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { TipRow, useTip } from "@/design/Tip";
import { Chart, ChartData, frame, useWidth } from "@/design/charts/frame";
import { lin } from "@/design/charts/scale";

export type Bin = { lo: number; hi: number; n: number; predicted: number; observed: number };

export function Calibration({ model, corrected }: { model?: Bin[]; corrected?: Bin[] }) {
  const [box, W] = useWidth();
  const [tip, bind] = useTip();
  const { H, m, iw, ih } = frame(W, 260, { l: 44, r: 16, t: 10, b: 30 });
  const sz = Math.min(iw, ih);
  const X = lin(0, 1, m.l, m.l + sz), Y = lin(0, 1, m.t + ih, m.t + ih - sz);
  const ticks = [0, 0.25, 0.5, 0.75, 1];
  const series = [
    { name: tr("Model as assumed"), bins: model || [], color: "var(--ink-2)" },
    { name: tr("Corrected"), bins: corrected || [], color: "var(--s1)" },
  ].filter((s) => s.bins.length);
  const rows = series.flatMap((s) => s.bins.map((b) => [`${s.name} · ${pct(b.lo)}–${pct(b.hi)}`, pct(b.predicted, 1), pct(b.observed, 1), compact(b.n)]));

  return (
    <Chart box={box} label={tr("Predicted chance against the share of pings answered")} W={W} H={H}
      after={<><ChartData head={["", tr("Predicted"), tr("Answered"), tr("Pings")]} rows={rows} />{tip}</>}>
      <g className="grid">
        {ticks.map((t) => <g key={t}><line x1={X(0)} x2={X(1)} y1={Y(t)} y2={Y(t)} /><line x1={X(t)} x2={X(t)} y1={Y(0)} y2={Y(1)} /></g>)}
      </g>
      {ticks.map((t) => <g key={t}>
        <text x={m.l - 6} y={Y(t) + 4} textAnchor="end">{pct(t)}</text>
        <text x={X(t)} y={H - 10} textAnchor="middle">{pct(t)}</text>
      </g>)}
      <line x1={X(0)} y1={Y(0)} x2={X(1)} y2={Y(1)} stroke="var(--ink-2)" strokeDasharray="4 3" />
      <text x={X(0) + 4} y={Y(1) + 10}>{tr("Answered")}</text>
      <text x={X(1)} y={Y(0) - 7} textAnchor="end">{tr("Predicted")}</text>
      {series.map((s) => {
        const max = Math.max(...s.bins.map((b) => b.n), 1);
        return (
          <g key={s.name}>
            <polyline points={s.bins.map((b) => `${X(b.predicted)},${Y(b.observed)}`).join(" ")} fill="none" stroke={s.color} strokeWidth={1.5} opacity={0.8} />
            {s.bins.map((b, i) => (
              <circle key={i} cx={X(b.predicted)} cy={Y(b.observed)} r={3 + 5 * Math.sqrt(b.n / max)} fill={s.color} opacity={0.85} stroke="var(--surface)" strokeWidth={1}
                {...bind(() => <>
                  <b>{s.name} · {pct(b.lo)}–{pct(b.hi)}</b>
                  <TipRow k={tr("Predicted")} v={pct(b.predicted, 1)} /><TipRow k={tr("Answered")} v={pct(b.observed, 1)} /><TipRow k={tr("Pings")} v={compact(b.n)} />
                </>)} />
            ))}
          </g>
        );
      })}
    </Chart>
  );
}
