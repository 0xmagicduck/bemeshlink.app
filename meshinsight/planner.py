"""Node planner: where a new repeater or observer would help most, and which upgrade pays off.

Everything rests on the censored radio model (radio.py): for two points d km apart, with the
transmit / receive effects of the nodes involved, P(link) = (1 - pi(d)) T4((m(d) - c - L) / tau)
(radio.p_link) is the chance that a link never measured is open and clears the decode threshold
over the unknown Student-t shadowing of the path, L the terrain diffraction loss when an
elevation grid is loaded.
A link counts when it works both ways with P >= ``p_link`` (0.5: more likely than not).

For every point of a grid over the region (plus a margin) the planner places a hypothetical
repeater of average quality (or better, with ``new_node_offset_db`` for a high site) and scores:

* resilience: regional repeaters it takes off a single point of failure (x3), regional repeaters
  it joins to the main mesh (x4), regional repeaters it gives a second neighbour (x1), all
  recomputed on the live relay graph with its predicted links added;
* coverage: expected km^2 of the region where a handheld at street level
  (``companion_offset_db`` below an average node) gains a working link to some repeater, times
  the probability that the new repeater reaches the main mesh at all (an island serves no one);
* observation: repeaters seen by at most ``blind_observers`` observers that an observer placed
  there would hear (the liveness blind spots).

A repeater site must have at least one predicted link (balanced and resilience rankings, greedy
sequence): a site that joins the mesh only through several long shots is listed under coverage,
with its chance of joining, but not proposed as the next repeater.

Sites are ranked per objective with a minimum spacing, and a greedy sequence picks the best
balanced site, adds it to the mesh, and re-scores the rest. Each regional repeater is also
scored for an upgrade of ``upgrade_db`` (antenna, cable, height).

Terrain enters only where an elevation grid is loaded (the Brussels instance): elsewhere the
predictions know distance and each existing node's measured quality, not what stands between two
points. Buildings are never modelled. A site the planner likes is a place to look for a high,
clear roof.
"""
from __future__ import annotations

import math

from . import graph as G
from functools import lru_cache

from .radio import p_link, range_km
from .terrain import HANDHELD_HEIGHT_M, OBSERVER_HEIGHT_M, REPEATER_HEIGHT_M, Terrain

DEFAULTS = {
    "grid_km": 1.5,              # spacing of candidate sites and coverage cells
    "margin_km": 3.0,            # candidate sites up to this far outside the region
    "p_link": 0.5,               # P(link) needed both ways to count a predicted link (more likely than not)
    "companion_offset_db": -10.0,  # handheld at street level vs an average (mostly rooftop) node
    "new_node_offset_db": 0.0,   # quality of a new node vs an average one (+ for a tall site)
    "upgrade_db": 6.0,           # gain of an upgraded repeater (antenna, cable, height)
    "picks": 3,                  # length of the greedy sequence
    "top": 8,                    # sites listed per objective
    "spacing_km": 3.0,           # minimum distance between listed sites
    "blind_observers": 2,        # a repeater seen by at most this many observers is a liveness blind spot
}
W_EXPOSED, W_MAIN, W_DEG2 = 3.0, 4.0, 1.0
P_FLOOR = 0.002                  # below this a predicted link or coverage is ignored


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


def resilience(adj: dict[str, set], region_alive: set[str]):
    """(exposed, in_main, with_2_neighbours) among live regional repeaters."""
    g = {u: set(vs) for u, vs in adj.items()}
    for r in region_alive:
        g.setdefault(r, set())
    aps, _ = G.articulation_points(g)
    impact = G.isolation_impact(g, aps, focus=region_alive)
    exposed = set()
    for cut in impact.values():
        exposed |= set(cut)
    comps = G.components(g)
    main = comps[0] if comps else set()
    return exposed & region_alive, main & region_alive, {u for u in region_alive if len(g[u]) >= 2}


def main_mesh(adj: dict[str, set], region_alive: set[str]) -> set[str]:
    """The largest connected group of live repeaters (regional ones count even without a link)."""
    g = {u: set(vs) for u, vs in adj.items()}
    for r in region_alive:
        g.setdefault(r, set())
    comps = G.components(g)
    return comps[0] if comps else set()


