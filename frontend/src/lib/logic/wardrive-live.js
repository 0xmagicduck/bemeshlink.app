// Wardriving from the browser, without MeshMapper: a MeshCore companion radio over Web Bluetooth
// and the phone's GPS. A ping is a short message on a dedicated hashtag channel, without any
// position in it. The repeaters that relay it are heard back through the companion's raw receive
// log (PUSH_CODE_LOG_RX_DATA): the first hop of the echo's path is the repeater that heard the
// handheld, its SNR is kept when that repeater was heard directly. Each ping becomes a MeshMapper
// "TX" item; packets heard in passing become "RX" items (down only). Both go to the public upload
// door (report.wardrive.upload_url), from a queue that survives a lost connection.
//
// Plain JS without DOM: tests/test_wardrive_live.py runs it under Node against a simulated radio.
// The browser APIs come in through `env`, the view (views/wardrive) draws `state` on every change.

export const WDL = {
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

export const hex = (bytes) => Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
const utf8 = (s) => new TextEncoder().encode(s);
export async function sha256(bytes) { return new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)); }
export async function channelSecret(name) { return (await sha256(utf8(name))).slice(0, 16); }

// header: route (bits 0-1), payload type (2-5); transport codes on routes 0 and 3;
// path_len: hash size - 1 (bits 6-7) | hop count (0-5); TRACE paths are SNR bytes
export function parsePacket(raw) {
  if (!raw || raw.length < 2) return null;
  const route = raw[0] & 3, type = (raw[0] >> 2) & 15;
  let i = route === 0 || route === 3 ? 5 : 1;
  if (raw.length <= i) return null;
  const plb = raw[i++], hops = plb & 63, size = type === 9 ? 1 : (plb >> 6) + 1;
  if (size === 4 || raw.length < i + hops * size) return null;
  const path = [];
  for (let k = 0; k < hops; k++) path.push(hex(raw.slice(i + k * size, i + (k + 1) * size)));
  return { route, type, path, payload: raw.slice(i + hops * size) };
}

// AES-128-ECB decryption with Web Crypto, which only offers CBC: D(C_i) = P_i xor C_(i-1) over a
// CBC decryption with a zero IV, after one more block that makes the PKCS#7 padding valid.
export async function aesEcbDecrypt(key, data) {
  if (!data.length || data.length % 16) return null;
  const k = ArrayBuffer.isView(key) ? await crypto.subtle.importKey("raw", key, "AES-CBC", false, ["encrypt", "decrypt"]) : key;
  const iv = new Uint8Array(16), lastC = data.slice(-16), pad = new Uint8Array(16).fill(16);
  const tail = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-CBC", iv }, k, pad.map((b, j) => b ^ lastC[j]))).slice(0, 16);
  const joined = new Uint8Array(data.length + 16);
  joined.set(data); joined.set(tail, data.length);
  const p = new Uint8Array(await crypto.subtle.decrypt({ name: "AES-CBC", iv }, k, joined));
  for (let j = 16; j < p.length; j++) p[j] ^= data[j - 16];
  return p;
}

// GRP_TXT payload: channel hash (1), MAC (2), ciphertext -> timestamp (4), flags (1), "name: text"
export async function groupText(payload, secret) {
  const p = await aesEcbDecrypt(secret, payload.slice(3));
  return p && p.length > 5 ? new TextDecoder().decode(p.slice(5)).replace(/\0+$/, "") : null;
}

// MeshMapper's heard_repeats: "4E(12.25),77(null)", or "None"
export function heardText(heard) {
  const parts = [...heard].map(([hop, snr]) => `${hop.toUpperCase()}(${snr === null ? "null" : snr.toFixed(2)})`);
  return parts.length ? parts.join(",") : "None";
}

export function metres(a, b) {
  const r = Math.PI / 180, x = (b.lon - a.lon) * r * Math.cos(((a.lat + b.lat) / 2) * r), y = (b.lat - a.lat) * r;
  return 6371000 * Math.hypot(x, y);
}

