// The row of controls over a table: search first, then the choices, then the chips. On a phone the
// search takes the whole line and the chips wrap, so no filter hides past the edge of the screen.
import type { ReactNode } from "react";
import { fmt } from "@/lib/format";
import { cn } from "./cn";

const FIELD = "h-10 rounded border border-axis bg-surface px-3 text-sm max-sm:h-11 max-sm:text-base";   // 16 px: iOS zooms into smaller ones

export function FilterBar({ label, children, chips, status }: { label?: string; children: ReactNode; chips?: ReactNode; status?: ReactNode }) {
  return (
    <div role={label ? "group" : undefined} aria-label={label} className="mb-3 grid grid-cols-[minmax(0,1fr)] gap-3">
      <div className="flex flex-wrap items-center gap-2">{children}</div>
      {chips}
      {status && <p role="status" className="text-xs text-ink-2">{status}</p>}
    </div>
  );
}

export function SearchField({ label, className, ...rest }: { label: string } & Omit<React.ComponentProps<"input">, "type">) {
  return <input type="search" aria-label={label} {...rest} className={cn(FIELD, "min-w-0 max-sm:flex-[1_1_12rem] sm:w-80", className)} />;
}

export function SelectField({ label, className, ...rest }: { label: string } & React.ComponentProps<"select">) {
  return <select aria-label={label} {...rest} className={cn(FIELD, "min-w-0 max-w-full max-sm:grow", className)} />;
}

export function Chips({ label, children }: { label: string; children: ReactNode }) {
  return <div role="group" aria-label={label} className="flex flex-wrap gap-2 max-sm:gap-1.5">{children}</div>;
}

/** A choice switched on or off; off, it is struck through and its mark fades, so the state is not colour alone. */
export function FilterChip({ on, onToggle, mark, count, children }: { on: boolean; onToggle(): void; mark?: ReactNode; count?: number; children: ReactNode }) {
  return (
    <button type="button" aria-pressed={on} onClick={onToggle}
      className="group inline-flex min-h-8 items-center gap-1.5 rounded border border-axis bg-surface px-2.5 text-sm hover:bg-surface-2 max-sm:min-h-10 aria-[pressed=false]:border-[var(--rule-2)] aria-[pressed=false]:bg-transparent aria-[pressed=false]:text-ink-2 aria-[pressed=false]:line-through">
      {mark && <span className="inline-flex group-aria-[pressed=false]:opacity-45">{mark}</span>}
      <span>{children}</span>
      {count !== undefined && <data value={count} className="text-xs text-ink-2 tabular-nums">{fmt(count, 0)}</data>}
    </button>
  );
}
