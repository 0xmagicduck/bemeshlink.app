  // ---------------------------------------------------------- can I connect here?
  // reachAt (30-models.js) runs on the report's own radio model and terrain: the position stays in
  // this browser. It is neither sent anywhere nor written into the address.
  let REACH, reachLast = null, reachLayer = null;
  const DEVICE_LABEL = { street: tr("In the street"), window: tr("At a window"), roof: tr("On the roof") };
  const TOWARDS = {
    N: tr("to the north"), NE: tr("to the north-east"), E: tr("to the east"), SE: tr("to the south-east"),
    S: tr("to the south"), SW: tr("to the south-west"), W: tr("to the west"), NW: tr("to the north-west"),
  };
  const ADVICE_TEXT = {
    street_good: tr("A handheld radio should work here, even in the street."),
    street_likely: tr("A handheld radio should usually work here. Indoors or behind tall buildings, move to a window."),
    window: tr("In the street it is uncertain. At a window or on a balcony facing the repeaters below, it should work."),
    roof: tr("A handheld is unlikely to connect here. An antenna on the roof or at a high window should reach the mesh."),
    repeater: tr("Even with a roof antenna the mesh is out of reach here. A repeater nearby would help: the Planner shows the best sites."),
  };
  const verdict = (p) => (p >= 0.8 ? tr("Very likely") : p >= 0.5 ? tr("Likely") : p >= 0.2 ? tr("Possible, not reliable") : tr("Unlikely"));
  function reachModel() {
    if (REACH === undefined) REACH = reachContext(D.planner, D.coverage);
    return REACH;
  }
  function reachMessage(text) {
    $("#reach-result").innerHTML = `<p class="muted">${esc(text)}</p>`;
  }
  // the panel's state once the map view is drawn: off when the snapshot has no radio model
  function reachPanel() {
    const ok = !!reachModel();
    $("#reach-locate").disabled = !ok;
    $("#reach-device").disabled = !ok;
    if (!ok) reachMessage(tr("The radio model is not available in this snapshot, so this check is off."));
    else if (reachLast) reachCheck(...reachLast.point);
  }
  function reachCheck(lat, lon) {
    const R = reachModel();
    if (!R) return;
    const device = $("#reach-device").value;
    const r = reachAt(R, lat, lon, device);
    reachLast = { point: [lat, lon], r };
    const outside = r.km > D.meta.region.radius_km + 3;
    const tiles = Object.keys(R.devices).map((k) => `<button type="button" class="reach-dev" data-device="${esc(k)}" aria-pressed="${k === device}"><span>${esc(DEVICE_LABEL[k] || k)}</span><b>${pct(r.byDevice[k])}</b></button>`).join("");
    const best = r.best.length ? `<h3>${esc(tr("Repeaters most likely to answer"))}</h3><ol class="reach-best">${r.best.map((b) =>
      `<li><button type="button" class="nlink" data-pk="${esc(b.pk)}">${esc(nameOf(b.pk))}</button><span class="muted">${esc(tr`${fmt(b.km, 1)} km ${TOWARDS[b.dir]}`)} · ${pct(b.p)}</span></li>`).join("")}</ol>` : "";
    $("#reach-result").innerHTML = `
      <div class="reach-verdict"><span class="reach-pct">${pct(r.p)}</span><div><b>${esc(verdict(r.p))}</b><span class="muted">${esc(DEVICE_LABEL[device] || device)} · ${esc(tr`${fmt(r.km, 1)} km from the centre`)}</span></div></div>
      <div class="meter" aria-hidden="true"><i style="width:${Math.round(100 * r.p)}%"></i></div>
      <p>${esc(ADVICE_TEXT[r.advice])}${r.advice === "repeater" ? ` <a href="#planner">${esc(tr("Open the Planner"))}</a>` : ""}</p>
      ${r.clutter ? `<p class="muted">${esc(tr`Around this point, buildings and trees cover ${pct(r.clutter.cover)} of the ground, ${fmt(r.clutter.height, 0)} m tall on average: ${fmtS(r.offsetDb[device], 0)} dB for this device against a rooftop node (${fmtS(R.devices[device].db, 0)} dB in a typical place).`)}</p>` : ""}
      ${outside ? `<p class="note">${esc(tr("This point is outside the analysed region, where repeaters are less well known: the estimate is rough."))}</p>` : ""}
      <div class="reach-devices" role="group" aria-label="${esc(tr("Chance by device"))}">${tiles}</div>
      ${best}`;
    drawReach();
  }
  // a pin at the point and dashed lines to the repeaters most likely to answer
  function drawReach() {
    if (!LMAP || !reachLast) return;
    if (!reachLayer || !LMAP.hasLayer(reachLayer)) reachLayer = L.layerGroup().addTo(LMAP);
    reachLayer.clearLayers();
    const R = reachModel(), [lat, lon] = reachLast.point;
    const where = new Map(R.nodes.map((n) => [n.pk, [n.lat, n.lon]]));
    for (const b of reachLast.r.best) {
      if (where.has(b.pk)) L.polyline([[lat, lon], where.get(b.pk)], { color: cssv("--s1"), weight: 1.5 + 3 * b.p, opacity: 0.9, dashArray: "6 5", interactive: false }).addTo(reachLayer);
    }
    L.circleMarker([lat, lon], { radius: 9, color: cssv("--surface"), weight: 3, fillColor: cssv("--s1"), fillOpacity: 1, interactive: false }).addTo(reachLayer)
      .bindTooltip(`<b>${pct(reachLast.r.p)}</b> · ${esc(verdict(reachLast.r.p))}`, { permanent: true, direction: "top", offset: [0, -10], className: "mi-tip reach-tip" });
  }
  $("#reach-device").addEventListener("change", () => { if (reachLast) reachCheck(...reachLast.point); });
  $("#reach-result").addEventListener("click", (ev) => {
    const tile = ev.target.closest("[data-device]");
    if (tile && reachLast) {
      $("#reach-device").value = tile.dataset.device;
      reachCheck(...reachLast.point);
      return;
    }
    const node = ev.target.closest("[data-pk]");
    if (node) openNode(node.dataset.pk);
  });
  $("#reach-locate").addEventListener("click", () => {
    if (!navigator.geolocation) { reachMessage(tr("This browser cannot give your position. Tap the map instead.")); return; }
    reachMessage(tr("Looking for your position…"));
    navigator.geolocation.getCurrentPosition((pos) => {
      const { latitude: lat, longitude: lon } = pos.coords;
      if (LMAP) LMAP.setView([lat, lon], Math.max(LMAP.getZoom(), 13));
      reachCheck(lat, lon);
    }, () => reachMessage(tr("Your position is not available (permission refused or no signal). Tap the map instead.")),
    { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
  });
