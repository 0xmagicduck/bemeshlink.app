// One message at a time at the foot of the page (old 00-core notice()): the PWA, the watch and the
// mode switch speak through it. A new message replaces the one shown; Shell clears it after 9 s.
import { useSyncExternalStore } from "react";

let current: string | null = null;
const listeners = new Set<() => void>();

export function notify(text: string | null) {
  current = text;
  for (const fn of listeners) fn();
}

const subscribe = (fn: () => void) => { listeners.add(fn); return () => { listeners.delete(fn); }; };
export const useNotice = () => useSyncExternalStore(subscribe, () => current);
