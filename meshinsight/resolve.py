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
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .geo import haversine_km

P_UNKNOWN = 0.03            # prior that a hop is a node absent from our directory
P_NOLOC = 1 / 40.0          # neutral link density (per km) when a location is missing
P_SAME = math.exp(-25.0)    # a node never repeats its own transmission
EDGE_GAMMA = 0.6            # weight of the learned-link prior (pass 2)
TINY = 1e-300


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


class Resolver:
    def __init__(self, nodes: dict[str, NodeInfo]):
        self.nodes = nodes
        self.idx: dict[int, dict[str, list[str]]] = {1: {}, 2: {}, 3: {}, 4: {}}
        for pk, n in nodes.items():
            if n.adv_type in (1, 4):      # companions and sensors do not relay
                continue
            for s in (1, 2, 3, 4):
                self.idx[s].setdefault(pk[:2 * s], []).append(pk)
        self.edges: dict[tuple[str, str], float] = {}
        self._mcache: dict = {}
        self._acache: dict = {}
        self._pair: dict = {}

    def candidates(self, h: str) -> list[str]:
        return self.idx.get(len(h) // 2, {}).get(h.lower(), [])

    def set_edge_prior(self, edges: dict[tuple[str, str], float]):
        self.edges = edges
        self._mcache = {}
        self._pair = {}

    # ---------------------------------------------------------------- factors
    def _states(self, h: str, exclude: str | None):
        c = [pk for pk in self.candidates(h) if pk != exclude]
        if not c:
            return [None], [1.0]
        return c + [None], [(1 - P_UNKNOWN) / len(c)] * len(c) + [P_UNKNOWN]

    def _pp(self, u, v) -> float:
        if u is None or v is None:
            return P_NOLOC
        if u == v:
            return P_SAME
        key = (u, v) if u < v else (v, u)
        p = self._pair.get(key)
        if p is None:
            la, lb = self.nodes[u].loc, self.nodes[v].loc
            p = link_p(haversine_km(la[0], la[1], lb[0], lb[1])) if la and lb else P_NOLOC
            if self.edges:
                c = self.edges.get((u, v), 0.0) + self.edges.get((v, u), 0.0)
                if c:
                    p *= (1.0 + c) ** EDGE_GAMMA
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

    def _anchor(self, h: str, states: list, loc, ex) -> list[float]:
        key = (h, round(loc[0], 3), round(loc[1], 3), ex)
        a = self._acache.get(key)
        if a is None:
            a = []
            for v in states:
                lv = self.nodes[v].loc if v else None
                a.append(link_p(haversine_km(loc[0], loc[1], lv[0], lv[1])) if lv else P_NOLOC)
            if len(self._acache) > 300000:
                self._acache.clear()
            self._acache[key] = a
        return a

    # ------------------------------------------------------------------ trees
    def resolve_tree(self, parents: list[int], hexes: list[str], anchors: dict[int, list] | None = None,
                     root_loc=None, exclude: str | None = None):
        """``parents[i]`` is the index of node i's parent (-1 = child of the origin);
        nodes must be in topological order. ``anchors[i]`` lists (lat, lon) of receivers
        that heard transmission i directly. Returns [(pubkey|None, posterior, n_candidates)]."""
        n = len(hexes)
        if n == 0:
            return []
        anchors = anchors or {}
        states, phi = [], []
        for i, h in enumerate(hexes):
            ex = exclude if exclude and exclude.startswith(h) else None
            st, em = self._states(h, ex)
            f = list(em)
            locs = list(anchors.get(i, ()))
            if parents[i] < 0 and root_loc:
                locs.append(root_loc)
            for loc in locs:
                if loc and len(st) > 1:
                    a = self._anchor(h, st, loc, ex)
                    f = [x * y for x, y in zip(f, a)]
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
                m = mats[(p, c)] = self._matrix(hexes[p], sp, hexes[c], sc, (hexes[p], exp_, hexes[c], exc))
            return m

        up = [None] * n
        msg_up = [None] * n   # message from i to its parent, indexed by parent's states
        for i in range(n - 1, -1, -1):
            u = list(phi[i])
            for c in children[i]:
                mc = msg_up[c]
                u = [a * b for a, b in zip(u, mc)]
            z = sum(u) or TINY
            u = [x / z for x in u]
            up[i] = u
            p = parents[i]
            if p >= 0:
                m = T(p, i)
                msg = [sum(row[k] * u[k] for k in range(len(u))) for row in m]
                z = sum(msg) or TINY
                msg_up[i] = [max(x / z, TINY) for x in msg]
        down = [None] * n
        out = [None] * n
        for i in range(n):
            p = parents[i]
            if p < 0:
                d = [1.0] * len(phi[i])
            else:
                # parent's belief excluding the message that came from i
                pb = [down[p][k] * up[p][k] / msg_up[i][k] for k in range(len(up[p]))]
                m = T(p, i)
                d = [sum(pb[k] * m[k][j] for k in range(len(pb))) for j in range(len(phi[i]))]
                z = sum(d) or TINY
                d = [max(x / z, TINY) for x in d]
            down[i] = d
            b = [x * y for x, y in zip(d, up[i])]
            z = sum(b) or TINY
            st = states[i][0]
            j = max(range(len(b)), key=b.__getitem__)
            ncand = len(st) - 1 if len(st) > 1 else (0 if st[0] is None else 1)
            out[i] = (st[j], b[j] / z if st[j] is not None else 0.0, ncand)
        return out

    def resolve(self, hops: list[str], start=None, end=None, exclude: str | None = None):
        """Single path (chain) convenience wrapper."""
        n = len(hops)
        return self.resolve_tree(list(range(-1, n - 1)), list(hops), {n - 1: [end]} if end and n else None, start, exclude)
