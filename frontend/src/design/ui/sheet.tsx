// A sheet laid over the map (a repeater's detail, the menu on a phone). Radix Dialog for focus and
// Escape; Motion for the slide, which rests under reduced motion.
import { Dialog } from "radix-ui";
import { AnimatePresence, motion } from "motion/react";
import { X } from "lucide-react";
import { cn } from "../cn";
import { DUR, EASE } from "../motion";
import { tr } from "@/lib/i18n";

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: React.ReactNode;
  side?: "right" | "bottom";
  className?: string;
  children: React.ReactNode;
};

export function Sheet({ open, onOpenChange, title, side = "right", className, children }: Props) {
  const from = side === "right" ? { x: 24, opacity: 0 } : { y: 24, opacity: 0 };
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <AnimatePresence>
        {open && (
          <Dialog.Portal forceMount>
            <Dialog.Overlay asChild forceMount>
              <motion.div className="fixed inset-0 z-40 bg-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }}
                exit={{ opacity: 0 }} transition={{ duration: DUR.base }} />
            </Dialog.Overlay>
            <Dialog.Content asChild forceMount aria-describedby={undefined}>
              <motion.div
                className={cn("fixed z-50 flex flex-col bg-page text-ink border-ink",
                  side === "right" ? "inset-y-0 right-0 w-full max-w-[34rem] border-l" : "inset-x-0 bottom-0 max-h-[88dvh] border-t",
                  className)}
                initial={from} animate={{ x: 0, y: 0, opacity: 1 }} exit={from} transition={{ duration: DUR.slow, ease: EASE }}>
                <div className="flex items-start gap-3 border-b border-grid px-5 py-4">
                  <Dialog.Title className="type-title min-w-0 flex-1 text-lg">{title}</Dialog.Title>
                  <Dialog.Close className="grid size-10 place-items-center rounded hover:bg-surface-2" aria-label={tr("Close")}>
                    <X size={18} aria-hidden />
                  </Dialog.Close>
                </div>
                <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">{children}</div>
              </motion.div>
            </Dialog.Content>
          </Dialog.Portal>
        )}
      </AnimatePresence>
    </Dialog.Root>
  );
}
