// The live feed (old web/js/87-live.js): api/v1/live is a Server-Sent Events stream that replays the
// latest stored receptions ("hello"), adds new ones ("packets") and announces newer analyses
// ("report"), which the page then swaps in. Also the freshness of the snapshot (old 86-pwa.js).
// Plain JS (no JSX, no TypeScript): tests/test_live.py runs it under Node (tests/js/live.mjs).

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

/** The "Live" badge in the header: the feed is up and carried a reception in the last two minutes. */
export const liveBadge = (state, now) => state.status === "online" && !!state.latest && now - state.latest <= 120;

/**
 * Open the feed. `env`: { EventSource, fetch, generated() (the snapshot's meta.generated),
 * onChange(state), onPackets(batch), onReport(report) }. Returns { get(), close() }.
 */
export function connectLive(env) {
  let state = { packets: [], status: "connecting", latest: 0 };
  let swapping = false, pendingReport = 0, source = null;
  const set = (patch) => { state = { ...state, ...patch }; env.onChange?.(state); };

  function packets(batch, reset = false) {
    const merged = mergeLive(reset ? [] : state.packets, batch);
    set({ packets: merged.packets, latest: Math.max(reset ? 0 : state.latest, merged.latest) });
    if (Array.isArray(batch)) env.onPackets?.(batch);
  }

  async function report(generated) {
    if (!Number.isFinite(generated) || generated <= (env.generated() || 0)) return;
    if (swapping) {
      pendingReport = Math.max(pendingReport, generated);
      return;
    }
    swapping = true;
    try {
      // the slim view the page embeds (render.py: dashboard_view); older deploys publish only report.json
      let response = await env.fetch("dashboard.json", { cache: "no-cache" });
      if (response.status === 404) response = await env.fetch("report.json", { cache: "no-cache" });
      if (!response.ok) return;
      const next = await response.json();
      if (!next || !next.meta || !(next.meta.generated > env.generated())) return;
      env.onReport?.(next);
    } catch {
      // a failed swap is retried by the next report event or reconnect
    } finally {
      swapping = false;
      const pending = pendingReport;
      pendingReport = 0;
      if (pending > generated) report(pending);
    }
  }

  const ES = env.EventSource;
  if (typeof ES === "undefined") {
    set({ status: "unavailable" });
  } else {
    source = new ES("api/v1/live");
    const parse = (ev) => { try { return JSON.parse(ev.data); } catch { return null; } };
    source.addEventListener("error", () => set({ status: source.readyState === ES.CLOSED ? "unavailable" : "retrying" }));
    source.addEventListener("hello", (ev) => {
      const data = parse(ev);
      if (!data) return;
      set({ status: "online" });
      packets(data.packets, data.reset);
      report(data.generated);
    });
    source.addEventListener("packets", (ev) => {
      const data = parse(ev);
      if (data) packets(data.packets);
    });
    source.addEventListener("report", (ev) => {
      const data = parse(ev);
      if (data) report(data.generated);
    });
  }
  return { get: () => state, report, close: () => source?.close?.() };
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
