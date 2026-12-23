// The bubble's panel: beside the page on a desk (the page stays usable), the whole screen on a phone.
import { useEffect, type RefObject } from "react";
import { Dialog, DropdownMenu } from "radix-ui";
import { Ellipsis, LifeBuoy, X } from "lucide-react";
import { HAS_ASK, MERLE } from "@/lib/page";
import { tr } from "@/lib/i18n";
import { useRoute } from "@/app/route";
import { notify } from "@/app/notice";
import { cn } from "@/design/cn";
import { setHidden } from "@/views/ask/session";
import { useLoaded } from "@/views/support/threads";
import { MerleMark } from "./MerleMark";
import { patchPanel, usePanel, useSmall } from "./panel";
import { Screen, useMood } from "./Screen";

export const PANEL_ID = "merle-panel";
const TOOL = "grid size-11 shrink-0 place-items-center rounded text-on-slab hover:bg-white/10 focus-visible:-outline-offset-3 focus-visible:outline-on-slab";
const ITEM = "flex min-h-10 cursor-default items-center rounded px-3 text-sm outline-none data-[highlighted]:bg-surface-2";

/** The part of the screen the keyboard leaves, as --vvh and --vvt: the field stays above it. */
function useViewport(on: boolean) {
  useEffect(() => {
    const view = window.visualViewport, root = document.documentElement.style;
    if (!on || !view) return;
    const fit = () => { root.setProperty("--vvh", `${view.height}px`); root.setProperty("--vvt", `${view.offsetTop}px`); };
    fit();
    view.addEventListener("resize", fit);
    view.addEventListener("scroll", fit);
    return () => { view.removeEventListener("resize", fit); view.removeEventListener("scroll", fit); root.removeProperty("--vvh"); root.removeProperty("--vvt"); };
  }, [on]);
}

export function Panel({ bubble }: { bubble: RefObject<HTMLButtonElement | null> }) {
  const { open, screen, thread } = usePanel(), read = useLoaded()[thread || ""], small = useSmall(), mood = useMood(), { navigate } = useRoute();
  // Merle's name and face head its own conversation only: what goes to a person is not said to Merle
  const merle = HAS_ASK && screen === "chat";
  useViewport(open && small);
  const about = screen === "thread" && typeof read === "object" && read.state === "answered" ? tr("A person is handling this") : merle ? tr("AI assistant") : tr("To the people who run the site");
  return (
    <Dialog.Root open={open} onOpenChange={(on) => patchPanel({ open: on })} modal={small}>
      <Dialog.Portal>
        <Dialog.Content id={PANEL_ID} aria-describedby={undefined} onInteractOutside={(e) => e.preventDefault()}
          onOpenAutoFocus={(e) => {      // no keyboard by surprise on a phone
            e.preventDefault();
            const root = e.currentTarget as HTMLElement;
            (root.querySelector<HTMLElement>(small ? "[data-panel-title]" : "[data-autofocus]") ?? root).focus({ preventScroll: true });
          }}
          onCloseAutoFocus={(e) => {      // back to the bubble, unless something else already took the focus (a repeater's sheet)
            e.preventDefault();
            if (!document.activeElement || document.activeElement === document.body) bubble.current?.focus();
          }}
          className={cn("merle-panel flex flex-col bg-page text-ink outline-none", small
            ? "fixed inset-x-0 top-[var(--vvt,0px)] z-50 h-[var(--vvh,100dvh)]"
            : "fixed right-4 bottom-4 z-30 h-[min(38rem,calc(100dvh-5.5rem))] w-[24rem] overflow-hidden rounded border border-ink max-lg:right-3 max-lg:bottom-[calc(4.25rem+env(safe-area-inset-bottom))] max-lg:h-[min(40rem,calc(100dvh-8.75rem-env(safe-area-inset-bottom)))]")}>
          <div className={cn("flex shrink-0 items-center gap-3 bg-slab py-1.5 pr-1.5 pl-4 text-on-slab", small && "pt-[max(0.375rem,env(safe-area-inset-top))]")}>
            {merle || (HAS_ASK && screen === "thread") ? <MerleMark mood={mood} size={36} className="-ml-1" /> : <LifeBuoy size={22} aria-hidden />}
            <div className="min-w-0 flex-1">
              <Dialog.Title data-panel-title tabIndex={-1} className="type-title text-base leading-tight outline-none">{merle ? MERLE : tr("Help")}</Dialog.Title>
              <p className="truncate text-xs text-on-slab/75">{about}</p>
            </div>
            <DropdownMenu.Root modal={false}>
              <DropdownMenu.Trigger className={TOOL} aria-label={tr("Options")}><Ellipsis size={18} aria-hidden /></DropdownMenu.Trigger>
              <DropdownMenu.Portal>
                <DropdownMenu.Content align="end" sideOffset={4} className="z-[55] min-w-56 rounded border border-ink bg-page p-1.5 text-ink">
                  {HAS_ASK && <DropdownMenu.Item className={ITEM} onSelect={() => navigate("ask")}>{tr("Open the full view")}</DropdownMenu.Item>}
                  <DropdownMenu.Item className={ITEM} onSelect={() => { setHidden(true); patchPanel({ open: false }); notify(tr("The chat bubble is hidden. The menu brings it back.")); }}>{tr("Hide the chat bubble")}</DropdownMenu.Item>
                </DropdownMenu.Content>
              </DropdownMenu.Portal>
            </DropdownMenu.Root>
            <Dialog.Close className={cn(TOOL, "-ml-3")} aria-label={tr("Close")}><X size={18} aria-hidden /></Dialog.Close>
          </div>
          <Screen panel />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
