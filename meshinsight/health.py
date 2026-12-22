"""Health score of an area and of each Belgian area below it.

One row per regional repeater. A pillar is first measured on the rows of an area alone. A
province then borrows from its region in proportion to how little it measures: Fay-Herriot
small-area estimation, as statistics offices do for small districts. A province with one
repeater mostly shows its region's level, one with a hundred shows its own. The composite is a
weighted geometric mean (the UNDP Human Development Index method since 2010): a collapsed
pillar cannot be bought back by a strong one."""
from __future__ import annotations

import math
import statistics

METHOD = "hierarchical-evidence"
# The composite answers "how good is this network", and follows its coverage (correlation 0.99 over
# 175 runs of December 2026, -0.47 with liveness). The same pillars, split, answer two questions.
NOW = ("liveness", "reliability", "congestion", "flow")     # is it working well right now
BUILD = ("resilience", "rf", "coverage")                    # how well is it built
NOW_METHOD = "measurable-now"      # its own tag: change it with the meaning of one of its pillars
Z90 = 1.6449           # published intervals are 5-95 %
K_MAX = 20.0           # an area with 20 effective repeaters keeps at least half of its own value
FLOOR = 1.0            # a pillar at 0 must not erase the whole geometric mean
SHRUNK = ("liveness", "reliability", "resilience", "rf", "congestion")
EVIDENCE = ((0.8, "solid"), (0.4, "partial"), (0.0, "weak"))
BASE_AGE_S = 86400.0   # analysis windows are 24 h: younger runs share data with the current one
BASE_MIN = 24          # runs in the baseline before a drop can be called
MIN_DROP = 5.0         # score points: smaller drops are never alerts


def wmedian(vals: list[tuple[float, float]]):
    """Weighted median of [(value, weight)], the lower one on a tie; None when empty."""
    if not vals:
        return None
    vals = sorted(vals)
    half = sum(w for _, w in vals) / 2.0
    acc = 0.0
    for v, w in vals:
        acc += w
        if acc >= half:
            return v
    return vals[-1][0]


def _moments(pairs):
    """(weighted mean, weighted variance of the rows, Kish effective size) of [(x, w)], or None."""
    sw = sum(w for _, w in pairs)
    if not pairs or sw <= 0:
        return None
    m = sum(x * w for x, w in pairs) / sw
    return m, sum(w * (x - m) ** 2 for x, w in pairs) / sw, sw * sw / sum(w * w for _, w in pairs)


def direct(rows: list[dict]) -> dict:
    """Each pillar measured on one area's rows alone: {key: (value 0-100, row variance, n_eff)}.
    Row keys: w (importance), serving, liveness (P alive), reliability (up7), measurable (an outage of
    it shows within a day), known7_h, resilience (0-1,
    None when not alive), rf (0-100), congestion (0-100: how often a transmission finds the channel
    free at the repeater, None when its channel load is unknown)."""
    serving = [r for r in rows if r["serving"]]
    out = {}
    if m := _moments([(100.0 * r["liveness"], r["w"]) for r in serving]):
        out["liveness"] = m
    # Ratio of importance-weighted available hours to known hours. A new node
    # with one observed hour should not outweigh a week of evidence.
    if m := _moments([(100.0 * r["reliability"], r["w"] * r["known7_h"])
                      for r in serving if r["reliability"] is not None and r["known7_h"] > 0]):
        out["reliability"] = m
    if m := _moments([(100.0 * r["resilience"], 1.0) for r in rows if r["resilience"] is not None]):
        out["resilience"] = m
    pairs = [(r["rf"], r["w"]) for r in serving if r["rf"] is not None]
    if m := _moments(pairs):
        # shortcut: normal-theory variance of a median (pi/2 that of the mean); exact for normal rows only
        out["rf"] = (wmedian(pairs), m[1] * math.pi / 2, m[2])
    pairs = [(r["congestion"], r["w"]) for r in serving if r["congestion"] is not None]
    if m := _moments(pairs):
        # relays near the same observer share its one measure of the channel: the sites count
        # shortcut: a region heard from a single site gets no interval, more sites give it one
        out["congestion"] = (m[0], m[1], min(m[2], len({x for x, _ in pairs})))
    return out


def continuity(ratio, relayed):
    """Score only the recent complete hours. With no floods, use volume alone."""
    if ratio is None:
        return None
    volume = min(1.0, ratio / 0.8)
    if relayed is None:
        return 100.0 * volume
    return 70.0 * volume + 30.0 * min(1.0, relayed / 0.9)