def _bearing(dx, dy):
    a = (math.degrees(math.atan2(dx, dy)) + 360) % 360
    return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][int((a + 22.5) // 45) % 8]


def plan(model: dict, nodes: dict[str, dict], adj: dict[str, set], region_alive: set[str],
         center: tuple[float, float], radius_km: float, cfg: dict | None = None,
         obs_count: dict[str, int] | None = None, observer_rx: float = 0.0, terrain: Terrain | None = None) -> dict:
    """``nodes``: live, located nodes {pk: {lat, lon, name, region, tx, rx}} (tx / rx: radio-model
    effects in dB). ``adj``: live relay graph. ``obs_count``: observers capturing each regional
    repeater. ``observer_rx``: receive effect of a typical observer."""
    if not model.get("ok"):
        return {"ok": False, "reason": "radio model unavailable"}
    o = {**DEFAULTS, **(cfg or {})}
    P = Proj(*center)
    step, pl = float(o["grid_km"]), float(o["p_link"])
    comp, new = float(o["companion_offset_db"]), float(o["new_node_offset_db"])
    xy = {pk: P.xy(n["lat"], n["lon"]) for pk, n in nodes.items()}
    reach = max(range_km(model, max(n["tx"] for n in nodes.values()) if nodes else 0.0, new + 6.0, P_FLOOR), step)

    # grid: candidate sites within radius + margin, coverage cells within the radius
    M = radius_km + float(o["margin_km"])
    if not math.isfinite(step) or step <= 0 or not 0 < pl <= 1 or not math.isfinite(M) or M < radius_km:
        raise ValueError("planner needs a positive grid distance, a nonnegative margin and p_link in (0, 1]")
    if (2 * int(M // step) + 1) ** 2 > 50000:
        raise ValueError("planner grid exceeds 50,000 cells; increase grid_km or reduce the radius")
    k = int(M // step)
    cells, cell_at = [], {}
    for i in range(-k, k + 1):
        for j in range(-k, k + 1):
            x, y = i * step, j * step
            r = math.hypot(x, y)
            if r <= M:
                cell_at[(i, j)] = len(cells)
                cells.append((i, j, x, y, r <= radius_km))
    region_cells = [ci for ci, c in enumerate(cells) if c[4]]
    area = step * step

    @lru_cache(maxsize=120_000)
    def loss(a, b, d, ha=REPEATER_HEIGHT_M, hb=REPEATER_HEIGHT_M):
        return (terrain.loss(P.ll(*a), P.ll(*b), d, ha, hb) or 0.0) if terrain else 0.0

    def psym(d, ea, ba, eb, bb, loss_db=0.0):
        return min(p_link(model, d, ea, bb, terrain_loss_db=loss_db),
                   p_link(model, d, eb, ba, terrain_loss_db=loss_db))

    # coverage now: best working link from a handheld in each region cell to a live node
    cut_c = {pk: range_km(model, n["tx"], comp, P_FLOOR) for pk, n in nodes.items()}
    base = [0.0] * len(cells)
    serve = [None] * len(cells)
    for ci in region_cells:
        _, _, x, y, _ = cells[ci]
        best, who = 0.0, None
        for pk, n in nodes.items():
            d = max(math.hypot(x - xy[pk][0], y - xy[pk][1]), step / 3)
            if d > cut_c[pk]:
                continue
            p = psym(d, comp, comp, n["tx"], n["rx"], loss((x, y), xy[pk], d, HANDHELD_HEIGHT_M))
            if p > best:
                best, who = p, pk
        base[ci], serve[ci] = best, who

    # a new node's handheld coverage depends only on the grid offset
    def offset_table(e_, b_):
        tab = []
        kk = int(range_km(model, e_, comp, P_FLOOR) // step) + 1
        for di in range(-kk, kk + 1):
            for dj in range(-kk, kk + 1):
                d = step * math.hypot(di, dj)
                p = psym(max(d, step / 3), comp, comp, e_, b_)
                if p > P_FLOOR:
                    tab.append((di, dj, p))
        return tab

    new_tab = offset_table(new, new)

    def new_coverage(i, j, cov):
        for di, dj, p in new_tab:
            ci = cell_at.get((i + di, j + dj))
            if ci is None or not cells[ci][4] or p <= cov[ci]:
                continue
            if terrain:
                d = max(step * math.hypot(di, dj), step / 3)
                obstruction = loss(((i + di) * step, (j + dj) * step), (i * step, j * step), d, HANDHELD_HEIGHT_M)
                p = psym(d, comp, comp, new, new, obstruction)
            if p > cov[ci]:
                yield ci, p - cov[ci]

    # predicted links of a new node: d <= range both ways (closed form per node), and the chance
    # that at least one link into the main mesh works
    def link_cut(e_new, b_new, p):
        return {pk: min(range_km(model, e_new, n["rx"], p), range_km(model, n["tx"], b_new, p)) for pk, n in nodes.items()}

    cut_new, cut_any = link_cut(new, new, pl), link_cut(new, new, P_FLOOR)

    def links_at(x, y, cut, cut_lo, e_new, b_new, main_all, skip=()):
        out, miss = [], 1.0
        for pk, n in nodes.items():
            if pk in skip:
                continue
            d = math.hypot(x - xy[pk][0], y - xy[pk][1])
            if d > cut_lo[pk]:
                continue
            p = psym(d, e_new, b_new, n["tx"], n["rx"], loss((x, y), xy[pk], d))
            if pk in main_all:
                miss *= 1.0 - p
            if d <= cut[pk] and p >= pl:
                out.append((pk, p, d))
        out.sort(key=lambda t: -t[1])
        return out, 1.0 - miss

    def main_of(g_adj):
        return main_mesh(g_adj, region_alive)

    ex0, main0, deg0 = resilience(adj, region_alive)

    def res_gain(g_adj, new_id, links, ref):
        """Score of adding new_id with these links to g_adj, against reference sets ``ref``."""
        if len(links) < 2:
            return 0.0, (0, 0, 0)
        ex_r, main_r, deg_r = ref
        lk = {pk for pk, _, _ in links}
        if not (lk & (ex_r | (region_alive - main_r) | (region_alive - deg_r))):
            return 0.0, (0, 0, 0)
        g2 = {u: set(vs) for u, vs in g_adj.items()}
        g2[new_id] = set(lk)
        for pk in lk:
            g2.setdefault(pk, set()).add(new_id)
        ex, main, deg = resilience(g2, region_alive)
        fixed, joined, deg_add = len(ex_r - ex), len(main - main_r), len(deg - deg_r)
        return W_EXPOSED * fixed + W_MAIN * joined + W_DEG2 * deg_add, (fixed, joined, deg_add)

    named = [(pk, n) for pk, n in nodes.items() if n.get("region")] or list(nodes.items())

    def where(x, y):
        best = min(named, key=lambda kv: math.hypot(x - xy[kv[0]][0], y - xy[kv[0]][1]), default=None)
        if not best:
            return None
        dx, dy = x - xy[best[0]][0], y - xy[best[0]][1]
        return {"pk": best[0], "name": best[1].get("name"), "km": round(math.hypot(dx, dy), 1), "dir": _bearing(dx, dy)}

    planned = {}

    def evaluate(g_adj, cov, ref, skip_xy=()):
        out = []
        main_all = main_of(g_adj)
        for ci, (i, j, x, y, _) in enumerate(cells):
            if any(math.hypot(x - sx, y - sy) < float(o["spacing_km"]) for sx, sy in skip_xy):
                continue
            lk, pc = links_at(x, y, cut_new, cut_any, new, new, main_all)
            for pk, (px, py) in planned.items():
                d = math.hypot(x - px, y - py)
                p = psym(d, new, new, new, new, loss((x, y), (px, py), d))
                if pk in main_all and p > P_FLOOR:
                    pc += (1 - pc) * p
                if p >= pl:
                    lk.append((pk, p, d))
            lk.sort(key=lambda t: -t[1])
            rg, parts = res_gain(g_adj, "__new__", lk, ref)
            cg = sum(g for _, g in new_coverage(i, j, cov)) * area * pc
            out.append({"ci": ci, "x": x, "y": y, "res": rg, "parts": parts, "cov": cg, "links": lk, "p_conn": pc})
        return out

    def entry(c, score=None):
        lat, lon = P.ll(c["x"], c["y"])
        fixed, joined, deg_add = c["parts"]
        return {"lat": round(lat, 5), "lon": round(lon, 5), "score": None if score is None else round(score, 3),
                "resilience": round(c["res"], 1), "exposed_fixed": fixed, "joined_main": joined, "second_neighbour": deg_add,
                "coverage_km2": round(c["cov"], 1), "p_connected": round(c["p_conn"], 3), "n_links": len(c["links"]),
                "links": [[pk, round(p, 2), round(d, 1)] for pk, p, d in c["links"][:10]], "near": where(c["x"], c["y"])}

    def ranked(cands, key, top):
        out, kept = [], []
        for c in sorted(cands, key=key, reverse=True):
            if key(c) <= 0:
                break
            if any(math.hypot(c["x"] - kx, c["y"] - ky) < float(o["spacing_km"]) for kx, ky in kept):
                continue
            kept.append((c["x"], c["y"]))
            out.append(c)
            if len(out) >= top:
                break
        return out

    ref0 = (ex0, main0, deg0)
    cands = evaluate(adj, base, ref0)
    rmax = max((c["res"] for c in cands), default=0.0) or 1.0
    cmax = max((c["cov"] for c in cands), default=0.0) or 1.0
    bal = lambda c: (c["res"] / rmax + c["cov"] / cmax) if c["links"] else 0.0
    top = int(o["top"])
    sites = {
        "balanced": [entry(c, bal(c)) for c in ranked(cands, bal, top)],
        "resilience": [entry(c, c["res"]) for c in ranked(cands, lambda c: c["res"] + 1e-6 * c["cov"] * bool(c["links"]), top)],
        "coverage": [entry(c, c["cov"]) for c in ranked(cands, lambda c: c["cov"], top)],
    }

    # greedy sequence: pick, add to the mesh and to the coverage, re-score
    greedy = []
    g_adj = {u: set(vs) for u, vs in adj.items()}
    cov = list(base)
    ref = ref0
    picked = []
    cur = cands
    for step_k in range(int(o["picks"])):
        if step_k:
            cur = evaluate(g_adj, cov, ref, picked)
        if not cur:
            break
        best = max(cur, key=bal)
        if bal(best) <= 0:
            break
        nid = f"__plan{step_k + 1}__"
        lk = {pk for pk, _, _ in best["links"]}
        g_adj[nid] = set(lk)
        for pk in lk:
            g_adj.setdefault(pk, set()).add(nid)
        planned[nid] = (best["x"], best["y"])
        i, j = cells[best["ci"]][:2]
        for ci, gain in new_coverage(i, j, cov):
            cov[ci] += gain * best["p_conn"]
        ref = resilience(g_adj, region_alive)
        picked.append((best["x"], best["y"]))
        e = entry(best, bal(best))
        e["after"] = {"exposed": len(ref[0]), "in_main": len(ref[1]), "two_neighbours": len(ref[2]),
                      "expected_coverage_km2": round(sum(cov[ci] for ci in region_cells) * area, 1)}
        greedy.append(e)

    # upgrades of existing regional repeaters
    up = float(o["upgrade_db"])
    upgrades = []
    for pk in sorted(region_alive):
        n = nodes.get(pk)
        if not n:
            continue
        x0, y0 = xy[pk]
        e2, b2 = n["tx"] + up, n["rx"] + up
        lk_all, _ = links_at(x0, y0, link_cut(e2, b2, pl), link_cut(e2, b2, P_FLOOR), e2, b2, set(), skip={pk})
        lk = [t for t in lk_all if t[0] not in adj.get(pk, ())]
        g2 = {u: set(vs) for u, vs in adj.items()}
        g2.setdefault(pk, set())
        for v, _, _ in lk:
            g2[pk].add(v)
            g2.setdefault(v, set()).add(pk)
        if lk:
            ex, main, deg = resilience(g2, region_alive)
            parts = (len(ex0 - ex), len(main - main0), len(deg - deg0))
        else:
            parts = (0, 0, 0)
        rg = W_EXPOSED * parts[0] + W_MAIN * parts[1] + W_DEG2 * parts[2]
        cg = 0.0
        cut_cu = range_km(model, e2, comp, P_FLOOR)
        for ci in region_cells:
            _, _, x, y, _ = cells[ci]
            d = math.hypot(x - x0, y - y0)
            if d <= cut_cu:
                p = psym(max(d, step / 3), comp, comp, e2, b2, loss((x, y), (x0, y0), d, HANDHELD_HEIGHT_M))
                if p > base[ci]:
                    cg += (p - base[ci]) * area
        upgrades.append({"pk": pk, "name": n.get("name"), "tx": round(n["tx"], 1), "score": round(rg / rmax + cg / cmax, 3),
                         "resilience": round(rg, 1), "exposed_fixed": parts[0], "joined_main": parts[1], "second_neighbour": parts[2],
                         "coverage_km2": round(cg, 1), "new_links": [[v, round(p, 2), round(d, 1)] for v, p, d in lk[:8]]})
    upgrades.sort(key=lambda u: -u["score"])

    # observer sites: blind spots of the liveness model
    blind_max = int(o["blind_observers"])
    blind = {pk: c for pk, c in (obs_count or {}).items() if c <= blind_max and pk in nodes and pk in region_alive}
    obs_sites = []
    if blind:
        cut_o = {pk: range_km(model, nodes[pk]["tx"], observer_rx, pl) for pk in blind}
        oc = []
        for i, j, x, y, _ in cells:
            hits = []
            for pk in blind:
                d = math.hypot(x - xy[pk][0], y - xy[pk][1])
                if d <= cut_o[pk] and (not terrain or p_link(model, d, nodes[pk]["tx"], observer_rx,
                        terrain_loss_db=loss(xy[pk], (x, y), d, hb=OBSERVER_HEIGHT_M)) >= pl):
                    hits.append(pk)
            if hits:
                oc.append({"x": x, "y": y, "hits": hits, "w": sum(blind_max + 1 - blind[pk] for pk in hits)})
        for c in ranked(oc, lambda c: c["w"] + 1e-3 * len(c["hits"]), 5):
            lat, lon = P.ll(c["x"], c["y"])
            obs_sites.append({"lat": round(lat, 5), "lon": round(lon, 5), "repeaters": c["hits"],
                              "unobserved": sum(1 for pk in c["hits"] if blind[pk] == 0), "near": where(c["x"], c["y"])})

    share = lambda t: sum(1 for ci in region_cells if base[ci] >= t) / len(region_cells) if region_cells else None
    return {
        "ok": True, "assumptions": o,
        # whole metres: the grid's centimetres are noise next to the 30 m EU-DEM accuracy, and halve the report
        "terrain": {**terrain.data, "elevation_m": [round(z) for z in terrain.values], "mhz": terrain.mhz} if terrain else None,
        "model": {k: model[k] for k in ("mu", "beta", "xbar", "c", "tau", "block_a0", "block_a1", "nu")},
        "blind": {pk: c for pk, c in blind.items()},
        "grid": {"step_km": step, "lat0": P.lat0, "lon0": P.lon0, "kx": P.kx, "ky": P.ky},
        "coverage": {
            "cells": [[round(P.ll(cells[ci][2], cells[ci][3])[0], 5), round(P.ll(cells[ci][2], cells[ci][3])[1], 5), round(base[ci], 3)]
                      for ci in region_cells],
            "share_50": share(0.5), "share_90": share(0.9),
            "expected_km2": round(sum(base[ci] for ci in region_cells) * area, 1), "area_km2": round(len(region_cells) * area, 1),
        },
        "base": {"exposed": len(ex0), "in_main": len(main0), "two_neighbours": len(deg0), "region_alive": len(region_alive)},
        "sites": sites, "greedy": greedy, "upgrades": upgrades[:15], "observer_sites": obs_sites,
        "nodes": {pk: [round(n["lat"], 5), round(n["lon"], 5), round(n["tx"], 2), round(n["rx"], 2), int(bool(n.get("region")))] for pk, n in nodes.items()},
        "region_alive": sorted(region_alive),
        "reach_km": round(reach, 1),
    }
