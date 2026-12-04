  // ----------------------------------------------------------------- observers
  function observersView() {
    const loo = new Map((D.signal.loo.items || []).map((x) => [x.observer, x]));
    const rows = D.observers.map((o) => ({ ...o, pk: o.id, ld: (loo.get(o.id) || {}).liveness_delta ?? null, deg: (loo.get(o.id) || {}).repeaters_degraded ?? null }));
    table($("#obs-table"), [
      { key: "name", name: tr("Observer"), html: (r) => `<b>${esc(r.name)}</b>${r.region ? tr('<span class="tag">in region</span>') : ""}<div class="mono">${esc(r.iata || "")} · ${esc((r.firmware || "").slice(0, 32))}</div>`, sortv: (r) => r.name.toLowerCase() },
      { key: "observations", name: tr("Observations"), num: true, html: (r) => compact(r.observations) },
      { key: "unique_packets", name: tr("Only it saw"), num: true, html: (r) => compact(r.unique_packets), title: tr("Packets no other observer captured") },
      { key: "region_evidence", name: tr("Regional relay evidence"), num: true, html: (r) => compact(r.region_evidence) },
      { key: "unique_region_evidence", name: tr("Unique evidence"), num: true, html: (r) => compact(r.unique_region_evidence) },
      { key: "deg", name: tr("Repeaters relying on it"), num: true, html: (r) => (r.deg === null ? "—" : r.deg), title: tr("Repeaters that would lose 'up' status without this observer") },
      { key: "median_snr", name: tr("Median SNR"), num: true, html: (r) => (r.median_snr === null ? "—" : fmt(r.median_snr, 1) + " dB") },
      { key: "rx_index", name: tr("Receiver bias"), num: true, html: (r) => (r.rx_index === null ? "—" : `${fmtS(r.rx_index, 1)} ±${fmt(1.96 * r.rx_se, 1)} dB`) },
      { key: "noise_floor", name: tr("Noise floor"), num: true, html: (r) => (r.noise_floor === null || r.noise_floor === undefined ? "—" : fmt(r.noise_floor, 0) + " dBm") },
      { key: "last_seen_h", name: tr("Last packet"), num: true, html: (r) => ago(r.last_seen_h) },
    ], rows, { sort: "region_evidence", key: "pk" });
  }
