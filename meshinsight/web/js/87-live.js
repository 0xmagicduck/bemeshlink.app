  // --------------------------------------------------------------------- live feed
  // Server-Sent Events from /api/v1/live: packets as the continuous collector stores
  // them, and a notice when a new analysis is published. A new snapshot is swapped in
  // place (route, scroll and open repeater kept) instead of reloading the page. On a
  // purely static host the stream 404s and the dashboard simply stays a snapshot.
  const liveState = { packets: [], total: 0, online: false, swapping: false };
  const liveClock = (ts) => Number.isFinite(ts)
    ? new Date(ts * 1000).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—";
  function liveListHtml() {
    const rows = liveState.packets.slice(0, 20).map((p) => {
      const observer = (OBS.get(p.observer) || {}).name || p.observer;
      const snr = p.snr === null || p.snr === undefined ? "—" : fmt(p.snr, 1) + " dB";
      return `<li><span class="mono">${esc(liveClock(p.ts))}</span> ${esc(p.type || tr("Packet"))} <span class="mono muted">${esc(String(p.hash || "").slice(0, 8))}</span> · ${esc(observer)} · <span class="muted">${snr} · ${p.hops} ${p.hops === 1 ? tr("hop") : tr("hops")}</span></li>`;
    }).join("");
    return `<p class="cap">${tr`${liveState.total} packets received since this analysis.`} ${tr("They join the map at the next analysis.")}</p><ul class="pk-mini">${rows}</ul>`;
  }
  function liveShow() {
    const host = $("#pk-live");
    if (!host) return;
    host.hidden = !liveState.packets.length;
    host.innerHTML = host.hidden ? "" : liveListHtml();
  }
  function liveBadge() {
    const el = $("#live");
    if (!el) return;
    el.hidden = !liveState.online;
    if (liveState.online) el.textContent = tr("Live");
  }
  function livePackets(packets) {
    if (!Array.isArray(packets) || !packets.length) return;
    liveState.packets = [...packets].reverse().concat(liveState.packets).slice(0, 50);
    liveState.total += packets.length;
    if (freshness.seen) for (const p of packets) freshness.seen(p.ts);
    liveBadge();
    liveShow();
  }
  async function liveReport(generated) {
    if (liveState.swapping || !Number.isFinite(generated) || generated <= ((D.meta || {}).generated || 0)) return;
    liveState.swapping = true;
    try {
      const response = await fetch("report.json", { cache: "no-cache" });
      if (!response.ok) return;
      const next = await response.json();
      if (!next || !next.meta || !(next.meta.generated > D.meta.generated)) return;
      const y = window.scrollY;
      D = next;
      indexReport();
      PACKETS = null;
      packetsLoaded = null;
      HISTORY = null;
      liveState.packets = [];
      liveState.total = 0;
      hero();
      kpis();
      freshness();
      for (const panel of Object.keys(drawn)) delete drawn[panel];
      show(route.view, route.params);
      if (route.node) renderNode(route.node);
      liveShow();
      liveBadge();
      window.scrollTo(0, y);
    } catch {
      // a failed swap is retried by the next report event or reconnect
    } finally {
      liveState.swapping = false;
    }
  }
  function liveFeed() {
    if (typeof EventSource === "undefined") return;
    const source = new EventSource("api/v1/live");
    const parse = (ev) => { try { return JSON.parse(ev.data); } catch { return null; } };
    source.addEventListener("open", () => { liveState.online = true; liveBadge(); });
    source.addEventListener("error", () => { liveState.online = false; liveBadge(); });
    source.addEventListener("hello", (ev) => {
      liveState.online = true;
      liveBadge();
      const data = parse(ev);
      if (data) liveReport(data.generated);
    });
    source.addEventListener("packets", (ev) => {
      const data = parse(ev);
      if (data) livePackets(data.packets);
    });
    source.addEventListener("report", (ev) => {
      const data = parse(ev);
      if (data) liveReport(data.generated);
    });
  }
