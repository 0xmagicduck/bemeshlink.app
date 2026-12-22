// Dot charts of the old charts (dotCI, dumbbell, scatter in web/js/10-charts.js).
import type { ReactNode } from "react";
import { fmt, fmtS } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { TipRow, useTip } from "../Tip";
import { Chart, ChartData, frame, useWidth } from "./frame";
import { fitName, lin, nameMargin, niceTicks } from "./scale";

const DOT = { r: 4.5, stroke: "var(--surface)", strokeWidth: 2 } as const;

/** One estimate per row with its 95 % interval (± 1.96 se); a row with a `pk` opens that repeater. */
export function DotCI({ items, name, unit = "", min, max, zero = true, onItem }: {
  items: { label: string; v: number; se?: number | null; color?: string; pk?: string; tip?: ReactNode }[];
  name?: string; unit?: string; min?: number; max?: number; zero?: boolean; onItem?: (pk: string) => void;
}) {
  const [box, W] = useWidth();
  const [tip, bind] = useTip();
  const rh = 22, title = name || tr("Index");
  const { H, m, iw, ih } = frame(W, items.length * rh + 40, { l: nameMargin(items.map((d) => d.label), W), r: 20, t: 8, b: 28 });
  const lo = Math.min(min ?? 0, ...items.map((d) => d.v - 1.96 * (d.se || 0))), hi = Math.max(max ?? 0, ...items.map((d) => d.v + 1.96 * (d.se || 0)));
  const X = lin(lo - 0.5, hi + 0.5, m.l, m.l + iw);
  const ticks = niceTicks(lo - 0.5, hi + 0.5, 6);
  const interval = (d: { v: number; se?: number | null }) => (d.se ? `${fmtS(d.v - 1.96 * d.se, 1)} … ${fmtS(d.v + 1.96 * d.se, 1)}` : "—");
  const label = `${name || ""}: ${items.slice(0, 12).map((d) => `${d.label} ${fmtS(d.v, 1)}${unit}`).join(", ")}${items.length > 12 ? "…" : ""}`;
  return (
    <Chart box={box} W={W} H={H} label={label}
      after={<><ChartData head={["", title, tr("95% interval")]} onRow={onItem && ((i) => items[i].pk && onItem(items[i].pk!))} rows={items.map((d) => [d.label, fmtS(d.v, 1) + unit, interval(d)])} />{tip}</>}>
      <g className="grid">{ticks.map((t) => <line key={t} x1={X(t)} x2={X(t)} y1={m.t} y2={m.t + ih} />)}</g>
      {ticks.map((t) => <text key={t} x={X(t)} y={H - 10} textAnchor="middle">{fmtS(t, 1) + unit}</text>)}
      {zero && <line x1={X(0)} x2={X(0)} y1={m.t} y2={m.t + ih} stroke="var(--ink-2)" strokeWidth={1} />}
      {items.map((d, i) => {
        const y = m.t + i * rh + rh / 2, c = d.color || "var(--data)";
        return (
          <g key={i}>
            <text x={m.l - 8} y={y + 4} textAnchor="end">{fitName(d.label, m.l)}</text>
            {!!d.se && <line x1={X(d.v - 1.96 * d.se)} x2={X(d.v + 1.96 * d.se)} y1={y} y2={y} stroke={c} strokeWidth={2} opacity={0.45} strokeLinecap="round" />}
            <circle cx={X(d.v)} cy={y} fill={c} {...DOT} />
            <rect x={0} y={y - rh / 2} width={W} height={rh} fill="transparent" className={d.pk && onItem ? "cursor-pointer" : undefined}
              onClick={d.pk && onItem ? () => onItem(d.pk!) : undefined}
              {...bind(() => <><b>{d.label}</b><TipRow k={title} v={fmtS(d.v, 1) + unit} />{d.se ? <TipRow k={tr("95% interval")} v={interval(d)} /> : null}{d.tip}</>)} />
          </g>
        );
      })}
    </Chart>
  );
}

/** Two values per repeater (a, b in dB) joined by a line; a row opens its repeater. */
export function Dumbbell({ items, aName, bName, onItem }: {
  items: { label: string; a: number; b: number; pk: string; tip?: ReactNode }[]; aName: string; bName: string; onItem?: (pk: string) => void;
}) {
  const [box, W] = useWidth();
  const [tip, bind] = useTip();
  const rh = 22;
  const { H, m, iw, ih } = frame(W, items.length * rh + 40, { l: nameMargin(items.map((d) => d.label), W), r: 20, t: 8, b: 28 });
  const vals = items.flatMap((d) => [d.a, d.b]);
  const X = lin(Math.min(...vals) - 1, Math.max(...vals) + 1, m.l, m.l + iw);
  const ticks = niceTicks(Math.min(...vals) - 1, Math.max(...vals) + 1, 6);
  return (
    <Chart box={box} W={W} H={H} label={`${aName} / ${bName}`}
      after={<><ChartData head={["", aName, bName]} onRow={onItem && ((i) => onItem(items[i].pk))} rows={items.map((d) => [d.label, fmt(d.a, 1) + " dB", fmt(d.b, 1) + " dB"])} />{tip}</>}>
      <g className="grid">{ticks.map((t) => <line key={t} x1={X(t)} x2={X(t)} y1={m.t} y2={m.t + ih} />)}</g>
      {ticks.map((t) => <text key={t} x={X(t)} y={H - 10} textAnchor="middle">{fmt(t, 1) + " dB"}</text>)}
      {items.map((d, i) => {
        const y = m.t + i * rh + rh / 2;
        return (
          <g key={i}>
            <text x={m.l - 8} y={y + 4} textAnchor="end">{fitName(d.label, m.l)}</text>
            <line x1={X(d.a)} x2={X(d.b)} y1={y} y2={y} stroke="var(--axis)" strokeWidth={2} />
            <circle cx={X(d.a)} cy={y} fill="var(--s2)" {...DOT} />
            <circle cx={X(d.b)} cy={y} fill="var(--s3)" {...DOT} />
            <rect x={0} y={y - rh / 2} width={W} height={rh} fill="transparent" className={onItem ? "cursor-pointer" : undefined}
              onClick={onItem ? () => onItem(d.pk) : undefined}
              {...bind(() => <><b>{d.label}</b><TipRow k={aName} v={fmt(d.a, 1) + " dB"} /><TipRow k={bName} v={fmt(d.b, 1) + " dB"} />{d.tip}</>)} />
          </g>
        );
      })}
    </Chart>
  );
}
