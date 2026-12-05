  // ------------------------------------------------------------------- planner
  let PMAP = null;
  function plannerView() {
    const P = D.planner;
    if (PMAP) { PMAP.remove(); PMAP = null; }
    if (!P?.ok) {
      $("#pl-body").innerHTML = `<div class="card"><p class="muted">${tr`Planner unavailable · ${esc(tr(P?.reason || "radio model unavailable"))}`}</p></div>`;
      return;
    }
    const M = P.model, A = P.assumptions, gr = P.grid;
    const region = new Set(P.region_alive);
    const adj = new Map();
    const link = (u, v) => { if (!adj.has(u)) adj.set(u, new Set()); if (!adj.has(v)) adj.set(v, new Set()); adj.get(u).add(v); adj.get(v).add(u); };
    LIVE_EDGES.forEach(([u, v]) => link(u, v));
    region.forEach((r) => { if (!adj.has(r)) adj.set(r, new Set()); });
    const xy = (lat, lon) => [(lon - gr.lon0) * gr.kx, (lat - gr.lat0) * gr.ky];
    const nodes = Object.entries(P.nodes).map(([pk, n]) => ({ pk, lat: n[0], lon: n[1], tx: n[2], rx: n[3], region: !!n[4], xy: xy(n[0], n[1]) }));
    const base = resilience(adj, region);
    const nR = region.size;
    $("#pl-kpis").innerHTML = kpiHtml([
      [tr("Handheld coverage"), pct(P.coverage.share_50), tr`of the region with P(link) ≥ 50% · expected ${fmt(P.coverage.expected_km2, 0)} of ${fmt(P.coverage.area_km2, 0)} km²`],
      [tr("Hanging on one repeater"), `${P.base.exposed} / ${nR}`, tr("live regional repeaters cut off if a single repeater fails")],
      [tr("Outside the main mesh"), `${nR - P.base.in_main}`, tr("live regional repeaters with no path to the largest component")],
      [tr("A single neighbour"), `${nR - P.base.two_neighbours}`, tr("live regional repeaters with fewer than 2 live links")],
    ]);
    const host = $("#planmap");
    host.innerHTML = "";
    if (!window.L) { host.innerHTML = tr('<p class="cap map-missing">The map library did not load.</p>'); return; }
    const map = newMap(host, { preferCanvas: true });
    PMAP = map;
    const reg = D.meta.region;
    const goRegion = () => map.fitBounds(L.latLng(reg.lat, reg.lon).toBounds(reg.radius_km * 2300), { padding: [10, 10] });
    map.setView([reg.lat, reg.lon], 10);   // a view before any canvas layer; the region is fitted once the map is shown
    fitWhenVisible(map, goRegion);
    homeControl(map, goRegion);
    addTiles(map, host);
    const dlat = gr.step_km / 2 / gr.ky, dlon = gr.step_km / 2 / gr.kx;
    const covLayer = L.layerGroup().addTo(map);
    if (P.terrain) {
      L.control.layers(null, { [tr("Coverage")]: covLayer, [tr("Elevation data")]: terrainLayer(P.terrain) },
        { position: "topright", collapsed: false }).addTo(map);
    }
    P.coverage.cells.forEach(([la, lo, p]) => {
      if (p < 0.02) return;
      L.rectangle([[la - dlat, lo - dlon], [la + dlat, lo + dlon]], { stroke: false, fillColor: cssv("--good"), fillOpacity: 0.55 * p, interactive: false }).addTo(covLayer);
    });
    L.circle([reg.lat, reg.lon], { radius: reg.radius_km * 1000, color: cssv("--s1"), weight: 1.2, dashArray: "4 4", fill: false, interactive: false }).addTo(map);
    const pos = new Map(nodes.map((n) => [n.pk, [n.lat, n.lon]]));
    LIVE_EDGES.forEach(([u, v]) => { if (pos.has(u) && pos.has(v)) L.polyline([pos.get(u), pos.get(v)], { color: cssv("--ink-2"), weight: 1, opacity: 0.35, interactive: false }).addTo(map); });
    for (const n of nodes) {
      const col = !n.region ? cssv("--ink-2") : !base.main.has(n.pk) ? cssv("--critical") : base.exposed.has(n.pk) ? cssv("--warning") : cssv("--good");
      L.circleMarker([n.lat, n.lon], { radius: n.region ? 4.5 : 3, color: cssv("--surface"), weight: 1, fillColor: col, fillOpacity: n.region ? 0.95 : 0.6 })
        .bindTooltip(`<b>${esc(nameOf(n.pk))}</b>${row(tr("Transmit effect"), fmtS(n.tx, 1) + " dB")}${row(tr("Receive effect"), fmtS(n.rx, 1) + " dB")}${n.region ? row(tr("State"), !base.main.has(n.pk) ? tr("outside the main mesh") : base.exposed.has(n.pk) ? tr("hangs on one repeater") : tr("well connected")) : ""}`, { className: "mi-tip", direction: "top" })
        .on("click", () => openNode(n.pk)).addTo(map);
    }
    const sel = L.layerGroup().addTo(map);
    const siteLayer = L.layerGroup().addTo(map);
    const side = $("#pl-side");
    const linkLines = (lat, lon, links) => links.forEach(([pk, p]) => { if (pos.has(pk)) L.polyline([[lat, lon], pos.get(pk)], { color: cssv("--s1"), weight: 1 + 2.5 * p, opacity: 0.85, dashArray: "5 4", interactive: false }).addTo(sel); });
    const linkList = (links) => links.length ? tr`<table class="data mini"><thead><tr><th>Predicted link</th><th class="num">P</th><th class="num">km</th></tr></thead><tbody>${links.slice(0, 10).map(([pk, p, d]) => `<tr><td>${esc(nameOf(pk))}</td><td class="num">${pct(p)}</td><td class="num">${fmt(d, 1)}</td></tr>`).join("")}</tbody></table>` : tr('<p class="muted">No link more likely than not: this site would hang on long shots.</p>');
    const where = (nr) => (nr ? tr`${fmt(nr.km, 1)} km ${esc(nr.dir)} of ${esc(nr.name)}` : "");
    function showSite(s, title) {
      sel.clearLayers();
      linkLines(s.lat, s.lon, s.links || []);
      L.circleMarker([s.lat, s.lon], { radius: 9, color: cssv("--s1"), weight: 2.5, fill: false, interactive: false }).addTo(sel);
      const height = elevation(P.terrain, s.lat, s.lon);
      side.innerHTML = tr`<h3>${esc(title)}</h3><p class="muted">${where(s.near)} · <span class="mono">${fmt(s.lat, 5)}, ${fmt(s.lon, 5)}</span>${height === null ? "" : ` · ${fmt(height, 0)} m`}</p>
        <div class="kv">
          <div><span>Resilience gain</span>${fmt(s.resilience, 0)}</div>
          <div><span>Handheld coverage gained</span>${fmt(s.coverage_km2, 1)} km²</div>
          <div><span>Repeaters taken off a single point of failure</span>${s.exposed_fixed}</div>
          <div><span>Repeaters joined to the main mesh</span>${s.joined_main}</div>
          <div><span>Repeaters given a second neighbour</span>${s.second_neighbour}</div>
          <div><span>P(joins the main mesh)</span>${pct(s.p_connected)}</div>
        </div>${linkList(s.links || [])}`;
    }
    function whatIf(lat, lon, off) {
      const site = [lat, lon];
      const [x, y] = xy(lat, lon);
      const links = [];
      let miss = 1;
      for (const n of nodes) {
        const d = Math.hypot(x - n.xy[0], y - n.xy[1]);
        const loss = terrainLoss(P.terrain, site, [n.lat, n.lon], d);
        const p = Math.min(RM.link(M, d, off, n.rx, loss), RM.link(M, d, n.tx, off, loss));
        if (p < 0.002) continue;
        if (base.mainAll.has(n.pk)) miss *= 1 - p;
        if (p >= A.p_link) links.push([n.pk, p, d]);
      }
      links.sort((a, b) => b[1] - a[1]);
      const g2 = new Map([...adj].map(([k, vs]) => [k, new Set(vs)]));
      g2.set("__new__", new Set());
      links.forEach(([pk]) => { g2.get("__new__").add(pk); if (!g2.has(pk)) g2.set(pk, new Set()); g2.get(pk).add("__new__"); });
      const r2 = resilience(g2, region);
      const fixed = [...base.exposed].filter((u) => !r2.exposed.has(u)).length;
      const joined = [...r2.main].filter((u) => !base.main.has(u)).length;
      const deg = [...r2.two].filter((u) => !base.two.has(u)).length;
      const comp = A.companion_offset_db, floor = gr.step_km / 3;
      let cov = 0;
      for (const [cla, clo, pb] of P.coverage.cells) {
        const [cx, cy] = xy(cla, clo);
        const d = Math.max(Math.hypot(x - cx, y - cy), floor);
        const loss = terrainLoss(P.terrain, [cla, clo], site, d, 1.5);
        const p = Math.min(RM.link(M, d, comp, off, loss), RM.link(M, d, off, comp, loss));
        if (p > pb && p >= 0.002) cov += p - pb;
      }
      const pc = 1 - miss;
      return { lat, lon, links, exposed_fixed: fixed, joined_main: joined, second_neighbour: deg, resilience: 3 * fixed + 4 * joined + deg,
               coverage_km2: cov * gr.step_km * gr.step_km * pc, p_connected: pc, near: null };
    }
    const offSel = $("#pl-off");
    const configured = String(A.new_node_offset_db);
    if (![...offSel.options].some((option) => option.value === configured)) {
      offSel.add(new Option(tr`Configured site (${fmtS(A.new_node_offset_db)} dB)`, configured));
    }
    offSel.value = configured;
    const form = $("#pl-coordinates");
    form.elements.lat.value = reg.lat;
    form.elements.lon.value = reg.lon;
    const testSite = (lat, lon) => {
      form.elements.lat.value = lat.toFixed(5);
      form.elements.lon.value = lon.toFixed(5);
      const s = whatIf(lat, lon, Number(offSel.value));
      showSite(s, tr`Site simulation · ${offSel.selectedOptions[0].text}`);
    };
    map.on("click", (ev) => {
      testSite(ev.latlng.lat, ev.latlng.lng);
    });
    form.onsubmit = (ev) => {
      ev.preventDefault();
      const lat = form.elements.lat.valueAsNumber, lon = form.elements.lon.valueAsNumber;
      testSite(lat, lon);
      map.panTo([lat, lon]);
    };
    const numIcon = (k, cls) => L.divIcon({ className: "mi-node", html: `<div class="pl-pin ${cls}">${k}</div>`, iconSize: [22, 22], iconAnchor: [11, 11] });
    const objectives = {
      greedy: { list: P.greedy, label: (s, i) => tr`Step ${i + 1} of the plan` },
      balanced: { list: P.sites.balanced, label: (s, i) => tr`Balanced site #${i + 1}` },
      resilience: { list: P.sites.resilience, label: (s, i) => tr`Resilience site #${i + 1}` },
      coverage: { list: P.sites.coverage, label: (s, i) => tr`Coverage site #${i + 1}` },
      observer: { list: P.observer_sites, label: (s, i) => tr`Observer site #${i + 1}` },
    };
    function showObserver(s, title) {
      sel.clearLayers();
      s.repeaters.forEach((pk) => { if (pos.has(pk)) L.polyline([[s.lat, s.lon], pos.get(pk)], { color: cssv("--s3"), weight: 2, dashArray: "5 4", interactive: false }).addTo(sel); });
      const detail = tr`An observer here would hear ${s.repeaters.length} repeaters currently heard by at most ${A.blind_observers} observers.`;
      side.innerHTML = `<h3>${esc(title)}</h3><p class="muted">${where(s.near)}</p><p>${esc(detail)}</p><ul>${s.repeaters.map((pk) => `<li><button type="button" class="nlink tag" data-pk="${esc(pk)}">${esc(nameOf(pk))}</button> <span class="muted">${tr`(${P.blind[pk]} observers now)`}</span></li>`).join("")}</ul>`;
    }
    side.onclick = (e) => { const a = e.target.closest("[data-pk]"); if (a) openNode(a.dataset.pk); };
    function drawObjective(key) {
      setParams({ obj: key === "greedy" ? "" : key });
      siteLayer.clearLayers();
      sel.clearLayers();
      const ob = objectives[key];
      document.querySelectorAll("#pl-obj button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.o === key));
      ob.list.forEach((s, i) => {
        L.marker([s.lat, s.lon], { icon: numIcon(i + 1, key === "observer" ? "obs" : key === "greedy" ? "plan" : ""), zIndexOffset: 2000 - i })
          .on("click", (ev) => { L.DomEvent.stopPropagation(ev); key === "observer" ? showObserver(s, ob.label(s, i)) : showSite(s, ob.label(s, i)); })
          .addTo(siteLayer);
      });
      if (ob.list.length) key === "observer" ? showObserver(ob.list[0], ob.label(ob.list[0], 0)) : showSite(ob.list[0], ob.label(ob.list[0], 0));
      else side.innerHTML = key === "observer" ? `<p class="muted">${tr`Every live regional repeater is captured by more than ${A.blind_observers} observers.`}</p>` : tr('<p class="muted">No site improves this objective.</p>');
    }
    $("#pl-obj").onclick = (e) => { const b = e.target.closest("button[data-o]"); if (b) drawObjective(b.dataset.o); };
    drawObjective(Object.hasOwn(objectives, route.params.obj) ? route.params.obj : "greedy");
    const nm = (pk) => esc(nameOf(pk));
    table($("#pl-greedy"), [
      { key: "k", name: tr("Step"), num: true, html: (r) => r.k + 1 },
      { key: "near", name: tr("Where"), html: (r) => `${where(r.near)}<div class="mono">${fmt(r.lat, 5)}, ${fmt(r.lon, 5)}</div>`, sortv: (r) => r.k },
      { key: "n_links", name: tr("Links"), num: true },
      { key: "resilience", name: tr("Resilience"), num: true, html: (r) => `${fmt(r.resilience, 0)} <span class="muted">(${r.exposed_fixed} / ${r.joined_main} / ${r.second_neighbour})</span>`, title: tr("3 × repeaters off a single point of failure + 4 × joined to the main mesh + 1 × given a second neighbour") },
      { key: "coverage_km2", name: tr("Coverage"), num: true, html: (r) => fmt(r.coverage_km2, 1) + " km²" },
      { key: "after", name: tr("Afterwards"), html: (r) => tr`${r.after.exposed} hanging on one repeater · ${r.after.in_main} in the main mesh · ${fmt(r.after.expected_coverage_km2, 0)} km² covered`, sortv: (r) => r.k },
    ], P.greedy.map((g, k) => ({ ...g, k, kk: String(k) })), { sort: "k", dir: 1, key: "kk", onClick: (k) => { drawObjective("greedy"); const s = P.greedy[+k]; showSite(s, tr`Step ${+k + 1} of the plan`); map.panTo([s.lat, s.lon]); } });
    table($("#pl-upg"), [
      { key: "name", name: tr("Repeater"), html: (r) => `<b>${esc(r.name)}</b>`, sortv: (r) => (r.name || "").toLowerCase() },
      { key: "tx", name: tr("Transmit effect now"), num: true, html: (r) => fmtS(r.tx, 1) + " dB" },
      { key: "score", name: tr("Score"), num: true, html: (r) => fmt(r.score, 2) },
      { key: "resilience", name: tr("Resilience"), num: true, html: (r) => `${fmt(r.resilience, 0)} <span class="muted">(${r.exposed_fixed} / ${r.joined_main} / ${r.second_neighbour})</span>` },
      { key: "coverage_km2", name: tr("Coverage"), num: true, html: (r) => fmt(r.coverage_km2, 1) + " km²" },
      { key: "new_links", name: tr("New links"), html: (r) => (r.new_links.length ? r.new_links.slice(0, 4).map(([pk, p]) => `${nm(pk)} <span class="muted">${pct(p)}</span>`).join(", ") + (r.new_links.length > 4 ? ` +${r.new_links.length - 4}` : "") : tr('<span class="muted">none</span>')), sortv: (r) => r.new_links.length },
    ], P.upgrades, { sort: "score", onClick: openNode });
    $("#pl-terrain").textContent = P.terrain ? tr("Terrain-adjusted predictions within the elevation grid.") : "";
    $("#pl-assume").textContent = tr`Assumptions: a link counts when it works both ways with P ≥ ${pct(A.p_link)}; a new repeater is ${fmtS(A.new_node_offset_db, 0)} dB vs an average node, a handheld ${fmtS(A.companion_offset_db, 0)} dB, an upgrade +${fmt(A.upgrade_db, 0)} dB; ${fmt(A.grid_km, 1)} km grid. Local obstructions and exact antenna heights still need a site visit.`;
  }
