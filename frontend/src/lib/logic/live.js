// The live feed (old web/js/87-live.js): api/v1/live is a Server-Sent Events stream that replays the
// latest stored receptions ("hello"), adds new ones ("packets") and announces newer analyses
// ("report"), which the page then swaps in. Also the freshness of the snapshot (old 86-pwa.js).
// Plain JS (no JSX, no TypeScript): tests/test_live.py runs it under Node (tests/js/live.mjs).

import { unpack } from "./pack.js";

export const LIVE_LIMIT = 150;

/** Receptions kept: the batch merged by feed and id, newest first, at most LIVE_LIMIT. */
export function mergeLive(packets, batch) {
  const key = (p) => `${p.feed || "collector"}:${p.id}`;
  const byId = new Map(packets.map((p) => [key(p), p]));
  let latest = 0;
  for (const p of Array.isArray(batch) ? batch : []) {
    if (!p || !Number.isFinite(p.ts) || !Number.isSafeInteger(p.id)) continue;
    byId.set(key(p), p);
    latest = Math.max(latest, p.ts);
  }
  return { packets: [...byId.values()].sort((a, b) => b.ts - a.ts || b.id - a.id).slice(0, LIVE_LIMIT), latest };
}

/** The live table's filter: a packet type and a search over hash, observer and path. */
export const liveMatches = (p, type, q, observerName, searchKey) => (!type || p.type === type)
  && (!q || [p.hash, observerName(p), p.observer, p.path].some((value) => searchKey(String(value || "")).includes(q)));

/** What the feed says of itself: connecting, online (with or without traffic yet), retrying, unavailable. */
export function liveLabel(state) {
  if (state.status === "online") return state.latest ? "connected" : "awaiting";
  return state.status;
}

/** The "Live" badge in the header: the feed is up and carried a reception in the last ten minutes: the collector asks for new packets every five. */
export const liveBadge = (state, now) => state.status === "online" && !!state.latest && now - state.latest <= 600;

/** The wait before attempt n: 5 s doubling to 5 min, spread so the tabs an outage cut do not return together. */
export const backoff = (n) => Math.min(300000, 5000 * 2 ** n) * (0.8 + 0.4 * Math.random());

// The published report, lightest form first; older deploys lack the first ones.
const REPORTS = ["dashboard.v2.json", "dashboard.json", "report.json"];

/**
 * Open the feed. `env`: { EventSource, fetch, generated() (the meta.generated of the newest snapshot the page
 * holds), onChange(state), onPackets(batch), onReport(report), and optionally hidden() (nobody looks: a newer
 * report waits), onWake(fn) (call fn when the page shows again or the network returns; gives the way to stop),
 * setTimeout, clearTimeout }. Returns { get(), report(generated), close() }.
 */
export function connectLive(env) {
  let state = { packets: [], status: "connecting", latest: 0 };
  let source = null, reopen = null, tries = 0, closed = false;
  let wanted = 0, fetching = false, refetch = null, failures = 0;
  const later = env.setTimeout || ((fn, ms) => setTimeout(fn, ms)), forget = env.clearTimeout || ((id) => clearTimeout(id));
  const set = (patch) => { state = { ...state, ...patch }; env.onChange?.(state); };

  function packets(batch, reset = false) {
    const merged = mergeLive(reset ? [] : state.packets, batch);
    set({ packets: merged.packets, latest: Math.max(reset ? 0 : state.latest, merged.latest) });
    if (Array.isArray(batch)) env.onPackets?.(batch);
  }

  async function download() {
    let response;
    for (const name of REPORTS) {
      response = await env.fetch(name, { cache: "no-cache" });
      if (response.status !== 404) break;
    }
    return response.ok ? unpack(await response.json()) : null;
  }

  // a newer analysis was announced: fetched now, or once the page shows again; the latest one wins
  async function report(generated) {
    if (Number.isFinite(generated)) wanted = Math.max(wanted, generated);
    if (closed || fetching || env.hidden?.() || wanted <= (env.generated() || 0)) return;
    const asked = wanted;
    let next = null;
    fetching = true;
    forget(refetch);
    try { next = await download(); } catch { /* tried again below */ }
    fetching = false;
    if (closed) return;
    if (!next?.meta) {
      // twice more, then the next announcement or the next return to the page asks again
      if (failures < 2) refetch = later(report, backoff(failures++));
      else failures = 0;
      return;
    }
    failures = 0;
    if (next.meta.generated > (env.generated() || 0)) env.onReport?.(next);
    if (wanted > asked) await report();
  }

  const ES = env.EventSource;
  // the browser reconnects a dropped stream by itself, but gives up for good on any answer but 200
  // (a deploy's 502, the server's 503 when full): the feed is then opened again here
  function open() {
    reopen = null;
    const stream = source = new ES("api/v1/live");
    const parse = (ev) => { try { return JSON.parse(ev.data); } catch { return null; } };
    const on = (name, fn) => stream.addEventListener(name, (ev) => { if (stream === source) fn(ev); });
    on("error", () => {
      if (stream.readyState !== ES.CLOSED) { set({ status: "retrying" }); return; }
      stream.close();
      source = null;
      set({ status: tries < 3 ? "retrying" : "unavailable" });
      reopen = later(open, backoff(tries++));
    });
    on("hello", (ev) => {
      const data = parse(ev);
      if (!data) return;
      tries = 0;
      set({ status: "online" });
      packets(data.packets, data.reset);
      report(data.generated);
    });
    on("packets", (ev) => {
      const data = parse(ev);
      if (data) packets(data.packets);
    });
    on("report", (ev) => {
      const data = parse(ev);
      if (data) report(data.generated);
    });
  }
  if (typeof ES === "undefined") set({ status: "unavailable" });
  else open();
  const asleep = env.onWake?.(() => {
    if (reopen !== null) { forget(reopen); open(); }
    report();
  });
  return { get: () => state, report, close() { closed = true; forget(reopen); forget(refetch); asleep?.(); source?.close?.(); source = null; } };
}

/**
 * How old the snapshot is. `gen` is the last reception (null when none is known), `observations`
 * the window's count. kind: none (nothing received), current, awaiting (over 45 min), delayed (over
 * 2 h); `stale` asks for the banner saying the page shows the mesh as it was then.
 */
export function freshness(gen, observations, now) {
  const hours = Math.max(0, (now - gen) / 3600);
  const none = !observations && gen === null;
  const kind = none ? "none" : hours > 2 ? "delayed" : hours > 0.75 ? "awaiting" : "current";
  return { kind, hours, stale: none || hours > 2 };
}

/** The last reception the snapshot knows: meta.last_reception, else its generation when it has observations. */
export const lastReception = (meta) => meta.last_reception ?? (meta.counts?.observations ? meta.generated : null);
