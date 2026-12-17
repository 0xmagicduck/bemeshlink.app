  // ---------------------------------------------------------------- simple home
  const LEVEL = {
    ok: { label: tr("Working well"), color: "--good" },
    warn: { label: tr("Some problems"), color: "--warning" },
    bad: { label: tr("Badly disrupted"), color: "--critical" },
  };
  let HMAP = null;
  function home() {
    const S = D.summary;
    $("#home-findings").hidden = !S;
    if (!S) {
      $("#home-status").innerHTML = emptyNote(tr("No summary in this report."));
      homeMap();
      homeView();
      return;
    }
    const level = LEVEL[S.level] || LEVEL.warn;
    $("#home-status").innerHTML = `<span class="health-state" style="--health:var(${level.color})"><i class="beacon" aria-hidden="true"></i>${esc(level.label)}</span>
      <p class="home-sentence">${esc(french ? S.sentence_fr : S.sentence)}</p>${homeAreas(S.areas)}
      <a class="btn primary check-coverage" href="#map?reach=1"><svg class="ui-icon" aria-hidden="true"><use href="#i-planner"/></svg>${esc(tr("Check my coverage"))}</a>`;
    // Ratios use a fixed full circle. Traffic uses one bar per report hour.
    function chart(icon) {
      if (icon === "traffic") {
        const series = D.traffic?.series?.region_relays || [];
        if (!series.length) return "";
        const peak = Math.max(1, ...series);
        return `<span class="hour-bars" role="img" aria-label="${esc(tr("Hourly relays"))}" title="${esc(tr("Hourly relays"))}">${series.map(v => `<i style="height:${100 * v / peak}%"></i>`).join("")}</span>`;
      }
      const ratio = icon === "repeaters" ? S.repeaters_up / S.repeaters_in_service : S.coverage_people ?? S.coverage_share;
      if (!Number.isFinite(ratio)) return "";
      return `<span class="metric-ring" aria-hidden="true" style="--ratio:${ratio}"><svg class="ui-icon"><use href="#i-${icon}"/></svg></span>`;
    }
    const big = (icon, label, value, note) => `<div class="kpi home-kpi" data-metric="${icon}">
      <div class="v">${value}${chart(icon)}</div><div class="k">${label}</div><div class="n">${esc(note)}</div></div>`;
    $("#home-kpis").innerHTML = [
      big("repeaters", `${term("repeater", tr("Repeaters"))} ${esc(tr("in service"))}`,
        `${fmt(S.repeaters_up, 0)} <span class="metric-total">/ ${fmt(S.repeaters_in_service, 0)}</span>`,
        S.repeaters_down ? tr`${S.repeaters_down} probably down · ${S.repeaters_uncertain} quieter than usual` : S.repeaters_uncertain ? tr`${S.repeaters_uncertain} quieter than usual` : tr("All the others work normally")),
      // residents first where the population grid covers the area: people, not fields, carry radios
      S.coverage_people != null
        ? big("coverage", term("coverage", tr("Residents covered")), pct(S.coverage_people), tr`Live where a handheld in the street reaches the mesh · ${pct(S.coverage_share)} of the area`)
        : big("coverage", term("coverage", tr("Estimated coverage")), pct(S.coverage_share), S.coverage_scope === "inside" ? tr("Share of the area where a handheld in the street reaches the mesh") : tr("For a handheld radio at street level")),
      big("traffic", esc(tr("Relays in the last hour")), compact(S.relays_1h), tr("By the repeaters of the mesh")),
    ].join("");
    $("#home-problems").innerHTML = S.problems.length ? S.problems.map((p, index) => `<li class="home-finding ${p.severity === "critical" ? "is-critical" : "is-warning"}">
      <details${index === 0 ? " open" : ""}><summary><span class="finding-mark" aria-hidden="true">!</span>${esc(french ? p.simple_title_fr : p.simple_title)}</summary>
      <div class="finding-body"><p>${esc(french ? p.action_fr : p.action)}</p>${p.nodes.length ? `<div class="finding-links">${p.nodes.slice(0, 6).map((pk) => `<button type="button" class="nlink tag" data-pk="${esc(pk)}">${esc(nameOf(pk))}</button>`).join(" ")}</div>` : ""}</div></details></li>`).join("")
      : `<li class="home-finding is-good"><b>${esc(tr("Nothing needs attention"))}</b><p>${esc(tr("No problem that concerns everyone right now."))}</p></li>`;
    $("#home-problems").onclick = (ev) => { const b = ev.target.closest("button[data-pk]"); if (b) openNode(b.dataset.pk); };
    homeMap();
    homeView();
  }
  // Where the repeaters are, one level below the area the site covers (the three regions for
  // Belgium): the country-wide figures hide that most of the mesh lives in a few places.
  function homeAreas(areas) {
    if (!areas?.length || areas.length < 2) return "";
    const most = Math.max(...areas.map((a) => a.in_service));
    // the area's health score (health.py), opening its detail in the Regions view
    const score = (a) => { const s = D.areas?.[a.code]; return s?.value == null ? "" : `<a class="area-score-link" href="#regions?area=${encodeURIComponent(a.code)}" title="${esc(tr("Health score"))}">${dot(scoreBand(s.value)[1])}${fmt(s.value, 0)}</a>`; };
    return `<table class="home-areas"><caption>${esc(D.meta.region.code === "be" ? tr("Repeaters up by region") : tr("Repeaters up by province"))}</caption><tbody>${areas.map((a) => `<tr>
      <th scope="row">${esc(french ? a.name_fr : a.name)}</th>
      <td><span class="area-bar" style="--total:${(a.in_service / most).toFixed(3)};--up:${(a.up / a.in_service).toFixed(3)}" aria-hidden="true"></span></td>
      <td class="num">${fmt(a.up, 0)} <span class="metric-total">/ ${fmt(a.in_service, 0)}</span></td><td class="num">${score(a)}</td></tr>`).join("")}</tbody></table>`;
  }
  // Relief (3D, drawn from the coverage grid) or Plan (the Leaflet map, keyboard reachable):
  // the reader's choice is kept between visits.
  function homeView(choice = prefs.get("home-view", "relief")) {
    const plan = choice === "plan" || !D.coverage?.ok;
    prefs.set("home-view", plan ? "plan" : "relief");
    for (const b of document.querySelectorAll("[data-home-view]")) {
      b.setAttribute("aria-pressed", String((b.dataset.homeView === "plan") === plan));
      b.disabled = b.dataset.homeView === "relief" && !D.coverage?.ok;
    }
    $("#home-map").hidden = !plan;
    $("#home-relief").hidden = plan;
    $("#relief-hint").hidden = plan;
    $(".stage").classList.toggle("is-plan", plan);
    if (plan) { RELIEF.stop?.(); if (HMAP) HMAP.invalidateSize(); }
    else relief($("#home-relief"));
  }
  for (const b of document.querySelectorAll("[data-home-view]")) b.addEventListener("click", () => homeView(b.dataset.homeView));
  function homeMap() {
    const host = $("#home-map"), legend = $("#home-legend");
    if (HMAP) { HMAP.remove(); HMAP = null; }
    host.innerHTML = "";
    legend.innerHTML = "";
    if (!window.L) { host.innerHTML = tr('<p class="cap map-missing">The map library did not load.</p>'); return; }
    const map = newMap(host, { zoomSnap: 0.25, maxZoom: 14, keyboard: true });
    HMAP = map;
    addTiles(map, host);
    const reg = D.meta.region;
    const hasCoverage = D.coverage?.ok;
    if (hasCoverage) coverageLayer(D.coverage.grid).addTo(map);
    L.circle([reg.lat, reg.lon], { radius: reg.radius_km * 1000, color: cssv("--s1"), opacity: 0.62, weight: 1.4,
      dashArray: "4 5", fill: false, interactive: false }).addTo(map);
    const statuses = new Set();
    for (const n of D.nodes) {
      if (!n.region || n.status === "retired" || !Number.isFinite(n.lat) || !Number.isFinite(n.lon) || Math.abs(n.lat) < 0.01) continue;
      const status = st(n.status), color = cssv(status.color);
      statuses.add(n.status);
      const icon = L.divIcon({ className: "mi-node home-marker", html: shapeSvg(status.shape, color, false, 20), iconSize: [20, 20], iconAnchor: [10, 10] });
      const label = `${n.name} · ${status.label}`;
      const marker = L.marker([n.lat, n.lon], { icon, title: label, riseOnHover: true });
      marker.bindTooltip(esc(label), { direction: "top", offset: [0, -9] });
      bindNodeMarker(marker, n).addTo(map);
    }
    legend.innerHTML = Object.entries(STATUS).filter(([key]) => statuses.has(key))
      .map(([key, status]) => `<span><i class="lg-${key}"></i>${esc(status.label)}</span>`).join("");
    if (hasCoverage) legend.insertAdjacentHTML("beforeend", `<span>${swatch("var(--coverage)", "home-coverage-key")}${esc(tr("Estimated coverage"))}</span>`);
    const fit = () => map.fitBounds(L.latLng(reg.lat, reg.lon).toBounds(reg.radius_km * 2000), { padding: [14, 14], maxZoom: 13 });
    fitWhenVisible(map, fit);
    homeControl(map, fit);
    L.control.scale({ imperial: false }).addTo(map);
  }
