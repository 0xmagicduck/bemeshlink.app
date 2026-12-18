  // Public evidence dashboard; prospective scores never fall back to in-sample fits.
  function assuranceView() {
    const v = D.validation, host = $("#assurance-body");
    if (!v) { host.textContent = tr("Validation unavailable in this snapshot."); return; }
    const empty = v.reason === "no-frozen-grid" ? tr("No coverage map is available to freeze yet.")
      : tr("Waiting for future wardriving probes. No accuracy claim is available yet.");
    const scoreTable = (rows) => `<div class="tscroll"><table class="data"><thead><tr>${[tr("Campaign / posture"), tr("Pings"), tr("Effective pings"), "Brier", "Log-loss", "AUC", "ECE"].map((s) => `<th>${s}</th>`).join("")}</tr></thead><tbody>${rows.map(([label, m]) => `<tr><td>${esc(label)}</td><td>${m.n}</td><td>${fmt(m.n_effective, 1)}</td>${[m.brier, m.log_loss, m.auc, m.ece].map((x) => `<td>${x == null ? "—" : fmt(x, 3)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
    host.innerHTML = `<p class="cap">${tr("Only probes sent after the frozen coverage map was computed are scored. Campaigns are UTC days; empty postures have no measured validation.")}</p>${!v.ok ? `<p>${empty}</p>` : ""}${scoreTable([[tr("All prospective probes"), v.overall], [tr("Street"), v.by_device.street], [tr("Window"), v.by_device.window], [tr("Roof"), v.by_device.roof], ...v.campaigns.map((c) => [c.day, c])])}<h3>${tr("Reliability and sample sizes")}</h3><div id="assurance-reliability"></div><h3>${tr("Distance to nearest main-mesh repeater")}</h3>${scoreTable(v.by_distance.map((m) => [m.km[1] == null ? `${m.km[0]}+ km` : `${m.km[0]}–${m.km[1]} km`, m]))}<p class="cap">${tr("Grid probabilities are spatially quantized. Counts are deduplicated by contributor, 100 m square and UTC day. Confidence intervals are descriptive; nearby probes can remain correlated.")}</p>`;
    const rel = $("#assurance-reliability");
    const bins = v.overall.reliability;
    if (bins.length) {
      assuranceReliability(rel, bins);
      rel.insertAdjacentHTML("beforeend", `<div class="tscroll"><table class="data"><thead><tr><th>${tr("Predicted")}</th><th>${tr("Observed")}</th><th>${tr("Pings")}</th><th>${tr("Effective pings")}</th><th>${tr("95% interval")}</th></tr></thead><tbody>${bins.map((b) => `<tr><td>${pct(b.bin[0])}–${pct(b.bin[1])}</td><td>${pct(b.observed)}</td><td>${b.n}</td><td>${fmt(b.n_effective, 1)}</td><td>${b.ci95.map((x) => pct(x, 1)).join("–")}</td></tr>`).join("")}</tbody></table></div>`);
    }
    const dl = D.delivery, air = D.airtime_accounting, margins = D.link_margins;
    $("#assurance-delivery").innerHTML = `<p class="cap">${tr("PDR is conditional on another observer witnessing the transmission and on receiver activity. Transmissions missed by every observer are unknown. Receiver redundancy does not imply independent paths.")}</p><div class="tscroll" tabindex="0" role="region" aria-label="${tr("Delivery and redundancy")}"><table class="data"><thead><tr>${[tr("Link"), tr("Attempts"), "PDR", tr("95% interval")].map((x) => `<th>${x}</th>`).join("")}</tr></thead><tbody>${(dl?.links || []).slice(0, 200).map((l) => `<tr><td>${esc(nameOf(l.tx))} → ${esc(nameOf(l.rx))}</td><td>${l.attempts}</td><td>${pct(l.pdr)}</td><td>${l.ci95.map((x) => pct(x, 1)).join("–")}</td></tr>`).join("")}</tbody></table></div><p class="cap">${tr("Up to 200 links shown; the API exposes all links and emitter aggregates.")}</p>`;
    $("#assurance-margin").innerHTML = `<p>${tr("Received SNR minus the configured spreading-factor threshold; successfully received packets only.")} ${fmt(margins?.threshold_db, 1)} dB</p><div class="tscroll" tabindex="0" role="region" aria-label="${tr("Measured link margins")}"><table class="data"><thead><tr><th>${tr("Link")}</th><th>${tr("Median margin")}</th><th>${tr("Lower decile")}</th><th>${tr("Receptions")}</th></tr></thead><tbody>${(margins?.links || []).slice(0, 200).map((l) => `<tr><td>${esc(nameOf(l.tx))} → ${esc(nameOf(l.rx))}</td><td>${fmt(l.median_db, 1)} dB</td><td>${fmt(l.p10_db, 1)} dB</td><td>${l.n}</td></tr>`).join("")}</tbody></table></div>`;
    $("#assurance-airtime").innerHTML = `<p>${tr("Observed lower bound, including relays. Unseen transmissions are missing.")}</p><div class="assurance-totals">${row(tr("Floods"), air?.floods || 0)}${row(tr("Total airtime"), fmt(air?.total_s, 1) + " s")}${row(tr("Mean airtime per flood"), fmt(air?.mean_flood_s, 3) + " s")}${row(tr("Relay overhead share"), air?.relay_share == null ? "—" : pct(air.relay_share))}${row(tr("Sub-band"), esc(air?.subband || "—"))}</div><p class="cap">${tr("Per-repeater duty and packet-type costs are available in the airtime_accounting API section. Relay overhead is separate from application traffic.")}</p>`;
    assuranceDetails();
  }
  function assuranceDetails() {
    const deliveryHost = $("#assurance-delivery"), airHost = $("#assurance-airtime");
    deliveryHost.insertAdjacentHTML("beforeend", `<details><summary>${tr("Emitter delivery and receiver redundancy")}</summary><div class="tscroll"><table class="data"><thead><tr><th>${tr("Repeater")}</th><th>PDR</th><th>${tr("Receivers")}</th></tr></thead><tbody>${(D.delivery?.emitters || []).slice(0, 200).map((e) => `<tr><td>${esc(nameOf(e.tx))}</td><td>${pct(e.pdr, 1)}</td><td>${e.redundancy_receivers} / ${e.receivers}</td></tr>`).join("")}</tbody></table></div></details>`);
    airHost.insertAdjacentHTML("beforeend", `<details><summary>${tr("Duty cycle by repeater")}</summary><div class="tscroll"><table class="data"><thead><tr><th>${tr("Repeater")}</th><th>${tr("Sub-band")}</th><th>${tr("Last hour")}</th><th>${tr("Analysis window")}</th></tr></thead><tbody>${(D.airtime_accounting?.repeaters || []).slice(0, 200).map((n) => `<tr><td>${esc(nameOf(n.pk))}</td><td>${esc(n.subband)}</td><td>${pct(n.duty_1h, 2)}</td><td>${pct(n.duty_window, 2)}</td></tr>`).join("")}</tbody></table></div></details>`);
  }
  function assuranceReliability(host, bins) {
    responsive(host, () => assuranceReliability(host, bins));
    const F = frame(host, 280, { l: 44, r: 16, t: 12, b: 30 }, tr("Predicted against observed reception"));
    const { s, m, iw, ih } = F;
    const X = lin(0, 1, m.l, m.l + iw), Y = lin(0, 1, m.t + ih, m.t);
    for (const t of [0, .25, .5, .75, 1]) {
      svg("line", { x1: X(0), x2: X(1), y1: Y(t), y2: Y(t), stroke: "var(--grid)" }, s);
      svg("text", { x: m.l - 6, y: Y(t) + 4, "text-anchor": "end" }, s).textContent = pct(t);
      svg("text", { x: X(t), y: F.H - 10, "text-anchor": "middle" }, s).textContent = pct(t);
    }
    svg("line", { x1: X(0), x2: X(1), y1: Y(0), y2: Y(1), stroke: "var(--ink-2)", "stroke-dasharray": "4 3" }, s);
    for (const b of bins) {
      svg("line", { x1: X(b.predicted), x2: X(b.predicted), y1: Y(b.ci95[0]), y2: Y(b.ci95[1]), stroke: "var(--s1)" }, s);
      const dot = svg("circle", { cx: X(b.predicted), cy: Y(b.observed), r: 5, fill: "var(--s1)" }, s);
      bindTip(dot, () => `${row(tr("Predicted"), pct(b.predicted, 1))}${row(tr("Observed"), pct(b.observed, 1))}${row(tr("Pings"), b.n)}${row(tr("Effective pings"), fmt(b.n_effective, 1))}`);
    }
    svg("text", { x: X(0) + 5, y: Y(1) + 12 }, s).textContent = tr("Observed");
    svg("text", { x: X(1), y: Y(0) - 7, "text-anchor": "end" }, s).textContent = tr("Predicted");
  }
