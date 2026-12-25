"""Where a repeater is, from who hears whom: a position distribution read off the flood trees, the
observers and the wardriving discoveries.

localization.py needs five fixed stations around a repeater, and few have them. A flood path names
every relay, so each hop between two prefixes that name a single repeater is a link between two
repeaters, and the declared position of one says something about the other. This module uses
those links, the direct receptions of the observers and the street cells of the wardriving, all as
*anchors* of known position. Hops are identified by their prefix alone (2 to 4 bytes, one repeater
in the directory): never by the resolver, whose choice rests on the declared positions.

For a target T and an anchor X that were both active in the window (S: log10 of their packets):

    logit P(link T-X) = a + s log10 d + g S + u_T + u_X + k_X(z)     every pair, linked or silent
    log10 count       = b + t log10 d + q S + v_T + v_X + noise      linked pairs

u and v are how well a node is placed (height, antenna, power): its transmit level is unknown and
looks like distance, so u_T and v_T are integrated out. A silence counts as much as a link: a repeater
is seldom next to twenty relays that never carried its packets. k_X(z) is the terrain, learned
instead of computed: what the *other* repeaters around z show beyond the distance law about their own
links to X (kriging of the residuals, one Newton step). A weak prior follows the density of repeaters.

Nothing about T leaks in: the parameters used for T are fitted without the links of its fold, and its
declared position is read only once the estimate is done, to compare them.

Links towards one valley or one town fail together, so the likelihood is far too sure of itself:
``temper`` flattens it, by a factor set on repeaters whose position was hidden
(scripts/bench_placement.py). The zones hold 50 % and 80 % of what is left, wherever it lies: two
separate places stay two places (``modes``).

The pure Python path is the reference; NumPy computes the same sums for whole blocks of places.
"""
from __future__ import annotations

import hashlib
import importlib
import math
import os
from collections import Counter, defaultdict

from .parallel import ordered_map

KX, KY = 111.32, 110.574        # km per degree
MIN_KM = 0.3                    # nearer than this, distance says nothing more
CUT_KM = 60.0                   # a silence farther apart than this is no news
MAX_KM = 150.0                  # a longer link does not teach the distance law
MIN_PACKETS = 3                 # an anchor is active from this many packets
FLOOR, CAP = 2e-4, 0.03         # a link at any distance (a wrong position, a shared prefix); a silence at none
SIGMA_U = 1.4
COUNT_VAR_V = 0.08
KRIGE_KM, KRIGE_PRIOR, KRIGE_MAX = 5.0, 0.2, 4.0
DENSITY_KM, DENSITY_FLOOR, DENSITY_W = 3.0, 0.002, 0.6
CELL_KM, CELL_W = 0.5, 0.3      # street cells: many, and close together
LEVELS = (-1.9, -0.95, 0.0, 0.95, 1.9)
LEVEL_W = tuple(math.exp(-x * x / 2) / sum(math.exp(-y * y / 2) for y in LEVELS) for x in LEVELS)
FOLDS = 4
HALF_KM, STEPS = 45.0, (3.0, 1.0, 1.0 / 3.0)
TILE_KM = 36.0
KEEP, FINE_CELLS = 0.98, 100
GAIN_MIN, SHIFT_MIN = 8.0, 2.0  # to overrule a declared position: held-out gain, and shift in 80 % radii
PURE_MAX = 200                  # shortcut: anchors a run without NumPy accepts, minutes of work beyond; raise it by hand


def temper(links: int) -> float:
    return 0.76 / (1.0 + (links / 25.0) ** 1.5)


