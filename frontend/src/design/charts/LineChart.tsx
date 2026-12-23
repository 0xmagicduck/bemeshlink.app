// Time series (lineChart in web/js/10-charts.js) and the sparkline of table rows.
import { useState, type ReactNode } from "react";
import { compact, fmt } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { TipRow, useTip } from "../Tip";
import { Chart, ChartData, ChartEmpty, MARGIN, frame, useWidth } from "./frame";
import { leftFor, lin, niceTicks, textW } from "./scale";

type Value = number | null | undefined;
export type Series = { name: string; values: Value[]; color: string; area?: boolean };

type Props = {
  x: number[];
  series: Series[];
  /** A dashed reference line (a baseline), drawn under the series. */
  band?: Value[];
  bandName?: string;
  /** An x value as a short tick label, or in full (`long`) for the tip and the table. */
  fmtX: (x: number, long?: boolean) => string;
  fmtY?: (v: number) => string;
  yMin?: number;
  yMaxFixed?: number;
  height?: number;
  /** The screen-reader summary; by default each series' latest and highest value. */
  label?: string;
  /** false: no data table (a small chart whose numbers are already shown). */
  table?: boolean;
  /** The last point covers an hour that is not over: its segment is dashed, and it is not the latest value. */
  partialLast?: boolean;
  /** The x values to label; by default as many as fit, evenly spaced, and always the last. */
  xTicks?: number[];
  /** More tip lines for the point at index k. */
  extra?: (k: number) => ReactNode;
};

const finite = (v: Value): v is number => Number.isFinite(v);

