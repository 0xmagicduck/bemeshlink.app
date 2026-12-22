// What every chart shares: an SVG filling its box's width (redrawn when the width changes, as
// responsive() did), the numbers folded under it for screen readers and copying, the empty note.
import { useLayoutEffect, useState, type ReactNode } from "react";
import { tr } from "@/lib/i18n";
import { cn } from "../cn";

export type Margin = { l: number; r: number; t: number; b: number };
export const MARGIN: Margin = { l: 44, r: 14, t: 10, b: 26 };

/** [callback ref for the chart's box, its width]: 600 before layout (and in tests), never under 280,
 *  as the old frame() measured it. A callback ref, so a chart that starts empty is measured once drawn. */
export function useWidth() {
  const [el, setEl] = useState<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    if (!el) return;
    setWidth(Math.round(el.clientWidth));
    const watch = new ResizeObserver(([entry]) => {
      const w = Math.round(entry.contentRect.width);
      if (w) setWidth((old) => (Math.abs(w - old) < 2 ? old : w));
    });
    watch.observe(el);
    return () => watch.disconnect();
  }, [el]);
  return [setEl, Math.max(280, width || 600)] as const;
}

export function frame(W: number, H: number, m: Margin = MARGIN) {
  return { W, H, m, iw: W - m.l - m.r, ih: H - m.t - m.b };
}

/** The chart's figure: its SVG (role img, named by `label`), then its data table. */
export function Chart({ label, W, H, box, children, after, className }: {
  label: string; W: number; H: number; box: (el: HTMLDivElement | null) => void; children: ReactNode; after?: ReactNode; className?: string;
}) {
  return (
    <div ref={box} className={cn("chart min-w-0", className)}>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img" aria-label={label || undefined}>{children}</svg>
      {after}
    </div>
  );
}

/** The numbers behind a chart, folded under it (chartData). With `onRow` a row's name opens it: the keyboard's way to what a click on the drawing does. */
export function ChartData({ head, rows, onRow }: { head: string[]; rows: string[][]; onRow?(index: number): void }) {
  if (!rows.length) return null;
  return (
    <details className="mt-1.5 text-xs">
      <summary className="w-max cursor-pointer text-ink-2 max-sm:py-3.5">{tr("Data table")}</summary>
      <div className="max-h-80 max-w-full overflow-auto">
        <table className="mt-1.5 w-full border-collapse">
          <thead>
            <tr>{head.map((h, i) => <th key={i} scope="col" className={cn("border-b border-ink px-2 py-1 font-semibold", i ? "text-right" : "text-left")}>{h}</th>)}</tr>
          </thead>
          <tbody>
            {rows.map((r, j) => (
              <tr key={j}>{r.map((v, i) => <td key={i} className={cn("border-b border-grid px-2 py-1", i ? "text-right tabular-nums whitespace-nowrap" : "text-left")}>{i === 0 && onRow ? <button type="button" className="text-left underline decoration-ink/30 underline-offset-2 max-sm:min-h-11" onClick={() => onRow(j)}>{v}</button> : v}</td>)}</tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

export const ChartEmpty = ({ text }: { text: string }) => <p data-empty className="py-3 text-sm text-ink-2">{text}</p>;
