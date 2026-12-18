  // ------------------------------------------------------------------- planner
  let PMAP = null;
  function plannerView() {
    const P = D.planner;
    if (PMAP) { PMAP.remove(); PMAP = null; }
    if (!P?.ok) {
      $("#pl-body").innerHTML = `<div class="card"><p class="muted">${tr`Planner unavailable · ${esc(tr(P?.reason || "radio model unavailable"))}`}</p></div>`;
      return;
    }
    const A = P.assumptions, gr = P.grid;
    const C = planContext(P, LIVE_EDGES);
    const { adj, region, nodes, base } = C;
    const nR = region.size, cov = P.coverage, ppl = P.unit === "people";
    // the fine coverage map inside the border, as on the home page; the planner's coarse grid over the circle otherwise
    const ins = D.coverage?.inside, near = ins?.people_50 != null
      ? { share: ins.people_50, expected: ins.people_expected * ins.residents, total: ins.residents }
      : { share: cov.people_share_50, expected: cov.people_expected, total: cov.people_total };
    $("#pl-kpis").innerHTML = kpiHtml([
      ppl ? [tr("Residents within handheld reach"), pct(near.share), tr`live in a cell where a handheld at street level reaches the main mesh with P ≥ 50% · expected ${fmt(near.expected, 0)} of ${fmt(near.total, 0)}`]
        : [tr("Handheld coverage"), pct(cov.share_50), tr`of the region with P(link) ≥ 50% · expected ${fmt(cov.expected_km2, 0)} of ${fmt(cov.area_km2, 0)} km²`],
      [tr("Hanging on one repeater"), `${P.base.exposed} / ${nR}`, tr("live regional repeaters in the main mesh cut off if a single repeater fails")],
      [tr("Outside the main mesh"), `${nR - P.base.in_main}`, tr("live regional repeaters with no path to the largest component")],
      [tr("A single neighbour"), `${nR - P.base.two_neighbours}`, tr("live regional repeaters with fewer than 2 live links")],
    ]);
    const host = $("#planmap");
    host.innerHTML = "";
    if (!leaflet()) { host.innerHTML = tr('<p class="cap map-missing">The map library did not load.</p>'); return; }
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
    (P.evidence_edges || []).forEach(([u, v]) => { if (pos.has(u) && pos.has(v)) L.polyline([pos.get(u), pos.get(v)], { color: cssv("--ink-2"), weight: 1, opacity: 0.35, dashArray: "2 4", interactive: false }).addTo(map); });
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
    const linkList = (links) => links.length ? tr`<table class="data mini"><thead><tr><th>Predicted link</th><th class="num">P</th><th class="num">km</th></tr></thead><tbody>${links.slice(0, 10).map(([pk, p, d]) => `<tr><td>${esc(nameOf(pk))}</td><td class="num">${pct(p)}</td><td class="num">${fmt(d, 1)}</td></tr>`).join("")}</tbody></table>` : tr('<p class="muted">No link with a chance of at least 5%.</p>');
    const where = (nr) => (nr ? tr`${fmt(nr.km, 1)} km ${esc(nr.dir)} of ${esc(nr.name)}` : "");
    const siteDb = (v) => (v === null || v === undefined ? tr("more than +20 dB") : v <= -10 ? tr("−10 dB or less (window, street level)") : `${fmtS(v, 0)} dB`);
    function showSite(s, title) {
      sel.clearLayers();
      linkLines(s.lat, s.lon, s.links || []);
      L.circleMarker([s.lat, s.lon], { radius: 9, color: cssv("--s1"), weight: 2.5, fill: false, interactive: false }).addTo(sel);
      const height = elevation(P.terrain, s.lat, s.lon);
      const people = s.coverage_people === null || s.coverage_people === undefined ? "" : tr`<div><span>Residents gained (expected)</span>${fmt(s.coverage_people, 0)}</div>`
        + (s.people_50 > 0 ? tr`<div><span>Residents brought above 50%</span>${fmt(s.people_50, 0)}</div>` : "");
      const warn = s.p_connected < A.p_join ? `<p class="muted">${tr`Less likely than not to join the main mesh from an average site: aim for ${siteDb(s.offset_p50_db)}.`}</p>` : "";
      side.innerHTML = tr`<h3>${esc(title)}</h3><p class="muted">${where(s.near)} · <span class="mono">${fmt(s.lat, 5)}, ${fmt(s.lon, 5)}</span>${height === null ? "" : ` · ${fmt(height, 0)} m`}</p>
        <div class="kv">
          <div><span>P(joins the main mesh)</span>${pct(s.p_connected)}</div>
          ${people}<div><span>Handheld coverage gained</span>${fmt(s.coverage_km2, 1)} km²</div>
          <div><span>Resilience gain</span>${fmt(s.resilience, 1)}</div>
          <div><span>Repeaters taken off a single point of failure</span>${fmt(s.exposed_fixed, 1)}</div>
          <div><span>Repeaters joined to the main mesh</span>${fmt(s.joined_main, 1)}</div>
          <div><span>Repeaters given a second neighbour</span>${fmt(s.second_neighbour, 1)}</div>
          <div><span>Links expected</span>${tr`${fmt(s.expected_links, 1)} · ${s.n_links} likely`}</div>
          <div><span>Site quality to join with 90% probability</span>${siteDb(s.offset_p90_db)}</div>
        </div>${warn}${linkList(s.links || [])}`;
    }
    const whatIf = (lat, lon, off) => planSite(C, lat, lon, off);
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
      { key: "near", name: tr("Where"), open: true, html: (r) => `${where(r.near)}<div class="mono">${fmt(r.lat, 5)}, ${fmt(r.lon, 5)}</div>`, sortv: (r) => r.k },
      { key: "p_connected", name: tr("P(joins)"), num: true, html: (r) => pct(r.p_connected) },
      { key: "resilience", name: tr("Resilience"), num: true, html: (r) => `${fmt(r.resilience, 1)} <span class="muted">(${fmt(r.exposed_fixed, 1)} / ${fmt(r.joined_main, 1)} / ${fmt(r.second_neighbour, 1)})</span>`, title: tr("Expected 3 × repeaters off a single point of failure + 4 × joined to the main mesh + 1 × given a second neighbour") },
      { key: "coverage_people", name: tr("Coverage"), num: true, html: (r) => (r.coverage_people === null ? "" : tr`${fmt(r.coverage_people, 0)} residents · `) + fmt(r.coverage_km2, 1) + " km²", sortv: (r) => r.coverage_people ?? r.coverage_km2 },
      { key: "offset_p90_db", name: tr("Site for 90%"), num: true, html: (r) => siteDb(r.offset_p90_db), sortv: (r) => r.offset_p90_db ?? 99 },
      { key: "after", name: tr("Afterwards"), html: (r) => tr`${r.after.exposed} hanging on one repeater · ${r.after.in_main} in the main mesh · ${fmt(r.after.expected_coverage_km2, 0)} km² covered` + (r.after.expected_people === null || r.after.expected_people === undefined ? "" : tr` · ${fmt(r.after.expected_people, 0)} residents reached`), sortv: (r) => r.k },
    ], P.greedy.map((g, k) => ({ ...g, k, kk: String(k) })), { sort: "k", dir: 1, key: "kk", onClick: (k) => { drawObjective("greedy"); const s = P.greedy[+k]; showSite(s, tr`Step ${+k + 1} of the plan`); map.panTo([s.lat, s.lon]); } });
    table($("#pl-upg"), [
      { key: "name", name: tr("Repeater"), html: (r) => `<b>${esc(r.name)}</b>`, sortv: (r) => (r.name || "").toLowerCase() },
      { key: "tx", name: tr("Transmit effect now"), num: true, html: (r) => fmtS(r.tx, 1) + " dB" },
      { key: "score", name: tr("Score"), num: true, html: (r) => fmt(r.score, 2) },
      { key: "resilience", name: tr("Resilience"), num: true, html: (r) => `${fmt(r.resilience, 1)} <span class="muted">(${fmt(r.exposed_fixed, 1)} / ${fmt(r.joined_main, 1)} / ${fmt(r.second_neighbour, 1)})</span>` },
      { key: "coverage_people", name: tr("Coverage"), num: true, html: (r) => (r.coverage_people === null || r.coverage_people === undefined ? "" : tr`${fmt(r.coverage_people, 0)} residents · `) + fmt(r.coverage_km2, 1) + " km²", sortv: (r) => r.coverage_people ?? r.coverage_km2 },
      { key: "new_links", name: tr("New links"), html: (r) => (r.new_links.length ? r.new_links.slice(0, 4).map(([pk, p]) => `${nm(pk)} <span class="muted">${pct(p)}</span>`).join(", ") + (r.new_links.length > 4 ? ` +${r.new_links.length - 4}` : "") : tr('<span class="muted">none</span>')), sortv: (r) => r.new_links.length },
    ], P.upgrades, { sort: "score", onClick: openNode });
    $("#pl-terrain").textContent = P.terrain ? tr("Terrain-adjusted predictions within the elevation grid.") : "";
    $("#pl-assume").textContent = tr`Assumptions: a site is proposed when it joins the main mesh with P ≥ ${pct(A.p_join)}; a new repeater is ${fmtS(A.new_node_offset_db, 0)} dB vs an average node, ± ${fmt(P.sigma_db, 0)} dB for its unknown site; a handheld ${fmtS(A.companion_offset_db, 0)} dB, counted where its link has P ≥ ${pct(A.coverage_floor)}; an upgrade +${fmt(A.upgrade_db, 0)} dB; ${fmt(A.grid_km, 1)} km grid. Local obstructions and exact antenna heights still need a site visit.`
      + (P.population ? " " + tr`Residents: ${P.population.dataset} (${P.population.license}).` : "");
  }
