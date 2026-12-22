// A value kept outside React (it outlives the view that draws it), and what of it stays in this browser.
import { useSyncExternalStore } from "react";

export function store<T>(value: T) {
  const listeners = new Set<() => void>();
  const get = () => value;
  const subscribe = (fn: () => void) => { listeners.add(fn); return () => { listeners.delete(fn); }; };
  return { get, set(next: T) { value = next; for (const fn of listeners) fn(); }, use: () => useSyncExternalStore(subscribe, get) };
}

/** What was kept under a key, or null: nothing there, not ours to read (private mode) or not JSON. */
export function kept(key: string): any {
  try { return JSON.parse(localStorage.getItem(key)!); } catch { return null; }
}
export function keep(key: string, value: unknown) {
  try { if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, JSON.stringify(value)); }
  catch { /* private mode or full: the page works from memory */ }
}
