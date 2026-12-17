  // ----------------------------------------------------------- packet explorer
  // packets.json (about 200 KB) is fetched the first time the view or a repeater's packets open.
  // Each packet carries its propagation tree as the resolver sees it: per transmission the hash,
  // the repeater on the most probable joint path, its confidence and the runner-up.
  let PACKETS = null, packetsLoaded = null;      // the promise, and its result once it arrived (search)
  const loadPackets = () => (PACKETS ||= fetch("packets.json", { cache: "no-cache" }).then((r) => (r.ok ? r.json() : null)).catch(() => null)
    .then((P) => (packetsLoaded = P)));
  let packetMap = null, packetLayer = null, packetTimer = null, packetList = null;
  const PACKET_TYPE = {
    ADVERT: tr("Advert"), GRP_TXT: tr("Channel message"), GRP_DATA: tr("Channel data"), TXT_MSG: tr("Direct message"),
    ACK: tr("Acknowledgement"), PATH: tr("Path return"), REQ: tr("Request"), RESPONSE: tr("Response"),
    ANON_REQ: tr("Anonymous request"), TRACE: tr("Trace"), CONTROL: tr("Control"), MULTIPART: tr("Multipart"), RAW_CUSTOM: tr("Custom"),
  };
  const packetType = (t) => PACKET_TYPE[t] || t;
  const pNode = (P, i) => (i === null || i === undefined ? null : { pk: P.nodes[i][0], name: P.nodes[i][1], lat: P.nodes[i][2], lon: P.nodes[i][3] });
  const pObs = (P, i) => ({ id: P.observers[i][0], name: P.observers[i][1], lat: P.observers[i][2], lon: P.observers[i][3] });
  const clockTime = (t) => new Date(t * 1000).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const clockDay = (t) => new Date(t * 1000).toLocaleString(locale, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });
  function packetDepths(p) {
    const depth = [];
    p.tx.forEach((t) => depth.push(t[0] >= 0 ? depth[t[0]] + 1 : 1));
    return depth;
  }
  function packetRow(P, p) {
    const depth = packetDepths(p);
    const named = p.tx.filter((t) => t[2] !== null);
    return {
      pk: p.h, h: p.h, t: p.t, type: p.type, route: p.route, origin: pNode(P, p.o), hops: depth.length ? Math.max(...depth) : 0,
      tx: p.tx.length, rx: p.nobs, hs: p.hs,
      conf: named.length ? Math.min(...named.map((t) => t[3])) / 100 : null,
    };
  }
  // a repeater took part: it sent the packet, or the joint path puts it on a transmission
  const packetHas = (P, p, pk) => [p.o, ...p.tx.map((t) => t[2])].some((i) => i !== null && i !== undefined && P.nodes[i][0] === pk);
  function packetMatches(P, p, q) {
    if (!q) return true;
    if (p.h.startsWith(q)) return true;
    return [p.o, ...p.tx.map((t) => t[2])].some((i) => {
      if (i === null || i === undefined) return false;
      return P.nodes[i][0].startsWith(q) || searchKey(P.nodes[i][1]).includes(q);
    });
  }
  async function packetsView() {
    const P = await loadPackets();
    if (!P || !P.packets) {
      $("#pk-cap").textContent = tr("The packet list is not available in this snapshot.");
      $("#pk-list").innerHTML = "";
      $("#pk-detail-card").hidden = true;
      return;
    }
    const types = [...new Set(P.packets.map((p) => p.type))].sort((a, b) => packetType(a).localeCompare(packetType(b), locale));
    const select = $("#pk-type"), input = $("#pk-node");
    select.innerHTML = `<option value="">${esc(tr("All types"))}</option>` + types.map((t) => `<option value="${esc(t)}">${esc(packetType(t))}</option>`).join("");
    select.value = types.includes(route.params.type) ? route.params.type : "";
    input.value = route.params.q || "";
    const rows = () => {
      const q = searchKey(input.value.trim());
      return P.packets.filter((p) => (!select.value || p.type === select.value) && packetMatches(P, p, q)).map((p) => packetRow(P, p));
    };
    const covered = P.packets.length ? Math.max(60, P.generated - P.packets[P.packets.length - 1].t) : 60;
    $("#pk-cap").textContent = tr`The ${P.count} latest packets that touched the region, over the last ${span(covered)}. Traces are always kept, adverts make up at most a third. Each hop shows the repeater on the most probable path, its confidence and the runner-up.`;
    packetList = table($("#pk-list"), [
      { key: "t", name: tr("Time"), html: (r) => `<span class="mono">${esc(clockTime(r.t))}</span>` },
      { key: "type", name: tr("Type"), html: (r) => `${esc(packetType(r.type))}<div class="mono muted">${esc(r.route === "direct" ? tr("direct") : tr("flood"))} · ${esc(r.h.slice(0, 8))}</div>`, sortv: (r) => packetType(r.type) },
      { key: "origin", name: tr("Sent by"), html: (r) => (r.origin ? esc(r.origin.name) : `<span class="muted">${esc(tr("not stated"))}</span>`), sortv: (r) => (r.origin ? r.origin.name.toLowerCase() : "") },
      { key: "hops", name: tr("Hops"), num: true },
      { key: "rx", name: tr("Receptions"), num: true },
      { key: "hs", name: tr("Hash"), num: true, html: (r) => tr`${r.hs} B`, title: tr("Bytes of each repeater's key written in the path") },
      { key: "conf", name: tr("Weakest hop"), num: true, html: (r) => (r.conf === null ? "—" : pct(r.conf)), title: tr("Lowest confidence among the hops of the path shown") },
    ], rows(), { sort: "t", key: "pk", onClick: (h) => { setParams({ h }); drawPacket(P, h); } });
    select.onchange = () => { setParams({ type: select.value }); packetList.setRows(rows()); };
    input.oninput = () => { setParams({ q: input.value.trim() }); packetList.setRows(rows()); };
    const wanted = route.params.h && P.packets.find((p) => p.h === route.params.h) ? route.params.h : null;
    if (wanted) drawPacket(P, wanted);
    else $("#pk-detail-card").hidden = true;
  }
  function drawPacket(P, h) {
    const p = P.packets.find((x) => x.h === h);
    const card = $("#pk-detail-card");
    if (!p) { card.hidden = true; return; }
    card.hidden = false;
    clearTimeout(packetTimer);
    const depth = packetDepths(p);
    const origin = pNode(P, p.o);
    $("#pk-title").textContent = `${packetType(p.type)} · ${clockDay(p.t)}`;
    const parts = [
      origin ? tr`Sent by ${origin.name}` : tr("Sender not stated in the packet"),
      tr`${p.tx.length} transmissions over ${depth.length ? Math.max(...depth) : 0} hops`,
      tr`${p.nobs} receptions`,
      tr`path hash: ${p.hs} B`,
      tr`${p.len} payload bytes`,
    ];
    if (p.cut) parts.push(tr`${p.cut} transmissions far from the region not shown`);
    if (p.scope) parts.push(tr("region-scoped flood"));
    $("#pk-detail-cap").innerHTML = esc(parts.join(" · ")) + ` · <span class="mono">${esc(p.h)}</span>`;
    // hop list, as a tree in transmission order
    const name = (i) => { const n = pNode(P, i); return n ? `<button type="button" class="link" data-pk="${esc(n.pk)}">${esc(n.name)}</button>` : `<span class="muted">${esc(tr("unknown repeater"))}</span>`; };
    const items = p.tx.map((t, k) => {
      const alt = t[5] !== null ? `<div class="muted">${tr`or ${name(t[5])} (${pct(t[6] / 100)})`}</div>` : "";
      const cands = t[4] === 0 ? tr("no repeater in the directory has this hash") : t[4] === 1 ? tr("one candidate") : tr`${t[4]} candidates`;
      return `<li style="--depth:${depth[k] - 1}"><span class="mono pk-hash">${esc(t[1].toUpperCase())}</span> ${name(t[2])} <span class="pk-conf" style="--p:${t[3]}%">${t[2] === null ? "" : pct(t[3] / 100)}</span>
        <div class="muted">${esc(cands)}</div>${alt}</li>`;
    });
    const rxCount = (k) => p.rx.filter((x) => x[0] === k).length;
    const firstRx = p.rx.filter((x) => x[0] === -1).length;
    $("#pk-hops").innerHTML = (p.tx.length ? `<ol class="pk-tree">${items.join("")}</ol>` : `<p class="muted">${esc(tr("Heard directly from the sender: no repeater in between."))}</p>`) +
      (firstRx ? `<p class="muted">${esc(tr`${firstRx} receptions straight from the sender`)}</p>` : "");
    $("#pk-hops").querySelectorAll("button[data-pk]").forEach((b) => { b.onclick = () => openNode(b.dataset.pk); });
    // receptions, in time order
    $("#pk-rx").innerHTML = `<div class="tscroll"><table class="data"><thead><tr><th scope="col">${esc(tr("After"))}</th><th scope="col">${esc(tr("Observer"))}</th><th scope="col">${esc(tr("Heard from"))}</th><th scope="col" class="num">SNR</th><th scope="col" class="num">RSSI</th></tr></thead><tbody>` +
      p.rx.map((x) => {
        const from = x[0] === -1 ? (origin ? esc(origin.name) : esc(tr("the sender"))) : (pNode(P, p.tx[x[0]][2]) ? esc(pNode(P, p.tx[x[0]][2]).name) : `<span class="mono">${esc(p.tx[x[0]][1].toUpperCase())}</span>`);
        return `<tr><td class="mono">${x[2] < 1000 ? fmt(x[2], 0) + " ms" : fmt(x[2] / 1000, 1) + " s"}</td><td>${esc(pObs(P, x[1]).name)}</td><td>${from}</td><td class="num">${x[3] === null ? "—" : fmt(x[3], 1) + " dB"}</td><td class="num">${x[4] === null ? "—" : fmt(x[4], 0) + " dBm"}</td></tr>`;
      }).join("") + `</tbody></table></div>` + (p.rx.length < p.nobs ? `<p class="muted">${esc(tr`${p.nobs - p.rx.length} receptions far from the region not shown`)}</p>` : "");
    if (p.trace_snr && p.trace_snr.length) $("#pk-rx").insertAdjacentHTML("afterbegin", `<p class="cap">${esc(tr`SNR measured at each hop of the trace: ${p.trace_snr.map((v) => fmt(v, 1) + " dB").join(", ")}`)}</p>`);
    drawPacketMap(P, p, depth, rxCount);
  }
  function drawPacketMap(P, p, depth, rxCount) {
    const host = $("#pk-map");
    if (!packetMap) {
      leaflet();
      packetMap = newMap(host);
      addTiles(packetMap, host);
      packetLayer = L.layerGroup().addTo(packetMap);
    }
    packetMap.invalidateSize();
    packetLayer.clearLayers();
    const at = (n) => (n && n.lat !== null && n.lon !== null ? [n.lat, n.lon] : null);
    const origin = pNode(P, p.o);
    // where each transmission came from: its parent's repeater, or the sender for the first hop
    const from = (k) => (p.tx[k][0] >= 0 ? at(pNode(P, p.tx[p.tx[k][0]][2])) : at(origin));
    const bounds = [];
    const steps = [];                              // layers drawn at each depth, for the replay
    const addAt = (d, layer) => { (steps[d] ||= []).push(layer); };
    if (at(origin)) {
      bounds.push(at(origin));
      addAt(0, L.circleMarker(at(origin), { radius: 8, color: cssv("--surface"), weight: 3, fillColor: cssv("--s2"), fillOpacity: 1 }).bindTooltip(tr`Sender: ${esc(origin.name)}`));
    }
    p.tx.forEach((t, k) => {
      const a = from(k), node = pNode(P, t[2]), b = at(node), alt = pNode(P, t[5]);
      const conf = t[3] / 100;
      if (b) {
        bounds.push(b);
        if (a) addAt(depth[k], L.polyline([a, b], { color: cssv("--s1"), weight: 2 + 3 * conf, opacity: 0.25 + 0.7 * conf, interactive: false }));
        addAt(depth[k], L.circleMarker(b, { radius: 6, color: cssv("--surface"), weight: 2, fillColor: cssv("--s1"), fillOpacity: 0.35 + 0.65 * conf })
          .bindTooltip(`${esc(node.name)} · ${t[1].toUpperCase()} · ${pct(conf)}${rxCount(k) ? " · " + tr`heard by ${rxCount(k)} observers` : ""}`));
      }
      if (a && at(alt)) addAt(depth[k], L.polyline([a, at(alt)], { color: cssv("--s1"), weight: 1.5, opacity: 0.25 + 0.6 * t[6] / 100, dashArray: "4 5", interactive: false }));
    });
    const last = Math.max(0, ...depth);
    const seen = new Set();
    p.rx.forEach((x) => {
      const o = pObs(P, x[1]);
      if (o.lat === null || o.lon === null || seen.has(o.id)) return;
      seen.add(o.id);
      const src = x[0] === -1 ? at(origin) : at(pNode(P, p.tx[x[0]][2]));
      if (src) addAt(last + 1, L.polyline([src, [o.lat, o.lon]], { color: cssv("--ink-2"), weight: 1, opacity: 0.4, dashArray: "2 4", interactive: false }));
      addAt(last + 1, L.marker([o.lat, o.lon], { icon: L.divIcon({ className: "pk-obs", iconSize: [10, 10] }), keyboard: false })
        .bindTooltip(`${esc(o.name)}${x[3] === null ? "" : " · " + fmt(x[3], 1) + " dB"}`));
    });
    steps.forEach((layers) => (layers || []).forEach((l) => l.addTo(packetLayer)));
    if (bounds.length > 1) packetMap.fitBounds(bounds, { padding: [24, 24], maxZoom: 13 });
    else if (bounds.length === 1) packetMap.setView(bounds[0], 12);
    else packetMap.setView([D.meta.region.lat, D.meta.region.lon], 10);
    const replay = $("#pk-replay");
    replay.disabled = steps.length < 2;
    replay.onclick = () => {
      clearTimeout(packetTimer);
      const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
      packetLayer.clearLayers();
      if (still) { steps.forEach((layers) => (layers || []).forEach((l) => l.addTo(packetLayer))); return; }
      let d = 0;
      const next = () => {
        (steps[d] || []).forEach((l) => l.addTo(packetLayer));
        d += 1;
        if (d < steps.length) packetTimer = setTimeout(next, 650);
      };
      next();
    };
  }
  // the latest packets a repeater sent or relayed, for its sheet
  async function nodePackets(pk, host) {
    const P = await loadPackets();
    if (!P || !P.packets || !host.isConnected) return;
    const mine = P.packets.filter((p) => packetHas(P, p, pk)).slice(0, 8);
    if (!mine.length) { host.innerHTML = `<p class="muted">${esc(tr("None among the latest packets kept."))}</p>`; return; }
    host.innerHTML = `<ul class="pk-mini">` + mine.map((p) => {
      const own = p.o !== null && P.nodes[p.o][0] === pk;
      const hop = p.tx.find((t) => t[2] !== null && P.nodes[t[2]][0] === pk);
      const role = own ? tr("sent") : tr`relayed (${pct(hop[3] / 100)})`;
      return `<li><a href="#packets?h=${encodeURIComponent(p.h)}"><span class="mono">${esc(clockTime(p.t))}</span> ${esc(packetType(p.type))}</a> <span class="muted">${esc(role)}</span></li>`;
    }).join("") + `</ul>`;
  }
