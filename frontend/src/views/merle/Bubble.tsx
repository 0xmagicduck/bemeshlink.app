// Merle's button, floating at the corner of every view on a desk and in the top bar on a phone, and what runs behind it wherever the visitor is: the private link,
// the reading of requests, and the panel's place when the page moves on.
import { useEffect, useRef } from "react";
import { LifeBuoy } from "lucide-react";
import { HAS_ASK, HAS_SUPPORT, MERLE } from "@/lib/page";
import { tr } from "@/lib/i18n";
import { cn } from "@/design/cn";
import { hashFor, useRoute } from "@/app/route";
import { useHidden } from "@/views/ask/session";
import { refresh, refreshAll } from "@/views/support/threads";
import { MerleMark } from "./MerleMark";
import { PANEL_ID, Panel } from "./Panel";
import { openPanel, patchPanel, takeLink, toChat, usePanel, useSmall } from "./panel";
import { Dot, useMood, useUnread } from "./Screen";

/** Requests are read every minute while the page is looked at, the one on screen every 15 s. */
function usePolling(onScreen?: string) {
  useEffect(() => {
    if (!HAS_SUPPORT) return;
    const tick = () => { if (!document.hidden) refreshAll(); };
    tick();
    const timer = setInterval(tick, 60_000);
    document.addEventListener("visibilitychange", tick);
    return () => { clearInterval(timer); document.removeEventListener("visibilitychange", tick); };
  }, []);
  useEffect(() => {
    if (!onScreen) return;
    const timer = setInterval(() => { if (!document.hidden) refresh(onScreen, true); }, 15_000);
    return () => clearInterval(timer);
  }, [onScreen]);
}

export function Bubble() {
  const { view, params, node } = useRoute();
  const { open, screen, thread } = usePanel(), hidden = useHidden(), small = useSmall(), mood = useMood(), fresh = useUnread();
  const button = useRef<HTMLButtonElement>(null), here = hashFor(view, params), asking = view === "ask", shown = !hidden && !asking;
  usePolling((open || asking) && screen === "thread" ? thread : undefined);

  useEffect(() => {
    const take = () => takeLink(here);
    take();
    addEventListener("hashchange", take);
    return () => removeEventListener("hashchange", take);
  }, [here]);

  // what was on screen belongs to the view that was open; on a phone the panel covers the page, so going anywhere closes it
  const was = useRef({ here, view, node });
  useEffect(() => {
    const before = was.current;
    was.current = { here, view, node };
    if (before.view !== view && !asking) patchPanel({ pinned: undefined, dropped: false });
    if (small && (before.here !== here || (node && node !== before.node))) patchPanel({ open: false });
  }, [here, view, node, small, asking]);
  useEffect(() => { if (asking && open) patchPanel({ open: false }); }, [asking, open]);      // the view draws the same screen

  // the map's key, its credit and the pages keep clear of the floating button (tokens.css: --bubble);
  // on a phone the message bar stays above the open panel's field
  useEffect(() => {
    if (!shown) return;
    document.documentElement.dataset.bubble = open && small ? "field" : "";
    return () => { delete document.documentElement.dataset.bubble; };
  }, [shown, open, small]);

  const name = HAS_ASK ? tr`Ask ${MERLE}` : tr("Help");
  return (
    <>
      {shown && (
        <button ref={button} type="button" aria-expanded={open} aria-controls={open ? PANEL_ID : undefined} aria-label={fresh ? `${name}. ${tr("New reply")}` : name} title={name}
          onClick={() => (open ? patchPanel({ open: false }) : openPanel())}
          className={cn("grid size-11 shrink-0 place-items-center rounded text-on-slab max-lg:relative max-lg:hover:bg-white/10 lg:fixed lg:right-4 lg:bottom-[calc(var(--atlas-foot,0px)+1rem)] lg:z-30 lg:size-[52px] lg:rounded-[11px] lg:border lg:border-slab lg:bg-slab lg:transition-transform lg:duration-150 lg:ease-chirp lg:hover:-translate-y-0.5 lg:active:translate-y-0 lg:dark:border-[var(--rule-2)]", open && "invisible")}>
          {HAS_ASK ? <MerleMark mood={mood === "human" ? "idle" : mood} size={50} className="max-lg:size-9" /> : <LifeBuoy size={24} aria-hidden />}
          {fresh && <Dot className="absolute -top-0.5 -right-0.5 size-4 lg:-top-1.5 lg:-right-1.5" />}
        </button>
      )}
      <Panel bubble={button} />
    </>
  );
}

/** From a repeater's sheet: the conversation, about that repeater. */
export const askAbout = (relay: string) => { toChat(); openPanel({ pinned: { relay }, dropped: false }); };