class Evidence:
    """Links and activity of the packets given to :meth:`add`, by unique prefix, positions unseen."""

    def __init__(self, unique: dict[str, str]):
        self.unique = unique
        self.relayed = Counter()        # (a, b) sorted: packets one took from the other
        self.heard = Counter()          # (a, b) sorted: packets of one that the other, an observer, logged
        self.active = Counter()         # packets a node relayed
        self.logged = Counter()         # packets of a known sender an observer logged

    def add(self, copies, origin: str | None = None):
        """One flood packet: ``copies`` (observer, path text) and the signer of an advert."""
        name = self.unique.get
        nodes, pairs, heard = set(), set(), set()
        paths = defaultdict(set)
        for observer, path in copies:
            paths[path].add(observer)
        for path, observers in paths.items():
            last = origin
            for hop in path.split(",") if path else ():
                pk = name(hop)
                if pk:
                    nodes.add(pk)
                    if last and last != pk:
                        pairs.add((last, pk) if last < pk else (pk, last))
                last = pk
            if last:
                heard.update((last, o) for o in observers if o != last)
        self.active.update(nodes)
        self.relayed.update(pairs)
        for tx, rx in heard:
            self.heard[(tx, rx) if tx < rx else (rx, tx)] += 1
            self.logged[rx] += 1

    def sources(self, located, cells=()) -> dict[str, Counter]:
        """{pk: {source: anchors in ``located`` linked to it}}; an observer that also relays counts in both."""
        out = defaultdict(Counter)
        for name, pairs in (("links", self.relayed), ("observers", self.heard)):
            for a, b in pairs:
                out[a][name] += b in located
                out[b][name] += a in located
        for c in cells:
            for pk in c[3]:
                out[pk]["wardrive"] += 1
        return {pk: +c for pk, c in out.items() if +c}


def fold_of(pk: str) -> int:
    return hashlib.blake2s(pk.encode(), digest_size=2).digest()[1] % FOLDS


def _logistic(z):
    return 1.0 / (1.0 + math.exp(-z)) if z > -40 else 0.0


def _solve(H, g):
    """Gauss-Jordan on a small symmetric system."""
    n = len(g)
    M = [list(map(float, row)) + [float(b)] for row, b in zip(H, g)]
    for i in range(n):
        M[i][i] += 1e-9
        for j in range(n):
            if j != i:
                k = M[j][i] / M[i][i]
                M[j] = [a - k * b for a, b in zip(M[j], M[i])]
    return [M[i][n] / M[i][i] for i in range(n)]


