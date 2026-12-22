// The radio model's own charts (plScatter, histo and calibPlot in the old web/js/64-radio.js), on the
// shared chart frame: same scales, ticks and labels as before.
import { Fragment } from "react";
import { compact, fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { TipRow, useTip } from "@/design/Tip";
import { Chart, ChartEmpty, frame, useWidth } from "@/design/charts/frame";
import { fitTicks, lin, niceTicks, textW } from "@/design/charts/scale";

type Fit = { ok?: boolean; mu: number; beta: number; xbar: number };
/** [km, posterior mean SNR, its sd, kind (0 observer, 1 repeater, 2 never decoded), heard, attempts, decoded, P(blocked), terrain loss] */
export type LinkRow = [number, number, number, 0 | 1 | 2, number, number, number, number, number | null];

const KIND = [() => tr("Observer-measured"), () => tr("Repeater-measured"), () => tr("Never decoded")];
const KIND_INK = ["var(--s1)", "var(--s2)", "var(--ink-2)"];

/** Mean SNR of every link against distance, with the fitted law, the naive fit and the decode threshold. */
export function PathLoss({ rows, model: M, naive, showSilent }: { rows: LinkRow[]; model: Fit & { c: number; path_loss_exponent: number }; naive?: Fit | null; showSilent: boolean }) {
  const [box, W] = useWidth();
  const [tip, bind] = useTip();
  const pts = rows.filter((r) => showSilent || r[3] !== 2).sort((a, b) => Number(b[3] === 2) - Number(a[3] === 2));
  if (!pts.length) return <ChartEmpty text={tr("No link.")} />;
  const { H, m, iw, ih } = frame(W, 340, { l: 44, r: 30, t: 12, b: 30 });
  const lx = (d: number) => Math.log10(Math.max(d, 0.1));
  const x0 = Math.min(-0.7, ...pts.map((r) => lx(r[0]))), x1 = Math.max(1.7, ...pts.map((r) => lx(r[0])));
  const ys = pts.map((r) => r[1]).sort((a, b) => a - b);
  const q = (p: number) => ys[Math.min(ys.length - 1, Math.floor(p * ys.length))];
  const y0 = Math.min(M.c - 10, q(0.01)), y1 = Math.max(20, q(0.995));
  const X = lin(x0, x1, m.l, m.l + iw), Y = lin(y0, y1, m.t + ih, m.t);
  const cy = (v: number) => Y(Math.max(y0, Math.min(y1, v)));
  const km = [0.2, 0.5, 1, 2, 5, 10, 20, 50, 100].filter((d) => lx(d) >= x0 && lx(d) <= x1);
  const kmShown = fitTicks(km.map((d) => `${d} km`), km.map((d) => X(lx(d))));
  const line = (f: (x: number) => number) => Array.from({ length: 9 }, (_, k) => { const x = x0 + ((x1 - x0) * k) / 8; return `${X(x)},${cy(f(x))}`; }).join(" ");
  return (
    <Chart box={box} W={W} H={H} after={tip}
      label={tr`Mean SNR of ${rows.length} links against distance; fitted path-loss exponent ${fmt(M.path_loss_exponent, 2)}`}>
      <g className="grid">
        {niceTicks(y0, y1, 6).map((t) => <line key={t} x1={m.l} x2={m.l + iw} y1={Y(t)} y2={Y(t)} />)}
        {km.map((d) => <line key={d} x1={X(lx(d))} x2={X(lx(d))} y1={m.t} y2={m.t + ih} />)}
      </g>
      {niceTicks(y0, y1, 6).map((t) => <text key={t} x={m.l - 6} y={Y(t) + 4} textAnchor="end">{fmt(t, 0)}</text>)}
      {km.map((d, i) => kmShown[i] && <text key={d} x={X(lx(d))} y={H - 10} textAnchor="middle">{d + " km"}</text>)}
      <line x1={m.l} x2={m.l + iw} y1={Y(M.c)} y2={Y(M.c)} stroke="var(--critical)" strokeWidth={1} />
      {pts.map((p, i) => {
        const silent = p[3] === 2;
        return (
          <circle key={i} cx={X(lx(p[0]))} cy={cy(p[1])} r={silent ? 2.4 : 3.6} fill={KIND_INK[p[3]]} opacity={silent ? 0.28 : 0.6}
            stroke={silent ? "none" : "var(--surface)"} strokeWidth={1}
            {...bind(() => <>
              <b>{KIND[p[3]]()}</b>
              <TipRow k={tr("Distance")} v={fmt(p[0], 2) + " km"} />
              <TipRow k={tr("Link mean (posterior)")} v={`${fmt(p[1], 1)} ± ${fmt(p[2], 1)} dB`} />
              <TipRow k={tr("Packets heard")} v={p[4]} />
              {p[5] >= 0 && <TipRow k={tr("Decoded / attempts")} v={`${compact(p[6])} / ${compact(p[5])}`} />}
              {silent && <TipRow k={tr("P(blocked)")} v={pct(p[7])} />}
              {p[8] != null && <TipRow k={tr("Terrain loss")} v={fmt(p[8], 1) + " dB"} />}
            </>)} />
        );
      })}
      {naive?.ok && <polyline points={line((x) => naive.mu + naive.beta * (x - naive.xbar))} fill="none" stroke="var(--s2)" strokeWidth={2} strokeDasharray="5 4" />}
      <polyline points={line((x) => M.mu + M.beta * (x - M.xbar))} fill="none" stroke="var(--ink)" strokeWidth={2} />
      <text data-over x={m.l + iw - 4} y={Y(M.c) - 4} textAnchor="end">{tr`decode threshold ${fmt(M.c, 1)} dB`}</text>
    </Chart>
  );
}

type Mark = { x: number; label: string; color: string; dash?: string; right?: boolean };

/** Receptions per SNR bin, with vertical marks (thresholds). */
export function Histogram({ bins, marks, step = 0.5 }: { bins: [number, number][]; marks: Mark[]; step?: number }) {
  const [box, W] = useWidth();
  const [tip, bind] = useTip();
  const xs = bins.map((b) => b[0]);
  const x0 = Math.min(...xs, ...marks.map((k) => k.x)) - 1, x1 = Math.max(...xs, ...marks.map((k) => k.x)) + 1.5;
  const max = Math.max(...bins.map((b) => b[1]), 1);
  // the marks' labels on as many rows above the plot as they need: a label takes the first row where it
  // overlaps none, on its side of the line, turned to the other side where it would leave the chart
  const px = lin(x0, x1, 44, W - 14);
  const rows: [number, number][][] = [];
  const placed = marks.map((k) => {
    const w = textW(k.label), at = px(k.x);
    const right = k.right ? at + 4 + w <= W : at - 4 - w < 0;
    const span: [number, number] = right ? [at + 4, at + 4 + w] : [at - 4 - w, at - 4];
    let row = rows.findIndex((r) => r.every(([a, b]) => span[1] + 6 < a || b + 6 < span[0]));
    if (row < 0) row = rows.push([]) - 1;
    rows[row].push(span);
    return { right, row };
  });
  const { H, m, iw, ih } = frame(W, 208 + 12 * rows.length, { l: 44, r: 14, t: 10 + 12 * rows.length, b: 26 });
  const X = lin(x0, x1, m.l, m.l + iw), Y = lin(0, max * 1.08, m.t + ih, m.t);
  const bw = Math.max(1, X(x0 + step) - X(x0) - 1);
  return (
    <Chart box={box} W={W} H={H} label={marks.map((k) => k.label).join(" · ")} after={tip}>
      <g className="grid">{niceTicks(0, max * 1.08, 4).map((t) => <line key={t} x1={m.l} x2={m.l + iw} y1={Y(t)} y2={Y(t)} />)}</g>
      {niceTicks(0, max * 1.08, 4).map((t) => <text key={t} x={m.l - 6} y={Y(t) + 4} textAnchor="end">{compact(t)}</text>)}
      {niceTicks(x0, x1, 8).map((t) => <text key={t} x={X(t)} y={H - 8} textAnchor="middle">{fmt(t, 0) + " dB"}</text>)}
      {bins.map(([x, n]) => (
        <rect key={x} x={X(x)} y={Y(n)} width={bw} height={m.t + ih - Y(n)} fill="var(--s1)"
          {...bind(() => <><b>{`SNR ${fmt(x, 1)} … ${fmt(x + step, 1)} dB`}</b><TipRow k={tr("Receptions")} v={compact(n)} /></>)} />
      ))}
      {marks.map((k, i) => (
        <Fragment key={i}>
          <line x1={X(k.x)} x2={X(k.x)} y1={m.t - 4} y2={m.t + ih} stroke={k.color} strokeWidth={1.5} strokeDasharray={k.dash} />
          <text x={X(k.x) + (placed[i].right ? 4 : -4)} y={20 + placed[i].row * 12} textAnchor={placed[i].right ? "start" : "end"}>{k.label}</text>
        </Fragment>
      ))}
      <line x1={m.l} x2={m.l + iw} y1={m.t + ih} y2={m.t + ih} stroke="var(--axis)" />
    </Chart>
  );
}

type Bin = { bin: [number, number]; predicted: number; calibrated: number | null; observed: number; attempts: number };

/** Fitted and calibrated packet probabilities against the observed reception, bin by bin. */
export function Calibration({ items }: { items: Bin[] }) {
  const [box, W] = useWidth();
  const [tip, bind] = useTip();
  const { H, m, iw, ih } = frame(W, 280, { l: 44, r: 16, t: 10, b: 30 });
  const sz = Math.min(iw, ih);
  const X = lin(0, 1, m.l, m.l + sz), Y = lin(0, 1, m.t + ih, m.t + ih - sz);
  const ticks = [0, 0.25, 0.5, 0.75, 1];
  return (
    <>
      <ul className="mb-2 flex gap-4 text-xs text-ink-2">
        <li><i aria-hidden className="mr-1.5 inline-block size-2.5 bg-[var(--s2)] align-[-1px]" />{tr("Fitted")}</li>
        <li><i aria-hidden className="mr-1.5 inline-block size-2.5 bg-[var(--s1)] align-[-1px]" />{tr("Calibrated")}</li>
      </ul>
      <Chart box={box} W={W} H={H} label={tr("Predicted against observed reception")} after={tip}>
        <g className="grid">{ticks.map((t) => <Fragment key={t}><line x1={X(0)} x2={X(1)} y1={Y(t)} y2={Y(t)} /><line x1={X(t)} x2={X(t)} y1={Y(0)} y2={Y(1)} /></Fragment>)}</g>
        {ticks.map((t) => <Fragment key={t}>
          <text x={m.l - 6} y={Y(t) + 4} textAnchor="end">{pct(t)}</text>
          <text x={X(t)} y={H - 10} textAnchor="middle">{pct(t)}</text>
        </Fragment>)}
        <line x1={X(0)} y1={Y(0)} x2={X(1)} y2={Y(1)} stroke="var(--ink-2)" strokeDasharray="4 3" />
        <text x={X(0) + 4} y={Y(1) + 10}>{tr("Observed")}</text>
        <text x={X(1)} y={Y(0) - 7} textAnchor="end">{tr("Predicted")}</text>
        {items.map((c, i) => {
          const content = () => <>
            <b>{tr`Fitted ${pct(c.bin[0])}–${pct(c.bin[1])}`}</b>
            <TipRow k={tr("Fitted")} v={pct(c.predicted, 1)} /><TipRow k={tr("Calibrated")} v={pct(c.calibrated, 1)} />
            <TipRow k={tr("Observed")} v={pct(c.observed, 1)} /><TipRow k={tr("Attempts")} v={compact(c.attempts)} />
          </>;
          return (
            <g key={i}>
              {c.calibrated != null && <line x1={X(c.predicted)} x2={X(c.calibrated)} y1={Y(c.observed)} y2={Y(c.observed)} stroke="var(--axis)" />}
              {([[c.predicted, "--s2"], [c.calibrated, "--s1"]] as const).map(([p, color]) => p == null ? null : (
                <circle key={color} cx={X(p)} cy={Y(c.observed)} r={5} fill={`var(${color})`} stroke="var(--surface)" strokeWidth={1.5} {...bind(content)} />
              ))}
            </g>
          );
        })}
      </Chart>
    </>
  );
}

/** A chart's key: a swatch and a name per series. */
export function Legend({ items, children }: { items: [string, string][]; children?: React.ReactNode }) {
  return (
    <ul className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-2">
      {items.map(([label, color]) => <li key={label}><i aria-hidden className="mr-1.5 inline-block size-2.5 align-[-1px]" style={{ background: color }} />{label}</li>)}
      {children}
    </ul>
  );
}

/** A chart's caption: what it shows and how to read it. */
export const Cap = ({ children }: { children: React.ReactNode }) => <p className="mb-2 max-w-[75ch] text-xs text-ink-2">{children}</p>;
