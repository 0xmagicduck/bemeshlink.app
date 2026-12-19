// The live feed, wired to the page: the logic is lib/logic/live.js (plain JS, run under Node by
// tests/test_live.py). Receptions reach the packets card and « Am I heard? »; a newer analysis is
// swapped in (the figures glide to their new values, the map redraws its layers).
import { useSyncExternalStore } from "react";
import { connectLive } from "@/lib/logic/live.js";
import { REPORT, swapReport } from "@/lib/page";
import { resetPackets } from "@/lib/packets";
import type { Report } from "@/lib/report";
import { resetHistory } from "@/views/node/History";

export type LivePacket = {
  id: number; feed?: string; ts: number; hash?: string; type?: string; observer: string; observer_name?: string;
  origin?: string; path?: string; hops?: number; snr?: number | null; rssi?: number | null; direction?: string; source?: string;
};
export type LiveState = { packets: LivePacket[]; status: "connecting" | "online" | "retrying" | "unavailable"; latest: number };

const IDLE: LiveState = { packets: [], status: "connecting", latest: 0 };
let feed: ReturnType<typeof connectLive> | null = null;
const listeners = new Set<() => void>();
const batches = new Set<(batch: LivePacket[]) => void>();

/** Open the feed once for the page. */
export function startLive() {
  feed ??= connectLive({
    EventSource: globalThis.EventSource, fetch: (url: string, init: RequestInit) => fetch(url, init),
    generated: () => REPORT.meta.generated,
    onChange: () => { for (const fn of listeners) fn(); },
    onPackets: (batch: LivePacket[]) => { for (const fn of batches) fn(batch); },
    onReport: (next: Report) => {
      // the lazy files belong to the old snapshot
      resetPackets();
      resetHistory();
      swapReport(next);
    },
  });
  return feed;
}

/** Close the feed (tests start over). */
export function stopLive() { feed?.close(); feed = null; }

/** The feed's state now, outside React (a timer asks whether to poll). */
export const liveNow = (): LiveState => (feed?.get() as LiveState | undefined) ?? IDLE;

const subscribe = (fn: () => void) => { listeners.add(fn); return () => { listeners.delete(fn); }; };
export const useLive = (): LiveState => useSyncExternalStore(subscribe, liveNow);

/** Follow every batch of receptions as it arrives; returns the way to stop. */
export function onLivePackets(fn: (batch: LivePacket[]) => void) {
  batches.add(fn);
  return () => { batches.delete(fn); };
}
