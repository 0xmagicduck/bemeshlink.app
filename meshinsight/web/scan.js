  // ------------------------------------------------------------ street scan (pilot)
  // Pictures every few metres from the phone's camera, each with its GPS fix, sent in short
  // batches straight to the private bucket through URLs the server presigns for one picture at a
  // time. No radio, no ping: MeshMapper stays the only app that pings. The capture pauses when the
  // page leaves the foreground (browsers stop the camera and slow the GPS there).
  const SCN = {
    api: "/api/v1/scan",
    spacingM: 4,              // a picture every 4 m walked
    turnDeg: 35,              // or when the camera turned this much
    minGapMs: 1200,
    maxFixAgeMs: 5000,
    maxSide: 1600,            // longest side of a picture, px, unless the server sets capture_max_side
    qualities: [0.82, 0.72, 0.62, 0.5],
    batch: 6,                 // pictures per upload batch
    putTries: 3,
    pollMs: 5000,
  };
  const SCS = {
    cfg: null, sid: null, token: null, offsetS: 0, stream: null, watch: null, fix: null, compass: null, wake: null,
    shots: [], recording: false, paused: false, startedMs: 0, last: null, timer: null, clock: null, chain: Promise.resolve(),
    sent: 0, polling: null, status: "", starting: false, readyTimer: null,
  };
  const scI18n = (() => {
    try {
      const el = typeof document !== "undefined" && document.getElementById("scan-i18n");
      return el ? JSON.parse(el.textContent) : {};
    } catch (e) { return {}; }
  })();
  const T = (s) => scI18n[s] || s;
  const scFmt = (s, ...v) => T(s).replace(/\{(\d+)\}/g, (_, i) => String(v[+i]));

  function scMetres(a, b) {
    const r = Math.PI / 180, x = (b.lon - a.lon) * r * Math.cos(((a.lat + b.lat) / 2) * r), y = (b.lat - a.lat) * r;
    return 6371000 * Math.hypot(x, y);
  }
  function scAngle(a, b) {
    const d = Math.abs(((a - b) % 360 + 360) % 360);
    return Math.min(d, 360 - d);
  }
  // Start waits for a recent fix at least as precise as the server requires
  function scFixReady(fix, nowMs, cfg) {
    return !!fix && nowMs - fix.t <= SCN.maxFixAgeMs && fix.acc <= cfg.max_gps_accuracy_m;
  }
  // null: take a picture now; otherwise why not
  function scWhyNot(st, fix, nowMs, cfg) {
    if (!st.recording) return "stopped";
    if (st.paused) return "paused";
    if (st.shots.length >= cfg.max_images) return "full";
    if (!fix) return "no-fix";
    if (nowMs - fix.t > SCN.maxFixAgeMs) return "stale-fix";
    if (fix.acc > cfg.max_gps_accuracy_m) return "imprecise";
    if (!st.last) return null;
    if (nowMs - st.last.t < SCN.minGapMs) return "too-soon";
    if (scMetres(st.last, fix) >= SCN.spacingM) return null;
    const h = st.compass !== null ? st.compass : null;
    if (h !== null && st.last.heading !== null && scAngle(h, st.last.heading) >= SCN.turnDeg) return null;
    return "not-moved";
  }
  async function scSha256Hex(blob) {
    const d = new Uint8Array(await crypto.subtle.digest("SHA-256", await blob.arrayBuffer()));
    return Array.from(d, (b) => b.toString(16).padStart(2, "0")).join("");
  }
  // MD5 (RFC 1321) of a byte array: Web Crypto has none, and the bucket checks a signed Content-MD5
  function scMd5Hex(bytes) {
    const K = new Int32Array(64), S = [7, 12, 17, 22, 5, 9, 14, 20, 4, 11, 16, 23, 6, 10, 15, 21];
    for (let i = 0; i < 64; i++) K[i] = Math.floor(Math.abs(Math.sin(i + 1)) * 4294967296);
    const n = bytes.length, blocks = ((n + 8) >>> 6) + 1, w = new Int32Array(blocks * 16);
    for (let i = 0; i < n; i++) w[i >> 2] |= bytes[i] << ((i % 4) * 8);
    w[n >> 2] |= 0x80 << ((n % 4) * 8);
    w[blocks * 16 - 2] = (n * 8) | 0;
    w[blocks * 16 - 1] = Math.floor(n / 536870912);
    let a0 = 0x67452301, b0 = 0xefcdab89 | 0, c0 = 0x98badcfe | 0, d0 = 0x10325476;
    for (let o = 0; o < w.length; o += 16) {
      let a = a0, b = b0, c = c0, d = d0;
      for (let i = 0; i < 64; i++) {
        let f, g;
        if (i < 16) { f = (b & c) | (~b & d); g = i; }
        else if (i < 32) { f = (d & b) | (~d & c); g = (5 * i + 1) % 16; }
        else if (i < 48) { f = b ^ c ^ d; g = (3 * i + 5) % 16; }
        else { f = c ^ (b | ~d); g = (7 * i) % 16; }
        const s = S[(i >> 4) * 4 + (i % 4)], t = (a + f + K[i] + w[o + g]) | 0;
        a = d; d = c; c = b;
        b = (b + ((t << s) | (t >>> (32 - s)))) | 0;
      }
      a0 = (a0 + a) | 0; b0 = (b0 + b) | 0; c0 = (c0 + c) | 0; d0 = (d0 + d) | 0;
    }
    let hex = "";
    for (const v of [a0, b0, c0, d0]) for (let k = 0; k < 4; k++) hex += ((v >>> (k * 8)) & 255).toString(16).padStart(2, "0");
    return hex;
  }
  function scToBlob(canvas, q) {
    return new Promise((resolve) => canvas.toBlob((b) => resolve(b), "image/jpeg", q));
  }
  async function scGrab(video, cfg) {
    const w = video.videoWidth, h = video.videoHeight;
    if (!w || !h) return null;
    const k = Math.min(1, (cfg.capture_max_side || SCN.maxSide) / Math.max(w, h));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(w * k); canvas.height = Math.round(h * k);
    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    for (const q of SCN.qualities) {
      const b = await scToBlob(canvas, q);
      if (b && b.size <= cfg.max_image_bytes) return b.size >= cfg.min_image_bytes ? b : null;
    }
    return null;
  }
  async function scApi(method, path, body) {
    const headers = { "Content-Type": "application/json" };
    if (SCS.token) headers.Authorization = "Bearer " + SCS.token;
    const r = await fetch(SCN.api + path, { method, headers, body: body ? JSON.stringify(body) : undefined, cache: "no-store" });
    let data = {};
    try { data = await r.json(); } catch (e) { /* empty body */ }
    return { status: r.status, data };
  }

  // ------------------------------------------------------------ session
  async function scBegin() {
    const t0 = Date.now();
    const r = await scApi("POST", "/sessions", { consent: SCS.cfg.consent_version, accepted: true, lang: document.documentElement.lang,
      device: (navigator.userAgent || "").slice(0, 80) });
    const t1 = Date.now();
    if (r.status !== 201) throw new Error(r.data.error || "HTTP " + r.status);
    SCS.sid = r.data.scan_id; SCS.token = r.data.token; SCS.cfg = { ...SCS.cfg, ...r.data.limits };
    SCS.offsetS = (r.data.server_time_ms - (t0 + t1) / 2) / 1000;
    SCS.clock = { offset_s: SCS.offsetS, rtt_s: (t1 - t0) / 1000 };
    await scApi("POST", `/sessions/${SCS.sid}/clock`, SCS.clock);
  }
  // presign the next batch, then PUT each picture straight to the bucket
  async function scFlush(all) {
    while (true) {
      const todo = SCS.shots.filter((s) => !s.sent && s.tries < SCN.putTries);
      if (!todo.length || (!all && todo.length < SCN.batch)) return;
      const batch = todo.slice(0, Math.min(SCS.cfg.batch_max || 10, SCN.batch));
      const r = await scApi("POST", `/sessions/${SCS.sid}/presign`, { images: batch.map((s) => s.meta) });
      if (r.status !== 200) {
        batch.forEach((s) => { s.tries = SCN.putTries; s.error = r.data.error || "HTTP " + r.status; });
        continue;
      }
      for (const u of r.data.uploads) {
        const shot = SCS.shots[u.idx];
        try {
          const put = await fetch(u.url, { method: "PUT", headers: u.headers, body: shot.blob });
          if (!put.ok) throw new Error("HTTP " + put.status);
          shot.sent = true;
          SCS.sent += 1;
        } catch (e) {
          shot.tries += 1;
          shot.error = String(e.message || e);
        }
      }
      scRender();
    }
  }
  function scQueue(fn) {
    SCS.chain = SCS.chain.then(fn).catch((e) => { SCS.status = T("Upload problem: ") + (e.message || e); scRender(); });
    return SCS.chain;
  }
  async function scShoot(video) {
    const fix = SCS.fix, now = Date.now();
    if (scWhyNot(SCS, fix, now, SCS.cfg) !== null) return false;
    SCS.last = { lat: fix.lat, lon: fix.lon, t: now, heading: SCS.compass };
    const blob = await scGrab(video, SCS.cfg);
    if (!blob) return false;
    const idx = SCS.shots.length;
    const meta = { idx, size: blob.size, sha256: await scSha256Hex(blob), md5: scMd5Hex(new Uint8Array(await blob.arrayBuffer())), type: "image/jpeg", lat: fix.lat, lon: fix.lon,
      accuracy_m: fix.acc, ts_ms: now, heading: SCS.compass, course: fix.course, speed: fix.speed };
    SCS.shots.push({ idx, blob, meta, sent: false, tries: 0 });
    scRender();
    scQueue(() => scFlush(false));
    return true;
  }
  // after Stop: send what is left, then ask the server to check and queue the scan
  async function scFinish() {
    for (let round = 0; round < 3; round++) {
      SCS.shots.forEach((s) => { if (!s.sent) s.tries = Math.min(s.tries, SCN.putTries - 1); });
      await scFlush(true);
      const r = await scApi("POST", `/sessions/${SCS.sid}/finalize`, { count: SCS.shots.length });
      if (r.status === 202 || r.status === 200) return r.data;
      if (r.status === 409 && r.data.error === "incomplete") {
        for (const i of [...(r.data.missing || []), ...(r.data.invalid || [])]) {
          if (SCS.shots[i]) { SCS.shots[i].sent = false; SCS.shots[i].tries = 0; SCS.sent -= 1; }
        }
        continue;
      }
      if (r.status === 503) { await new Promise((ok) => setTimeout(ok, 3000)); continue; }
      throw Object.assign(new Error(r.data.error || "HTTP " + r.status), { status: r.status, data: r.data });
    }
    throw Object.assign(new Error("incomplete"), { status: 409 });
  }

  // ------------------------------------------------------------ page
  const $id = (id) => document.getElementById(id);
  const STATE_TEXT = {
    received: "Received: checking the pictures.", queued: "Waiting in the queue.", processing: "Being processed.",
    done: "Finished. Thank you!", rescan: "To rescan: the pictures are not enough to measure this street.",
    failed: "Failed.",
  };
  const REASONS = {
    "too-few-usable": "too few usable pictures", "gps-imprecise": "GPS not precise enough",
    "gps-frozen": "GPS accuracy never changed (position probably not from GPS)", "too-short": "path too short",
    "single-angle": "the camera faced one direction only", "no-orientation": "no compass direction",
    abandoned: "the upload was never completed", cancelled: "cancelled", "too-many-attempts": "processing failed several times",
  };
  const ERRORS = {
    queue_full: "Too many scans are waiting to be processed: try again later.",
    too_many_open_scans: "Too many scans are running right now: try again in a few minutes.",
    daily_quota: "Daily limit of scans from this connection reached.",
    daily_volume: "The pilot's daily volume is reached: try again tomorrow.",
    rate_limited: "Too many requests: wait a minute.",
  };
  function scRender() {
    if (typeof document === "undefined" || !$id("sc-shots")) return;
    $id("sc-shots").textContent = SCS.shots.length;
    $id("sc-sent").textContent = SCS.sent;
    $id("sc-acc").textContent = SCS.fix ? Math.round(SCS.fix.acc) : "–";
    const s = SCS.startedMs ? Math.floor((Date.now() - SCS.startedMs) / 1000) : 0;
    $id("sc-time").textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    $id("sc-status").textContent = SCS.status;
    $id("sc-paused").hidden = !SCS.paused;
    if (!SCS.recording && SCS.cfg && !$id("sc-live").hidden && !$id("sc-start").hidden) {
      const ready = scFixReady(SCS.fix, Date.now(), SCS.cfg);
      $id("sc-start").disabled = !ready || SCS.starting;
      if (!SCS.starting) SCS.status = ready ? T("Ready. Press Start and walk.")
        : scFmt("Waiting for a precise GPS fix (at most {0} m): stay outdoors, away from tall walls.", SCS.cfg.max_gps_accuracy_m);
      $id("sc-status").textContent = SCS.status;
    }
  }
  function scShowState(data) {
    const order = ["received", "queued", "processing", "final"];
    const st = data.state, at = ["done", "rescan", "failed"].includes(st) ? 3 : order.indexOf(st);
    document.querySelectorAll("#sc-states li").forEach((li, i) => {
      li.classList.toggle("on", i <= at && st !== "failed" && st !== "rescan");
      li.classList.toggle("bad", i <= at && (st === "failed" || st === "rescan"));
    });
    let text = T(STATE_TEXT[st] || st);
    const reasons = (data.verdict && data.verdict.reasons) || (data.reason ? [data.reason] : []);
    if (reasons.length) text += " " + reasons.map((r) => T(REASONS[r] || r)).join(", ") + ".";
    if (st === "queued" && data.ahead) text += " " + scFmt("{0} scan(s) ahead.", data.ahead);
    $id("sc-result").textContent = text;
    $id("sc-again").hidden = !["done", "rescan", "failed"].includes(st);
  }
  async function scPoll() {
    const r = await scApi("GET", `/sessions/${SCS.sid}`);
    if (r.status === 200) {
      scShowState(r.data);
      if (["done", "rescan", "failed"].includes(r.data.state)) return;
    }
    SCS.polling = setTimeout(scPoll, SCN.pollMs);
  }
  function scOnFix(p) {
    const c = p.coords;
    SCS.fix = { lat: c.latitude, lon: c.longitude, acc: c.accuracy, t: Date.now(),
      course: Number.isFinite(c.heading) ? c.heading : null, speed: Number.isFinite(c.speed) ? c.speed : null };
    scRender();
  }
  function scOnOrientation(e) {
    if (typeof e.webkitCompassHeading === "number") SCS.compass = e.webkitCompassHeading;
    else if (e.absolute && typeof e.alpha === "number") SCS.compass = (360 - e.alpha) % 360;
  }
  async function scWake() {
    try { if (navigator.wakeLock && !SCS.wake) SCS.wake = await navigator.wakeLock.request("screen"); } catch (e) { SCS.wake = null; }
  }
  async function scCamera() {
    SCS.stream = await navigator.mediaDevices.getUserMedia({ audio: false,
      // 4K when the camera offers it (the browser falls back to its best mode): the server keeps up to
      // capture_max_side px, and the 3D scene is trained at that resolution
      video: { facingMode: { ideal: "environment" }, width: { ideal: 3840 }, height: { ideal: 2160 } } });
    const v = $id("sc-video");
    v.srcObject = SCS.stream;
    await v.play().catch(() => {});
  }
  async function scAllow() {
    $id("sc-perm-error").hidden = true;
    try {
      if (typeof DeviceOrientationEvent !== "undefined" && typeof DeviceOrientationEvent.requestPermission === "function") {
        await DeviceOrientationEvent.requestPermission().catch(() => "denied");      // iOS: optional
      }
      window.addEventListener("deviceorientationabsolute", scOnOrientation);
      window.addEventListener("deviceorientation", scOnOrientation);
      await scCamera();
      await new Promise((ok, ko) => navigator.geolocation.getCurrentPosition((p) => { scOnFix(p); ok(); }, ko,
        { enableHighAccuracy: true, timeout: 20000 }));
      SCS.watch = navigator.geolocation.watchPosition(scOnFix, () => {}, { enableHighAccuracy: true, maximumAge: 0 });
      $id("sc-consent").hidden = true;
      $id("sc-live").hidden = false;
      if (!SCS.readyTimer) SCS.readyTimer = setInterval(scRender, 1000);    // a fix goes stale without new ones
      scRender();
    } catch (e) {
      $id("sc-perm-error").textContent = T("Camera or location refused: allow both in the browser settings, then reload the page.");
      $id("sc-perm-error").hidden = false;
    }
  }
  async function scStart() {
    if (!scFixReady(SCS.fix, Date.now(), SCS.cfg)) { scRender(); return; }
    $id("sc-start").disabled = true;
    SCS.starting = true;
    try {
      await scBegin();
    } catch (e) {
      SCS.starting = false;
      SCS.status = T("Could not start: ") + T(ERRORS[e.message] || e.message);
      scRender();
      $id("sc-status").textContent = SCS.status;
      return;
    }
    SCS.starting = false;
    SCS.recording = true; SCS.startedMs = Date.now(); SCS.shots = []; SCS.sent = 0; SCS.last = null;
    await scWake();
    $id("sc-start").hidden = true; $id("sc-stop").hidden = false; $id("sc-cancel").hidden = false;
    SCS.status = T("Recording: walk at a normal pace.");
    const v = $id("sc-video");
    SCS.timer = setInterval(() => {
      if (SCS.startedMs && Date.now() - SCS.startedMs > SCS.cfg.max_capture_s * 1000) { scStop(); return; }
      scShoot(v).catch(() => {});
      scRender();
    }, 400);
  }
  async function scStop() {
    if (!SCS.recording) return;
    SCS.recording = false;
    clearInterval(SCS.timer);
    $id("sc-stop").hidden = true; $id("sc-cancel").hidden = true;
    if (SCS.wake) { SCS.wake.release().catch(() => {}); SCS.wake = null; }
    SCS.status = T("Sending the last pictures…");
    scRender();
    await scQueue(async () => {});
    $id("sc-live").hidden = true; $id("sc-done").hidden = false;
    if (SCS.shots.length < (SCS.cfg.min_images || 1)) {
      await scApi("DELETE", `/sessions/${SCS.sid}`);
      scShowState({ state: "failed", reason: "too-few-usable" });
      return;
    }
    try {
      const data = await scFinish();
      SCS.shots.forEach((s) => { s.blob = null; });          // the bucket has them: free the memory
      scShowState(data);
      scPoll();
    } catch (e) {
      $id("sc-result").textContent = T("Some pictures could not be sent. Check the connection and try again.");
      $id("sc-retry").hidden = false;
    }
  }
  async function scCancel() {
    SCS.recording = false;
    clearInterval(SCS.timer);
    if (SCS.sid) await scApi("DELETE", `/sessions/${SCS.sid}`);
    location.reload();
  }
  function scOnVisibility() {
    const hidden = document.visibilityState === "hidden";
    SCS.paused = hidden && SCS.recording;
    if (!hidden && SCS.recording) {
      scWake();
      if (!SCS.stream || SCS.stream.getVideoTracks().every((t) => t.readyState === "ended")) scCamera().catch(() => {});
    }
    if (!hidden) SCS.wake = SCS.wake && !SCS.wake.released ? SCS.wake : null;
    scRender();
  }
  async function scInit() {
    const r = await scApi("GET", "");
    if (r.status !== 200) { $id("sc-consent").hidden = true; $id("sc-off").hidden = false; return; }
    SCS.cfg = r.data;
    $id("sc-retention").textContent = r.data.retention_days;
    $id("sc-agree").addEventListener("change", (e) => { $id("sc-allow").disabled = !e.target.checked; });
    $id("sc-allow").addEventListener("click", scAllow);
    $id("sc-start").addEventListener("click", scStart);
    $id("sc-stop").addEventListener("click", scStop);
    $id("sc-cancel").addEventListener("click", scCancel);
    $id("sc-retry").addEventListener("click", async () => {
      $id("sc-retry").hidden = true;
      try { scShowState(await scFinish()); scPoll(); } catch (e) { $id("sc-retry").hidden = false; }
    });
    $id("sc-again").addEventListener("click", () => location.reload());
    document.addEventListener("visibilitychange", scOnVisibility);
    if (!window.isSecureContext || !navigator.mediaDevices || !navigator.geolocation) {
      $id("sc-perm-error").textContent = T("This browser cannot use the camera and location here (HTTPS is required).");
      $id("sc-perm-error").hidden = false;
    }
  }
  if (typeof document !== "undefined" && document.getElementById && document.getElementById("scan-app")) scInit();
