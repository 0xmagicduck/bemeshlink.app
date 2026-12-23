// The repeater state symbol: shape and colour both carry the state, so it reads without colour vision.
import { GLYPHS, statusOf } from "@/lib/status";

/** `decorative` when the state is written beside it: the mark is then silent for a screen reader. */
export function StatusMark({ status, size = 12, decorative = false }: { status: string | undefined; size?: number; decorative?: boolean }) {
  const s = statusOf(status), g = GLYPHS[s.shape];
  const ink = { state: `var(${s.color})`, paper: "var(--page)" };
  return (
    <svg {...(decorative ? { "aria-hidden": true } : { role: "img", "aria-label": s.label })} data-shape={s.shape}
      width={size} height={size} viewBox="0 0 16 16" className="inline-block shrink-0 align-[-0.15em]">
      <path d={g.d} fill={g.fill ? ink[g.fill] : "none"} stroke={g.width ? ink[g.stroke] : "none"} strokeWidth={g.width}
        strokeLinecap="square" strokeLinejoin={g.round ? "round" : "miter"} />
    </svg>
  );
}
