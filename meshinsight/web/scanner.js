// The 3D scan of a repeater, on its owner's page: photos from the phone's camera or its library, kept on the device until the
// site has them, then how far the model is, and the model itself. The other side is scans.py; scanprep.py says what makes a scan fail.
(() => {
  const RAD = Math.PI / 180;
  const sin = (d) => Math.sin(d * RAD), cos = (d) => Math.cos(d * RAD), clamp = (v, low, high) => Math.max(low, Math.min(high, v));
  const turn = (d) => ((d % 360) + 360) % 360, wrap = (d) => turn(d + 180) - 180;

  /* ---------------------------------------------------------------- where the camera stands, seen from the repeater */
  // The phone's axes on the ground (solar.js: attitude): rows east, north, up; columns right edge, top edge, out of the screen
  function attitude(alpha, beta, gamma) {
    const [sa, ca, sb, cb, sc, cc] = [sin(alpha), cos(alpha), sin(beta), cos(beta), sin(gamma), cos(gamma)];
    return [[ca * cc - sa * sb * sc, -cb * sa, cc * sa * sb + ca * sc], [cc * sa + ca * sb * sc, ca * cb, sa * sc - ca * cc * sb], [-cb * sc, sb, cb * cc]];
  }
  // With the repeater in the middle of the picture, the way out of the screen is the way from the repeater to the camera, whatever the distance
  const view = (R) => ({ az: turn(Math.atan2(R[0][2], R[1][2]) / RAD), el: Math.asin(clamp(R[2][2], -1, 1)) / RAD });
  const apart = (a, b) => Math.acos(clamp(sin(a.el) * sin(b.el) + cos(a.el) * cos(b.el) * cos(a.az - b.az), -1, 1)) / RAD;

  /* ---------------------------------------------------------------- the views to fill */
  // `need`: the place that asks for this height. "down": one can walk around the repeater; "up": it stays on its mast, seen from the ground
  const RINGS = [
    { ring: "top", from: 60, to: 91, cells: 3, need: "" },
    { ring: "above", from: 28, to: 60, cells: 12, need: "down" },
    { ring: "level", from: -12, to: 28, cells: 18, need: "down" },
    { ring: "below", from: -60, to: -12, cells: 24, need: "up" },        // as many as the least photos of a scan
    { ring: "under", from: -91, to: -60, cells: 3, need: "" },
  ];
  const ringOf = (el) => RINGS.find((r) => el >= r.from && el < r.to);
  function cellOf({ az, el }) {
    const r = ringOf(el);
    return `${r.ring}:${Math.floor(turn(az) / (360 / r.cells)) % r.cells}`;
  }
  /** The views still to take: [{ cell, r, az }], `az` the middle of each. */
  function empty(shots, place) {
    const seen = new Set(shots.map(cellOf));
    return RINGS.filter((r) => r.need === place).flatMap((r) => Array.from({ length: r.cells }, (_, i) => ({ cell: `${r.ring}:${i}`, r, az: (i + 0.5) * 360 / r.cells })))
      .filter(({ cell }) => !seen.has(cell));
  }
  const wanted = (place) => RINGS.reduce((sum, r) => sum + (r.need === place ? r.cells : 0), 0);
  /** The next view to take. `side`: degrees to walk, + to one's left (clockwise from above); `up`: degrees to raise the phone.
      `wall`: { az, ahead }, an azimuth nobody can walk past, found while walking that way: it leaves one way to every view. */
  function toward(now, shots, place, wall = null) {
    let best = null;
    for (const { cell, r, az } of empty(shots, place)) {
      const left = turn(az - now.az), side = wall === null ? wrap(left) : left > turn(wall.az - now.az) ? left - 360 : left, el = clamp(now.el, r.from + 6, r.to - 6);
      // the height one is at first, and always the same way round: nobody follows a page that changes its mind
      const cost = (Math.abs(side) > 180 ? Math.abs(side) : apart(now, { az, el })) + (r === ringOf(now.el) ? 0 : 400) + (side < 0 ? 40 : 0);
      if (!best || cost < best.cost) best = { cost, cell, az, el, side, up: el - now.el };
    }
    return best;
  }
  const ROUND = 9;
  /** Twelfths of the tour that hold a picture; scanprep.py refuses a scan under ROUND (SECTORS, ROUND). */
  const sides = (shots) => new Set(shots.map(({ az }) => Math.floor(turn(az) / 30))).size;
  /** After "I cannot go there": { wall, skipped }. A height out of reach goes whole. A wall met early turns the tour back, the other way
      round may be open; met from that other way or near the end, every empty view goes up to the next one photographed, or the wall. */
  function giveUp(goal, shots, skipped, place, wall) {
    const high = Math.abs(goal.up) > 3, ring = ringOf(goal.el), ahead = Math.sign(goal.side) || 1, far = (az) => turn(ahead * (az - goal.az));
    const here = shots.filter(({ el }) => ringOf(el) === ring), other = wall !== null && wall.ahead !== ahead, end = Math.min(other ? far(wall.az) : 360, ...here.map(({ az }) => far(az)));
    if (!high && !other && sides(here) < ROUND) return { wall: { az: turn(goal.az - ahead), ahead }, skipped };
    const lost = empty([...shots, ...skipped], place).filter(({ r, az }) => (high ? r === ring : far(az) < end));
    return { wall, skipped: [...skipped, ...lost.map(({ r, az }) => ({ az, el: (r.from + r.to) / 2 }))] };
  }

  // The chart, seen from above: the top in the middle, what is below at the rim. One cell as an SVG path in a square of 200, azimuth 0 at the bottom
  const RADII = { top: [0, 22], above: [24, 48], level: [50, 76], below: [78, 97], under: [98, 100] };
  function wedge(ring, i) {
    const { cells } = RINGS.find((r) => r.ring === ring), [r0, r1] = RADII[ring], a = i * 360 / cells + 1.2, b = (i + 1) * 360 / cells - 1.2;
    const at = (r, d) => `${(100 - r * sin(d)).toFixed(1)} ${(100 + r * cos(d)).toFixed(1)}`;
    return `M${at(r1, a)}A${r1} ${r1} 0 0 1 ${at(r1, b)}L${at(r0, b)}${r0 ? `A${r0} ${r0} 0 0 0 ${at(r0, a)}` : ""}Z`;
  }

  /* ---------------------------------------------------------------- when to press the shutter */
  const STEP = 12, NEXT = 6;  // degrees from every kept picture before another is worth taking; less into a view that has none, there counted along the way round
  const TURN = 5, SHAKE = 9;  // degrees a second: mean and peak of the gyroscope over STILL_MS
  const STILL_MS = 300, GAP_MS = 700;
  // `gyro`: [[ms, degrees a second]], oldest first
  function still(gyro, now) {
    const last = gyro.filter(([t]) => now - t <= STILL_MS).map(([, w]) => w);
    return last.length >= 4 && last.reduce((sum, w) => sum + w, 0) / last.length <= TURN && Math.max(...last) <= SHAKE;
  }
  /** null: now. Otherwise why not. `near`: without a gyroscope, the picture looks like the last one. */
  function wait({ paused, room, now, last, view: at, shots, fresh, near, still: calm }) {
    if (paused) return "paused";
    if (room <= 0) return "full";
    if (now - last < GAP_MS) return "soon";
    if (at ? shots.some((shot) => apart(shot, at) < (fresh ? NEXT * cos(at.el) : STEP)) : near) return "same";
    return calm ? null : "moving";
  }
  /** The one thing to say, a key of ADVICE. `begun`: the first photo is taken by hand, `first`: it was the last one, `goal`: toward()'s answer,
      `tour`: whether the gyroscope works, `round`: enough sides for a model, `more`: photos under the least. */
  function advise({ why, auto, begun, first, place, refused, blank, goal, tour, round, more }) {
    if (why === "paused" || why === "full") return why;
    if (!begun || blank) return "aim";
    if (refused > 1) return "dark";
    if (tour && !goal && !round) return "short";
    if (tour && !goal && more <= 0) return "done";
    if (why === null || why === "moving") return why || auto ? "still" : "ready";
    if (first && auto) return "first";
    if (!tour) return more > 0 ? "step" : "enough";
    if (!goal) return "more";
    // seen from the ground, coming closer is what lowers the point of view
    if (Math.abs(goal.up) > 3) return place === "up" ? (goal.up > 0 ? "back" : "closer") : goal.up > 0 ? "higher" : "lower";
    return goal.side > 0 ? "left" : "right";
  }

  /* ---------------------------------------------------------------- sharpness */
  // How much of the clear edges a 9-pixel blur would still remove, along four directions; the worst one counts, as a hand moves the
  // picture one way only. 1: razor sharp; null: too few edges to tell. On native pixels: a smaller copy hides the blur. Strong edges
  // speak first, over the noise of the sensor; the weak ones only for a direction left without any, as a long smear thins its own edges.
  function crisp(g, w, h, strong = 20, weak = 8, least = 100) {
    let worst = null;
    for (const s of [1, w, w + 1, w - 1]) {
      const sum = [0, 0], lost = [0, 0], n = [0, 0];
      for (let y = 6; y < h - 6; y += 2) for (let x = 6, i = y * w + 6; x < w - 6; x++, i++) {
        const d = Math.abs(g[i] - g[i - s]);
        if (d < weak) continue;
        const k = d < strong ? 1 : 0;
        n[k]++; sum[k] += d;
        lost[k] += Math.min(d, Math.abs(g[i + 4 * s] - g[i - 5 * s]) / 9);
      }
      const k = n[0] >= least ? 0 : n[1] >= least ? 1 : -1;
      if (k >= 0) worst = Math.min(worst ?? 1, 1 - lost[k] / sum[k]);
    }
    return worst;
  }
  /** Sharp enough beside the last ones kept? The scene decides the figure, so the scan is its own yardstick. */
  function clear(c, kept) {
    const last = kept.filter((x) => x != null).slice(-8).sort((a, b) => a - b);
    return (c ?? 0) >= (last.length < 3 ? 0.3 : 0.7 * last[last.length >> 1]);
  }
  const grey = (rgba) => { const g = new Uint8Array(rgba.length / 4); for (let i = 0, j = 0; j < g.length; i += 4, j++) g[j] = (rgba[i] * 77 + rgba[i + 1] * 150 + rgba[i + 2] * 29) >> 8; return g; };
  /** How far the picture moved between two small grey copies, their brightness set aside, as a share of the contrast of the scene:
      the same figure anywhere, about 0.2 for a tremor of under a degree. */
  function change(a, b) {
    const mean = (x) => x.reduce((s, v) => s + v, 0) / x.length, ma = mean(a), mb = mean(b);
    return a.reduce((s, v, i) => s + Math.abs(v - ma - b[i] + mb), 0) / (a.reduce((s, v) => s + Math.abs(v - ma), 0) || 1);
  }

  /** A copy of 32 x 32 brought to 8 x 8: a hand that sways by 2 degrees stays under 0.5 there, a step around the repeater does not. */
  const rough = (g) => Array.from({ length: 64 }, (_, i) => { let sum = 0; for (let k = 0; k < 16; k++) sum += g[((i >> 3) * 4 + (k >> 2)) * 32 + (i & 7) * 4 + (k & 3)]; return sum; });

  /* ---------------------------------------------------------------- import, numbers */
  /** The moments of a video to look at: `tries` in each window, one picture kept in each. */
  function moments(duration, most, tries = 4) {
    const from = Math.min(0.5, duration * 0.02), span = duration - 2 * from, windows = clamp(Math.round(span * 2), 1, most);
    return Array.from({ length: windows }, (_, i) => Array.from({ length: tries }, (_, k) => from + span * (i + (k + 0.5) / tries) / windows));
  }
  const fit = (w, h, most) => { const k = Math.min(1, most / Math.max(w, h)); return [Math.round(w * k), Math.round(h * k)]; };
  /** `most` of them at most, evenly spread. */
  const spread = (list, most) => (list.length <= most ? list : Array.from({ length: Math.max(0, most) }, (_, i) => list[Math.floor(i * list.length / most)]));
  /** A number nobody uses yet, at random: two devices that send at the same moment seldom take the same. */
  function free(used) {
    const left = Array.from({ length: 1000 }, (_, n) => n).filter((n) => !used.includes(n));
    return left[Math.floor(Math.random() * left.length)];
  }
  /** The photos of this device that the server had when it was `asked`, and has no more. */
  const gone = (photos, held, asked) => photos.filter((p) => p.sent && p.sent < asked && !held.includes(p.n));

  globalThis.scanner = { attitude, view, apart, RINGS, cellOf, empty, wanted, toward, sides, giveUp, wedge, still, wait, advise, crisp, clear, grey, change, rough, moments, fit, spread, free, gone };
  if (!globalThis.document) return;

  /* ================================================================ the page */
  const T = (s) => REPEATER_MESSAGES[s] || s;
  const LOCALE = PAGE_LANG === "en" ? "en-GB" : PAGE_LANG + "-BE";
  const API = "/api/v1/repeaters";
  const LONG = 2048;            // pixels of a photo's long side: the server works at 1600 (scanprep.py)
  const AT_ONCE = 2;            // photos on their way
  const REEL = 60;              // photos taken out of a video: it leaves room to add some for a missing side
  const ASK_MS = 10000;
  const FRESH_MS = 5000;        // how long the list of the photos the site holds is believed: another device may be sending too
  const $ = (id) => document.getElementById(id);
  const fill = (text, values) => text.replace(/\{(\w+)\}/g, (all, name) => values[name] ?? all);
  const count = (n) => Number(n).toLocaleString(LOCALE);
  const size = (bytes) => fill(T("{n} MB"), { n: (bytes / 1e6).toLocaleString(LOCALE, { maximumFractionDigits: bytes < 1e7 ? 1 : 0 }) });
  const BUSY = ["sent", "preparing", "building"];
  const ERRORS = {
    401: T("This page no longer holds this repeater: it was proven again elsewhere, or its data was erased. Reload the page, then prove it again."),
    403: T("This repeater is hidden. Show it again on the page “My node” first."),
    429: T("The site asks for a short pause."),
  };
  let own = null;               // the repeater on screen: its key and token, the scan as the server has it, and the photos of this device

  // not read out again when nothing changed
  function put(id, text) { if ($(id).textContent !== text) $(id).textContent = text; }
  function say(id, kind, text) { $(id).dataset.kind = kind; put(id, text); }

  async function call(me, method, path, body) {
    const headers = { Authorization: "Bearer " + me.token };
    if (body) headers["Content-Type"] = typeof body === "string" ? "application/json" : "image/jpeg";
    let response;
    try {
      response = await fetch(`${API}/${me.key}/${path}`, { method, headers, body, cache: "no-store", signal: AbortSignal.timeout?.(120000) });
      if (response.ok) return await response.json();
    } catch (error) { throw Object.assign(new Error(T("No connection to the site.")), { status: 0 }); }
    throw Object.assign(new Error(ERRORS[response.status] || T("The site does not answer right now.")), { status: response.status, after: Number(response.headers.get("Retry-After")) || 0 });
  }

  /* ---------------------------------------------------------------- what this device holds
     A photo counts once it is written here: a reload, a lock or a lost network loses none. Its bytes go once the site has it, its thumbnail stays. */
  let base, had = false;        // a promise of the database, of null where the browser keeps nothing: the bytes then stay in memory
  const storage = () => base ??= new Promise((done) => {
    const open = indexedDB.open("rp-scan", 1);
    open.onupgradeneeded = () => { for (const name of ["photos", "bytes", "scans"]) open.result.createObjectStore(name); };
    open.onsuccess = () => { open.result.onversionchange = () => open.result.close(); had = true; done(open.result); };
    open.onerror = () => done(null);
  }).catch(() => null);
  /** One transaction; what `work` asked for, once it is written for good. */
  async function within(stores, mode, work, again = true) {
    const db = await storage();
    if (!db && !had) return undefined;
    try {
      if (!db) throw new Error("storage lost");
      const tx = db.transaction(stores, mode), asked = work(...stores.map((name) => tx.objectStore(name)));
      await new Promise((done, failed) => { tx.oncomplete = done; tx.onabort = () => failed(tx.error); });
      return asked?.result;
    } catch (error) {
      if (error?.name === "QuotaExceededError") throw error;
      base = undefined;         // an iPhone cuts the database of a page left behind
      if (!again) throw error ?? new DOMException("", "QuotaExceededError");         // Safari gives a full disk no name
      return within(stores, mode, work, false);
    }
  }
  const stored = (id) => within(["photos", "bytes"], "readonly", (photos, all) => { const row = photos.get(id), bytes = all.get(id); return { get result() { return { ...row.result, bytes: bytes.result }; } }; });
  const save = (photo) => within(["photos"], "readwrite", (photos) => photos.put(photo, photo.id));
  const settle = (me) => within(["scans"], "readwrite", (scans) => scans.put({ place: me.place, wish: me.wish, sentAt: me.sentAt, sent: me.sent }, me.key)).catch(() => {});
  async function forget(me, list) {
    me.photos = me.photos.filter((p) => !list.includes(p));
    await within(["photos", "bytes"], "readwrite", (photos, bytes) => { for (const { id } of list) { photos.delete(id); bytes.delete(id); } }).catch(() => {});
  }

  /* ---------------------------------------------------------------- the scan as the server has it */
  const reach = (key) => IDBKeyRange.bound(key + ":", key + ";");
  document.addEventListener("rp-own", async ({ detail }) => {
    if (detail && own?.key === detail.key && own.token === detail.token) return load(Object.assign(own, detail));
    leave();
    if (!detail) return;
    const me = own = { ...detail, photos: [], place: "down", wish: false, sentAt: 0, adding: false, flying: new Set(), skipped: [], wall: null, blocked: "", trouble: "", delay: 0, known: false,
      scan: { state: "open", updated: null, sent: 0, note: null, ahead: 0, photos: [], limits: { least: 24, most: 90, bytes: 4 << 20 }, model: null } };
    const [photos, scan] = await Promise.all([within(["photos"], "readonly", (all) => all.getAll(reach(me.key))), within(["scans"], "readonly", (all) => all.get(me.key))]).catch(() => []);
    if (own !== me) return;
    Object.assign(me, scan);
    me.photos = photos ?? [];
    me.tour = me.photos.findLast((p) => p.az != null)?.tour;
    for (const input of document.querySelectorAll('[name="sc-place"]')) input.checked = input.value === me.place;
    $("sc-forgets").hidden = !!await storage();
    await load(me);
  });

  // given up: nothing of its scan stays in this browser, nor what was still on its way, here or in another tab
  const tabs = new BroadcastChannel("rp-given-up");
  document.addEventListener("rp-given-up", ({ detail: key }) => { tabs.postMessage(key); givenUp(key); });
  tabs.onmessage = ({ data: key }) => givenUp(key);
  async function givenUp(key) {
    const me = own?.key === key ? own : null;
    const erase = () => within(["photos", "bytes", "scans"], "readwrite", (photos, bytes, scans) => { photos.delete(reach(key)); bytes.delete(reach(key)); scans.delete(key); }).catch(() => {});
    if (me) Object.assign(me, { erasing: true, wish: false });
    if (me?.job) me.job.over = true;
    await erase();
    if (!me) return;
    while (me.job || me.flying.size) await new Promise((done) => setTimeout(done, 100));
    await erase();
    me.photos = [];
    if (own === me) load(me);         // the other tab: it says that this link opens nothing any more
  }

  function leave() {
    clearTimeout(own?.timer);
    clearTimeout(own?.resting);
    own = null;
    removeEventListener("devicemotion", moved);
    removeEventListener("deviceorientation", turned);
    Object.assign(sense, { lost: true, R: null, gyro: [] });
    say("sc-brought", "", "");
    if ($("sc-cam").open) $("sc-cam").close();
    look3d(null);
    $("rp-scan").hidden = true;
  }

  async function load(me) {
    const asked = Date.now();
    clearTimeout(me.timer);
    me.asking = true;
    try {
      await adopt(me, await call(me, "GET", "scan").finally(() => { me.asking = false; }), asked);
    } catch (error) {
      if (own !== me) return;
      if (error.status === 404) return leave();       // this site makes no scans
      if (me.known && waiting(me).length) rest(me, error);
      else {
        refused(me, error);
        if (!me.blocked) me.timer = setTimeout(load, ASK_MS * 2, me);
      }
      paint();
    }
  }
  async function adopt(me, scan, asked) {
    const lost = gone(me.photos, scan.photos, asked), busy = BUSY.includes(scan.state), redo = scan.state === "redo";
    // what this device never sent of a scan whose model is made
    const late = scan.state === "live" && scan.model ? me.photos.filter((p) => !p.sent && p.at < scan.model.created * 1000) : [];
    me.scan = { ...scan, photos: [...new Set([...scan.photos, ...me.photos.filter((p) => p.sent >= asked).map((p) => p.n)])] };
    if (lost.length || late.length) await forget(me, [...lost, ...late]);
    // sent since, from another device, or from here and the answer was lost: never a second time by itself. Another tab may have written when.
    const left = scan.sent !== me.sent, row = left && await within(["scans"], "readonly", (all) => all.get(me.key)).catch(() => {});
    if (own !== me) return;
    Object.assign(me, { known: true, asked, blocked: "" });
    me.missing = scan.state === "open" && lost.length ? lost.length : 0;
    if (!me.resting) me.trouble = "";
    const wish = !busy && !left && me.wish, sentAt = !busy && !redo ? 0 : left ? row?.sent === scan.sent && row.sentAt || asked : me.sentAt || asked;
    if (left || wish !== me.wish || sentAt !== me.sentAt) { Object.assign(me, { wish, sentAt, sent: scan.sent }); settle(me); }
    if (redo && me.photos.some((p) => p.at > me.sentAt)) me.adding = true;        // the page was closed while adding photos
    if (busy) {
      me.adding = false;
      if (!document.hidden) me.timer = setTimeout(load, ASK_MS, me);
    }
    paint();
    pump(me);
  }
  /** A token or a repeater that no longer opens the door stops everything; the rest is only trouble. */
  function refused(me, error) {
    if (error.status === 401 || error.status === 403) me.blocked = error.message;
    else me.trouble = error.status === undefined ? T("This browser lost hold of its photos. Reload the page.") : error.message;
  }
  /** Runs what a button asks, once at a time; a refusal is said in the card. */
  const act = (id, work) => $(id).addEventListener("click", async () => {
    const me = own;
    $(id).disabled = true;
    try { await work(me); } catch (error) { refused(me, error); }
    $(id).disabled = false;
    if (own === me) paint();
  });

  /* ---------------------------------------------------------------- sending */
  const fits = (me, p) => me.scan.photos.length < me.scan.limits.most || me.scan.photos.includes(p.n);         // not once another device has filled the scan
  const kept = (me) => me.photos.filter((p) => !p.refused && !p.drop && fits(me, p));
  const waiting = (me) => kept(me).filter((p) => !p.sent);
  const others = (me) => me.scan.photos.filter((n) => !me.photos.some((p) => p.n === n)).length;        // sent from another device
  const total = (me) => kept(me).length + others(me);
  const room = (me) => me.scan.limits.most - total(me);

  function pump(me) {
    if (own !== me || !me.known || me.asking || me.erasing || me.blocked || me.resting || BUSY.includes(me.scan.state)) return;
    while (me.flying.size < AT_ONCE) {
      const idle = me.photos.filter((p) => !me.flying.has(p.id)), photo = idle.find((p) => p.drop) ?? idle.find((p) => !p.sent && !p.refused && fits(me, p));
      if (!photo) break;
      if (photo.n == null && !photo.drop && Date.now() - me.asked > FRESH_MS) return load(me);
      me.flying.add(photo.id);
      carry(me, photo, photo.drop);
    }
    if (me.wish && !me.job && !me.flying.size) finish(me);
  }
  async function carry(me, photo, drop) {
    try {
      if (drop) {
        if (photo.n != null) await call(me, "DELETE", "scan/" + photo.n).catch((error) => { if (error.status !== 404) throw error; });
        me.scan.photos = me.scan.photos.filter((n) => n !== photo.n);
        await forget(me, [photo]);
      } else {
        const row = photo.bytes ? photo : await stored(photo.id);
        photo.n ??= row.n;
        if (row.sent) photo.sent = row.sent;            // from another tab of this browser
        else if (!row.bytes) await forget(me, [photo]);         // the browser erased it
        else if (me.photos.includes(photo)) {           // not deleted since
          // its number is written before it leaves: an answer lost on the way, and the same number replaces it
          if (photo.n == null) { photo.n = free([...me.scan.photos, ...me.photos.map((p) => p.n)]); await save(photo).catch(() => {}); }
          await call(me, "POST", "scan/" + photo.n, row.bytes);
          photo.sent = Date.now();
          delete photo.bytes;
          if (!me.scan.photos.includes(photo.n)) me.scan.photos.push(photo.n);
          if (me.scan.state === "live") me.scan.state = "open";         // as the server does
          await within(["photos", "bytes"], "readwrite", (photos, all) => { all.delete(photo.id); return photos.put(photo, photo.id); }).catch(() => {});       // sent again after a reload
        }
      }
      me.delay = 0;
      me.trouble = "";
    } catch (error) {
      const { status } = error;
      if (!drop && status >= 400 && status < 500 && ![401, 403, 408, 409, 425, 429].includes(status)) { me.trouble = ""; Object.assign(photo, { refused: true, n: null }); await save(photo).catch(() => {}); }        // the number may go to another device
      else rest(me, error);
      if (status === 409 && own === me) { me.trouble = ""; load(me); }       // sent or filled from another device
    }
    me.flying.delete(photo.id);
    if (own === me) paint();
    pump(me);
  }
  function rest(me, error) {
    refused(me, error);
    me.delay = Math.min(30, me.delay * 2 || 1);
    clearTimeout(me.resting);
    me.resting = setTimeout(wake, 1000 * (error.after || me.delay), me);
  }
  function wake(me) {
    clearTimeout(me.resting);
    Object.assign(me, { resting: 0, trouble: "" });
    pump(me);
    if (own === me) paint();
  }
  async function finish(me) {
    if (total(me) < me.scan.limits.least) { me.wish = false; settle(me); return paint(); }
    me.flying.add("send");
    const asked = Date.now();
    try {
      const scan = await call(me, "POST", "scan/send", "{}");
      Object.assign(me, { wish: false, sentAt: asked });
      settle(me);
      await adopt(me, scan, asked);
    } catch (error) {
      if (error.status === 429 || error.status === 409) {
        me.wish = false;
        settle(me);
        if (error.status === 409) load(me);
        else me.trouble = T("This scan was sent too many times. Try again later: the photos stay 48 hours on the server.");
      } else rest(me, error);
    }
    me.flying.delete("send");
    if (own === me) paint();
  }
  /** Take a photo out. One the server may have goes from there first, now or when the network is back. */
  function remove(me, photo) {
    if (photo.n == null) forget(me, [photo]).then(paint);
    else { photo.drop = true; save(photo).catch(() => {}); }
    paint();
    pump(me);
  }
  async function restart(me) {
    // what still runs would land after the erasure
    Object.assign(me, { erasing: true, wish: false });
    if (me.job) me.job.over = true;
    while (me.job || me.flying.size) await new Promise((done) => setTimeout(done, 100));
    try { await call(me, "DELETE", "scan"); } catch (error) { me.erasing = false; pump(me); throw error; }
    await forget(me, me.photos);
    $("sc-again").open = false;
    if (own === me) say("sc-brought", "", "");
    Object.assign(me, { adding: true, erasing: false, tour: undefined, missing: 0, trouble: "" });
    settle(me);
    if (own !== me) return;
    await load(me);
    $("sc-h").focus();
  }

  /* ---------------------------------------------------------------- pictures */
  const canvas = document.createElement("canvas"), little = document.createElement("canvas");
  /** The grey values of a part of a picture, drawn w x h. */
  function sample(picture, w, h, from = [0, 0, picture.width, picture.height]) {
    Object.assign(little, { width: w, height: h });
    const pen = little.getContext("2d", { willReadFrequently: true });
    pen.imageSmoothingQuality = "high";
    pen.drawImage(picture, ...from, 0, 0, w, h);
    return grey(pen.getImageData(0, 0, w, h).data);
  }
  const small = (picture) => sample(picture, 32, 32);
  function sharpness(picture) {
    const s = Math.min(384, picture.width, picture.height);
    return crisp(sample(picture, s, s, [(picture.width - s) >> 1, (picture.height - s) >> 1, s, s]), s, s);
  }
  function draw(picture, long) {
    [canvas.width, canvas.height] = fit(picture.width, picture.height, long);
    const pen = canvas.getContext("2d");
    pen.imageSmoothingQuality = "high";
    pen.drawImage(picture, 0, 0, canvas.width, canvas.height);
  }
  let serial = 0;
  /** Encode a picture (which drops its metadata, the place included), write it here, and only then count it. */
  async function add(me, picture, more = {}) {
    draw(picture, LONG);
    let blob;
    for (const quality of [0.88, 0.75, 0.6]) {
      blob = await new Promise((done) => canvas.toBlob(done, "image/jpeg", quality));
      if (!blob || blob.size <= me.scan.limits.bytes) break;
    }
    if (!blob) throw new Error("no memory for this picture");
    draw(picture, 320);
    const at = Date.now(), photo = { id: `${me.key}:${at}:${serial++}`, at, size: blob.size, thumb: canvas.toDataURL("image/jpeg", 0.7), ...more }, bytes = await blob.arrayBuffer();
    if (await storage()) await within(["photos", "bytes"], "readwrite", (photos, all) => { all.put(bytes, photo.id); return photos.put(photo, photo.id); });
    else photo.bytes = bytes;
    me.photos.push(photo);
    me.missing = 0;
    if (own === me) paint();
    pump(me);
  }
  const trouble = (error) => (error?.name === "QuotaExceededError" ? T("This device is full: free some space, then go on. The photos already taken are safe.")
    : T("This device has no memory left for the photo. Close other pages, then go on."));

  /* ---------------------------------------------------------------- import */
  const isVideo = (file) => file.type.startsWith("video/") || /\.(mov|mp4|m4v|webm)$/i.test(file.name);
  const isHeic = (file) => /^image\/hei[cf]/.test(file.type) || /\.hei[cf]$/i.test(file.name);
  async function opened(file) {
    try { return await createImageBitmap(file); } catch (error) { /* some browsers only open it as an image of the page */ }
    const image = new Image(), url = URL.createObjectURL(file);
    try {
      image.src = url;
      await image.decode();
      return await createImageBitmap(image);
    } finally { URL.revokeObjectURL(url); }
  }

  async function bring(files) {
    const me = own, job = me.job = { text: "", at: 0, of: 1, added: 0 };
    const videos = files.filter(isVideo), photos = files.filter((f) => !isVideo(f)), chosen = spread(photos, room(me)), said = [];
    let twice = 0, heic = 0, broken = 0, stopped = "";
    const lock = await navigator.wakeLock?.request("screen").catch(() => null);
    try {
      for (const [i, file] of chosen.entries()) {
        if (job.over || own !== me) break;
        Object.assign(job, { text: T("Opening the photos: {n} of {of}"), at: i + 1, of: chosen.length });
        paint();
        // the same file chosen twice
        const mark = [...new Uint8Array(await crypto.subtle.digest("SHA-1", await file.arrayBuffer()))].join();
        if (me.photos.some((p) => p.mark === mark)) { twice++; continue; }
        let picture;
        try { picture = await opened(file); } catch (error) { if (isHeic(file)) heic++; else broken++; continue; }
        try { await add(me, picture, { mark, crisp: sharpness(picture) }); job.added++; } finally { picture.close(); }
      }
      for (const file of videos) if (!job.over && own === me && room(me) > 0) await unreel(me, file, job, said);
    } catch (error) { stopped = trouble(error); }
    lock?.release();
    me.job = null;
    if (own !== me) return;
    if (job.added) said.unshift(fill(T("Photos added: {n}."), { n: count(job.added) }));
    if (chosen.length < photos.length) said.push(fill(T("A scan takes {most} photos at most: we kept {n}, spread over your whole selection."), { most: me.scan.limits.most, n: count(chosen.length) }));
    if (twice) said.push(fill(T("Already there: {n}."), { n: count(twice) }));
    if (heic) said.push(T("This browser cannot open HEIC photos. Import them from the iPhone itself, or save them as JPEG first."));
    if (broken) said.push(fill(T("Files that could not be opened: {n}."), { n: count(broken) }));
    say("sc-brought", stopped ? "error" : heic || broken || !job.added ? "warn" : "done", [...said, stopped].filter(Boolean).join(" ") || T("Nothing was added."));
    pump(me);
    paint();
    $("sc-brought").scrollIntoView({ block: "nearest" });
  }

  /** The best pictures of a video, taken out here: the video itself is never sent. */
  async function unreel(me, file, job, said) {
    const video = $("sc-reel"), url = URL.createObjectURL(file), most = Math.min(REEL, room(me));
    let last = null, found = 0;
    video.hidden = false;
    try {
      Object.assign(job, { text: T("Opening the video…"), at: 0, of: 1 });
      paint();
      await new Promise((ready, failed) => {
        video.onloadeddata = ready;
        video.onerror = failed;
        setTimeout(failed, 60000);
        video.src = url;
        video.play().catch(() => {});           // an iPhone loads and paints nothing before it has played
      });
      video.pause();
      if (!video.videoWidth || !Number.isFinite(video.duration)) throw null;
      const windows = moments(video.duration, most);
      for (const [i, tries] of windows.entries()) {
        Object.assign(job, { text: T("Looking for the best pictures: {n} of {of}"), at: i + 1, of: windows.length });
        paint();
        let best = null, sharp = null;
        for (const t of tries) {
          if (job.over || own !== me) { best?.close(); return; }
          const painted = new Promise((done) => video.requestVideoFrameCallback?.(done));
          await new Promise((done, failed) => { video.onseeked = done; video.onerror = failed; setTimeout(failed, 20000); video.currentTime = t; });
          await Promise.race([painted, new Promise((done) => setTimeout(done, 150))]);       // some browsers never call back
          const frame = await createImageBitmap(video), c = sharpness(frame);
          if (!best || (c ?? 0) > (sharp ?? 0)) { best?.close(); best = frame; sharp = c; } else frame.close();
        }
        const now = small(best);
        try {
          if (last && change(last, now) < 0.05) continue;          // the camera stood still
          last = now;
          await add(me, best, { crisp: sharp, soft: !clear(sharp, me.photos.map((p) => p.crisp)) });
          found++; job.added++;
        } finally { best.close(); }
      }
      if (found < 20) said.push(T("There is little to see in this video: film more slowly, once all the way round, for about a minute."));
    } catch (error) {
      if (error instanceof Error) throw error;         // no room, no memory: not the video's fault
      said.push(T("This browser cannot read this video. Open this page on the phone that filmed it, or save it as MP4 (H.264) first."));
    } finally {
      video.onerror = video.onseeked = video.onloadeddata = null;
      video.removeAttribute("src");
      video.load();
      video.hidden = true;
      URL.revokeObjectURL(url);
    }
  }

  /* ---------------------------------------------------------------- the camera */
  const ADVICE = {              // which way the arrow points, in degrees from the left; what to do
    start: [null, T("Starting the camera…")],
    paused: [null, T("Paused")],
    roll: [null, T("Press the white button to go back to the camera")],
    aim: [null, T("Aim at the repeater, whole and large, then press the white button")],
    first: [null, T("One small step to the side, then hold still: the photo takes itself")],
    still: [null, T("Hold still…")],
    ready: [null, T("Hold still, then press the button")],
    dark: [null, T("Too dark or too fast: rest your elbows")],
    left: [0, T("Walk to your left")],
    right: [180, T("Walk to your right")],
    higher: [90, T("Raise the phone and aim down")],
    lower: [270, T("Lower the phone, level with the repeater")],
    closer: [90, T("Come closer to the mast")],
    back: [270, T("Step back from the mast")],
    step: [null, T("Take a small step around it")],
    more: [null, T("Photos still needed: {more}. Go round once more, slowly")],
    short: [null, T("Too many sides are missing: a model needs three quarters of the tour")],
    enough: [null, T("Go all the way round, then press “Done”")],
    done: [null, T("You have it all: press “Done”")],
    full: [null, T("That is the most a scan can take: press “Done”")],
  };
  const sense = { gyro: [], R: null, lost: true };        // lost: the gyroscope started again from another direction
  let cam = null, sound = null;

  function moved({ rotationRate: r }) {
    if (r?.alpha == null) return;
    const now = performance.now();
    sense.gyro.push([now, Math.hypot(r.alpha, r.beta, r.gamma)]);
    while (now - sense.gyro[0][0] > 1000) sense.gyro.shift();
  }
  // of the two attitudes Android sends, the one of the gyroscope alone: a steel mast bends the compass
  function turned(event) { if (event.alpha != null) sense.R = attitude(event.alpha, event.beta, event.gamma); }

  async function openCamera() {
    const me = own;
    if (!navigator.mediaDevices?.getUserMedia) return say("sc-brought", "error", T("This browser gives no camera to the page. Open it in Safari or Chrome, or import photos."));
    // an iPhone asks for the sensors, and lets a page make a sound, from the tap itself: before anything is awaited
    const asked = Promise.all([globalThis.DeviceMotionEvent, globalThis.DeviceOrientationEvent].map((kind) => kind?.requestPermission?.().catch(() => {})));
    try { sound ??= new AudioContext(); sound.resume(); } catch (error) { /* a silent shutter */ }
    navigator.storage?.persist?.().catch(() => {});
    const denied = (await asked).includes("denied");
    if (own !== me || cam) return;
    addEventListener("devicemotion", moved);
    addEventListener("deviceorientation", turned);
    say("sc-brought", "", "");
    cam = { me, busy: false, paused: "start", opened: performance.now(), opening: 0, begun: false, first: false, last: 0, looked: 0, refused: 0, blank: false, seen: null, calm: 0, kept: null, told: "", spoke: 0 };
    Object.assign(me, { skipped: [], wall: null });          // the way may be open today
    chart(me);
    roll(false);
    put("sc-blind", denied ? T("You refused the motion sensors. To be guided, close the browser, open this page again and accept.") : T("No motion sensor: the missing sides are not shown."));
    $("sc-cam").showModal();
    $("sc-shutter").focus();
    paint();
    film(cam);
    requestAnimationFrame(look);
  }

  async function film(c) {
    const mine = ++c.opening, over = () => cam !== c || c.opening !== mine || document.hidden;         // the page may leave and come back meanwhile
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: { ideal: "environment" }, width: { ideal: 2560 }, height: { ideal: 1920 }, frameRate: { ideal: 30 } } });
      if (over()) return stream.getTracks().forEach((track) => track.stop());
      c.stream = stream;
      const [track] = stream.getVideoTracks(), video = $("sc-video");
      track.onmute = () => { c.paused = "paused"; sense.lost = true; };       // a call takes the camera
      track.onunmute = () => go(c);
      track.onended = () => fail(c, T("The camera stopped. Your photos are safe: open it again to go on."));
      video.srcObject = stream;
      await video.play();
      const lock = await navigator.wakeLock?.request("screen").catch(() => null);
      if (over()) return lock?.release();
      c.lock = lock;
      go(c);
    } catch (error) {
      if (over()) return;
      fail(c, error.name === "NotAllowedError" ? T("The camera is refused to this site. Allow it in the settings of the browser, then try again. Or import photos.")
        : error.name === "NotFoundError" || error.name === "OverconstrainedError" ? T("This device has no camera the page can use. Import photos instead.")
          : T("Another application is using the camera. Close it, then try again."));
    }
  }
  function release(c) {
    for (const track of c.stream?.getTracks() ?? []) { track.onended = track.onmute = track.onunmute = null; track.stop(); }
    c.lock?.release();
    c.stream = c.lock = null;
  }
  function fail(c, text) {
    if (cam !== c) return;
    $("sc-cam").close();
    say("sc-brought", "error", text);
    $("sc-brought").scrollIntoView({ block: "nearest" });
  }

  const placed = (me) => me.photos.filter((p) => p.az != null && p.tour === me.tour && !p.drop);
  /** The camera runs. After a pause or a reload the angles start from elsewhere: a photo already taken tells where one stands. */
  function go(c) {
    const last = placed(c.me).at(-1);
    if (cam !== c) return;
    if (last && sense.lost && !sense.R && performance.now() - c.opened < 1500) return setTimeout(go, 100, c);          // the sensors take a moment
    c.anchor = sense.lost && sense.R && last ? last : null;
    Object.assign(c, { paused: c.anchor ? "paused" : "", begun: false });         // nothing by itself before one has aimed
    roll(false);
    if (!c.anchor && (sense.lost || !c.me.tour)) begin(c.me);
    sense.lost = false;
    $("sc-anchor").hidden = !c.anchor;
    $("sc-keys").hidden = $("sc-say").hidden = !!c.anchor;
    $("sc-ghost").hidden = !c.anchor;
    if (c.anchor) { $("sc-ghost").src = c.anchor.thumb; $("sc-there").focus(); }
  }
  function begin(me) { Object.assign(me, { tour: Date.now(), shift: 0, skipped: [], wall: null }); }
  function roll(open) {
    $("sc-roll").hidden = !open;
    $("sc-roll-open").setAttribute("aria-expanded", String(open));
  }
  function anchored(there) {
    const { me, anchor } = cam;
    if (there && sense.R) me.shift = anchor.az - view(sense.R).az; else begin(me);
    go(cam);
    cam.begun = there;
    $("sc-shutter").focus();
  }

  const SVG = "http://www.w3.org/2000/svg", cells = new Map();
  function chart(me) {
    cells.clear();
    $("sc-cells").replaceChildren(...RINGS.flatMap(({ ring, cells: n, need }) => Array.from({ length: n }, (_, i) => {
      const path = document.createElementNS(SVG, "path");
      path.setAttribute("d", wedge(ring, i));
      path.classList.toggle("is-extra", need !== me.place);
      cells.set(`${ring}:${i}`, path);
      return path;
    })));
  }

  function look() {
    const c = cam, now = performance.now();
    if (!c) return;
    requestAnimationFrame(look);
    if (now - c.looked < 66) return;            // text and chart nobody can read faster
    c.looked = now;
    const { me } = c, video = $("sc-video"), stage = $("sc-stage"), k = Math.min(stage.clientWidth / video.videoWidth, stage.clientHeight / video.videoHeight);
    if (k > 0 && k < Infinity) { $("sc-frame").style.width = `${k * video.videoWidth}px`; $("sc-frame").style.height = `${k * video.videoHeight}px`; }
    // a sensor that comes late, after the first photos, starts the tour with those to come
    const at = sense.R && view(sense.R), here = at && { az: turn(at.az + (me.shift ?? 0)), el: at.el };
    const shots = placed(me), done = [...shots, ...me.skipped], goal = here && toward(here, done, me.place, me.wall), left = empty(done, me.place);
    const more = me.scan.limits.least - total(me), round = sides(shots) >= ROUND;
    $("sc-chart").toggleAttribute("hidden", !here || !!c.anchor);
    $("sc-blind").hidden = !!here || now - c.opened < 3000;
    if (here) {
      const seen = new Set(shots.map(cellOf)), lost = new Set(me.skipped.map(cellOf)), rows = RADII[ringOf(here.el).ring];
      for (const [cell, path] of cells) { path.classList.toggle("is-seen", seen.has(cell)); path.classList.toggle("is-lost", lost.has(cell)); path.classList.toggle("is-next", goal?.cell === cell); }
      $("sc-cells").setAttribute("transform", `rotate(${(-here.az).toFixed(1)} 100 100)`);
      $("sc-me").setAttribute("cy", 100 + (rows[0] + rows[1]) / 2);
      put("sc-seen", fill(T("Views: {n} of {of}"), { n: wanted(me.place) - empty(shots, me.place).length, of: wanted(me.place) }));
    }
    $("sc-seen").hidden = !here || !!c.anchor;
    $("sc-skip").hidden = !goal || !shots.length || !c.begun || !!c.paused;
    c.goal = goal;
    if (c.busy) return;
    // without a gyroscope, the picture tells whether the hand is still and whether one has moved on
    if (!sense.gyro.length && video.videoWidth && !c.paused && now - (c.sampled ?? 0) > 150) {
      const seen = sample(video, 32, 32, [0, 0, video.videoWidth, video.videoHeight]);
      c.calm = c.seen && change(c.seen, seen) < 0.3 ? c.calm + 1 : 0;
      c.near = !!c.kept && change(c.kept, rough(seen)) < 0.5;
      Object.assign(c, { seen, sampled: now });
    }
    // a tour that is complete but short of photos takes some between the others
    const fresh = here && (left.some(({ cell }) => cell === cellOf(here)) || !goal && round && more > 0);
    const why = wait({ paused: c.paused, room: room(me), now, last: c.last, view: here, shots, fresh, near: c.near,
      still: sense.gyro.length ? still(sense.gyro, now) : c.calm > 1 });
    const auto = $("sc-auto").checked;
    $("sc-frame").classList.toggle("is-ready", why === null);
    $("sc-done").classList.toggle("is-primary", more <= 0 && !goal && (here ? round : why === "full"));
    tell(c, c.paused && c.paused !== "paused" ? c.paused : advise({ why, auto, begun: c.begun, first: c.first, place: me.place, refused: c.refused, blank: c.blank, goal, tour: !!here, round, more }), more);
    if (why === null && auto && c.begun) take(false);
  }

  function tell(c, key, more) {
    const now = performance.now(), [arrow, words] = ADVICE[key], text = fill(words, { more: Math.max(more, 0) });
    if (key !== c.told && now - (c.since ?? 0) > 500) {                 // a hand that trembles would make it flicker
      Object.assign(c, { told: key, since: now });
      $("sc-arrow").toggleAttribute("hidden", arrow === null);
      $("sc-arrow").style.rotate = `${arrow ?? 0}deg`;
    }
    if (key === c.told) put("sc-words", text);
    if (key === c.told && !c.anchor && now - c.spoke > 3000 && $("sc-heard").textContent !== text) { c.spoke = now; put("sc-heard", text); }
  }

  async function take(byHand) {
    const c = cam, { me } = c, video = $("sc-video");
    if (c.busy || c.paused || !video.videoWidth || room(me) <= 0) return;
    c.busy = true;
    let best = null, sharp = null;
    try {
      const at = sense.R && view(sense.R), from = performance.now();
      for (let i = 0; i < 6 && (i === 0 || performance.now() - from < 350); i++) {
        const frame = await createImageBitmap(video), value = sharpness(frame);
        if (!best || (value ?? 0) > (sharp ?? 0)) { best?.close(); best = frame; sharp = value; } else frame.close();
        await Promise.race([new Promise((done) => video.requestVideoFrameCallback?.(done)), new Promise((done) => setTimeout(done, 60))]);
      }
      const good = clear(sharp, me.photos.map((p) => p.crisp));
      c.blank = sharp === null && !byHand;
      // never a trap: the third blurred one in a row is kept, and marked
      if (!good && !byHand && (c.blank || ++c.refused < 3)) return;
      await add(me, best, { crisp: sharp, soft: !good, ...(at && { az: turn(at.az + (me.shift ?? 0)), el: at.el, tour: me.tour }) });
      Object.assign(c, { refused: 0, kept: rough(small(best)), near: true, calm: 0, first: !c.begun, begun: true });
      taken();
    } catch (error) {
      fail(c, trouble(error));
    } finally {
      best?.close();
      c.busy = false;
      c.last = performance.now();
    }
  }
  /** Seen, heard and felt: outside, the screen is hard to read, and an iPhone never vibrates. */
  function taken() {
    const frame = $("sc-frame");
    frame.classList.remove("is-taken");
    void frame.offsetWidth;
    frame.classList.add("is-taken");
    navigator.vibrate?.(30);
    if (sound?.state !== "running") return;
    const tone = sound.createOscillator(), level = sound.createGain(), t = sound.currentTime;
    tone.frequency.value = 1500;
    level.gain.setValueAtTime(0.2, t);
    level.gain.exponentialRampToValueAtTime(0.001, t + 0.07);
    tone.connect(level).connect(sound.destination);
    tone.start(t);
    tone.stop(t + 0.08);
  }

  $("sc-cam").addEventListener("close", () => {
    if (cam) release(cam);
    cam = null;
    $("sc-video").srcObject = null;
    sound?.suspend();
    if (!own) return;
    paint();
    if (own.photos.length) $("sc-count").focus();
  });

  /* ---------------------------------------------------------------- the card */
  const REDO = {        // what happened, what to do; `fresh`: more photos would not help
    few: { what: T("There are too few photos: {photos}, and at least {least} are needed."), todo: T("Add photos of the sides you do not have yet.") },
    lost: { what: T("The photos do not fit together: {placed} of {photos} could be put in place."), todo: T("The background is too plain, the photos are too far apart, or something moved. Add photos between the others, one small step at a time, with the mast, the roof or some trees in the picture.") },
    nothing: { what: T("The photos do not all show one thing in their middle."), todo: T("Start a new tour, with the whole repeater in the middle of every photo."), fresh: true },
    background: { what: T("The repeater could not be told apart from what is behind it: it worked on {good} of {photos} photos."), todo: T("Add photos from a little closer, where nothing else stands right behind it.") },
    round: { what: T("One side is missing: the photos do not go all the way round."), todo: T("Go where you have not been yet, and take at least 4 photos there.") },
    small: { what: T("The repeater is too small in the photos."), todo: T("Start a new tour from closer: with its antenna, it should fill half of the picture. If you must stay on the ground, take the photos with your phone’s own camera app, always zoomed in by the same amount, then import them."), fresh: true },
    poor: { what: T("The model did not look enough like your photos."), todo: T("Add about ten photos from closer, all around, in soft light.") },
    trouble: { what: T("Something went wrong on our side."), todo: T("Your photos are fine: send them again.") },
  };

  function paint() {
    const me = own;
    if (!me) return;
    const { scan, job } = me, { least, most } = scan.limits, n = total(me), left = waiting(me), bad = me.photos.filter((p) => p.refused && !p.drop).length;
    const busy = BUSY.includes(scan.state), note = scan.state === "redo" ? scan.note ?? { code: "trouble" } : null, asks = note && !me.adding;
    const model = scan.model && !busy && !note && !n && !me.adding && !job ? scan.model : null, ways = me.known && !me.blocked && !busy && !asks && !model;
    // `gap`: the angles say that the site will refuse; `added`: sending the same photos again would get the same answer
    const tour = placed(me), ready = n >= least, gap = ready && tour.length === n && sides(tour) < ROUND, added = !note || kept(me).some((p) => !p.sent || p.sent > me.sentAt);
    const show = (id, on) => { $(id).hidden = !on; };
    $("rp-scan").hidden = false;

    // where it stands, in one line
    if (me.blocked) say("sc-state", "error", me.blocked);
    else if (me.trouble && !(me.resting && left.length)) say("sc-state", "warn", me.trouble);
    else if (busy) say("sc-state", "wait", T("The model is being made."));
    else if (note) say("sc-state", note.code === "trouble" ? "error" : "warn", fill((REDO[note.code] ?? REDO.trouble).what, { ...note, least }));
    else if (model && scan.reported) say("sc-state", "warn", T("Your model is made. Someone reported this repeater: the model is hidden until we have checked it."));
    else if (model && !me.shown) say("sc-state", "done", T("Your model is made. The 3D map will show it once the site follows this repeater in Belgium."));
    else if (model && !me.placed) say("sc-state", "done", T("Your model is made. The 3D map will show it once the site knows where this repeater stands."));
    else if (model) say("sc-state", "done", T("Your repeater stands on the 3D map with its own shape."));
    else if (me.missing) say("sc-state", "warn", fill(T("Photos no longer on the server: {n}. It erases an unfinished scan after 48 hours."), { n: count(me.missing) }));
    else say("sc-state", "", "");

    show("sc-steps", busy);
    show("sc-later", busy);
    if (busy) {
      const step = BUSY.indexOf(scan.state);
      [...$("sc-steps").children].forEach((item, i) => {
        item.dataset.step = i < step ? "done" : i === step ? "now" : "";
        if (i === step) item.setAttribute("aria-current", "step"); else item.removeAttribute("aria-current");
      });
      put("sc-ahead", scan.state !== "sent" ? "" : scan.ahead ? fill(T("Scans before yours: {n}."), { n: count(scan.ahead) }) : T("Yours is the next one."));
    }

    show("sc-redo", !!note && !me.blocked);
    if (note) {
      const { todo, fresh } = REDO[note.code] ?? REDO.trouble, again = note.code === "trouble" || !REDO[note.code], here = !!scan.photos.length, grows = here && !fresh && !again && room(me) > 0;
      const pair = note.between?.map((k) => me.photos.find((p) => p.n === k)?.thumb).filter(Boolean) ?? [];
      put("sc-todo", !here ? T("The photos are erased since: start a new tour.") : pair.length === 2 ? T("Go between the places of these two photos, and take at least 4 more there.") : todo);
      show("sc-pair", here && pair.length === 2);
      if (pair.length === 2) pair.forEach((src, i) => { $("sc-pair").children[i].src = src; });
      show("sc-ask", asks);
      show("sc-moved", grows);
      show("sc-more", grows);
      show("sc-resend", here && again);
      show("sc-fresh", !here || !again);
      $("sc-fresh").classList.toggle("is-primary", !grows);
    }

    show("sc-model", !!model);
    look3d(model?.url);
    if (model) put("sc-made", fill(T("Made on {date}."), { date: new Date(model.created * 1000).toLocaleDateString(LOCALE, { dateStyle: "long" }) }));
    const onMap = me.shown && me.placed && !scan.reported;
    show("sc-map", onMap);
    show("sc-keeps", !!scan.model && !model && !me.blocked && onMap);

    // the photos, and what is left to send
    show("sc-taken", ways && (n > 0 || bad > 0));
    put("sc-count", fill(T("Photos: {n}"), { n: count(n) }));
    const away = others(me);
    put("sc-need", (n >= most ? T("That is the most a scan can take.") : ready && (gap || !added) ? "" : ready ? fill(T("Enough for a model. You can add some, up to {most}."), { most }) : fill(T("At least {least} are needed."), { least }))
      + (away ? " " + fill(T("Sent from another device: {n}."), { n: count(away) }) : ""));
    $("sc-bar").max = n || 1;
    $("sc-bar").value = n - left.length;
    show("sc-bar", left.length > 0);
    const rest = { n: count(left.length), size: size(left.reduce((sum, p) => sum + p.size, 0)) };
    const spare = me.photos.filter((p) => !p.sent && !p.refused && !p.drop && !fits(me, p)).length;
    if (spare) say("sc-sending", "warn", fill(T("The scan is full. Photos of this device that will not be used: {n}."), { n: count(spare) }));
    else if (left.length && me.resting) say("sc-sending", "warn", `${me.trouble} ${fill(T("Photos kept on this device: {n}, {size}. The sending starts again by itself."), rest)}`);
    else if (left.length) say("sc-sending", "wait", fill(me.wish ? T("Left to send: {n}, {size}. Keep this page open: the model starts right after.") : T("Left to send: {n}, {size}. Keep this page open."), rest));
    else if (me.wish) say("sc-sending", "wait", T("The photos have arrived. Starting…"));
    else say("sc-sending", "done", n && !job ? T("All the photos have arrived.") : "");
    say("sc-bad", "error", bad ? fill(T("Photos the site refused: {n}. Delete them and take others."), { n: count(bad) }) : "");
    say("sc-gap", "warn", gap ? T("The tour looks incomplete. The model needs photos from at least three quarters of the way round.") : "");
    show("sc-send", ready && added && !job);
    $("sc-send").classList.toggle("is-primary", !gap);
    $("sc-send").disabled = me.wish;
    strip($("sc-strip"), me);

    show("sc-brief", ways && !n);
    show("sc-ways", ways && !job && !me.wish);
    const lead = me.place === "up" ? $("sc-import") : first;           // from the ground: the camera of the page has no zoom
    for (const way of [$("sc-shoot"), $("sc-import")]) way.classList.toggle("is-primary", way === lead && !(ready && added && !gap));
    $("sc-shoot").disabled = $("sc-import").disabled = room(me) <= 0;
    put("sc-shoot", n ? T("Take more photos") : T("Take photos now"));
    show("sc-again", busy || n > 0 && !me.blocked && (ways || !!note && ($("sc-fresh").hidden || $("sc-again").open)));         // not beside the button that opens it
    put("sc-again-h", busy ? T("Cancel this scan") : T("Start again from nothing"));

    if (busy) say("sc-brought", "", "");
    show("sc-job", !!job);
    if (job) { put("sc-job-text", fill(job.text, { n: job.at, of: job.of })); Object.assign($("sc-job-bar"), { max: job.of, value: job.at }); }

    if (!cam) return;
    put("sc-n", fill(T("Photos: {n}"), { n: count(n) }));
    const last = me.photos.findLast((p) => !p.drop);
    show("sc-roll-open", !!last);
    if (last && $("sc-last").src !== last.thumb) $("sc-last").src = last.thumb;
    strip($("sc-roll-list"), me, true);
  }

  function strip(list, me, newest = false) {
    const photos = me.photos.filter((p) => !p.drop), drawn = photos.map((p) => p.id + (p.refused ? "x" : "")).join();
    if (list.dataset.drawn === drawn) return;
    const focus = [...list.children].findIndex((row) => row.contains(document.activeElement));
    list.dataset.drawn = drawn;
    const rows = photos.map((photo, i) => {
      const row = document.createElement("li"), picture = document.createElement("img"), button = document.createElement("button");
      Object.assign(picture, { src: photo.thumb, alt: fill(T("Photo {n}"), { n: i + 1 }), loading: "lazy" });
      Object.assign(button, { type: "button", textContent: "×" });
      button.setAttribute("aria-label", fill(T("Delete photo {n}"), { n: i + 1 }));
      button.addEventListener("click", () => remove(me, photo));
      row.append(picture);
      if (photo.refused || photo.soft) { const mark = document.createElement("span"); mark.textContent = photo.refused ? T("Refused") : T("A little blurred"); row.append(mark); }
      row.append(button);
      return row;
    });
    list.replaceChildren(...(newest ? rows.reverse() : rows));
    if (focus >= 0) (list.children[Math.min(focus, photos.length - 1)]?.querySelector("button") ?? $("sc-h")).focus();
  }

  /* ---------------------------------------------------------------- the model, turning */
  let shown = null;             // {url, viewer}
  function look3d(url) {
    if (shown?.url === url || !shown && !url) return;
    shown?.viewer?.stop();
    $("sc-view").replaceChildren();
    shown = url ? { url } : null;
    if (!url) return;
    const mine = shown, stage = document.createElement("canvas");        // one canvas serves one model
    stage.tabIndex = 0;
    stage.setAttribute("role", "img");
    stage.setAttribute("aria-label", T("The 3D model of your repeater. The arrow keys turn it, + and - bring it closer or further."));
    $("sc-view").append(stage);
    $("sc-turn").hidden = false;
    say("sc-view-state", "wait", T("Opening the model…"));
    const open = (delay) => Promise.resolve().then(() => MODEL.viewer(stage, url)).then((viewer) => {
      if (shown !== mine) return viewer.stop();
      mine.viewer = viewer;
      say("sc-view-state", "", "");
    }, (error) => {
      if (shown !== mine) return;
      const status = Number(/: (\d{3})$/.exec(error.message)?.[1]);
      // no network, or a site that is down: asked again, less and less often, and nothing moves on the page meanwhile
      if (error instanceof TypeError || status >= 500) {
        say("sc-view-state", "warn", T("The site does not answer right now."));
        return setTimeout(() => { if (shown === mine) open(Math.min(2 * delay, 60000)); }, delay);
      }
      stage.remove();
      $("sc-turn").hidden = true;
      if (status !== 404) return say("sc-view-state", "warn", T("This browser cannot show the model here."));
      say("sc-view-state", "warn", T("The model is no longer on the site."));
      load(own);         // deleted from another device: the card says where the scan stands
    });
    open(ASK_MS);
  }

  /* ---------------------------------------------------------------- buttons */
  // a computer has no camera to walk around with: import first, and the way to the phone
  $("sc-phone").addEventListener("click", () => $("rp-link")?.focus());
  if (matchMedia("(any-pointer: coarse)").matches) $("sc-phone").remove(); else { $("sc-shoot").before($("sc-import")); $("sc-asks").remove(); }
  const first = $("sc-first").firstElementChild;
  // the page around says what goes with the repeater and with its link: the scan does too
  $("rp-link-does").append(" " + T("It can also replace or delete the 3D model."));
  $("rp-leave-does").append(" " + T("The 3D model and the photos of the scan are deleted too, on the site and in this browser."));

  $("sc-shoot").addEventListener("click", openCamera);
  $("sc-import").addEventListener("click", () => $("sc-file").click());
  $("sc-file").addEventListener("change", () => { const files = [...$("sc-file").files]; $("sc-file").value = ""; if (files.length) bring(files); });
  $("sc-stop").addEventListener("click", () => { if (own?.job) own.job.over = true; });
  for (const input of document.querySelectorAll('[name="sc-place"]')) input.addEventListener("change", () => { own.place = input.value; settle(own); paint(); });
  $("sc-send").addEventListener("click", () => { own.wish = true; settle(own); paint(); $("sc-h").focus(); wake(own); });
  $("sc-anew").addEventListener("click", () => { own.adding = true; paint(); $("sc-h").focus(); });
  // a new tour for the chart: the views of the old one are not enough, and would keep the shutter from firing there again
  $("sc-more").addEventListener("click", () => { own.adding = true; begin(own); paint(); $("sc-count").focus(); });
  act("sc-resend", async (me) => { me.wish = true; $("sc-h").focus(); await finish(me); });
  act("sc-fresh", async (me) => {
    if (!total(me)) return restart(me);
    $("sc-again").open = true;
    paint();
    $("sc-again-h").focus();
    $("sc-again").scrollIntoView({ block: "nearest" });
  });
  act("sc-erase", restart);
  act("sc-remove", async (me) => { await call(me, "DELETE", "model"); await load(me); $("sc-h").focus(); });
  $("sc-map").addEventListener("click", () => { $("sc-map").href = document.querySelector(".pg-brand").href + "#node=" + own.key; });
  for (const [id, times] of [["sc-closer", 1.25], ["sc-further", 0.8]]) $(id).addEventListener("click", () => shown?.viewer?.zoom(times));

  $("sc-shutter").addEventListener("click", () => { if (cam?.paused === "roll") $("sc-roll-open").click(); else take(true); });
  $("sc-done").addEventListener("click", () => $("sc-cam").close());
  $("sc-there").addEventListener("click", () => anchored(true));
  $("sc-elsewhere").addEventListener("click", () => anchored(false));
  $("sc-skip").addEventListener("click", () => { if (cam?.goal) Object.assign(own, giveUp(cam.goal, placed(own), own.skipped, own.place, own.wall)); });
  $("sc-roll-open").addEventListener("click", () => {
    const open = $("sc-roll").hidden;
    roll(open);
    if (cam && !cam.anchor && cam.stream) cam.paused = open ? "roll" : "";
  });

  addEventListener("online", () => { if (own) { own.delay = 0; wake(own); } });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      Object.assign(sense, { lost: true, R: null, gyro: [] });         // the gyroscope stops with the page
      if (cam) { release(cam); cam.paused = "paused"; }
      return;
    }
    if (!own) return;
    if (cam) { Object.assign(cam, { paused: "start", opened: performance.now() }); sound?.resume().catch(() => {}); film(cam); }
    own.delay = 0;
    wake(own);
    load(own);
  });
  addEventListener("beforeunload", (event) => { if (own?.photos.some((p) => p.bytes)) event.preventDefault(); });
})();
