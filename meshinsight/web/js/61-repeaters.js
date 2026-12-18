  // ----------------------------------------------------------------- repeaters
  // One precision table for both modes: Simple reads each repeater in words beside the atlas,
  // Expert adds every model column over a full sheet. Problems sort first; the rows the filters
  // keep stand out on the map, and the row under the pointer is ringed there.
  const SEVERITY = { down: 0, "likely-down": 1, uncertain: 2, idle: 3, up: 4, retired: 5 };
  // relays per hour over 24 h (nodes[].spark), each row on its own scale: the shape shows when it
  // relays, the figure beside it how much; an empty strip is a silent repeater
  function bars24(values) {
    if (!values?.length) return "";
    const peak = Math.max(1, ...values);
    return `<svg class="bars24" viewBox="0 0 ${values.length * 3 - 1} 14" preserveAspectRatio="none" aria-hidden="true">${values.map((v, i) =>
      v > 0 ? `<rect x="${i * 3}" y="${(14 - 14 * v / peak).toFixed(1)}" width="2" height="${(14 * v / peak).toFixed(1)}"/>` : "").join("")}</svg>`;
  }
  const avail = (v) => (v === null || v === undefined ? "—" : pct(v, v > 0.99 && v < 1 ? 1 : 0));
  let repTable;
  // "Near me": the reader's position and the radio model's chance from there (reachProbability,
  // 30-models.js); like the reach check it stays in this browser, out of the address
  let repNear = null;
  function repNearAt(lat, lon) {
    const R = reachModel();
    let chance = null;
    if (R) {
      chance = new Map(R.nodes.map((n) => [n.pk, 0]));
      for (const b of reachProbability(R, lat, lon, "street", 5, Infinity).best) chance.set(b.pk, b.p);
    }
    repNear = { lat, lon, chance };
    atlasCenter(lat, lon, 11);
    setParams({ sort: "km", dir: "1" });
    repeaters();
  }
  function repeaters() {
    const expert = mode === "expert";
    const cols = [
      { key: "status", name: tr("State"), cls: "c-state", sortv: (r) => SEVERITY[r.status] ?? 9,
        html: (r) => `<span class="state-cell" data-s="${esc(r.status)}">${glyph(r.status)}<span>${esc(st(r.status).label)}</span></span>` },
      { key: "name", name: tr("Repeater"), cls: "c-name", open: true, sortv: (r) => r.name.toLowerCase(),
        html: (r) => `<b>${esc(r.name)}</b><span class="key">${esc(r.pk.slice(0, 8))}</span>${expert && r.articulation ? tr('<span class="tag" title="cut vertex: its failure isolates part of the mesh">cut</span>') : ""}${expert && r.id_source?.startsWith("seed") ? tr('<span class="tag" title="identity from the analyzer directory, no advert decoded yet">seed</span>') : ""}${bemeshOf(r.pk)?.state === "warn" ? `<span class="tag" title="${esc(tr`#BEmesh check, to fix: ${bemeshWarnings(bemeshOf(r.pk)).join(", ")}`)}">#BEmesh</span>` : ""}` },
      { key: "gap_h", name: tr("Last relay"), num: true, cls: "c-gap", html: (r) => ago(r.gap_h), title: tr("Time since the last relayed packet") },
      { key: "relays_24h", name: tr("Relays, 24 h"), num: true, cls: "c-spark", html: (r) => `<span class="spark-cell">${bars24(r.spark)}<span>${compact(r.relays_24h)}</span></span>` },
      { key: "up7", name: tr("Up 7 d"), num: true, cls: "c-up", html: (r) => avail(r.up7), sortv: (r) => r.up7 ?? -1, title: tr("Share of the last 7 days the repeater was in service; collector gaps are left out") },
    ];
    // Expert also reads the pace, the last hour and every model column
    if (expert) cols.splice(3, 0, { key: "rate_h", name: tr("Usual pace"), num: true, cls: "c-rate", html: (r) => esc(every(r.rate_h) || "—"), sortv: (r) => r.rate_h ?? -1, title: tr("Usual interval between two relays, from its own history") },);
    if (expert) cols.splice(5, 0, { key: "relays_1h", name: tr("1 h"), num: true, cls: "c-1h", html: (r) => fmt(r.relays_1h, 0), title: tr("Relays in the last hour") });
    if (expert) cols.splice(2, 0,
      { key: "p_alive", name: tr("P(alive)"), num: true, html: (r) => fmt(r.p_alive, 2), title: tr("Posterior probability the repeater is working, from its own burstiness and the activity of the observers that usually hear it") });
    if (expert) cols.push(
      { key: "observers", name: tr("Seen by"), num: true, title: tr("Distinct observers that captured its relays") },
      { key: "radio_margin_db", name: tr("Margin @5 km"), num: true, html: (r) => (r.radio_margin_db === null ? "—" : fmtS(r.radio_margin_db, 1) + " dB"), title: tr("Debiased expected SNR margin over the demod floor for an average receiver 5 km away") },
      { key: "range50_km", name: tr("Range 50%"), num: true, html: (r) => (r.range50_km === null || r.range50_km === undefined ? "—" : fmt(r.range50_km, 1) + " km"), title: tr("Distance at which a link to an average node works with probability 50% (censored radio model)") },
      { key: "naive_snr", name: tr("Observer SNR"), num: true, html: (r) => (r.naive_snr === null ? "—" : fmt(r.naive_snr, 1) + " dB"), title: tr("Median SNR at the observers that heard it directly — what an analyzer shows") },
      { key: "degree", name: tr("Links"), num: true },
      { key: "betweenness", name: tr("Centrality"), num: true, html: (r) => fmt(r.betweenness * 100, 1) },
      { key: "duty_1h", name: tr("TX duty 1 h"), num: true, html: (r) => pct(r.duty_1h, 2), title: tr("Observed lower bound of transmit airtime share") },
      { key: "clock", name: tr("Clock"), html: (r) => clockCell(clockOf(r.pk)), sortv: (r) => { const c = clockOf(r.pk); return c ? ["ok", "drift", "reset", "wrong", "unset"].indexOf(c.category) * 1e10 + Math.abs(c.offset_s) : -1; }, title: tr("From the time signed in its adverts over the last 7 days (observer clocks calibrated). Hover for the detail.") });
    if (repNear) {
      const km = (r) => (Number.isFinite(r.lat) && Number.isFinite(r.lon) ? haversineKm(repNear.lat, repNear.lon, r.lat, r.lon) : null);
      cols.splice(2, 0, { key: "km", name: tr("Distance"), num: true, cls: "c-km", sortv: km,
        html: (r) => (km(r) === null ? "—" : `${fmt(km(r), 1)} km`), title: tr("Straight-line distance from your position") });
      if (repNear.chance) cols.splice(3, 0, { key: "chance", name: tr("Chance from here"), num: true, cls: "c-chance",
        sortv: (r) => repNear.chance.get(r.pk) ?? null, html: (r) => pct(repNear.chance.get(r.pk)),
        title: tr("Chance that a handheld in the street at your position reaches this repeater, from the radio model") });
    }
    // filters, scope and sort live in the URL: #repeaters?q=…&scope=all&hide=retired,idle&sort=gap_h&dir=1
    const statuses = Object.keys(SEVERITY);
    const P = route.params;
    const hidden = new Set((P.hide || "").split(",").filter((x) => statuses.includes(x)));
    const active = new Set(statuses.filter((x) => !hidden.has(x)));
    let q = searchKey((P.q || "").trim()), scope = expert && P.scope === "all" ? "all" : "region";
    $("#rep-q").value = P.q || "";
    $("#rep-scope").value = scope;
    const matching = () => D.nodes.filter((n) => (scope === "all" || n.region) && (!q || searchKey(n.name).includes(q) || n.pk.startsWith(q)));
    const chips = $("#rep-chips");
    const drawChips = (pool) => {
      const count = {};
      for (const n of pool) count[n.status] = (count[n.status] || 0) + 1;
      chips.innerHTML = statuses.map((x) => `<button type="button" class="chip" aria-pressed="${active.has(x)}" data-s="${x}">${glyph(x)}<span>${esc(st(x).label)}</span><data value="${count[x] || 0}">${fmt(count[x] || 0, 0)}</data></button>`).join("");
    };
    repTable = table($("#rep-table"), cols, [], { onClick: openNode, sort: P.sort, dir: P.dir === "1" ? 1 : -1,
      caption: tr("Repeaters, problems first"), onSort: (key, dir) => setParams({ sort: key, dir: dir > 0 ? "1" : "" }) });
    const refresh = () => {
      const pool = matching(), rows = pool.filter((n) => active.has(n.status))
        .sort((a, b) => (SEVERITY[a.status] ?? 9) - (SEVERITY[b.status] ?? 9) || b.importance - a.importance);
      drawChips(pool);
      $("#rep-count").textContent = tr`${fmt(rows.length, 0)} results`;
      repTable.setRows(rows);
      atlasFilter(q || hidden.size || scope === "all" ? new Set(rows.map((n) => n.pk)) : null);
    };
    chips.onclick = (e) => {
      const b = e.target.closest(".chip");
      if (!b) return;
      const x = b.dataset.s;
      active.has(x) ? (active.delete(x), hidden.add(x)) : (active.add(x), hidden.delete(x));
      setParams({ hide: [...hidden].join(",") });
      refresh();
    };
    $("#rep-q").oninput = (e) => { q = searchKey(e.target.value.trim()); setParams({ q: e.target.value.trim() }); refresh(); };
    $("#rep-scope").onchange = (e) => { scope = e.target.value; setParams({ scope: scope === "all" ? "all" : "" }); refresh(); atlasApply(); };
    const near = $("#rep-near");
    near.setAttribute("aria-pressed", String(!!repNear));
    near.onclick = () => {
      if (repNear) { repNear = null; setParams({ sort: "", dir: "" }); repeaters(); return; }
      if (!navigator.geolocation) { $("#rep-count").textContent = tr("This browser cannot give your position."); return; }
      $("#rep-count").textContent = tr("Looking for your position…");
      navigator.geolocation.getCurrentPosition((pos) => repNearAt(pos.coords.latitude, pos.coords.longitude),
        () => { $("#rep-count").textContent = tr("Your position is not available (permission refused or no signal)."); },
        { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
    };
    const host = $("#rep-table");
    host.onpointerover = (ev) => atlasHover(ev.target.closest("tr[data-k]")?.dataset.k || null);
    host.onpointerleave = () => atlasHover(null);
    host.onfocusin = (ev) => atlasHover(ev.target.closest("tr[data-k]")?.dataset.k || null);
    host.onfocusout = () => atlasHover(null);
    refresh();
  }
