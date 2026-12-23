// A view that stands on the map: a panel over it, and a band at its foot. On a phone the panel's lead comes first,
// then the map, the band, and the rest of the panel; the map learns where it stands from CSS variables.
import { useLayoutEffect, useRef, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/design/cn";

let owner: object | null = null;   // the leaving view fades out after the next one has set the map: it must not undo it

export function Ground({ lead, rest, foot, past, wide, float, low, className }: {
  lead: ReactNode; rest?: ReactNode; foot: ReactNode; /** The map shows an hour gone by. */ past: boolean; wide?: boolean; /** On a phone the foot sits on the map, a single button. */ float?: boolean; /** On a phone the map is lower and the foot comes last. */ low?: boolean; className?: string;
}) {
  const panel = useRef<HTMLDivElement>(null), head = useRef<HTMLDivElement>(null), base = useRef<HTMLDivElement>(null);
  const follow = () => { const p = panel.current; p?.toggleAttribute("data-more", p.scrollHeight - p.scrollTop - p.clientHeight > 8); };
  useLayoutEffect(() => {
    const me = (owner = {}), root = document.documentElement.style;
    const measure = () => {
      follow();
      if (owner !== me || !head.current || !base.current) return;
      const desk = innerWidth >= 1024;
      root.setProperty("--atlas-foot", desk ? `${base.current.offsetHeight}px` : "0px");
      root.setProperty("--atlas-top", desk ? "0px" : `${head.current.offsetHeight}px`);
      root.setProperty("--atlas-side", desk ? `${panel.current!.offsetWidth + 16}px` : "0px");
      root.setProperty("--atlas-h", low ? "max(16rem, 31dvh)" : wide ? "max(16rem, 34dvh)" : "max(17rem, 42dvh)");
    };
    measure();
    const watch = new ResizeObserver(measure);
    for (const part of panel.current!.children) watch.observe(part);
    watch.observe(base.current!);
    return () => {
      watch.disconnect();
      if (owner === me) for (const name of ["--atlas-foot", "--atlas-side", "--atlas-top", "--atlas-h"]) root.removeProperty(name);
    };
  }, []);
  return (
    <div className={cn("pointer-events-none max-lg:relative max-lg:flex max-lg:flex-col lg:absolute lg:inset-0", past && "max-lg:pb-36")}>
      <div ref={panel} data-atlas-cover onScroll={follow} className={cn("group pointer-events-auto max-lg:contents lg:absolute lg:top-4 lg:left-4 lg:z-[3] lg:max-h-[calc(100%-var(--atlas-foot,0px)-2rem)] lg:overflow-y-auto lg:overscroll-contain lg:scroll-pb-8 lg:rounded lg:border lg:border-ink lg:bg-surface",
        wide ? "lg:w-[25rem] min-[88rem]:w-[33rem]" : "lg:w-[24rem]", className)}>
        <div ref={head} className="pointer-events-auto order-1 border-b border-ink bg-surface p-5 lg:border-0">{lead}</div>
        <div className="pointer-events-auto order-4 border-t border-ink bg-surface px-5 pt-5 pb-8 empty:hidden lg:border-0 lg:pt-0 lg:pb-5">{rest}</div>
        {/* more below the panel's edge: it takes no room, so that showing it does not change what it tells */}
        <i aria-hidden className="pointer-events-none sticky bottom-0 -mt-6 hidden h-6 place-items-center border-t border-[var(--rule-2)] bg-surface lg:group-data-more:grid"><ChevronDown size={16} /></i>
      </div>
      <div aria-hidden className="relative order-2 h-[var(--atlas-h)] lg:absolute lg:inset-x-0 lg:top-0 lg:bottom-[var(--atlas-foot,0px)] lg:h-auto">
        {past && <i data-past className="absolute inset-0 z-[2] border-4 border-sun outline-1 -outline-offset-5 outline-ink" />}
      </div>
      <div ref={base} data-atlas-cover={float && innerWidth < 1024 ? undefined : ""} className={cn("pointer-events-auto z-[3] lg:absolute lg:inset-x-0 lg:bottom-0 lg:border-t lg:border-ink lg:bg-surface lg:px-5 lg:py-3", low ? "order-5" : "order-3",
        float ? "max-lg:absolute max-lg:top-[calc(var(--atlas-top)+var(--atlas-h)-7.5rem)] max-lg:left-3" : "relative border-t border-ink bg-surface px-5 py-4")}>{foot}</div>
    </div>
  );
}
