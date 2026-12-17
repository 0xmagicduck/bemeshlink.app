  // ------------------------------------------------------------- radio relief (home)
  // The coverage grid drawn in 3D: one ridge per row of the grid, raised by the chance that a
  // handheld in the street reaches the mesh there. The region's repeaters stand on it as masts,
  // live links arc between them and pulses run along the links, picked by their packet count, at
  // a pace that follows the relays of the last hour. Three.js camera projected onto Canvas 2D. Reduced motion gets a
  // still frame; the Plan view (Leaflet) stays the keyboard route to every repeater.
  const RELIEF = { stop: null, played: false, yaw: -0.14, pitch: 0.96, zoom: 1, paused: false };
  function relief(host) {
    RELIEF.stop?.();
    host.innerHTML = "";
    const reg = D.meta.region, grid = D.coverage?.ok ? D.coverage.grid : null;
    const canvas = document.createElement("canvas");
    const ctx = canvas.getContext("2d");
    if (!ctx || !grid) return;
    host.appendChild(canvas);
    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    let still = reduced.matches || RELIEF.paused;
    const toggle = $("#motion-toggle");
    function syncMotion() {
      toggle.hidden = reduced.matches;
      still = reduced.matches || RELIEF.paused;
      toggle.title = still ? tr("Play animation") : tr("Pause animation");
      toggle.setAttribute("aria-label", toggle.title);
      toggle.querySelector("path").setAttribute("d", still ? "M7 4v16l12-8z" : "M9 5v14m6-14v14");
      wake();
    }
    // A Belgian area is framed on its borders and drawn as its own silhouette: only the ridges
    // inside the outline are traced, the outline lies draped over them. Anywhere else the relief
    // is a disc around the region's centre, with range rings.
    const outline = Array.isArray(reg.outline) && reg.outline.length ? reg.outline : null;
    let lat0 = reg.lat, lon0 = reg.lon, hx, hy;
    if (outline) {
      let s = 90, n = -90, w = 180, e = -180;
      for (const ring of outline) for (const [la, lo] of ring) { s = Math.min(s, la); n = Math.max(n, la); w = Math.min(w, lo); e = Math.max(e, lo); }
      lat0 = (s + n) / 2; lon0 = (w + e) / 2;
      hx = ((e - w) / 2) * 111.32 * Math.cos(lat0 * Math.PI / 180) * 1.03; hy = ((n - s) / 2) * 110.57 * 1.03;
    }
    const kx = 111.32 * Math.cos(lat0 * Math.PI / 180), ky = 110.57;
    const R = outline ? Math.max(hx, hy) : reg.radius_km * 1.28;   // km shown around the centre
    if (!outline) hx = hy = R;
    const rings = outline ? outline.map((ring) => ring.map(([la, lo]) => [(lo - lon0) * kx, (la - lat0) * ky])) : [];
    function inside(x, y) {
      if (!outline) return x * x + y * y <= R * R;
      let odd = false;
      for (const ring of rings) for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
        const [xi, yi] = ring[i], [xj, yj] = ring[j];
        if ((yi > y) !== (yj > y) && x < xi + ((y - yi) * (xj - xi)) / (yj - yi)) odd = !odd;
      }
      return odd;
    }
    const C = {
      land: cssv("--land"), terrain: cssv("--terrain"), ink: cssv("--ink"), ink2: cssv("--ink-2"), ring: cssv("--ring"),
      signal: cssv("--coverage"), accent: cssv("--s2"), bridge: cssv("--s2"), sans: cssv("--sans"),
    };
    // ---- the ridges: ROWS lines of COLS samples over the disc, heights filled once the grid is read
    const ROWS = outline ? 76 : 58, COLS = outline ? Math.min(150, Math.round(ROWS * 1.5 * hx / hy)) : 92;
    const step = (2 * hx) / (COLS - 1);
    const rows = [];
    for (let r = 0; r < ROWS; r++) {
      const y = hy - (2 * hy * r) / (ROWS - 1);         // north first: drawn back to front
      const half = outline ? hx : Math.sqrt(Math.max(0, R * R - y * y));
      const n = Math.max(2, Math.round((2 * half) / step) + 1);
      const xs = Float32Array.from({ length: n }, (_, i) => -half + (2 * half * i) / (n - 1));
      rows.push({ y, xs, p: new Float32Array(n), in: Uint8Array.from(xs, (x) => (outline ? inside(x, y) : 1)) });
    }
    if (outline && !rows.some((row) => row.in.some(Boolean))) return;
    let field = null;                                     // p over the grid (0..1), row 0 = north
    const [[south, west], [north, east]] = grid.bounds;
    const N = grid.size;
    function pAt(x, y) {
      if (!field) return 0;
      const lat = lat0 + y / ky, lon = lon0 + x / kx;
      const fi = ((north - lat) / (north - south)) * N - 0.5, fj = ((lon - west) / (east - west)) * N - 0.5;
      if (fi < 0 || fj < 0 || fi > N - 1 || fj > N - 1) return 0;
      const i = Math.floor(fi), j = Math.floor(fj), di = fi - i, dj = fj - j;
      const at = (a, b) => field[Math.min(N - 1, a) * N + Math.min(N - 1, b)];
      return (at(i, j) * (1 - dj) + at(i, j + 1) * dj) * (1 - di) + (at(i + 1, j) * (1 - dj) + at(i + 1, j + 1) * dj) * di;
    }
    gridBytes(grid).then((bytes) => {
      const raw = new Float32Array(N * N);
      for (let k = 0; k < N * N; k++) raw[k] = bytes[k] === 255 ? 0 : Math.min(1, bytes[k] / 250);
      // a light 3 × 3 blur: the 250 m cells read as a landscape, not as stairs
      field = new Float32Array(N * N);
      for (let i = 0; i < N; i++) for (let j = 0; j < N; j++) {
        let sum = 0, w = 0;
        for (let a = -1; a <= 1; a++) for (let b = -1; b <= 1; b++) {
          const ii = i + a, jj = j + b;
          if (ii < 0 || jj < 0 || ii >= N || jj >= N) continue;
          const k = a || b ? 1 : 2;
          sum += raw[ii * N + jj] * k; w += k;
        }
        field[i * N + j] = sum / w;
      }
      for (const row of rows) for (let i = 0; i < row.xs.length; i++) row.p[i] = row.in[i] ? pAt(row.xs[i], row.y) : 0;
      drape = rings.map((ring) => ring.map(([x, y]) => [x, y, pAt(x, y)]));
      for (const m of masts) m.p = pAt(m.x, m.y);
      riseFrom = performance.now();
      wake();
    }).catch((err) => console.warn("relief grid", err));
    // ---- masts and links
    const masts = [], byPk = new Map();
    for (const n of D.nodes) {
      if (!n.region || n.status === "retired" || !Number.isFinite(n.lat) || !Number.isFinite(n.lon) || Math.abs(n.lat) < 0.01) continue;
      const x = (n.lon - lon0) * kx, y = (n.lat - lat0) * ky;
      if (outline ? Math.abs(x) > hx || Math.abs(y) > hy : x * x + y * y > R * R) continue;
      const status = st(n.status);
      const m = { n, x, y, p: 0, color: cssv(status.color), shape: status.shape, flash: 0, sx: 0, sy: 0 };
      masts.push(m);
      byPk.set(n.pk, m);
    }
    masts.sort((a, b) => b.y - a.y);
    let links = [];
    for (const e of D.edges || []) {
      const a = byPk.get(e.a), b = byPk.get(e.b);
      if (a && b && e.live !== false) links.push({ a, b, w: e.w || 1, bridge: !!e.bridge, d: Math.hypot(a.x - b.x, a.y - b.y) });
    }
    // the busiest links only: thousands of arcs (the whole country) fog the relief into a haze;
    // bridges stay, they are what holds the mesh together
    const LINKS_MAX = 420;
    if (links.length > LINKS_MAX) {
      links.sort((p, q) => q.bridge - p.bridge || q.w - p.w);
      links = links.slice(0, LINKS_MAX);
    }
    const wMax = Math.max(1, ...links.map((l) => l.w));
    const cumulative = [];
    links.reduce((sum, l, i) => (cumulative[i] = sum + l.w), 0);
    const relays = D.summary?.relays_1h || 0;
    const perSecond = Math.min(8, Math.max(0.6, 1.2 * Math.log2(1 + relays / 60)));
    // ---- camera
    // a dense mesh (the whole country) gets shorter masts and smaller heads, or it reads as a forest
    const dense = Math.min(1, Math.max(0.4, Math.sqrt(80 / Math.max(1, masts.length))));
    const H = R * 0.21, MAST = R * 0.075 * dense, DIST = R * 5.2;
    let drape = [];
    // range rings at a round step, at most five of them; a scale bar instead for an outline
    const ringStep = [5, 10, 20, 25, 50, 100, 200].find((s) => R / s <= 5) || 500;
    const barKm = [5, 10, 20, 25, 50, 100].filter((s) => s <= (2 * hx) / 4).pop() || 5;
    let W = 0, Hpx = 0, dpr = 1, scale = 1, cx = 0, cy = 0, yaw = RELIEF.yaw, pitch = RELIEF.pitch;
    // Combine the orbit and perspective divide once per frame. Reuse the point
    // and result for the thousands of grid samples projected each time.
    const view = new Atlas.Matrix4(), orbit = new Atlas.Matrix4(), point = new Atlas.Vector3();
    const out = [0, 0, 0];
    function camera() {
      view.makeRotationX(-pitch).multiply(orbit.makeRotationZ(yaw));
    }
    function project(x, y, z) {
      point.set(x, y, z).applyMatrix4(view);
      const k = DIST / (DIST - point.z);
      out[0] = cx + point.x * k * scale;
      out[1] = cy - point.y * k * scale;
      out[2] = k;
      return out;
    }
    function resize() {
      const box = host.getBoundingClientRect();
      dpr = Math.min(2, devicePixelRatio || 1);
      W = Math.max(1, Math.round(box.width * dpr)); Hpx = Math.max(1, Math.round(box.height * dpr));
      canvas.width = W; canvas.height = Hpx;
      scale = RELIEF.zoom * Math.min(W / (2.12 * R), Math.max(1, Hpx - 70 * dpr) / (1.45 * R));
      cx = W / 2;
      cy = Hpx * 0.5;
    }
    // ---- drawing
    const ease = (t) => 1 - Math.pow(1 - Math.min(1, Math.max(0, t)), 3);
    let riseFrom = null, lift = 0, hover = null, pulses = [], spawn = 0, last = 0;
    function glyph(m, x, y, size, alpha) {
      ctx.globalAlpha = alpha;
      ctx.fillStyle = m.color; ctx.strokeStyle = m.color; ctx.lineWidth = 1.6 * dpr;
      ctx.beginPath();
      if (m.shape === "diamond") { ctx.moveTo(x, y - size); ctx.lineTo(x + size, y); ctx.lineTo(x, y + size); ctx.lineTo(x - size, y); ctx.closePath(); ctx.fill(); }
      else if (m.shape === "tri") { ctx.moveTo(x - size, y - size * 0.7); ctx.lineTo(x + size, y - size * 0.7); ctx.lineTo(x, y + size); ctx.closePath(); ctx.fill(); }
      else if (m.shape === "cross") { const s = size * 0.85; ctx.moveTo(x - s, y - s); ctx.lineTo(x + s, y + s); ctx.moveTo(x + s, y - s); ctx.lineTo(x - s, y + s); ctx.lineWidth = 2.2 * dpr; ctx.stroke(); }
      else if (m.shape === "ring") { ctx.arc(x, y, size * 0.8, 0, 7); ctx.stroke(); }
      else { ctx.arc(x, y, size * 0.78, 0, 7); ctx.fill(); }
    }
    function drawMast(m, rise, grow, now) {
      const z0 = m.p * H * rise, z1 = z0 + MAST * grow;
      const [bx, by] = project(m.x, m.y, z0);
      const [tx, ty, k] = project(m.x, m.y, z1);
      m.sx = tx; m.sy = ty;
      if (grow <= 0) return;
      ctx.globalAlpha = 0.25 + 0.5 * dense;
      ctx.strokeStyle = C.ink; ctx.lineWidth = 1 * dpr;
      ctx.beginPath(); ctx.moveTo(bx, by); ctx.lineTo(tx, ty); ctx.stroke();
      let size = (2.3 + 1.6 * k) * dpr * (0.55 + 0.45 * dense) * (m === hover ? 1.8 : 1);
      // a repeater that is down blinks slowly: the one motion meant to be noticed
      const alert = m.n.status === "down" || m.n.status === "likely-down";
      const alpha = alert && !still ? 0.55 + 0.45 * Math.sin(now / 420) : 1;
      if (m.flash > 0) {
        ctx.globalAlpha = m.flash * 0.8;
        ctx.strokeStyle = C.accent; ctx.lineWidth = 1.2 * dpr;
        ctx.beginPath(); ctx.arc(tx, ty, size + (1 - m.flash) * 14 * dpr, 0, 7); ctx.stroke();
      }
      glyph(m, tx, ty, size, alpha);
    }
    function curve(l, t, o) {
      // quadratic arc from mast top to mast top, raised by the link's length
      const za = l.a.p * H * lift + MAST, zb = l.b.p * H * lift + MAST;
      const [ax, ay] = project(l.a.x, l.a.y, za); const A = [ax, ay];
      const [mx, my] = project((l.a.x + l.b.x) / 2, (l.a.y + l.b.y) / 2, Math.max(za, zb) + l.d * 0.36); const M = [mx, my];
      const [bx, by] = project(l.b.x, l.b.y, zb);
      if (t === undefined) return [A, M, [bx, by]];
      const u = 1 - t;
      o[0] = u * u * A[0] + 2 * u * t * M[0] + t * t * bx;
      o[1] = u * u * A[1] + 2 * u * t * M[1] + t * t * by;
      return o;
    }
    function frame(now) {
      const p = still || RELIEF.played ? 1 : riseFrom === null ? 0 : (now - riseFrom) / 1350;
      const rise = ease(p), grow = ease((p - 0.3) / 0.5), linkAlpha = ease((p - 0.6) / 0.4);
      if (p >= 1 && riseFrom !== null) RELIEF.played = true;
      lift = rise;
      camera();
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, W, Hpx);
      ctx.lineJoin = "round"; ctx.lineCap = "round";
      // A solid plinth follows each outline, including the provincial seams.
      function footprint(height) {
        ctx.beginPath();
        for (const ring of rings) {
          ring.forEach(([x, y], i) => {
            const [px, py] = project(x, y, height);
            i ? ctx.lineTo(px, py) : ctx.moveTo(px, py);
          });
          ctx.closePath();
        }
      }
      if (outline) {
        ctx.fillStyle = C.land;
        ctx.strokeStyle = C.terrain;
        ctx.lineWidth = dpr;
        for (let layer = 3; layer >= 0; layer--) {
          footprint(-layer * R * 0.015);
          ctx.globalAlpha = 1;
          ctx.fill("evenodd");
          ctx.globalAlpha = layer ? 0.35 : 0.85;
          ctx.stroke();
        }
      }
      // range rings on the ground (disc only)
      ctx.globalAlpha = 1;
      for (let r = ringStep; !outline && r < R; r += ringStep) {
        ctx.strokeStyle = C.ring; ctx.lineWidth = 1 * dpr; ctx.setLineDash([2 * dpr, 5 * dpr]);
        ctx.beginPath();
        for (let a = 0; a <= 96; a++) { const [x, y] = project(r * Math.cos(a / 96 * Math.PI * 2), r * Math.sin(a / 96 * Math.PI * 2), 0); a ? ctx.lineTo(x, y) : ctx.moveTo(x, y); }
        ctx.stroke();
      }
      ctx.setLineDash([]);
      // ridges, north to south; masts slot in between the rows they stand among
      let next = 0;
      for (let r = 0; r < rows.length; r++) {
        const row = rows[r];
        while (next < masts.length && masts[next].y > row.y) drawMast(masts[next++], rise, grow, now);
        const n = row.xs.length, depthFade = (outline ? 0.62 : 0.38) + (outline ? 0.38 : 0.62) * (r / (rows.length - 1));
        const top = new Float32Array(2 * n);
        for (let i = 0; i < n; i++) { const [x, y] = project(row.xs[i], row.y, row.p[i] * H * rise); top[2 * i] = x; top[2 * i + 1] = y; }
        ctx.beginPath();
        ctx.moveTo(top[0], top[1]);
        for (let i = 1; i < n; i++) ctx.lineTo(top[2 * i], top[2 * i + 1]);
        for (let i = n - 1; i >= 0; i--) { const [x, y] = project(row.xs[i], row.y, 0); ctx.lineTo(x, y); }
        ctx.closePath();
        ctx.globalAlpha = 1; ctx.fillStyle = C.land; ctx.fill();
        // the faint line everywhere, then the coverage classes of the map (20 %, 50 %, 80 %)
        ctx.globalAlpha = 0.56 * depthFade; ctx.strokeStyle = C.terrain; ctx.lineWidth = 1 * dpr;
        ctx.beginPath();
        for (let i = 0, open = false; i < n - 1; i++) {
          if (row.in[i] && row.in[i + 1]) {
            if (!open) ctx.moveTo(top[2 * i], top[2 * i + 1]);
            ctx.lineTo(top[2 * i + 2], top[2 * i + 3]);
            open = true;
          } else open = false;
        }
        ctx.stroke();
        for (const [threshold, alpha, width] of [[0.2, 0.45, 1.1], [0.5, 0.75, 1.5], [0.8, 1, 2.1]]) {
          ctx.globalAlpha = alpha * depthFade; ctx.strokeStyle = C.signal; ctx.lineWidth = width * dpr;
          ctx.beginPath();
          let open = false;
          for (let i = 0; i < n - 1; i++) {
            if (row.in[i] && row.in[i + 1] && row.p[i] >= threshold && row.p[i + 1] >= threshold) {
              if (!open) ctx.moveTo(top[2 * i], top[2 * i + 1]);
              ctx.lineTo(top[2 * i + 2], top[2 * i + 3]);
              open = true;
            } else open = false;
          }
          ctx.stroke();
        }
      }
      while (next < masts.length) drawMast(masts[next++], rise, grow, now);
      // the borders, draped over the ridges
      if (drape.length) {
        ctx.globalAlpha = 0.75; ctx.strokeStyle = C.signal; ctx.lineWidth = 1 * dpr;
        for (const ring of drape) {
          ctx.beginPath();
          ring.forEach(([x, y, p], i) => { const [px, py] = project(x, y, p * H * rise); i ? ctx.lineTo(px, py) : ctx.moveTo(px, py); });
          ctx.closePath(); ctx.stroke();
        }
      }
      // links above the relief
      if (linkAlpha > 0) {
        for (const l of links) {
          const lit = hover && (l.a === hover || l.b === hover);
          const [A, M, B] = curve(l);
          ctx.globalAlpha = linkAlpha * (lit ? 0.95 : (0.1 + 0.32 * Math.log1p(l.w) / Math.log1p(wMax)) * (0.45 + 0.55 * dense));
          ctx.strokeStyle = lit ? C.accent : l.bridge ? C.bridge : C.signal;
          ctx.lineWidth = (lit ? 1.6 : 1) * dpr;
          ctx.beginPath(); ctx.moveTo(A[0], A[1]); ctx.quadraticCurveTo(M[0], M[1], B[0], B[1]); ctx.stroke();
        }
      }
      // pulses: a dot and a short trail; a mast flashes when one arrives
      const o = [0, 0];
      for (const q of pulses) {
        for (let k = 0; k < 5; k++) {
          const t = q.t - k * 0.035;
          if (t < 0) break;
          curve(q.l, q.dir > 0 ? t : 1 - t, o);
          ctx.globalAlpha = (1 - k / 5) * (k ? 0.5 : 1);
          ctx.fillStyle = C.accent;
          ctx.beginPath(); ctx.arc(o[0], o[1], (k ? 1.6 : 2.4) * dpr, 0, 7); ctx.fill();
        }
      }
      // north and the distance of the rings, on the near rim
      ctx.globalAlpha = 0.6; ctx.fillStyle = C.ink2; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.font = `500 ${11 * dpr}px ${C.sans}`;
      const [nx, ny] = project(0, hy * 1.07, 0); ctx.fillText(tr("N"), nx, ny);
      if (outline) {
        // the bar measures the near edge, but sits in the canvas whatever the turn
        const [p0x, p0y] = project(hx * 0.4 - barKm, -hy * 1.04, 0);
        const [p1x, p1y] = project(hx * 0.4, -hy * 1.04, 0);
        const len = Math.hypot(p1x - p0x, p1y - p0y), pad = 28 * dpr;
        const bx = Math.min(W - pad, pad + len), by = Hpx - 26 * dpr;
        const ax = bx - len, ay = by;
        ctx.strokeStyle = C.ink2; ctx.lineWidth = 1 * dpr;
        ctx.beginPath(); ctx.moveTo(ax, ay - 4 * dpr); ctx.lineTo(ax, ay); ctx.lineTo(bx, by); ctx.lineTo(bx, by - 4 * dpr); ctx.stroke();
        ctx.fillText(tr`${barKm} km`, (ax + bx) / 2, (ay + by) / 2 + 11 * dpr);
      } else {
        for (let r = ringStep; r < R; r += ringStep) { const [x, y] = project(r * 0.72, -r * 0.72, 0); ctx.fillText(tr`${r} km`, x + 10 * dpr, y + 8 * dpr); }
      }
      ctx.globalAlpha = 1;
    }
    function advance(now, dt) {
      if (!still && !dragging && now - touched > 3500) {
        yaw = RELIEF.yaw + 0.105 * Math.sin((now - swayFrom) / 7000);
      }
      if (still || !RELIEF.played || !links.length) return;
      spawn += dt * perSecond;
      while (spawn >= 1) {
        spawn -= 1;
        const r = Math.random() * cumulative[cumulative.length - 1];
        let lo = 0, hi = cumulative.length - 1;
        while (lo < hi) { const mid = (lo + hi) >> 1; if (cumulative[mid] < r) lo = mid + 1; else hi = mid; }
        pulses.push({ l: links[lo], t: 0, dir: Math.random() < 0.5 ? 1 : -1, speed: 0.5 + Math.random() * 0.45 });
      }
      for (const q of pulses) {
        q.t += dt * q.speed;
        if (q.t >= 1) (q.dir > 0 ? q.l.b : q.l.a).flash = 1;
      }
      pulses = pulses.filter((q) => q.t < 1.18);
      for (const m of masts) if (m.flash > 0) m.flash = Math.max(0, m.flash - dt * 1.5);
    }
    // ---- loop, visibility, interaction
    let raf = 0, visible = true, dragging = null, touched = -1e9, swayFrom = performance.now();
    function loop() {
      const now = performance.now();       // one clock for the rise, the sway and the pulses
      raf = 0;
      // Keep idle motion near 30 fps even on high-refresh screens.
      if (!still && !dragging && last && now - last < 31) {
        raf = requestAnimationFrame(loop);
        return;
      }
      const dt = Math.min(0.05, (now - (last || now)) / 1000);
      last = now;
      advance(now, dt);
      frame(now);
      if (!still && visible && !document.hidden) raf = requestAnimationFrame(loop);
    }
    function wake() { if (!raf) { last = 0; raf = requestAnimationFrame(loop); } }
    const ro = new ResizeObserver(() => { resize(); wake(); });
    ro.observe(host);
    const io = new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; if (visible) wake(); });
    io.observe(host);
    const onVisibility = () => { if (!document.hidden) wake(); };
    document.addEventListener("visibilitychange", onVisibility);
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", tr`Relief of the estimated coverage around ${D.meta.region.name_fr && french ? D.meta.region.name_fr : D.meta.region.name}, with ${masts.length} repeaters`);
    function nearest(ev) {
      const box = canvas.getBoundingClientRect();
      const x = (ev.clientX - box.left) * dpr, y = (ev.clientY - box.top) * dpr;
      let best = null, bestD = (16 * dpr) ** 2;
      for (const m of masts) { const d = (m.sx - x) ** 2 + (m.sy - y) ** 2; if (d < bestD) { bestD = d; best = m; } }
      return best;
    }
    canvas.addEventListener("pointerdown", (ev) => {
      dragging = { x: ev.clientX, y: ev.clientY, yaw, pitch, moved: false, id: ev.pointerId };
    });
    canvas.addEventListener("pointermove", (ev) => {
      if (dragging && dragging.id === ev.pointerId && (ev.buttons || ev.pointerType !== "mouse")) {
        const dx = ev.clientX - dragging.x, dy = ev.clientY - dragging.y;
        if (!dragging.moved && Math.hypot(dx, dy) > 4) { dragging.moved = true; canvas.setPointerCapture?.(ev.pointerId); hideTip(); }
        if (dragging.moved) {
          yaw = Math.max(-0.75, Math.min(0.75, dragging.yaw + dx * 0.006));
          pitch = Math.max(0.72, Math.min(1.22, dragging.pitch - dy * 0.004));
          RELIEF.yaw = yaw; RELIEF.pitch = pitch; touched = performance.now(); swayFrom = touched;
          wake();
        }
        return;
      }
      if (ev.pointerType !== "mouse") return;
      const m = nearest(ev);
      if (m !== hover) { hover = m; canvas.style.cursor = m ? "pointer" : "grab"; wake(); }
      if (m) showTip(ev, `<b>${esc(m.n.name)}</b>${row(tr("State"), esc(st(m.n.status).label))}${row(tr("Relays in the last hour"), fmt(m.n.relays_1h || 0, 0))}`);
      else hideTip();
    });
    const release = (ev) => {
      const wasDrag = dragging?.moved;
      dragging = null;
      if (ev.type === "pointerup" && !wasDrag) { const m = nearest(ev); if (m) { hideTip(); openNode(m.n.pk); } }
    };
    canvas.addEventListener("pointerup", release);
    canvas.addEventListener("pointercancel", release);
    canvas.addEventListener("pointerleave", (ev) => { if (ev.pointerType === "mouse" && hover) { hover = null; hideTip(); wake(); } });
    function zoom(delta) {
      RELIEF.zoom = Math.max(0.7, Math.min(1.9, RELIEF.zoom + delta));
      $("#closer").disabled = RELIEF.zoom >= 1.9;
      $("#farther").disabled = RELIEF.zoom <= 0.7;
      resize();
      wake();
    }
    $("#closer").onclick = () => zoom(0.3);
    $("#farther").onclick = () => zoom(-0.3);
    $("#recenter").onclick = () => {
      yaw = RELIEF.yaw = -0.14;
      pitch = RELIEF.pitch = 0.96;
      touched = swayFrom = performance.now();
      RELIEF.zoom = 1;
      zoom(0);
    };
    toggle.onclick = () => {
      RELIEF.paused = !RELIEF.paused;
      RELIEF.yaw = yaw;
      swayFrom = performance.now();
      syncMotion();
    };
    reduced.addEventListener("change", syncMotion);
    syncMotion();
    zoom(0);
    RELIEF.stop = () => {
      cancelAnimationFrame(raf); raf = 0;
      reduced.removeEventListener("change", syncMotion);
      $("#closer").onclick = $("#farther").onclick = $("#recenter").onclick = toggle.onclick = null;
      ro.disconnect(); io.disconnect();
      document.removeEventListener("visibilitychange", onVisibility);
      RELIEF.stop = null;
    };
  }
