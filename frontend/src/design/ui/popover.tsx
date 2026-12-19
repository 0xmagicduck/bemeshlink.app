// A small plate that opens from its trigger (a definition, a filter): Radix Popover for focus, Escape
// and a tap outside; the Chirp plate (ink hairline, 4 px, no shadow).
import { Popover as P } from "radix-ui";
import { cn } from "../cn";

export const Popover = P.Root;
export const PopoverTrigger = P.Trigger;

export function PopoverContent({ className, children, ...props }: React.ComponentProps<typeof P.Content>) {
  return (
    <P.Portal>
      <P.Content sideOffset={6} collisionPadding={8} {...props}
        className={cn("z-50 max-w-[min(320px,calc(100vw-16px))] rounded border border-ink bg-page px-3 py-2 text-sm text-ink outline-none", className)}>
        {children}
      </P.Content>
    </P.Portal>
  );
}
