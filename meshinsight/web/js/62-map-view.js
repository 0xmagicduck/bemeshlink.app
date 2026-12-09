  // ------------------------------------------------------------------ map view
  let LMAP = null;
  function mapView() {
    const host = $("#mapview");
    if (LMAP) { LMAP.remove(); LMAP = null; }
    host.innerHTML = "";
    if (!window.L) { host.innerHTML = tr('<p class="cap map-missing">The map library did not load.</p>'); return; }
    const located = D.nodes.filter((n) => n.lat !== null && n.lon !== null && Math.abs(n.lat) > 0.01);
    const pos = new Map(located.map((n) => [n.pk, [n.lat, n.lon]]));
    const map = newMap(host, { zoomSnap: 0.25 });
    LMAP = map;
    // tiles are muted by a CSS filter, inverted in dark mode. OpenStreetMap's tile servers require a
    // Referer: they work once the page is served over http(s), not from a file on disk.
    addTiles(map, host);
    const reg = D.meta.region;
    L.circle([reg.lat, reg.lon], { radius: reg.radius_km * 1000, color: cssv("--s1"), weight: 1.2, dashArray: "4 4", fillColor: cssv("--s1"), fillOpacity: 0.05, interactive: false }).addTo(map);
    // links: thin, weighted by packets, drawn on a canvas; bridges on top in the accent colour.
    // Simple mode starts with the coverage and without links or observers; Expert the other way
    // round. The layer switch changes that and the choice is kept in the URL (cov, links, obs, relief).
    const simple = mode === "simple";
    const linkLayer = L.layerGroup(), obsLayer = L.layerGroup();
    const declaredLayer = L.layerGroup(), measuredLayer = L.layerGroup(), estimatedLayer = L.layerGroup();
    for (const c of D.evidence_layers?.measured?.cells?.rows || []) {
      L.circleMarker([c[0], c[1]], { radius: 6, color: cssv("--s1"), fillOpacity: 0.6 }).addTo(measuredLayer)
        .bindTooltip(`${tr("Measured field probes")}: ${c[3]} / ${c[2]}`);
    }
    const covLayer = D.coverage?.ok ? coverageLayer(D.coverage.grid) : null;
    const reliefLayer = D.planner?.terrain ? terrainLayer(D.planner.terrain) : null;
    const LAYERS = [[declaredLayer, "declared", true, tr("Declared repeater positions")],
      [measuredLayer, "measured", false, tr("Measured field probes")],
      [estimatedLayer, "estimated", false, tr("Predicted repeater positions")], [covLayer, "cov", simple, tr("Predicted coverage")], [linkLayer, "links", !simple, tr("Links between repeaters")],
      [obsLayer, "obs", !simple, tr("Observers")], [reliefLayer, "relief", false, tr("Elevation data")]].filter(([layer]) => layer);
    const shown = (key, def) => (route.params[key] ? route.params[key] === "1" : def);
    // links and repeaters share one canvas (a second canvas on top would swallow the links'
    // pointer events); repeaters are added last so they are drawn over the links.
    const canvas = L.canvas({ padding: 0.5, tolerance: 2 });
    const C = { ink2: cssv("--ink-2"), s1: cssv("--s1"), s2: cssv("--s2") }, palette = mapPalette();
    const lineStyle = (bridge) => ({ color: bridge ? C.s2 : C.ink2, opacity: bridge ? 0.95 : 0.4 });
    const linesOf = new Map();       // node -> its links, highlighted while the node is hovered
    const maxW = Math.max(...D.edges.map((e) => e.w), 1);
    const edges = [...D.edges].sort((x, y) => (x.bridge === y.bridge ? 0 : x.bridge ? 1 : -1));
    const fit = [];
    const edgeTip = (e) => `<b>${esc(nameOf(e.a))} ↔ ${esc(nameOf(e.b))}</b>${row(tr("Packets over link"), fmt(e.w, 0))}${row(tr("Distance"), fmt(e.d, 1) + " km")}${row(tr("Measured SNR →"), e.snr_ab === null ? "—" : fmt(e.snr_ab, 1) + " dB")}${row(tr("Measured SNR ←"), e.snr_ba === null ? "—" : fmt(e.snr_ba, 1) + " dB")}${row(tr("Model, weakest way"), weakest(e) === null ? "—" : fmt(weakest(e), 1) + " dB")}${e.bridge ? row(tr("Bridge"), tr("only link holding a part of the mesh")) : ""}${row(tr("Last used"), ago(e.last_h))}`;
    for (const e of edges) {
      const a = pos.get(e.a), b = pos.get(e.b);
      if (!a || !b) continue;
      const line = L.polyline([a, b], { renderer: canvas, ...lineStyle(e.bridge), weight: 0.8 + 3 * Math.log1p(e.w) / Math.log1p(maxW) }).addTo(linkLayer);
      for (const pk of [e.a, e.b]) { if (!linesOf.has(pk)) linesOf.set(pk, []); linesOf.get(pk).push([line, e.bridge]); }
      line.bindTooltip(() => edgeTip(e), { sticky: true, className: "mi-tip" });   // built when shown, not 4 000 up front
      line.on("mouseover", () => line.setStyle({ opacity: 1, color: e.bridge ? C.s2 : C.s1 }));
      line.on("mouseout", () => line.setStyle(lineStyle(e.bridge)));
      fit.push(a, b);
    }
    // nodes: regional ones by status shape, the rest as small rings
    const dots = [];
    const nodeTip = (n) => `<b>${esc(n.name)}</b>${row(tr("Status"), esc(st(n.status).label))}${row(tr("P(alive)"), fmt(n.p_alive, 2))}${row(tr("Last evidence"), ago(n.gap_h))}${row(tr("Relays 24 h"), compact(n.relays_24h))}${row(tr("Links"), n.degree)}${n.articulation ? row(tr("Cut vertex"), n.cuts_off.length + tr(" node(s) depend on it")) : ""}`;
    const colours = new Map();
    const colourOf = (key) => { if (!colours.has(key)) colours.set(key, cssv(key)); return colours.get(key); };
    for (const n of [...located].sort((x, y) => Number(x.region) - Number(y.region))) {
      const big = n.region;
      const dot = nodeDot(pos.get(n.pk), n, { renderer: canvas, palette, shape: big ? st(n.status).shape : "small",
        color: big ? colourOf(st(n.status).color) : C.ink2, ring: !!(n.articulation && big), size: big && simple ? 20 : 16 }).addTo(n.source === "predicted" ? estimatedLayer : declaredLayer);
      dots.push(dot);
      dot.bindTooltip(() => nodeTip(n), { className: "mi-tip", direction: "top", offset: [0, -8] });
      dot.on("mouseover", () => {
        if (!map.hasLayer(linkLayer)) return;
        (linesOf.get(n.pk) || []).forEach(([line]) => { line.setStyle({ color: C.s1, opacity: 1 }); line.bringToFront(); });
        dot.bringToFront();
      });
      dot.on("mouseout", () => (linesOf.get(n.pk) || []).forEach(([line, bridge]) => line.setStyle(lineStyle(bridge))));
      if (big) fit.push(pos.get(n.pk));
    }
    // links switched back on are appended to the canvas: put the repeaters back on top
    map.on("overlayadd", (ev) => { if (ev.layer === linkLayer) dots.forEach((dot) => dot.bringToFront()); });
    for (const o of D.observers) {
      if (o.lat === null || o.lon === null || NODES.has(o.id)) continue;
      const icon = L.divIcon({ className: "mi-node", html: `<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><rect x="1.5" y="1.5" width="9" height="9" fill="${cssv("--surface")}" stroke="${cssv("--s3")}" stroke-width="2"/></svg>`, iconSize: [12, 12], iconAnchor: [6, 6] });
      L.marker([o.lat, o.lon], { icon, keyboard: false }).addTo(obsLayer)
        .bindTooltip(`<b>${esc(o.name)}</b>${row(tr("Observer"), esc(o.iata || ""))}${row(tr("Observations"), compact(o.observations))}`, { className: "mi-tip", direction: "top", offset: [0, -6] });
    }
    for (const [layer, key, def] of LAYERS) if (shown(key, def)) layer.addTo(map);
    if (map.hasLayer(linkLayer)) dots.forEach((dot) => dot.bringToFront());
    if (covLayer) covLayer.bringToBack();
    L.control.layers(null, Object.fromEntries(LAYERS.map(([layer, , , label]) => [label, layer])), { collapsed: !!matchMedia("(max-width: 680px)").matches, position: "topright" }).addTo(map);
    map.on("overlayadd overlayremove", (ev) => {
      const entry = LAYERS.find(([layer]) => layer === ev.layer);
      if (!entry) return;
      const on = ev.type === "overlayadd";
      setParams({ [entry[1]]: on === entry[2] ? "" : on ? "1" : "0" });
      if (covLayer && on) covLayer.bringToBack();
      if (ev.layer === covLayer) $("#cov-legend").hidden = !on;
    });
    $("#cov-legend").hidden = !covLayer || !map.hasLayer(covLayer);
    // a click on the map (not on a repeater) checks that place: "Can I connect here?"
    map.on("click", (ev) => reachCheck(ev.latlng.lat, ev.latlng.lng));
    // initial view: the region and every link that touches it
    const home = fit.length ? L.latLngBounds(fit) : L.latLng(reg.lat, reg.lon).toBounds(reg.radius_km * 2600);
    const goHome = () => map.fitBounds(home, { padding: [24, 24], maxZoom: 13 });
    const goRegion = () => map.fitBounds(L.latLng(reg.lat, reg.lon).toBounds(reg.radius_km * 2300), { padding: [10, 10] });
    fitWhenVisible(map, goRegion);   // the dashboard is about the region: start there, "Whole graph" shows where its links go
    homeControl(map, goRegion);
    reachPanel();
    if (route.params.reach === "1") requestAnimationFrame(() => { $("#reach-card").scrollIntoView({ block: "start" }); $("#reach-locate").focus({ preventScroll: true }); });
    $("#map-reset").onclick = goHome;
    $("#map-region").onclick = goRegion;
    // resilience list
    const imp = Object.entries(D.resilience.impact).sort((a, b) => b[1].length - a[1].length);
    $("#cuts").innerHTML = imp.length ? imp.map(([a, cut]) => {
      const names = cut.slice(0, 10).map(nameOf).join(", ") + (cut.length > 10 ? "…" : "");
      const detail = tr`If it fails, ${cut.length} nodes are cut off: ${names}`;
      return `<li><span class="ic warning" aria-hidden="true">!</span><div><b><button type="button" class="nlink tag" data-pk="${esc(a)}">${esc(nameOf(a))}</button></b><span>${esc(detail)}</span></div></li>`;
    }).join("") : tr("<li>No single point of failure among live regional repeaters.</li>");
    $("#cuts").onclick = (ev) => {
      const button = ev.target.closest("button[data-pk]");
      if (button) openNode(button.dataset.pk);
    };
  }
