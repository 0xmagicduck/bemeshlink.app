  // ---------------------------------------------------------------------- hero
  const scoreBand = (v) => v == null ? [tr("No data"), "--idle"] : v >= 75 ? [tr("Healthy"), "--good"] : v >= 55 ? [tr("Degraded"), "--warning"] : v >= 35 ? [tr("Impaired"), "--serious"] : [tr("Critical"), "--critical"];
  const pillarWeight = (p) => p.value == null ? 0 : Math.max(0, p.weight) * (p.history_share ?? p.measured_share ?? 1);
  // one expandable bar per pillar: {key, name, weight, value, ci, detail}
  function pillarRows(box, pillars, prefix = "pillar") {
    box.innerHTML = "";
    const total = pillars.reduce((sum, p) => sum + pillarWeight(p), 0);
    for (const p of pillars) {
      const share = total ? 100 * pillarWeight(p) / total : 0;
      const d = document.createElement("button");
      d.type = "button";
      d.className = "pillar";
      d.setAttribute("aria-expanded", "false");
      d.setAttribute("aria-controls", `${prefix}-${p.key}`);
      d.innerHTML = `<span class="pname">${esc(tr(p.name))}<small>${tr`${fmt(share, share < 1 ? 2 : 1)}% weight`}${p.ci ? tr` · range ${fmt(p.ci[0], 0)}–${fmt(p.ci[1], 0)}` : ""}</small></span><span class="m"></span><span class="pval">${fmt(p.value, 0)}</span>`;
      const det = document.createElement("div");
      det.className = "pillar-detail";
      det.id = `${prefix}-${p.key}`;
      det.textContent = p.detail + (p.n_eff > 0 ? " " + tr`Effective number of local repeaters after weighting: ${fmt(p.n_eff, 1)}.` : "");
      if (p.history_share != null) det.textContent += " " + tr`The available history covers ${pct(p.history_share, 1)} of the week. The weight reflects that share.`;
      if (p.measured_share != null) det.textContent += " " + tr`Measured on ${pct(p.measured_share, 0)} of the fleet in service. The weight reflects that share.`;
      box.appendChild(d);
      box.appendChild(det);
      d.addEventListener("click", () => d.setAttribute("aria-expanded", d.classList.toggle("open")));
      const host = d.querySelector(".m");
      const W = 300, s = svg("svg", { viewBox: `0 0 ${W} 18`, width: "100%", height: 18, preserveAspectRatio: "none" }, host);
      svg("rect", { x: 0, y: 5, width: W, height: 8, rx: 4, fill: "var(--s1-wash)" }, s);
      svg("rect", { x: 0, y: 5, width: W * (p.value || 0) / 100, height: 8, rx: 4, fill: "var(--s1)" }, s);
      if (p.ci) svg("line", { x1: (W * p.ci[0]) / 100, x2: (W * p.ci[1]) / 100, y1: 9, y2: 9, stroke: "var(--ink)", "stroke-width": 2, opacity: 0.55 }, s);
    }
  }
  function hero() {
    const sc = D.score;
    const v = sc.value;
    const state = scoreBand(v);
    const dlt = Number.isFinite(v) && Number.isFinite(sc.prev) ? v - sc.prev : null;
    const measured = sc.pillars.reduce((sum, p) => sum + pillarWeight(p), 0);
    const total = sc.pillars.reduce((sum, p) => sum + p.weight, 0);
    const ci = sc.ci.every(Number.isFinite) ? tr`Approx. 90% range ${fmt(sc.ci[0], 1)}–${fmt(sc.ci[1], 1)}` : "";
    $("#score").innerHTML = tr`
      <h2>Network health</h2>
      <div class="gauge" style="--score:${v ?? 0}%;--score-color:var(${state[1]})"><div class="gauge-inner">
        <div class="value">${fmt(v, 1)}</div><div class="label">out of 100</div>
      </div></div>
      <div class="state">${dot(state[1])}${state[0]}</div>
      <div class="ci">${ci}${dlt === null ? "" : ` · <span class="${dlt > 0.05 ? "delta-up" : dlt < -0.05 ? "delta-down" : "delta-flat"}">${tr`${fmtS(dlt, 1)} vs previous`}</span>`}</div>
      <div class="score-coverage">${v === null ? tr("No measured score in this window.") : tr`${fmt(measured, 1)} of ${total} weight points measured`}</div>`;
    pillarRows($("#pillars"), sc.pillars.map((p) => ({ ...p,
      detail: p.value == null ? tr("Not available for this window.") : french ? p.detail_fr || p.detail : p.detail })));
  }
  function kpis() {
    const reg = D.nodes.filter((n) => n.region);
    const up = reg.filter((n) => n.status === "up").length;
    const svc = reg.filter((n) => n.basis !== "none").length;
    const t = D.traffic, q = D.quality, c = D.meta.counts;
    const rel = t.series.region_relays.reduce((a, b) => a + b, 0);
    const k = [
      [tr("Repeaters up"), `${up} / ${svc}`, tr`${reg.length - svc} retired · ${reg.filter((n) => n.status === "uncertain").length} uncertain`],
      [tr("Packets analysed"), compact(c.packets), tr`${compact(c.observations)} observations · ${D.meta.window_h} h`],
      [tr("Regional relays"), compact(rel), tr`${fmt(t.last3h_region_relays, 0)} relays over ${t.recent_hours ?? 3} complete h`],
      [tr("Hops resolved ≥90%"), pct(q.share_confident), tr`mean posterior ${fmt(q.mean_posterior, 2)}`],
      [tr("Observers"), `${c.observers}`, tr`${c.region_observers} inside the region`],
      [tr("Identities from own adverts"), pct((c.region_relays_identity.advert || 0) / Math.max(1, c.region_relays)), tr("Ed25519-verified locally")],
    ];
    const U = D.uptime;
    if (U) k.push(U.mean_up7 === null ? [tr("Availability, 7 days"), "—", tr`record started ${ago(U.history_h)} ago`]
      : [tr("Availability, 7 days"), pct(U.mean_up7, 1), U.mtbf_h === null ? tr`no outage in 7 days · ${U.measured} repeaters` : tr`one outage every ${fmt(U.mtbf_h / 24, 1)} days per repeater · repaired in ${fmt(U.mttr_h ?? 0, 1)} h on average`]);
    $("#kpis").innerHTML = k.map(([a, b, n]) => `<div class="card kpi"><div class="k">${esc(a)}</div><div class="v">${esc(b)}</div><div class="n">${esc(n)}</div></div>`).join("");
  }
  // ------------------------------------------------------------------ overview
  function overview() {
    const sev = { critical: [tr("Critical"), "!"], warning: [tr("Warning"), "!"], info: [tr("Information"), "i"], good: [tr("Good news"), "✓"] };
    const finding = (i) => `<li><span class="ic ${i.severity}" role="img" aria-label="${esc(sev[i.severity][0])}">${sev[i.severity][1]}</span><div><b>${esc(french ? i.title_fr || i.title : i.title)}</b><span>${esc(french ? i.detail_fr || i.detail : i.detail)}</span>${i.nodes?.length ? `<div class="finding-links">${i.nodes.slice(0, 8).map((pk) => `<button type="button" class="nlink tag" data-pk="${esc(pk)}">${esc(nameOf(pk))}</button>`).join(" ")}</div>` : ""}</div></li>`;
    $("#insights").innerHTML = D.insights.slice(0, 4).map(finding).join("") || tr("<li>No notable event.</li>");
    $("#findings-more").hidden = D.insights.length <= 4;
    $("#other-insights").innerHTML = D.insights.slice(4).map(finding).join("");
    $("#tab-overview").onclick = (ev) => {
      const button = ev.target.closest("button[data-pk]");
      if (button) openNode(button.dataset.pk);
    };
    const reg = D.nodes.filter((n) => n.region);
    const counts = {};
    reg.forEach((n) => (counts[n.status] = (counts[n.status] || 0) + 1));
    segBar($("#status-bar"), ["up", "uncertain", "idle", "likely-down", "down", "retired"].filter((k) => counts[k]).map((k) => ({ label: st(k).label, value: counts[k], color: `var(${st(k).color})` })));
    const h = D.score.history || [];
    if (h.length >= 2) {
      const methods = [
        ["hierarchical-evidence", "--ink", tr("Weighted by evidence")],
        ["hierarchical-paths", "--s2", tr("Observed paths")],
        ["hierarchical", "--s1", tr("Hierarchical score")],
        ["link-probability", "--s2", tr("Link probability")],
        ["terrain-radio", "--s3", tr("Terrain-adjusted radio")],
        ["censored-radio", "--s1", tr("Censored radio")],
        ["legacy-signal", "--ink-2", tr("Legacy signal")],
      ].filter(([method]) => h.some((r) => r.score != null && (r.method || "legacy-signal") === method));
      $("#history-legend").innerHTML = methods
        .map(([, color, label]) => `<span>${swatch(`var(${color})`)}${label}</span>`).join("");
      lineChart($("#history"), {
        x: h.map((r) => r.ts),
        series: methods.map(([method, color, label]) => ({ name: label, color: `var(${color})`, area: method === D.score.method,
          values: h.map((r) => (r.method || "legacy-signal") === method ? r.score : null) })),
        fmtX: (t, long) => new Date(t * 1000).toLocaleString(locale, long ? { dateStyle: "medium", timeStyle: "short" } : { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }),
        yMin: 0, yMaxFixed: 100, fmtY: (v) => fmt(v, 0), height: 200,
        extra: (k) => Object.entries(h[k].pillars || {}).map(([pk, pv]) => row(tr(D.score.pillars.find((p) => p.key === pk)?.name || pk), fmt(pv, 0))).join(""),
      });
    } else $("#history").innerHTML = emptyNote(tr`History appears after the second run (${h.length} so far).`);
  }
