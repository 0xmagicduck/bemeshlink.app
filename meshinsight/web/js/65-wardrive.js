  // ----------------------------------------------------------------- wardriving
  // report.wardrive (wardrive.py): MeshMapper pings against "Can I connect here?". Only aggregates
  // are published (cells, counts, residuals per repeater), never a track, a time or a contributor.
  let WMAP = null;
  const WD_REASON = {
    "not-configured": tr("This instance does not read wardriving uploads."),
    "no-radio-model": tr("The radio model is not available in this snapshot, so the pings cannot be compared with it."),
    "no-data": tr("No wardriving upload has been received yet."),
    "no-pings": tr("No ping in the region over the period yet."),
    error: tr("The comparison failed in this run; the uploads are kept."),
  };
  const WD_CAL = {
    applied: tr("applied to the coverage map and the planner"),
    "too-few-pings": tr("not applied yet: too few pings"),
    "no-gain": tr("not applied: it does not predict the squares left out better"),
    "one-fold": tr("not applied: the pings all fall in one group of squares and cannot be checked against others"),
    disabled: tr("not applied: switched off in the configuration"),
  };
  function wardriveJoin(W) {
    const url = W.upload_url || "", key = W.public_key || "";
    const link = key ? `meshmapper://custom-api?url=${encodeURIComponent(url.replace(/^https:\/\//, ""))}&key=${encodeURIComponent(key)}` : "";
    const copy = (value) => `<button type="button" class="btn" data-copy-url="${esc(value)}">${esc(tr("Copy"))}</button>`;
    $("#wd-join").innerHTML = `<h2>${esc(tr("Or with the MeshMapper app"))}</h2>
      <p>${esc(tr("MeshMapper (Android, iPhone) can send a copy of each upload here. Each ping tells whether a repeater answered from that spot; these answers check the coverage model and correct it."))}</p>
      <ol>
        <li>${esc(tr("In MeshMapper, open Settings > API Endpoints and turn on the Custom API Endpoint."))}</li>
        ${link ? `<li>${esc(tr("Copy this link, then tap Import from Clipboard:"))} <span class="wd-url"><code>${esc(link)}</code>${copy(link)}</span></li>` : ""}
        <li>${esc(key ? tr("Or type the URL and the public key:") : tr("Or type the URL, with the key you were given:"))} <span class="wd-url"><code>${esc(url)}</code>${copy(url)}</span>${key ? ` <span class="wd-url"><code>${esc(key)}</code>${copy(key)}</span>` : ""}</li>
        <li>${esc(tr("Leave Include Contact Key on, and map as usual. Every upload MeshMapper accepts is also sent here."))}</li>
        <li>${esc(tr("Discovery pings are the most useful: each answer names the repeater and the SNR it was heard at, and the learned model trains on them directly."))}</li>
      </ol>
      <p class="muted">${esc(tr("The app forwards an upload only after meshmapper.net accepts it, so you have to be inside an active MeshMapper region. Positions stay on the server: this page only shows squares of a few hundred metres, without times or names. Offline sessions can be imported from the JSON export."))}</p>`;
  }
  $("#wd-join").addEventListener("click", async (ev) => {
    const b = ev.target.closest("[data-copy-url]");
    if (!b) return;
    try { await navigator.clipboard.writeText(b.dataset.copyUrl); b.textContent = tr("Copied"); } catch { /* the text stays on screen */ }
  });
  function wdCalib(host, model, corrected) {
    responsive(host, () => wdCalib(host, model, corrected));
    const F = frame(host, 260, { l: 44, r: 16, t: 10, b: 30 }, tr("Predicted chance against the share of pings answered"));
    const { s, m, iw, ih } = F;
    const sz = Math.min(iw, ih);
    const X = lin(0, 1, m.l, m.l + sz), Y = lin(0, 1, m.t + ih, m.t + ih - sz);
    const g = svg("g", { class: "grid" }, s);
    for (const t of [0, 0.25, 0.5, 0.75, 1]) {
      svg("line", { x1: X(0), x2: X(1), y1: Y(t), y2: Y(t) }, g);
      svg("line", { x1: X(t), x2: X(t), y1: Y(0), y2: Y(1) }, g);
      svg("text", { x: m.l - 6, y: Y(t) + 4, "text-anchor": "end" }, s).textContent = pct(t);
      svg("text", { x: X(t), y: F.H - 10, "text-anchor": "middle" }, s).textContent = pct(t);
    }
    svg("line", { x1: X(0), y1: Y(0), x2: X(1), y2: Y(1), stroke: "var(--ink-2)", "stroke-dasharray": "4 3" }, s);
    svg("text", { x: X(0) + 4, y: Y(1) + 10 }, s).textContent = tr("Answered");
    svg("text", { x: X(1), y: Y(0) - 7, "text-anchor": "end" }, s).textContent = tr("Predicted");
    const series = (bins, color, label) => {
      if (!bins || !bins.length) return;
      svg("polyline", { points: bins.map((b) => `${X(b.predicted)},${Y(b.observed)}`).join(" "), fill: "none", stroke: color, "stroke-width": 1.5, opacity: 0.8 }, s);
      const max = Math.max(...bins.map((b) => b.n), 1);
      bins.forEach((b) => {
        const c = svg("circle", { cx: X(b.predicted), cy: Y(b.observed), r: 3 + 5 * Math.sqrt(b.n / max), fill: color, opacity: 0.85, stroke: "var(--surface)", "stroke-width": 1 }, s);
        bindTip(c, () => `<b>${esc(label)} · ${pct(b.lo)}–${pct(b.hi)}</b>${row(tr("Predicted"), pct(b.predicted, 1))}${row(tr("Answered"), pct(b.observed, 1))}${row(tr("Pings"), compact(b.n))}`);
      });
    };
    series(model, "var(--ink-2)", tr("Model as assumed"));
    series(corrected, "var(--s1)", tr("Corrected"));
  }
  function wdMap(W) {
    const host = $("#wd-map");
    if (WMAP) { WMAP.remove(); WMAP = null; }
    host.innerHTML = "";
    if (!leaflet()) { host.innerHTML = tr('<p class="cap map-missing">The map library did not load.</p>'); return; }
    const map = newMap(host, { preferCanvas: true });
    WMAP = map;
    const reg = D.meta.region;
    // the region's own border when it has one, else the analysis circle
    const edge = (reg.outline ? L.polyline(reg.outline, { color: cssv("--s1"), weight: 1.2, dashArray: "4 4", interactive: false })
      : L.circle([reg.lat, reg.lon], { radius: reg.radius_km * 1000, color: cssv("--s1"), weight: 1.2, dashArray: "4 4", fill: false, interactive: false })).addTo(map);
    const goRegion = () => map.fitBounds(reg.outline ? edge.getBounds() : L.latLng(reg.lat, reg.lon).toBounds(reg.radius_km * 2300), { padding: [10, 10] });
    map.setView([reg.lat, reg.lon], 10);
    fitWhenVisible(map, goRegion);
    homeControl(map, goRegion);
    addTiles(map, host);
    const layer = L.layerGroup().addTo(map);
    const cells = W.cells || { rows: [], step_m: 300 };
    const ring = $("#wd-ring").value === "calibrated" ? 5 : 4;
    const dlat = cells.step_m / 2 / 110574, dlon = cells.step_m / 2 / (111320 * Math.cos((reg.lat * Math.PI) / 180));
    const good = cssv("--good");
    for (const r of cells.rows) {
      const [la, lo, n, ok] = r, share = ok / n, p = r[ring];
      L.rectangle([[la - dlat, lo - dlon], [la + dlat, lo + dlon]], {
        color: cssv("--ink"), weight: 0.6 + 2 * p, opacity: 0.12 + 0.6 * p, fillColor: good, fillOpacity: 0.06 + 0.7 * share,
      }).bindTooltip(`<b>${esc(tr`${ok} of ${n} pings answered`)}</b>${row(tr("Answered"), pct(share))}${row(tr("Model as assumed"), pct(r[4]))}${row(tr("Corrected"), pct(r[5]))}`, { className: "mi-tip", direction: "top" }).addTo(layer);
    }
    const S = W.survey, half = S ? S.cell_km * 500 : 0;
    for (const [la, lo, people, p] of S ? S.targets : []) {
      const dy = half / 110574, dx = half / (111320 * Math.cos((la * Math.PI) / 180));
      const tip = `<b>${esc(tr("To measure"))}</b>${row(tr("Residents"), compact(people))}${row(tr("Predicted chance"), pct(p))}`;
      // the square is a dot from afar: a marker of fixed size keeps it in sight at every zoom
      for (const shape of [L.rectangle([[la - dy, lo - dx], [la + dy, lo + dx]], { color: cssv("--s2"), weight: 1.5, dashArray: "4 4", fillOpacity: 0.04 }),
                           L.circleMarker([la, lo], { radius: 5, color: cssv("--s2"), weight: 1.5, fillOpacity: 0.15 })])
        shape.bindTooltip(tip, { className: "mi-tip", direction: "top" }).addTo(layer);
    }
  }
  const WD_LEARN = {
    applied: tr("applied: it predicts the squares left out better"),
    "too-few-pings": tr("waiting: too few pings to judge"),
    "no-gain": tr("not applied: it does not predict the squares left out better"),
    "one-fold": tr("waiting: the pings all fall in one group of squares and cannot be checked against others"),
    "no-held-out": tr("waiting: the street trees have no model left out of each group of squares yet (next training)"),
    unavailable: tr("no learned layer in this snapshot"),
    disabled: tr("switched off in the configuration"),
  };
  // the street links the learned layer trained on (learn.py street_stage): MeshMapper discoveries
  function wdStreet() {
    const dev = D.learned?.device, cvd = D.learned?.cv?.device;
    if (!dev || !dev.links) return "";
    const lv = dev.level_db || {};
    const state = cvd && cvd.applied ? tr`learned: ${fmtS(cvd.gain_per_link, 3)} nats per link on the squares left out`
      : tr("not learned: no gain on the squares left out");
    return `<p><b>${esc(tr("Street links (discoveries)"))}</b> · ${esc(tr`${compact(dev.links)} links measured from the street to ${dev.repeaters} repeaters, ${compact(dev.heard)} of them answered`)} · ${esc(state)} · ${esc(tr`handheld ${fmtS(lv.handheld, 1)} dB, external antenna ${fmtS(lv.external, 1)} dB over the assumed offset`)}</p>`;
  }
  function wdLearn(W) {
    const L = W.learned || {}, F = W.field || {};
    const row = (name, s) => (s ? `<tr><td>${esc(name)}</td><td class="num">${fmt(s.log_loss, 3)}</td><td class="num">${pct(s.predicted)}</td><td class="num">${pct(s.observed)}</td></tr>` : "");
    $("#wd-learn").innerHTML = `${wdStreet()}<p><b>${esc(tr("Learned layer for handhelds"))}</b> · ${esc(WD_LEARN[L.reason] || L.reason || "—")}</p>
      <p><b>${esc(tr("Local correction"))}</b> · ${esc(WD_LEARN[F.reason] || F.reason || "—")}${F.n_cells ? " · " + esc(tr`${compact(F.n_cells)} cells of ${fmt((F.step_km || 0) * 1000, 0)} m`) : ""}</p>
      <table class="data mini"><thead><tr><th>${esc(tr("Prediction, squares left out"))}</th><th class="num">${esc(tr("Log loss"))}</th><th class="num">${esc(tr("Predicted"))}</th><th class="num">${esc(tr("Answered"))}</th></tr></thead><tbody>
      ${row(tr("Physical model"), L.physical)}${row(tr("With the learned layer"), L.learned)}${row(tr("With the learned layer, trained on these pings (for reference)"), L.learned_in_sample)}
      ${row(tr("Before the local correction"), F.cross_validated?.model)}${row(tr("After the local correction"), F.cross_validated?.corrected)}</tbody></table>`;
  }
  // the held-out scores over time (analysis._wardrive_history): does the model get better as the pings accumulate?
  function wdHistory(W) {
    const H = W.history, host = $("#wd-history");
    if (!host) return;
    if (!H || !H.rows || H.rows.length < 2) {
      host.innerHTML = emptyNote(tr`History appears after the second run (${H?.rows?.length || 0} so far).`);
      return;
    }
    const col = (name) => { const k = H.columns.indexOf(name); return H.rows.map((r) => (r[k] === null || r[k] === undefined ? null : r[k])); };
    const fx = (t, long) => new Date(t * 1000).toLocaleString(locale, long ? { dateStyle: "medium", timeStyle: "short" } : { day: "2-digit", month: "2-digit" });
    const pings = col("pings"), street = col("street_links");
    lineChart(host, {
      x: col("t"), height: 200, yMin: 0, fmtX: fx, fmtY: (v) => fmt(v, 3),
      series: [{ name: tr("Physical model"), values: col("ll_physical"), color: "var(--ink-2)" },
               { name: tr("With the learned layer"), values: col("ll_learned"), color: "var(--s1)" }],
      extra: (k) => row(tr("Pings"), compact(pings[k] ?? 0)) + row(tr("Street links (discoveries)"), compact(street[k] ?? 0)),
    });
    const gain = col("street_gain");
    const g = [...gain].reverse().find(Number.isFinite);
    $("#wd-history-cap").textContent = g === undefined ? "" : tr`Latest gain of the street trees on the squares left out: ${fmtS(g, 3)} nats per link.`;
  }
  // where a ping would teach the most (wardrive.survey): squares nobody measured, by residents x p (1 - p)
  function wdSurvey(W) {
    const S = W.survey;
    $("#wd-survey").hidden = !S;
    if (!S) return;
    $("#wd-survey-share").textContent = tr`${pct(S.measured_share, 1)} of the ${compact(S.residents)} residents live in a square where someone has measured: ${compact(S.measured_squares)} of ${compact(S.squares)} inhabited squares.`;
    const A = D.areas || {};
    table($("#wd-survey-list"), [
      { key: "area", name: tr("Area"), html: (r) => esc(A[r.area] ? (french ? A[r.area].name_fr : A[r.area].name) : "—") },
      { key: "where", name: tr("Centre of the square"), html: (r) => `${fmt(r.lat, 4)}, ${fmt(r.lon, 4)}` },
      { key: "residents", name: tr("Residents"), num: true, html: (r) => compact(r.residents) },
      { key: "p_model", name: tr("Predicted chance"), num: true, html: (r) => pct(r.p_model) },
    ], S.targets.map(([lat, lon, residents, p_model, area], k) => ({ lat, lon, residents, p_model, area, k: String(k) })), {
      key: "k",       // table() hands the row's key to onClick, not the row
      onClick: (k) => { if (WMAP) { WMAP.setView(S.targets[+k].slice(0, 2), 14); $("#wd-map").scrollIntoView({ block: "center" }); } },
    });
  }
  function wardriveView() {
    const W = D.wardrive || { ok: false, reason: "not-configured" };
    wardriveJoin(W);
    wdSurvey(W);
    wdRender();
    if (!W.ok) {
      $("#wd-kpis").innerHTML = "";
      $("#wd-kpis-x").innerHTML = "";
      $("#wd-body").innerHTML = `<div class="card"><p class="muted">${esc(WD_REASON[W.reason] || W.reason || "")}</p></div>`;
      return;
    }
    const T = W.tx || {}, C = W.calibration || {}, S = W.scores || {}, cv = S.cross_validated;
    const days = (ts) => (ts ? new Date(ts * 1000).toLocaleDateString(locale, { day: "numeric", month: "short" }) : "—");
    $("#wd-kpis").innerHTML = kpiHtml([
      [tr("Pings in the region"), compact(T.n || 0), tr`over ${W.days} days · ${W.contributors} contributor(s) · last ${days(W.last_ts)}`],
      [tr("Answered by a repeater"), pct(T.n ? T.success / T.n : NaN), tr`the model expected ${pct(S.model?.predicted)}`],
    ]);
    // the calibration figures: Expert mode only (the element is hidden in Simple)
    $("#wd-kpis-x").innerHTML = kpiHtml([
      [tr("Handheld in the street"), `${fmtS(C.fitted_offset_db, 1)} dB`, tr`fitted on the pings (± ${fmt(C.se_db, 1)} dB), against ${fmtS(W.assumed_db, 0)} dB assumed · ${WD_CAL[C.reason] || C.reason}`
        + (C.external_shift_db != null ? " · " + tr`external antenna ${fmtS(W.assumed_db + C.external_shift_db, 1)} dB` : "")],
      [tr("Log loss, squares left out"), cv ? `${fmt(cv.model.log_loss, 3)} → ${fmt(cv.calibrated.log_loss, 3)}` : "—", tr("model as assumed → corrected")],
    ]);
    wdMap(W);
    $("#wd-ring").onchange = () => wdMap(W);
    const R = W.reliability || {};
    wdCalib($("#wd-calib"), R.model, R.calibrated);
    wdLearn(W);
    wdHistory(W);
    const sc = [[tr("Model as assumed, all pings"), S.model], [tr("Corrected, fitted on all pings"), S.fitted_in_sample]];
    if (cv) sc.push([tr`Model as assumed, ${cv.folds} groups of squares`, cv.model], [tr("Corrected, each group of squares predicted from the others"), cv.calibrated]);
    $("#wd-scores").innerHTML = `<table class="data mini"><thead><tr><th>${esc(tr("Prediction"))}</th><th class="num">${esc(tr("Log loss"))}</th><th class="num">${esc(tr("Brier"))}</th><th class="num">${esc(tr("Predicted"))}</th><th class="num">${esc(tr("Answered"))}</th></tr></thead><tbody>${
      sc.filter(([, v]) => v).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num">${fmt(v.log_loss, 3)}</td><td class="num">${fmt(v.brier, 3)}</td><td class="num">${pct(v.predicted)}</td><td class="num">${pct(v.observed)}</td></tr>`).join("")}</tbody></table>`;
    const N = W.snr || {}, h = N.hearings || {};
    const bias = (b, se) => (b === null || b === undefined ? "—" : `${fmtS(b, 1)}${se ? ` <span class="muted">± ${fmt(se, 1)}</span>` : ""} dB`);
    table($("#wd-reps"), [
      { key: "name", name: tr("Repeater"), html: (r) => esc(r.name || nameOf(r.pk)), sortv: (r) => (r.name || "").toLowerCase() },
      { key: "hearings", name: tr("Hearings"), num: true },
      { key: "max_km", name: tr("Farthest"), num: true, html: (r) => fmt(r.max_km, 1) + " km" },
      { key: "down_bias_db", name: tr("Down vs model"), num: true, html: (r) => bias(r.down_bias_db, r.down_se_db), title: tr("Repeater heard by the handheld, against the model, cut-off taken into account") },
      { key: "up_bias_db", name: tr("Up vs model"), num: true, html: (r) => bias(r.up_bias_db, r.up_se_db), title: tr("Handheld heard by the repeater (discovery, trace)") },
    ], N.repeaters || [], { sort: "hearings", onClick: openNode, caption: tr`${compact(h.hearings || 0)} hearings · ${compact(h.resolved || 0)} matched to a repeater · ${compact(h.ambiguous || 0)} ambiguous · ${compact(h.unresolved || 0)} unknown. Overall: down ${fmtS(N.down_bias_db, 1)} dB, up ${N.up_bias_db === null ? "—" : fmtS(N.up_bias_db, 1) + " dB"}.` });
  }