def _known_share(rows):
    """Fraction of a complete week observed across the in-service repeaters whose availability can
    be measured, by importance."""
    serving = [r for r in rows if r["serving"] and r.get("measurable", True)]
    possible = 168.0 * sum(r["w"] for r in serving)
    known = sum(r["w"] * r["known7_h"] for r in serving if r["reliability"] is not None)
    return min(1.0, known / possible) if possible else 0.0


def _measured_share(rows, key):
    """Importance share of the in-service fleet a pillar was measured on."""
    serving = [r for r in rows if r["serving"]]
    total = sum(r["w"] for r in serving)
    return sum(r["w"] for r in serving if r[key] is not None) / total if total else 0.0


def _tau2(items: list[tuple[float, float]]) -> float:
    """Between-area variance from [(squared gap to the parent, sampling variance)]: the Fay-Herriot
    (1979) moment estimator, the tau2 at which the standardised gaps sum to their count. Noisy
    small areas weigh less than in a plain mean of the gaps, so one odd repeater does not make
    every province independent."""
    items = [(r2, s2) for r2, s2 in items if s2 > 0]
    excess = lambda t: sum(r2 / (t + s2) for r2, s2 in items) - len(items)
    if len(items) < 2 or excess(0.0) <= 0:
        return 0.0
    lo, hi = 0.0, max(r2 for r2, _ in items)     # each term is below 1 at hi: the sum is below the count
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if excess(mid) > 0 else (lo, mid)
    return lo


def _bounds(p):
    if p.get("var") is None:
        return None
    half = Z90 * math.sqrt(max(0.0, p["var"]))
    return [max(0.0, p["value"] - half), min(100.0, p["value"] + half)]


def composite(pillars: dict, weights: dict):
    """(value, [lo, hi]): weighted geometric mean of the pillars present, each floored at FLOOR.
    The bounds combine the pillars' bounds the same way, as if they moved together."""
    items = [(weights.get(k, 0.0), p) for k, p in pillars.items() if p["value"] is not None and weights.get(k, 0.0) > 0]
    total = sum(w for w, _ in items)
    if not total:
        return None, [None, None]
    mean = lambda f: math.exp(sum(w * math.log(max(FLOOR, f(p))) for w, p in items) / total)
    ci = {id(p): _bounds(p) or [p["value"]] * 2 for _, p in items}
    return mean(lambda p: p["value"]), [mean(lambda p: ci[id(p)][0]), mean(lambda p: ci[id(p)][1])]