export function LineChart(o: Props) {
  const [box, W] = useWidth();
  const [tip, bind] = useTip();
  const [cross, setCross] = useState<number | null>(null);
  const xs = o.x;
  const all = o.series.flatMap((se) => se.values.filter(finite));
  if (o.band) all.push(...o.band.filter(finite));
  if (!xs.length || !all.length) return <ChartEmpty text={tr("No observations for this chart.")} />;

  const fy = (v: Value) => (v === null || v === undefined ? "—" : o.fmtY ? o.fmtY(v) : fmt(v));
  const last = (se: Series) => se.values.slice(0, o.partialLast ? -1 : undefined).reverse().find(finite);
  const long = (i: number) => o.fmtX(xs[i], true) + (o.partialLast && i === xs.length - 1 ? ` (${tr("hour in progress")})` : "");
  const label = o.label || o.series.map((se) => `${se.name}: ${tr("latest")} ${fy(last(se))}, ${tr("max")} ${fy(Math.max(...se.values.filter(finite)))}`).join(" · ");
  const yMin = o.yMin ?? 0;
  const yTop = o.yMaxFixed ?? (Math.max(yMin, ...all) * 1.08 || 1);
  // without a unit of its own a chart counts things: no tick at half a packet, and none above a series of zeros
  const ticks = o.yMaxFixed == null && yMin === 0 && Math.max(...all) <= 0 ? [0] : niceTicks(yMin, yTop, 4).filter((t) => o.fmtY || Number.isInteger(t));
  const yLabel = (t: number) => (o.fmtY ? o.fmtY(t) : compact(t, yTop >= 1e4 ? 1e3 : undefined));   // 5k beside 10k, never 5,000
  const { H, m, iw, ih } = frame(W, o.height || 220, { ...MARGIN, l: leftFor(ticks.map(yLabel)) });
  const X = lin(xs[0], xs[xs.length - 1], m.l, m.l + iw), Y = lin(yMin, yTop, m.t + ih, m.t);
  // as many x labels as fit: the ends hug the axis, the middle ones are centred (1.5 widths apart)
  const xw = Math.max(textW(o.fmtX(xs[0])), textW(o.fmtX(xs[xs.length - 1])));
  const nx = Math.min(iw < 380 ? 3 : 6, xs.length, Math.max(2, Math.floor(iw / (1.5 * xw + 8)) + 1));
  // hours fall on a step people count in; the last one keeps its label, so the one it would touch goes
  const n = xs.length - 1, step = [1, 2, 3, 4, 6, 12, 24].find((s) => n / s <= nx) ?? Math.ceil(n / (nx - 1));
  const xLabels = [...Array.from({ length: Math.floor(n / step) + 1 }, (_, i) => i * step).filter((k) => X(xs[n]) - X(xs[k]) >= 1.5 * xw + 8), n];
  const bandPts = o.band ? xs.map((x, i) => (o.band![i] === null ? null : `${X(x)},${Y(o.band![i] as number)}`)).filter(Boolean) : [];

  // each series in runs of finite values: a gap in the data is a gap in the line
  const runs = (se: Series) => {
    const out: [number, number][][] = [[]];
    xs.forEach((x, i) => {
      const v = se.values[i];
      if (finite(v)) out[out.length - 1].push([X(x), Y(v)]);
      else if (out[out.length - 1].length) out.push([]);
    });
    return out.filter((r) => r.length);
  };
  const nearest = (ev: React.PointerEvent<Element>) => {
    const svg = (ev.currentTarget as SVGElement).ownerSVGElement!, r = svg.getBoundingClientRect();
    const px = ((ev.clientX - r.left) / (r.width || W)) * W;
    let k = 0, best = Infinity;
    xs.forEach((x, i) => { const d = Math.abs(X(x) - px); if (d < best) { best = d; k = i; } });
    return k;
  };
  const bandName = o.bandName || tr("Baseline");

  return (
    <Chart box={box} label={label} W={W} H={H} after={<>
      {o.table !== false && (
        <ChartData head={["", ...o.series.map((se) => se.name), ...(o.band ? [bandName] : [])]}
          rows={xs.map((_, i) => [long(i), ...o.series.map((se) => fy(se.values[i])), ...(o.band ? [fy(o.band[i])] : [])])} />
      )}
      {tip}
    </>}>
      <g className="grid">{ticks.map((t) => <line key={t} x1={m.l} x2={m.l + iw} y1={Y(t)} y2={Y(t)} />)}</g>
      {ticks.map((t) => <text key={t} x={m.l - 6} y={Y(t) + 4} textAnchor="end">{yLabel(t)}</text>)}
      {(o.xTicks ?? xLabels.map((k) => xs[k])).map((x) => (
        <text key={x} x={X(x)} y={H - 6} textAnchor={x === xs[0] ? "start" : x === xs[n] ? "end" : "middle"}>{o.fmtX(x)}</text>
      ))}
      <line x1={m.l} x2={m.l + iw} y1={m.t + ih} y2={m.t + ih} stroke="var(--axis)" />
      {bandPts.length > 1 && <polyline points={bandPts.join(" ")} fill="none" stroke="var(--ink-2)" strokeWidth={1.5} strokeDasharray="4 3" opacity={0.8} />}
      {o.series.map((se) => runs(se).map((pts, j) => {
        const [lx, ly] = pts[pts.length - 1];
        // the hour in progress stands apart from the whole hours before it
        const open = o.partialLast && lx === X(xs[xs.length - 1]) ? pts.slice(-2) : null;
        if (open) pts = pts.slice(0, -1);
        const end = pts.at(-1)?.[0] ?? lx;
        return (
          <g key={`${se.name}-${j}`}>
            {se.area && pts.length > 0 && <path d={`M${pts[0][0]},${m.t + ih} L${pts.map((p) => p.join(",")).join(" L")} L${end},${m.t + ih} Z`} fill={se.color} opacity={0.1} />}
            <polyline points={pts.map((p) => p.join(",")).join(" ")} fill="none" stroke={se.color} strokeWidth={2} />
            {open && <polyline points={open.map((p) => p.join(",")).join(" ")} fill="none" stroke={se.color} strokeWidth={2} strokeDasharray="3 3" opacity={0.6} />}
            <circle cx={lx} cy={ly} r={3} fill={se.color} stroke="var(--surface)" strokeWidth={1.5} />
          </g>
        );
      }))}
      {cross !== null && <line x1={X(xs[cross])} x2={X(xs[cross])} y1={m.t} y2={m.t + ih} stroke="var(--axis)" strokeWidth={1} />}
      <rect x={m.l} y={m.t} width={iw} height={ih} fill="transparent" {...bind((ev) => {
        const k = nearest(ev);
        setCross(k);
        return (
          <>
            <b>{long(k)}</b>
            {o.series.map((se) => <TipRow key={se.name} k={se.name} v={fy(se.values[k])} />)}
            {o.band && <TipRow k={bandName} v={fy(o.band[k])} />}
            {o.extra?.(k)}
          </>
        );
      }, () => setCross(null))} />
    </Chart>
  );
}

/** A small trend line for a table cell; named when given a label, else decorative. */
export function Sparkline({ values, width = 90, height = 22, label, domain }: { values: number[] | null | undefined; width?: number; height?: number; label?: string;
  /** The scale's ends; by default 0 to the highest value. Every row of a table on one domain compares. */
  domain?: [number, number] }) {
  if (!values || !values.length) return null;
  const [lo, hi] = domain ?? [0, Math.max(...values, 1)];
  const pts = values.map((v, i) => `${(i / (values.length - 1 || 1)) * (width - 4) + 2},${height - 2 - ((v - lo) / (hi - lo)) * (height - 4)}`).join(" ");
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
      <polyline points={pts} fill="none" stroke="var(--data)" strokeWidth={1.5} strokeLinejoin="round" />
    </svg>
  );
}
