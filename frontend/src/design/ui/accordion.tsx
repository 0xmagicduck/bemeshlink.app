// Findings that open in place: the row stays put and its detail unfolds under it.
import { Accordion as A } from "radix-ui";
import { ChevronDown } from "lucide-react";
import { cn } from "../cn";

export const Accordion = A.Root;

export function AccordionItem({ value, head, children, className }:
  { value: string; head: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <A.Item value={value} className={cn("border-b border-grid last:border-b-0", className)}>
      <A.Header className="m-0">
        <A.Trigger className="group flex min-h-11 w-full items-center gap-3 py-2 text-left hover:bg-surface-2/60 rounded">
          <span className="min-w-0 flex-1">{head}</span>
          <ChevronDown size={16} aria-hidden className="shrink-0 transition-transform duration-200 ease-chirp group-data-[state=open]:rotate-180" />
        </A.Trigger>
      </A.Header>
      <A.Content className="overflow-hidden data-[state=closed]:animate-[collapse_200ms_var(--ease)] data-[state=open]:animate-[expand_200ms_var(--ease)]">
        <div className="pb-3 pt-1">{children}</div>
      </A.Content>
    </A.Item>
  );
}
