// The frame of a view drawn as a sheet over the map (every Expert view, the Simple reading views):
// its title and lede, its sections, its band of key figures. Simple mode is airy, Expert dense.
import { useId, type ReactNode } from "react";
import { tr } from "@/lib/i18n";
import { cn } from "./cn";
import { StatusMark } from "./StatusMark";

/** `answer`: the view's question answered in one sentence, before any figure or chart. */
export function ViewPage({ title, answer, lede, actions, children }: { title: ReactNode; answer?: ReactNode; lede?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  const id = useId();
  return (
    <article aria-labelledby={id} className="mx-auto w-full max-w-[90rem] px-4 py-5 sm:px-5 sm:py-6 lg:px-8 lg:py-8 expert:py-5 lg:pr-[max(2rem,calc(var(--bubble,0px)+1.25rem))]">
      <header className="flex flex-wrap items-end gap-x-6 gap-y-3 border-b border-ink pb-4 expert:pb-3 max-sm:pb-3">
        <div className="min-w-0 flex-1">
          <h1 id={id} className="type-place text-xl">{title}</h1>
          {answer && <p className="mt-3 max-w-[62ch] text-lg">{answer}</p>}
          {lede && <p className="mt-2 max-w-[70ch] text-pretty text-sm text-ink-2">{lede}</p>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </header>
      <div className="mt-6 grid grid-cols-[minmax(0,1fr)] gap-10 expert:mt-5 expert:gap-7">{children}</div>
    </article>
  );
}

/** A titled part of a view; `aside` is a short note set against the title (a unit, a time span); `sub` for a part of a part. */
export function Section({ title, id, aside, children, className, sub }: { title: ReactNode; id?: string; aside?: ReactNode; children: ReactNode; className?: string; sub?: boolean }) {
  const head = useId(), H = sub ? "h3" : "h2";
  return (
    <section id={id} aria-labelledby={head} className={cn("min-w-0 scroll-mt-20", className)}>
      <div className="mb-3 flex flex-wrap items-baseline gap-x-4 gap-y-1 expert:mb-2">
        <H id={head} className={cn("type-title", sub ? "text-sm" : "text-lg expert:text-base")}>{title}</H>
        {aside && (typeof aside === "string" ? <p className="max-w-[80ch] text-xs text-ink-2">{aside}</p> : aside)}
      </div>
      {children}
    </section>
  );
}

type Tone = "good" | "warning" | "serious" | "critical";
const TONE: Record<Tone, string> = { good: "up", warning: "uncertain", serious: "likely-down", critical: "down" };

/** A band of key figures: each a label, its value and an optional note; a tone puts
 *  the state's mark before the label. */
export function Kpis({ items }: { items: { label: ReactNode; value: ReactNode; note?: ReactNode; tone?: Tone }[] }) {
  return (
    <ul aria-label={tr("Key figures")} className="grid grid-cols-[repeat(auto-fit,minmax(min(150px,100%),1fr))] border-t border-ink first:-mt-3 first:border-t-0">
      {items.map((k, i) => (
        <li key={i} data-tone={k.tone} className="border-b border-grid py-3 pr-3">
          <span className="block text-xs text-ink-2">{k.tone && <span className="mr-1"><StatusMark status={TONE[k.tone]} decorative /></span>}{k.label}</span>
          <span className="type-title block text-xl leading-tight tabular-nums">{k.value}</span>
          {k.note && <span className="block text-xs text-ink-2">{k.note}</span>}
        </li>
      ))}
    </ul>
  );
}
