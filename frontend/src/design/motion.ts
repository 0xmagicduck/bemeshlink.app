// Motion tokens: short, damped, never bouncing. Motion answers the reader or carries a datum.
import { useSyncExternalStore } from "react";

export const DUR = { fast: 0.12, base: 0.2, slow: 0.32 } as const;
export const EASE = [0.2, 0.75, 0.3, 1] as const;   // theme.css --ease
export const SPRING = { type: "spring", stiffness: 420, damping: 40, mass: 1 } as const;

const QUERY = "(prefers-reduced-motion: reduce)";
const calmNow = () => typeof window !== "undefined" && !!window.matchMedia?.(QUERY).matches;
function subscribe(onChange: () => void) {
  const list = window.matchMedia?.(QUERY);
  list?.addEventListener?.("change", onChange);
  return () => list?.removeEventListener?.("change", onChange);
}

/** True when the reader asked the system for less motion: everything then rests. */
export const useCalm = () => useSyncExternalStore(subscribe, calmNow, () => false);