class Model:
    """The anchors, their pairs and the parameters fitted per fold.

    ``positions``: {pk: (lat, lon)} of the anchors. ``cells``: [(lat, lon, pings, {pk})], the
    street cells and who answered there; ``pings`` 0 when only receptions were logged, so that a
    silence there means nothing."""

    def __init__(self, evidence: Evidence, positions: dict, cells=(), np=None):
        self.np, self.evidence = np, evidence
        act = evidence.active
        self.ids = sorted(pk for pk in positions if act[pk] >= MIN_PACKETS or evidence.logged[pk] >= MIN_PACKETS)
        self.index = {pk: i for i, pk in enumerate(self.ids)}
        self.relays = len(self.ids)
        self.cells = list(cells)
        at = [positions[pk] for pk in self.ids] + [c[:2] for c in self.cells]
        self.n = len(at)
        self.lat, self.lon = [float(p[0]) for p in at], [float(p[1]) for p in at]
        self.cos = [math.cos(math.radians(v)) for v in self.lat]
        self.size = [math.log10(1 + act[pk]) for pk in self.ids] + [math.log10(1 + c[2]) for c in self.cells]
        self.fold = [fold_of(pk) for pk in self.ids] + [-1] * len(self.cells)
        self.links = [dict() for _ in range(self.n)]
        counts = evidence.relayed + evidence.heard
        for (a, b), k in counts.items():
            i, j = self.index.get(a), self.index.get(b)
            if i is not None and j is not None:
                self.links[i][j] = self.links[j][i] = math.log10(k)
        for c, (_, _, _, answered) in enumerate(self.cells, self.relays):
            for pk in answered:
                if (i := self.index.get(pk)) is not None:
                    self.links[i][c] = self.links[c][i] = 0.0
        self.silent_ok = [True] * self.relays + [c[2] > 0 for c in self.cells]
        self.fits = {}
        if np:
            self.a_lat, self.a_lon, self.a_cos = (np.array(v, float) for v in (self.lat, self.lon, self.cos))
            self.a_size, self.a_ok = np.array(self.size, float), np.array(self.silent_ok, bool)
        self._pairs()

    def __getstate__(self):                 # a module does not pickle: its name travels to the processes
        return {**self.__dict__, "np": self.np and self.np.__name__}

    def __setstate__(self, state):
        self.__dict__.update(state, np=state["np"] and importlib.import_module(state["np"]))

    def _pairs(self):
        """Every pair of anchors that teaches something: linked, or silent within CUT_KM."""
        rows, np = [], self.np
        for i in range(self.relays):
            linked = self.links[i]
            if np:
                j = np.arange(i + 1, self.n)
                near = j[self._dist_np(np.array([self.lat[i]]), np.array([self.lon[i]]), j)[0] < CUT_KM].tolist()
            else:
                near = [j for j in range(i + 1, self.n) if self.dist(self.lat[i], self.lon[i], self.cos[i], j) < CUT_KM]
            for j in sorted({*near, *(j for j in linked if j > i)}):
                y = j in linked
                if not y and not self.silent_ok[j]:
                    continue
                d = self.dist(self.lat[i], self.lon[i], self.cos[i], j)
                if d <= MAX_KM:
                    rows.append((i, j, y, math.log10(max(d, MIN_KM)), self.size[i] + self.size[j], j >= self.relays, linked.get(j, 0.0)))
        self.pairs = rows
        if np:
            i, j, y, x, s, cell, count = zip(*rows) if rows else [()] * 7
            self.p = dict(i=np.array(i, int), j=np.array(j, int), y=np.array(y, float), x=np.array(x, float),
                          s=np.array(s, float), cell=np.array(cell, float), count=np.array(count, float))

    def dist(self, lat, lon, cos, j):
        dx = (lon - self.lon[j]) * KX * (cos + self.cos[j]) / 2
        dy = (lat - self.lat[j]) * KY
        return math.sqrt(dx * dx + dy * dy)

    def _dist_np(self, lat, lon, J):
        np = self.np
        dx = (lon[:, None] - self.a_lon[J]) * KX * (np.cos(np.radians(lat))[:, None] + self.a_cos[J]) / 2
        dy = (lat[:, None] - self.a_lat[J]) * KY
        return np.sqrt(dx * dx + dy * dy)

    # ------------------------------------------------------------------ parameters
    def fit(self, fold: int) -> dict | None:
        """The parameters used for the targets of ``fold``, none of whose links count here."""
        if fold not in self.fits:
            linked = sum(y and not cell for i, j, y, _, _, cell, _ in self.pairs if self.fold[i] != fold != self.fold[j])
            self.fits[fold] = None if linked < 30 else (self._fit_np if self.np else self._fit)(fold)
        return self.fits[fold]

    def _fit(self, fold):
        n, F = self.n, self.fold
        # a pair teaches u_i only when j is not of the fold, and the law only when neither is
        rows = [(i, j, y, (1.0, x, s, float(cell)), CELL_W if cell else 1.0, F[j] != fold, F[i] != fold, k)
                for i, j, y, x, s, cell, k in self.pairs]
        th, u = [0.0, -4.0, 0.0, 0.0], [0.0] * n
        for _ in range(60):
            g, H = [0.0] * 4, [[0.0] * 4 for _ in range(4)]
            gu, hu = [0.0] * n, [0.0] * n
            for i, j, y, X, w, to_i, to_j, _k in rows:
                p = _logistic(sum(t * x for t, x in zip(th, X)) + u[i] + u[j])
                r, v = w * (y - p), w * (p * (1 - p) + 1e-9)
                if to_i:
                    gu[i] += r
                    hu[i] += v
                if to_j:
                    gu[j] += r
                    hu[j] += v
                if to_i and to_j:
                    for a in range(4):
                        g[a] += r * X[a]
                        for b in range(4):
                            H[a][b] += v * X[a] * X[b]
            done = self._newton(th, u, g, H, gu, hu)
            if done:
                break
        rows = [(i, j, X[:3], to_i, to_j, k) for i, j, y, X, w, to_i, to_j, k in rows if y and not X[3]]
        both = [r for r in rows if r[3] and r[4]]
        H = [[sum(r[2][a] * r[2][b] for r in both) for b in range(3)] for a in range(3)]
        v, tn, s2 = [0.0] * n, [0.0] * 3, 0.4
        for _ in range(40):
            g = [sum((r[5] - v[r[0]] - v[r[1]]) * r[2][a] for r in both) for a in range(3)]
            tn = _solve(H, g)
            gv, hv = [0.0] * n, [0.0] * n
            for i, j, X, to_i, to_j, k in rows:
                r = k - v[i] - v[j] - sum(t * x for t, x in zip(tn, X))
                if to_i:
                    gv[i] += r
                    hv[i] += 1
                if to_j:
                    gv[j] += r
                    hv[j] += 1
            v = [a + 0.7 * (b - a * s2 / COUNT_VAR_V) / (c + s2 / COUNT_VAR_V) for a, b, c in zip(v, gv, hv)]
        s2 = sum((k - v[i] - v[j] - sum(t * x for t, x in zip(tn, X))) ** 2 for i, j, X, _, _, k in both) / len(both)
        near = [dict() for _ in range(n)]
        for i, j, y, x, s, cell, _ in self.pairs:
            p = FLOOR + (1 - FLOOR - CAP) * _logistic(th[0] + th[1] * x + th[2] * s + th[3] * cell + u[i] + u[j])
            w = CELL_W if cell else 1.0
            near[i][j] = near[j][i] = (w * (y - p), w * p * (1 - p))
        return {"th": th, "u": u, "tn": tn, "v": v, "s2": max(s2, 0.05), "near": near}

    @staticmethod
    def _newton(th, u, g, H, gu, hu) -> bool:
        """One damped step, in place; the cell level leans on 0. True once nothing moves."""
        H[3][3] += 0.1
        g[3] -= 0.1 * th[3]
        step = _solve(H, g)
        for a, s in enumerate(step):
            th[a] += 0.8 * max(-1.0, min(1.0, s))
        worst = 0.0
        for i, (a, b) in enumerate(zip(gu, hu)):
            s = max(-1.0, min(1.0, (a - u[i] / SIGMA_U ** 2) / (b + 1 / SIGMA_U ** 2)))
            u[i] += 0.6 * s
            worst = max(worst, abs(s))
        return worst < 0.01 and max(map(abs, step)) < 0.002

    def _fit_np(self, fold):
        np, n, P = self.np, self.n, self.p
        F = np.array(self.fold)
        i, j, y, count = P["i"], P["j"], P["y"], P["count"]
        X = np.stack([np.ones_like(y), P["x"], P["s"], P["cell"]])
        w = np.where(P["cell"] > 0, CELL_W, 1.0)
        to_i, to_j = (F[j] != fold).astype(float), (F[i] != fold).astype(float)
        both = to_i * to_j
        th, u = [0.0, -4.0, 0.0, 0.0], [0.0] * n
        for _ in range(60):
            a = np.array(u)
            p = 1 / (1 + np.exp(-(np.array(th) @ X + a[i] + a[j])))
            r, v = w * (y - p), w * (p * (1 - p) + 1e-9)
            gu = np.bincount(i, r * to_i, n) + np.bincount(j, r * to_j, n)
            hu = np.bincount(i, v * to_i, n) + np.bincount(j, v * to_j, n)
            if self._newton(th, u, (X @ (r * both)).tolist(), ((X * (v * both)) @ X.T).tolist(), gu.tolist(), hu.tolist()):
                break
        m = (y > 0) & (P["cell"] == 0)
        Z, li, lj, ti, tj, lb, k = X[:3, m], i[m], j[m], to_i[m], to_j[m], both[m], count[m]
        H = ((Z * lb) @ Z.T).tolist()
        v, s2 = np.zeros(n), 0.4
        hv = np.bincount(li, ti, n) + np.bincount(lj, tj, n)
        for _ in range(40):
            tn = np.array(_solve(H, (Z @ (lb * (k - v[li] - v[lj]))).tolist()))
            r = k - v[li] - v[lj] - tn @ Z
            gv = np.bincount(li, r * ti, n) + np.bincount(lj, r * tj, n)
            v = v + 0.7 * (gv - v * s2 / COUNT_VAR_V) / (hv + s2 / COUNT_VAR_V)
        s2 = float((lb * (k - v[li] - v[lj] - tn @ Z) ** 2).sum() / lb.sum())
        a = np.array(u)
        p = FLOOR + (1 - FLOOR - CAP) / (1 + np.exp(-(np.array(th) @ X + a[i] + a[j])))
        R, V = np.zeros((n, n)), np.zeros((n, n))
        R[i, j] = R[j, i] = w * (y - p)
        V[i, j] = V[j, i] = w * p * (1 - p)
        return {"th": th, "u": a, "tn": tn.tolist(), "v": v, "s2": max(s2, 0.05), "R": R, "V": V}

    # ------------------------------------------------------------------ one target
    def density(self, i, J, points, M, prior=True, use=None):
        """Log posterior of target ``i`` (up to a constant) at each (lat, lon) of ``points``, from the
        anchors ``J``; ``use`` keeps the evidence of some of them only."""
        return (self._density_np if self.np else self._density)(i, J, points, M, prior, set(J) if use is None else use)

    def _density(self, i, J, points, M, prior, use):
        th, u, tn, v, s2, near = (M[k] for k in ("th", "u", "tn", "v", "s2", "near"))
        links, out = self.links[i], []
        anchors = [(j, j in links, self.size[i] + self.size[j], float(j >= self.relays)) for j in J if j in use]
        k = sum(y and not cell for _, y, _, cell in anchors)
        for lat, lon in points:
            cos = math.cos(math.radians(lat))
            ds = {j: self.dist(lat, lon, cos, j) for j in J}
            krige = [(near[j], math.exp(-d / KRIGE_KM)) for j, d in ds.items() if d <= 3 * KRIGE_KM]
            sums, sq, sm = [0.0] * len(LEVELS), 0.0, 0.0
            for j, y, s, cell in anchors:
                d = ds[j]
                if not y and d > CUT_KM:
                    continue
                x = math.log10(max(d, MIN_KM))
                a = b = 0.0
                for row, w in krige:
                    if (rv := row.get(j)) is not None:
                        a += w * rv[0]
                        b += w * rv[1]
                e = th[0] + th[1] * x + th[2] * s + th[3] * cell + u[j] + max(-KRIGE_MAX, min(KRIGE_MAX, a / (b + KRIGE_PRIOR)))
                w = CELL_W if cell else 1.0
                for q, level in enumerate(LEVELS):
                    p = FLOOR + (1 - FLOOR - CAP) * _logistic(e + SIGMA_U * level)
                    sums[q] += w * math.log(p if y else 1 - p)
                if y and not cell:
                    r = links[j] - tn[0] - tn[1] * x - tn[2] * s - v[j]
                    sq += r * r
                    sm += r
            top = max(sums)
            ll = top + math.log(sum(w * math.exp(a - top) for a, w in zip(sums, LEVEL_W)))
            ll -= 0.5 / s2 * (sq - COUNT_VAR_V * sm * sm / (s2 + k * COUNT_VAR_V))
            if prior:
                near_n = sum(math.exp(-d * d / 2 / DENSITY_KM ** 2) for j, d in ds.items() if j < self.relays) / DENSITY_KM ** 2
                ll += DENSITY_W * math.log(near_n + DENSITY_FLOOR)
            out.append(ll)
        return out

    def _density_np(self, i, J, points, M, prior, use):
        """Tile by tile: the anchors that matter around 36 km of places are far fewer than all."""
        np = self.np
        at, J = np.array(points, float), np.array(J, int)
        linked = np.array([j in self.links[i] for j in J.tolist()], bool)
        tiles, out = defaultdict(list), [0.0] * len(points)
        for q, (lat, lon) in enumerate(points):
            tiles[math.floor(lat * KY / TILE_KM), math.floor(lon * KX * 0.64 / TILE_KM)].append(q)
        for rows in tiles.values():
            d = self._dist_np(at[rows, 0], at[rows, 1], J)
            near = linked | (d.min(0) <= CUT_KM)
            for q, ll in zip(rows, self._tile_np(i, J[near], d[:, near], M, prior, use)):
                out[q] = ll
        return out

    def _tile_np(self, i, J, d, M, prior, use):
        np, links = self.np, self.links[i]
        kept = np.array([j in use for j in J.tolist()], bool)
        A, da = J[kept], d[:, kept]
        y = np.array([j in links for j in A.tolist()], bool)
        s, cell = self.a_size[i] + self.a_size[A], (A >= self.relays)
        th, tn, s2 = M["th"], M["tn"], M["s2"]
        x = np.log10(np.maximum(da, MIN_KM))
        close = (d <= 3 * KRIGE_KM)
        rows = close.any(0)
        K = np.where(close[:, rows], np.exp(-d[:, rows] / KRIGE_KM), 0.0)
        near = np.ix_(J[rows], A)
        # einsum and not @: the threads of the BLAS would fight the processes of locate_all (ten times slower)
        shift = np.einsum("ij,jk->ik", K, M["R"][near]) / (np.einsum("ij,jk->ik", K, M["V"][near]) + KRIGE_PRIOR)
        e = th[0] + th[1] * x + th[2] * s + th[3] * cell + M["u"][A] + np.clip(shift, -KRIGE_MAX, KRIGE_MAX)
        odds = np.exp(-e)
        far = (da > CUT_KM) & ~y
        # logs are the cost here: multiply the probabilities of 64 anchors (FLOOR ** 64 is still a float), then take one
        groups = [(np.flatnonzero(m), w) for m, w in ((~cell, 1.0), (cell, CELL_W)) if m.any()]
        sums = []
        for level in LEVELS:
            p = FLOOR + (1 - FLOOR - CAP) / (1 + odds * math.exp(-SIGMA_U * level))
            p = np.where(y, p, 1 - p)
            p[far] = 1.0
            total = 0.0
            for cols, w in groups:
                q = p[:, cols]
                total = total + w * sum(np.log(q[:, c:c + 64].prod(1)) for c in range(0, len(cols), 64))
            sums.append(total)
        sums = np.array(sums)
        top = sums.max(0)
        ll = top + np.log((np.exp(sums - top) * np.array(LEVEL_W)[:, None]).sum(0))
        m = y & ~cell
        if m.any():
            count = np.array([links[j] for j in A[m].tolist()])
            r = count - tn[0] - tn[1] * x[:, m] - tn[2] * s[m] - M["v"][A[m]]
            ll = ll - 0.5 / s2 * ((r * r).sum(1) - COUNT_VAR_V * r.sum(1) ** 2 / (s2 + int(m.sum()) * COUNT_VAR_V))
        if prior:
            near_n = np.exp(-d[:, J < self.relays] ** 2 / 2 / DENSITY_KM ** 2).sum(1) / DENSITY_KM ** 2
            ll = ll + DENSITY_W * np.log(near_n + DENSITY_FLOOR)
        return ll.tolist()

    def _search(self, i, J, M, use=None):
        """(peak (lat, lon), [(log density, lat, lon)] of the last grid, its step)."""
        linked = sorted(self.links[i])
        lat0 = _median([self.lat[j] for j in linked])
        lon0 = _median([self.lon[j] for j in linked])
        kx = KX * math.cos(math.radians(lat0))
        lam = temper(len(linked))
        def grid(xy):
            points = [(lat0 + y / KY, lon0 + x / kx) for x, y in xy]
            return self.density(i, J, points, M, use=use)
        k = round(HALF_KM / STEPS[0])
        xy = [(a * STEPS[0], b * STEPS[0]) for a in range(-k, k + 1) for b in range(-k, k + 1) if a * a + b * b <= k * k]
        ll, step = grid(xy), STEPS[0]
        for finer in STEPS[1:]:
            top = max(ll)
            order = sorted(range(len(ll)), key=lambda q: -ll[q])
            w = [math.exp(lam * (ll[q] - top)) for q in order]
            total, acc, keep = sum(w), 0.0, 0
            while acc < KEEP * total and keep < len(w):
                acc += w[keep]
                keep += 1
            if keep > FINE_CELLS:
                break                       # a zone this wide gains nothing from finer squares
            xy = [(xy[q][0] + a * finer, xy[q][1] + b * finer) for q in order[:keep]
                  for a in (-1, 0, 1) for b in (-1, 0, 1)]
            ll, step = grid(xy), finer
        best = max(range(len(ll)), key=ll.__getitem__)
        peak = [(xy[best][0] + a * step / 9, xy[best][1] + b * step / 9) for a in range(-4, 5) for b in range(-4, 5)]
        lp = grid(peak)
        px, py = peak[max(range(len(lp)), key=lp.__getitem__)]
        return (lat0 + py / KY, lon0 + px / kx), list(zip(ll, xy)), step, (lat0, lon0, kx), lam

    def _anchors(self, i):
        linked = sorted(self.links[i])
        lat, lon = _median([self.lat[j] for j in linked]), _median([self.lon[j] for j in linked])
        cos = math.cos(math.radians(lat))
        return [j for j in range(self.n) if j != i and (j in self.links[i] or (
            self.silent_ok[j] and self.dist(lat, lon, cos, j) < CUT_KM + 30))]

    def locate(self, pk: str, declared=None) -> dict | None:
        """The position distribution of ``pk`` summed up, or None when no anchor is linked to it.
        ``declared`` is compared with it, never used to find it."""
        i = self.index.get(pk)
        M = None if i is None or not self.links[i] else self.fit(self.fold[i])
        if M is None:
            return None
        J = self._anchors(i)
        peak, cells, step, (lat0, lon0, kx), lam = self._search(i, J, M)
        cells.sort(key=lambda c: -c[0])
        top = cells[0][0]
        w = [math.exp(lam * (c[0] - top)) for c in cells]
        total = sum(w)
        w = [v / total for v in w]
        zone, acc, radius = [], 0.0, {}
        for v, (_, xy) in zip(w, cells):
            zone.append((xy, v))
            acc += v
            for share in (0.5, 0.8):
                if acc >= share and share not in radius:
                    radius[share] = math.sqrt(len(zone) * step * step / math.pi)
            if acc >= 0.8:
                break
        places = [{"lat": lat0 + y / KY, "lon": lon0 + x / kx, "share": round(s, 2)} for x, y, s in _pieces(zone, step)]
        out = {"lat": peak[0], "lon": peak[1], "radius50_km": round(radius[0.5], 2), "radius80_km": round(radius[0.8], 2),
               "anchors": len(self.links[i]), "modes": sum(p["share"] >= 0.1 for p in places) or 1, "places": places}
        if declared:
            ld = self.density(i, J, [declared], M)[0]
            out["declared_rank"] = round(sum(v for v, (l, _) in zip(w, cells) if l > ld), 3)
            out["shift_km"] = round(_km(peak, declared), 2)
        return out

    def held_out_gain(self, pk: str, declared) -> float:
        """How much better the estimate predicts anchors it did not see than the declared position
        does (tempered log likelihood, summed over three groups of anchors)."""
        i = self.index[pk]
        M, J, gain = self.fit(self.fold[i]), self._anchors(i), 0.0
        for group in range(3):
            train = {j for q, j in enumerate(J) if q % 3 != group}
            if not any(j in train for j in self.links[i]):
                continue
            peak = self._search(i, J, M, train)[0]
            every = self.density(i, J, [peak, declared], M, prior=False)
            seen = self.density(i, J, [peak, declared], M, prior=False, use=train)
            gain += (every[0] - seen[0]) - (every[1] - seen[1])
        return gain * temper(len(self.links[i]))


