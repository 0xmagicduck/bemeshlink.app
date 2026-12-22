// What stands where content is missing: nothing to show, or not here yet. A failure is LoadFailed (it
// offers another try), a part of the report still arriving is SectionsNote.
import type { ReactNode } from "react";
import { cn } from "./cn";
import { StatusMark } from "./StatusMark";

/** Nothing to show: what that means, and the way on when there is one. `good` when the emptiness is good news. */
export function Empty({ title, children, action, good }: { title: ReactNode; children?: ReactNode; action?: ReactNode; good?: boolean }) {
  return (
    <div className="py-1">
      <p className="flex items-center gap-2 font-semibold">{good && <StatusMark status="up" size={14} decorative />}{title}</p>
      {children && <p className="mt-1 max-w-[60ch] text-sm text-ink-2">{children}</p>}
      {action && <div className="mt-3">{action}</div>}
    </div>
  );
}

/** Still arriving: the words, and still bars holding the place of the rows, so the page does not jump. */
export function Loading({ children, rows = 0 }: { children: ReactNode; rows?: number }) {
  return (
    <div>
      <p role="status" className="text-sm text-ink-2">{children}</p>
      {rows > 0 && <div aria-hidden className="mt-3 grid gap-px">{Array.from({ length: rows }, (_, i) => <i key={i} className="h-10 bg-surface-2/60" />)}</div>}
    </div>
  );
}

const MARK = { good: "up", warning: "uncertain", serious: "likely-down", critical: "down" } as const;

/** One thing to know before going on, led by the state's own mark: never a coloured stripe or a tinted box. */
export function Note({ tone = "serious", className, children, ...rest }: { tone?: keyof typeof MARK } & React.ComponentProps<"div">) {
  return (
    <div {...rest} className={cn("flex items-start gap-2 text-sm", className)}>
      <span className="mt-[3px] flex shrink-0"><StatusMark status={MARK[tone]} size={14} decorative /></span>
      <div className="min-w-0 max-w-[70ch]">{children}</div>
    </div>
  );
}
