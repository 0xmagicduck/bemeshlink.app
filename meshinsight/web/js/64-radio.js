  // ---------------------------------------------------------- radio model view
  const KIND = [tr("Observer-measured"), tr("Repeater-measured"), tr("Never decoded")];
  function plScatter(host, rows, M, naive, showSilent) {
    responsive(host, () => plScatter(host, rows, M, naive, showSilent));
    const F = frame(host, 340, { l: 44, r: 30, t: 12, b: 30 }, tr`Mean SNR of ${rows.length} links against distance; fitted path-loss exponent ${fmt(M.path_loss_exponent, 2)}`);
    const { s, m, iw, ih } = F;
    const lx = (d) => Math.log10(Math.max(d, 0.1));
    const pts = rows.filter((r) => showSilent || r[3] !== 2).sort((a, b) => (b[3] === 2) - (a[3] === 2));
    if (!pts.length) { host.innerHTML = tr('<p class="muted">No link.</p>'); return; }
    const x0 = Math.min(-0.7, ...pts.map((r) => lx(r[0]))), x1 = Math.max(1.7, ...pts.map((r) => lx(r[0])));
    const ys = pts.map((r) => r[1]).sort((a, b) => a - b);
    const q = (p) => ys[Math.min(ys.length - 1, Math.floor(p * ys.length))];
    const y0 = Math.min(M.c - 10, q(0.01)), y1 = Math.max(20, q(0.995));
    const X = lin(x0, x1, m.l, m.l + iw), Y = lin(y0, y1, m.t + ih, m.t);
    const cy = (v) => Y(Math.max(y0, Math.min(y1, v)));
    const g = svg("g", { class: "grid" }, s);
    for (const t of niceTicks(y0, y1, 6)) {
      svg("line", { x1: m.l, x2: m.l + iw, y1: Y(t), y2: Y(t) }, g);
      svg("text", { x: m.l - 6, y: Y(t) + 4, "text-anchor": "end" }, s).textContent = fmt(t, 0);
    }
    for (const d of [0.2, 0.5, 1, 2, 5, 10, 20, 50, 100]) {
      if (lx(d) < x0 || lx(d) > x1) continue;
      svg("line", { x1: X(lx(d)), x2: X(lx(d)), y1: m.t, y2: m.t + ih }, g);
      svg("text", { x: X(lx(d)), y: F.H - 10, "text-anchor": "middle" }, s).textContent = d + " km";
    }
    svg("line", { x1: m.l, x2: m.l + iw, y1: Y(M.c), y2: Y(M.c), stroke: "var(--critical)", "stroke-width": 1 }, s);
    svg("text", { x: m.l + iw - 4, y: Y(M.c) - 4, "text-anchor": "end" }, s).textContent = tr`decode threshold ${fmt(M.c, 1)} dB`;
    const col = ["var(--s1)", "var(--s2)", "var(--ink-2)"];
    pts.forEach((p) => {
      const silent = p[3] === 2;
      const c = svg("circle", { cx: X(lx(p[0])), cy: cy(p[1]), r: silent ? 2.4 : 3.6, fill: col[p[3]], opacity: silent ? 0.28 : 0.6, stroke: silent ? "none" : "var(--surface)", "stroke-width": 1 }, s);
      bindTip(c, () => `<b>${KIND[p[3]]}</b>${row(tr("Distance"), fmt(p[0], 2) + " km")}${row(tr("Link mean (posterior)"), `${fmt(p[1], 1)} ± ${fmt(p[2], 1)} dB`)}${row(tr("Packets heard"), p[4])}${p[5] >= 0 ? row(tr("Decoded / attempts"), `${compact(p[6])} / ${compact(p[5])}`) : ""}${silent ? row(tr("P(blocked)"), pct(p[7])) : ""}${p[8] != null ? row(tr("Terrain loss"), fmt(p[8], 1) + " dB") : ""}`);
    });
    const line = (f, attrs) => svg("polyline", { points: [0, 1, 2, 3, 4, 5, 6, 7, 8].map((k) => { const x = x0 + ((x1 - x0) * k) / 8; return `${X(x)},${cy(f(x))}`; }).join(" "), fill: "none", ...attrs }, s);
    if (naive && naive.ok) line((x) => naive.mu + naive.beta * (x - naive.xbar), { stroke: "var(--s2)", "stroke-width": 2, "stroke-dasharray": "5 4" });
    line((x) => M.mu + M.beta * (x - M.xbar), { stroke: "var(--ink)", "stroke-width": 2 });
  }
  function histo(host, bins, marks, step = 0.5) {
    responsive(host, () => histo(host, bins, marks, step));
    const F = frame(host, 220, { l: 44, r: 14, t: 22, b: 26 }, marks.map((k) => k.label).join(" · "));
    const { s, m, iw, ih } = F;
    const xs = bins.map((b) => b[0]);
    const x0 = Math.min(...xs, ...marks.map((k) => k.x)) - 1, x1 = Math.max(...xs, ...marks.map((k) => k.x)) + 1.5;
    const max = Math.max(...bins.map((b) => b[1]), 1);
    const X = lin(x0, x1, m.l, m.l + iw), Y = lin(0, max * 1.08, m.t + ih, m.t);
    const g = svg("g", { class: "grid" }, s);
    for (const t of niceTicks(0, max * 1.08, 4)) {
      svg("line", { x1: m.l, x2: m.l + iw, y1: Y(t), y2: Y(t) }, g);
      svg("text", { x: m.l - 6, y: Y(t) + 4, "text-anchor": "end" }, s).textContent = compact(t);
    }
    for (const t of niceTicks(x0, x1, 8)) svg("text", { x: X(t), y: F.H - 8, "text-anchor": "middle" }, s).textContent = fmt(t, 0) + " dB";
    const bw = Math.max(1, X(x0 + step) - X(x0) - 1);
    bins.forEach(([x, n]) => {
      const r = svg("rect", { x: X(x), y: Y(n), width: bw, height: m.t + ih - Y(n), fill: "var(--s1)" }, s);
      bindTip(r, () => `<b>SNR ${fmt(x, 1)} … ${fmt(x + step, 1)} dB</b>${row(tr("Receptions"), compact(n))}`);
    });
    marks.forEach((k, i) => {
      svg("line", { x1: X(k.x), x2: X(k.x), y1: m.t - 4, y2: m.t + ih, stroke: k.color, "stroke-width": 1.5, "stroke-dasharray": k.dash || "" }, s);
      svg("text", { x: X(k.x) + (k.right ? 4 : -4), y: m.t - 8 + (i % 2) * 12, "text-anchor": k.right ? "start" : "end" }, s).textContent = k.label;
    });
    svg("line", { x1: m.l, x2: m.l + iw, y1: m.t + ih, y2: m.t + ih, stroke: "var(--axis)" }, s);
  }
  function calibPlot(host, items) {
    responsive(host, () => calibPlot(host, items));
    const F = frame(host, 280, { l: 44, r: 16, t: 10, b: 30 }, tr("Predicted against observed reception"));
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
    svg("text", { x: X(0) + 4, y: Y(1) + 10 }, s).textContent = tr("Observed");
    svg("text", { x: X(1), y: Y(0) - 7, "text-anchor": "end" }, s).textContent = tr("Predicted");
    items.forEach((c) => {
      const tip = `<b>${tr`Fitted ${pct(c.bin[0])}–${pct(c.bin[1])}`}</b>${row(tr("Fitted"), pct(c.predicted, 1))}${row(tr("Calibrated"), pct(c.calibrated, 1))}${row(tr("Observed"), pct(c.observed, 1))}${row(tr("Attempts"), compact(c.attempts))}`;
      if (c.calibrated != null) svg("line", { x1: X(c.predicted), x2: X(c.calibrated), y1: Y(c.observed), y2: Y(c.observed), stroke: "var(--axis)" }, s);
      for (const [p, color] of [[c.predicted, "--s2"], [c.calibrated, "--s1"]]) {
        if (p == null) continue;
        const dot = svg("circle", { cx: X(p), cy: Y(c.observed), r: 5, fill: `var(${color})`, stroke: "var(--surface)", "stroke-width": 1.5 }, s);
        bindTip(dot, () => tip);
      }
    });
    host.insertAdjacentHTML("afterbegin", tr('<div class="legend"><span><i class="sw-s2"></i>Fitted</span><span><i class="sw-s1"></i>Calibrated</span></div>'));
  }
  const LEARNED_FEATURES = {
    logd: tr("Distance"), terrain_loss: tr("Terrain diffraction"), h_rx: tr("Receiver height"),
    e_tx: tr("Transmitter effect"), b_rx: tr("Receiver effect"), te_tx: tr("Transmitter, same direction"),
    te_rx: tr("Receiver, same direction"), clh_tx: tr("Buildings at the transmitter: height"), clc_tx: tr("Buildings at the transmitter: cover"),
    clh_rx: tr("Buildings at the receiver: height"), clc_rx: tr("Buildings at the receiver: cover"),
    cl_cover: tr("Buildings along the path: cover"), cl_height: tr("Buildings along the path: height"),
    near_tx: tr("Obstruction within 1 km of the transmitter"), near_rx: tr("Obstruction within 1 km of the receiver"),
  };
  // report.learned (learn.py): out-of-fold scores, what the trees use, directions that lose or gain
  function learnedCard(host) {
    const L = D.learned;
    if (!L?.ok) {
      host.innerHTML = `<p class="muted">${esc(tr("The learned layer is not available in this snapshot."))}</p>`;
      return;
    }
    const cv = L.cv || {}, hand = D.wardrive?.learned || {};
    const when = L.trained ? new Date(L.trained * 1000).toLocaleString(locale, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "—";
    host.innerHTML = `<section class="kpis">${kpiHtml([
      [tr("Repeater links"), L.applied ? tr("applied") : tr("not applied"),
        L.applied ? tr`beats the physical model on links left out` : tr`does not beat the physical model on links left out`],
      [tr("Gain per link, left out"), `${fmtS(cv.gain_per_link, 3)} nat`, tr`log likelihood ${compact(cv.physical_ll)} → ${compact(cv.learned_ll)} over ${compact(cv.n_links)} links`],
      [tr("Heard links, mean SNR error"), cv.rmse_heard_physical === null || cv.rmse_heard_physical === undefined ? "—" : `${fmt(cv.rmse_heard_physical, 1)} → ${fmt(cv.rmse_heard_learned, 1)} dB`,
        tr`${compact(cv.n_heard)} links heard, physical → learned`],
      ...(cv.auc_learned === null || cv.auc_learned === undefined ? [] : [[tr("Heard pairs ranked above silent ones"),
        `${fmt(cv.auc_physical, 3)} → ${fmt(cv.auc_learned, 3)}`, tr`AUC over the pairs with counted attempts, left out, physical → learned`]]),
      [tr("Handhelds"), hand.applied ? tr("applied") : tr("waiting for wardriving"), tr`${L.rounds} trees, retrained ${when} · shadowing left ${fmt(L.tau, 1)} dB`],
      ...(cv.device ? [[tr("Street links (discoveries)"), cv.device.applied ? `${fmtS(cv.device.gain_per_link, 3)} nat` : tr("not learned"),
        tr`${compact(cv.device.n_links)} links from MeshMapper discoveries, held out by squares of ${fmt(cv.device.block_km, 1)} km`]] : []),
      ...(L.history ? [[tr("Link history"), tr`${L.history.days} days`, tr`${compact(L.history.links)} pairs, ${compact(L.history.heard)} heard, ${fmt(L.history.days_per_link, 1)} days each on average`]] : []),
    ])}</section><div class="grid2"><div><h3>${esc(tr("What the trees use"))}</h3><div id="ra-learned-imp"></div></div>
      <div><h3>${esc(tr("Directions that differ most"))}</h3><div id="ra-learned-sec"></div></div></div>`;
    const imp = (cv.importance || []).slice(0, 8);
    $("#ra-learned-imp").innerHTML = `<table class="data mini"><tbody>${imp.map(([k, v]) =>
      `<tr><td>${esc(LEARNED_FEATURES[k] || k)}</td><td class="num">${pct(v)}</td></tr>`).join("")}</tbody></table>`;
    table($("#ra-learned-sec"), [
      { key: "name", name: tr("Repeater"), html: (r) => esc(r.name || nameOf(r.pk)), sortv: (r) => (r.name || "").toLowerCase() },
      { key: "sector", name: tr("Toward"), html: (r) => COMPASS[r.sector] },
      { key: "db", name: tr("vs model"), num: true, html: (r) => `${fmtS(r.db, 1)} dB`,
        title: tr("Mean residual of the repeater's links in that direction, shrunk towards zero") },
    ], L.sectors || [], { sort: "db", onClick: openNode });
  }
  function radioView() {
    const R = D.radio, M = R && R.model;
    if (!M?.ok) {
      $("#ra-body").innerHTML = `<div class="card"><p class="muted">${tr`Radio model unavailable · ${esc(tr(M?.reason || "radio model unavailable"))}`}</p></div>`;
      return;
    }
    const ground = R.terrain, terrainCaption = $("#ra-terrain");
    if (ground?.status === "available") {
      terrainCaption.textContent = tr`Terrain available for ${compact(M.n_terrain_links)} fitted links (${compact(M.n_terrain_obstructed)} with estimated loss) · grid ${fmt(ground.step_km, 1)} km`;
      const source = document.createElement("a");
      source.href = ground.source;
      source.textContent = ground.dataset;
      terrainCaption.append(" · ", source);
    } else {
      terrainCaption.textContent = ground?.status === "invalid-grid" ? tr("Elevation cache invalid for this region.") :
        tr("No elevation grid is available. Predictions use distance and radio measurements.");
    }
    const comp = D.planner && D.planner.assumptions ? D.planner.assumptions.companion_offset_db : -10;
    const ci = M.exponent_ci || [null, null];
    $("#ra-kpis").innerHTML = kpiHtml([
      [tr("Path-loss exponent"), fmt(M.path_loss_exponent, 2), tr`90% interval ${fmt(ci[0], 2)}–${fmt(ci[1], 2)} · naive fit ${fmt(R.naive_exponent, 2)}`],
      [tr("Effective decode threshold"), fmt(R.decode_threshold, 1) + " dB", tr`datasheet ${fmt(R.datasheet_floor, 1)} dB at SF${D.meta.radio.sf}`],
      [tr("Shadowing / fading"), `${fmt(M.tau, 1)} / ${fmt(M.omega, 1)} dB`, tr("from link to link / from packet to packet")],
      [tr("Pairs never decoded"), compact(M.n_never_decoded), tr`${pct(M.blocked_expected / Math.max(1, M.n_never_decoded))} put down to blockage · ${compact(M.n_links)} links in all` +
        (M.n_implausible ? " · " + tr`${M.n_implausible} left out, stronger than free space allows: ${(M.implausible || []).slice(0, 3).map((x) => `${x.tx_name} → ${x.rx_name} (${tr`${fmt(x.snr_median, 0)} dB at ${fmt(x.d_km, 0)} km`})`).join(", ")}` : "")],
      [tr("Counted attempts"), compact(M.attempts), tr`${R.counting_observers} observers log every copy · ${pct(1 - M.failures / Math.max(1, M.attempts), 1)} decoded, most pairs being out of reach`],
      [tr("Median receiver noise"), fmt(R.noise_median_dbm, 0) + " dBm", tr`kTB + ${fmt(R.noise_figure_db, 0)} dB noise figure = ${fmt(R.thermal_dbm, 0)} dBm`],
    ]);
    const showSilent = $("#ra-silent");
    showSilent.checked = route.params.silent !== "0";
    const drawScatter = () => plScatter($("#ra-scatter"), R.scatter, M, D.signal.model, showSilent.checked);
    showSilent.onchange = () => { setParams({ silent: showSilent.checked ? "" : "0" }); drawScatter(); };
    drawScatter();
    const transmitters = D.nodes.filter((n) => n.region && n.tx_links > 0 && n.tx_index !== null).map((n) => ({ ...n, links: n.tx_links }));
    const best = Math.max(0, ...transmitters.map((t) => t.tx_index));
    const lds = []; for (let k = 0; k <= 60; k++) lds.push(-0.6 + (k * 2.4) / 60);
    const plSeries = [
        { name: tr("Best regional repeater ↔ average node"), values: lds.map((x) => RM.link(M, Math.pow(10, x), best, 0)), color: "var(--s3)" },
        { name: tr("Average node ↔ average node"), values: lds.map((x) => RM.link(M, Math.pow(10, x), 0, 0)), color: "var(--s1)" },
        { name: tr`Handheld (${fmtS(comp, 0)} dB) ↔ average node`, values: lds.map((x) => RM.link(M, Math.pow(10, x), comp, 0)), color: "var(--s2)" },
        { name: tr("Nothing in the way"), values: lds.map((x) => RM.open(M, Math.pow(10, x))), color: "var(--ink-2)" },
    ];
    $("#ra-plink-legend").innerHTML = plSeries.map((se) => `<span>${swatch(se.color)}${esc(se.name)}</span>`).join("");
    lineChart($("#ra-plink"), { x: lds, height: 260, yMin: 0, yMaxFixed: 1, fmtY: (v) => pct(v), fmtX: (x) => fmt(Math.pow(10, x), Math.pow(10, x) < 1 ? 1 : 0) + " km", series: plSeries });
    const hb = R.snr_hist.filter(([x]) => x >= -25 && x <= 25);
    histo($("#ra-hist"), hb, [
      { x: R.decode_threshold, label: tr`effective threshold ${fmt(R.decode_threshold, 1)} dB`, color: "var(--critical)", right: true },
      { x: R.datasheet_floor, label: tr`datasheet ${fmt(R.datasheet_floor, 0)} dB`, color: "var(--ink-2)", dash: "4 3", right: true },
      { x: R.sat_snr, label: tr`RSSI takes over above ${fmt(R.sat_snr, 0)} dB`, color: "var(--s2)", dash: "4 3" },
    ]);
    learnedCard($("#ra-learned"));
    if (R.calibration.length) calibPlot($("#ra-calib"), R.calibration);
    else $("#ra-calib").innerHTML = tr('<p class="muted">No receiver logs every copy it hears: nothing to check against.</p>');
    const rv = R.receivers.filter((r) => r.noise_basis === "rssi" && r.desense_db !== null).sort((a, b) => b.desense_db - a.desense_db).slice(0, 30)
      .map((r) => ({ label: r.name + (r.region ? " ●" : ""), v: r.desense_db, tip: row(tr("Noise floor"), fmt(r.noise_dbm, 1) + " dBm") + row(tr("Daily swing"), fmt(r.noise_swing_db, 1) + " dB") + row(tr("Receptions"), compact(r.n)) }));
    if (rv.length) dotCI($("#ra-noise"), rv, { name: tr("Above thermal + NF"), unit: " dB" });
    else $("#ra-noise").innerHTML = tr('<p class="muted">No receiver reports a usable RSSI.</p>');
    const dn = R.diurnal.map((v) => (v === null ? null : v));
    const dv = dn.filter((v) => v !== null);
    if (dv.length >= 6) lineChart($("#ra-diurnal"), { x: dn.map((_, h) => h), series: [{ name: tr("Noise vs own floor"), values: dn, color: "var(--s1)" }], fmtX: (h) => String(h).padStart(2, "0") + ":00", fmtY: (v) => fmtS(v, 1) + " dB", yMin: Math.min(-1, ...dv) - 0.2, yMaxFixed: Math.max(1, ...dv) + 0.2, height: 170 });
    else $("#ra-diurnal").innerHTML = tr('<p class="muted">Not enough receivers with an hourly noise floor.</p>');
    $("#ra-offband").textContent = R.off_band.length
      ? tr`Other radio profiles are reported by ${R.off_band.map((o) => `${o.name} (${o.radio || "?"})`).join(", ")}. The analysis retains compatible receptions (SF${D.meta.radio.sf}, ${fmt(D.meta.radio.bw_khz, 1)} kHz).`
      : "";
    table($("#ra-recv"), [
      { key: "name", name: tr("Observer"), html: (r) => `<b>${esc(r.name)}</b>${r.region ? tr('<span class="tag">in region</span>') : ""}<div class="mono">${esc(r.model || "")}</div>`, sortv: (r) => r.name.toLowerCase() },
      { key: "n", name: tr("Receptions"), num: true, html: (r) => compact(r.n) },
      { key: "rssi_semantics", name: tr("RSSI reads"), html: (r) => `${esc(r.rssi_semantics)} <span class="muted">(${esc(tr(r.semantics_basis))}${r.slope !== null ? tr`, slope ${fmt(r.slope, 2)}` : ""})</span>`, title: tr("signal: power of the packet itself (rises 1 dB per dB of SNR at low SNR); total: everything in the channel") },
      { key: "noise_dbm", name: tr("Noise floor"), num: true, html: (r) => (r.noise_dbm === null ? "—" : `${fmt(r.noise_dbm, 1)} dBm${r.noise_basis !== "rssi" ? ` <span class="muted">(${esc(tr(r.noise_basis))})</span>` : ""}`) },
      { key: "desense_db", name: tr("Desense"), num: true, html: (r) => (r.desense_db === null ? "—" : fmtS(r.desense_db, 1) + " dB"), title: tr("Noise floor above kTB + noise figure: local interference, a noisy power supply, a poor filter") },
      { key: "noise_swing_db", name: tr("Daily swing"), num: true, html: (r) => (r.noise_swing_db === null ? "—" : fmt(r.noise_swing_db, 1) + " dB") },
      { key: "sat_share", name: tr("SNR pinned"), num: true, html: (r) => pct(r.sat_share), title: tr`Share of receptions above ${R.sat_snr} dB SNR, where the RSSI replaces the saturated SNR estimate` },
      { key: "rx_index", name: tr("Receive effect"), num: true, html: (r) => (r.rx_index === null ? "—" : `${fmtS(r.rx_index, 1)} ±${fmt(1.96 * r.rx_se, 1)} dB`), title: tr("dB of SNR it adds to every link vs an average receiver, from the censored model") },
      { key: "availability", name: tr("Availability"), num: true, html: (r) => (r.availability === null ? "—" : pct(r.availability)), title: tr("Share of copies it should decode that it logs: collisions, its own transmissions, upload gaps") },
      { key: "dup_share", name: tr("Logs every copy"), html: (r) => (r.counts_attempts ? tr`yes <span class="muted">(${pct(r.dup_share)})</span>` : tr`<span class="muted">no (${pct(r.dup_share)})</span>`), sortv: (r) => r.dup_share, title: tr("Observers that keep every copy of a flood let the model count failed attempts") },
    ], R.receivers.map((r) => ({ ...r, pk: r.id })), { sort: "n" });
    table($("#ra-tx"), [
      { key: "name", name: tr("Repeater"), html: (r) => `<b>${esc(r.name)}</b>`, sortv: (r) => r.name.toLowerCase() },
      { key: "tx_index", name: tr("Transmit effect"), num: true, html: (r) => `${fmtS(r.tx_index, 1)} ±${fmt(1.96 * r.tx_se, 1)} dB` },
      { key: "links", name: tr("Links"), num: true },
      { key: "range50_km", name: tr("Range, 50%"), num: true, html: (r) => fmt(r.range50_km, 1) + " km", title: tr("Distance at which a link to an average node works with probability 50%") },
      { key: "range90_km", name: tr("Range, 90%"), num: true, html: (r) => fmt(r.range90_km, 1) + " km", title: tr("Short: even at 1 km a building or hill is in the way of about one path in ten") },
      { key: "handheld50_km", name: tr("Handheld, 50%"), num: true, html: (r) => fmt(r.handheld50_km, 1) + " km", title: tr`Same for a handheld at street level (${fmtS(comp, 0)} dB)` },
    ], transmitters, { sort: "range50_km", onClick: openNode });
  }
