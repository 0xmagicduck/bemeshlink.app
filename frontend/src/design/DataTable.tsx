// The sortable table of the old dashboard (table() in web/js/10-charts.js) on TanStack Table, with
// TanStack Virtual for long lists (every packet, every repeater): only the rows in view are in the
// DOM, spacer rows keep the scroll height, aria-rowcount/rowindex keep the count for screen readers.
// Sorting is the old one, not TanStack's: a new column sorts descending first, missing values stay
// last in both directions, and the view can keep the order in the URL (sort, dir).
import { useMemo, useRef, useState, type ReactNode } from "react";
import { tableFeatures, useTable, type ColumnDef, type RowData } from "@tanstack/react-table";
import { useVirtualizer } from "@tanstack/react-virtual";
import { fmt } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { cn } from "./cn";
import { Scroller } from "./Scroller";

export type Column<T extends RowData> = {
  key: string;
  name: string;
  /** A number: right-aligned, tabular. */
  num?: boolean;
  title?: string;
  className?: string;
  /** The cell; by default row[key], or a dash. */
  cell?: (row: T) => ReactNode;
  /** The value the column sorts by; by default row[key]. */
  value?: (row: T) => unknown;
  /** The cell that opens the row (a button, so Enter and Space work); by default the first column's.
   *  It names the row, so it stays in sight while the other columns scroll sideways. */
  open?: boolean;
};

type Props<T extends RowData> = {
  /** The table's accessible name. */
  label: string;
  caption?: ReactNode;
  columns: Column<T>[];
  data: T[];
  rowKey: (row: T) => string;
  /** The column sorted first and its direction (1 ascending, -1 descending, the default). */
  sort?: string;
  dir?: 1 | -1;
  onSort?: (key: string, dir: 1 | -1) => void;
  onRow?: (key: string, row: T) => void;
  /** Draw only the rows in view: for lists of hundreds or thousands of rows. */
  virtual?: boolean;
  className?: string;
};

const features = tableFeatures({});
const ROW_H = 33;   // estimated height of a row not yet drawn: a line of text and its padding

const at = (row: unknown, key: string) => (row as Record<string, unknown>)[key];

function sortRows<T extends RowData>(rows: T[], col: Column<T> | undefined, dir: 1 | -1) {
  if (!col) return rows;
  const val = col.value || ((r: T) => at(r, col.key));
  return rows.slice().sort((a, b) => {
    const x = val(a) as number, y = val(b) as number;
    if (x === y) return 0;
    if (x === null || x === undefined) return 1;
    if (y === null || y === undefined) return -1;
    return (x < y ? -1 : 1) * dir;
  });
}

