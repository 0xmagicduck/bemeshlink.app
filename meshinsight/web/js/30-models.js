  // ------------------------------------ radio model, terrain, graph algorithms
  // same formulas as radio.py: Student-t (nu = 4) shadowing, logistic blockage
  const t4 = (t) => { const u = t / Math.sqrt(4 + t * t); return 0.5 + 0.75 * u * (1 - (u * u) / 3); };
  const logistic = (z) => (z > -40 ? 1 / (1 + Math.exp(-z)) : 0);
  const RM = {
    x: (M, d) => Math.log10(Math.max(d, 0.3)) - M.xbar,
    mean: (M, d, e = 0, b = 0) => M.mu + e + b + M.beta * RM.x(M, d),
    open: (M, d) => (M.block_a0 === null || M.block_a0 === undefined ? 1 : 1 - logistic(M.block_a0 + M.block_a1 * RM.x(M, d))),
    link: (M, d, e = 0, b = 0, loss = 0) => RM.open(M, d) * t4((RM.mean(M, d, e, b) - M.c - loss) / M.tau),
  };
  function elevation(grid, lat, lon) {
    if (!grid) return null;
    const [cols, rows] = grid.size;
    const x = (lon - grid.origin[1]) / grid.step[1], y = (lat - grid.origin[0]) / grid.step[0];
    if (x < 0 || x > cols - 1 || y < 0 || y > rows - 1) return null;
    const i = Math.min(Math.floor(x), cols - 2), j = Math.min(Math.floor(y), rows - 2);
    const a = x - i, b = y - j, k = j * cols + i, z = grid.elevation_m;
    return (1 - b) * ((1 - a) * z[k] + a * z[k + 1]) + b * ((1 - a) * z[k + cols] + a * z[k + cols + 1]);
  }
  function terrainLoss(grid, a, b, d, ha = 15, hb = 15) {
    const za = elevation(grid, ...a), zb = elevation(grid, ...b);
    if (za === null || zb === null || d < 0.1) return 0;
    const meters = d * 1000, wavelength = 299.792458 / grid.mhz;
    const n = Math.max(2, Math.min(160, Math.ceil(d / (grid.step_km * 0.5))));
    let worst = -Infinity;
    for (let i = 1; i < n; i++) {
      const t = i / n, span = meters * meters * t * (1 - t);
      const z = elevation(grid, a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]));
      const above = z + span / (2 * 6371000 * 4 / 3) - ((1 - t) * (za + ha) + t * (zb + hb));
      worst = Math.max(worst, Math.SQRT2 * above / Math.sqrt(wavelength * span / meters));
    }
    const v = worst - 0.1;
    return worst <= -0.78 ? 0 : Math.min(18, Math.max(0, 6.9 + 20 * Math.log10(Math.hypot(v, 1) + v)));
  }
  function components(adj, extra) {
    const nodes = new Set([...adj.keys(), ...(extra || [])]), seen = new Set(), comps = [];
    for (const s0 of nodes) {
      if (seen.has(s0)) continue;
      const comp = new Set([s0]); seen.add(s0);
      const q = [s0];
      while (q.length) { const u = q.pop(); for (const v of adj.get(u) || []) if (!seen.has(v)) { seen.add(v); comp.add(v); q.push(v); } }
      comps.push(comp);
    }
    return comps.sort((a, b) => b.size - a.size);
  }
  function cutVertices(adj) {
    const disc = new Map(), low = new Map(), aps = new Set();
    let t = 0;
    const dfs = (u, parent) => {
      disc.set(u, t); low.set(u, t); t++;
      let children = 0;
      for (const v of adj.get(u) || []) {
        if (v === parent) continue;
        if (!disc.has(v)) {
          children++;
          dfs(v, u);
          low.set(u, Math.min(low.get(u), low.get(v)));
          if (parent !== null && low.get(v) >= disc.get(u)) aps.add(u);
        } else low.set(u, Math.min(low.get(u), disc.get(v)));
      }
      if (parent === null && children > 1) aps.add(u);
    };
    for (const u of adj.keys()) if (!disc.has(u)) dfs(u, null);
    return aps;
  }
  // (exposed, main, two neighbours) among live regional repeaters, as planner.resilience
  function resilience(adj, region) {
    const main = components(adj, region)[0] || new Set();
    const exposed = new Set();
    for (const a of cutVertices(adj)) {
      const sub = new Map();
      for (const [k, vs] of adj) if (k !== a) sub.set(k, new Set([...vs].filter((v) => v !== a)));
      const comps = components(sub, [...region].filter((r) => r !== a));
      let best = null, bk = -1;
      for (const c of comps) { let k = 0; for (const v of c) if (main.has(v)) k++; if (k > bk) { bk = k; best = c; } }
      for (const c of comps) if (c !== best) for (const v of c) if (region.has(v)) exposed.add(v);
    }
    const two = new Set([...region].filter((u) => (adj.get(u) || new Set()).size >= 2));
    return { exposed, main: new Set([...main].filter((u) => region.has(u))), mainAll: main, two };
  }
  // "Can I connect here?": the same computation as coverage.py, so the position never leaves the
  // browser. P(reach the main mesh) for a device at a point: Gauss-Hermite quadrature over the
  // device's own effect (shared by all its links), one chance per 45° sector (links in the same
  // direction cross the same nearby obstacles), sectors independent given that effect.
  const GH = {
    1: [[0, 1]],
    3: [[-Math.sqrt(3), 1 / 6], [0, 2 / 3], [Math.sqrt(3), 1 / 6]],
    5: [[-2.856970013872806, 0.011257411327720691], [-1.355626179974266, 0.22207592200561266], [0, 8 / 15],
      [1.355626179974266, 0.22207592200561266], [2.856970013872806, 0.011257411327720691]],
  };
  const COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
  const sectorOf = (dx, dy) => Math.floor((((Math.atan2(dx, dy) * 180) / Math.PI + 360) % 360 + 22.5) / 45) % 8;
  function rangeKm(M, eff, p, lo = 0.1, hi = 200) {
    // as radio.range_km: bisection in log-distance
    if (RM.link(M, lo, eff) < p) return 0;
    if (RM.link(M, hi, eff) >= p) return hi;
    let a = Math.log10(lo), b = Math.log10(hi);
    for (let i = 0; i < 40; i++) {
      const mid = 0.5 * (a + b);
      if (RM.link(M, 10 ** mid, eff) >= p) a = mid;
      else b = mid;
    }
    return 10 ** (0.5 * (a + b));
  }
  // P: the report's planner section, C: its coverage section
  function reachContext(P, C) {
    if (!P?.ok || !C?.ok) return null;
    const gr = P.grid, main = new Set(C.main);
    const nodes = Object.entries(P.nodes).filter(([pk]) => main.has(pk))
      .map(([pk, n]) => ({ pk, lat: n[0], lon: n[1], tx: n[2], rx: n[3], x: (n[1] - gr.lon0) * gr.kx, y: (n[0] - gr.lat0) * gr.ky }));
    return { M: P.model, terrain: P.terrain, sigma: Math.max(0, C.sigma_db), devices: C.devices, nodes, gr, cuts: new Map(),
      maxEff: nodes.length ? Math.max(...nodes.map((n) => Math.max(n.tx, n.rx))) : 0 };
  }
  function reachProbability(R, lat, lon, device, quad = 5, keep = 0) {
    const dev = R.devices[device].db, height = R.devices[device].height_m;
    const nodesQ = R.sigma > 0 ? GH[quad] : GH[1];
    const x = (lon - R.gr.lon0) * R.gr.kx, y = (lat - R.gr.lat0) * R.gr.ky;
    const eff = dev + nodesQ[nodesQ.length - 1][0] * R.sigma + R.maxEff;
    if (!R.cuts.has(eff)) R.cuts.set(eff, rangeKm(R.M, eff, 0.002));
    const cut = R.cuts.get(eff);
    const top = nodesQ.map(() => new Float64Array(8));
    const best = [];
    for (const n of R.nodes) {
      const dx = n.x - x, dy = n.y - y, d = Math.hypot(dx, dy);
      if (d > cut) continue;
      const loss = R.terrain ? terrainLoss(R.terrain, [lat, lon], [n.lat, n.lon], d, height, 15) : 0;
      const s = sectorOf(dx, dy);
      let avg = 0;
      nodesQ.forEach(([z, w], k) => {
        const e = dev + z * R.sigma;
        const p = Math.min(RM.link(R.M, d, e, n.rx, loss), RM.link(R.M, d, n.tx, e, loss));
        if (p > top[k][s]) top[k][s] = p;
        avg += w * p;
      });
      if (keep && avg >= 0.005) best.push({ p: avg, pk: n.pk, km: d, dir: COMPASS[s] });
    }
    let p = 0;
    nodesQ.forEach(([, w], k) => { let miss = 1; for (const q of top[k]) miss *= 1 - q; p += w * (1 - miss); });
    best.sort((a, b) => b.p - a.p);
    return { p: Math.min(1, Math.max(0, p)), best: best.slice(0, keep) };
  }
  function reachAt(R, lat, lon, device = "street", keep = 3) {
    const byDevice = {};
    let best = [];
    for (const name of Object.keys(R.devices)) {
      const r = reachProbability(R, lat, lon, name, 5, name === device ? keep : 0);
      byDevice[name] = r.p;
      if (name === device) best = r.best;
    }
    const advice = byDevice.street >= 0.8 ? "street_good" : byDevice.street >= 0.5 ? "street_likely"
      : byDevice.window >= 0.5 ? "window" : byDevice.roof >= 0.5 ? "roof" : "repeater";
    return { p: byDevice[device], byDevice, advice, best, km: Math.hypot((lon - R.gr.lon0) * R.gr.kx, (lat - R.gr.lat0) * R.gr.ky) };
  }
  // ------------------------------------------------------------ free prefixes
  // Port of prefixes.py: risk that a path-hash prefix is already held by an active relay in reach
  // of a site, from report.prefixes.occupants ([pk8, lat, lon, activity, name?]).
  function haversineKm(lat1, lon1, lat2, lon2) {
    const rad = Math.PI / 180, p1 = lat1 * rad, p2 = lat2 * rad, dp = p2 - p1, dl = (lon2 - lon1) * rad;
    const a = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
    return 2 * 6371 * Math.asin(Math.min(1, Math.sqrt(a)));
  }
  function linkP(d) {
    let p = (0.85 * Math.exp(-d / 8)) / 8;
    if (d <= 80) p += 0.15 / 80;
    else if (d <= 140) p += 0.01 / 80;
    return Math.max(p, 1e-9);
  }
  const prefixKernel = (d) => linkP(d) / linkP(0);
  const prefixKappa = (d) => Math.max(prefixKernel(d), prefixKernel(d / 2) ** 2);
  function prefixRisks(X, lat, lon, size = 1) {
    const out = new Map(), n = 2 * size;
    for (const [pk8, olat, olon, a, name] of X.occupants) {
      const p = pk8.slice(0, n);
      if (!out.has(p)) out.set(p, { keep: 1, nearest: null, unlocated: 0, holders: [] });
      const r = out.get(p);
      let k, d = null;
      if (olat === null) { k = X.k_noloc; r.unlocated += 1; } else {
        d = haversineKm(lat, lon, olat, olon);
        k = prefixKappa(d);
        if (r.nearest === null || d < r.nearest) r.nearest = d;
      }
      r.keep *= 1 - a * k;
      r.holders.push({ pk8, km: d, a, name: name || null });
    }
    for (const r of out.values()) {
      r.risk = 1 - r.keep;
      r.holders.sort((x, y) => (x.km === null) - (y.km === null) || (x.km ?? 0) - (y.km ?? 0));
    }
    return out;
  }
  function prefixTier(X, risk, nearest, unlocated) {
    if (!unlocated && (nearest === null || nearest > X.free_km)) return "free";
    return risk < X.low ? "low" : risk < X.medium ? "medium" : "high";
  }
  const prefixCell = (lat, lon) => (((Math.floor(lat * 50) * 7 + Math.floor(lon * 50) * 13) % 256) + 256) % 256;
  // every first byte at a site, best first, and a free 2-byte prefix under each of the best ones
  function prefixSuggest(X, lat, lon, limit = 8) {
    const one = prefixRisks(X, lat, lon, 1), two = prefixRisks(X, lat, lon, 2), cell = prefixCell(lat, lon);
    const all = [];
    for (let i = 0; i < 256; i++) {
      const prefix = i.toString(16).padStart(2, "0");
      const r = one.get(prefix);
      const e = r ? { prefix, risk: Math.round(r.risk * 1e4) / 1e4, nearest: r.nearest, holders: r.holders, reserved: X.reserved.includes(prefix) }
        : { prefix, risk: 0, nearest: null, holders: [], reserved: X.reserved.includes(prefix) };
      e.tier = e.reserved ? "reserved" : r ? prefixTier(X, r.risk, r.nearest, r.unlocated) : "free";
      all.push(e);
    }
    const key = (e) => [e.risk, e.nearest === null ? -1e9 : -Math.round(e.nearest * 10) / 10, (parseInt(e.prefix, 16) * 97 + cell) % 256];
    const ranked = all.filter((e) => !e.reserved).sort((a, b) => { const x = key(a), y = key(b); return x[0] - y[0] || x[1] - y[1] || x[2] - y[2]; });
    const pairs = [];
    for (const e of ranked.slice(0, limit)) {
      const f = parseInt(e.prefix, 16);
      for (let k = 0; k < 256; k++) {
        const p = e.prefix + ((f * 73 + cell * 29 + 41 + k * 157) % 256).toString(16).padStart(2, "0");
        if (!two.has(p)) { pairs.push({ prefix: p, first: e.prefix, firstRisk: e.risk, firstTier: e.tier }); break; }
      }
    }
    const counts = { free: 0, low: 0, medium: 0, high: 0 };
    for (const e of ranked) counts[e.tier] += 1;
    return { all, oneByte: ranked.slice(0, limit), twoByte: pairs, counts };
  }