/**
 * One wardriving session.
 * @param {{ report: () => any, tr: Function, navigator: any, storage: any, fetch: Function, secure: boolean, visible: () => boolean }} env
 *   report: the current report (wardrive door, cells, region) · storage: localStorage · visible: whether the page is on screen
 */
export function createWardriveLive(env) {
  const { tr, navigator: nav, storage } = env;
  const S = {
    device: null, rx: null, self: null, chan: null, gps: null, watch: null, wake: null, auto: false,
    busy: false, last: null, listen: null, waiters: [], chain: Promise.resolve(), timer: null,
    rxHeard: new Map(), rxSince: 0, sent: 0, answered: 0, uploaded: 0, history: [], status: "", error: "",
    deferred: null, deferredAt: null, skipped: 0, cellIndex: null,
  };
  const listeners = new Set();
  let version = 0;
  const changed = () => { version++; for (const f of listeners) f(); };
  const W = () => env.report().wardrive || {};

  // ------------------------------------------------------------- companion link
  function onFrame(frame) {
    if (frame[0] === 0x88) { onRx(frame); return; }
    const k = S.waiters.findIndex((w) => w.codes.includes(frame[0]));
    if (k >= 0) S.waiters.splice(k, 1)[0].resolve(frame);
  }
  // one command at a time (a GATT write fails while another is in progress), answered by one of `codes`
  function command(bytes, codes, timeoutMs = 5000) {
    const run = () => new Promise((resolve, reject) => {
      const w = { codes: [...codes, 1], resolve };
      S.waiters.push(w);
      const t = setTimeout(() => { S.waiters = S.waiters.filter((x) => x !== w); reject(new Error("timeout")); }, timeoutMs);
      w.resolve = (f) => { clearTimeout(t); resolve(f); };
      S.rx.writeValue(bytes).catch((e) => { clearTimeout(t); S.waiters = S.waiters.filter((x) => x !== w); reject(e); });
    });
    const p = S.chain.then(run, run);
    S.chain = p.catch(() => {});
    return p;
  }
  async function connect() {
    S.error = "";
    const device = await nav.bluetooth.requestDevice({ filters: [{ services: [WDL.service] }] });
    S.status = tr("Connecting to the radio…"); changed();
    device.addEventListener("gattserverdisconnected", () => {
      S.device = S.rx = S.self = S.chan = null;
      stop(); gpsOff(); S.status = ""; S.error = tr("The radio disconnected."); changed();
    });
    const server = await device.gatt.connect();
    const service = await server.getPrimaryService(WDL.service);
    S.rx = await service.getCharacteristic(WDL.write);
    const tx = await service.getCharacteristic(WDL.notify);
    tx.addEventListener("characteristicvaluechanged", (ev) => onFrame(new Uint8Array(ev.target.value.buffer)));
    await tx.startNotifications();
    S.device = device;
    // APP_START -> SELF_INFO
    const start = new Uint8Array([1, 3, 0, 0, 0, 0, 0, 0, ...utf8("BruMesh")]);
    const f = await command(start, [5]);
    if (f[0] !== 5) throw new Error(tr("The radio refused the connection."));
    const v = new DataView(f.buffer, f.byteOffset, f.byteLength);
    S.self = {
      txPower: v.getInt8(2), pubkey: hex(f.slice(4, 36)), freq: v.getUint32(48, true) / 1000,
      name: new TextDecoder().decode(f.slice(58)).replace(/\0.*$/, ""),
    };
    S.chan = await channel();
    S.status = "";
  }
  // the dedicated channel: found by its secret, or written into an empty slot (never over another)
  async function channel() {
    const secret = await channelSecret(WDL.channel);
    let empty = null;
    for (let idx = 0; idx < 40; idx++) {
      let f;
      try { f = await command(new Uint8Array([31, idx]), [18], 3000); } catch { break; }
      if (f[0] !== 18) break;
      const name = new TextDecoder().decode(f.slice(2, 34)).replace(/\0.*$/, "");
      const key = f.slice(34, 50);
      if (hex(key) === hex(secret)) return { idx, secret, hash: (await sha256(secret))[0], added: false };
      if (empty === null && !name && key.every((b) => b === 0)) empty = idx;
    }
    if (empty === null) throw new Error(tr`No free channel slot on the radio: remove a channel, then connect again to add ${WDL.channel}.`);
    const frame = new Uint8Array(2 + 32 + 16);
    frame.set([32, empty]); frame.set(utf8(WDL.channel).slice(0, 31), 2); frame.set(secret, 34);
    const f = await command(frame, [0]);
    if (f[0] !== 0) throw new Error(tr("The radio refused the new channel."));
    return { idx: empty, secret, hash: (await sha256(secret))[0], added: true };
  }

  // ------------------------------------------------------------- hearing
  async function onRx(frame) {
    const snr = ((frame[1] << 24) >> 24) / 4, rssi = (frame[2] << 24) >> 24, pkt = parsePacket(frame.slice(3));
    if (!pkt || rssi >= WDL.carRssi) return;
    const L = S.listen;
    if (L && S.chan && pkt.type === 5 && pkt.path.length && pkt.payload[0] === S.chan.hash) {
      const text = await groupText(pkt.payload, S.chan.secret).catch(() => null);
      if (text && text.endsWith(L.token)) {
        const hop = pkt.path[0], direct = pkt.path.length === 1 ? snr : null, was = L.heard.get(hop);
        if (was === undefined || (direct !== null && (was === null || direct > was))) L.heard.set(hop, direct);
        changed();
        return;
      }
    }
    // in passing: the repeater heard directly (last hop of a flood, or a repeater's own advert)
    let hop = null;
    if ((pkt.route === 0 || pkt.route === 1) && pkt.path.length && pkt.type !== 9) hop = pkt.path[pkt.path.length - 1];
    else if (pkt.type === 4 && !pkt.path.length && pkt.payload.length > 100 && (pkt.payload[100] & 15) === 2) hop = hex(pkt.payload.slice(0, 4));
    if (!hop || !S.gps) return;
    const best = S.rxHeard.get(hop);
    if (!best || snr > best.snr) S.rxHeard.set(hop, { snr, fix: { ...S.gps } });
  }
  function flushRx(force) {
    if (!S.rxHeard.size) return;
    const now = Date.now() / 1000, first = [...S.rxHeard.values()][0].fix;
    if (!force && now - S.rxSince < WDL.rxFlushS && S.gps && metres(first, S.gps) < WDL.minMoveM) return;
    for (const [hop, h] of S.rxHeard) queue({ type: "RX", ...where(h.fix), heard_repeats: heardText([[hop, h.snr]]) });
    S.rxHeard.clear(); S.rxSince = now;
  }

  // ------------------------------------------------------------- smart ping
  // An automatic ping waits where it would teach the model nothing: in a 100 m square this phone
  // already pinged today (the server counts one ping per contributor, UTC day and square: the
  // same lattice, planner.Proj around the region centre), or in a map cell that already holds
  // fullCell pings over the last 30 days. Every ping is relayed by every repeater that hears it:
  // the airtime goes to places the map does not know yet. A manual ping never waits.
  function proj() {
    const r = (env.report().meta && env.report().meta.region) || {};
    const lat0 = Number.isFinite(r.lat) ? r.lat : 50.8503, lon0 = Number.isFinite(r.lon) ? r.lon : 4.3517;
    return { lat0, lon0, kx: 111.32 * Math.cos(lat0 * Math.PI / 180), ky: 110.574 };
  }
  function xy(fix) { const P = proj(); return [(fix.lon - P.lon0) * P.kx, (fix.lat - P.lat0) * P.ky]; }
  function square(fix) {
    const [x, y] = xy(fix), s = WDL.squareM / 1000;
    return `${Math.round(x / s)},${Math.round(y / s)}`;
  }
  const today = () => Math.floor(Date.now() / 86400000);
  function squares() {
    try {
      const s = JSON.parse(storage.getItem(WDL.squaresKey) || "null");
      if (s && s.day === today() && Array.isArray(s.keys)) return s;
    } catch { /* unreadable: start the day again */ }
    return { day: today(), keys: [] };
  }
  function markSquare(fix) {
    const s = squares(), k = square(fix);
    if (!s.keys.includes(k)) s.keys.push(k);
    try { storage.setItem(WDL.squaresKey, JSON.stringify(s)); } catch { /* full or private */ }
  }
  function cellPings(fix) {
    const C = W().cells;
    if (!C || !Array.isArray(C.rows) || !C.step_m) return 0;
    const s = C.step_m / 1000;
    if (!S.cellIndex || S.cellIndex.src !== C) {
      const map = new Map();
      for (const [lat, lon, n] of C.rows) {
        const [x, y] = xy({ lat, lon });
        map.set(`${Math.round(x / s)},${Math.round(y / s)}`, n);
      }
      S.cellIndex = { src: C, map };
    }
    const [x, y] = xy(fix);
    return S.cellIndex.map.get(`${Math.round(x / s)},${Math.round(y / s)}`) || 0;
  }
  const smart = () => { try { return storage.getItem(WDL.smartKey) !== "0"; } catch { return true; } };
  // why an automatic ping waits at ``fix``, or null to ping
  function deferred(fix) {
    if (!smart()) return null;
    if (squares().keys.includes(square(fix))) return { why: "square" };
    const n = cellPings(fix);
    return n >= WDL.fullCell ? { why: "cell", n } : null;
  }
  function setSmart(on) {
    try { storage.setItem(WDL.smartKey, on ? "1" : "0"); } catch { /* private mode */ }
    S.deferred = null; S.skipped = 0;
    changed();
  }

  // ------------------------------------------------------------- pinging
  function where(fix) {
    const out = { lat: +fix.lat.toFixed(6), lon: +fix.lon.toFixed(6), timestamp: Math.round(fix.ts), accuracy_m: Math.round(fix.acc), client: "brumesh-pwa" };
    if (Number.isFinite(fix.alt)) Object.assign(out, { altitude: Math.round(fix.alt), altitude_ref: "ellipsoid" });
    if (S.self) {
      out.contact = S.self.pubkey.slice(0, 8).toUpperCase();
      out.power = `${(10 ** (S.self.txPower / 10) / 1000).toFixed(3)}w`;
      out.radio_freq = S.self.freq.toFixed(3);
    }
    return out;
  }
  function fixOk() {
    const g = S.gps;
    return !!g && g.acc <= WDL.maxAccuracyM && Date.now() / 1000 - g.ts <= WDL.maxFixAgeS;
  }
  function waitS() { return S.last ? Math.max(0, Math.ceil(WDL.minGapS - (Date.now() / 1000 - S.last.ts))) : 0; }
  async function ping() {
    if (S.busy || !S.chan || !fixOk() || waitS()) return;
    S.busy = true;
    const fix = { ...S.gps, ts: Date.now() / 1000 };
    const token = hex(crypto.getRandomValues(new Uint8Array(4)));
    S.listen = { token, heard: new Map() };
    S.last = fix;
    changed();
    try {
      const frame = new Uint8Array([3, 0, S.chan.idx, 0, 0, 0, 0, ...utf8(`bm ${token}`)]);
      new DataView(frame.buffer).setUint32(3, Math.floor(fix.ts), true);
      const f = await command(frame, [0, 6]);
      if (f[0] === 1) throw new Error(tr("The radio could not send the ping."));
      S.sent++;
      markSquare(fix);
      await new Promise((r) => setTimeout(r, WDL.listenMs));
      const heard = S.listen.heard;
      if (heard.size) S.answered++;
      queue({ type: "TX", ...where(fix), heard_repeats: heardText(heard) });
      S.history.unshift({ ts: fix.ts, heard: [...heard] });
      S.history.length = Math.min(S.history.length, 8);
      upload();
    } catch (e) {
      S.error = e.message || String(e);
    } finally {
      S.listen = null; S.busy = false; changed();
    }
  }
  function tick() {
    flushRx(false);
    if (S.auto && !S.busy && fixOk() && !waitS()) {
      if (smart()) {
        const was = S.deferred, now = deferred(S.gps);
        if (now && (!was || was.why !== now.why || square(S.gps) !== S.deferredAt)) S.skipped++;
        S.deferred = now;
        S.deferredAt = now ? square(S.gps) : null;
        if (!now) ping();
      } else {
        S.deferred = null;
        if (!S.last || metres(S.last, S.gps) >= WDL.minMoveM) ping();
      }
    }
    changed();
  }
  async function wakeLock() {
    try { if (S.auto && "wakeLock" in nav && env.visible()) S.wake = await nav.wakeLock.request("screen"); } catch { /* the screen may sleep */ }
  }
  function start() {
    S.auto = true; wakeLock();
  }
  function stop() {
    S.auto = false;
    if (S.wake) { S.wake.release().catch(() => {}); S.wake = null; }
    flushRx(true); upload();
  }
  function gps() {
    if (S.watch !== null || !nav.geolocation) return;
    S.watch = nav.geolocation.watchPosition((p) => {
      S.gps = { lat: p.coords.latitude, lon: p.coords.longitude, acc: p.coords.accuracy, alt: p.coords.altitude, ts: p.timestamp / 1000 };
    }, (e) => { S.error = tr`Position unavailable: ${e.message}`; changed(); }, { enableHighAccuracy: true, maximumAge: 5000, timeout: 30000 });
  }
  // the position is followed while a radio is connected (a manual ping needs one), never after
  function gpsOff() {
    if (S.watch !== null) nav.geolocation.clearWatch(S.watch);
    S.watch = S.gps = null;
  }

  // ------------------------------------------------------------- upload queue
  function loadQueue() { try { return JSON.parse(storage.getItem(WDL.queueKey) || "[]"); } catch { return []; } }
  function saveQueue(q) { try { storage.setItem(WDL.queueKey, JSON.stringify(q.slice(-WDL.queueMax))); } catch { /* full or private */ } }
  function queue(item) { const q = loadQueue(); q.push(item); saveQueue(q); }
  let uploading = false;
  async function upload() {
    const w = W();
    if (uploading || !w.upload_url || !w.public_key) return;
    uploading = true;
    try {
      for (let q = loadQueue(); q.length; q = loadQueue()) {
        const batch = q.slice(0, 50);
        const res = await env.fetch(w.upload_url, {
          method: "POST", headers: { "Content-Type": "application/json", "X-API-Key": w.public_key }, body: JSON.stringify({ data: batch }),
        });
        if (res.status === 429 || res.status >= 500) break;            // try again later
        if (res.ok) { const b = await res.json(); S.uploaded += (b.accepted || 0) + (b.duplicates || 0); }
        saveQueue(loadQueue().slice(batch.length));                     // accepted, or refused for good
      }
    } catch { /* offline: the queue waits */ } finally { uploading = false; changed(); }
  }

  // ------------------------------------------------------------- the buttons of the card
  const ACTIONS = {
    connect: async () => {
      gps();
      try { await connect(); } catch (e) { if (!S.device) gpsOff(); throw e; }   // no radio, or the picker was closed
    },
    disconnect: () => { stop(); S.device?.gatt.disconnect(); gpsOff(); },
    start: () => { gps(); start(); },
    stop: () => stop(),
    ping: () => ping(),
    upload: () => upload(),
  };
  async function run(action) {
    try {
      await ACTIONS[action]();
    } catch (e) {
      if (e && e.name === "NotFoundError") S.error = "";            // the picker was closed
      else S.error = (e && e.message) || String(e);
      S.status = "";
    }
    changed();
  }

  return {
    state: S,
    /** Whether this browser can reach a radio: Web Bluetooth, on a secure page. */
    available: () => !!(nav.bluetooth && env.secure),
    subscribe(f) { listeners.add(f); return () => listeners.delete(f); },
    version: () => version,
    run, connect, ping, gps, start, stop, tick, upload, flushRx, onFrame, loadQueue, deferred, square, smart, setSmart, waitS, fixOk,
    wakeLock,
  };
}
