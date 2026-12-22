// A matrix of places by hours. A cell says one of three things, each with its own look: a level (the
// more ink, the more there was), a true zero (an empty cell with its dot) and not observed (hatched),
// so a silent observer never reads as a silent network. `low` marks a level well under the usual one,
// `plain` an amount too small to be given a level.
import { useRef, useState } from "react";
import { tr } from "@/lib/i18n";
import { Scroller } from "./Scroller";
import { cn } from "./cn";

export type HeatCell = {
  /** 0 to 1 of the scale; null when nothing was observed. */
  value: number | null;
  low?: boolean;
  plain?: boolean;
  /** What the cell holds, in words. */
  label: string;
};
export type HeatRow = { key: string; name: string; note?: string; cells: HeatCell[] };

const PLAIN = "bg-surface-2/50 shadow-[inset_0_0_0_1px_var(--rule-2)]";
const RowName = ({ row, link }: { row: HeatRow; link?: boolean }) => (
  <>
    <span className={cn("block truncate", link && "underline decoration-ink/30 underline-offset-2 group-hover:decoration-ink")}>{row.name}</span>
    {row.note && <span className="block truncate text-xs text-ink-2">{row.note}</span>}
  </>
);
const ink = (v: number) => `color-mix(in oklab, var(--data) ${Math.round(8 + 72 * Math.min(1, v))}%, var(--page))`;

/** `cols`: one label per hour; a label is drawn every `every` columns. `onRow` makes the names buttons.
 *  `scale`: the steps the levels are cut into, named in the key; by default a continuous "less to more". */
export function Heat({ label, cols, rows, every = 3, corner, onRow, scale }: {
  label: string; cols: { key: string | number; label: string; title: string }[]; rows: HeatRow[]; every?: number; corner?: string; onRow?(key: string): void;
  scale?: { value: number; label: string }[];
}) {
  const [at, setAt] = useState<[number, number] | null>(null);
  const [stop, setStop] = useState<[number, number]>([0, cols.length - 1]);   // the one cell in the tab order: the latest hour first
  // new data may hold fewer rows or hours: there is always one cell to tab to
  const [tabR, tabC] = [Math.min(stop[0], rows.length - 1), Math.min(stop[1], cols.length - 1)];
  const grid = useRef<HTMLTableElement>(null);
  const move = (ev: React.KeyboardEvent, r: number, c: number) => {
    const to = { ArrowLeft: [r, c - 1], ArrowRight: [r, c + 1], ArrowUp: [r - 1, c], ArrowDown: [r + 1, c], Home: [r, 0], End: [r, cols.length - 1] }[ev.key];
    if (!to) return;
    ev.preventDefault();
    grid.current?.querySelector<HTMLElement>(`[data-at="${to[0]}:${to[1]}"]`)?.focus();
  };
  const cell = at && rows[at[0]]?.cells[at[1]];
  const has = (is: (c: HeatCell) => boolean | undefined) => rows.some((r) => r.cells.some(is));
  return (
    <div className="min-w-0">
      <p className="mb-2 min-h-5 text-sm" aria-hidden>
        {cell ? <><b>{rows[at![0]].name}</b> <span className="tabular-nums">{cols[at![1]].title}</span> <span className="text-ink-2">{cell.label}</span></>
          : <span className="text-ink-2">{tr("Point at a cell to read it.")}</span>}
      </p>
      <Scroller>
        <table ref={grid} role="grid" aria-label={label} className="w-full border-separate border-spacing-px" onPointerLeave={() => setAt(null)}>
          <thead>
            <tr>
              <th scope="col" className="is-pinned sticky left-0 z-[2] bg-page pr-2 text-left text-xs font-normal text-ink-2">{corner}</th>
              {cols.map((c, i) => (
                <th key={c.key} scope="col" aria-label={c.title} className="h-5 min-w-5 p-0 text-left text-2xs font-normal text-ink-2">
                  <span aria-hidden className="block w-0 whitespace-nowrap">{i % every === 0 ? c.label : ""}</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, r) => (
              <tr key={row.key}>
                <th scope="row" className="is-pinned sticky left-0 z-[1] max-w-40 bg-page pr-2 text-left text-sm font-normal whitespace-nowrap sm:max-w-56">
                  {onRow ? <button type="button" onClick={() => onRow(row.key)} className="group block w-full min-w-0 text-left max-sm:min-h-11"><RowName row={row} link /></button> : <RowName row={row} />}
                </th>
                {row.cells.map((x, c) => (
                  <td key={c} role="gridcell" data-at={`${r}:${c}`} data-state={x.value === null ? "none" : x.value > 0 ? "value" : "zero"} tabIndex={tabR === r && tabC === c ? 0 : -1}
                    aria-label={`${x.label}${x.low ? ` (${tr("under its usual level")})` : ""}`}
                    onPointerEnter={() => setAt([r, c])} onFocus={() => { setAt([r, c]); setStop([r, c]); }} onBlur={() => setAt(null)} onKeyDown={(ev) => move(ev, r, c)}
                    className={cn("relative h-7 min-w-5 p-0 outline-offset-0 max-sm:h-11", x.value === null ? "hatch" : x.plain && x.value ? PLAIN : "bg-surface-2/50")}
                    style={x.value && !x.plain ? { background: ink(x.value) } : undefined}>
                    {x.value === 0 && <i aria-hidden className="absolute inset-0 m-auto size-1 rounded-full bg-[var(--rule-2)]" />}
                    {/* a notch, with a paper line round it: it holds on the palest and the darkest cell */}
                    {x.low && <svg aria-hidden viewBox="0 0 8 8" className="absolute right-0 bottom-0 size-2.5"><path d="M8 0v8H0Z" fill="var(--ink)" stroke="var(--page)" /></svg>}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </Scroller>
      <ul aria-label={tr("Key")} className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
        {scale ? scale.map((s) => <li key={s.label} className="flex items-center gap-1.5"><i aria-hidden className="size-3" style={{ background: ink(s.value) }} />{s.label}</li>)
          : <li className="flex items-center gap-1.5"><span aria-hidden className="flex">{[0, 0.33, 0.67, 1].map((v) => <i key={v} className="size-3" style={{ background: ink(v) }} />)}</span>{tr("Less to more")}</li>}
        {has((c) => c.plain && !!c.value) && <li className="flex items-center gap-1.5"><i aria-hidden className={cn("size-3", PLAIN)} />{tr("Too little to compare")}</li>}
        {has((c) => c.value === 0) && <li className="flex items-center gap-1.5"><i aria-hidden className="relative size-3 bg-surface-2/50"><i className="absolute inset-0 m-auto size-1 rounded-full bg-[var(--rule-2)]" /></i>{tr("Zero")}</li>}
        {has((c) => c.value === null) && <li className="flex items-center gap-1.5"><i aria-hidden className="hatch size-3" />{tr("Not observed")}</li>}
        {has((c) => c.low) && <li className="flex items-center gap-1.5"><svg aria-hidden viewBox="0 0 8 8" className="size-2.5"><path d="M8 0v8H0Z" fill="var(--ink)" /></svg>{tr("Under its usual level")}</li>}
      </ul>
    </div>
  );
}
