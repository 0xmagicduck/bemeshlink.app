  // ------------------------------------------------------------------- regions
  // One health score per Belgian area (health.py). A province borrows from its region in
  // proportion to how little it measures, and says how much it borrowed.
  const EVIDENCE = { solid: tr("Measured"), partial: tr("Partly borrowed"), weak: tr("Mostly borrowed"), none: tr("No score") };
  const areaName = (a) => (french ? a.name_fr : a.name);
  function regionsView() {
    const A = D.areas || {};
    const codes = Object.keys(A);
    let current = A[route.params.area] ? route.params.area : codes.filter((c) => A[c].value != null).sort((a, b) => A[a].value - A[b].value)[0] || codes[0];
    const history = (D.score.history || []).filter((h) => h.method === D.score.method);
    const trend = (code) => history.map((h) => h.areas?.[code]).filter(Number.isFinite);
    // choropleth: equirectangular at Belgium's latitude, holes (Brussels in Flemish Brabant) filled even-odd
    const k = Math.cos((50.5 * Math.PI) / 180);
    const leaves = codes.filter((c) => A[c].outline);
    const pts = leaves.flatMap((c) => A[c].outline.flat());
    const host = $("#regions-map");
    host.innerHTML = "";
    if (pts.length) {
      const xs = pts.map(([, lon]) => lon * k), ys = pts.map(([lat]) => -lat);
      const x0 = Math.min(...xs), y0 = Math.min(...ys), w = Math.max(...xs) - x0, h = Math.max(...ys) - y0;
      const s = svg("svg", { viewBox: `0 0 ${w} ${h}`, class: "choropleth", role: "group", "aria-label": tr("Health by area") }, host);
      for (const c of leaves) {
        const d = A[c].outline.map((ring) => "M" + ring.map(([lat, lon]) => `${(lon * k - x0).toFixed(4)},${(-lat - y0).toFixed(4)}`).join("L") + "Z").join("");
        const path = svg("path", { d, "fill-rule": "evenodd", fill: `var(${scoreBand(A[c].value)[1]})`, "data-area": c, tabindex: 0,
          "fill-opacity": { solid: 0.9, partial: 0.7, weak: 0.5, none: 0.35 }[A[c].evidence], class: c === current ? "on" : "" }, s);
        svg("title", {}, path).textContent = `${areaName(A[c])} · ${A[c].value == null ? EVIDENCE.none : fmt(A[c].value, 0)}`;
      }
      s.onclick = (ev) => { const p = ev.target.closest("[data-area]"); if (p) select(p.dataset.area); };
      s.onkeydown = (ev) => { if ((ev.key === "Enter" || ev.key === " ") && ev.target.dataset.area) { ev.preventDefault(); select(ev.target.dataset.area); } };
    }
    $("#regions-legend").innerHTML = [[75, tr("Healthy")], [55, tr("Degraded")], [35, tr("Impaired")], [0, tr("Critical")], [null, EVIDENCE.none]]
      .map(([v, label]) => `<span>${swatch(`var(${scoreBand(v)[1]})`)}${esc(label)}</span>`).join("");
    const rows = codes.map((c) => ({ ...A[c], code: c, parent_name: A[c].parent && A[A[c].parent] ? areaName(A[A[c].parent]) : "" }));
    table($("#regions-table"), [
      { key: "name", name: tr("Area"), html: (r) => `<b>${esc(areaName(r))}</b>${r.parent_name ? `<div class="muted">${esc(r.parent_name)}</div>` : ""}`, sortv: (r) => areaName(r) },
      { key: "value", name: tr("Score"), num: true, html: (r) => (r.value == null ? "—" : `${dot(scoreBand(r.value)[1])}<b>${fmt(r.value, 0)}</b> <span class="muted">${fmt(r.ci[0], 0)}–${fmt(r.ci[1], 0)}</span>`) },
      { key: "evidence", name: tr("Evidence"), html: (r) => esc(EVIDENCE[r.evidence]) },
      { key: "in_service", name: tr("Repeaters up"), num: true, html: (r) => `${r.up} / ${r.in_service}` },
      { key: "trend", name: tr("Trend"), html: (r) => sparkline(trend(r.code)), sortv: () => 0 },
      { key: "alert", name: tr("Alert"), html: (r) => (r.alert ? `<span class="tag">${esc(tr`usually ${fmt(r.alert.baseline, 0)}`)}</span>` : ""), sortv: (r) => (r.alert ? 1 : 0) },
    ], rows, { key: "code", sort: route.params.sort || "value", dir: route.params.dir === "1" ? 1 : -1, onClick: select,
      onSort: (key, dir) => setParams({ sort: key, dir: dir > 0 ? "1" : "" }) });
    function select(code) {
      current = code;
      setParams({ area: code });
      for (const p of host.querySelectorAll("[data-area]")) p.classList.toggle("on", p.dataset.area === code);
      detail();
    }
    function detail() {
      const a = A[current];
      const box = $("#regions-detail");
      if (!a) { box.innerHTML = emptyNote(tr("No area below this one.")); return; }
      const up = a.parent && A[a.parent] ? areaName(A[a.parent]) : areaName({ name: D.meta.region.name, name_fr: D.meta.region.name_fr || D.meta.region.name });
      const state = scoreBand(a.value);
      box.innerHTML = `<h2>${esc(areaName(a))}</h2>
        <p class="area-score">${dot(state[1])}<b>${fmt(a.value, 1)}</b> ${esc(a.value == null ? EVIDENCE.none : state[0])}${a.ci[0] != null ? ` · ${tr`Approx. 90% range ${fmt(a.ci[0], 1)}–${fmt(a.ci[1], 1)}`}` : ""}${a.value == null ? "" : " · " + esc(EVIDENCE[a.evidence])}</p>
        ${a.alert ? `<p class="area-alert">${esc(tr`Health dropping: usually ${fmt(a.alert.baseline, 0)}, now below it by more than ${fmt(a.alert.threshold, 0)} points.`)}</p>` : ""}
        <div class="pillars" id="regions-pillars"></div>`;
      const named = Object.fromEntries(D.score.pillars.map((p) => [p.key, p.name]));
      pillarRows($("#regions-pillars"), Object.entries(a.pillars).map(([key, p]) => ({
        ...p, key, name: named[key] || key, weight: D.meta.weights?.[key] ?? 0,
        detail: key === "coverage" ? tr("Mean probability that a resident of the area reaches the mesh with a handheld radio in the street.")
          : (key === "resilience" ? tr("Paths from local relays to the whole network. Two routes with no shared intermediate relay earn full credit.") + " " : "")
          + (p.gamma == null ? tr("Measured on the repeaters of the area.")
          : p.direct == null ? tr`No repeater of the area is measured for this pillar: the level of ${up}.`
          : tr`Measured here: ${fmt(p.direct, 0)}. ${pct(1 - p.gamma)} of the value comes from ${up}, as the area has few repeaters.`),
      })), "area-pillar");
    }
    detail();
  }
