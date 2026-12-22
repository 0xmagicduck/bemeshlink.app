// The live feed, wired to the page: the logic is lib/logic/live.js (plain JS, run under Node by
// tests/test_live.py). Receptions reach the packets card and « Am I heard? »; a newer analysis is
// swapped in at once while nobody has touched the open view (the figures glide to their new values, the
// map redraws its layers), else held until the reader asks for it or opens another view.
import { useSyncExternalStore } from "react";
import { connectLive } from "@/lib/logic/live.js";
import { REPORT, swapReport } from "@/lib/page";
import { resetPackets } from "@/lib/packets";
import type { Report } from "@/lib/report";
import { resetHistory } from "@/views/node/History";
import { live as wardrive } from "@/views/wardrive/live";

export type LivePacket = {
  id: number; feed?: string; ts: number; hash?: string; type?: string; observer: string; observer_name?: string;
  origin?: string; path?: string; hops?: number; snr?: number | null; rssi?: number | null; direction?: string; source?: string;
};
export type LiveState = { packets: LivePacket[]; status: "connecting" | "online" | "retrying" | "unavailable"; latest: number };

const IDLE: LiveState = { packets: [], status: "connecting", latest: 0 };
let feed: ReturnType<typeof connectLive> | null = null;
const listeners = new Set<() => void>();
const changed = () => { for (const fn of listeners) fn(); };
const batches = new Set<(batch: LivePacket[]) => void>();

const CODE = REPORT.meta.version;   // the version that made this page
/** The page itself, as a seam for the tests. */
export const page = { reload: () => location.reload() };
let keeps = false, touched = false;   // the open view redraws in place · the reader did something in it
let held: Report | null = null, outdated = false;

const INPUTS = ["pointerdown", "wheel", "keydown", "input"];
const touch = () => { touched = true; };

function onWake(fn: () => void) {
  const shown = () => { if (!document.hidden) fn(); };
  addEventListener("online", fn);
  document.addEventListener("visibilitychange", shown);
  return () => { removeEventListener("online", fn); document.removeEventListener("visibilitychange", shown); };
}

function apply(next: Report) {
  held = null;
  // the lazy files belong to the old snapshot
  resetPackets();
  resetHistory();
  swapReport(next);
  changed();
}

// newer code is out: load it, once per version (a cached copy may answer with the old page again), and
// never under a wardriving session, which outlives its view
function renew(version: string) {
  if (touched || wardrive.state.device || wardrive.state.auto) return false;
  try {
    if (sessionStorage.getItem("mi-reloaded") === version) return false;
    sessionStorage.setItem("mi-reloaded", version);
  } catch { return false; }
  page.reload();
  return true;
}

function receive(next: Report) {
  if (CODE && next.meta.version && next.meta.version !== CODE) {
    outdated = true;
    if (renew(String(next.meta.version))) return;
  }
  if (keeps || !touched) { apply(next); return; }
  held = next;
  changed();
}

/** Open the feed once for the page. */
export function startLive() {
  if (!feed) {
    for (const name of INPUTS) document.addEventListener(name, touch, { capture: true, passive: true });
    feed = connectLive({
      EventSource: globalThis.EventSource, fetch: (url: string, init: RequestInit) => fetch(url, init),
      generated: () => (held ?? REPORT).meta.generated, hidden: () => document.hidden, onWake,
      onChange: changed,
      onPackets: (batch: LivePacket[]) => { for (const fn of batches) fn(batch); },
      onReport: receive,
    });
  }
  return feed;
}

/** Close the feed (tests start over). */
export function stopLive() {
  feed?.close();
  feed = null;
  for (const name of INPUTS) document.removeEventListener(name, touch, { capture: true });
  held = null;
  keeps = touched = outdated = false;
}

/** A view opens: nothing was done in it yet, and a report held for the last one is due. `redraws`: it follows a
 *  new report in place (the home, « Am I heard? »), so nothing is ever held for it. */
export function enterView(redraws: boolean) {
  keeps = redraws;
  touched = false;
  showHeld();
}

/** Show the report held while the reader was busy. */
export function showHeld() { if (held) apply(held); }

/** The time of the analysis held for the reader, or null. */
export const useHeld = () => useSyncExternalStore(subscribe, () => held?.meta.generated ?? null);
/** Whether the feed carries reports of a newer version of this page. */
export const useOutdated = () => useSyncExternalStore(subscribe, () => outdated);

/** The feed's state now, outside React (a timer asks whether to poll). */
export const liveNow = (): LiveState => (feed?.get() as LiveState | undefined) ?? IDLE;

const subscribe = (fn: () => void) => { listeners.add(fn); return () => { listeners.delete(fn); }; };
export const useLive = (): LiveState => useSyncExternalStore(subscribe, liveNow);

/** Follow every batch of receptions as it arrives; returns the way to stop. */
export function onLivePackets(fn: (batch: LivePacket[]) => void) {
  batches.add(fn);
  return () => { batches.delete(fn); };
}
