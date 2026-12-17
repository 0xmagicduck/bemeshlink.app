"""Topology metrics on the relay graph inferred from packet paths."""
from __future__ import annotations

from collections import deque


def components(adj: dict[str, set[str]], nodes=None) -> list[set[str]]:
    nodes = set(adj) if nodes is None else set(nodes)
    seen: set[str] = set()
    comps = []
    for s in nodes:
        if s in seen:
            continue
        comp = {s}
        seen.add(s)
        dq = deque([s])
        while dq:
            u = dq.popleft()
            for v in adj.get(u, ()):
                if v in nodes and v not in seen:
                    seen.add(v)
                    comp.add(v)
                    dq.append(v)
        comps.append(comp)
    comps.sort(key=len, reverse=True)
    return comps


def articulation_points(adj: dict[str, set[str]], *, blocks: list[set[str]] | None = None
                        ) -> tuple[set[str], set[tuple[str, str]]]:
    """Iterative Tarjan: cut vertices, bridges and optionally blocks with two independent paths."""
    disc: dict[str, int] = {}
    low: dict[str, int] = {}
    aps: set[str] = set()
    bridges: set[tuple[str, str]] = set()
    t = 0
    for root in adj:
        if root in disc:
            continue
        disc[root] = low[root] = t
        t += 1
        pending = []
        children = 0
        stack = [(root, None, iter(sorted(adj[root])))]
        while stack:
            u, parent, it = stack[-1]
            advanced = False
            for v in it:
                if v == parent:
                    continue
                if v not in disc:
                    disc[v] = low[v] = t
                    t += 1
                    if blocks is not None:
                        pending.append(v)
                    if u == root:
                        children += 1
                    stack.append((v, u, iter(sorted(adj[v]))))
                    advanced = True
                    break
                low[u] = min(low[u], disc[v])
            if advanced:
                continue
            stack.pop()
            if parent is not None:
                low[parent] = min(low[parent], low[u])
                if low[u] > disc[parent]:
                    bridges.add(tuple(sorted((parent, u))))
                if parent != root and low[u] >= disc[parent]:
                    aps.add(parent)
                if blocks is not None and low[u] >= disc[parent]:
                    # Descendants already popped belong to other blocks. Keep the parent
                    # for the next block: an articulation vertex can belong to several.
                    block = {parent}
                    while True:
                        v = pending.pop()
                        block.add(v)
                        if v == u:
                            break
                    if len(block) >= 3:  # a bridge alone does not provide a second route
                        blocks.append(block)
        if children > 1:
            aps.add(root)
    return aps, bridges


def peer_connectivity(comps, blocks, peers: set[str]) -> dict[str, tuple[float, float]]:
    """Per peer, fractions of all other peers reachable by one and by two internally
    vertex-disjoint paths. Transit can be outside the region. Blocks overlap in at most
    one vertex, so no pair is counted twice. Isolated peers remain in the denominator."""
    if len(peers) < 2:
        return {}
    reachable = dict.fromkeys(peers, 0)
    redundant = dict.fromkeys(peers, 0)
    for parts, counts in ((comps, reachable), (blocks, redundant)):
        for part in parts:
            members = peers & part
            for u in members:
                counts[u] += len(members) - 1
    n = len(peers) - 1
    return {u: (reachable[u] / n, redundant[u] / n) for u in peers}


def betweenness(adj: dict[str, set[str]]) -> dict[str, float]:
    """Brandes (unweighted), normalised to [0, 1]."""
    bc = dict.fromkeys(adj, 0.0)
    for s in adj:
        stack = []
        pred: dict[str, list[str]] = {v: [] for v in adj}
        sigma = dict.fromkeys(adj, 0.0)
        sigma[s] = 1.0
        dist = dict.fromkeys(adj, -1)
        dist[s] = 0
        dq = deque([s])
        while dq:
            v = dq.popleft()
            stack.append(v)
            for w in adj[v]:
                if dist[w] < 0:
                    dist[w] = dist[v] + 1
                    dq.append(w)
                if dist[w] == dist[v] + 1:
                    sigma[w] += sigma[v]
                    pred[w].append(v)
        delta = dict.fromkeys(adj, 0.0)
        while stack:
            w = stack.pop()
            for v in pred[w]:
                delta[v] += sigma[v] / sigma[w] * (1 + delta[w])
            if w != s:
                bc[w] += delta[w]
    n = len(adj)
    norm = (n - 1) * (n - 2) if n > 2 else 1
    return {k: v / norm for k, v in bc.items()}


def isolation_impact(adj: dict[str, set[str]], aps: set[str], focus: set[str] | None = None,
                     *, main: set[str] | None = None) -> dict[str, list[str]]:
    """For each cut vertex: which (focus) nodes lose their path to the main component."""
    out = {}
    if main is None:
        main = min(components(adj), key=lambda c: (-len(c), -len(c & (focus or set())), min(c)), default=set())
    # A vertex cannot disconnect a node that was already outside the main mesh.
    for a in aps & main:
        comps = components(adj, main - {a})
        if not comps:
            continue
        # the surviving "main" component is the one overlapping most with the original main;
        # ties (symmetric splits) go to the side with more links, then a stable key, so the
        # result never depends on set iteration order / PYTHONHASHSEED
        best = max(comps, key=lambda c: (len(c & main), sum(len(adj[v]) for v in c), [-ord(ch) for ch in min(c)]))
        cut = sorted(n for c in comps if c is not best for n in c if focus is None or n in focus)
        if cut:
            out[a] = cut
    return out


def core_number(adj: dict[str, set[str]]) -> dict[str, int]:
    deg = {v: len(adj[v]) for v in adj}
    core = {}
    remaining = set(adj)
    k = 0
    while remaining:
        k = max(k, min(deg[v] for v in remaining))
        peel = [v for v in remaining if deg[v] <= k]
        while peel:
            v = peel.pop()
            if v not in remaining:
                continue
            remaining.discard(v)
            core[v] = k
            for w in adj[v]:
                if w in remaining:
                    deg[w] -= 1
                    if deg[w] <= k:
                        peel.append(w)
    return core
