// Radio and network models of the dashboard (reach, planner, prefixes), ported from the Python
// models; tests/test_coverage.py, test_clutter.py, test_planner.py and test_prefixes.py run them under
// Node and compare their numbers with Python. Plain JS on purpose: Node loads it without a build.
// ------------------------------------ radio model, terrain, graph algorithms
// same formulas as radio.py: Student-t (nu = 4) shadowing, logistic blockage
const t4 = (t) => { const u = t / Math.sqrt(4 + t * t); return 0.5 + 0.75 * u * (1 - (u * u) / 3); };
const logistic = (z) => (z > -40 ? 1 / (1 + Math.exp(-z)) : 0);
// standard normal CDF (Abramowitz & Stegun 7.1.26, error below 2e-7)
const Phi = (z) => {
  const x = Math.abs(z) / Math.SQRT2, t = 1 / (1 + 0.3275911 * x);
  const erfc = t * (0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429)))) * Math.exp(-x * x);
  return z >= 0 ? 1 - erfc / 2 : erfc / 2;
};
const RM = {
  x: (M, d) => Math.log10(Math.max(d, 0.3)) - M.xbar,
  mean: (M, d, e = 0, b = 0) => M.mu + e + b + M.beta * RM.x(M, d),
  // relay: between two repeaters (radio.p_open's relay); older reports carry no block_relay
  open: (M, d, relay = false) => (M.block_a0 === null || M.block_a0 === undefined ? 1
    : 1 - logistic(M.block_a0 + M.block_a1 * RM.x(M, d) + (relay ? M.block_relay || 0 : 0))),
  // normal: the Gaussian core of the shadowing, for devices (radio.p_link's normal)
  link: (M, d, e = 0, b = 0, loss = 0, normal = false, relay = false) => {
    const z = (RM.mean(M, d, e, b) - M.c - loss) / M.tau;
    return RM.open(M, d, relay) * (normal ? Phi(z) : t4(z));
  },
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
// as Terrain.loss: null where the grid has no elevation (the learned layer reads it as missing)
function terrainLossRaw(grid, a, b, d, ha = 15, hb = 15) {
  if (elevation(grid, ...a) === null || elevation(grid, ...b) === null) return null;
  return terrainLoss(grid, a, b, d, ha, hb);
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
const minKey = (c) => { let m = null; for (const v of c) if (m === null || v < m) m = v; return m; };
// (exposed, main, two neighbours) among live regional repeaters, as planner.Mesh: the main mesh
// is the largest group (then more regional repeaters, then the smallest key); a regional
// repeater is exposed when it is in the main mesh and a single failure cuts it off
function resilience(adj, region) {
  const g = new Map();
  const touch = (u) => { if (!g.has(u)) g.set(u, new Set()); return g.get(u); };
  for (const [u, vs] of adj) { touch(u); for (const v of vs) { touch(u).add(v); touch(v).add(u); } }
  region.forEach(touch);
  const nReg = (c) => { let k = 0; for (const v of c) if (region.has(v)) k++; return k; };
  const comps = components(g).map((c) => [c, c.size, nReg(c), minKey(c)])
    .sort((a, b) => b[1] - a[1] || b[2] - a[2] || (a[3] < b[3] ? -1 : a[3] > b[3] ? 1 : 0));
  const main = comps.length ? comps[0][0] : new Set();
  const sub = new Map([...main].map((u) => [u, g.get(u)]));
  const exposed = new Set();
  for (const a of [...cutVertices(sub)].sort()) {
    const rest = new Map();
    for (const [k, vs] of sub) if (k !== a) rest.set(k, new Set([...vs].filter((v) => v !== a)));
    const pieces = components(rest).map((c) => {
      let deg = 0;
      for (const v of c) deg += g.get(v).size;
      return [c, c.size, deg, minKey(c)];
    }).sort((x, y) => y[1] - x[1] || y[2] - x[2] || (x[3] < y[3] ? -1 : x[3] > y[3] ? 1 : 0));
    pieces.slice(1).forEach(([c]) => { for (const v of c) if (region.has(v)) exposed.add(v); });
  }
  const two = new Set([...region].filter((u) => g.get(u).size >= 2));
  return { exposed, main: new Set([...main].filter((u) => region.has(u))), mainAll: main, two, g };
}
// "Can I connect here?": the same computation as coverage.py, so the position never leaves the
// browser. P(reach the main mesh) for a device at a point: Gauss-Hermite quadrature over the
// device's own effect (shared by all its links), one chance per 45° sector (links in the same
// direction cross the same nearby obstacles), sectors independent given that effect. With a
// clutter grid (clutter.py) the device's offset follows the buildings around the point.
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
// the clutter grid of the coverage section, decoded once (clutter.py's Clutter)
function clutterGrid(c) {
  if (!c) return null;
  const bytes = (b64) => Uint8Array.from(atob(b64), (ch) => ch.charCodeAt(0));
  const k = -8.2 - 10 * Math.log10(15) + 10 * Math.log10(c.mhz || 869.6);
  return { lat0: c.origin[0], lon0: c.origin[1], dlat: c.step[0], dlon: c.step[1], cols: c.size[0], rows: c.size[1],
    height: bytes(c.height), cover: bytes(c.cover), k, ref: c.ref_db || {} };
}
function clutterAt(G, lat, lon) {
  const i = Math.round((lon - G.lon0) / G.dlon), j = Math.round((lat - G.lat0) / G.dlat);
  if (i < 0 || i >= G.cols || j < 0 || j >= G.rows) return null;
  const h = G.height[j * G.cols + i], f = G.cover[j * G.cols + i];
  return h === 255 || f === 255 ? null : { height: h * 0.25, cover: f / 250 };
}
// dB added to a device's base offset: the region's typical rooftop-to-street loss minus this one
function clutterShift(G, lat, lon, deviceM, ref) {
  const c = clutterAt(G, lat, lon);
  if (!c) return 0;
  const above = c.height - deviceM;
  const loss = above <= 0 || c.cover <= 0 ? 0
    : Math.min(1, c.cover / 0.35) * Math.min(35, Math.max(0, G.k + 20 * Math.log10(above)));
  return Math.max(-15, Math.min(6, ref - loss));
}
// ------------------------------------------------ learned layer (learn.py)
// boosted trees: [feature, threshold, nan_left, left, right, value] per tree, missing = null
function gbdtPredict(T, row) {
  let s = T.base || 0;
  for (const [feat, thr, nl, left, right, val] of T.trees) {
    let k = 0;
    while (feat[k] >= 0) {
      const v = row[feat[k]];
      if (v === null || v === undefined || Number.isNaN(v)) k = nl[k] ? left[k] : right[k];
      else k = v <= thr[k] ? left[k] : right[k];
    }
    s += val[k];
  }
  return s;
}
// learn.sector: compass sector of b seen from a, the planner's projection centred on a
function learnedSector(a, b) {
  const dx = (b[1] - a[1]) * 111.32 * Math.cos((a[0] * Math.PI) / 180), dy = (b[0] - a[0]) * 110.574;
  const deg = (Math.atan2(dx, dy) * (180 / Math.PI) + 360) % 360;
  return Math.floor((deg + 22.5) / 45) % 8;
}
// learn.Geo.path: clutter along the path and within 1 km of each end
function learnedPath(G, a, b, d) {
  if (!G) return [null, null, null, null];
  const n = Math.max(4, Math.min(40, Math.ceil(d / 0.25)));
  let cov = 0, hts = 0, k = 0, na = 0, nb = 0, ka = 0, kb = 0;
  for (let i = 1; i < n; i++) {
    const t = i / n, c = clutterAt(G, a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]));
    if (!c) continue;
    cov += c.cover; hts += c.height; k++;
    if (t * d <= 1) { na += c.height * c.cover; ka++; }
    if ((1 - t) * d <= 1) { nb += c.height * c.cover; kb++; }
  }
  return k ? [cov / k, hts / k, ka ? na / ka : null, kb ? nb / kb : null] : [null, null, null, null];
}
// residual dB of the link repeater -> device (learn.Learned.device_residual), clamped to 15 dB; the
// repeater's street effect is added below learn.STREET_GATE_M, as the street trees are gated
const STREET_GATE_M = 3.25;
function learnedResidual(R, dev, n, d, hDev, raw) {
  const L = R.learned, node = [n.lat, n.lon];
  const te = L.te[n.pk] ? L.te[n.pk][learnedSector(node, dev)] : null;
  const ca = R.clutter ? clutterAt(R.clutter, ...node) : null, cb = R.clutter ? clutterAt(R.clutter, ...dev) : null;
  const row = [Math.log10(Math.max(d, 0.05)), raw, hDev, n.tx, 0, te, null, ca ? ca.height : null, ca ? ca.cover : null,
    cb ? cb.height : null, cb ? cb.cover : null, ...learnedPath(R.clutter, node, dev, d)];
  const eff = L.street_effects && hDev <= STREET_GATE_M ? (L.street_effects[n.pk] || 0) : 0;
  return Math.max(-15, Math.min(15, gbdtPredict(L.trees, row) + (L.device_shift || 0) + eff));
}
// P: the report's planner section, C: its coverage section
function reachContext(P, C) {
  if (!P?.ok || !C?.ok) return null;
  const gr = P.grid, main = new Set(C.main);
  const nodes = Object.entries(P.nodes).filter(([pk]) => main.has(pk))
    .map(([pk, n]) => ({ pk, lat: n[0], lon: n[1], tx: n[2], rx: n[3], x: (n[1] - gr.lon0) * gr.kx, y: (n[0] - gr.lat0) * gr.ky }));
  const learned = C.learned && C.learned.applied ? C.learned : null;
  const field = C.field ? { step: C.field.step_km, cells: new Map(C.field.cells.map(([i, j, v]) => [`${i},${j}`, v])) } : null;
  return { M: learned ? { ...P.model, tau: learned.tau } : P.model, terrain: P.terrain, sigma: Math.max(0, C.sigma_db),
    devices: C.devices, nodes, gr, cuts: new Map(), learned, field,
    maxEff: (nodes.length ? Math.max(...nodes.map((n) => Math.max(n.tx, n.rx))) : 0) + (learned ? Math.max(0, learned.max_up) : 0),
    clutter: clutterGrid(C.clutter) };
}
function reachOffset(R, lat, lon, device) {
  const D = R.devices[device], ref = R.clutter ? R.clutter.ref[device] : undefined;
  return ref === undefined ? D.db : D.db + clutterShift(R.clutter, lat, lon, D.height_m, ref);
}
function reachProbability(R, lat, lon, device, quad = 5, keep = 0) {
  const dev = reachOffset(R, lat, lon, device), height = R.devices[device].height_m;
  const sigma = Math.hypot(R.sigma, R.devices[device].spread_db || 0);
  const nodesQ = sigma > 0 ? GH[quad] : GH[1];
  const x = (lon - R.gr.lon0) * R.gr.kx, y = (lat - R.gr.lat0) * R.gr.ky;
  const eff = dev + nodesQ[nodesQ.length - 1][0] * sigma + R.maxEff;
  if (!R.cuts.has(eff)) R.cuts.set(eff, rangeKm(R.M, eff, 0.002));
  const cut = R.cuts.get(eff);
  const top = nodesQ.map(() => new Float64Array(8));
  const best = [];
  for (const n of R.nodes) {
    const dx = n.x - x, dy = n.y - y, d = Math.hypot(dx, dy);
    if (d > cut) continue;
    const raw = R.terrain ? terrainLossRaw(R.terrain, [lat, lon], [n.lat, n.lon], d, height, 15) : null;
    const loss = (raw || 0) - (R.learned ? learnedResidual(R, [lat, lon], n, d, height, raw) : 0);
    const s = sectorOf(dx, dy);
    let avg = 0;
    nodesQ.forEach(([z, w], k) => {
      const e = dev + z * sigma;
      const p = Math.min(RM.link(R.M, d, e, n.rx, loss, true), RM.link(R.M, d, n.tx, e, loss, true));
      if (p > top[k][s]) top[k][s] = p;
      avg += w * p;
    });
    if (keep && avg >= 0.005) best.push({ p: avg, pk: n.pk, km: d, dir: COMPASS[s] });
  }
  let p = 0;
  nodesQ.forEach(([, w], k) => { let miss = 1; for (const q of top[k]) miss *= 1 - q; p += w * (1 - miss); });
  p = Math.min(1, Math.max(0, p));
  if (R.field && device === "street") {
    // wardrive.Field: nearest lattice cell's logit correction, where people measured
    const v = R.field.cells.get(`${Math.round(x / R.field.step)},${Math.round(y / R.field.step)}`);
    if (v) { const q = Math.min(1 - 1e-4, Math.max(1e-4, p)), z = Math.log(q / (1 - q)) + v; p = z > -40 ? 1 / (1 + Math.exp(-z)) : 0; }
  }
  best.sort((a, b) => b.p - a.p);
  return { p, best: best.slice(0, keep) };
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
  const offsetDb = Object.fromEntries(Object.keys(R.devices).map((k) => [k, reachOffset(R, lat, lon, k)]));
  return { p: byDevice[device], byDevice, advice, best, offsetDb, clutter: R.clutter ? clutterAt(R.clutter, lat, lon) : null,
    km: Math.hypot((lon - R.gr.lon0) * R.gr.kx, (lat - R.gr.lat0) * R.gr.ky) };
}
// ------------------------------------------------------- planner what-if
// The planner's evaluation of one site (planner.py), so clicking the map scores a repeater
// exactly as the published lists do: the site's own effect delta ~ N(offset, sigma^2) by 3-point
// Gauss-Hermite quadrature, one chance per 45° sector, the expected resilience over the same
// rank-1 lattice draws, and the residents gained against each cell's best link per sector.
function planLattice(n) {
  const gen = [];
  for (let s = 0; s < 8; s++) { let g = 1; for (let k = 0; k < s; k++) g = (g * 3) % n; gen.push(g || 1); }
  return Array.from({ length: n }, (_, m) => gen.map((g) => (((m * g) % n) + 0.5) / n));
}
function planContext(P, liveEdges) {
  if (!P?.ok) return null;
  const gr = P.grid, adj = new Map();
  const link = (u, v) => { if (!adj.has(u)) adj.set(u, new Set()); if (!adj.has(v)) adj.set(v, new Set()); adj.get(u).add(v); adj.get(v).add(u); };
  liveEdges.forEach(([u, v]) => link(u, v));
  (P.evidence_edges || []).forEach(([u, v]) => link(u, v));
  const region = new Set(P.region_alive);
  const xy = (lat, lon) => [(lon - gr.lon0) * gr.kx, (lat - gr.lat0) * gr.ky];
  const nodes = Object.entries(P.nodes).map(([pk, n]) => ({ pk, lat: n[0], lon: n[1], tx: n[2], rx: n[3], region: !!n[4], xy: xy(n[0], n[1]) }));
  const tops = P.coverage.tops || [];
  const cells = P.coverage.cells.map(([lat, lon, p, people], k) => ({ lat, lon, p, people: people || 0, xy: xy(lat, lon),
    top: (tops[k] || [0, 0, 0, 0, 0, 0, 0, 0]).map((q) => q / 10000) }));
  return { P, M: P.model, A: P.assumptions, gr, terrain: P.terrain, sigma: Math.max(0, P.sigma_db || 0), adj, region,
    base: resilience(adj, region), nodes, cells, xy, U: planLattice(Math.max(1, P.assumptions.draws || 31)), people: P.unit === "people" };
}
function planGain(C, links) {
  const L = links.filter((v) => C.base.g.has(v));
  if (L.length < 2) return [0, 0, 0];
  const g2 = new Map([...C.base.g].map(([k, vs]) => [k, new Set(vs)]));
  g2.set("__new__", new Set(L));
  L.forEach((v) => g2.get(v).add("__new__"));
  const r = resilience(g2, C.region), b = C.base;
  const count = (A, B) => { let k = 0; for (const v of A) if (!B.has(v)) k++; return k; };
  return [count(b.exposed, r.exposed), count(r.main, b.main), count(r.two, b.two)];
}
function planSite(C, lat, lon, off) {
  const { A, M } = C, W = C.P.weights || { exposed: 3, main: 4, second: 1 };
  const quad = C.sigma > 0 ? GH[3] : GH[1], K = quad.length;
  const deltas = quad.map(([z]) => off + z * C.sigma), wq = quad.map(([, w]) => w);
  const [x, y] = C.xy(lat, lon), site = [lat, lon], step = C.gr.step_km;
  const m0 = (d) => RM.mean(M, d) - M.c;
  const pz = (po, z) => po * t4(z / M.tau);
  const cellP = (tab) => 1 - tab.reduce((a, q) => a * (1 - q), 1);
  const rows = [];
  for (const n of C.nodes) {
    const dx = n.xy[0] - x, dy = n.xy[1] - y, d = Math.hypot(dx, dy);
    if (d > A.max_link_km) continue;
    const po = RM.open(M, d, true);
    let z = m0(d) + Math.min(n.tx, n.rx);
    if (pz(po, z + deltas[K - 1]) < 0.01) continue;      // planner.LINK_FLOOR
    if (C.terrain) z -= terrainLoss(C.terrain, site, [n.lat, n.lon], d);
    rows.push({ pk: n.pk, s: sectorOf(dx, dy), po, z, d, ps: deltas.map((dk) => pz(po, z + dk)) });
  }
  const inMain = rows.filter((r) => C.base.mainAll.has(r.pk));
  const pconn = deltas.map((_, k) => {
    const best = new Float64Array(8);
    inMain.forEach((r) => { if (r.ps[k] > best[r.s]) best[r.s] = r.ps[k]; });
    return cellP(best);
  });
  const pConn = pconn.reduce((a, p, k) => a + wq[k] * p, 0);
  // residents and km² gained
  let covW = 0, covA = 0, people50 = 0;
  const area = step * step, comp = A.companion_offset_db, floor = A.coverage_floor;
  for (const c of C.cells) {
    const d = Math.max(Math.hypot(x - c.xy[0], y - c.xy[1]), step / 3);
    const po = RM.open(M, d), z = m0(d) + comp;
    let qs = deltas.map((dk) => pz(po, z + dk));
    const s = sectorOf(x - c.xy[0], y - c.xy[1]), tab = c.top;
    if (qs[K - 1] < floor || qs[K - 1] <= tab[s]) continue;
    if (C.terrain) {
      const lo = terrainLoss(C.terrain, [c.lat, c.lon], site, d, 1.5, 15);
      if (lo) qs = deltas.map((dk) => pz(po, z - lo + dk));
    }
    let rest = 1;
    tab.forEach((q, t) => { if (t !== s) rest *= 1 - q; });
    let acc = 0;
    qs.forEach((q, k) => {
      if (q < floor || q <= tab[s]) return;
      const gk = rest * (q - tab[s]) * wq[k] * pconn[k];
      covW += gk * (C.people ? c.people : area);
      covA += gk * area;
      acc += gk;
    });
    if (C.people && c.p < 0.5 && c.p + acc >= 0.5) people50 += c.people;
  }
  // expected resilience over the lattice draws
  const parts = [0, 0, 0], umin = 0.5 / C.U.length;
  const ub = rows.filter((r) => r.ps[K - 1] >= umin).map((r) => r.pk);
  const ubg = ub.length >= 2 ? planGain(C, ub) : [0, 0, 0];
  if (W.exposed * ubg[0] + W.main * ubg[1] + W.second * ubg[2] > 0) {
    const memo = new Map();
    for (let k = 0; k < K; k++) {
      const cand = rows.filter((r) => r.ps[k] >= umin);
      if (cand.length < 2) continue;
      for (const u of C.U) {
        const L = cand.filter((r) => u[r.s] < r.ps[k]).map((r) => r.pk).sort();
        const key = L.join(",");
        if (!memo.has(key)) memo.set(key, planGain(C, L));
        memo.get(key).forEach((v, t) => { parts[t] += (wq[k] * v) / C.U.length; });
      }
    }
  }
  // the site quality that joins with 50 % and 90 % probability
  let off50 = null, off90 = null;
  for (let o = -10; o <= 20 && off90 === null; o++) {
    let p = 0;
    quad.forEach(([zq, w]) => {
      const best = new Float64Array(8);
      inMain.forEach((r) => { const q = pz(r.po, r.z + o + zq * C.sigma); if (q > best[r.s]) best[r.s] = q; });
      p += w * cellP(best);
    });
    if (off50 === null && p >= 0.5) off50 = o;
    if (p >= 0.9) off90 = o;
  }
  const pbar = rows.map((r) => [r.pk, r.ps.reduce((a, p, k) => a + wq[k] * p, 0), r.d]).sort((a, b) => b[1] - a[1]);
  return { lat, lon, near: null, p_connected: pConn, coverage_people: C.people ? covW : null, coverage_km2: covA,
    people_50: C.people ? people50 : null, exposed_fixed: parts[0], joined_main: parts[1], second_neighbour: parts[2],
    resilience: W.exposed * parts[0] + W.main * parts[1] + W.second * parts[2],
    links: pbar.filter((t) => t[1] >= 0.05).slice(0, 10), n_links: pbar.filter((t) => t[1] >= A.p_link).length,
    expected_links: pbar.reduce((a, t) => a + t[1], 0), offset_p50_db: off50, offset_p90_db: off90 };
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

export { t4, logistic, Phi, RM, elevation, terrainLossRaw, terrainLoss, components, cutVertices, minKey, resilience, GH, COMPASS, sectorOf, rangeKm, clutterGrid, clutterAt, clutterShift, gbdtPredict, learnedSector, learnedPath, STREET_GATE_M, learnedResidual, reachContext, reachOffset, reachProbability, reachAt, planLattice, planContext, planGain, planSite, haversineKm, linkP, prefixKernel, prefixKappa, prefixRisks, prefixTier, prefixCell, prefixSuggest };
