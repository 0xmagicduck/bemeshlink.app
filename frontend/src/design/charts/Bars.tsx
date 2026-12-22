// Bars of the old charts (barsH, columns, segBar, grouped in web/js/10-charts.js).
import type { ReactNode } from "react";
import { compact, fmt, fmtS, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { TipRow, useTip } from "../Tip";
import { Chart, ChartData, frame, useWidth } from "./frame";
import { GLYPHS, statusOf } from "@/lib/status";
import { StatusMark } from "../StatusMark";
import { barRight, fitName, lin, nameMargin, niceTicks, textW } from "./scale";

/** Horizontal bars, longest = widest; labels on the left, values at the bar's end. */
export function BarsH({ items, fmt: fv0, unit }: {
  items: { label: string; value: number; color?: string; tip?: ReactNode }[];
  fmt?: (v: number) => string; unit?: string;
}) {
  const [box, W] = useWidth();
  const [tip, bind] = useTip();
  const bh = 18, gap = 8;
  const fv = (v: number) => (fv0 ? fv0(v) : compact(v));
  const { H, m, iw } = frame(W, items.length * (bh + gap) + 12, { l: nameMargin(items.map((d) => d.label), W), r: 56, t: 6, b: 6 });
  const max = Math.max(...items.map((d) => d.value), 1e-9);
  return (
    <Chart box={box} W={W} H={H} label={items.map((d) => `${d.label}: ${fv(d.value)}`).join(" · ")}
      after={<><ChartData head={["", unit || tr("Value")]} rows={items.map((d) => [d.label, fv0 ? fv0(d.value) : fmt(d.value)])} />{tip}</>}>
      {items.map((d, i) => {
        const y = m.t + i * (bh + gap), w = Math.max(1, (d.value / max) * iw);
        return (
          <g key={i}>
            <text x={m.l - 8} y={y + bh / 2 + 4} textAnchor="end">{fitName(d.label, m.l)}</text>
            <path d={barRight(m.l, y, w, bh)} fill={d.color || "var(--data)"} />
            <text x={m.l + w + 6} y={y + bh / 2 + 4}>{fv(d.value)}</text>
            <rect x={0} y={y - gap / 2} width={W} height={bh + gap} fill="transparent"
              {...bind(() => <><b>{d.label}</b><TipRow k={unit || tr("Value")} v={fv0 ? fv0(d.value) : fmt(d.value)} />{d.tip}</>)} />
          </g>
        );
      })}
    </Chart>
  );
}

/** Vertical columns over a category axis (a histogram); a label every k-th column so none collide. */
export function Columns({ items, xName = "", unit, height = 200 }: {
  items: { label: string; value: number }[]; xName?: string; unit?: string; height?: number;
}) {
  const [box, W] = useWidth();
  const [tip, bind] = useTip();
  const { H, m, iw, ih } = frame(W, height);
  const max = Math.max(...items.map((d) => d.value), 1);
  const Y = lin(0, max * 1.08, m.t + ih, m.t);
  const ticks = niceTicks(0, max * 1.08, 4);
  const slot = iw / items.length, bw = Math.min(24, slot - 2);
  const widest = Math.max(...items.map((d) => textW(String(d.label)))) + 6;
  const every = Math.max(1, Math.ceil(widest / slot));
  const name = unit || tr("Count");
  return (
    <Chart box={box} W={W} H={H} label={`${xName} ${items.map((d) => `${d.label}: ${fmt(d.value, 0)}`).join(" · ")}`.trim()}
      after={<><ChartData head={[xName, name]} rows={items.map((d) => [d.label, fmt(d.value, 0)])} />{tip}</>}>
      <g className="grid">{ticks.map((t) => <line key={t} x1={m.l} x2={m.l + iw} y1={Y(t)} y2={Y(t)} />)}</g>
      {ticks.map((t) => <text key={t} x={m.l - 6} y={Y(t) + 4} textAnchor="end">{compact(t)}</text>)}
      {items.map((d, i) => {
        const x = m.l + i * slot + (slot - bw) / 2, y = Y(d.value), h = m.t + ih - y, r = Math.min(4, h / 2, bw / 2);
        return (
          <g key={i}>
            {h > 0 && <path d={`M${x},${m.t + ih} v-${h - r} a${r},${r} 0 0 1 ${r},-${r} h${bw - 2 * r} a${r},${r} 0 0 1 ${r},${r} v${h - r} Z`} fill="var(--data)" />}
            {i % every === 0 && <text x={x + bw / 2} y={H - 8} textAnchor="middle">{d.label}</text>}
            <rect x={m.l + i * slot} y={m.t} width={slot} height={ih} fill="transparent"
              {...bind(() => <><b>{xName} {d.label}</b><TipRow k={name} v={fmt(d.value, 0)} /></>)} />
          </g>
        );
      })}
      <line x1={m.l} x2={m.l + iw} y1={m.t + ih} y2={m.t + ih} stroke="var(--axis)" />
    </Chart>
  );
}

/** Parts of a whole in one bar; the legend over it carries the numbers. A part with a `status` takes the
 *  state's colour, its shape in the legend and, where the bar is wide enough, on the bar itself. */
export function SegBar({ parts }: { parts: { label: string; value: number; color?: string; status?: string }[] }) {
  const [box, W] = useWidth();
  const [tip, bind] = useTip();
  const tot = parts.reduce((a, p) => a + p.value, 0) || 1;
  let x = 0;
  return (
    <div ref={box} className="chart min-w-0">
      <ul data-legend className="mt-1 mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
        {parts.map((p) => (
          <li key={p.label} className="flex items-center gap-1.5">{p.status ? <StatusMark status={p.status} decorative />
            : <i aria-hidden className="size-2.5 rounded-[2px]" style={{ background: p.color }} />}{`${p.label} · ${fmt(p.value, 0)} (${pct(p.value / tot)})`}</li>
        ))}
      </ul>
      <svg viewBox={`0 0 ${W} 26`} width="100%" height={26} aria-hidden="true">
        {parts.map((p, i) => {
          const w = (p.value / tot) * W, at = x;
          if (w <= 0) return null;
          x += w;
          const s = p.status ? statusOf(p.status) : null, g = s && GLYPHS[s.shape];
          return <g key={i} {...bind(() => <><b>{p.label}</b><TipRow k={tr("Count")} v={fmt(p.value, 0)} /><TipRow k={tr("Share")} v={pct(p.value / tot, 1)} /></>)}>
            <rect x={at + (i ? 1 : 0)} y={2} width={Math.max(0, w - (i ? 2 : 1))} height={22} rx={4} fill={s ? `var(${s.color})` : p.color} />
            {g && w >= 26 && <path d={g.d} transform={`translate(${at + w / 2 - 8} 5)`} fill={g.fill ? "var(--page)" : "none"} stroke={g.fill ? "none" : "var(--page)"} strokeWidth={g.fill ? 0 : g.width} />}
          </g>;
        })}
      </svg>
      {tip}
    </div>
  );
}

/** Two bars per row (a, b) on one scale of dB, as absolute values. */
export function Grouped({ items, names }: { items: { label: string; a: number | null; b: number | null; tip?: ReactNode }[]; names: [string, string] }) {
  const [box, W] = useWidth();
  const [tip, bind] = useTip();
  const rh = 34;
  const { H, m, iw, ih } = frame(W, items.length * rh + 34, { l: nameMargin(items.map((d) => d.label), W), r: 50, t: 6, b: 26 });
  const max = Math.max(0.5, ...items.flatMap((d) => [Math.abs(d.a || 0), Math.abs(d.b || 0)]));
  const X = lin(0, max * 1.1, m.l, m.l + iw);
  const ticks = niceTicks(0, max * 1.1, 5);
  return (
    <Chart box={box} W={W} H={H} label={names.join(" / ")}
      after={<><ChartData head={["", ...names]} rows={items.map((d) => [d.label, fmtS(d.a, 2) + " dB", fmtS(d.b, 2) + " dB"])} />{tip}</>}>
      <g className="grid">{ticks.map((t) => <line key={t} x1={X(t)} x2={X(t)} y1={m.t} y2={m.t + ih} />)}</g>
      {ticks.map((t) => <text key={t} x={X(t)} y={H - 8} textAnchor="middle">{fmt(t, 1) + " dB"}</text>)}
      {items.map((d, i) => {
        const y = m.t + i * rh + 4;
        return (
          <g key={i}>
            <text x={m.l - 8} y={y + 15} textAnchor="end">{fitName(d.label, m.l)}</text>
            {([[d.a, "var(--s2)", 0], [d.b, "var(--s1)", 13]] as const).map(([v, c, off]) => (
              <path key={off} d={barRight(m.l, y + off, Math.max(1, X(Math.abs(v || 0)) - m.l), 11)} fill={c} />
            ))}
            <rect x={0} y={y - 2} width={W} height={rh} fill="transparent"
              {...bind(() => <><b>{tr`Without ${d.label}`}</b><TipRow k={names[0]} v={fmtS(d.a, 2) + " dB"} /><TipRow k={names[1]} v={fmtS(d.b, 2) + " dB"} />{d.tip}</>)} />
          </g>
        );
      })}
    </Chart>
  );
}
