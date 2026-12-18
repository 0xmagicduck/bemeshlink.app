  // ------------------------------------------------------------- free prefixes
  // prefixSuggest (30-models.js) runs on report.prefixes in this browser: the site picked on the
  // map is neither sent anywhere nor written into the address.
  const PREFIX_TIER = {
    free: tr("Free"), low: tr("Low risk"), medium: tr("Medium risk"), high: tr("Taken nearby"), reserved: tr("Reserved by MeshCore"),
  };
  let XMAP = null, prefixSite = null, prefixPicked = null, prefixLayer = null;
  const prefixData = () => (D.prefixes && D.prefixes.ok ? D.prefixes : null);
  // the holder's name: carried for relays near the region, else from the report's nodes, else its key
  const holderName = (h) => h.name || D.nodes.find((n) => n.pk.startsWith(h.pk8))?.name || h.pk8;
  function holderLine(h) {
    const where = h.km === null ? tr("position unknown") : tr`${fmt(h.km, 1)} km away`;
    const name = holderName(h);
    return `<li><b${name === h.pk8 ? ' class="mono"' : ""}>${esc(name)}</b>${name === h.pk8 ? "" : ` <span class="mono muted">${esc(h.pk8)}</span>`} <span class="muted">· ${esc(where)} · ${esc(tr`active ${pct(h.a)}`)}</span></li>`;
  }
  function prefixCellTitle(e) {
    const who = e.holders[0];
    if (e.tier === "reserved") return `${e.prefix.toUpperCase()}: ${PREFIX_TIER.reserved}`;
    if (!who) return `${e.prefix.toUpperCase()}: ${tr("nobody holds it within 80 km")}`;
    return `${e.prefix.toUpperCase()}: ${PREFIX_TIER[e.tier]} · ${holderName(who)}${who.km === null ? "" : ` (${fmt(who.km, 1)} km)`}${e.holders.length > 1 ? ` +${e.holders.length - 1}` : ""}`;
  }
  // 16 x 16 first bytes, coloured by tier; a click shows who holds it
  function prefixGrid(host, detail, s) {
    host.innerHTML = `<div class="px-grid" role="group" aria-label="${esc(tr("All first bytes at this site"))}">${s.all.map((e) =>
      `<button type="button" class="px-cell px-${e.tier}" data-prefix="${e.prefix}" title="${esc(prefixCellTitle(e))}" aria-pressed="${e.prefix === prefixPicked}">${e.prefix.toUpperCase()}</button>`).join("")}</div>
      <div class="legend px-legend">${["free", "low", "medium", "high", "reserved"].map((t) => `<span><i class="px-${t}"></i>${esc(PREFIX_TIER[t])}</span>`).join("")}</div>`;
    host.onclick = (ev) => {
      const b = ev.target.closest("[data-prefix]");
      if (!b) return;
      prefixPicked = b.dataset.prefix;
      host.querySelectorAll("[data-prefix]").forEach((x) => x.setAttribute("aria-pressed", x === b));
      prefixDetail(detail, s.all.find((e) => e.prefix === prefixPicked));
    };
    if (prefixPicked) prefixDetail(detail, s.all.find((e) => e.prefix === prefixPicked));
    else detail.innerHTML = "";
  }
  function prefixDetail(host, e) {
    if (!host || !e) return;
    const list = e.holders.slice(0, 5).map(holderLine).join("");
    host.innerHTML = `<p><b class="mono">${esc(e.prefix.toUpperCase())}</b> · ${esc(PREFIX_TIER[e.tier])}${e.tier === "reserved" ? "" : ` · ${esc(tr`risk ${pct(e.risk, e.risk > 0 && e.risk < 0.01 ? 1 : 0)}`)}`}</p>
      ${list ? `<ul class="plain-list">${list}</ul>` : `<p class="muted">${esc(e.tier === "reserved" ? tr("MeshCore keeps prefixes starting with 00 and FF for itself.") : tr("No relay within 80 km uses this first byte."))}</p>`}`;
    drawHolders(e);
  }
  function drawHolders(e) {
    if (!XMAP) return;
    if (!prefixLayer) prefixLayer = L.layerGroup().addTo(XMAP);
    prefixLayer.clearLayers();
    for (const h of e ? e.holders : []) {
      const o = prefixData().occupants.find((x) => x[0] === h.pk8);
      if (!o || o[1] === null) continue;
      L.circleMarker([o[1], o[2]], { radius: 6, color: cssv("--surface"), weight: 2, fillColor: cssv("--critical"), fillOpacity: 0.9 })
        .bindTooltip(`<b>${esc(holderName(h))}</b><br>${esc(e.prefix.toUpperCase())} · ${h.km === null ? "" : fmt(h.km, 1) + " km"}`, { className: "mi-tip" }).addTo(prefixLayer);
    }
  }
  function prefixShow(lat, lon) {
    const X = prefixData();
    if (!X) return;
    prefixSite = [lat, lon];
    const host = $("#px-result");
    const km = haversineKm(X.center[0], X.center[1], lat, lon);
    if (XMAP) {
      if (!prefixLayer) prefixLayer = L.layerGroup().addTo(XMAP);
      XMAP.eachLayer((l) => { if (l.options && l.options.pxSite) XMAP.removeLayer(l); });
      L.circleMarker([lat, lon], { pxSite: true, radius: 8, color: cssv("--surface"), weight: 3, fillColor: cssv("--s1"), fillOpacity: 1, interactive: false }).addTo(XMAP);
    }
    if (km > X.max_site_km) {
      host.innerHTML = `<p class="note">${esc(tr`This site is ${fmt(km, 0)} km from the centre of the region. Prefixes are only checked up to ${fmt(X.max_site_km, 0)} km, where the repeaters around are known.`)}</p>`;
      $("#px-grid").innerHTML = "";
      $("#px-detail").innerHTML = "";
      drawHolders(null);
      return;
    }
    const s = prefixSuggest(X, lat, lon, 8);
    const chips = s.twoByte.slice(0, 4).map((p) => `<li><button type="button" class="px-chip" data-copy="${p.prefix}" title="${esc(tr("Copy"))}">
      <b class="mono">${esc(p.prefix.toUpperCase())}</b><span class="muted">${esc(p.firstTier === "free" ? tr`first byte ${p.first.toUpperCase()}: nobody within 60 km` : tr`first byte ${p.first.toUpperCase()}: ${PREFIX_TIER[p.firstTier].toLowerCase()}`)}</span></button></li>`).join("");
    host.innerHTML = `<h3>${esc(tr("Suggested prefixes for this site"))}</h3>
      <ul class="px-chips">${chips}</ul>
      <p class="cap">${esc(tr`Here, ${s.counts.free} of the 254 usable first bytes are free and ${s.counts.low} more carry a low risk. Each suggestion is 2 bytes: its first byte is also free, for the repeaters and apps still on 1-byte paths.`)}</p>
      <form class="px-check" id="px-check" autocomplete="off"><label for="px-own">${esc(tr("Check a key you already have"))}</label>
        <span><input id="px-own" class="mono" inputmode="text" maxlength="64" spellcheck="false" placeholder="a1b2…" pattern="[0-9A-Fa-f]{2,64}"><button type="submit" class="btn">${esc(tr("Check"))}</button></span></form>
      <div id="px-own-result"></div>`;
    prefixGrid($("#px-grid"), $("#px-detail"), s);
    $("#px-check").onsubmit = (ev) => {
      ev.preventDefault();
      const v = $("#px-own").value.trim().toLowerCase();
      const out = $("#px-own-result");
      if (!/^[0-9a-f]{2,64}$/.test(v)) { out.innerHTML = `<p class="muted">${esc(tr("Type at least the first two hexadecimal characters of the public key."))}</p>`; return; }
      const e = s.all.find((x) => x.prefix === v.slice(0, 2));
      const two = v.length >= 4 ? prefixRisks(X, lat, lon, 2).get(v.slice(0, 4)) : null;
      out.innerHTML = `<div class="px-own-out">${(() => { const d = document.createElement("div"); prefixDetail(d, e); return d.innerHTML; })()}
        ${v.length >= 4 ? `<p class="muted">${esc(two ? tr`With 2-byte paths, ${two.holders.length} other known relay(s) share ${v.slice(0, 4).toUpperCase()}.` : tr`With 2-byte paths, no other known relay shares ${v.slice(0, 4).toUpperCase()}.`)}</p>` : ""}</div>`;
    };
  }
  function prefixPanel() {
    const X = prefixData();
    const card = $("#join-prefix");
    if (!card) return;
    if (!X) { card.hidden = true; return; }
    card.hidden = false;
    if (!XMAP) {
      leaflet();
      XMAP = newMap($("#px-map"));
      addTiles(XMAP, $("#px-map"));
      const R = D.meta.region;
      const fit = () => XMAP.setView([R.lat, R.lon], 10);
      fitWhenVisible(XMAP, fit);
      homeControl(XMAP, fit);
      XMAP.on("click", (ev) => prefixShow(ev.latlng.lat, ev.latlng.lng));
      $("#px-locate").onclick = () => {
        if (!navigator.geolocation) { $("#px-result").innerHTML = `<p class="muted">${esc(tr("This browser cannot give your position. Tap the map instead."))}</p>`; return; }
        navigator.geolocation.getCurrentPosition((pos) => {
          const { latitude: lat, longitude: lon } = pos.coords;
          XMAP.setView([lat, lon], Math.max(XMAP.getZoom(), 12));
          prefixShow(lat, lon);
        }, () => { $("#px-result").innerHTML = `<p class="muted">${esc(tr("Your position is not available (permission refused or no signal). Tap the map instead."))}</p>`; },
        { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
      };
      $("#px-result").addEventListener("click", async (ev) => {
        const b = ev.target.closest("[data-copy]");
        if (!b) return;
        try { await navigator.clipboard.writeText(b.dataset.copy.toUpperCase()); b.classList.add("copied"); b.querySelector("span").textContent = tr("Copied"); } catch { /* the prefix stays on screen */ }
      });
    }
    const [lat, lon] = prefixSite || [D.meta.region.lat, D.meta.region.lon];
    prefixShow(lat, lon);
  }
  // Expert, Quality: first bytes around the centre of the region
  function prefixOverview() {
    const X = prefixData(), host = $("#q-prefix");
    if (!host) return;
    if (!X) { host.closest(".card").hidden = true; return; }
    const s = prefixSuggest(X, X.center[0], X.center[1], 8);
    $("#q-prefix-cap").textContent = tr`At the centre of the region: ${s.counts.free} first bytes free, ${s.counts.low} low risk, ${s.counts.medium} medium, ${s.counts.high} taken nearby. Risk weighs each holder by its activity and the chance it is in reach (two hops included).`;
    prefixGrid(host, $("#q-prefix-detail"), s);
  }
