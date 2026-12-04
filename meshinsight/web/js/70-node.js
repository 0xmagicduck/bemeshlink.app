  // ----------------------------------------------------------- repeater detail
  const drawer = $("#drawer");
  drawer.addEventListener("close", leaveNode);
  function closeNodePanel() {
    if (drawer.open) drawer.close();
  }
  function renderNode(pk) {
    const n = NODES.get(pk);
    const dr = drawer;
    if (!dr.open) dr.showModal();
    if (!n) {
      const o = OBS.get(pk);
      dr.innerHTML = tr`<button class="btn close" id="dclose">Close</button><h2>${esc(o ? o.name : pk.slice(0, 12))}</h2><p class="muted">Not a regional repeater in this window.</p>`;
    } else {
      const link = D.meta.node_link_template ? D.meta.node_link_template.replace("{pubkey}", encodeURIComponent(pk)) : null;
      const why = n.basis === "packets" ? tr`Last relay ${ago(n.gap_h)} ago; that silence spans ${fmt(n.expected_missing, 1)} of its typical gaps (measured in packets captured by the observers that usually hear it).` : n.basis === "advert-only" ? tr("No relay seen in the window, but a recent advert.") : tr("No evidence in the window.");
      dr.innerHTML = tr`<button class="btn close" id="dclose">Close</button>
        <h2>${esc(n.name)}</h2><div class="mono">${esc(pk)}</div>
        <div class="node-state">${pill(n.status)} <span class="muted">${tr("P(alive)")} ${fmt(n.p_alive, 3)}</span></div>
        <p class="muted small">${esc(why)}</p>
        <div class="kv">
          <div><span>Relays 1 h / 24 h</span>${fmt(n.relays_1h, 0)} / ${compact(n.relays_24h)}</div>
          <div><span>Observers capturing it</span>${n.observers}</div>
          <div><span>Transmit index</span>${n.tx_index === null ? "—" : `${fmtS(n.tx_index, 1)} ±${fmt(1.96 * n.tx_se, 1)} dB (${tr`${n.tx_links} links`})`}</div>
          <div><span>Observer SNR (naive)</span>${n.naive_snr === null ? "—" : fmt(n.naive_snr, 1) + " dB"} ${n.observer_bias !== null ? `<span class="muted">(${tr("Observer bias")} ${fmtS(n.observer_bias, 1)} dB)</span>` : ""}</div>
          <div><span>Receive index (repeater-measured)</span>${n.rx_index === null ? "—" : `${fmtS(n.rx_index, 1)} dB (${tr`${n.rx_links} links`})`}</div>
          <div><span>Open-path RF margin at 5 km</span>${n.radio_margin_db == null ? "—" : fmtS(n.radio_margin_db, 1) + " dB"}</div>
          <div><span>Range 50% / 90% · handheld 50%</span>${n.range50_km === null || n.range50_km === undefined ? "—" : `${fmt(n.range50_km, 1)} / ${fmt(n.range90_km, 1)} · ${fmt(n.handheld50_km, 1)} km`}</div>
          <div><span>Links / centrality / k-core</span>${n.degree} / ${fmt(n.betweenness * 100, 1)} / ${n.core}</div>
          <div><span>TX duty 1 h / 24 h</span>${pct(n.duty_1h, 2)} / ${pct(n.duty_24h, 2)}</div>
          <div><span>Last advert</span>${ago(n.last_advert_h)}</div>
          <div><span>Clock</span>${clockCell(clockOf(pk))}${clockOf(pk) ? `<div class="muted small">${esc(clockTitle(clockOf(pk)))}</div>` : ""}</div>
          <div><span>Identity</span>${esc(n.id_source || "—")}</div>
          <div><span>Type</span>${esc(n.type)}</div>
        </div>
        ${n.spark ? tr`<h3>Relays per hour (24 h)</h3><div id="d-spark"></div>` : ""}
        ${n.articulation ? tr`<div class="note"><h3>Single point of failure</h3>${esc(tr`If it fails, ${n.cuts_off.length} nodes are cut off: ${n.cuts_off.map(nameOf).join(", ")}`)}</div>` : ""}
        <h3>Neighbours (from packet paths)</h3><div id="d-neigh"></div>
        <p class="node-links"><button type="button" class="btn" id="dcopy">Copy link</button>${link ? tr` <a href="${esc(link)}" target="_blank" rel="noopener noreferrer">Open in the analyzer ↗</a>` : ""}</p>`;
      const now = D.meta.generated;
      if (n.spark) lineChart($("#d-spark"), { x: n.spark.map((_, i) => now - (23 - i) * 3600), series: [{ name: tr("Relays"), values: n.spark, color: "var(--s1)", area: true }], fmtX: (t) => new Date(t * 1000).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" }), height: 140, table: false });
      table($("#d-neigh"), [
        { key: "pk", name: tr("Neighbour"), html: (r) => esc(nameOf(r.pk)), sortv: (r) => nameOf(r.pk) },
        { key: "w", name: tr("Packets"), num: true, html: (r) => compact(r.w) },
        { key: "d", name: "km", num: true, html: (r) => fmt(r.d, 1) },
        { key: "snr_out", name: "SNR →", num: true, html: (r) => (r.snr_out === null ? (r.pred_out === null ? "—" : `<span class="muted">~${fmt(r.pred_out, 0)}</span>`) : fmt(r.snr_out, 1)), title: tr("measured median (model estimate in grey)") },
        { key: "snr_in", name: "SNR ←", num: true, html: (r) => (r.snr_in === null ? (r.pred_in === null ? "—" : `<span class="muted">~${fmt(r.pred_in, 0)}</span>`) : fmt(r.snr_in, 1)) },
      ], (NEIGH.get(pk) || []).slice().sort((x, y) => y.w - x.w).slice(0, 25), { sort: "w", onClick: (k) => NODES.has(k) && openNode(k) });
    }
    $("#dclose").onclick = () => dr.close();
    $("#dclose").focus();
    $("#dcopy")?.addEventListener("click", async (ev) => {
      const url = location.href;
      try { await navigator.clipboard.writeText(url); ev.target.textContent = tr("Link copied"); }
      catch { ev.target.textContent = url; }
    });
  }
