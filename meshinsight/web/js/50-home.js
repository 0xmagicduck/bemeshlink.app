  // ---------------------------------------------------------------- simple home
  // One sentence, a traffic light, three numbers, what needs attention and a small map.
  const LEVEL = {
    ok: { label: tr("Working well"), color: "--good" },
    warn: { label: tr("Some problems"), color: "--warning" },
    bad: { label: tr("Badly disrupted"), color: "--critical" },
  };
  let HMAP = null;
  function home() {
    const S = D.summary;
    if (!S) { $("#home-status").innerHTML = emptyNote(tr("No summary in this report.")); return; }
    const lv = LEVEL[S.level] || LEVEL.warn;
    $("#home-status").innerHTML = `<div class="light light-${S.level}" role="img" aria-label="${esc(lv.label)}"><i></i><i></i><i></i></div>
      <div><p class="home-level" style="--c:var(${lv.color})">${esc(lv.label)}</p><p class="home-sentence">${esc(french ? S.sentence_fr : S.sentence)}</p></div>`;
    const big = (label, value, note) => `<div class="card kpi big"><div class="k">${label}</div><div class="v">${esc(value)}</div><div class="n">${esc(note)}</div></div>`;
    $("#home-kpis").innerHTML = [
      big(`${term("repeater", tr("Repeaters"))} ${esc(tr("in service"))}`, `${S.repeaters_up} / ${S.repeaters_in_service}`,
        S.repeaters_down ? tr`${S.repeaters_down} probably down · ${S.repeaters_uncertain} quieter than usual` : S.repeaters_uncertain ? tr`${S.repeaters_uncertain} quieter than usual` : tr("All the others work normally")),
      big(term("coverage", tr("Coverage")), S.coverage_share === null || S.coverage_share === undefined ? "—" : pct(S.coverage_share),
        tr("of the region for a handheld radio at street level")),
      big(esc(tr("Relays in the last hour")), compact(S.relays_1h), tr("messages passed on by the region’s repeaters")),
    ].join("");
    const sevIcon = { critical: "!", warning: "!" };
    $("#home-problems").innerHTML = S.problems.length ? S.problems.map((p) => `<li><span class="ic ${p.severity}" aria-hidden="true">${sevIcon[p.severity] || "i"}</span><div><b>${esc(french ? p.simple_title_fr : p.simple_title)}</b><span>${esc(french ? p.action_fr : p.action)}</span>${p.nodes.length ? `<div class="finding-links">${p.nodes.slice(0, 6).map((pk) => `<button type="button" class="nlink tag" data-pk="${esc(pk)}">${esc(nameOf(pk))}</button>`).join(" ")}</div>` : ""}</div></li>`).join("")
      : `<li><span class="ic good" aria-hidden="true">✓</span><div><b>${esc(tr("Nothing needs attention"))}</b><span>${esc(tr("No problem that concerns everyone right now."))}</span></div></li>`;
    $("#home-problems").onclick = (ev) => { const b = ev.target.closest("button[data-pk]"); if (b) openNode(b.dataset.pk); };
    homeMap();
  }
  function homeMap() {
    const host = $("#home-map");
    if (HMAP) { HMAP.remove(); HMAP = null; }
    host.innerHTML = "";
    if (!window.L) { host.innerHTML = tr('<p class="cap map-missing">The map library did not load.</p>'); return; }
    const map = newMap(host, { hint: false, zoomControl: false, dragging: false, touchZoom: false, doubleClickZoom: false, boxZoom: false, keyboard: false });
    HMAP = map;
    addTiles(map, host);
    const reg = D.meta.region;
    if (D.coverage?.ok) coverageLayer(D.coverage.grid).addTo(map);
    for (const n of D.nodes) {
      if (!n.region || n.status === "retired" || n.lat === null || n.lon === null || Math.abs(n.lat) < 0.01) continue;
      L.circleMarker([n.lat, n.lon], { radius: n.status === "up" ? 4 : 6, color: cssv("--surface"), weight: 1, fillColor: cssv(st(n.status).color), fillOpacity: 0.95, interactive: false }).addTo(map);
    }
    fitWhenVisible(map, () => map.fitBounds(L.latLng(reg.lat, reg.lon).toBounds(reg.radius_km * 2000)));
    host.setAttribute("role", "link");
    host.setAttribute("aria-label", tr("Open the map"));
    host.tabIndex = 0;
    host.onclick = () => navigate("map");
    host.onkeydown = (ev) => { if (ev.key === "Enter") navigate("map"); };
  }
