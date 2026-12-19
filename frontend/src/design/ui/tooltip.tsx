// A short label on hover or keyboard focus; never the only place information lives.
import { Tooltip as T } from "radix-ui";

export const TooltipProvider = ({ children }: { children: React.ReactNode }) => (
  <T.Provider delayDuration={300} skipDelayDuration={150}>{children}</T.Provider>
);

export function Tooltip({ label, children }: { label: React.ReactNode; children: React.ReactElement }) {
  return (
    <T.Root>
      <T.Trigger asChild>{children}</T.Trigger>
      <T.Portal>
        <T.Content sideOffset={6} className="z-50 max-w-64 rounded bg-slab px-2 py-1 text-xs text-on-slab">
          {label}
        </T.Content>
      </T.Portal>
    </T.Root>
  );
}
