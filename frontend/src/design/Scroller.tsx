// A box that scrolls sideways and says so: while content is cut at an edge, that edge fades
// (tokens.css .scroller). The attributes are set on the element, not in state: scrolling renders nothing.
import { useEffect, useRef, type ReactNode } from "react";
import { cn } from "./cn";

export function Scroller({ children, className, inner, scrollRef }: { children: ReactNode; className?: string; inner?: string; scrollRef?: React.RefObject<HTMLDivElement | null> }) {
  const own = useRef<HTMLDivElement>(null), ref = scrollRef ?? own;
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const mark = () => {
      const box = el.parentElement!;
      box.toggleAttribute("data-left", el.scrollLeft > 2);
      box.toggleAttribute("data-right", el.scrollLeft + el.clientWidth < el.scrollWidth - 2);
    };
    mark();
    el.addEventListener("scroll", mark, { passive: true });
    const watch = new ResizeObserver(mark);
    watch.observe(el);
    if (el.firstElementChild) watch.observe(el.firstElementChild);
    return () => { el.removeEventListener("scroll", mark); watch.disconnect(); };
  }, [ref]);
  return (
    // relative inside too: a screen reader's text in a hidden row would otherwise stretch the page
    <div className={cn("scroller relative min-w-0", className)}>
      <div ref={ref} className={cn("relative max-w-full overflow-auto", inner)}>{children}</div>
    </div>
  );
}
