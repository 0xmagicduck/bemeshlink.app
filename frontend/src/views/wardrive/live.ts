// The page's one wardriving session (lib/logic/wardrive-live.js) on the browser's APIs. It outlives
// the view: a session keeps pinging and uploading while the reader looks at another view, as the
// old page did with its hidden tab.
import { useSyncExternalStore } from "react";
import { createWardriveLive } from "@/lib/logic/wardrive-live";
import { tr } from "@/lib/i18n";
import { REPORT } from "@/lib/page";
import type { Report } from "@/lib/report";

type Fix = { lat: number; lon: number; acc: number; alt: number | null; ts: number };
export type LiveState = {
  device: { gatt: { disconnect(): void } } | null;
  self: { name: string; pubkey: string; freq: number; txPower: number } | null;
  chan: { idx: number; added: boolean } | null;
  gps: Fix | null;
  auto: boolean; busy: boolean;
  listen: { token: string; heard: Map<string, number | null> } | null;
  sent: number; answered: number; uploaded: number; skipped: number;
  history: { ts: number; heard: [string, number | null][] }[];
  deferred: { why: "square" } | { why: "cell"; n: number } | null;
  status: string; error: string;
};
type Action = "connect" | "disconnect" | "start" | "stop" | "ping" | "upload";

let given: Report | null = null;
/** The report the session reads its upload door, cells and region from: the page's, unless a view was given another. */
export const setLiveReport = (r: Report) => { given = r === REPORT ? null : r; };
const report = () => given ?? REPORT;

// storage is reached on each call: in some private modes merely touching localStorage throws
const storage = { getItem: (k: string) => localStorage.getItem(k), setItem: (k: string, v: string) => localStorage.setItem(k, v) };

export const live = createWardriveLive({
  report, tr, navigator, storage, fetch: (url: string, o: RequestInit) => fetch(url, o),
  get secure() { return isSecureContext; },
  visible: () => document.visibilityState === "visible",
}) as unknown as {
  state: LiveState;
  available(): boolean;
  subscribe(f: () => void): () => void;
  version(): number;
  run(action: Action): Promise<void>;
  tick(): void;
  upload(): Promise<void>;
  wakeLock(): Promise<void>;
  loadQueue(): unknown[];
  smart(): boolean;
  setSmart(on: boolean): void;
  waitS(): number;
  fixOk(): boolean;
};

/** Redraw on every change of the session. */
export const useLive = () => useSyncExternalStore(live.subscribe, live.version);

let booted = false;
/** The session's clock, from page load as on the old page: a queue left by a lost connection goes out at once. */
export function bootLive() {
  const door = report().wardrive as { upload_url?: string; public_key?: string } | undefined;
  if (booted || !door?.upload_url || !door.public_key) return;
  booted = true;
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") { live.wakeLock(); live.upload(); } });
  setInterval(() => { const S = live.state; if (S.device || S.auto || S.gps) live.tick(); }, 2000);
  setInterval(() => live.upload(), 30000);
  if (live.loadQueue().length) live.upload();
}
