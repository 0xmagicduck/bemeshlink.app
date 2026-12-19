// Two to four exclusive choices (Simple and Expert, a map layer): a segmented strip on a hairline.
import { ToggleGroup as G } from "radix-ui";
import { cn } from "../cn";

type Option = { value: string; label: React.ReactNode; title?: string };

export function Segmented({ value, onChange, options, label, tone = "page", className }: {
  value: string; onChange: (value: string) => void; options: Option[]; label: string; tone?: "page" | "slab"; className?: string;
}) {
  return (
    <G.Root type="single" value={value} onValueChange={(v) => v && onChange(v)} aria-label={label}
      className={cn("inline-flex rounded border p-0.5", tone === "slab" ? "border-white/30" : "border-ink/70", className)}>
      {options.map((o) => (
        <G.Item key={o.value} value={o.value} title={o.title}
          className={cn("h-10 rounded-[3px] px-3 lg:h-8 text-xs font-semibold transition-colors duration-150",
            tone === "slab"
              ? "text-on-slab/75 hover:text-on-slab data-[state=on]:bg-sun data-[state=on]:text-on-sun"
              : "text-ink-2 hover:text-ink data-[state=on]:bg-ink data-[state=on]:text-page")}>
          {o.label}
        </G.Item>
      ))}
    </G.Root>
  );
}
