// What the bubble's panel and the Ask view both draw: the requests to support still open, then the conversation with
// Merle. One live region says what happened, never the words as they arrive.
import { ChevronRight } from "lucide-react";
import { HAS_SUPPORT } from "@/lib/page";
import { locale, tr } from "@/lib/i18n";
import { cn } from "@/design/cn";
import { Conversation, isOff, spoken } from "@/views/ask/Conversation";
import { useTurns } from "@/views/ask/session";
import { categoryName, requestPage, unread, useKnown, useLoaded } from "@/views/support/threads";
import type { Mood } from "./MerleMark";

export function useMood(): Mood {
  const last = useTurns().at(-1);
  return isOff(last) ? "off" : last?.state === "waiting" ? "thinking" : last?.state === "writing" ? "answering" : "idle";
}

export const Dot = ({ className }: { className?: string }) => <span className={cn("size-3 shrink-0 rounded-full border-2 border-slab bg-sun", className)} />;

/** Whether support answered something the visitor has not read. */
export const useUnread = () => { const all = useLoaded(); return useKnown().some((k) => unread(k, all)); };

/** One row for each request that is open or holds something unread. */
function Requests({ panel }: { panel: boolean }) {
  const all = useLoaded(), rows = useKnown().filter((k) => {
    const t = all[k.secret];
    return t !== "lost" && (t?.state !== "closed" || unread(k, all));
  });
  if (!rows.length) return null;
  return (
    <ul aria-label={tr("My requests")} className={panel ? "max-h-32 shrink-0 overflow-y-auto border-b border-ink bg-surface" : "border-y border-ink"}>
      {rows.map((k) => {
        const t = all[k.secret], fresh = unread(k, all);
        return (
          <li key={k.secret} className="border-b border-grid last:border-b-0">
            <a href={requestPage(k)} className={cn("flex min-h-11 w-full items-center gap-2.5 py-1.5 text-left text-sm hover:bg-surface-2 focus-visible:-outline-offset-2", panel && "px-4")}>
              {fresh && <Dot />}
              <span className="min-w-0 flex-1 truncate"><b className="font-semibold">{(k.category === "other" && typeof t === "object" && t.title) || categoryName(k.category)}</b>{" "}
                <span className="text-xs text-ink-2">{new Date(k.at * 1000).toLocaleDateString(locale(), { day: "numeric", month: "short" })}</span></span>
              <span className="text-xs">{fresh ? <b>{tr("New reply")}</b> : typeof t !== "object" ? "" : { waiting: tr("Waiting"), answered: tr("Answered"), closed: tr("Closed") }[t.state]}</span>
              <ChevronRight size={15} aria-hidden className="shrink-0 text-ink-2" />
            </a>
          </li>
        );
      })}
    </ul>
  );
}

export function Screen({ panel = false }: { panel?: boolean }) {
  return (
    <div className={panel ? "flex min-h-0 flex-1 flex-col" : "grid max-w-[46rem] grid-cols-[minmax(0,1fr)] gap-6"}>
      {HAS_SUPPORT && <Requests panel={panel} />}
      <Conversation panel={panel} />
      <p role="status" className="sr-only">{spoken(useTurns().at(-1))}</p>
    </div>
  );
}
