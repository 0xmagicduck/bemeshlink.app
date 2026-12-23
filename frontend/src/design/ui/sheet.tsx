// A sheet laid over the map (a repeater's detail, the menu on a phone). Radix Dialog for focus and
// Escape; Motion for the slide, which rests under reduced motion.
import { useRef } from "react";
import { Dialog } from "radix-ui";
import { AnimatePresence, m } from "motion/react";
import { X } from "lucide-react";
import { cn } from "../cn";
import { DUR, EASE } from "../motion";
import { tr } from "@/lib/i18n";

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: React.ReactNode;
  side?: "right" | "bottom";
  /** A point in the viewport the sheet grows from (a map marker); by default it slides in from its side. */
  origin?: { x: number; y: number } | null;
  /** Beside a map that stays in use: no veil, and a click on the map does not shut the sheet. */
  beside?: boolean;
  className?: string;
  children: React.ReactNode;
};

export function Sheet({ open, onOpenChange, title, side = "right", origin, beside = false, className, children }: Props) {
  const from = side === "right" ? { x: 24, opacity: 0 } : { y: 24, opacity: 0 };
  // the panel's own corner is not known before it is drawn: its edge on the side it docks to stands in
  // with no Dialog.Trigger Radix sends focus to <body> on close: return it to what had it on open (a table row)
  const opener = useRef<Element | null>(null);
  const grow = origin && { transformOrigin: side === "right" ? `${origin.x - innerWidth + Math.min(544, innerWidth)}px ${origin.y}px` : `${origin.x}px 0px` };
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange} modal={!beside}>
      <AnimatePresence>
        {open && (
          <Dialog.Portal forceMount>
            {/* the room it takes, for the map to centre in what is left (engines/atlas.js: padding) */}
            {beside ? <div aria-hidden data-atlas-cover className="invisible fixed inset-y-0 right-0 w-full max-w-[34rem]" /> : <Dialog.Overlay asChild forceMount>
              <m.div className="fixed inset-0 z-40 bg-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }}
                exit={{ opacity: 0 }} transition={{ duration: DUR.base }} />
            </Dialog.Overlay>}
            <Dialog.Content asChild forceMount aria-describedby={undefined}
              onInteractOutside={beside ? (e) => e.preventDefault() : undefined}
              onOpenAutoFocus={() => { opener.current = document.activeElement; }}
              onCloseAutoFocus={(e) => {
                e.preventDefault();
                // unless what closed the sheet already moved the focus on (Merle's panel)
                const at = document.activeElement;
                if (at && at !== document.body && !(e.currentTarget as HTMLElement).contains(at)) return;
                // opened from something already gone (the search): the page's title, so Tab goes on from the page
                const title = document.querySelector<HTMLElement>("#content h1");
                if (opener.current instanceof HTMLElement && opener.current !== document.body && opener.current.isConnected) opener.current.focus();
                else if (title) { title.tabIndex = -1; title.focus({ preventScroll: true }); }
              }}>
              <m.div
                className={cn("fixed z-50 flex flex-col bg-page text-ink border-ink",
                  side === "right" ? "inset-y-0 right-0 w-full max-w-[34rem] border-l" : "inset-x-0 bottom-0 max-h-[88dvh] border-t",
                  className)}
                style={grow || undefined} initial={grow ? { scale: 0.6, opacity: 0 } : from} animate={{ x: 0, y: 0, scale: 1, opacity: 1 }}
                exit={from} transition={{ duration: DUR.slow, ease: EASE }}>
                <div className="flex items-center gap-3 border-b border-grid py-3 pr-3 pl-5">
                  <Dialog.Title className="type-title min-w-0 flex-1 text-lg [overflow-wrap:anywhere]">{title}</Dialog.Title>
                  <Dialog.Close className="grid size-11 shrink-0 place-items-center rounded hover:bg-surface-2" aria-label={tr("Close")}>
                    <X size={18} aria-hidden />
                  </Dialog.Close>
                </div>
                <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-4">{children}</div>
              </m.div>
            </Dialog.Content>
          </Dialog.Portal>
        )}
      </AnimatePresence>
    </Dialog.Root>
  );
}
