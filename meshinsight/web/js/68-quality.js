  // ------------------------------------------------------------------- quality
  function qualityView() {
    const q = D.quality;
    const amb = q.ambiguous_share_by_hash_size || {}, cnt = q.transmissions_by_hash_size || {};
    barsH($("#q-amb"), Object.keys(cnt).filter((k) => k !== "4").map((k) => ({ label: tr`${k}-byte hops`, value: (amb[k] || 0) * 100, tip: row(tr("Transmissions"), compact(cnt[k])) })), { fmt: (v) => fmt(v, 1) + "%", unit: tr("Ambiguous (several candidates)"), labelW: 100 });
    $("#q-kpis").innerHTML = [
      [tr("Single-candidate hops"), pct(q.share_single_candidate)], [tr("Resolved with ≥90% posterior"), pct(q.share_confident)], [tr("Mean posterior"), fmt(q.mean_posterior, 3)],
      [tr("Other radio settings"), compact(D.meta.receptions_excluded?.off_preset ?? 0)],
      [tr("Local transmissions excluded"), compact(D.meta.receptions_excluded?.tx ?? 0)],
    ].map(([a, b]) => `<div class="card kpi"><div class="k">${esc(a)}</div><div class="v">${esc(b)}</div></div>`).join("");
    table($("#q-sources"), [
      { key: "source", name: tr("Source") }, { key: "packets", name: tr("Packets"), num: true, html: (r) => compact(r.packets) },
      { key: "observations", name: tr("Observations"), num: true, html: (r) => compact(r.observations) },
      { key: "decode_errors", name: tr("Decode errors"), num: true }, { key: "hash_mismatch", name: tr("Hash mismatches"), num: true, title: tr("Packet hash recomputed locally differs from the server's") },
    ], D.meta.sources, { key: "source" });
    const C = D.collisions;
    $("#q-coll-cap").textContent = tr`${C.region_relays_sharing_1byte}/${C.region_relays} regional repeaters share their 1-byte hash, ${C.region_relays_sharing_2byte} share their 2-byte hash with a relay-capable node within ${D.meta.region.radius_km + 25} km.`;
    table($("#q-coll"), [
      { key: "bytes", name: tr("Hash"), html: (r) => tr`${r.bytes} B` }, { key: "prefix", name: tr("Prefix"), html: (r) => `<span class="mono">${esc(r.prefix.toUpperCase())}</span>` },
      { key: "a", name: tr("Node A"), open: true, html: (r) => esc(nameOf(r.a)), sortv: (r) => nameOf(r.a) }, { key: "b", name: tr("Node B"), html: (r) => esc(nameOf(r.b)), sortv: (r) => nameOf(r.b) },
      { key: "d", name: tr("Distance"), num: true, html: (r) => (r.d === null ? "—" : fmt(r.d, 1) + " km") },
      { key: "risk", name: tr("Risk"), html: (r) => `<span class="pill">${dot(r.risk === "high" ? "--serious" : r.risk === "medium" ? "--warning" : "--idle")}${esc(({ high: tr("High"), medium: tr("Medium"), low: tr("Low") })[r.risk] || r.risk)}</span>` },
    ], C.pairs.map((p, i) => ({ ...p, k: i })), { sort: "bytes", key: "a", onClick: openNode });
    const CK = D.clock, cs = CK.summary || {};
    $("#q-clock-cap").textContent = tr`${cs.ok || 0} ok · ${cs.drift || 0} drifting · ${cs.wrong || 0} wrong · ${cs.reset || 0} reset at a reboot · ${cs.unset || 0} never set, over the regional repeaters that sent a signed advert in the last ${fmt(CK.days, 0)} days.`;
    table($("#q-clock"), [
      { key: "name", name: tr("Repeater"), html: (r) => esc(r.name), sortv: (r) => r.name.toLowerCase() },
      { key: "category", name: tr("Clock"), html: (r) => clockCell(r), sortv: (r) => ["ok", "drift", "reset", "wrong", "unset"].indexOf(r.category) },
      { key: "offset_s", name: tr("Offset now"), num: true, html: (r) => esc(fmtOffset(r.offset_s)), sortv: (r) => Math.abs(r.offset_s), title: tr("Median of the last adverts since the clock last changed (+ = ahead)") },
      { key: "last_advert_h", name: tr("Last advert"), num: true, html: (r) => ago(r.last_advert_h) },
      { key: "drift_s_day", name: tr("Drift"), num: true, html: (r) => (r.drift_s_day === null ? "—" : fmtS(r.drift_s_day, 1) + tr(" s/d")), sortv: (r) => (r.drift_s_day === null ? null : Math.abs(r.drift_s_day)) },
      { key: "reboots", name: tr("Reboots 7 d"), num: true, html: (r) => (r.reboots ? `${r.reboots} <span class="muted">(${tr`${ago(r.last_reboot_h)} ago`})</span>` : "0"), title: tr("Clock resets seen in its adverts: only nodes without a battery-backed RTC show them") },
      { key: "uptime_h", name: tr("Uptime"), num: true, html: (r) => (r.uptime_h === null ? "—" : ago(r.uptime_h)), title: tr("Clocks that were never set count from the firmware epoch: the offset gives the uptime at the last advert") },
      { key: "adverts", name: tr("Adverts"), num: true },
    ], CK.nodes, { sort: "category", onClick: openNode });
    prefixOverview();
    resolverCards();
  }
  // the built-in validation (2-3 byte hops truncated to 1 byte) and the learned distance prior
  function resolverCards() {
    const V = D.quality.validation, M = D.models?.resolver;
    if (!V || !V.ok) {
      $("#q-val-cap").textContent = tr("No packet in this window has every hop on a 2- or 3-byte hash with a single candidate, so the check could not run.");
      $("#q-val").innerHTML = "";
      $("#q-rel").innerHTML = "";
    } else {
      $("#q-val-cap").textContent = tr`${fmt(V.packets, 0)} packets whose ${fmt(V.hops, 0)} hops are known for sure (2- or 3-byte hashes, one candidate each) are cut back to 1 byte and resolved again, without their own share of the link memory. ${pct(V.ambiguous_share)} of those hops then match several repeaters.`;
      $("#q-val").innerHTML = [
        [tr("Right repeater, joint path"), pct(V.accuracy_map, 1)],
        [tr("Version 1 prior, no memory"), pct(V.accuracy_legacy, 1)],
        [tr("Mean confidence"), pct(V.mean_confidence, 1)],
        [tr("Calibration error (ECE)"), pct(V.ece, 1)],
      ].map(([a, b]) => `<div><span>${esc(a)}</span><b>${esc(b)}</b></div>`).join("");
      const R = V.reliability.filter((b) => b.n >= 5);
      lineChart($("#q-rel"), {
        x: R.map((b) => b.confidence), height: 180, yMin: 0, yMaxFixed: 1, fmtY: (v) => pct(v), fmtX: (v) => pct(v),
        series: [{ name: tr("Share right"), values: R.map((b) => b.accuracy), color: cssv("--s1") }],
        band: R.map((b) => b.confidence), bandName: tr("Perfect calibration"),
        extra: (k) => row(tr("Hops"), fmt(R[k].n, 0)),
        label: tr`Reliability: share of hops resolved right against the confidence given, ${R.length} confidence classes.`,
      });
    }
    if (!M) { $("#q-prior").innerHTML = emptyNote(tr("No learned prior in this snapshot.")); return; }
    const P = M.prior, L = M.legacy, mids = P.mids_km;
    const norm = (vals) => vals.map((v) => v / vals[0]);
    $("#q-prior-cap").textContent = P.source === "learned"
      ? tr`Learned from ${fmt(M.learned_from.linked_pairs, 0)} links between ${fmt(M.learned_from.active_located, 0)} located nodes, seen on unambiguous hops only. A node without a position counts as ${pct(P.kbar / P.values[0], 1)} of a next-door neighbour (it was ${pct(L.kbar / L.values[0], 0)} in version 1). Relays absent from the directory: ${pct(M.p_unk, 1)}. Room servers relay ${pct(M.role_w["3"] ?? 1, 0)} as often as repeaters.`
      : tr("Too few unambiguous links in this window: the version 1 prior is used.");
    lineChart($("#q-prior"), {
      x: mids.map((_, i) => i), height: 200, yMin: 0, yMaxFixed: 1, fmtY: (v) => pct(v), fmtX: (i) => `${fmt(mids[Math.round(i)], mids[Math.round(i)] < 1 ? 2 : 0)} km`,
      series: [{ name: tr("Learned, relative to 0 km"), values: norm(P.values), color: cssv("--s1") }],
      band: norm(L.values), bandName: tr("Version 1"),
      label: tr("Plausibility of a radio link against distance, learned and version 1, relative to two nodes side by side."),
    });
  }
