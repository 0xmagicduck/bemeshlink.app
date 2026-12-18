  // ---------------------------------------------------------------- am I heard?
  // The receptions of one node's adverts: the latest ones from api/v1/heard, then the new ones as
  // the live feed (87-live.js) brings them. The chosen node stays in this browser.
  const heard = { pk: null, rows: new Map(), sent: 0, state: "idle", timer: null, ticks: 0, hops: new Map(), hopsOf: null };
  const HEARD_DAYS = 7;
  const HEARD_LIVE = "https://bemeshlink.app/#heard";
  // the search box holds a name of the directory or the first characters of a public key;
  // names only match nodes still in service, and false means several of them share the name
  function heardPick(text) {
    const q = searchKey(text.trim());
    if (!q) return null;
    const live = D.nodes.filter((n) => n.status !== "retired");
    const named = live.filter((n) => searchKey(n.name) === q);
    if (named.length === 1) return named[0].pk;
    if (/^[0-9a-f]{8,64}$/.test(q)) {
      const keyed = D.nodes.filter((n) => n.pk.startsWith(q));
      return keyed.length === 1 ? keyed[0].pk : q;
    }
    if (named.length > 1) return false;
    const close = live.filter((n) => searchKey(n.name).includes(q));
    return close.length === 1 ? close[0].pk : close.length > 1 ? false : null;
  }
  // a path hop is the first bytes of a repeater's key: named when one repeater holds them
  function heardHop(hex) {
    if (heard.hopsOf !== D) { heard.hops.clear(); heard.hopsOf = D; }
    if (!heard.hops.has(hex)) heard.hops.set(hex, heardHopHtml(hex));
    return heard.hops.get(hex);
  }
  function heardHopHtml(hex) {
    const hits = D.nodes.filter((n) => n.status !== "retired" && n.pk.startsWith(hex));
    const local = hits.filter((n) => n.region);
    const one = hits.length === 1 ? hits[0] : local.length === 1 ? local[0] : null;
    return one ? `<button type="button" class="nlink" data-pk="${esc(one.pk)}" title="${esc(hex)}">${esc(one.name)}</button>`
      : `<span class="mono" title="${esc(hits.length ? tr`${hits.length} repeaters share this prefix` : tr("No known repeater holds this prefix"))}">${esc(hex)}</span>`;
  }
  function heardPath(p) {
    const hops = String(p.path || "").toLowerCase().split(/[\s,>]+/).filter(Boolean);
    return hops.length ? hops.map(heardHop).join(" → ") : esc(tr("Direct, no repeater"));
  }
  function heardShow() {
    const status = $("#heard-status");
    if (!status) return;
    const rows = [...heard.rows.values()].sort((a, b) => b.ts - a.ts).slice(0, 200);
    const now = Date.now() / 1000;
    $("#heard-rows").innerHTML = rows.map((p) => `<tr${heard.sent && p.ts >= heard.sent ? ' class="is-new"' : ""}>
      <td class="mono" title="${esc(clockDay(p.ts))}">${esc(now - p.ts < 86400 ? clockTime(p.ts) : clockDay(p.ts))}</td>
      <td title="${esc(p.observer)}">${esc(liveObserver(p))}</td><td>${heardPath(p)}</td>
      <td class="num">${liveSignal(p.snr, 1, " dB")}</td><td class="num">${liveSignal(p.rssi, 0, " dBm")}</td></tr>`).join("");
    $("#heard-scroll").hidden = !rows.length;
    const observers = (list) => new Set(list.map((p) => p.observer)).size;
    const fresh = rows.filter((p) => heard.sent && p.ts >= heard.sent);
    const name = heard.pk ? (NODES.get(heard.pk)?.name || heard.pk.slice(0, 8)) : "";
    let text = tr("Choose your node: type its name, or the first 8 characters or more of its public key.");
    if (heard.state === "offline") {
      status.innerHTML = `${esc(tr("This check needs the live site, which follows receptions as they arrive. This copy of the dashboard has none."))} <a href="${HEARD_LIVE}">${esc(tr("Open it on the live site"))}</a>`;
      return;
    }
    if (heard.state === "error") text = tr("The receptions could not be loaded. Try again in a moment.");
    else if (heard.state === "ambiguous") text = tr("Several nodes have this name: pick one from the list.");
    else if (heard.state === "unknown") text = tr("No node matches. Pick one from the list or paste the first 8 characters or more of its public key.");
    else if (heard.state === "loading") text = tr`Loading the receptions of ${name}…`;
    else if (heard.sent && fresh.length) text = tr`${name} is heard. Since you sent it: ${observers(fresh)} observers, ${fresh.length} receptions.`;
    else if (heard.sent) text = now - heard.sent < 180 ? tr`Listening for ${name}… Receptions usually show up within a minute.`
      : tr`Nothing heard from ${name} for 3 minutes. Check the radio settings in Join, then send an advert from higher up or outdoors.`;
    else if (heard.pk) text = rows.length ? tr`${name} over the last ${HEARD_DAYS} days: ${observers(rows)} observers, ${rows.length} receptions. Send an advert, then press the button.`
      : tr`No advert from ${name} was heard over the last ${HEARD_DAYS} days. Send one, then press the button.`;
    status.textContent = text;
  }
  async function heardLoad() {
    const pk = heard.pk;
    heard.state = "loading";
    heardShow();
    try {
      const response = await fetch(`api/v1/heard?node=${encodeURIComponent(pk)}`, { cache: "no-store" });
      if (pk !== heard.pk) return;
      // a static copy (GitHub Pages) has no API, a server without the store no live feed
      if (response.status === 404) { heard.state = "offline"; heardShow(); return; }
      if (!response.ok) throw new Error(response.status);
      for (const p of (await response.json()).data.items) heard.rows.set(`${p.feed}:${p.id}`, p);
      heard.state = "ready";
    } catch {
      if (pk === heard.pk) heard.state = "error";
    }
    heardShow();
  }
  // receptions from the live feed: only adverts signed by the chosen node
  function heardFeed(packets) {
    if (!heard.pk || !Array.isArray(packets)) return;
    let fresh = false;
    for (const p of packets) {
      if (p?.type !== "ADVERT" || !String(p.origin || "").startsWith(heard.pk)) continue;
      heard.rows.set(`${p.feed || "collector"}:${p.id}`, p);
      fresh = true;
    }
    if (fresh) heardShow();
  }
  function heardChoose(pk) {
    if (pk && pk === heard.pk) return;
    heard.pk = pk;
    heard.rows.clear();
    heard.sent = 0;
    clearInterval(heard.timer);
    if (!pk) { heard.state = pk === false ? "ambiguous" : "unknown"; heardShow(); return; }
    prefs.set("heard", pk);
    if (route.view === "heard") setParams({ node: pk });
    heardLoad();
  }
  function heardView() {
    const list = $("#heard-nodes");
    if (!list.children.length) list.innerHTML = D.nodes.filter((n) => n.status !== "retired")
      .map((n) => `<option value="${esc(n.pk.slice(0, 16))}">${esc(n.name)}</option>`).join("");
    const input = $("#heard-q");
    const start = String(route.params.node || prefs.get("heard") || "").toLowerCase();
    if (/^[0-9a-f]{8,64}$/.test(start)) {
      const pk = heardPick(start);
      input.value = NODES.get(pk)?.name || pk;
      heardChoose(pk);
    } else heardShow();
    input.onchange = () => { if (input.value.trim()) heardChoose(heardPick(input.value)); };
    $("#heard-sent").onclick = () => {
      if (!heard.pk && input.value.trim()) heardChoose(heardPick(input.value));
      if (!heard.pk) { input.focus(); return; }
      // a little earlier than the press: the advert may already be on its way
      heard.sent = Date.now() / 1000 - 30;
      heard.ticks = 0;
      clearInterval(heard.timer);
      heard.timer = setInterval(() => {
        heard.ticks += 1;
        // without the live feed, read the endpoint again every 15 s
        if (heard.ticks % 3 === 0 && liveState.status !== "online" && heard.state !== "offline") heardLoad();
        else heardShow();
        if (heard.ticks >= 120) clearInterval(heard.timer);
      }, 5000);
      heardShow();
    };
    $("#heard-rows").onclick = (ev) => { const b = ev.target.closest("[data-pk]"); if (b) openNode(b.dataset.pk); };
  }
