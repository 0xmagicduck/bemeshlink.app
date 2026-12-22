// How a long Expert view stays short: its parts sit behind links of their own (#radio?part=receivers), one
// shown at a time, and what only a specialist opens is folded.
import type { ReactNode } from "react";
import { hashFor, useRoute, type ViewId } from "@/app/route";
import { tr } from "@/lib/i18n";

/** The links to a view's parts; the first part is the view's own address, with an empty id. */
export function Parts({ view, at, items }: { view: ViewId; at: string; items: { id: string; label: string }[] }) {
  return (
    <nav aria-label={tr("Parts of this view")}>
      <ul className="flex flex-wrap gap-2">
        {items.map((p) => (
          <li key={p.id}>
            <a href={hashFor(view, { part: p.id })} aria-current={p.id === at ? "page" : undefined}
              className="flex h-9 items-center rounded border border-ink/70 px-3 text-sm font-semibold transition-colors duration-150 hover:bg-surface-2 aria-[current]:bg-ink aria-[current]:text-page max-sm:h-11">{p.label}</a>
          </li>
        ))}
      </ul>
    </nav>
  );
}

/** The part the address asks for, or the first one. */
export function usePart(ids: string[]) {
  const { params } = useRoute();
  return ids.includes(params.part) ? params.part : "";
}

export function Fold({ summary, children }: { summary: ReactNode; children: ReactNode }) {
  return (
    <details>
      <summary className="w-max max-w-full cursor-pointer py-1 text-sm font-semibold max-sm:py-3">{summary}</summary>
      <div className="mt-2">{children}</div>
    </details>
  );
}
