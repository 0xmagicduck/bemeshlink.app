// A word of jargon that opens its plain definition (term() in web/js/05-glossary.js): a tap or a click
// opens it, Escape or a tap elsewhere closes it.
import { glossary, type TermId } from "@/lib/glossary";
import { tr } from "@/lib/i18n";
import { Popover, PopoverContent, PopoverTrigger } from "./ui/popover";

export function Term({ id, children }: { id: TermId; children: React.ReactNode }) {
  const [name, text] = glossary()[id];
  const label = typeof children === "string" ? children : name;
  return (
    <Popover>
      <PopoverTrigger aria-label={tr`${label}: definition`}
        className="cursor-help underline decoration-[var(--rule-2)] decoration-dotted underline-offset-[0.22em] [font:inherit]">
        {children}
      </PopoverTrigger>
      <PopoverContent aria-label={name}>
        <b className="block font-semibold">{name}</b>
        <p className="mt-0.5 text-xs text-ink-2">{text}</p>
      </PopoverContent>
    </Popover>
  );
}