def _median(xs):
    xs = sorted(xs)
    k = len(xs) // 2
    return xs[k] if len(xs) % 2 else (xs[k - 1] + xs[k]) / 2


def _km(a, b):
    dx = (a[1] - b[1]) * KX * (math.cos(math.radians(a[0])) + math.cos(math.radians(b[0]))) / 2
    return math.hypot(dx, (a[0] - b[0]) * KY)


def _pieces(zone, step):
    """Separate parts of a zone, largest share first: (x, y, share), x and y at their densest square."""
    left = {(round(x / step), round(y / step)): (x, y, v) for (x, y), v in zone}
    out = []
    while left:
        key = next(iter(left))              # the zone comes densest first
        x, y, _ = left[key]
        stack, share = [key], 0.0
        while stack:
            a, b = stack.pop()
            if (a, b) not in left:
                continue
            share += left.pop((a, b))[2]
            stack += [(a + p, b + q) for p in (-1, 0, 1) for q in (-1, 0, 1)]
        out.append((x, y, share))
    return sorted(out, key=lambda p: -p[2])


def street_cells(samples, project, unique, reserved) -> list[tuple]:
    """[(lat, lon, pings, {pk})] per CELL_KM square: the discoveries sent there and the repeaters that
    answered (full key), plus the receptions whose prefix is unique. Places where ``reserved(lat, lon)``
    holds stay out: they judge the coverage map."""
    cells = {}
    for s in samples:
        kind = s["type"].lower()
        if kind not in ("disc", "rx") or reserved(s["lat"], s["lon"]):
            continue
        x, y = project.xy(s["lat"], s["lon"])
        c = cells.setdefault((math.floor(x / CELL_KM), math.floor(y / CELL_KM)), [0.0, 0.0, 0, 0, set()])
        c[0] += s["lat"]
        c[1] += s["lon"]
        c[2] += 1
        c[3] += kind == "disc"
        for h in s["hears"]:
            pk = h.get("pubkey") if kind == "disc" else unique.get(h.get("hop"))
            if h["kind"].lower() == kind and len(pk or "") == 64:
                c[4].add(pk)
    return [(a / n, b / n, pings, answered) for _, (a, b, n, pings, answered) in sorted(cells.items())]


