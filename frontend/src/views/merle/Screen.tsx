// What the bubble's panel and the Ask view both draw: the requests still open, then the conversation with Merle, the
// form to a person or one request. One live region says what happened, never the words as they arrive.
import { useEffect, useRef } from "react";
import { ChevronRight } from "lucide-react";
import { HAS_ASK, HAS_SUPPORT } from "@/lib/page";
import { locale, tr } from "@/lib/i18n";
import { cn } from "@/design/cn";
import { Conversation, isOff, spoken } from "@/views/ask/Conversation";
import { useTurns } from "@/views/ask/session";
import { Form } from "@/views/support/Form";
import { Thread } from "@/views/support/Thread";
import { categoryName, unread, useKnown, useLoaded } from "@/views/support/threads";
import type { Mood } from "./MerleMark";
import { toThread, usePanel, useSmall } from "./panel";

export function useMood(): Mood {
  const last = useTurns().at(-1), { screen } = usePanel();
  if (screen === "thread") return "human";
  return isOff(last) ? "off" : last?.state === "waiting" ? "thinking" : last?.state === "writing" ? "answering" : "idle";
}

export const Dot = ({ className }: { className?: string }) => <span className={cn("size-3 shrink-0 rounded-full border-2 border-slab bg-sun", className)} />;

/** Whether a person answered something the visitor has not read. */
export const useUnread = () => { const all = useLoaded(); return useKnown().some((k) => unread(k, all)); };

/** One row for each request that is open or holds something unread. */
function Requests({ panel }: { panel: boolean }) {
  const known = useKnown(), all = useLoaded(), { screen, thread } = usePanel();
  const rows = known.filter((k) => {
    const t = all[k.secret];
    return t !== "lost" && !(screen === "thread" && thread === k.secret) && (typeof t !== "object" || t.state !== "closed" || unread(k, all));
  });
  if (!rows.length) return null;
  return (
    <ul aria-label={tr("My requests")} className={panel ? "max-h-32 shrink-0 overflow-y-auto border-b border-ink bg-surface" : "border-y border-ink"}>
      {rows.map((k) => {
        const t = all[k.secret], fresh = unread(k, all);
        return (
          <li key={k.secret} className="border-b border-grid last:border-b-0">
            <button type="button" onClick={() => toThread(k.secret)} className={cn("flex min-h-11 w-full items-center gap-2.5 py-1.5 text-left text-sm hover:bg-surface-2 focus-visible:-outline-offset-2", panel && "px-4")}>
              {fresh && <Dot />}
              <span className="min-w-0 flex-1 truncate"><b className="font-semibold">{categoryName(k.category)}</b>{" "}
                <span className="text-xs text-ink-2">{new Date(k.at * 1000).toLocaleDateString(locale(), { day: "numeric", month: "short" })}</span></span>
              <span className="text-xs">{fresh ? <b>{tr("New reply")}</b> : typeof t !== "object" ? "" : { waiting: tr("Waiting"), answered: tr("Answered"), closed: tr("Closed") }[t.state]}</span>
              <ChevronRight size={15} aria-hidden className="shrink-0 text-ink-2" />
            </button>
          </li>
        );
      })}
    </ul>
  );
}

/** « New reply » when one arrives in the request on screen. */
function useReply(secret?: string) {
  const all = useLoaded(), t = secret ? all[secret] : undefined;
  const last = typeof t === "object" ? t.messages.at(-1) : undefined, first = useRef<{ secret?: string; id?: number }>({});
  if (first.current.secret !== secret) first.current = { secret };
  if (last) first.current.id ??= last.id;
  return last?.from === "human" && last.id !== first.current.id;
}

export function Screen({ panel = false }: { panel?: boolean }) {
  const at = usePanel(), small = useSmall(), last = useTurns().at(-1);
  const screen = at.screen === "chat" && !HAS_ASK ? "form" : at.screen === "thread" && !at.thread ? "chat" : at.screen;
  const reply = useReply(screen === "thread" ? at.thread : undefined);
  const root = useRef<HTMLDivElement>(null), shown = useRef(screen + at.thread);
  // another screen takes the focus on its title, or on the field of the conversation where that opens no keyboard
  useEffect(() => {
    if (shown.current === screen + at.thread) return;
    shown.current = screen + at.thread;
    const el = root.current!;
    (el.querySelector<HTMLElement>(screen === "chat" && !small ? "[data-autofocus]" : "[data-title]") ?? el).focus({ preventScroll: true });
    if (!panel) scrollTo(0, 0);
  }, [screen, at.thread, small, panel]);
  return (
    <div ref={root} tabIndex={-1} className={panel ? "flex min-h-0 flex-1 flex-col outline-none" : "grid max-w-[46rem] grid-cols-[minmax(0,1fr)] gap-6 outline-none"}>
      {HAS_SUPPORT && <Requests panel={panel} />}
      {screen === "chat" ? <Conversation panel={panel} /> : screen === "form" ? <Form panel={panel} /> : <Thread key={at.thread} secret={at.thread!} panel={panel} />}
      <p role="status" className="sr-only">{screen === "chat" ? spoken(last) : reply ? tr("New reply") : ""}</p>
    </div>
  );
}
