"""Probabilistic hop resolution on flood propagation trees.

A path hop is only a 1-3 byte prefix of the relaying node's public key, so
with ~2000 nodes a 1-byte hop has ~7 candidates. Matching on the prefix alone
(as the original dashboard did with ``pk[:2]``) merges unrelated repeaters.

All observations of one packet form a tree: every distinct path prefix is one
physical transmission, its parent is the transmission it repeated. Hidden
states are candidate nodes for each transmission (plus an "unknown node"
state), the emission is the hash prefix, and edges score how plausible a radio
link is between parent and child candidates given their distance (and, in a
second pass, how often that link was already seen unambiguously). The root is
anchored to the packet's origin when known (adverts / discovery responses carry
the full key) and each observation anchors the transmission it heard to the
observer's location. Sum-product belief propagation gives the exact posterior
of every hop in O(transmissions x candidates^2), so downstream statistics are
weighted by how sure we are instead of guessing.

Version 2 adds, on the same tree:
- max-product (Viterbi): the most probable joint assignment, the path shown to people;
- pair marginals P(x_parent = a, x_child = b), which weigh links and feed the link memory
  instead of the product of two marginals that ignores their correlation;
- a distance prior learned from unambiguous hops (LinkPrior), whose population mean replaces
  the flat factor that let nodes without a position "steal" hops;
- a hash-size-aware prior for nodes absent from the directory: a 1-byte hop with one
  candidate may well be an unknown node, a 2-byte hop with one candidate hardly ever is;
- role weights (room servers relay less than repeaters) and two anchors: the origin's full key
  scores its first hop with the link memory, and an observer that is itself a repeater and heard
  a transmission makes it a strong candidate for the next hop.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .geo import haversine_km

P_UNKNOWN = 0.03            # prior that a hop is a node absent from our directory
P_NOLOC = 1 / 40.0          # neutral link density (per km) when a location is missing
P_SAME = math.exp(-25.0)    # a node never repeats its own transmission
EDGE_GAMMA = 0.6            # weight of the learned-link prior (pass 2)
SURE_GAMMA = 0.4            # added for the sightings whose two ends had a single candidate: they prove the link
TINY = 1e-300
# distance bins (km) of the learned prior; a value per bin, interpolated in log distance
DIST_EDGES = (0.0, 0.5, 1.0, 2.0, 3.0, 5.0, 7.0, 10.0, 14.0, 20.0, 28.0, 40.0, 56.0, 80.0, 112.0, 160.0, 400.0)
DIST_MIDS = tuple(max(0.25, math.sqrt(a * b)) for a, b in zip(DIST_EDGES, DIST_EDGES[1:]))


def link_p(d_km: float) -> float:
    """Density of a link of length d: mostly local (mean 8 km) with a long tail
    for hill/tower sites, practically impossible beyond ~140 km."""
    p = 0.85 * math.exp(-d_km / 8.0) / 8.0
    if d_km <= 80.0:
        p += 0.15 / 80.0
    elif d_km <= 140.0:
        p += 0.01 / 80.0
    return max(p, 1e-9)


@dataclass
class NodeInfo:
    pubkey: str
    name: str | None
    adv_type: int | None
    lat: float | None
    lon: float | None

    @property
    def loc(self):
        return (self.lat, self.lon) if self.lat is not None and self.lon is not None else None


class LinkPrior:
    """How plausible a radio link is between two nodes ``d`` km apart: the factor of every
    parent -> child transition and of every receiver anchor. ``unknown()`` is used when either end
    has no position (or is a node absent from the directory)."""

    def __init__(self, values, kbar: float, source: str, fn=None):
        self.values = list(values)
        self.kbar = float(kbar)
        self.source = source
        self._fn = fn
        self._logs = [math.log10(m) for m in DIST_MIDS]

    @classmethod
    def legacy(cls) -> "LinkPrior":
        """The hand-set density of version 1, with its flat factor for missing positions."""
        return cls([link_p(m) for m in DIST_MIDS], P_NOLOC, "legacy", fn=link_p)

    def __call__(self, d: float) -> float:
        if self._fn is not None:
            return self._fn(d)
        x = math.log10(max(d, DIST_MIDS[0]))
        logs, v = self._logs, self.values
        if x >= logs[-1]:
            return v[-1]
        for i in range(len(logs) - 1):
            if x <= logs[i + 1]:
                t = (x - logs[i]) / (logs[i + 1] - logs[i])
                return v[i] + (v[i + 1] - v[i]) * t
        return v[-1]

    def unknown(self) -> float:
        return self.kbar

    def at0(self) -> float:
        return self(0.0)

    def to_json(self) -> dict:
        return {"edges_km": list(DIST_EDGES), "mids_km": [round(m, 2) for m in DIST_MIDS],
                "values": [round(v, 6) for v in self.values], "kbar": round(self.kbar, 6), "source": self.source}

    @classmethod
    def from_json(cls, d) -> "LinkPrior | None":
        try:
            if list(d["edges_km"]) != list(DIST_EDGES) or len(d["values"]) != len(DIST_MIDS):
                return None
            return cls([float(v) for v in d["values"]], float(d["kbar"]), d.get("source", "learned"))
        except (KeyError, TypeError, ValueError):
            return None

    @classmethod
    def learn(cls, linked, pairs, region_pairs, alpha: float = 20.0) -> "LinkPrior":
        """P(link | distance) per bin from ``linked[b]`` distinct pairs seen linked by unambiguous
        hops among ``pairs[b]`` pairs of active located nodes: (L + a r0) / (A + a), with r0 the
        legacy shape scaled to the observed overall rate, then made non-increasing (pool adjacent
        violators). ``kbar`` is its mean over ``region_pairs`` (pairs with a regional end): the
        expected factor for a node whose position is unknown."""
        k0 = link_p(0.0)
        shape = [link_p(m) / k0 for m in DIST_MIDS]
        scale = (sum(linked) + 1.0) / (sum(a * s for a, s in zip(pairs, shape)) + 1.0)
        r0 = [min(1.0, scale * s) for s in shape]
        raw = [(lk + alpha * r) / (a + alpha) for lk, r, a in zip(linked, r0, pairs)]
        values = pava_decreasing(raw, [a + alpha for a in pairs])
        tot = sum(region_pairs)
        kbar = sum(v * a for v, a in zip(values, region_pairs)) / tot if tot else values[len(values) // 2]
        return cls(values, kbar, "learned")

    def blend(self, prev: "LinkPrior | None", keep: float = 0.8) -> "LinkPrior":
        """Moving average with the previous run's prior, so one odd window does not swing it."""
        if prev is None or prev.source == "legacy":
            return self
        return LinkPrior([keep * a + (1 - keep) * b for a, b in zip(prev.values, self.values)],
                         keep * prev.kbar + (1 - keep) * self.kbar, "learned")


