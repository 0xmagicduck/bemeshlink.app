"""Node planner: where a new repeater or observer would help most, and which upgrade pays off.

Everything rests on the censored radio model (radio.py): for two points d km apart, with the
transmit / receive effects of the nodes involved, P(link) = (1 - pi(d)) T4((m(d) - c - L) / tau)
(radio.p_link) is the chance that a link never measured is open and clears the decode threshold
over the unknown Student-t shadowing of the path, L the terrain diffraction loss when an
elevation grid is loaded. A link works when it works both ways. Links between repeaters use the
blockage level the flood trees gave them (``relay``), links to a handheld or an observer the
level of the observers' links.

A new repeater is never "average" for sure: its site (height, clutter, antenna) shifts all of its
links by the same unknown delta ~ N(new_node_offset_db, sigma^2), sigma the radio model's spread
of transmit effects. As in coverage.py, links leaving a point in the same 45-degree sector cross
the same nearby obstacles and count as one chance (fully dependent), and sectors are independent
given delta. Every probability below is integrated over delta by 3-point Gauss-Hermite quadrature.

For every point of a grid over the region (plus a margin) the planner scores:

* joining: P(the repeater reaches the main mesh) = E_delta[1 - prod_sectors(1 - best p)] over
  the repeaters of the main mesh (the largest connected group of live repeaters). A site needs
  P >= ``p_join`` (more likely than not) to be proposed as a repeater: it no longer needs one
  link above 50 % on its own, which ruled out every site in a gap between repeaters;
* resilience, in expectation over its links: the links are drawn, sector by sector, from a fixed
  rank-1 lattice (``draws`` points) at each quadrature node, and every draw is scored on the
  relay graph: 3 x regional repeaters taken off a single point of failure + 4 x regional repeaters
  joined to the main mesh + 1 x regional repeaters given a second neighbour;
* coverage: residents (and km^2) of the region where a handheld at street level
  (``companion_offset_db`` below an average node) gains a link to the main mesh. A cell's chance
  today is 1 - prod_sectors(1 - best p) over the main mesh; the new repeater replaces the best
  link of its sector when it does better, and only when it joins the main mesh itself (an island
  serves no one). Handheld links under ``coverage_floor`` (5 %) are long shots of the heavy-tailed
  shadowing, not coverage, and are left out. Residents come from the Kontur population grid
  (population.py); without it the planner counts km^2;
* observation: repeaters seen by at most ``blind_observers`` observers that an observer placed
  there would hear (the liveness blind spots).

The relay graph is the live one plus "evidence" links: hops seen fewer times than the topology
needs (EDGE_MIN_W) but that the radio model finds plausible. A repeater that relays a few packets
a day otherwise looks like an island, and the plan wasted its first repeater on "joining" it.
A repeater is exposed when it is in the main mesh and a single failure would cut it off; a
repeater outside the main mesh is counted as such, not also as exposed.

A live repeater nobody has heard relay is not cut off: with no link at all in the graph but a
better than even chance, by the model, of reaching the main mesh today, it only relays where no
observer listens. ``unobserved`` lists these repeaters; joining them earns nothing, or the plan
spends its repeaters where the mesh is already densest.

A handheld reaches a repeater over hundreds of metres, not over a 5 km cell. With ``street`` (what
"Can I connect here?" knows of a handheld: device level and spread, clutter, wardriving field) the
grid is only a shortlist: each listed site is tried at 25 places a fifth of a cell apart, and its
residents are counted at the population points around, against today's links there
(_StreetResidents). ``residents_basis`` says which of the two gave the figures.

Sites are ranked per objective with a minimum spacing, and a greedy sequence picks the best
balanced site (resilience / best resilience + residents / best residents), adds it to the mesh,
and re-scores the rest. Each listed site also tells which site quality it needs to join with
50 % and 90 % probability. Each regional repeater is also scored for an upgrade of ``upgrade_db``
(antenna, cable, height).

Terrain enters only where an elevation grid is loaded (the Brussels instance): elsewhere the
predictions know distance and each existing node's measured quality, not what stands between two
points. Buildings are never modelled. A site the planner likes is a place to look for a high,
clear roof.
"""
from __future__ import annotations

from .parallel import ordered_map

MODEL_FIELDS = ("mu", "beta", "xbar", "c", "tau", "block_a0", "block_a1", "block_relay", "nu")

import math
from collections import defaultdict
from functools import lru_cache

from . import graph as G
from .belgium import province as belgian_province
from .clutter import MAX_GAIN_DB_SHIFT, Clutter
from .radio import Phi, mean_snr, p_link, p_open, range_km, t4_cdf
from .terrain import HANDHELD_HEIGHT_M, OBSERVER_HEIGHT_M, REPEATER_HEIGHT_M, Terrain

DEFAULTS = {
    "grid_km": 1.5,              # spacing of candidate sites and coverage cells
    "margin_km": 3.0,            # candidate sites up to this far outside the region
    "p_link": 0.5,               # a link this likely (both ways) is listed as a likely link
    "p_join": 0.5,               # P(joins the main mesh) needed to propose a repeater site
    "companion_offset_db": -20.0,  # handheld at street level vs an average (mostly rooftop) node:
                                   # ~20 dB of height gain from 1.5 m to a roof at 868 MHz, plus body and antenna
    "new_node_offset_db": 0.0,   # quality of a new node vs an average one (+ for a tall site)
    "upgrade_db": 6.0,           # gain of an upgraded repeater (antenna, cable, height)
    "picks": 3,                  # length of the greedy sequence
    "top": 8,                    # sites listed per objective
    "spacing_km": 3.0,           # minimum distance between listed sites
    "blind_observers": 2,        # a repeater seen by at most this many observers is a liveness blind spot
    "coverage_floor": 0.05,      # handheld links less likely than this are not counted as coverage
    "max_link_km": 60.0,         # longer repeater links are not considered (radio.MAX_PAIR_KM)
    "draws": 31,                 # lattice points per quadrature node for the expected resilience
}
W_EXPOSED, W_MAIN, W_DEG2 = 3.0, 4.0, 1.0
P_FLOOR = 0.002                  # below this a predicted link or coverage is ignored
LINK_FLOOR = 0.01                # a new repeater's links less likely than this, even at its best site, are left out
SECTORS = 8
# probabilists' Gauss-Hermite nodes and weights (as coverage.GH[3])
GH3 = ((-math.sqrt(3), 1 / 6), (0.0, 2 / 3), (math.sqrt(3), 1 / 6))
LATTICE_A = 3                    # primitive root of the default 31 draws: Korobov generator 3^s
GREEDY_POOL = 4                  # cells refined to choose each step of the greedy sequence
OFF_GRID = 10 ** 9               # grid index of the places tried inside a cell: no neighbour on the grid
OFFSETS_DB = tuple(range(-10, 21))  # site qualities searched for the 50 % / 90 % joining offsets


class Proj:
    """Local equirectangular projection (km), plenty for a region a few tens of km wide."""

    def __init__(self, lat0: float, lon0: float):
        self.lat0, self.lon0 = lat0, lon0
        self.kx = 111.32 * math.cos(math.radians(lat0))
        self.ky = 110.574

    def xy(self, lat, lon):
        return ((lon - self.lon0) * self.kx, (lat - self.lat0) * self.ky)

    def ll(self, x, y):
        return (self.lat0 + y / self.ky, self.lon0 + x / self.kx)


