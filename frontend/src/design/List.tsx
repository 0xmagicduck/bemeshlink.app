// Rows and small labels every view shares: a list of repeaters, incidents or areas reads the same
// everywhere (mark, title, meta, trailing figure), and a row is one target of at least 44 px.
import type { ReactNode } from "react";
import { cn } from "./cn";

/** A framed block set on the page or over the map: hairline of ink, 4 px radius, no shadow. */
export function Plate({ className, ...rest }: React.ComponentProps<"div">) {
  return <div {...rest} className={cn("rounded border border-ink bg-surface p-4", className)} />;
}

export function List({ label, children, className }: { label: string; children: ReactNode; className?: string }) {
  return <ul aria-label={label} className={cn("border-t border-ink", className)}>{children}</ul>;
}

/** One row. `mark` leads (a StatusMark), `trailing` is a figure or a tag at the end; with `onOpen` or `href` the whole row is the control. */
export function ListRow({ mark, title, meta, trailing, onOpen, href, current }: {
  mark?: ReactNode; title: ReactNode; meta?: ReactNode; trailing?: ReactNode; onOpen?(): void; href?: string; current?: boolean;
}) {
  const body = (
    <>
      {mark !== undefined && <span className="mt-[3px] flex w-4 shrink-0 justify-center self-start">{mark}</span>}
      <span className="min-w-0 flex-1">
        <span className="block font-semibold leading-snug [overflow-wrap:anywhere]">{title}</span>
        {meta && <span className="block text-xs text-ink-2">{meta}</span>}
      </span>
      {trailing && <span className="shrink-0 text-right text-sm tabular-nums">{trailing}</span>}
    </>
  );
  const row = "flex min-h-11 w-full items-center gap-3 py-2 text-left text-sm";
  const live = cn(row, "rounded hover:bg-surface-2 -mx-2 w-[calc(100%+1rem)] px-2 focus-visible:-outline-offset-2", current && "bg-surface-2");
  return (
    <li className="border-b border-grid">
      {href ? <a href={href} aria-current={current || undefined} className={live}>{body}</a>
        : onOpen ? <button type="button" onClick={onOpen} aria-current={current || undefined} className={live}>{body}</button>
          : <div className={row}>{body}</div>}
    </li>
  );
}

/** A short word beside a name ("cut", "seed"). A state is a StatusMark, not a tag. */
export function Tag({ children, title, className }: { children: ReactNode; title?: string; className?: string }) {
  return <span title={title} className={cn("inline-block rounded-sm border border-[var(--rule-2)] px-1 text-xs font-normal whitespace-nowrap text-ink-2", className)}>{children}</span>;
}
