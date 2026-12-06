  // ------------------------------------------------------------ wardriving from the browser
  // Without MeshMapper: a MeshCore companion radio over Web Bluetooth and the phone's GPS.
  // A ping is a short message on a dedicated hashtag channel, without any position in it. The
  // repeaters that relay it are heard back through the companion's raw receive log
  // (PUSH_CODE_LOG_RX_DATA): the first hop of the echo's path is the repeater that heard the
  // handheld, its SNR is kept when that repeater was heard directly. Each ping becomes a MeshMapper
  // "TX" item; packets heard in passing become "RX" items (down only). Both go to the public
  // upload door, from a queue that survives a lost connection.
  const WDL = {
    service: "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
    write: "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    notify: "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
    channel: "#brumesh-wardrive",
    listenMs: 8000,           // echoes of a flood come back within a few seconds
    minGapS: 30,              // airtime: every ping is relayed by every repeater that hears it
    minMoveM: 100,            // the model check counts one place a day once per 100 m square
    maxAccuracyM: 50,
    maxFixAgeS: 15,
    rxFlushS: 60,
    carRssi: -30,             // a repeater in the car: louder than anything else, says nothing
    queueKey: "mi-wd-queue",
    queueMax: 2000,
    smartKey: "mi-wd-smart",
    squaresKey: "mi-wd-squares",
    squareM: 100,             // the model counts one ping per contributor, day and 100 m square
    fullCell: 10,             // a map cell with this many pings over 30 days is known well enough
  };
  const WDS = {
    device: null, rx: null, self: null, chan: null, gps: null, watch: null, wake: null, auto: false,
    busy: false, last: null, listen: null, waiters: [], chain: Promise.resolve(), timer: null,
    rxHeard: new Map(), rxSince: 0, sent: 0, answered: 0, uploaded: 0, history: [], status: "", error: "",
    deferred: null, deferredAt: null, skipped: 0, cellIndex: null,
  };
  const wdHex = (bytes) => Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  const wdUtf8 = (s) => new TextEncoder().encode(s);
  async function wdSha256(bytes) { return new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)); }
  async function wdChannelSecret(name) { return (await wdSha256(wdUtf8(name))).slice(0, 16); }
  // header: route (bits 0-1), payload type (2-5); transport codes on routes 0 and 3;
  // path_len: hash size - 1 (bits 6-7) | hop count (0-5); TRACE paths are SNR bytes
  function wdParsePacket(raw) {
    if (!raw || raw.length < 2) return null;
    const route = raw[0] & 3, type = (raw[0] >> 2) & 15;
    let i = route === 0 || route === 3 ? 5 : 1;
    if (raw.length <= i) return null;
    const plb = raw[i++], hops = plb & 63, size = type === 9 ? 1 : (plb >> 6) + 1;
    if (size === 4 || raw.length < i + hops * size) return null;
    const path = [];
    for (let k = 0; k < hops; k++) path.push(wdHex(raw.slice(i + k * size, i + (k + 1) * size)));
    return { route, type, path, payload: raw.slice(i + hops * size) };
  }
  // AES-128-ECB decryption with Web Crypto, which only offers CBC: D(C_i) = P_i xor C_(i-1) over a
  // CBC decryption with a zero IV, after one more block that makes the PKCS#7 padding valid.
  async function wdAesEcbDecrypt(key, data) {
    if (!data.length || data.length % 16) return null;
    const k = await crypto.subtle.importKey("raw", key, "AES-CBC", false, ["encrypt", "decrypt"]);
    const iv = new Uint8Array(16), lastC = data.slice(-16), pad = new Uint8Array(16).fill(16);
    const tail = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-CBC", iv }, k, pad.map((b, j) => b ^ lastC[j]))).slice(0, 16);
    const joined = new Uint8Array(data.length + 16);
    joined.set(data); joined.set(tail, data.length);
    const p = new Uint8Array(await crypto.subtle.decrypt({ name: "AES-CBC", iv }, k, joined));
    for (let j = 16; j < p.length; j++) p[j] ^= data[j - 16];
    return p;
  }
  // GRP_TXT payload: channel hash (1), MAC (2), ciphertext -> timestamp (4), flags (1), "name: text"
  async function wdGroupText(payload, secret) {
    const p = await wdAesEcbDecrypt(secret, payload.slice(3));
    return p && p.length > 5 ? new TextDecoder().decode(p.slice(5)).replace(/\0+$/, "") : null;
  }
  // MeshMapper's heard_repeats: "4E(12.25),77(null)", or "None"
  function wdHeardText(heard) {
    const parts = [...heard].map(([hop, snr]) => `${hop.toUpperCase()}(${snr === null ? "null" : snr.toFixed(2)})`);
    return parts.length ? parts.join(",") : "None";
  }
  function wdMetres(a, b) {
    const r = Math.PI / 180, x = (b.lon - a.lon) * r * Math.cos(((a.lat + b.lat) / 2) * r), y = (b.lat - a.lat) * r;
    return 6371000 * Math.hypot(x, y);
  }

  // --------------------------------------------------------------- companion link
  function wdOnFrame(frame) {
    if (frame[0] === 0x88) { wdOnRx(frame); return; }
    const k = WDS.waiters.findIndex((w) => w.codes.includes(frame[0]));
    if (k >= 0) WDS.waiters.splice(k, 1)[0].resolve(frame);
  }
  // one command at a time (a GATT write fails while another is in progress), answered by one of `codes`
  function wdCommand(bytes, codes, timeoutMs = 5000) {
    const run = () => new Promise((resolve, reject) => {
      const w = { codes: [...codes, 1], resolve };
      WDS.waiters.push(w);
      const t = setTimeout(() => { WDS.waiters = WDS.waiters.filter((x) => x !== w); reject(new Error("timeout")); }, timeoutMs);
      w.resolve = (f) => { clearTimeout(t); resolve(f); };
      WDS.rx.writeValue(bytes).catch((e) => { clearTimeout(t); WDS.waiters = WDS.waiters.filter((x) => x !== w); reject(e); });
    });
    const p = WDS.chain.then(run, run);
    WDS.chain = p.catch(() => {});
    return p;
  }
  async function wdConnect() {
    WDS.error = "";
    const device = await navigator.bluetooth.requestDevice({ filters: [{ services: [WDL.service] }] });
    WDS.status = tr("Connecting to the radio…"); wdRender();
    device.addEventListener("gattserverdisconnected", () => {
      WDS.device = WDS.rx = WDS.self = WDS.chan = null;
      wdStop(); WDS.status = ""; WDS.error = tr("The radio disconnected."); wdRender();
    });
    const server = await device.gatt.connect();
    const service = await server.getPrimaryService(WDL.service);
    WDS.rx = await service.getCharacteristic(WDL.write);
    const tx = await service.getCharacteristic(WDL.notify);
    tx.addEventListener("characteristicvaluechanged", (ev) => wdOnFrame(new Uint8Array(ev.target.value.buffer)));
    await tx.startNotifications();
    WDS.device = device;
    // APP_START -> SELF_INFO
    const start = new Uint8Array([1, 3, 0, 0, 0, 0, 0, 0, ...wdUtf8("BruMesh")]);
    const f = await wdCommand(start, [5]);
    if (f[0] !== 5) throw new Error(tr("The radio refused the connection."));
    const v = new DataView(f.buffer, f.byteOffset, f.byteLength);
    WDS.self = {
      txPower: v.getInt8(2), pubkey: wdHex(f.slice(4, 36)), freq: v.getUint32(48, true) / 1000,
      name: new TextDecoder().decode(f.slice(58)).replace(/\0.*$/, ""),
    };
    WDS.chan = await wdChannel();
    WDS.status = "";
  }
  // the dedicated channel: found by its secret, or written into an empty slot (never over another)
  async function wdChannel() {
    const secret = await wdChannelSecret(WDL.channel);
    let empty = null;
    for (let idx = 0; idx < 40; idx++) {
      let f;
      try { f = await wdCommand(new Uint8Array([31, idx]), [18], 3000); } catch { break; }
      if (f[0] !== 18) break;
      const name = new TextDecoder().decode(f.slice(2, 34)).replace(/\0.*$/, "");
      const key = f.slice(34, 50);
      if (wdHex(key) === wdHex(secret)) return { idx, secret, hash: (await wdSha256(secret))[0], added: false };
      if (empty === null && !name && key.every((b) => b === 0)) empty = idx;
    }
    if (empty === null) throw new Error(tr`No free channel slot on the radio: remove a channel, then connect again to add ${WDL.channel}.`);
    const frame = new Uint8Array(2 + 32 + 16);
    frame.set([32, empty]); frame.set(wdUtf8(WDL.channel).slice(0, 31), 2); frame.set(secret, 34);
    const f = await wdCommand(frame, [0]);
    if (f[0] !== 0) throw new Error(tr("The radio refused the new channel."));
    return { idx: empty, secret, hash: (await wdSha256(secret))[0], added: true };
  }

  // --------------------------------------------------------------- hearing
  async function wdOnRx(frame) {
    const snr = ((frame[1] << 24) >> 24) / 4, rssi = (frame[2] << 24) >> 24, pkt = wdParsePacket(frame.slice(3));
    if (!pkt || rssi >= WDL.carRssi) return;
    const L = WDS.listen;
    if (L && WDS.chan && pkt.type === 5 && pkt.path.length && pkt.payload[0] === WDS.chan.hash) {
      const text = await wdGroupText(pkt.payload, WDS.chan.secret).catch(() => null);
      if (text && text.endsWith(L.token)) {
        const hop = pkt.path[0], direct = pkt.path.length === 1 ? snr : null, was = L.heard.get(hop);
        if (was === undefined || (direct !== null && (was === null || direct > was))) L.heard.set(hop, direct);
        wdRender();
        return;
      }
    }
    // in passing: the repeater heard directly (last hop of a flood, or a repeater's own advert)
    let hop = null;
    if ((pkt.route === 0 || pkt.route === 1) && pkt.path.length && pkt.type !== 9) hop = pkt.path[pkt.path.length - 1];
    else if (pkt.type === 4 && !pkt.path.length && pkt.payload.length > 100 && (pkt.payload[100] & 15) === 2) hop = wdHex(pkt.payload.slice(0, 4));
    if (!hop || !WDS.gps) return;
    const best = WDS.rxHeard.get(hop);
    if (!best || snr > best.snr) WDS.rxHeard.set(hop, { snr, fix: { ...WDS.gps } });
  }
  function wdFlushRx(force) {
    if (!WDS.rxHeard.size) return;
    const now = Date.now() / 1000, first = [...WDS.rxHeard.values()][0].fix;
    if (!force && now - WDS.rxSince < WDL.rxFlushS && WDS.gps && wdMetres(first, WDS.gps) < WDL.minMoveM) return;
    for (const [hop, h] of WDS.rxHeard) wdQueue({ type: "RX", ...wdWhere(h.fix), heard_repeats: wdHeardText([[hop, h.snr]]) });
    WDS.rxHeard.clear(); WDS.rxSince = now;
  }

  // --------------------------------------------------------------- smart ping
  // An automatic ping waits where it would teach the model nothing: in a 100 m square this phone
  // already pinged today (the server counts one ping per contributor, UTC day and square: the
  // same lattice, planner.Proj around the region centre), or in a map cell that already holds
  // fullCell pings over the last 30 days. Every ping is relayed by every repeater that hears it:
  // the airtime goes to places the map does not know yet. A manual ping never waits.
  function wdProj() {
    const r = (D.meta && D.meta.region) || {};
    const lat0 = Number.isFinite(r.lat) ? r.lat : 50.8503, lon0 = Number.isFinite(r.lon) ? r.lon : 4.3517;
    return { lat0, lon0, kx: 111.32 * Math.cos(lat0 * Math.PI / 180), ky: 110.574 };
  }
  function wdXY(fix) { const P = wdProj(); return [(fix.lon - P.lon0) * P.kx, (fix.lat - P.lat0) * P.ky]; }
  function wdSquare(fix) {
    const [x, y] = wdXY(fix), s = WDL.squareM / 1000;
    return `${Math.round(x / s)},${Math.round(y / s)}`;
  }
  const wdToday = () => Math.floor(Date.now() / 86400000);
  function wdSquares() {
    try {
      const s = JSON.parse(localStorage.getItem(WDL.squaresKey) || "null");
      if (s && s.day === wdToday() && Array.isArray(s.keys)) return s;
    } catch { /* unreadable: start the day again */ }
    return { day: wdToday(), keys: [] };
  }
  function wdMarkSquare(fix) {
    const s = wdSquares(), k = wdSquare(fix);
    if (!s.keys.includes(k)) s.keys.push(k);
    try { localStorage.setItem(WDL.squaresKey, JSON.stringify(s)); } catch { /* full or private */ }
  }
  function wdCellPings(fix) {
    const C = (D.wardrive || {}).cells;
    if (!C || !Array.isArray(C.rows) || !C.step_m) return 0;
    const s = C.step_m / 1000;
    if (!WDS.cellIndex || WDS.cellIndex.src !== C) {
      const map = new Map();
      for (const [lat, lon, n] of C.rows) {
        const [x, y] = wdXY({ lat, lon });
        map.set(`${Math.round(x / s)},${Math.round(y / s)}`, n);
      }
      WDS.cellIndex = { src: C, map };
    }
    const [x, y] = wdXY(fix);
    return WDS.cellIndex.map.get(`${Math.round(x / s)},${Math.round(y / s)}`) || 0;
  }
  const wdSmart = () => localStorage.getItem(WDL.smartKey) !== "0";
  // why an automatic ping waits at ``fix``, or null to ping
  function wdDeferred(fix) {
    if (!wdSmart()) return null;
    if (wdSquares().keys.includes(wdSquare(fix))) return { why: "square" };
    const n = wdCellPings(fix);
    return n >= WDL.fullCell ? { why: "cell", n } : null;
  }

  // --------------------------------------------------------------- pinging
  function wdWhere(fix) {
    const out = { lat: +fix.lat.toFixed(6), lon: +fix.lon.toFixed(6), timestamp: Math.round(fix.ts), accuracy_m: Math.round(fix.acc), client: "brumesh-pwa" };
    if (Number.isFinite(fix.alt)) Object.assign(out, { altitude: Math.round(fix.alt), altitude_ref: "ellipsoid" });
    if (WDS.self) {
      out.contact = WDS.self.pubkey.slice(0, 8).toUpperCase();
      out.power = `${(10 ** (WDS.self.txPower / 10) / 1000).toFixed(3)}w`;
      out.radio_freq = WDS.self.freq.toFixed(3);
    }
    return out;
  }
  function wdFixOk() {
    const g = WDS.gps;
    return g && g.acc <= WDL.maxAccuracyM && Date.now() / 1000 - g.ts <= WDL.maxFixAgeS;
  }
  function wdWaitS() { return WDS.last ? Math.max(0, Math.ceil(WDL.minGapS - (Date.now() / 1000 - WDS.last.ts))) : 0; }
  async function wdPing() {
    if (WDS.busy || !WDS.chan || !wdFixOk() || wdWaitS()) return;
    WDS.busy = true;
    const fix = { ...WDS.gps, ts: Date.now() / 1000 };
    const token = wdHex(crypto.getRandomValues(new Uint8Array(4)));
    WDS.listen = { token, heard: new Map() };
    WDS.last = fix;
    wdRender();
    try {
      const frame = new Uint8Array([3, 0, WDS.chan.idx, 0, 0, 0, 0, ...wdUtf8(`bm ${token}`)]);
      new DataView(frame.buffer).setUint32(3, Math.floor(fix.ts), true);
      const f = await wdCommand(frame, [0, 6]);
      if (f[0] === 1) throw new Error(tr("The radio could not send the ping."));
      WDS.sent++;
      wdMarkSquare(fix);
      await new Promise((r) => setTimeout(r, WDL.listenMs));
      const heard = WDS.listen.heard;
      if (heard.size) WDS.answered++;
      wdQueue({ type: "TX", ...wdWhere(fix), heard_repeats: wdHeardText(heard) });
      WDS.history.unshift({ ts: fix.ts, heard: [...heard] });
      WDS.history.length = Math.min(WDS.history.length, 8);
      wdUpload();
    } catch (e) {
      WDS.error = e.message || String(e);
    } finally {
      WDS.listen = null; WDS.busy = false; wdRender();
    }
  }
  function wdTick() {
    wdFlushRx(false);
    if (WDS.auto && !WDS.busy && wdFixOk() && !wdWaitS()) {
      if (wdSmart()) {
        const was = WDS.deferred, now = wdDeferred(WDS.gps);
        if (now && (!was || was.why !== now.why || wdSquare(WDS.gps) !== WDS.deferredAt)) WDS.skipped++;
        WDS.deferred = now;
        WDS.deferredAt = now ? wdSquare(WDS.gps) : null;
        if (!now) wdPing();
      } else {
        WDS.deferred = null;
        if (!WDS.last || wdMetres(WDS.last, WDS.gps) >= WDL.minMoveM) wdPing();
      }
    }
    wdRender();
  }
  async function wdWakeLock() {
    try { if (WDS.auto && "wakeLock" in navigator && document.visibilityState === "visible") WDS.wake = await navigator.wakeLock.request("screen"); } catch { /* the screen may sleep */ }
  }
  function wdStart() {
    WDS.auto = true; wdWakeLock();
  }
  function wdStop() {
    WDS.auto = false;
    if (WDS.wake) { WDS.wake.release().catch(() => {}); WDS.wake = null; }
    wdFlushRx(true); wdUpload();
  }
  function wdGps() {
    if (WDS.watch !== null || !navigator.geolocation) return;
    WDS.watch = navigator.geolocation.watchPosition((p) => {
      WDS.gps = { lat: p.coords.latitude, lon: p.coords.longitude, acc: p.coords.accuracy, alt: p.coords.altitude, ts: p.timestamp / 1000 };
    }, (e) => { WDS.error = tr`Position unavailable: ${e.message}`; wdRender(); }, { enableHighAccuracy: true, maximumAge: 5000, timeout: 30000 });
  }

  // --------------------------------------------------------------- upload queue
  function wdLoadQueue() { try { return JSON.parse(localStorage.getItem(WDL.queueKey) || "[]"); } catch { return []; } }
  function wdSaveQueue(q) { try { localStorage.setItem(WDL.queueKey, JSON.stringify(q.slice(-WDL.queueMax))); } catch { /* full or private */ } }
  function wdQueue(item) { const q = wdLoadQueue(); q.push(item); wdSaveQueue(q); }
  let wdUploading = false;
  async function wdUpload() {
    const W = D.wardrive || {};
    if (wdUploading || !W.upload_url || !W.public_key) return;
    wdUploading = true;
    try {
      for (let q = wdLoadQueue(); q.length; q = wdLoadQueue()) {
        const batch = q.slice(0, 50);
        const res = await fetch(W.upload_url, {
          method: "POST", headers: { "Content-Type": "application/json", "X-API-Key": W.public_key }, body: JSON.stringify({ data: batch }),
        });
        if (res.status === 429 || res.status >= 500) break;            // try again later
        if (res.ok) { const b = await res.json(); WDS.uploaded += (b.accepted || 0) + (b.duplicates || 0); }
        wdSaveQueue(wdLoadQueue().slice(batch.length));                 // accepted, or refused for good
      }
    } catch { /* offline: the queue waits */ } finally { wdUploading = false; wdRender(); }
  }

  // --------------------------------------------------------------- card
  function wdRender() {
    const host = $("#wd-live");
    if (!host || !host.isConnected) return;
    const W = D.wardrive || {};
    if (!W.public_key || !W.upload_url) { host.hidden = true; return; }
    host.hidden = false;
    const ble = !!(navigator.bluetooth && isSecureContext);
    const g = WDS.gps, wait = wdWaitS(), queued = wdLoadQueue().length;
    const gpsLine = !g ? tr("waiting for a position") : `± ${Math.round(g.acc)} m${g.acc > WDL.maxAccuracyM ? " · " + tr("too imprecise to ping") : ""}`;
    const radioLine = WDS.self ? `${esc(WDS.self.name)} · ${esc(WDL.channel)} ${WDS.chan && WDS.chan.added ? esc(tr("(added to the radio)")) : ""}` : esc(WDS.status || tr("not connected"));
    const L = WDS.listen;
    const smart = wdSmart(), dfr = WDS.deferred;
    const state = L ? tr`Listening for repeaters… ${L.heard.size} heard` : !WDS.auto ? ""
      : wait ? tr`Next ping in ${wait} s at the earliest`
      : smart && dfr && dfr.why === "square" ? tr("Smart ping: you already pinged this 100 m square today. Next ping in a new square.")
      : smart && dfr ? tr`Smart ping: the map already holds ${dfr.n} pings here. Next ping where it knows less.`
      : smart ? tr("Next ping in a new 100 m square") : tr("Next ping once you have moved 100 m");
    const hist = WDS.history.map((h) => `<li>${esc(new Date(h.ts * 1000).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit", second: "2-digit" }))} · ${h.heard.length
      ? esc(h.heard.map(([hop, snr]) => `${hop.toUpperCase()}${snr === null ? "" : ` ${fmtS(snr, 1)} dB`}`).join(", ")) : esc(tr("no repeater answered"))}</li>`).join("");
    host.innerHTML = `<h2>${esc(tr("Wardrive from this phone"))}</h2>
      <p>${esc(tr("No app to install: this page talks to your MeshCore companion radio over Bluetooth and reads your position. As you move it sends a short ping on its own channel and notes which repeaters relay it. The results come straight here, without going through MeshMapper."))}</p>
      ${ble ? "" : `<p class="wd-warn">${esc(tr("This browser cannot reach a radio over Bluetooth. Use Chrome or Edge on Android or a computer; on iPhone, the Bluefy browser."))}</p>`}
      <div class="wd-live-grid">
        <div><span class="muted">${esc(tr("Radio"))}</span><b>${radioLine}</b></div>
        <div><span class="muted">${esc(tr("Position"))}</span><b>${esc(gpsLine)}</b></div>
        <div><span class="muted">${esc(tr("Pings"))}</span><b>${esc(tr`${WDS.sent} sent · ${WDS.answered} answered`)}${smart && WDS.skipped ? esc(" · " + tr`${WDS.skipped} skipped`) : ""}</b></div>
        <div><span class="muted">${esc(tr("Upload"))}</span><b>${esc(tr`${WDS.uploaded} received by the server · ${queued} waiting`)}</b></div>
      </div>
      <div class="toolbar">
        ${WDS.device ? `<button type="button" class="btn" data-wd="disconnect">${esc(tr("Disconnect"))}</button>` : `<button type="button" class="btn primary" data-wd="connect" ${ble ? "" : "disabled"}>${esc(tr("Connect the radio"))}</button>`}
        ${WDS.chan ? (WDS.auto ? `<button type="button" class="btn primary" data-wd="stop">${esc(tr("Stop"))}</button>` : `<button type="button" class="btn primary" data-wd="start">${esc(tr("Start wardriving"))}</button>`) : ""}
        ${WDS.chan ? `<button type="button" class="btn" data-wd="ping" ${WDS.busy || wait || !wdFixOk() ? "disabled" : ""}>${esc(tr("Ping now"))}</button>` : ""}
        ${queued ? `<button type="button" class="btn" data-wd="upload">${esc(tr("Send the waiting results"))}</button>` : ""}
        <label class="push"><input type="checkbox" data-wd-smart ${smart ? "checked" : ""}> ${esc(tr("Smart ping"))}</label>
      </div>
      <p class="muted">${esc(smart
        ? tr("Smart ping: one automatic ping per 100 m square a day, and none where the map already holds 10 pings. The model counts one ping per square and day anyway; the airtime goes to places it does not know yet. “Ping now” always sends.")
        : tr("Smart ping off: an automatic ping every 100 m, even in places already measured."))}</p>
      ${state ? `<p class="muted" role="status">${esc(state)}</p>` : ""}
      ${WDS.error ? `<p class="wd-warn" role="alert">${esc(WDS.error)}</p>` : ""}
      ${hist ? `<ol class="wd-hist">${hist}</ol>` : ""}
      <p class="muted">${esc(tr("Keep this page open and the screen on: a browser stops reading the radio and the position in the background. The ping does not carry your position over the air; the server only publishes squares of a few hundred metres."))}</p>`;
  }
  $("#wd-live")?.addEventListener("click", async (ev) => {
    const act = ev.target.closest("[data-wd]")?.dataset.wd;
    if (!act) return;
    try {
      if (act === "connect") { wdGps(); await wdConnect(); }
      else if (act === "disconnect") { wdStop(); WDS.device?.gatt.disconnect(); }
      else if (act === "start") { wdGps(); wdStart(); }
      else if (act === "stop") wdStop();
      else if (act === "ping") await wdPing();
      else if (act === "upload") await wdUpload();
    } catch (e) {
      if (e && e.name === "NotFoundError") WDS.error = "";            // the picker was closed
      else WDS.error = (e && e.message) || String(e);
      WDS.status = "";
    }
    wdRender();
  });
  $("#wd-live")?.addEventListener("change", (ev) => {
    if (!ev.target.matches("[data-wd-smart]")) return;
    try { localStorage.setItem(WDL.smartKey, ev.target.checked ? "1" : "0"); } catch { /* private mode */ }
    WDS.deferred = null; WDS.skipped = 0;
    wdRender();
  });
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") { wdWakeLock(); wdUpload(); } });
  if ($("#wd-live")) {
    setInterval(() => { if (WDS.device || WDS.auto || WDS.gps) wdTick(); }, 2000);
    setInterval(wdUpload, 30000);
    if (wdLoadQueue().length) wdUpload();
  }
