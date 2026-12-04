  // ------------------------------------------------------------------- traffic
  function trafficView() {
    const t = D.traffic;
    const fx = (ts, long) => new Date(ts * 1000).toLocaleString(locale, long ? { weekday: "short", hour: "2-digit", minute: "2-digit" } : { hour: "2-digit", minute: "2-digit" });
    const base = t.baseline_region_relays && t.baseline_region_relays.some((v) => v !== null) ? t.baseline_region_relays : null;
    lineChart($("#tr-relays"), { x: t.hours, series: [{ name: tr("Regional relays"), values: t.series.region_relays, color: "var(--s1)", area: true }], band: base, bandName: tr("Same hour, previous days"), fmtX: fx });
    $("#tr-relays-legend").innerHTML = base ? tr('<span><i class="sw-s1"></i>This window</span><span><i class="sw-ink-2"></i>Median of the same hour on previous days (dashed)</span>') : "";
    lineChart($("#tr-air"), { x: t.hours, series: [{ name: tr("Airtime"), values: t.series.region_airtime_s, color: "var(--s1)", area: true }], fmtX: fx, fmtY: (v) => fmt(v, 0) + " s", height: 180 });
    lineChart($("#tr-net"), { x: t.hours, series: [{ name: tr("Unique packets"), values: t.series.network_packets, color: "var(--s1)", area: true }], fmtX: fx, height: 180 });
    barsH($("#tr-types"), Object.entries(t.type_mix).map(([k, v]) => ({ label: k, value: v })), { unit: tr("Packets") });
    columns($("#tr-hops"), Object.entries(t.hops_hist).map(([k, v]) => ({ label: k === "20" ? "20+" : k, value: v })), { xName: tr("Hops"), unit: tr("Floods") });
    const hs = t.hash_size_mix;
    segBar($("#tr-hash"), [["1", tr("1-byte path hashes"), "var(--s2)"], ["2", tr("2-byte"), "var(--s1)"], ["3", tr("3-byte"), "var(--s3)"]].filter(([k]) => hs[k]).map(([k, l, c]) => ({ label: l, value: hs[k], color: c })));
    columns($("#tr-fan"), Object.entries(t.fanout_hist).map(([k, v]) => ({ label: k, value: v })), { xName: tr("Transmissions per flood:"), unit: tr("Floods") });
    $("#tr-notes").innerHTML = tr`Median fan-out ${fmt(t.median_fanout, 0)} observed transmissions per flood; median flood path ${fmt(t.median_hops, 0)} hops (p90 ${fmt(t.p90_hops, 0)}); ${pct(t.relayed_share)} of ${compact(t.region_floods)} regional floods were relayed at least once. Baseline: ${esc(tr(t.baseline_kind))}.`;
  }