def evaluate(groups: dict, parent: dict, shrink: set, cover: dict, network: dict, weights: dict,
             systematic: dict | None = None) -> dict:
    """Score every area. ``groups``: {code: rows}; ``parent``: {code: parent code, None at the top};
    ``shrink``: the codes that borrow from their parent (provinces); ``cover``: {code: resident
    coverage 0-100 or None}; ``network``: {key: value} pillars of the top area only;
    ``systematic``: {key: variance, or {code: variance}} of an error that more repeaters do not
    average out (the RF reference receiver, the street offset of the coverage map).
    Returns {code: {"value", "ci", "ci_sampling", "now", "build" (the composite over the NOW and the
    BUILD pillars alone, each {"value", "ci", "ci_sampling"}), "evidence", "pillars": {key: {"value", "ci",
    ["direct", "gamma"]}}}}: ``ci`` includes the systematic errors, ``ci_sampling`` is the spread
    of the repeaters alone, what a change from one run to the next is judged against."""
    est = {c: direct(rows) for c, rows in groups.items()}
    # the share of the fleet behind a pillar, as [own key, {code: share}]: its weight follows it
    shares = {"reliability": ("history_share", {c: _known_share(rows) for c, rows in groups.items()}),
              **{k: ("measured_share", {c: _measured_share(rows, k) for c, rows in groups.items()}) for k in ("rf", "congestion")}}
    out = {}
    for c in groups:
        if c not in shrink:
            out[c] = {k: {"value": x, "var": None if v is None else v / n, "rowvar": v}
                      for k, (x, v, n) in est[c].items()}
    # between-province variance per pillar, pooled over the provinces; the sampling variance of a
    # province comes from its region's spread over its effective size: stable down to one repeater
    tau = {k: _tau2([((est[c][k][0] - out[parent[c]][k]["value"]) ** 2, out[parent[c]][k]["rowvar"] / est[c][k][2])
                     for c in shrink if k in est[c] and k in out[parent[c]]]) for k in SHRUNK}
    for c in shrink:
        up, own, res = out[parent[c]], est[c], {}
        serving = any(r["serving"] for r in groups[c])
        for k in SHRUNK:
            if k not in up or not serving:
                continue
            t2 = max(tau[k], up[k]["rowvar"] / K_MAX)
            if k in own:
                x, _v, n = own[k]
                s2 = up[k]["rowvar"] / n
                g = t2 / (t2 + s2) if s2 > 0 else 1.0
                res[k] = {"value": g * x + (1 - g) * up[k]["value"], "var": g * s2 + (1 - g) ** 2 * up[k]["var"],
                          "rowvar": up[k]["rowvar"], "direct": x, "gamma": g}
            else:       # repeaters in service but none measured for this pillar: the region's level, less sure
                res[k] = {"value": up[k]["value"], "var": up[k]["var"] + t2, "rowvar": up[k]["rowvar"],
                          "direct": None, "gamma": 0.0}
        out[c] = res
    result = {}
    for c in groups:
        ps = out[c]
        if cover.get(c) is not None:
            ps["coverage"] = {"value": cover[c], "var": None}
        if parent.get(c) is None:
            ps.update({k: {"value": v, "var": None} for k, v in network.items() if v is not None})
        # A first hour can already give a precise-looking 100% uptime. Give it only
        # 1/168 of the weekly weight; the RF margin is known for the repeaters an observer hears
        # directly and the channel load near an observer that logs every copy, so each speaks
        # for its share of the fleet. Borrow evidence as the value does.
        used = dict(weights)
        for k, (name, share_of) in shares.items():
            if k in ps:
                local = ps[k].get("gamma", 1.0)
                ps[k][name] = share = local * share_of[c] + (1 - local) * share_of.get(parent[c], 0.0)
                used[k] = weights.get(k, 0.0) * share
        # no repeater in service: nothing to score, not a dead network (coverage still shown)
        value, noise = composite(ps, used) if "liveness" in ps else (None, [None, None])
        split = {name: {k: used.get(k, 0.0) for k in keys} for name, keys in (("now", NOW), ("build", BUILD))}
        noise_of = {name: composite(ps, w)[1] if value is not None else [None, None] for name, w in split.items()}
        for k, v in (systematic or {}).items():
            v = v.get(c) if isinstance(v, dict) else v
            if k in ps and v is not None:
                ps[k]["var"] = (ps[k].get("var") or 0.0) + v
        ci = composite(ps, used)[1] if value is not None else noise
        g = [(used.get(k, 0.0), ps[k].get("gamma", 1.0)) for k in SHRUNK if k in ps]
        total = sum(w for w, _ in g)
        gamma = sum(w * x for w, x in g) / total if total else 1.0
        result[c] = {
            "value": _r(value), "ci": [_r(x) for x in ci], "ci_sampling": [_r(x) for x in noise],
            **{name: {"value": _r(v), "ci": [_r(x) for x in b], "ci_sampling": [_r(x) for x in noise_of[name]]}
               for name, w in split.items()
               for v, b in [composite(ps, w) if value is not None else (None, [None, None])]},
            "evidence": "none" if value is None else next(label for floor, label in EVIDENCE if gamma >= floor),
            "pillars": {k: {"value": _r(p["value"]), "ci": [_r(x) for x in b] if (b := _bounds(p)) else None,
                            **({"n_eff": _r(est[c][k][2]) if k in est[c] else 0} if k in SHRUNK else {}),
                            **{name: round(p[name], 6) for name in ("history_share", "measured_share") if name in p},
                            **({"direct": _r(p["direct"]), "gamma": round(p["gamma"], 2)} if "gamma" in p else {})}
                        for k, p in ps.items()},
        }
    return result


def alarm(points: list[tuple[float, float | None]], value, ci, now: float) -> dict | None:
    """{"baseline", "threshold"} when an area's score has dropped below its usual level by more
    than its noise, its interval and MIN_DROP, on this run and on the one before; else None.
    ``points``: [(ts, score)] of the earlier runs, oldest first. Consecutive runs share most of
    their window, so the baseline is the median of runs at least a day old, the noise their
    median absolute deviation."""
    if value is None or not points or points[-1][1] is None:
        return None
    base = [v for t, v in points if v is not None and t <= now - BASE_AGE_S]
    if len(base) < BASE_MIN:
        return None
    med = statistics.median(base)
    mad = 1.4826 * statistics.median(abs(v - med) for v in base)
    half = (ci[1] - ci[0]) / 2 if ci and None not in ci else 0.0
    threshold = max(3 * mad, half, MIN_DROP)
    if value >= med - threshold or points[-1][1] >= med - threshold:
        return None
    return {"baseline": round(med, 1), "threshold": round(threshold, 1)}


def _r(v, nd=1):
    return None if v is None else round(v, nd)
