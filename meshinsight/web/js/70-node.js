  // ----------------------------------------------------------- repeater detail
  // A record docked beside the atlas (a sheet from the bottom on phones), not a modal: the map
  // stays live, flies to the repeater and rings its links, and another repeater opens in place.
  const drawer = $("#drawer");
  let drawerOpener = null;
  drawer.addEventListener("close", () => {
    atlasFocus(null);
    leaveNode();
    if (drawerOpener?.isConnected) drawerOpener.focus({ preventScroll: true });
    drawerOpener = null;
  });
  // Escape closes it from anywhere, unless a menu, the search or a pinned tooltip takes it first
  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape" || !drawer.open || ev.defaultPrevented) return;
    if (!$("#menu-list").hidden || $("#search")?.open || !$("#tip").hidden) return;
    drawer.close();
  });
  function closeNodePanel() {
    if (drawer.open) drawer.close();
  }
  // ------------------------------------------------------------- #BEmesh check
  // report.bemesh.nodes[pk] (bemesh.py): each Belgian community setting as the repeater's own packets show
  // it, with the command that fixes a warning
  const BEMESH_STATE = { ok: [tr("follows the rule"), "--good"], warn: [tr("to fix"), "--warning"], unknown: [tr("not measured"), "--idle"] };
  const BEMESH = {
    path_hash: [tr("Path hashes"), "set path.hash.mode 1", (s, v) => (s === "unknown" ? tr("No flood advert in 7 days") : tr`${v}-byte hashes in its adverts`)],
    advert_interval: [tr("Flood advert interval"), "set flood.advert.interval 47", (s, v) => (s === "unknown" ? tr("Fewer than 3 flood adverts in 7 days") : tr`About every ${fmt(v, 0)} h (23 h minimum)`)],
    zero_hop: [tr("Zero-hop adverts"), "set advert.interval 0", (s, v) => (s === "unknown" ? tr("No observer hears it directly") : tr`${v} in 7 days`)],
    scope: [tr("Region scope"), null, (s, v) => (s === "unknown" ? tr("No flood advert in 7 days") : s === "ok" ? tr`Its adverts carry the ${v} scope` : v ? tr("Its adverts carry a scope from outside Belgium") : tr("Its adverts carry no scope: set be, then the province"))],
    flood_max: [tr("Unscoped flood limit"), "set flood.max.unscoped 4", (s, v) => (s === "unknown" ? tr("No unscoped flood relayed in 24 h") : tr`${v[0]} of ${v[1]} unscoped floods relayed past 4 hops`)],
    location: [tr("Position"), null, (s) => (s === "ok" ? tr("In its advert") : tr("Its advert carries no position"))],
    prefix: [tr("Key prefix"), null, (s, v) => (s === "ok" ? tr("No nearby repeater shares its first 2 bytes") : tr`A nearby repeater also starts with ${v}`)],
    clock: [tr("Clock"), null, (s, v) => (s === "unknown" ? tr("No signed advert in 7 days") : CLOCK[v]?.label || v)],
  };
  const bemeshOf = (pk) => D.bemesh?.nodes?.[pk];
  // clock and flood_max are shown but stay out of the verdict (bemesh.py), so out of the count too
  const bemeshWarnings = (b) => Object.entries(b?.checks || {}).filter(([k, c]) => c[0] === "warn" && k !== "clock" && k !== "flood_max").map(([k]) => BEMESH[k]?.[0] || k);
  function bemeshHtml(b) {
    if (!b) return "";
    const warn = bemeshWarnings(b).length;
    const rows = Object.entries(b.checks).map(([key, [state, value]]) => {
      const [label, fix, why] = BEMESH[key] || [key, null, () => ""];
      const [stateText, color] = BEMESH_STATE[state] || BEMESH_STATE.unknown;
      return `<div><span>${dot(color)}<span class="sr">${esc(stateText)}: </span>${esc(label)}</span>${esc(why(state, value))}${state === "warn" && fix ? ` <code>${esc(fix)}</code>` : ""}</div>`;
    }).join("");
    return `<section class="node-section"><h3>${esc(tr("#BEmesh check"))}</h3>
      <p class="cap">${esc(warn ? tr`${warn} of the Belgian community settings to fix, as its packets show.` : tr("No setting to fix among those its packets show."))} <a href="#join">${esc(tr("Recommended settings"))}</a></p>
      <div class="kv">${rows}</div></section>`;
  }
  // ------------------------------------------------------ availability record
  // history.json is fetched once, the first time a repeater is opened (about 50 KB).
  let HISTORY = null;
  const loadHistory = () => (HISTORY ||= fetch("history.json", { cache: "no-cache" }).then((r) => (r.ok ? r.json() : null)).catch(() => null));
  const dayClass = (v) => (v === null || v === undefined ? "d-none" : v >= 0.99 ? "d-ok" : v >= 0.5 ? "d-part" : "d-bad");
  const HOUR_STATUS = { U: "up", Q: "uncertain", L: "likely-down", D: "down", I: "idle", R: "retired" };
  function span(seconds) {
    if (seconds < 3600) return tr`${fmt(seconds / 60, 0)} min`;
    if (seconds < 2 * 86400) return tr`${fmt(seconds / 3600, 1)} h`;
    return tr`${fmt(seconds / 86400, 1)} days`;
  }
  // parts of a time in the record's own time zone (Brussels), whatever the reader's
  function zoned(t, tz) {
    const parts = Object.fromEntries(new Intl.DateTimeFormat("en-GB", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", hourCycle: "h23", weekday: "short" })
      .formatToParts(new Date(t * 1000)).map((x) => [x.type, x.value]));
    return { day: `${parts.year}-${parts.month}-${parts.day}`, hour: Number(parts.hour) };
  }
  const dayLabel = (iso, opts = { weekday: "short", day: "numeric", month: "short" }) => new Date(`${iso}T12:00:00`).toLocaleDateString(locale, opts);
  function daysHtml(days, day0) {
    const base = new Date(`${day0}T12:00:00`);
    const iso = (i) => { const d = new Date(base); d.setDate(base.getDate() + i); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
    const cells = days.map((v, i) => {
      const text = `${dayLabel(iso(i))}: ${v === null ? tr("no record") : pct(v, v > 0.99 && v < 1 ? 1 : 0)}`;
      return `<li class="day ${dayClass(v)}" style="--v:${v ?? 0}" title="${esc(text)}"><span class="sr">${esc(text)}</span></li>`;
    }).join("");
    return `<ol class="days" aria-label="${esc(tr("Availability per day over 30 days"))}">${cells}</ol>
      <div class="axis-row"><span>${esc(dayLabel(iso(0), { day: "numeric", month: "short" }))}</span><span>${esc(tr("today"))}</span></div>
      <div class="legend days-key"><span>${esc(tr("Bar height: share of the day in service"))}</span><span><i class="d-ok"></i>${esc(tr("99% or more"))}</span><span><i class="d-part"></i>${esc(tr("50 to 99%"))}</span><span><i class="d-bad"></i>${esc(tr("under 50%"))}</span><span><i class="d-none"></i>${esc(tr("no record"))}</span></div>`;
  }
  function hoursHtml(hours, generated, tz) {
    const last = Math.floor(generated / 3600), first = last - hours.length + 1;
    const rows = new Map();
    for (let i = 0; i < hours.length; i++) {
      const z = zoned((first + i) * 3600, tz);
      if (!rows.has(z.day)) rows.set(z.day, Array(24).fill("."));
      rows.get(z.day)[z.hour] = hours[i];
    }
    const counts = {};
    for (const c of hours) counts[c] = (counts[c] || 0) + 1;
    const summary = Object.entries(HOUR_STATUS).filter(([c]) => counts[c]).map(([c, s]) => `${st(s).label}: ${counts[c]} h`).join(", ");
    const body = [...rows.entries()].slice(-7).map(([day, cells]) => `<div class="hrow"><span>${esc(dayLabel(day, { weekday: "short", day: "numeric" }))}</span>${cells.map((c) =>
      `<i${HOUR_STATUS[c] ? ` style="background:var(${st(HOUR_STATUS[c]).color})"` : ""}></i>`).join("")}</div>`).join("");
    return `<div class="hours" role="img" aria-label="${esc(tr`Hour by hour over 7 days. ${summary || tr("no record")}`)}">${body}
      <div class="hrow axis"><span></span>${[0, 3, 6, 9, 12, 15, 18, 21].map((h) => `<b style="grid-column:${h + 2}">${h}</b>`).join("")}</div></div>`;
  }
  function heatHtml(heat) {
    const monday = new Date("2026-01-05T12:00:00");
    const name = (k) => { const d = new Date(monday); d.setDate(monday.getDate() + k); return d.toLocaleDateString(locale, { weekday: "short" }); };
    const rows = Array.from({ length: 7 }, (_, k) => `<div class="hrow"><span>${esc(name(k))}</span>${[...heat.slice(k * 24, k * 24 + 24)].map((c) =>
      (c === "." ? "<i></i>" : `<i class="heat" style="opacity:${(0.12 + 0.88 * Number(c) / 9).toFixed(2)}"></i>`)).join("")}</div>`).join("");
    return `<div class="hours" role="img" aria-label="${esc(tr("Share of time down by weekday and hour, last 28 days"))}">${rows}
      <div class="hrow axis"><span></span>${[0, 6, 12, 18].map((h) => `<b style="grid-column:${h + 2}">${h} h</b>`).join("")}</div></div>`;
  }
  // a repeater that drops at night and holds by day: often a solar node whose battery runs out
  function nightPattern(heat) {
    const mean = (hours) => { const v = []; for (let d = 0; d < 7; d++) for (const h of hours) { const c = heat[d * 24 + h]; if (c !== ".") v.push(Number(c)); } return v.length >= 7 ? v.reduce((a, b) => a + b, 0) / v.length : null; };
    const night = mean([0, 1, 2, 3, 4, 5]), day = mean([9, 10, 11, 12, 13, 14, 15, 16]);
    return night !== null && day !== null && night >= 3 && day <= 1;
  }
  async function drawHistory(pk) {
    const host = $("#d-hist");
    if (!host) return;
    const H = await loadHistory();
    if ($("#d-hist") !== host) return;                // another repeater was opened meanwhile
    const h = H?.nodes?.[pk];
    if (!h) {
      host.innerHTML = `<p class="muted">${esc(H ? tr("No availability record for this repeater yet.") : tr("The availability record is served with the dashboard over http(s)."))}</p>`;
      return;
    }
    const sinceH = (H.generated - H.since) / 3600;
    const young = sinceH < 30 * 24;
    const inc = h.incidents.slice().reverse();
    const item = (i) => {
      const len = (i.end ?? H.generated) - i.start;
      return `<li>${dot(st(i.worst).color)}<b>${esc(new Date(i.start * 1000).toLocaleString(locale, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }))}</b>
        <span class="muted">${esc(i.end === null ? tr`ongoing for ${span(len)}` : tr`lasted ${span(len)}`)} · ${esc(st(i.worst).label)}</span></li>`;
    };
    const incList = !inc.length ? `<p class="muted">${esc(tr("No outage of 30 minutes or more in 30 days."))}</p>`
      : `<ol class="incident-list">${inc.slice(0, 5).map(item).join("")}</ol>${inc.length > 5 ? `<details class="node-more"><summary>${esc(tr`${inc.length - 5} earlier outages`)}</summary><ol class="incident-list">${inc.slice(5).map(item).join("")}</ol></details>` : ""}`;
    host.innerHTML = `
      ${young ? `<p class="note">${esc(tr`The record started ${dayLabel(zoned(H.since, H.tz).day, { day: "numeric", month: "long" })} (${span(H.generated - H.since)} ago) and fills in over time.`)}</p>` : ""}
      ${nightPattern(h.heatmap) ? `<p class="note">${esc(tr("Outages mostly happen at night. If this repeater runs on solar power, its battery may not last until morning."))}</p>` : ""}
      <h4>${esc(tr("Day by day"))}</h4>${daysHtml(h.days, H.day0)}
      <h4>${esc(tr("Hour by hour, last 7 days"))}</h4>${hoursHtml(h.hours, H.generated, H.tz)}
      <h4>${esc(tr("Outages in 30 days"))}</h4>${incList}
      <details class="node-more"${mode === "expert" ? " open" : ""}><summary>${esc(tr("When outages happen (weekday and hour)"))}</summary>${heatHtml(h.heatmap)}
        <p class="cap">${esc(tr("Darker: down more often at that time over the last 28 days. Times in Brussels."))}</p></details>`;
  }
  function renderNode(pk) {
    const n = NODES.get(pk);
    const dr = drawer;
    if (!dr.open) {
      drawerOpener = document.activeElement !== document.body ? document.activeElement : null;
      dr.show();
    }
    dr.scrollTop = 0;
    atlasFocus(NODES.has(pk) ? pk : null);
    if (!n) {
      const o = OBS.get(pk);
      dr.innerHTML = tr`<header class="record-head"><h2 id="drawer-title">${esc(o ? o.name : pk.slice(0, 12))}</h2><button class="btn icon close" id="dclose" aria-label="Close" title="Close"><svg class="ui-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg></button></header><p class="muted">Not a regional repeater in this window.</p>`;
    } else {
      const link = D.meta.node_link_template ? D.meta.node_link_template.replace("{pubkey}", encodeURIComponent(pk)) : null;
      const why = n.basis === "packets" ? tr`Last relay ${ago(n.gap_h)} ago; that silence spans ${fmt(n.expected_missing, 1)} of its typical gaps (measured in packets captured by the observers that usually hear it).` : n.basis === "advert-only" ? tr("No relay seen in the window, but a recent advert.") : tr("No evidence in the window.");
      dr.innerHTML = tr`<header class="record-head"><h2 id="drawer-title">${esc(n.name)}</h2><button class="btn icon close" id="dclose" aria-label="Close" title="Close"><svg class="ui-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg></button></header>
        <p class="record-key">${esc(pk)}</p>
        <p class="node-state" data-s="${esc(n.status)}">${glyph(n.status, 14)}<b>${esc(st(n.status).label)}</b><span class="muted" data-for="expert">${tr("P(alive)")} <data value="${n.p_alive}">${fmt(n.p_alive, 3)}</data></span></p>
        <p class="node-story">${esc(relayStory(n))}</p>
        <dl class="node-facts">
          <div><dt>Available, last 7 days</dt><dd>${avail(n.up7)}</dd></div>
          <div><dt>Last 30 days</dt><dd>${avail(n.up30)}</dd></div>
          <div><dt>Outages in 30 days</dt><dd>${n.incidents30 ?? "—"}</dd></div>
          <div><dt>Last relay</dt><dd>${ago(n.gap_h)}</dd></div>
        </dl>
        ${bemeshHtml(bemeshOf(pk))}
        <section class="node-section"><h3>Availability</h3><div id="d-hist"><p class="muted">${tr("Loading the availability record…")}</p></div></section>
        <details class="node-more"${mode === "expert" ? " open" : ""}><summary>${tr("All measurements")}</summary>
        <p class="muted small">${esc(why)}</p>
        <div class="kv">
          <div><span>Relays 1 h / 24 h</span>${fmt(n.relays_1h, 0)} / ${compact(n.relays_24h)}</div>
          <div><span>Observers capturing it</span>${n.observers}</div>
          <div><span>Transmit index</span>${n.tx_index === null ? "—" : `${fmtS(n.tx_index, 1)} ±${fmt(1.96 * n.tx_se, 1)} dB (${tr`${n.tx_links} links`})`}</div>
          <div><span>Observer SNR (naive)</span>${n.naive_snr === null ? "—" : fmt(n.naive_snr, 1) + " dB"} ${n.observer_bias !== null ? `<span class="muted">(${tr("Observer bias")} ${fmtS(n.observer_bias, 1)} dB)</span>` : ""}</div>
          <div><span>Receive index (repeater-measured)</span>${n.rx_index === null ? "—" : `${fmtS(n.rx_index, 1)} dB (${tr`${n.rx_links} links`})`}</div>
          <div><span>Working link at 5 km</span>${n.link5_p == null ? "—" : pct(n.link5_p)}</div>
          <div><span>Open-path RF margin at 5 km</span>${n.radio_margin_db == null ? "—" : fmtS(n.radio_margin_db, 1) + " dB"}</div>
          <div><span>Range 50% / 90% · handheld 50%</span>${n.range50_km === null || n.range50_km === undefined ? "—" : `${fmt(n.range50_km, 1)} / ${fmt(n.range90_km, 1)} · ${fmt(n.handheld50_km, 1)} km`}</div>
          <div><span>Links / centrality / k-core</span>${n.degree} / ${fmt(n.betweenness * 100, 1)} / ${n.core}</div>
          <div><span>TX duty 1 h / 24 h</span>${pct(n.duty_1h, 2)} / ${pct(n.duty_24h, 2)}</div>
          <div><span>Last advert</span>${ago(n.last_advert_h)}</div>
          <div><span>Clock</span>${clockCell(clockOf(pk))}${clockOf(pk) ? `<div class="muted small">${esc(clockTitle(clockOf(pk)))}</div>` : ""}</div>
          <div><span>Identity</span>${esc(n.id_source || "—")}</div>
          <div><span>Type</span>${esc(n.type)}</div>
        </div></details>
        ${n.spark ? tr`<h3>Relays per hour (24 h)</h3><div id="d-spark"></div>` : ""}
        ${n.articulation ? tr`<div class="note"><h3>Single point of failure</h3>${esc(tr`If it fails, ${n.cuts_off.length} nodes are cut off: ${n.cuts_off.map(nameOf).join(", ")}`)}</div>` : ""}
        <h3>Neighbours (from packet paths)</h3><div id="d-neigh"></div>
        <p class="node-links"><button type="button" class="btn" id="dcopy">Copy link</button><button type="button" class="btn" id="dwatch" aria-pressed="false"></button>${link ? tr` <a href="${esc(link)}" target="_blank" rel="noopener noreferrer">Open in the analyzer ↗</a>` : ""}</p>`;
      const now = D.meta.generated;
      if (n.spark) lineChart($("#d-spark"), { x: n.spark.map((_, i) => now - (23 - i) * 3600), series: [{ name: tr("Relays"), values: n.spark, color: "var(--s1)", area: true }], fmtX: (t) => new Date(t * 1000).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" }), height: 140, table: false });
      drawHistory(pk);
      $("#d-neigh").insertAdjacentHTML("afterend", `<section class="node-section" data-for="expert"><h3>${esc(tr("Latest packets"))}</h3><div id="d-packets"><p class="muted">${esc(tr("Loading the packet list…"))}</p></div></section>`);
      if (mode === "expert") nodePackets(pk, $("#d-packets"));
      table($("#d-neigh"), [
        { key: "pk", name: tr("Neighbour"), html: (r) => esc(nameOf(r.pk)), sortv: (r) => nameOf(r.pk) },
        { key: "w", name: tr("Packets"), num: true, html: (r) => compact(r.w) },
        { key: "d", name: "km", num: true, html: (r) => fmt(r.d, 1) },
        { key: "snr_out", name: "SNR →", num: true, html: (r) => (r.snr_out === null ? (r.pred_out === null ? "—" : `<span class="muted">~${fmt(r.pred_out, 0)}</span>`) : fmt(r.snr_out, 1)), title: tr("measured median (model estimate in grey)") },
        { key: "snr_in", name: "SNR ←", num: true, html: (r) => (r.snr_in === null ? (r.pred_in === null ? "—" : `<span class="muted">~${fmt(r.pred_in, 0)}</span>`) : fmt(r.snr_in, 1)) },
      ], (NEIGH.get(pk) || []).slice().sort((x, y) => y.w - x.w).slice(0, 25), { sort: "w", onClick: (k) => NODES.has(k) && openNode(k) });
    }
    $("#dclose").onclick = () => dr.close();
    dr.setAttribute("aria-labelledby", "drawer-title");
    $("#dclose").focus({ preventScroll: true });
    $("#dcopy")?.addEventListener("click", async (ev) => {
      const url = location.href;
      try { await navigator.clipboard.writeText(url); ev.target.textContent = tr("Link copied"); }
      catch { ev.target.textContent = url; }
    });
    const watchButton = $("#dwatch");
    if (watchButton) {
      if (!repeaterWatch) watchButton.hidden = true;
      else {
        repeaterWatch.paint(watchButton, repeaterWatch.isWatched(pk));
        watchButton.addEventListener("click", () => repeaterWatch.toggle(pk, watchButton));
      }
    }
  }