export function DataTable<T extends RowData>({ label, caption, columns, data, rowKey, sort, dir, onSort, onRow, virtual = false, className }: Props<T>) {
  // the order starts from the props (the URL) and follows them when they change
  const [order, setOrder] = useState({ key: sort, dir: dir || -1, from: `${sort}:${dir}` });
  if (order.from !== `${sort}:${dir}`) setOrder({ key: sort, dir: dir || -1, from: `${sort}:${dir}` });
  const sortCol = columns.find((c) => c.key === order.key);
  const sorted = useMemo(() => sortRows(data, sortCol, order.dir), [data, sortCol, order.dir]);
  const named = columns.find((c) => c.open) || columns[0], opener = onRow ? named : null;

  const defs = useMemo(() => columns.map((c): ColumnDef<typeof features, T> => ({
    id: c.key,
    header: c.name,
    cell: ({ row }) => {
      const raw = c.cell ? null : at(row.original, c.key);
      const content = c.cell ? c.cell(row.original) : typeof raw === "number" ? fmt(raw, 2) : String(raw ?? "—");
      return c === opener ? (
        <button type="button" data-row-open className="inline-flex max-sm:min-h-11 items-center text-left outline-none">{content}</button>
      ) : content;
    },
  })), [columns, opener]);
  const table = useTable({ features, columns: defs, data: sorted, getRowId: rowKey });
  const rows = table.getRowModel().rows;

  const scroller = useRef<HTMLDivElement>(null);
  // rows are as tall as they are drawn (a packet row wraps to ~80 px on a phone): each drawn row is measured
  const virtualizer = useVirtualizer({
    count: virtual ? rows.length : 0, enabled: virtual, getScrollElement: () => scroller.current,
    estimateSize: () => ROW_H, measureElement: (el) => el.getBoundingClientRect().height || ROW_H,   // a hidden table measures 0
    overscan: 12, initialRect: { width: 0, height: 640 },
  });
  const items = virtual ? virtualizer.getVirtualItems() : null;
  const shown = items ? items.map((v) => v.index) : rows.map((_, i) => i);
  const padTop = items?.length ? items[0].start : 0;
  const padBottom = items?.length ? virtualizer.getTotalSize() - items[items.length - 1].end : 0;

  const sortBy = (key: string) => {
    const next = (order.key === key ? -order.dir : -1) as 1 | -1;
    setOrder((o) => ({ ...o, key, dir: next }));
    onSort?.(key, next);
  };
  const open = (ev: React.MouseEvent, key: string, row: T) => {
    if (!onRow || (ev.target as Element).closest("a, button:not([data-row-open])")) return;
    onRow(key, row);
  };
  const spacer = (h: number) => h > 0 && <tr aria-hidden><td colSpan={columns.length} style={{ height: h, padding: 0, border: 0 }} /></tr>;

  return (
    <Scroller scrollRef={scroller} inner={cn("max-h-[640px]", className)}>
      <table aria-label={label} aria-rowcount={virtual ? rows.length + 1 : undefined} className="w-full border-collapse text-sm">
        {caption && <caption className="pb-1 text-left text-xs text-ink-2">{caption}</caption>}
        <thead>
          <tr aria-rowindex={1}>
            {columns.map((c) => {
              const state = c.key === order.key ? (order.dir > 0 ? "ascending" : "descending") : "none";
              return (
                <th key={c.key} scope="col" aria-sort={state} title={c.title}
                  className={cn("sticky top-0 z-[1] border-b border-ink bg-page px-2 py-1.5 text-xs font-semibold",
                    state === "none" ? "text-ink-2" : "text-ink", c.num ? "text-right" : "text-left", c === named && "is-pinned left-0 z-[2]", c.className)}>
                  <button type="button" onClick={() => sortBy(c.key)} className={cn("inline-flex max-sm:min-h-11 items-center gap-1 text-inherit hover:text-ink", c.num ? "text-right" : "text-left")}>
                    {c.name}{state !== "none" && <span aria-hidden>{state === "ascending" ? "↑" : "↓"}</span>}
                  </button>
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {spacer(padTop)}
          {shown.map((i) => {
            const row = rows[i];
            return (
              <tr key={row.id} aria-rowindex={i + 2} data-index={items ? i : undefined} ref={items ? virtualizer.measureElement : undefined} onClick={onRow ? (ev) => open(ev, row.id, row.original) : undefined}
                className={cn("group/row hover:bg-surface-2", onRow && "cursor-pointer has-[[data-row-open]:focus-visible]:outline-2 has-[[data-row-open]:focus-visible]:-outline-offset-2 has-[[data-row-open]:focus-visible]:outline-ink")}>
                {row.getAllCells().map((cell, k) => {
                  const c = columns[k];
                  return (
                    <td key={cell.id} className={cn("border-b border-grid px-2 py-1.5 align-baseline",
                      c.num && "text-right tabular-nums whitespace-nowrap",
                      c === named && "is-pinned sticky left-0 z-[1] bg-page group-hover/row:bg-surface-2 max-sm:max-w-[45vw] max-sm:min-w-32 max-sm:[overflow-wrap:anywhere]", c.className)}>
                      <table.FlexRender cell={cell} />
                    </td>
                  );
                })}
              </tr>
            );
          })}
          {spacer(padBottom)}
          {!rows.length && <tr><td colSpan={columns.length} className="px-2 py-3 text-ink-2">{tr("No results")}</td></tr>}
        </tbody>
      </table>
    </Scroller>
  );
}