def judge(model: Model, pk: str, found: dict, declared) -> dict:
    """The verdict on the declared position: ``accepted`` when it lies outside the 80 % zone, at least
    SHIFT_MIN radii away, and predicts anchors kept apart GAIN_MIN worse than the estimate does.
    On repeaters moved on purpose by 20 km that finds two out of three, and 0.7 % of the others."""
    if found["declared_rank"] > 0.8 and found["shift_km"] > SHIFT_MIN * found["radius80_km"]:
        gain = model.held_out_gain(pk, declared)
        return {"status": "accepted" if gain >= GAIN_MIN else "uncertain", "held_out_gain": round(gain, 1)}
    return {"status": "retain-reported" if found["declared_rank"] <= 0.8 else "uncertain"}


def _locate_one(state: tuple, pk: str) -> dict | None:
    model, targets = state
    found, declared = model.locate(pk, targets[pk]), targets[pk]
    return found and declared and {**found, **judge(model, pk, found, declared)} or found


def locate_all(model: Model, targets: dict, workers: int | None = None) -> dict[str, dict]:
    """{pk: Model.locate, with the verdict of ``judge``} for ``targets`` {pk: declared position or None}.

    Processes and not threads: the sums are short, so threads spent their time waiting for the
    interpreter lock (eight of them kept barely two cores busy)."""
    keys = sorted(targets)
    for fold in range(FOLDS):               # fitted once here, not once per process
        model.fit(fold)
    found = ordered_map(_locate_one, (model, targets), keys, workers=workers or min(8, os.cpu_count() or 1), chunksize=8)
    return {pk: f for pk, f in zip(keys, found) if f}
