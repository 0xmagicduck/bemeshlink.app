  // ----------------------------------------------------------------- repeaters
  let repTable;
  function repeaters() {
    const cols = [
      { key: "name", name: tr("Repeater"), html: (r) => `<b>${esc(r.name)}</b>${r.articulation ? tr('<span class="tag" title="cut vertex: its failure isolates part of the mesh">cut</span>') : ""}${r.id_source && r.id_source.startsWith("seed") ? tr('<span class="tag" title="identity from the analyzer directory, no advert decoded yet">seed</span>') : ""}<div class="mono">${esc(r.pk.slice(0, 10))}</div>`, sortv: (r) => r.name.toLowerCase() },
      { key: "status", name: tr("Status"), html: (r) => pill(r.status), sortv: (r) => r.p_alive },
      { key: "p_alive", name: tr("P(alive)"), num: true, html: (r) => fmt(r.p_alive, 2), title: tr("Posterior probability the repeater is working, from its own burstiness and the activity of the observers that usually hear it") },
      { key: "gap_h", name: tr("Last evidence"), num: true, html: (r) => ago(r.gap_h) },
      { key: "up7", name: tr("Up 7 d"), num: true, html: (r) => (r.up7 === null || r.up7 === undefined ? "—" : pct(r.up7, r.up7 > 0.99 && r.up7 < 1 ? 1 : 0)), sortv: (r) => r.up7 ?? -1, title: tr("Share of the last 7 days the repeater was in service; collector gaps are left out") },
      { key: "relays_24h", name: tr("Relays 24 h"), html: (r) => `<div class="spark-cell">${sparkline(r.spark)}<span>${compact(r.relays_24h)}</span></div>`, num: true },
      { key: "relays_1h", name: "1 h", num: true, html: (r) => fmt(r.relays_1h, 0) },
      { key: "observers", name: tr("Seen by"), num: true, title: tr("Distinct observers that captured its relays") },
      { key: "radio_margin_db", name: tr("Margin @5 km"), num: true, html: (r) => (r.radio_margin_db === null ? "—" : fmtS(r.radio_margin_db, 1) + " dB"), title: tr("Debiased expected SNR margin over the demod floor for an average receiver 5 km away") },
      { key: "range50_km", name: tr("Range 50%"), num: true, html: (r) => (r.range50_km === null || r.range50_km === undefined ? "—" : fmt(r.range50_km, 1) + " km"), title: tr("Distance at which a link to an average node works with probability 50% (censored radio model)") },
      { key: "naive_snr", name: tr("Observer SNR"), num: true, html: (r) => (r.naive_snr === null ? "—" : fmt(r.naive_snr, 1) + " dB"), title: tr("Median SNR at the observers that heard it directly — what an analyzer shows") },
      { key: "degree", name: tr("Links"), num: true },
      { key: "betweenness", name: tr("Centrality"), num: true, html: (r) => fmt(r.betweenness * 100, 1) },
      { key: "duty_1h", name: tr("TX duty 1 h"), num: true, html: (r) => pct(r.duty_1h, 2), title: tr("Observed lower bound of transmit airtime share") },
      { key: "clock", name: tr("Clock"), html: (r) => clockCell(clockOf(r.pk)), sortv: (r) => { const c = clockOf(r.pk); return c ? ["ok", "drift", "reset", "wrong", "unset"].indexOf(c.category) * 1e10 + Math.abs(c.offset_s) : -1; }, title: tr("From the time signed in its adverts over the last 7 days (observer clocks calibrated). Hover for the detail.") },
    ];
    // filters, scope and sort live in the URL: #repeaters?q=…&scope=all&hide=retired,idle&sort=gap_h&dir=1
    const statuses = ["up", "uncertain", "idle", "likely-down", "down", "retired"];
    const P = route.params;
    const hidden = new Set((P.hide || "").split(",").filter((x) => statuses.includes(x)));
    const active = new Set(statuses.filter((x) => !hidden.has(x)));
    let q = searchKey((P.q || "").trim()), scope = P.scope === "all" ? "all" : "region";
    $("#rep-q").value = P.q || "";
    $("#rep-scope").value = scope;
    const chips = $("#rep-chips");
    chips.innerHTML = statuses.map((x) => `<button type="button" class="chip" aria-pressed="${active.has(x)}" data-s="${x}">${dot(st(x).color)}${st(x).label}</button>`).join("");
    const rows = () => D.nodes.filter((n) => (scope === "all" || n.region) && active.has(n.status) &&
      (!q || searchKey(n.name).includes(q) || n.pk.startsWith(q))).sort((a, b) => b.importance - a.importance);
    repTable = table($("#rep-table"), cols, [], { onClick: openNode, sort: P.sort, dir: P.dir === "1" ? 1 : -1,
      onSort: (key, dir) => setParams({ sort: key, dir: dir > 0 ? "1" : "" }) });
    const refresh = () => {
      const filtered = rows();
      $("#rep-count").textContent = tr`${fmt(filtered.length, 0)} results`;
      repTable.setRows(filtered);
    };
    chips.onclick = (e) => {
      const b = e.target.closest(".chip");
      if (!b) return;
      const x = b.dataset.s;
      active.has(x) ? active.delete(x) : active.add(x);
      b.setAttribute("aria-pressed", active.has(x));
      setParams({ hide: statuses.filter((k) => !active.has(k)).join(",") });
      refresh();
    };
    $("#rep-q").oninput = (e) => { q = searchKey(e.target.value.trim()); setParams({ q: e.target.value.trim() }); refresh(); };
    $("#rep-scope").onchange = (e) => { scope = e.target.value; setParams({ scope: scope === "all" ? "all" : "" }); refresh(); };
    refresh();
  }