def _bearing(dx, dy):
    a = (math.degrees(math.atan2(dx, dy)) + 360) % 360
    return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][int((a + 22.5) // 45) % 8]


def sector_of(dx: float, dy: float) -> int:
    """Compass sector (0 = north, clockwise) of the direction (dx east, dy north)."""
    a = (math.degrees(math.atan2(dx, dy)) + 360) % 360
    return int((a + 180 / SECTORS) // (360 / SECTORS)) % SECTORS


def lattice(n: int) -> list[list[float]]:
    """n points of a rank-1 (Korobov) lattice in [0, 1)^8, one coordinate per sector: the same
    deterministic draws for every site, so rankings never depend on a random seed (the
    dashboard's what-if uses the same points)."""
    gen = [pow(LATTICE_A, s, n) or 1 for s in range(SECTORS)]
    return [[((m * g) % n + 0.5) / n for g in gen] for m in range(n)]


class Mesh:
    """The relay graph with what the planner scores on it: the main mesh (largest component), the
    regional repeaters in it that a single failure cuts off (exposed), and those with two or more
    neighbours. ``gain`` scores a new repeater linked to a set of nodes without recomputing."""

    def __init__(self, adj: dict[str, set], region: set[str]):
        g = {u: set(vs) for u, vs in adj.items()}
        for u, vs in list(g.items()):
            for v in vs:
                g.setdefault(v, set()).add(u)
        for r in region:
            g.setdefault(r, set())
        self.g, self.region = g, set(region)
        # the main mesh: the largest group, then the one with more regional repeaters, then the
        # smallest key (the dashboard's port breaks ties the same way)
        comps = sorted(G.components(g), key=lambda c: (-len(c), -len(c & self.region), min(c)))
        self.comps = comps
        self.comp_of = {v: i for i, c in enumerate(comps) for v in c}
        self.n_region = [len(c & self.region) for c in comps]
        self.main = comps[0] if comps else set()
        self.deg = {u: len(vs) for u, vs in g.items()}
        sub = {u: g[u] for u in self.main}
        aps, _ = G.articulation_points(sub) if sub else (set(), set())
        self.piece, self.psize, self.best, self.tied = {}, {}, {}, False
        expo = defaultdict(list)
        for a in sorted(aps):
            pieces = G.components({u: vs - {a} for u, vs in sub.items() if u != a})
            # the surviving piece: the largest, then the better linked, then the smallest key
            best = min(range(len(pieces)), key=lambda i: (-len(pieces[i]), -sum(self.deg[v] for v in pieces[i]), min(pieces[i])))
            self.piece[a] = {v: i for i, c in enumerate(pieces) for v in c}
            self.psize[a] = [len(c) for c in pieces]
            self.best[a] = best
            # equal pieces: the tie-break (links, key) can flip with any new link
            self.tied |= sum(1 for c in pieces if len(c) == len(pieces[best])) > 1
            for i, c in enumerate(pieces):
                if i != best:
                    for v in c & self.region:
                        expo[v].append((a, i))
        self.expo = dict(expo)
        self.exposed = set(expo)
        self.in_main = self.main & self.region
        self.two = {u for u in self.region if self.deg[u] >= 2}

    def counts(self) -> dict:
        return {"exposed": len(self.exposed), "in_main": len(self.in_main), "two_neighbours": len(self.two)}

    def gain(self, links, anchor: str | None = None) -> tuple[int, int, int]:
        """(fixed, joined, second neighbour) for a new vertex adjacent to ``links``, or, with
        ``anchor``, for new links between the existing vertex ``anchor`` and ``links``. Adding
        links never cuts anything: a regional repeater exposed through cut vertex a is no longer
        exposed when the new links reach both its piece of the main mesh without a and the
        largest one, for every such a (a link from a itself vanishes with a)."""
        L = {v for v in links if v in self.g and v != anchor}
        if len(L) < (1 if anchor else 2):
            return 0, 0, 0
        ends = L | {anchor} if anchor else L
        deg_add = sum(1 for v in L if v in self.region and self.deg[v] == 1)
        if anchor in self.region and self.deg[anchor] < 2 <= self.deg[anchor] + len(L - self.g[anchor]):
            deg_add += 1
        touched = {self.comp_of[v] for v in ends}
        if 0 not in touched:
            if sum(len(self.comps[i]) for i in touched) + (0 if anchor else 1) >= len(self.main):
                return self.recompute(L, anchor)   # the merged group could become the main mesh
            return 0, 0, deg_add
        if self.tied:
            return self.recompute(L, anchor)
        joined = sum(self.n_region[i] for i in touched if i)
        seen = {a: {pc.get(v) for v in ends} - {None} for a, pc in self.piece.items() if a != anchor}
        grow = sum(len(self.comps[i]) for i in touched if i) + (0 if anchor else 1)
        if grow >= len(self.main):
            return self.recompute(L, anchor)   # what joins could outweigh a piece of the main mesh
        # where the joining part hangs: on the anchor when it is in the main mesh, else on the
        # links into the main mesh
        hold = {anchor} if anchor and self.comp_of[anchor] == 0 else {v for v in L if self.comp_of[v] == 0}
        if grow and len(hold) == 1:
            # what joins hangs on one repeater h: without h it could be the largest piece
            h = next(iter(hold))
            if grow >= (self.psize[h][self.best[h]] if h in self.piece else len(self.main) - 1):
                return self.recompute(L, anchor)
        for a, ids in seen.items():
            # pieces merged away from the largest one could outgrow it: it is no longer "the" piece
            if self.best[a] not in ids and sum(self.psize[a][i] for i in ids) + grow >= self.psize[a][self.best[a]]:
                return self.recompute(L, anchor)
        fixed = sum(1 for lst in self.expo.values()
                    if all(a in seen and pid in seen[a] and self.best[a] in seen[a] for a, pid in lst))
        return fixed, joined, deg_add

    def recompute(self, links, anchor: str | None = None) -> tuple[int, int, int]:
        """``gain`` by rebuilding the graph (the reference the incremental version must match)."""
        m2 = self.with_edges(anchor or "__new__", links)
        return len(self.exposed - m2.exposed), len(m2.in_main - self.in_main), len(m2.two - self.two)

    def with_edges(self, u, vs) -> "Mesh":
        g2 = {k: set(x) for k, x in self.g.items()}
        g2.setdefault(u, set()).update(vs)
        for v in vs:
            g2.setdefault(v, set()).add(u)
        return Mesh(g2, self.region)


def _batch_loss(terrain, P):
    """f(a_list, b_list, d_list, ha, hb) -> [loss or 0.0] in one pass on the array backend, or
    None without one (or without terrain): the planner's ``loss`` for many pairs at once."""
    if terrain is None:
        return None
    from . import accel
    B = accel.backend()
    if B is None:
        return None
    from .fastgrid import Engine
    E = Engine(B, terrain)
    xp = B.xp

    def run(a_list, b_list, d_list, ha, hb):
        if not a_list:
            return []
        la = [P.ll(*a) for a in a_list]
        lb = [P.ll(*b) for b in b_list]
        with accel.gpu_lock(B):
            got = B.asnumpy(E.terrain_loss(xp.asarray([p[0] for p in la]), xp.asarray([p[1] for p in la]),
                                           xp.asarray([p[0] for p in lb]), xp.asarray([p[1] for p in lb]),
                                           xp.asarray(d_list, dtype=xp.float64), ha, hb, exact=True))
        return [0.0 if (v != v or v == 0.0) else float(v) for v in got.tolist()]
    return run


def resilience(adj: dict[str, set], region_alive: set[str]):
    """(exposed, in_main, with_2_neighbours) among live regional repeaters."""
    m = Mesh(adj, region_alive)
    return m.exposed, m.in_main, m.two


def main_mesh(adj: dict[str, set], region_alive: set[str]) -> set[str]:
    """The largest connected group of live repeaters (regional ones count even without a link)."""
    return set(Mesh(adj, region_alive).main)


def score_of(parts) -> float:
    return W_EXPOSED * parts[0] + W_MAIN * parts[1] + W_DEG2 * parts[2]


def header(model: dict, nodes: dict[str, dict], terrain: Terrain | None) -> dict:
    """What the coverage map reads of a plan, all known before anything is planned."""
    return {
        # whole metres: the grid's centimetres are noise next to the 30 m EU-DEM accuracy, and halve the report
        "terrain": {**terrain.data, "elevation_m": [round(z) for z in terrain.values], "mhz": terrain.mhz} if terrain else None,
        "model": {k: model.get(k) for k in MODEL_FIELDS},
        "nodes": {pk: [round(n["lat"], 5), round(n["lon"], 5), round(n["tx"], 2), round(n["rx"], 2), int(bool(n.get("region")))] for pk, n in nodes.items()},
    }


def plan(model: dict, nodes: dict[str, dict], adj: dict[str, set], region_alive: set[str],
         center: tuple[float, float], radius_km: float, cfg: dict | None = None,
         obs_count: dict[str, int] | None = None, observer_rx: float = 0.0, terrain: Terrain | None = None,
         population=None, evidence=None, workers: int | None = None, street: dict | None = None) -> dict:
    """``nodes``: live, located nodes {pk: {lat, lon, name, region, tx, rx}} (tx / rx: radio-model
    effects in dB). ``adj``: live relay graph. ``obs_count``: observers capturing each regional
    repeater. ``observer_rx``: receive effect of a typical observer. ``population``: a
    population.Population, or None. ``evidence``: extra (u, v) relay links seen too rarely for
    the topology but plausible. ``street``: {"device": [dB, height m, spread dB], "clutter",
    "clutter_ref", "field"} as coverage.Reach takes them (JSON data), or None."""
    if not model.get("ok"):
        return {"ok": False, "reason": "radio model unavailable"}
    o = {**DEFAULTS, **(cfg or {})}
    P = Proj(*center)
    step, pl, pj = float(o["grid_km"]), float(o["p_link"]), float(o["p_join"])
    comp, new = float(o["companion_offset_db"]), float(o["new_node_offset_db"])
    floor_c, max_km = float(o["coverage_floor"]), float(o["max_link_km"])
    M = radius_km + float(o["margin_km"])
    if not math.isfinite(step) or step <= 0 or not 0 < pl <= 1 or not 0 < pj <= 1 or not math.isfinite(M) or M < radius_km:
        raise ValueError("planner needs a positive grid distance, a nonnegative margin and p_link, p_join in (0, 1]")
    if (2 * int(M // step) + 1) ** 2 > 50000:
        raise ValueError("planner grid exceeds 50,000 cells; increase grid_km or reduce the radius")
    draws = max(1, int(o["draws"]))
    tau, c0 = model["tau"], model["c"]
    sigma = max(0.0, float(model.get("sigma_tx") or 0.0))
    quad = GH3 if sigma > 0 else ((0.0, 1.0),)
    deltas = [new + z * sigma for z, _ in quad]
    wq = [w for _, w in quad]
    K = len(quad)
    U = lattice(draws)
    u_min = 0.5 / draws

    def m0(d, loss=0.0):
        """Open-path SNR margin over the threshold of two average nodes, before any effect."""
        return mean_snr(model, d) - c0 - loss

    def pz(po, z):
        return po * t4_cdf(z / tau)

    # ------------------------------------------------------------------ the graph and the nodes
    g0 = {u: set(vs) for u, vs in adj.items()}
    ev = []
    for u, v in evidence or ():
        if u != v and v not in g0.get(u, ()):
            g0.setdefault(u, set()).add(v)
            g0.setdefault(v, set()).add(u)
            ev.append(sorted((u, v)))
    mesh0 = Mesh(g0, region_alive)
    keys = list(nodes)
    X = [P.xy(nodes[k]["lat"], nodes[k]["lon"])[0] for k in keys]
    Y = [P.xy(nodes[k]["lat"], nodes[k]["lon"])[1] for k in keys]
    TX = [float(nodes[k]["tx"]) for k in keys]
    RX = [float(nodes[k]["rx"]) for k in keys]
    xy = {k: (X[i], Y[i]) for i, k in enumerate(keys)}

    # ------------------------------------------------------------------ grid
    k_ = int(M // step)
    cells, cell_at = [], {}
    for i in range(-k_, k_ + 1):
        for j in range(-k_, k_ + 1):
            x, y = i * step, j * step
            r = math.hypot(x, y)
            if r <= M:
                cell_at[(i, j)] = len(cells)
                cells.append((i, j, x, y, r <= radius_km))
    region_cells = [ci for ci, c in enumerate(cells) if c[4]]
    area = step * step
    people = None
    if population is not None:
        per = population.per_cell(P, step, [cells[ci][:2] for ci in region_cells])
        if sum(per.values()) > 0:
            people = [0.0] * len(cells)
            for ci in region_cells:
                people[ci] = per[cells[ci][:2]]
    weight = people if people is not None else [area if c[4] else 0.0 for c in cells]
    unit = "people" if people is not None else "km2"

    @lru_cache(maxsize=400_000)
    def loss(a, b, d, ha=REPEATER_HEIGHT_M, hb=REPEATER_HEIGHT_M):
        return (terrain.loss(P.ll(*a), P.ll(*b), d, ha, hb) or 0.0) if terrain else 0.0

    # live repeaters without a link that the model already sees in the main mesh (module docstring)
    alone = [n for n, k in enumerate(keys) if k in region_alive and k not in mesh0.main and not mesh0.g[k]]
    unobserved = []
    for n in alone:
        miss = [0.0] * SECTORS
        for v, k in enumerate(keys):
            dx, dy = X[v] - X[n], Y[v] - Y[n]
            d = math.hypot(dx, dy)
            if k not in mesh0.main or d > max_km:
                continue
            po, z = p_open(model, d, relay=True), m0(d) + min(TX[n] + RX[v], TX[v] + RX[n])
            s = sector_of(dx, dy)
            if pz(po, z) > miss[s]:
                miss[s] = max(miss[s], pz(po, z - loss((X[n], Y[n]), (X[v], Y[v]), d)))
        if 1.0 - math.prod(1.0 - q for q in miss) >= 0.5:
            unobserved.append(keys[n])
    if unobserved:
        mesh0 = Mesh(g0, region_alive - set(unobserved))

    # with an array backend the bulk of the profiles (today's coverage, every site's links, every
    # site's handheld neighbours) is computed in batches, in FP64 so that every number, and so
    # every choice, is the one the Python path makes (fastgrid.Engine.terrain_loss, exact=True)
    batch = _batch_loss(terrain, P)

    # ------------------------------------------------------------------ coverage today
    # per region cell and sector: the best handheld link to a repeater of the main mesh
    max_eff = max([min(t, r) for t, r in zip(TX, RX)] + [0.0])
    cut_h = min(max_km, range_km(model, comp + max_eff, 0.0, P_FLOOR))
    top0 = [None] * len(cells)

    def add_cover(ci, kx, ky, eff, tab):
        _, _, x, y, _ = cells[ci]
        d0 = math.hypot(kx - x, ky - y)
        if d0 > cut_h:
            return
        d = max(d0, step / 3)
        p = pz(p_open(model, d), m0(d, loss((x, y), (kx, ky), d, HANDHELD_HEIGHT_M)) + comp + eff)
        s = sector_of(kx - x, ky - y)
        if p > tab[s]:
            tab[s] = p

    if batch is None:
        for ci in region_cells:
            tab = [0.0] * SECTORS
            for n, k in enumerate(keys):
                if k in mesh0.main:
                    add_cover(ci, X[n], Y[n], min(TX[n], RX[n]), tab)
            top0[ci] = tab
    else:
        mains = [n for n, k in enumerate(keys) if k in mesh0.main]
        pairs = []
        for ci in region_cells:
            _, _, x, y, _ = cells[ci]
            for n in mains:
                d0 = math.hypot(X[n] - x, Y[n] - y)
                if d0 <= cut_h:
                    pairs.append((ci, n, max(d0, step / 3)))
        los = batch([(cells[ci][2], cells[ci][3]) for ci, _, _ in pairs], [(X[n], Y[n]) for _, n, _ in pairs],
                    [d for _, _, d in pairs], HANDHELD_HEIGHT_M, REPEATER_HEIGHT_M)
        for ci in region_cells:
            top0[ci] = [0.0] * SECTORS
        for (ci, n, d), lo in zip(pairs, los):
            _, _, x, y, _ = cells[ci]
            p = pz(p_open(model, d), m0(d, lo) + comp + min(TX[n], RX[n]))
            s_ = sector_of(X[n] - x, Y[n] - y)
            if p > top0[ci][s_]:
                top0[ci][s_] = p

    def p_cell(tab):
        return 1.0 - math.prod(1.0 - q for q in tab)

    base = [p_cell(top0[ci]) if top0[ci] else 0.0 for ci in range(len(cells))]

    # ------------------------------------------------------------------ a new repeater's links
    # per site: (node index, sector, P(open), margin with the node's weaker effect), integrated
    # over the site's own delta later; computed once and reused by every round
    def link_row(x, y, n, with_loss=True):
        dx, dy = X[n] - x, Y[n] - y
        d = math.hypot(dx, dy)
        if d > max_km:
            return None
        po = p_open(model, d, relay=True)
        z = m0(d) + min(TX[n], RX[n])
        if pz(po, z + deltas[-1]) < LINK_FLOOR:      # even at the best site and with no obstruction
            return None
        if with_loss:
            z -= loss((x, y), (X[n], Y[n]), d)
        return (n, sector_of(dx, dy), po, z, d)

    if batch is None:
        site_links = [[r for n in range(len(keys)) if (r := link_row(c[2], c[3], n))] for c in cells]
    else:
        site_links = [[r for n in range(len(keys)) if (r := link_row(c[2], c[3], n, False))] for c in cells]
        flat = [(ci, k) for ci, rows_ in enumerate(site_links) for k in range(len(rows_))]
        los = batch([(cells[ci][2], cells[ci][3]) for ci, _ in flat],
                    [(X[site_links[ci][k][0]], Y[site_links[ci][k][0]]) for ci, k in flat],
                    [site_links[ci][k][4] for ci, k in flat], REPEATER_HEIGHT_M, REPEATER_HEIGHT_M)
        for (ci, k), lo in zip(flat, los):
            n, s_, po, z, d = site_links[ci][k]
            site_links[ci][k] = (n, s_, po, z - lo, d)

    # handheld coverage of a new repeater depends on the grid offset (terrain added per pair)
    def offset_table():
        tab = []
        reach = range_km(model, comp + deltas[-1], 0.0, floor_c)
        kk = int(reach // step) + 1
        for di in range(-kk, kk + 1):
            for dj in range(-kk, kk + 1):
                d = max(step * math.hypot(di, dj), step / 3)
                if d > reach + step:
                    continue
                po = p_open(model, d)
                z = m0(d) + comp
                qs = [pz(po, z + dk) for dk in deltas]
                if qs[-1] >= floor_c:
                    tab.append((di, dj, d, po, z, qs, sector_of(-di, -dj)))
        return tab

    otab = offset_table()
    n_grid = len(cells)
    # each site's handheld neighbours: the profile from neighbour cell cj to the site (one row a site)
    oloss = None
    if batch is not None and otab:
        flat = []
        for ci, (i, j, x, y, _) in enumerate(cells):
            for t, (di, dj, d, *_r) in enumerate(otab):
                cj = cell_at.get((i + di, j + dj))
                if cj is not None and cells[cj][4]:
                    flat.append((ci, t, cj, d))
        los = batch([(cells[cj][2], cells[cj][3]) for _, _, cj, _ in flat], [(cells[ci][2], cells[ci][3]) for ci, _, _, _ in flat],
                    [d for *_r, d in flat], HANDHELD_HEIGHT_M, REPEATER_HEIGHT_M)
        oloss = {}
        for (ci, t, _, _), lo in zip(flat, los):
            oloss[ci * len(otab) + t] = lo

    # ------------------------------------------------------------------ evaluation of one site
    evaluate = _SiteEvaluator(cells, keys, site_links, max_km, model, new, deltas, K,
                              wq, otab, cell_at, terrain, oloss, floor_c, weight, area,
                              u_min, U, draws, pl, P, c0, tau)

    def join_offsets(rows):
        """Smallest site quality (dB vs an average node) that joins with 50 % and 90 % probability."""
        found = {}
        for off in OFFSETS_DB:
            p = 0.0
            for zq, w in quad:
                best = [0.0] * SECTORS
                for _, s, po, z in rows:
                    q = pz(po, z + off + zq * sigma)
                    if q > best[s]:
                        best[s] = q
                p += w * p_cell(best)
            for t in (0.5, 0.9):
                if t not in found and p >= t:
                    found[t] = off
            if 0.9 in found:
                break
        return found.get(0.5), found.get(0.9)

    named = [(pk, n) for pk, n in nodes.items() if n.get("region")] or list(nodes.items())

    def where(x, y):
        best = min(named, key=lambda kv: math.hypot(x - xy[kv[0]][0], y - xy[kv[0]][1]), default=None)
        if not best:
            return None
        dx, dy = x - xy[best[0]][0], y - xy[best[0]][1]
        return {"pk": best[0], "name": best[1].get("name"), "km": round(math.hypot(dx, dy), 1), "dir": _bearing(dx, dy)}

    def entry(c, score, mesh, extra, tops, p_now):
        d = evaluate(c["ci"], mesh, extra, tops, detail=True)
        lat, lon = P.ll(c["x"], c["y"])
        fixed, joined, deg_add = c["parts"]
        o50, o90 = join_offsets(d["rows"])
        people_50 = None
        if people is not None:
            people_50 = c["people_50"] if "people_50" in c else \
                sum(people[cj] for cj, gn in d["cell_gain"].items() if p_now[cj] < 0.5 <= p_now[cj] + gn)
        return {"lat": round(lat, 5), "lon": round(lon, 5), "score": None if score is None else round(score, 3),
                "resilience": round(c["res"], 1), "exposed_fixed": round(fixed, 1), "joined_main": round(joined, 1),
                "second_neighbour": round(deg_add, 1),
                "coverage_km2": round(c["cov_a"], 1), "coverage_people": None if people is None else round(c["cov"]),
                "people_50": None if people_50 is None else round(people_50), "p_connected": round(c["p_conn"], 3),
                "n_links": c["n_likely"], "expected_links": round(c["exp_links"], 1),
                "links": [[pk, round(p, 2), round(dd, 1)] for pk, p, dd in c["links"][:10]],
                "offset_p50_db": o50, "offset_p90_db": o90, "near": where(c["x"], c["y"])}

    def ranked(cands, key, top_n):
        out, kept = [], []
        for c in sorted(cands, key=lambda c: (key(c), -c["ci"]), reverse=True):
            if key(c) <= 0:
                break
            if any(math.hypot(c["x"] - kx, c["y"] - ky) < float(o["spacing_km"]) for kx, ky in kept):
                continue
            kept.append((c["x"], c["y"]))
            out.append(c)
            if len(out) >= top_n:
                break
        return out

    cands = list(ordered_map(_evaluate_site, (evaluate, mesh0, [], top0), range(n_grid), workers=workers))
    joins = lambda c: c["p_conn"] >= pj
    rmax = max((c["res"] for c in cands if joins(c)), default=0.0) or 1.0
    cmax = max((c["cov"] for c in cands if joins(c)), default=0.0) or 1.0
    cmax_grid = cmax         # a cell's residents and those of a refined site (refine) are not the same count
    bal = lambda c: (c["res"] / rmax + c["cov"] / (cmax if "cell" in c else cmax_grid)) if joins(c) else 0.0
    top_n = int(o["top"])
    residents = _StreetResidents(street, population, model, nodes, keys, mesh0.main, center, radius_km, sigma, deltas, wq,
                                 floor_c, terrain, batch) if street is not None and people is not None else None

    def refine(chosen, mesh, extra, tops):
        """The ``chosen`` cells' evaluations at the places a fifth of a cell apart inside each
        (the cell's centre first) and in its province, residents counted at the population points.
        km² stay the cell's."""
        if residents is None:
            return {c["ci"]: [c] for c in chosen}
        out, new_ci = {}, []
        for c in chosen:
            own = out[c["ci"]] = [c["ci"]]
            home = belgian_province(*P.ll(c["x"], c["y"]))
            for a in range(-2, 3):
                for b in range(-2, 3):
                    if a or b:
                        x, y = c["x"] + a * step / 5, c["y"] + b * step / 5
                        if home and belgian_province(*P.ll(x, y)) != home:
                            continue
                        own.append(len(cells))
                        new_ci.append(len(cells))
                        cells.append((OFF_GRID, OFF_GRID, x, y, False))
                        site_links.append([r for n in range(len(keys)) if (r := link_row(x, y, n, batch is None))])
        if batch is not None:
            flat = [(ci, k) for ci in new_ci for k in range(len(site_links[ci]))]
            los = batch([(cells[ci][2], cells[ci][3]) for ci, _ in flat],
                        [(X[site_links[ci][k][0]], Y[site_links[ci][k][0]]) for ci, k in flat],
                        [site_links[ci][k][4] for ci, k in flat], REPEATER_HEIGHT_M, REPEATER_HEIGHT_M)
            for (ci, k), lo in zip(flat, los):
                n, s_, po, z, d = site_links[ci][k]
                site_links[ci][k] = (n, s_, po, z - lo, d)
        got = dict(zip(new_ci, ordered_map(_evaluate_site, (evaluate, mesh, extra, tops), new_ci, workers=workers)))
        by_cell = {c["ci"]: c for c in chosen}
        out = {ci: [{**got.get(k, by_cell[ci]), "cov_a": by_cell[ci]["cov_a"], "cell": ci} for k in own] for ci, own in out.items()}
        flat = [c for own in out.values() for c in own]
        for c, (gained, over) in zip(flat, residents.gains(flat)):
            c["cov"], c["people_50"] = gained, over
        return out

    by_province = {}
    for c in cands:
        if joins(c) and cells[c["ci"]][4] and (area_ := belgian_province(*P.ll(c["x"], c["y"]))):
            if area_ not in by_province or bal(c) > bal(by_province[area_]):
                by_province[area_] = c
    # twice the sites to list: counting residents where they live reorders the grid's shortlist
    more = top_n if residents is None else 2 * top_n
    lists = {"balanced": (ranked(cands, bal, more), bal),
             "resilience": (ranked(cands, lambda c: (c["res"] + 1e-9 * c["cov"]) * joins(c), top_n), None),
             "coverage": (ranked(cands, lambda c: c["cov"], more), lambda c: c["cov"])}
    greedy_pool = ranked(cands, bal, GREEDY_POOL)
    shortlist = {c["ci"]: c for cs in (*(v[0] for v in lists.values()), by_province.values(), greedy_pool) for c in cs}
    fine = refine([shortlist[ci] for ci in sorted(shortlist)], mesh0, [], top0)
    if residents is not None:
        cmax = max((c["cov"] for own in fine.values() for c in own if joins(c)), default=0.0) or 1.0
    best_in = lambda c, key: max(fine[c["ci"]], key=lambda f: (key(f), -f["ci"]))
    sites = {}
    for name, (cs, key) in lists.items():
        if key is None:           # resilience does not depend on the street: the cell's own centre
            sites[name] = [entry(f, f["res"], mesh0, [], top0, base) for f in (fine[c["ci"]][0] for c in cs)]
        else:
            sites[name] = [entry(f, key(f), mesh0, [], top0, base) for f in ranked([best_in(c, key) for c in cs], key, top_n)]
    provinces = [{"area": a, **entry(f, bal(f), mesh0, [], top0, base)}
                 for a, f in sorted(((a, best_in(c, bal)) for a, c in by_province.items()), key=lambda t: (-bal(t[1]), t[0]))]

    # ------------------------------------------------------------------ greedy sequence
    greedy = []
    mesh, extra, picked, cur = mesh0, [], [], cands
    tops = [list(t) if t else t for t in top0]
    p_now = list(base)
    spacing, gained = float(o["spacing_km"]), 0.0
    for step_k in range(int(o["picks"])):
        if step_k:
            indices = [ci for ci, c in enumerate(cells[:n_grid])
                       if not any(math.hypot(c[2] - px, c[3] - py) < spacing for px, py in picked)]
            cur = list(ordered_map(_evaluate_site, (evaluate, mesh, extra, tops), indices, workers=workers))
        if residents is not None:
            pool = greedy_pool if not step_k else ranked(cur, bal, GREEDY_POOL)
            cur = [c for own in (fine if not step_k else refine(pool, mesh, extra, tops)).values() for c in own
                   if not any(math.hypot(c["x"] - px, c["y"] - py) < spacing for px, py in picked)]
        best = max(cur, key=lambda c: (bal(c), -c["ci"]), default=None)
        if best is None or bal(best) <= 0:
            break
        e = entry(best, bal(best), mesh, extra, tops, p_now)
        nid = f"__plan{step_k + 1}__"
        likely = [pk for pk, p, _ in best["links"] if p >= pl]
        if not any(pk in mesh.main for pk in likely):     # joins through long shots: its likeliest main link
            likely += [pk for pk, _, _ in best["links"] if pk in mesh.main][:1]
        mesh = mesh.with_edges(nid, likely)
        extra.append((nid, best["x"], best["y"]))
        picked.append((best["x"], best["y"]))
        # the repeater placed: each cell's best link of its sector, integrated over the site
        gained += best["cov"]
        if residents is not None:
            residents.place(best)
        i, j = cells[best.get("cell", best["ci"])][:2]
        for di, dj, d, po, z, qs, s in otab:
            cj = cell_at.get((i + di, j + dj))
            if cj is None or not cells[cj][4]:
                continue
            lo = loss((cells[cj][2], cells[cj][3]), (best["x"], best["y"]), d, HANDHELD_HEIGHT_M) if terrain else 0.0
            q = sum(wq[k] * best["pconn_k"][k] * pz(po, z - lo + deltas[k]) for k in range(K))
            if q >= floor_c and q > tops[cj][s]:
                tops[cj][s] = q
                p_now[cj] = p_cell(tops[cj])
        e["after"] = {**mesh.counts(), "expected_coverage_km2": round(sum(p_now[ci] for ci in region_cells) * area, 1),
                      "expected_people": None if people is None else round(sum(p_now[ci] * people[ci] for ci in region_cells)),
                      # ``counts`` keep the links above p_link; the gains above are expectations over all links
                      "link_p": pl, "people_gained": None if people is None else round(gained)}
        greedy.append(e)

    # ------------------------------------------------------------------ upgrades
    up = float(o["upgrade_db"])
    upgrades = []
    idx = {k: n for n, k in enumerate(keys)}
    for pk in sorted(mesh0.region):
        n = idx.get(pk)
        if n is None:
            continue
        x0, y0 = X[n], Y[n]
        e2, b2 = TX[n] + up, RX[n] + up
        cand = []
        for v in range(len(keys)):
            if v == n or keys[v] in mesh0.g.get(pk, ()):
                continue
            dx, dy = X[v] - x0, Y[v] - y0
            d = math.hypot(dx, dy)
            if d > max_km:
                continue
            p = pz(p_open(model, d, relay=True), m0(d, loss((x0, y0), (X[v], Y[v]), d)) + min(e2 + RX[v], TX[v] + b2))
            if p >= u_min:
                cand.append((keys[v], sector_of(dx, dy), p, d))
        parts, in_main, memo = [0.0, 0.0, 0.0], 0.0, {}
        for u in U:
            L = frozenset(v for v, s, p, _ in cand if u[s] < p)
            g = memo.get(L)
            if g is None:
                g = memo[L] = (*mesh0.gain(L, anchor=pk), pk in mesh0.main or any(v in mesh0.main for v in L))
            for t in range(3):
                parts[t] += g[t] / draws
            in_main += g[3] / draws
        rg = score_of(parts)
        cw = ca = 0.0
        eff = min(e2, b2)
        if in_main > 0:
            for ci in region_cells:
                _, _, x, y, _ = cells[ci]
                d0 = math.hypot(x0 - x, y0 - y)
                if d0 > cut_h:
                    continue
                d = max(d0, step / 3)
                q = pz(p_open(model, d), m0(d, loss((x, y), (x0, y0), d, HANDHELD_HEIGHT_M)) + comp + eff)
                s = sector_of(x0 - x, y0 - y)
                tab = top0[ci]
                if q < floor_c or q <= tab[s]:
                    continue
                gk = in_main * math.prod(1.0 - t for t2, t in enumerate(tab) if t2 != s) * (q - tab[s])
                cw += gk * weight[ci]
                ca += gk * area
        cand.sort(key=lambda t: -t[2])
        upgrades.append({"pk": pk, "name": nodes[pk].get("name"), "tx": round(TX[n], 1), "score": round(rg / rmax + cw / cmax_grid, 3),
                         "resilience": round(rg, 1), "exposed_fixed": round(parts[0], 1), "joined_main": round(parts[1], 1),
                         "second_neighbour": round(parts[2], 1), "coverage_km2": round(ca, 1),
                         "coverage_people": None if people is None else round(cw),
                         "new_links": [[v, round(p, 2), round(d, 1)] for v, _, p, d in cand if p >= 0.05][:8]})
    upgrades.sort(key=lambda u: (-u["score"], u["pk"]))

    # ------------------------------------------------------------------ observer sites
    blind_max = int(o["blind_observers"])
    blind = {pk: c for pk, c in (obs_count or {}).items() if c <= blind_max and pk in nodes and pk in region_alive}
    obs_sites = []
    if blind:
        cut_o = {pk: range_km(model, nodes[pk]["tx"], observer_rx, pl) for pk in blind}
        blind_nodes = [(pk, xy[pk], cut_o[pk], nodes[pk]["tx"]) for pk in blind]
        oc = []
        for start in range(0, n_grid, 128):      # not the places refine added
            candidates = []
            for ci, (_, _, x, y, _) in enumerate(cells[start:min(start + 128, n_grid)], start):
                for pk, point, cut, tx in blind_nodes:
                    d = math.hypot(x - point[0], y - point[1])
                    if d <= cut:
                        candidates.append((ci, pk, point, (x, y), d, tx))
            if batch:
                losses = batch([v[2] for v in candidates], [v[3] for v in candidates], [v[4] for v in candidates],
                               REPEATER_HEIGHT_M, OBSERVER_HEIGHT_M)
            else:
                losses = [loss(a, b, d, hb=OBSERVER_HEIGHT_M) for _, _, a, b, d, _ in candidates]
            hits = {}
            for (ci, pk, _, _, d, tx), terrain_loss in zip(candidates, losses):
                if not terrain or p_link(model, d, tx, observer_rx, terrain_loss_db=terrain_loss) >= pl:
                    hits.setdefault(ci, []).append(pk)
            for ci, found in hits.items():
                _, _, x, y, _ = cells[ci]
                oc.append({"ci": ci, "x": x, "y": y, "hits": sorted(found),
                           "w": sum(blind_max + 1 - blind[pk] for pk in found)})
        for c in ranked(oc, lambda c: c["w"] + 1e-3 * len(c["hits"]), 5):
            lat, lon = P.ll(c["x"], c["y"])
            obs_sites.append({"lat": round(lat, 5), "lon": round(lon, 5), "repeaters": c["hits"],
                              "unobserved": sum(1 for pk in c["hits"] if blind[pk] == 0), "near": where(c["x"], c["y"])})

    share = lambda t: sum(1 for ci in region_cells if base[ci] >= t) / len(region_cells) if region_cells else None
    coverage = {
        "cells": [[round(P.ll(cells[ci][2], cells[ci][3])[0], 5), round(P.ll(cells[ci][2], cells[ci][3])[1], 5), round(base[ci], 3),
                   round(people[ci]) if people is not None else None] for ci in region_cells],
        # each cell's best handheld link per sector (in 1/10000), for the dashboard's what-if
        "tops": [[round(10000 * q) for q in top0[ci]] for ci in region_cells],
        "share_50": share(0.5), "share_90": share(0.9),
        "expected_km2": round(sum(base[ci] for ci in region_cells) * area, 1), "area_km2": round(len(region_cells) * area, 1),
    }
    if people is not None:
        tot = sum(people[ci] for ci in region_cells)
        coverage.update(people_total=round(tot), people_expected=round(sum(base[ci] * people[ci] for ci in region_cells)),
                        people_share_50=round(sum(people[ci] for ci in region_cells if base[ci] >= 0.5) / tot, 3) if tot else None)
    return {
        "ok": True, "assumptions": o, "version": 3,
        **header(model, nodes, terrain), "sigma_db": sigma, "unit": unit, "weights": {"exposed": W_EXPOSED, "main": W_MAIN, "second": W_DEG2},
        "population": population.meta() if people is not None else None,
        "blind": {pk: c for pk, c in blind.items()},
        "grid": {"step_km": step, "lat0": P.lat0, "lon0": P.lon0, "kx": P.kx, "ky": P.ky},
        "coverage": coverage,
        "base": {**mesh0.counts(), "region_alive": len(region_alive), "evidence_links": len(ev),
                 "unobserved": len(unobserved)},
        "unobserved": sorted(unobserved), "provinces": provinces,
        "residents_basis": None if people is None else "cells" if residents is None else "points",
        "evidence_edges": sorted(ev),
        "sites": sites, "greedy": greedy, "upgrades": upgrades[:15], "observer_sites": obs_sites,
        "region_alive": sorted(region_alive),
        "main": sorted(mesh0.main),
        "normalizers": {"resilience": rmax, "coverage": cmax},
    }


class _StreetResidents:
    """Residents a new repeater connects, counted where they live: P(reach) of "Can I connect
    here?" (coverage.Reach: clutter, the device's spread, the wardriving field) at each population
    point, with and without the repeater. As on the grid, the repeater replaces the best link of
    its sector when it does better, at the site's own quality and only if it joins the main mesh."""

    def __init__(self, street, population, model, nodes, keys, main, center, radius_km, sigma, deltas, wq, floor, terrain, batch):
        from .coverage import GH, Reach
        dev = tuple(street["device"])
        clutter = Clutter(street["clutter"]) if street.get("clutter") else None
        self.reach = Reach(model, {k: (nodes[k]["lat"], nodes[k]["lon"], nodes[k]["tx"], nodes[k]["rx"]) for k in keys}, main, center,
                           sigma_db=sigma, terrain=terrain, table={"street": dev}, clutter=clutter,
                           clutter_ref=street.get("clutter_ref"), field=street.get("field"))
        self.height, self.spread = dev[1], math.hypot(sigma, dev[2])
        self.quad = GH[3] if self.spread > 0 else GH[1]
        self.deltas, self.wq, self.floor, self.batch = deltas, wq, floor, batch
        self.points = defaultdict(list)           # 1 km squares -> [(point index, x, y, residents)]
        for k, (lat, lon, n) in enumerate(population.points):
            x, y = self.reach.P.xy(lat, lon)
            if math.hypot(x, y) <= radius_km:
                self.points[math.floor(x), math.floor(y)].append((k, x, y, n))
        self.offset, self.cuts = {}, {}           # point index -> the handheld's dB there; dB -> km
        self.tops = {}                            # point index -> today's best link per quadrature node and sector

    def near(self, x0, y0):
        """The points whose link to a repeater at (x0, y0) reaches ``floor`` over open ground, on
        average over the device's and the site's quality: below, a long shot and not coverage."""
        base = self.reach.table["street"][0]
        r = math.ceil(self.cut(base + (MAX_GAIN_DB_SHIFT if self.reach.clutter else 0.0)))
        for i in range(math.floor(x0) - r, math.floor(x0) + r + 1):
            for j in range(math.floor(y0) - r, math.floor(y0) + r + 1):
                for k, x, y, n in self.points.get((i, j), ()):
                    if k not in self.offset:
                        self.offset[k] = self.reach.offset(*self.reach.P.ll(x, y), "street")
                    if math.hypot(x - x0, y - y0) <= self.cut(self.offset[k]):
                        yield k, x, y, n

    def cut(self, dev):
        """km at which that average falls to ``floor`` for a device ``dev`` dB from an average node."""
        dev = round(dev, 1)
        if dev not in self.cuts:
            m, lo, hi = self.reach.model, math.log10(0.05), 2.0
            for _ in range(20):
                mid = (lo + hi) / 2
                p = sum(w * v * p_link(m, 10 ** mid, dev + z * self.spread + dk, normal=True)
                        for z, w in self.quad for dk, v in zip(self.deltas, self.wq))
                lo, hi = (mid, hi) if p >= self.floor else (lo, mid)
            self.cuts[dev] = 10 ** lo
        return self.cuts[dev]

    def prepare(self, ks):
        """Today's best links at the points not met yet."""
        todo = {k: self.reach.P.ll(x, y) for k, x, y, _ in ks if k not in self.tops}
        if not todo:
            return
        lat, lon = zip(*todo.values())
        q = len(self.quad)
        if self.batch is not None:
            from . import accel
            from .fastgrid import ArrayReach
            B = accel.backend()
            with accel.gpu_lock(B):
                tops = ArrayReach(B, self.reach).probability(lat, lon, "street", q, tops=True, exact=True).tolist()
        else:
            tops = [self.reach.tops(a, b, "street", q)[0] for a, b in zip(lat, lon)]
        self.tops.update(zip(todo, tops))

    def links(self, sites):
        """For each site, its [(point index, residents, sector, P(open), margin after terrain)]."""
        out, flat = [], []
        for c in sites:
            pts = [(k, x, y, n, max(0.05, math.hypot(c["x"] - x, c["y"] - y))) for k, x, y, n in self.near(c["x"], c["y"])]
            flat += [((x, y), (c["x"], c["y"]), d) for _, x, y, _, d in pts]
            out.append(pts)
        self.prepare([p[:4] for pts in out for p in pts])
        P, T, m = self.reach.P, self.reach.terrain, self.reach.model
        if self.batch is not None:
            los = self.batch([f[0] for f in flat], [f[1] for f in flat], [f[2] for f in flat], self.height, REPEATER_HEIGHT_M)
        else:
            los = [(T.loss(P.ll(*a), P.ll(*b), d, self.height, REPEATER_HEIGHT_M) or 0.0) if T else 0.0 for a, b, d in flat]
        it = iter(los)
        return [[(k, n, sector_of(c["x"] - x, c["y"] - y), p_open(m, d), mean_snr(m, d) - m["c"] - next(it) + self.offset[k])
                 for k, x, y, n, d in pts] for c, pts in zip(sites, out)]

    def _p(self, tops):
        return sum(w * (1.0 - math.prod(1.0 - q for q in tab)) for tab, (_, w) in zip(tops, self.quad))

    def gains(self, sites):
        """[(residents gained in expectation, residents brought above 50 %)] of each evaluated site."""
        field, tau, out = self.reach.field, self.reach.model["tau"], []
        for c, rows in zip(sites, self.links(sites)):
            total = over = 0.0
            for k, n, s, po, z in rows:
                tops, acc = self.tops[k], 0.0
                for (zq, wd), tab in zip(self.quad, tops):
                    rest = None
                    for dk, ws, pc in zip(self.deltas, self.wq, c["pconn_k"]):
                        q = po * Phi((z + zq * self.spread + dk) / tau)
                        if q <= tab[s]:
                            continue
                        if rest is None:
                            rest = math.prod(1.0 - t for i, t in enumerate(tab) if i != s)
                        acc += wd * ws * pc * rest * (q - tab[s])
                if acc <= 0:
                    continue
                before = self._p(tops)
                after = min(1.0, before + acc)
                if field is not None:
                    lat, lon = self.reach.P.ll(*self._xy(k))
                    before, after = field.apply(before, lat, lon), field.apply(after, lat, lon)
                total += n * (after - before)
                over += n if before < 0.5 <= after else 0.0
            out.append((total, over))
        return out

    def _xy(self, k):
        if not hasattr(self, "_at"):
            self._at = {k: (x, y) for pts in self.points.values() for k, x, y, _ in pts}
        return self._at[k]

    def place(self, c):
        """The repeater placed at ``c``: each point's best links, integrated over the site."""
        tau = self.reach.model["tau"]
        for k, _, s, po, z in self.links([c])[0]:
            for (zq, _), tab in zip(self.quad, self.tops[k]):
                q = sum(ws * pc * po * Phi((z + zq * self.spread + dk) / tau) for dk, ws, pc in zip(self.deltas, self.wq, c["pconn_k"]))
                if q > tab[s]:
                    tab[s] = q


class _SiteEvaluator:
    """Picklable site inputs, shared once per worker for each greedy round."""

    def __init__(self, cells, keys, site_links, max_km, model, new, deltas, K,
                 wq, otab, cell_at, terrain, oloss, floor_c, weight, area,
                 u_min, U, draws, pl, P, c0, tau):
        self.terrain, self.P = terrain, P
        self._loss_cache = {}
        self.inputs = (cells, keys, site_links, max_km, model, new, deltas, K,
                       wq, otab, cell_at, terrain, oloss, floor_c, weight, area,
                       u_min, U, draws, pl, P, c0, tau)

    def __getstate__(self):
        return {**self.__dict__, "_loss_cache": {}}

    def loss(self, a, b, d, ha=REPEATER_HEIGHT_M, hb=REPEATER_HEIGHT_M):
        if self.terrain is None:
            return 0.0
        key = (a, b, d, ha, hb)
        if key not in self._loss_cache:
            if len(self._loss_cache) >= 400_000:
                self._loss_cache.clear()
            self._loss_cache[key] = self.terrain.loss(self.P.ll(*a), self.P.ll(*b), d, ha, hb) or 0.0
        return self._loss_cache[key]

    def __call__(self, ci, mesh, extra, tops, detail=False):
        (cells, keys, site_links, max_km, model, new, deltas, K,
         wq, otab, cell_at, terrain, oloss, floor_c, weight, area,
         u_min, U, draws, pl, P, c0, tau) = self.inputs
        loss = self.loss
        def m0(d, loss=0.0):
            return mean_snr(model, d) - c0 - loss
        def pz(po, z):
            return po * t4_cdf(z / tau)
        def p_cell(tab):
            return 1.0 - math.prod(1.0 - q for q in tab)
        i, j, x, y, _ = cells[ci]
        rows = [(keys[n], s, po, z, d) for n, s, po, z, d in site_links[ci]]
        for key, px, py in extra:
            d = math.hypot(px - x, py - y)
            if d <= max_km:
                rows.append((key, sector_of(px - x, py - y), p_open(model, d, relay=True), m0(d, loss((x, y), (px, py), d)) + new, d))
        main = mesh.main
        pk_ = [[pz(po, z + dk) for dk in deltas] for _, _, po, z, _ in rows]
        # joining the main mesh, per quadrature node
        pconn = []
        for k in range(K):
            best = [0.0] * SECTORS
            for (key, s, *_), ps in zip(rows, pk_):
                if key in main and ps[k] > best[s]:
                    best[s] = ps[k]
            pconn.append(p_cell(best))
        p_conn = sum(w * p for w, p in zip(wq, pconn))
        # coverage: residents and km^2 gained
        gain_w, gain_a = [0.0] * K, [0.0] * K
        cell_gain = {}
        if p_conn > 0:
            for t_, (di, dj, d, po, z, qs, s) in enumerate(otab):
                cj = cell_at.get((i + di, j + dj))
                if cj is None or not cells[cj][4]:
                    continue
                tab = tops[cj]
                if qs[-1] <= tab[s]:
                    continue
                if terrain:
                    lo = oloss[ci * len(otab) + t_] if oloss is not None else \
                        loss((cells[cj][2], cells[cj][3]), (x, y), d, HANDHELD_HEIGHT_M)
                    if lo:
                        qs = [pz(po, z - lo + dk) for dk in deltas]
                rest = math.prod(1.0 - q for t, q in enumerate(tab) if t != s)
                acc = 0.0
                for k in range(K):
                    q = qs[k]
                    if q < floor_c or q <= tab[s]:
                        continue
                    gk = rest * (q - tab[s])
                    gain_w[k] += gk * weight[cj]
                    gain_a[k] += gk * area
                    acc += wq[k] * pconn[k] * gk
                if detail and acc > 0:
                    cell_gain[cj] = acc
        cov_w = sum(wq[k] * pconn[k] * gain_w[k] for k in range(K))
        cov_a = sum(wq[k] * pconn[k] * gain_a[k] for k in range(K))
        # expected resilience over the lattice draws
        parts = [0.0, 0.0, 0.0]
        ub_links = [key for (key, *_), ps in zip(rows, pk_) if ps[-1] >= u_min]
        if len(ub_links) >= 2 and score_of(mesh.gain(ub_links)) > 0:   # the score only grows with links
            memo = {}
            for k in range(K):
                cand = [(key, s, ps[k]) for (key, s, *_), ps in zip(rows, pk_) if ps[k] >= u_min]
                if len(cand) < 2:
                    continue
                for u in U:
                    L = frozenset(key for key, s, p in cand if u[s] < p)
                    g = memo.get(L)
                    if g is None:
                        g = memo[L] = mesh.gain(L)
                    for t in range(3):
                        parts[t] += wq[k] * g[t] / draws
        pbar = [(key, sum(w * p for w, p in zip(wq, ps)), d) for (key, _, _, _, d), ps in zip(rows, pk_)]
        pbar.sort(key=lambda t: -t[1])
        out = {"ci": ci, "x": x, "y": y, "res": score_of(parts), "parts": parts, "cov": cov_w, "cov_a": cov_a,
               "p_conn": p_conn, "pconn_k": pconn, "links": [t for t in pbar if t[1] >= 0.05],
               "n_likely": sum(1 for t in pbar if t[1] >= pl), "exp_links": sum(t[1] for t in pbar)}
        if detail:
            out["cell_gain"] = cell_gain
            out["rows"] = [(key, s, po, z) for key, s, po, z, _ in rows if key in main]
        return out



def _evaluate_site(state, ci):
    evaluate, mesh, extra, tops = state
    return evaluate(ci, mesh, extra, tops)
