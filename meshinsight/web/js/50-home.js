  // ---------------------------------------------------------------- simple home
  const LEVEL = {
    ok: { label: tr("Working well"), color: "--good" },
    warn: { label: tr("Some problems"), color: "--warning" },
    bad: { label: tr("Badly disrupted"), color: "--critical" },
  };
  const uiIcon = (name) => `<svg class="ui-icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  let HMAP = null;
  function home() {
    const S = D.summary;
    $("#home-findings").hidden = !S;
    if (!S) {
      $("#home-status").innerHTML = emptyNote(tr("No summary in this report."));
      homeMap();
      return;
    }
    const level = LEVEL[S.level] || LEVEL.warn;
    $("#home-status").innerHTML = `<span class="health-state" style="--health:var(${level.color})">${dot(level.color)}${esc(level.label)}</span>
      <p class="home-sentence">${esc(french ? S.sentence_fr : S.sentence)}</p>`;
    const big = (icon, label, value, note) => `<div class="card kpi home-kpi" data-metric="${icon}">
      <span class="metric-icon">${uiIcon(icon)}</span><div class="k">${label}</div><div class="v">${value}</div><div class="n">${esc(note)}</div></div>`;
    $("#home-kpis").innerHTML = [
      big("repeaters", `${term("repeater", tr("Repeaters"))} ${esc(tr("in service"))}`,
        `${fmt(S.repeaters_up, 0)} <span class="metric-total">/ ${fmt(S.repeaters_in_service, 0)}</span>`,
        S.repeaters_down ? tr`${S.repeaters_down} probably down · ${S.repeaters_uncertain} quieter than usual` : S.repeaters_uncertain ? tr`${S.repeaters_uncertain} quieter than usual` : tr("All the others work normally")),
      big("coverage", term("coverage", tr("Estimated coverage")), pct(S.coverage_share), tr("For a handheld radio at street level")),
      big("traffic", esc(tr("Relays in the last hour")), compact(S.relays_1h), tr("By repeaters in the region")),
    ].join("");
    $("#home-problems").innerHTML = S.problems.length ? S.problems.map((p, index) => `<li class="home-finding ${p.severity === "critical" ? "is-critical" : "is-warning"}">
      <details${index === 0 ? " open" : ""}><summary><span class="finding-mark" aria-hidden="true">!</span>${esc(french ? p.simple_title_fr : p.simple_title)}</summary>
      <div class="finding-body"><p>${esc(french ? p.action_fr : p.action)}</p>${p.nodes.length ? `<div class="finding-links">${p.nodes.slice(0, 6).map((pk) => `<button type="button" class="nlink tag" data-pk="${esc(pk)}">${esc(nameOf(pk))}</button>`).join(" ")}</div>` : ""}</div></details></li>`).join("")
      : `<li class="home-finding is-good"><b>${esc(tr("Nothing needs attention"))}</b><p>${esc(tr("No problem that concerns everyone right now."))}</p></li>`;
    $("#home-problems").onclick = (ev) => { const b = ev.target.closest("button[data-pk]"); if (b) openNode(b.dataset.pk); };
    homeMap();
  }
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
      marker.once("add", () => {
        const element = marker.getElement();
        element.setAttribute("role", "button");
        element.setAttribute("aria-label", label);
        element.addEventListener("keydown", (ev) => {
          if (ev.key !== "Enter" && ev.key !== " ") return;
          ev.preventDefault();
          ev.stopPropagation();
          openNode(n.pk);
        });
      });
      marker.bindTooltip(esc(label), { direction: "top", offset: [0, -9] });
      marker.on("click", () => openNode(n.pk));
      marker.addTo(map);
    }
    legend.innerHTML = Object.entries(STATUS).filter(([key]) => statuses.has(key))
      .map(([key, status]) => `<span><i class="lg-${key}"></i>${esc(status.label)}</span>`).join("");
    if (hasCoverage) legend.insertAdjacentHTML("beforeend", `<span>${swatch("var(--s1)", "home-coverage-key")}${esc(tr("Estimated coverage"))}</span>`);
    const fit = () => map.fitBounds(L.latLng(reg.lat, reg.lon).toBounds(reg.radius_km * 2000), { padding: [14, 14], maxZoom: 13 });
    fitWhenVisible(map, fit);
    homeControl(map, fit);
    L.control.scale({ imperial: false }).addTo(map);
  }
