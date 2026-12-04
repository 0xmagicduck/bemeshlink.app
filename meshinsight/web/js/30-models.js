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