def pava_decreasing(values, weights):
    """Weighted least-squares fit that never increases (pool adjacent violators)."""
    blocks = []
    for v, w in zip(values, weights):
        blocks.append([v * w, w, 1])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] < blocks[-1][0] / blocks[-1][1]:
            s, w2, n = blocks.pop()
            blocks[-1][0] += s
            blocks[-1][1] += w2
            blocks[-1][2] += n
    out = []
    for s, w, n in blocks:
        out += [s / w] * n
    return out


@dataclass
class TreeResult:
    hops: list      # [(pk | None, marginal posterior, n_candidates)]: argmax of the marginal (v1 output)
    top: list       # [[(pk | None, p), ...]]: up to 3 best states per transmission
    map: list       # [pk | None]: most probable joint assignment (max-product)
    map_p: list     # [marginal posterior of the MAP state]
    pairs: list     # [(parent pk | None, pk | None, joint p) | None]: best (parent, child) pair


class Resolver:
    def __init__(self, nodes: dict[str, NodeInfo], prior: LinkPrior | None = None, p_unk: float = P_UNKNOWN,
                 role_w: dict | None = None, memory: dict | None = None, sure: dict | None = None):
        self.nodes = nodes
        self.prior = prior or LinkPrior.legacy()
        self.p_unk = p_unk
        self.role_w = role_w or {}
        self.idx: dict[int, dict[str, list[str]]] = {1: {}, 2: {}, 3: {}, 4: {}}
        self.W = 0.0
        for pk, n in nodes.items():
            if n.adv_type in (1, 4):      # companions and sensors do not relay
                continue
            self.W += self.role_w.get(n.adv_type, 1.0)
            for s in (1, 2, 3, 4):
                self.idx[s].setdefault(pk[:2 * s], []).append(pk)
        self.W = self.W or 1.0
        self.edges: dict[tuple[str, str], float] = {}
        self.sure: dict[tuple[str, str], float] = {}
        self._mcache: dict = {}
        self._acache: dict = {}
        self._pair: dict = {}
        if memory:
            self.set_edge_prior(memory, sure)

    def candidates(self, h: str) -> list[str]:
        return self.idx.get(len(h) // 2, {}).get(h.lower(), [])

    def set_edge_prior(self, edges: dict[tuple[str, str], float], sure: dict[tuple[str, str], float] | None = None):
        """Link memory: counts of confident links, symmetric, and the part of them read off hops
        with a single candidate. Factor (1 + min(c, 200))^0.6 (1 + min(sure, 200))^0.4: a link
        inferred between ambiguous hops may only repeat the bias of the distances."""
        self.edges = edges
        self.sure = sure or {}
        self._mcache = {}
        self._acache = {}
        self._pair = {}

    # ---------------------------------------------------------------- factors
    def _states(self, h: str, exclude: str | None):
        """Candidates for a hop and their prior. A known relay is drawn among all relays in
        proportion to its role weight, an unknown one has the hash by chance (1 / 256^bytes)."""
        c = [pk for pk in self.candidates(h) if pk != exclude]
        if not c:
            return [None], [1.0]
        known = (1.0 - self.p_unk) / self.W
        f = [known * self.role_w.get(self.nodes[pk].adv_type, 1.0) for pk in c]
        f.append(self.p_unk / 256.0 ** max(1, len(h) // 2))
        z = sum(f)
        return c + [None], [x / z for x in f]

    def _pp(self, u, v) -> float:
        if u is None or v is None:
            return self.prior.unknown()
        if u == v:
            return P_SAME
        key = (u, v) if u < v else (v, u)
        p = self._pair.get(key)
        if p is None:
            nu, nv = self.nodes.get(u), self.nodes.get(v)
            la, lb = (nu.loc if nu else None), (nv.loc if nv else None)
            p = self.prior(haversine_km(la[0], la[1], lb[0], lb[1])) if la and lb else self.prior.unknown()
            if self.edges:
                c = self.edges.get((u, v), 0.0) + self.edges.get((v, u), 0.0)
                if c > 0:
                    p *= (1.0 + min(c, 200.0)) ** EDGE_GAMMA
                    p *= (1.0 + min(self.sure.get((u, v), 0.0) + self.sure.get((v, u), 0.0), 200.0)) ** SURE_GAMMA
            self._pair[key] = p
        return p

    def _matrix(self, hp: str, sp: list, hc: str, sc: list, key):
        m = self._mcache.get(key)
        if m is None:
            m = [[self._pp(u, v) for v in sc] for u in sp]
            if len(self._mcache) > 300000:
                self._mcache.clear()
            self._mcache[key] = m
        return m

    def _anchor(self, h: str, states: list, anchor, ex) -> list[float]:
        """Factor of a receiver that heard this transmission directly: the link prior from its
        position, or the pair factor (with memory) when the receiver is a known node."""
        obs = anchor[2] if len(anchor) > 2 and anchor[2] in self.nodes else None
        key = (h, round(anchor[0], 3), round(anchor[1], 3), ex, obs)
        a = self._acache.get(key)
        if a is None:
            a = []
            for v in states:
                if obs is not None:
                    a.append(self._pp(v, obs))      # a receiver never hears itself: P_SAME
                    continue
                lv = self.nodes[v].loc if v else None
                a.append(self.prior(haversine_km(anchor[0], anchor[1], lv[0], lv[1])) if lv else self.prior.unknown())
            if len(self._acache) > 300000:
                self._acache.clear()
            self._acache[key] = a
        return a

    # ------------------------------------------------------------------ trees
    def solve(self, parents: list[int], hexes: list[str], anchors: dict[int, list] | None = None,
              root_loc=None, exclude: str | None = None, origin: str | None = None,
              heard: dict[int, set] | None = None) -> TreeResult:
        """``parents[i]`` is the index of node i's parent (-1 = child of the origin); nodes must be
        in topological order. ``anchors[i]`` lists (lat, lon[, observer id]) of receivers that
        heard transmission i directly. ``origin``: the full key of the packet's origin (scores
        its first hops with the pair factor). ``heard[i]``: relay-capable receivers of i; when one
        of them is a candidate for a child of i, the link is certain."""
        n = len(hexes)
        if n == 0:
            return TreeResult([], [], [], [], [])
        anchors = anchors or {}
        heard = heard or {}
        states, phi = [], []
        for i, h in enumerate(hexes):
            ex = exclude if exclude and exclude.startswith(h) else None
            st, em = self._states(h, ex)
            f = list(em)
            if len(st) > 1:
                for anchor in anchors.get(i, ()):
                    if anchor:
                        f = [x * y for x, y in zip(f, self._anchor(h, st, anchor, ex))]
                if parents[i] < 0:
                    if origin is not None:
                        f = [x * self._pp(origin, v) for x, v in zip(f, st)]
                    elif root_loc:
                        f = [x * y for x, y in zip(f, self._anchor(h, st, root_loc, ex))]
            z = sum(f) or TINY
            phi.append([x / z for x in f])
            states.append((st, ex))
        children: list[list[int]] = [[] for _ in range(n)]
        for i, p in enumerate(parents):
            if p >= 0:
                children[p].append(i)
        mats = {}

        def T(p, c):
            m = mats.get((p, c))
            if m is None:
                sp, exp_ = states[p]
                sc, exc = states[c]
                m = self._matrix(hexes[p], sp, hexes[c], sc, (hexes[p], exp_, hexes[c], exc))
                sure = [j for j, v in enumerate(sc) if v is not None and v in heard.get(p, ())]
                if sure:
                    k0 = self.prior.at0()
                    m = [[k0 if j in sure and u != sc[j] else x for j, x in enumerate(row)] for u, row in zip(sp, m)]
                mats[(p, c)] = m
            return m

        # sum-product, upward
        up = [None] * n
        msg_up = [None] * n
        for i in range(n - 1, -1, -1):
            u = list(phi[i])
            for c in children[i]:
                u = [a * b for a, b in zip(u, msg_up[c])]
            z = sum(u) or TINY
            u = [x / z for x in u]
            up[i] = u
            p = parents[i]
            if p >= 0:
                m = T(p, i)
                msg = [sum(row[k] * u[k] for k in range(len(u))) for row in m]
                z = sum(msg) or TINY
                msg_up[i] = [max(x / z, TINY) for x in msg]
        # sum-product, downward: marginals and pair marginals
        down = [None] * n
        hops, top, pairs, belief = [None] * n, [None] * n, [None] * n, [None] * n
        for i in range(n):
            p = parents[i]
            st = states[i][0]
            if p < 0:
                d = [1.0] * len(phi[i])
            else:
                pb = [down[p][k] * up[p][k] / msg_up[i][k] for k in range(len(up[p]))]
                m = T(p, i)
                d = [sum(pb[k] * m[k][j] for k in range(len(pb))) for j in range(len(phi[i]))]
                z = sum(d) or TINY
                d = [max(x / z, TINY) for x in d]
                # P(x_p = a, x_i = b) ~ pb[a] T[a][b] up_i[b]
                best, ba, bb, tot = -1.0, 0, 0, 0.0
                ui = up[i]
                for a in range(len(pb)):
                    row = m[a]
                    for b in range(len(ui)):
                        v = pb[a] * row[b] * ui[b]
                        tot += v
                        if v > best:
                            best, ba, bb = v, a, b
                pairs[i] = (states[p][0][ba], st[bb], best / tot if tot > 0 else 0.0)
            down[i] = d
            b = [x * y for x, y in zip(d, up[i])]
            z = sum(b) or TINY
            b = [x / z for x in b]
            belief[i] = b
            order = sorted(range(len(b)), key=b.__getitem__, reverse=True)
            j = order[0]
            ncand = len(st) - 1 if len(st) > 1 else (0 if st[0] is None else 1)
            hops[i] = (st[j], b[j] if st[j] is not None else 0.0, ncand)
            top[i] = [(st[k], b[k]) for k in order[:3]]
            if p < 0 and origin is not None:
                pairs[i] = (origin, st[j], b[j])
        # max-product (Viterbi), upward with back-pointers, then read off from the roots
        mu = [None] * n
        mmsg = [None] * n
        back = [None] * n
        for i in range(n - 1, -1, -1):
            u = list(phi[i])
            for c in children[i]:
                u = [a * b for a, b in zip(u, mmsg[c])]
            z = max(u) or TINY
            u = [x / z for x in u]
            mu[i] = u
            p = parents[i]
            if p >= 0:
                m = T(p, i)
                msg, bp = [], []
                for row in m:
                    k = max(range(len(u)), key=lambda q: row[q] * u[q])
                    msg.append(max(row[k] * u[k], TINY))
                    bp.append(k)
                mmsg[i], back[i] = msg, bp
        choice = [0] * n
        for i in range(n):
            p = parents[i]
            choice[i] = max(range(len(mu[i])), key=mu[i].__getitem__) if p < 0 else back[i][choice[p]]
        mp = [states[i][0][choice[i]] for i in range(n)]
        mpp = [belief[i][choice[i]] if mp[i] is not None else 0.0 for i in range(n)]
        return TreeResult(hops, top, mp, mpp, pairs)

    def resolve_tree(self, parents: list[int], hexes: list[str], anchors: dict[int, list] | None = None,
                     root_loc=None, exclude: str | None = None):
        """Version 1 interface: [(pubkey|None, posterior, n_candidates)] per transmission."""
        return self.solve(parents, hexes, anchors, root_loc, exclude).hops

    def resolve(self, hops: list[str], start=None, end=None, exclude: str | None = None):
        """Single path (chain) convenience wrapper."""
        n = len(hops)
        return self.resolve_tree(list(range(-1, n - 1)), list(hops), {n - 1: [end]} if end and n else None, start, exclude)


def solve_job(resolver, job):
    """Solve one packet's immutable job in either the parent or a CPU worker."""
    kind, parents, hexes, anchors, root, ex, index, heard = job
    if not hexes:
        return None
    return resolver.solve(parents, hexes, anchors, root, ex,
                          origin=ex if kind == "tree" else None, heard=heard)
