// The pointer tip of the old charts (placeTip/bindTip in web/js/00-core.js). A mouse shows it while it
// hovers; a tap (touch, pen) pins it next to the tap until a tap elsewhere, Escape or a scroll. It only
// repeats what the chart's data table already says, so it is never the one place a value lives.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

type Shown = { node: ReactNode; x: number; y: number };
type Ev = React.PointerEvent<Element>;
export type TipBind = (content: (ev: Ev) => ReactNode, onLeave?: () => void) => {
  onPointerMove(ev: Ev): void; onPointerLeave(ev: Ev): void; onPointerUp(ev: Ev): void;
};

/** [the tip to render, bind(content, onLeave?) → the pointer handlers of one element]. */
export function useTip(): [ReactNode, TipBind] {
  const [shown, setShown] = useState<Shown | null>(null);
  const pinned = useRef<{ el: Element; onLeave?: () => void } | null>(null);
  const box = useRef<HTMLDivElement>(null);

  const hide = useCallback(() => {
    pinned.current?.onLeave?.();
    pinned.current = null;
    setShown(null);
  }, []);

  // placeTip: below right of the pointer, flipped when it would leave the window
  useLayoutEffect(() => {
    const el = box.current;
    if (!el || !shown) return;
    const r = el.getBoundingClientRect();
    let left = shown.x + 14, top = shown.y + 14;
    if (left + r.width > innerWidth - 8) left = Math.max(8, shown.x - r.width - 14);
    if (top + r.height > innerHeight - 8) top = Math.max(8, shown.y - r.height - 14);
    el.style.left = `${left}px`;
    el.style.top = `${top}px`;
  }, [shown]);

  useEffect(() => {
    if (!shown) return;
    const away = (ev: PointerEvent) => {
      const t = ev.target as Node;
      if (pinned.current && !box.current?.contains(t) && !pinned.current.el.contains(t)) hide();
    };
    const key = (ev: KeyboardEvent) => { if (ev.key === "Escape") hide(); };
    const scroll = () => { if (pinned.current) hide(); };
    document.addEventListener("pointerup", away);
    document.addEventListener("keydown", key);
    addEventListener("scroll", scroll, { passive: true });
    return () => {
      document.removeEventListener("pointerup", away);
      document.removeEventListener("keydown", key);
      removeEventListener("scroll", scroll);
    };
  }, [shown, hide]);

  const bind = useCallback<TipBind>((content, onLeave) => ({
    onPointerMove(ev) {
      if (ev.pointerType === "mouse" && !pinned.current) setShown({ node: content(ev), x: ev.clientX, y: ev.clientY });
    },
    onPointerLeave(ev) {
      if (ev.pointerType === "mouse" && !pinned.current) { setShown(null); onLeave?.(); }
    },
    onPointerUp(ev) {
      if (ev.pointerType === "mouse") return;
      ev.stopPropagation();
      const el = ev.currentTarget;
      if (pinned.current?.el === el) { hide(); return; }
      pinned.current?.onLeave?.();
      pinned.current = { el, onLeave };
      setShown({ node: content(ev), x: ev.clientX, y: ev.clientY });
    },
  }), [hide]);

  const tip = shown && createPortal(
    <div ref={box} role="tooltip"
      className="pointer-events-none fixed top-0 left-0 z-[70] max-w-[min(320px,calc(100vw-16px))] border border-ink bg-page px-[9px] py-1.5 text-xs text-ink [&_b]:font-semibold">
      {shown.node}
    </div>,
    document.body,
  );
  return [tip, bind];
}

/** One line of a tip: a name and its value (row() in the old charts). */
export function TipRow({ k, v }: { k: ReactNode; v: ReactNode }) {
  return (
    <div className="flex justify-between gap-4">
      <span>{k}</span><span className="[font-family:var(--mono)] tabular-nums">{v}</span>
    </div>
  );
}
