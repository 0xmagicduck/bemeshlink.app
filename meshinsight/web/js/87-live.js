  // Server-Sent Events deliver stored receptions and notify us of new analyses.
  const LIVE_LIMIT = 150;
  const liveState = { packets: [], paused: null, status: "connecting", latest: 0,
    swapping: false, pendingReport: 0 };
  const liveObserver = (p) => p.observer_name || OBS.get(p.observer)?.name || p.observer;
  const liveSignal = (value, digits, unit) => Number.isFinite(value) ? fmt(value, digits) + unit : "—";

  function liveListHtml(packets) {
    return packets.map((p) => {
      const hash = String(p.hash || "");
      const direction = p.direction ? ` · ${esc(p.direction.toUpperCase())}` : "";
      return `<tr><td class="mono" title="${esc(clockDay(p.ts))}">${esc(clockTime(p.ts))}</td>
        <td>${esc(packetType(p.type) || tr("Packet"))}<div class="mono muted" title="${esc(hash)}">${esc(hash.slice(0, 12))}${direction}</div></td>
        <td title="${esc(p.observer)}">${esc(liveObserver(p))}</td>
        <td class="mono">${esc(p.path || "—")}<div class="muted">${fmt(p.hops, 0)} ${esc(p.hops === 1 ? tr("hop") : tr("hops"))}</div></td>
        <td class="num">${liveSignal(p.snr, 1, " dB")}</td><td class="num">${liveSignal(p.rssi, 0, " dBm")}</td>
        <td>${p.source === "mqtt" ? "MQTT" : esc(tr("Collector"))}</td></tr>`;
    }).join("");
  }

  function liveShow() {
    const input = $("#pk-live-filter"), select = $("#pk-live-type");
    if (!input || !select) return;
    const q = searchKey(input.value);
    const packets = liveState.paused || liveState.packets;
    const rows = packets.filter((p) => (!select.value || p.type === select.value)
      && (!q || [p.hash, liveObserver(p), p.observer, p.path].some((value) => searchKey(String(value || "")).includes(q))));
    $("#pk-live-rows").innerHTML = liveListHtml(rows);
    $("#pk-live-scroll").hidden = !rows.length;
    $("#pk-live-count").textContent = rows.length
      ? tr`${rows.length} of ${packets.length} recent receptions`
      : packets.length ? tr("No receptions match this filter.") : tr("Waiting for the first reception.");
  }

  function liveStatus() {
    const status = $("#pk-live-status"), badge = $("#live");
    const online = liveState.status === "online";
    if (badge) {
      badge.hidden = !online || !liveState.latest || Date.now() / 1000 - liveState.latest > 120;
      badge.textContent = tr("Live");
    }
    if (!status) return;
    // only the state is a live region: the reception time changes with every batch and stays silent
    let label = tr("Connecting to the live feed…");
    if (online) label = liveState.latest ? tr("Feed connected") : tr("Feed connected · awaiting traffic");
    if (liveState.status === "retrying") label = tr("Connection interrupted · reconnecting…");
    if (liveState.status === "unavailable") label = tr("Live feed unavailable");
    if (status.textContent !== label) status.textContent = label;
    const last = $("#pk-live-last");
    if (last) last.textContent = online && liveState.latest ? tr`· last reception ${clockDay(liveState.latest)}` : "";
  }

  function livePackets(packets, reset = false) {
    if (reset) {
      liveState.packets = [];
      liveState.latest = 0;
    }
    if (Array.isArray(packets)) {
      const key = (p) => `${p.feed || "collector"}:${p.id}`;
      const byId = new Map(liveState.packets.map((p) => [key(p), p]));
      for (const p of packets) {
        if (!p || !Number.isFinite(p.ts) || !Number.isSafeInteger(p.id)) continue;
        byId.set(key(p), p);
        liveState.latest = Math.max(liveState.latest, p.ts);
      }
      liveState.packets = [...byId.values()].sort((a, b) => b.ts - a.ts || b.id - a.id).slice(0, LIVE_LIMIT);
      heardFeed(packets);
    }
    if (liveState.latest) freshness.seen?.(liveState.latest);
    liveStatus();
    if (!liveState.paused) liveShow();
  }

  async function liveReport(generated) {
    if (!Number.isFinite(generated) || generated <= ((D.meta || {}).generated || 0)) return;
    if (liveState.swapping) {
      liveState.pendingReport = Math.max(liveState.pendingReport, generated);
      return;
    }
    liveState.swapping = true;
    try {
      // the slim view the page embeds (render.py: dashboard_view); older deploys publish only report.json
      let response = await fetch("dashboard.json", { cache: "no-cache" });
      if (response.status === 404) response = await fetch("report.json", { cache: "no-cache" });
      if (!response.ok) return;
      const next = await response.json();
      if (!next || !next.meta || !(next.meta.generated > D.meta.generated)) return;
      const y = window.scrollY;
      D = next;
      indexReport();
      atlasRefresh();
      PACKETS = null;
      packetsLoaded = null;
      HISTORY = null;
      hero();
      kpis();
      freshness();
      if (liveState.latest) freshness.seen?.(liveState.latest);
      for (const panel of Object.keys(drawn)) delete drawn[panel];
      show(route.view, route.params);
      if (route.node) renderNode(route.node);
      liveShow();
      liveStatus();
      window.scrollTo(0, y);
    } catch {
      // a failed swap is retried by the next report event or reconnect
    } finally {
      liveState.swapping = false;
      const pending = liveState.pendingReport;
      liveState.pendingReport = 0;
      if (pending > generated) liveReport(pending);
    }
  }
  function liveFeed() {
    const input = $("#pk-live-filter"), select = $("#pk-live-type"), pause = $("#pk-live-pause");
    if (input && select && pause) {
      select.innerHTML = `<option value="">${esc(tr("All types"))}</option>` + Object.keys(PACKET_TYPE)
        .map((type) => `<option value="${esc(type)}">${esc(packetType(type))}</option>`).join("");
      input.oninput = select.onchange = liveShow;
      pause.onclick = () => {
        liveState.paused = liveState.paused ? null : liveState.packets;
        pause.textContent = liveState.paused ? tr("Resume") : tr("Pause");
        liveShow();
      };
      liveShow();
    }
    if (typeof EventSource === "undefined") {
      liveState.status = "unavailable";
      liveStatus();
      return;
    }
    const source = new EventSource("api/v1/live");
    const parse = (ev) => { try { return JSON.parse(ev.data); } catch { return null; } };
    source.addEventListener("error", () => {
      liveState.status = source.readyState === EventSource.CLOSED ? "unavailable" : "retrying";
      liveStatus();
    });
    source.addEventListener("hello", (ev) => {
      const data = parse(ev);
      if (!data) return;
      liveState.status = "online";
      livePackets(data.packets, data.reset);
      liveReport(data.generated);
    });
    source.addEventListener("packets", (ev) => {
      const data = parse(ev);
      if (data) livePackets(data.packets);
    });
    source.addEventListener("report", (ev) => {
      const data = parse(ev);
      if (data) liveReport(data.generated);
    });
    window.setInterval(liveStatus, 15000);
  }
