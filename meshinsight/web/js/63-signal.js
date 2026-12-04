  // -------------------------------------------------------------------- signal
  function signalView() {
    const m = D.signal.model;
    const sk = D.signal.samples_by_kind || {};
    $("#sig-kpis").innerHTML = [
      [tr("Links in the model"), fmt(m.n_links, 0), tr`${fmt(D.signal.links_by_kind.obs || 0, 0)} observer · ${fmt(D.signal.links_by_kind.discover || 0, 0)} discovery · ${fmt(D.signal.links_by_kind.trace || 0, 0)} trace`],
      [tr("Repeater-measured samples"), fmt((sk.discover || 0) + (sk.trace || 0), 0), tr("SNR written by repeaters into DISCOVER_RESP / TRACE packets")],
      [tr("Explained variance"), m.ok ? pct(m.r2) : "—", tr`residual σ ${fmt(m.sigma, 1)} dB`],
      [tr("Distance slope"), m.ok ? fmt(m.beta, 1) + tr(" dB/decade") : "—", tr("flattened by survivorship: links below the floor are never decoded")],
    ].map(([a, b, n]) => kpiHtml([[a, b, n]])).join("");
    const reg = D.nodes.filter((n) => n.region);
    const fl = D.meta.radio.snr_floor;
    const db = reg.filter((n) => n.naive_snr !== null && n.radio_margin_db !== null && n.naive_n >= 3)
      .map((n) => ({ pk: n.pk, label: n.name, a: n.naive_snr - fl, b: n.radio_margin_db, tip: row(tr("Observer bias"), fmtS(n.observer_bias, 1) + " dB") + row(tr("Samples"), n.naive_n) }))
      .sort((x, y) => y.b - x.b);
    if (db.length) dumbbell($("#sig-dumbbell"), db, { aName: tr("Margin at observers (naive)"), bName: tr("Debiased margin @5 km") });
    else $("#sig-dumbbell").innerHTML = tr('<p class="muted">Not enough data.</p>');
    const obs = D.observers.filter((o) => o.rx_index !== null).sort((a, b) => b.rx_index - a.rx_index).slice(0, 30)
      .map((o) => ({ label: o.name + (o.region ? " ●" : ""), v: o.rx_index, se: o.rx_se, tip: row(tr("Median SNR it reports"), fmt(o.median_snr, 1) + " dB") + row(tr("Observations"), compact(o.observations)) }));
    if (obs.length) dotCI($("#sig-obs"), obs, { name: tr("Receiver bias"), unit: " dB" });
    const tx = reg.filter((n) => n.tx_index !== null && n.tx_links >= 1).sort((a, b) => b.tx_index - a.tx_index)
      .map((n) => ({ pk: n.pk, label: n.name, v: n.tx_index, se: n.tx_se, tip: row(tr("Links"), n.tx_links) }));
    if (tx.length) dotCI($("#sig-tx"), tx, { name: tr("Transmit index"), unit: " dB" });
    else $("#sig-tx").innerHTML = tr('<p class="muted">Not enough data.</p>');
    if (D.signal.scatter.length) scatter($("#sig-scatter"), D.signal.scatter, m);
    const loo = (D.signal.loo.items || []).filter((x) => x.naive_snr_delta !== null || x.rf_delta_db !== null);
    if (loo.length) grouped($("#sig-loo"), loo.map((x) => ({ label: x.name || x.observer.slice(0, 8), a: x.naive_snr_delta, b: x.rf_delta_db, tip: row(tr("Repeaters losing 'up'"), x.repeaters_degraded) + row(tr("Liveness pillar Δ"), fmtS(x.liveness_delta, 1)) })), [tr("Naive observer-SNR median"), tr("Debiased margin (weighted median)")]);
  }
