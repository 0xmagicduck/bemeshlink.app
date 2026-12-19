// A figure that glides to its new value when the live feed changes it, and only then: the first
// paint shows the final value (the server already wrote it), and reduced motion jumps straight there.
import { useLayoutEffect, useRef, useState } from "react";
import { animate } from "motion";
import { DUR, EASE, useCalm } from "./motion";

type Props = { value: number | null | undefined; format: (n: number) => string } & Omit<React.ComponentProps<"span">, "children">;

export function Figure({ value, format, style, ...rest }: Props) {
  const text = (v: number | null | undefined) => (v === null || v === undefined || !Number.isFinite(v) ? "—" : format(v));
  const [initial] = useState(() => text(value));   // React never touches the text after mount
  const ref = useRef<HTMLSpanElement>(null);
  const shown = useRef(value);
  const calm = useCalm();
  useLayoutEffect(() => {
    const el = ref.current, from = shown.current;
    shown.current = value;
    if (!el || from === value) return;
    if (calm || typeof from !== "number" || typeof value !== "number") {
      el.textContent = text(value);
      return;
    }
    const controls = animate(from, value, { duration: DUR.slow * 2, ease: EASE, onUpdate: (v) => { el.textContent = format(v); } });
    return () => { controls.stop(); el.textContent = format(value); };   // never left mid-glide
  }, [value, calm]);
  return <span ref={ref} {...rest} style={{ fontVariantNumeric: "tabular-nums", ...style }}>{initial}</span>;
}
