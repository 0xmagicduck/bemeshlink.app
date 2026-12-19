// The repeater state symbol: shape and colour both carry the state, so it reads without colour vision.
import { statusOf, type Shape } from "@/lib/status";

const GLYPH: Record<Shape, React.ReactNode> = {
  circle: <circle cx="8" cy="8" r="4.6" fill="var(--c)" stroke="var(--page)" strokeWidth="1.6" />,
  diamond: <path d="M8 3 13 8 8 13 3 8Z" fill="var(--page)" stroke="var(--c)" strokeWidth="1.7" />,
  tri: <path d="M2.6 4h10.8L8 13.2Z" fill="var(--c)" stroke="var(--page)" strokeWidth="1.4" strokeLinejoin="round" />,
  cross: <path d="M4 4l8 8m0-8-8 8" stroke="var(--c)" strokeWidth="2.4" strokeLinecap="square" />,
  ring: <circle cx="8" cy="8" r="4" fill="var(--page)" stroke="var(--c)" strokeWidth="1.6" />,
  small: <circle cx="8" cy="8" r="2.2" fill="var(--c)" />,
};

export function StatusMark({ status, size = 12 }: { status: string | undefined; size?: number }) {
  const s = statusOf(status);
  return (
    <svg role="img" aria-label={s.label} data-shape={s.shape} width={size} height={size} viewBox="0 0 16 16"
      className="shrink-0" style={{ "--c": `var(${s.color})` } as React.CSSProperties}>
      {GLYPH[s.shape]}
    </svg>
  );
}
