"""Learned radio layer: boosted trees on top of the physical link model, corrected by wardriving.

The censored radio model (radio.py) explains a link's mean SNR with a distance law, the two
nodes' effects and the terrain, and leaves the rest to a shadowing term u ~ N(0, tau^2): about
8-10 dB on the Brussels data. Part of that rest is not random at all. A repeater whose antenna
is masked to the north-east loses every link in that direction; a path across dense, tall blocks
loses more than one across parks; a low receiver in a built-up street loses more than its
average. This module learns that part from every link the store has seen, then lets the field
(wardriving) correct what it predicts for a handheld.

**Layer 1, every repeater and observer link.** The target is not a number to regress but the
link's own censored data: decoded SNRs, right-censored (saturated) readings, counted attempts
that failed, pairs that never decoded at all. For a link i with prior mean mu_i = m_i + F_i
(m_i the physical mean, F_i the learned residual) its marginal log likelihood

    l_i(mu) = log Int N(eta; mu, tau^2) p(data_i | eta) d eta

has, by Fisher's identity, the gradient (E[eta | data] - mu) / tau^2 and the curvature
-(1 - Var[eta | data] / tau^2) / tau^2: the posterior moments the radio model already knows
how to compute (radio._link_posterior / _link_moments / _silent_moments). Gradient-boosted
trees (ml.py) take Newton steps on the sum of l_i, so silent pairs and saturated links count
with exactly the weight their information carries, and a pair a building blocks (the blockage
mixture) only weighs by its open share. Posterior moments are recomputed every ``estep_every``
trees (an EM in which the M-step is a block of trees).

Features (FEATURES) are what a handheld's link has too, so the same trees score both: distance,
terrain diffraction at the link's heights, the receiver's antenna height, both nodes' effects,
buildings and trees at both ends and along the path (clutter.py), and each node's *sector
residual*: the shrunk mean residual of that node's other links leaving in the same 45-degree
direction (its antenna pattern and close obstructions, pooled over both roles since a link
fades the same both ways). A node's own effect enters, the other end's does not when it is a
device (unknown: 0).

Five folds grouped by unordered pair give out-of-fold predictions, with the node effects refit
without the held-out links (radio._Design.mstep) and sector residuals taken from the training
links only, so a link never helps predict itself. The shadowing left, tau_learned, maximises
the out-of-fold likelihood. The layer is applied only when the out-of-fold log likelihood per
link beats the physical model by ``min_gain`` nats.

The links are those of every day the store kept (store.link_days, one non-overlapping 24 h block
a day, ``compact_link``), each directed pair merged over its days (``merge_days``) and scored
against the current window's physical model (``history_baseline``). Trees and sector residuals
are refit once a day and kept in the store between runs.

**Layer 2, wardriving** (wardrive.py): the street handheld's offset, then a second, smaller
set of trees fitted on the TX pings themselves (each repeater within reach is an attempt, the
echo heard a success, its SNR a value), then a spatial correction of what is left, smoothed
over a few hundred metres. Each piece is applied only when it predicts held-out contributors'
days better (grouped folds), so it switches itself on as the field data grows.

Pure standard library, like the rest of the package.
"""
from __future__ import annotations

import hashlib
import math
import statistics
from collections import Counter, defaultdict

from . import ml
from .radio import _link_posterior, _silent_moments, Phi, p_open
from .terrain import REPEATER_HEIGHT_M, OBSERVER_HEIGHT_M

VERSION = 3
FEATURES = ("logd", "terrain_loss", "h_rx", "e_tx", "b_rx", "te_tx", "te_rx", "clh_tx", "clc_tx", "clh_rx", "clc_rx",
            "cl_cover", "cl_height", "near_tx", "near_rx")
SECTORS = 8
PATH_STEP_KM = 0.25
PATH_SAMPLES = 40
NEAR_KM = 1.0
CLAMP_DB = 15.0                  # a residual is never taken beyond this: trees extrapolate flat, but a
                                 # leaf fitted on a handful of links can still sum to tens of dB
GRID = 48
SQRT2PI = math.sqrt(2.0 * math.pi)
DEFAULTS = {
    "enabled": True,
    "folds": 5,
    "rounds": 150,
    "learning_rate": 0.08,
    "max_depth": 3,
    "min_child_weight": 4.0,
    "reg_lambda": 8.0,
    "subsample": 0.8,
    "colsample": 0.8,
    "early_stopping": 20,
    "estep_every": 10,
    "min_gain": 0.002,           # nats per link, out of fold, before the layer is applied
    "te_prior": 3.0,             # sector residuals shrink towards 0 with this much information weight
    "retrain_hours": 24.0,
    "history_days": None,        # days of link history the layer trains on (None: every day kept)
    "seed": 13,
}


# --------------------------------------------------------------------------- geometry
def local_xy(a, b) -> tuple[float, float]:
    """(east, north) km from a to b, the planner's equirectangular projection centred on a."""
    return ((b[1] - a[1]) * 111.32 * math.cos(math.radians(a[0])), (b[0] - a[0]) * 110.574)


def sector(a, b) -> int:
    """Compass sector (0 = north, clockwise, 45 degrees each) of b seen from a."""
    dx, dy = local_xy(a, b)
    deg = (math.atan2(dx, dy) * (180.0 / math.pi) + 360.0) % 360.0     # written as the JavaScript port computes it
    return int(math.floor((deg + 22.5) / 45.0)) % SECTORS


class Geo:
    """Buildings, trees and terrain around a link, as the features read them."""

    def __init__(self, terrain=None, clutter=None):
        self.terrain, self.clutter = terrain, clutter

    def end(self, p):
        cell = self.clutter.at(*p) if self.clutter is not None else None
        return (cell[0], cell[1]) if cell else (None, None)

    def path(self, a, b, d_km: float):
        """Mean clutter cover and height along the path, and obstruction (height x cover) within
        NEAR_KM of each end; None where the grid has no data."""
        if self.clutter is None:
            return None, None, None, None
        n = max(4, min(PATH_SAMPLES, int(math.ceil(d_km / PATH_STEP_KM))))
        cov = hts = 0.0
        k = 0
        na = nb = 0.0
        ka = kb = 0
        for i in range(1, n):
            t = i / n
            cell = self.clutter.at(a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
            if cell is None:
                continue
            h, c = cell
            cov += c
            hts += h
            k += 1
            if t * d_km <= NEAR_KM:
                na += h * c
                ka += 1
            if (1.0 - t) * d_km <= NEAR_KM:
                nb += h * c
                kb += 1
        if not k:
            return None, None, None, None
        return cov / k, hts / k, (na / ka if ka else None), (nb / kb if kb else None)

    def loss(self, a, b, d_km, ha, hb):
        if self.terrain is None:
            return None
        return self.terrain.loss(a, b, d_km, ha, hb)

    def row(self, a, b, d_km: float, *, h_rx: float, e_tx: float, b_rx: float, te_tx, te_rx, loss) -> list:
        """The feature row (FEATURES order) of the link a -> b."""
        clh_a, clc_a = self.end(a)
        clh_b, clc_b = self.end(b)
        cov, hts, near_a, near_b = self.path(a, b, d_km)
        return [math.log10(max(d_km, 0.05)), loss, h_rx, e_tx, b_rx, te_tx, te_rx, clh_a, clc_a, clh_b, clc_b,
                cov, hts, near_a, near_b]


# --------------------------------------------------------------------------- link likelihood
# ------------------------------------------------------------------ link history
DAY_SAMPLE = 40                  # SNR values kept per link and day
MERGED_SAMPLE = 60               # values per link once every day is merged
SILENT_ATT_CAP = 300.0           # failures of a pair that never decoded: beyond this they say nothing new


def _evenly(xs: list, k: int) -> list:
    """``k`` values spread evenly over ``xs`` (in their order), all of them when k >= len(xs)."""
    n = len(xs)
    if k >= n:
        return list(xs)
    if k <= 0:
        return []
    return [xs[int((q + 0.5) * n / k)] for q in range(k)]


def compact_link(L: dict) -> tuple:
    """A radio link (radio.RadioLinks.links) as a stored day row: (tx, rx, d, kinds, y, rc, n_y,
    n_rc, att, succ), with at most DAY_SAMPLE values. Past a few dozen readings the posterior of a
    link's mean is already far narrower than the shadowing spread: the sample loses nothing the
    learned layer uses, and the counts keep the attempt balance exact."""
    y, rc = L.get("y") or [], L.get("rc") or []
    ky = round(DAY_SAMPLE * len(y) / max(1, len(y) + len(rc)))
    return (L["tx"], L["rx"], L.get("d"), ",".join(L.get("kinds") or ()),
            "[" + ",".join(f"{v:.1f}" for v in _evenly(y, ky)) + "]",
            "[" + ",".join(f"{v:.1f}" for v in _evenly(rc, DAY_SAMPLE - ky)) + "]",
            len(y), len(rc), L.get("att"), L.get("succ"))


def merge_days(rows, cap: int = MERGED_SAMPLE) -> list[dict]:
    """Stored day rows (store.link_days) -> one radio link per directed pair over every day.

    Each day keeps a share of the ``cap`` values in proportion to its readings, and its attempts
    and successes are scaled by the share of its readings that were kept, so that the truncation
    term (decodes no attempt counted) and the failure term stay balanced day by day. Failures of
    days without a decode are scaled like the rest of the link, and capped for pairs that never
    decoded at all."""
    import json
    by: dict[tuple, list] = defaultdict(list)
    for r in rows:
        by[(r[1], r[2])].append(r)
    out = []
    for (tx, rx), days in by.items():
        total = sum(r[7] + r[8] for r in days)
        y, rc, kinds = [], [], set()
        att = succ = None
        d = None
        kept_total = 0
        silent_att = 0.0
        for r in days:
            _, _, _, dd, kd, ys, rcs, n_y, n_rc, a, sc = r
            d = dd if dd is not None else d
            kinds.update(k for k in kd.split(",") if k)
            n = n_y + n_rc
            if n == 0:
                if a:
                    silent_att += a
                    att = (att or 0.0)
                    succ = (succ or 0.0)
                continue
            quota = max(1, round(cap * n / total)) if total > cap else n
            ys, rcs = json.loads(ys), json.loads(rcs)
            qy = min(len(ys), round(quota * n_y / n))
            qr = min(len(rcs), quota - qy)
            if qy + qr < quota:
                qy = min(len(ys), quota - qr)
            y += _evenly(ys, qy)
            rc += _evenly(rcs, qr)
            kept = qy + qr
            kept_total += kept
            share = kept / n
            if a is not None:
                att = (att or 0.0) + a * share
                succ = (succ or 0.0) + (sc or 0) * share
        if silent_att:
            scale = kept_total / total if total else 1.0
            att += min(SILENT_ATT_CAP, silent_att * scale) if total else min(SILENT_ATT_CAP, silent_att)
        if not y and not rc and not att:
            continue
        out.append({"tx": tx, "rx": rx, "d": d, "y": y, "rc": rc, "att": att, "succ": succ,
                    "kinds": sorted(kinds) or ["attempts"], "days": len(days)})
    out.sort(key=lambda L: (L["tx"], L["rx"]))
    return out


def fast() -> bool:
    """The array path (learnfast.py): NumPy and XGBoost installed, and arrays not switched off."""
    from . import accel, learnfast
    return accel.backend() is not None and learnfast.available()


def history_baseline(model: dict, links: list[dict], sweeps: int = 3, max_d_km: float = 150.0) -> dict:
    """The physical baseline of the merged history links: the current window's radio model as it
    is (distance law, shadowing, blockage, detection, node effects), with effects refit on the
    history only for the nodes the window did not see, everything else held.

    Refitting the whole model on merged days does not work: a pair heard once in two weeks (a lift
    in propagation) becomes an open link, and the fit explains distance with blockage instead of
    path loss (exponent 3.15 on one day, 2.46 on three, 1.5, the bound, on sixteen). The trees
    must learn residuals of the very model coverage adds them to. Returns a model dict that
    ``fit`` accepts (``_state``, ``eta``, effects)."""
    from .radio import _Design, MIN_LINK_KM
    links = [L for L in links if L.get("d") is not None and MIN_LINK_KM <= L["d"] <= max_d_km
             and (L["y"] or L["rc"] or (L["att"] or 0) > 0)]
    mu, beta, tau, omega, c = model["mu"], model["beta"], model["tau"], model["omega"], model["c"]
    xc = [math.log10(max(L["d"], 0.3)) - model["xbar"] for L in links]
    losses = [L.get("terrain_loss_db") or 0.0 for L in links]
    tx, rx = [L["tx"] for L in links], [L["rx"] for L in links]
    s2e, s2b = model["sigma_tx"] ** 2, model["sigma_rx"] ** 2
    design = _Design(tx, rx, xc, losses, s2e, s2b)
    e, b = defaultdict(float, model["tx"]), defaultdict(float, model["rx"])
    new_tx = {t for t in design.tx_idx if t not in model["tx"]}
    new_rx = {r for r in design.rx_idx if r not in model["rx"]}
    stats = [link_stats(L) for L in links]
    rho = [model["rho"].get(r, 0.8) for r in rx]
    pi = [1.0 - p_open(model, L["d"]) for L in links]
    t2 = tau * tau
    post = []
    arrays = None
    if fast() and links:
        from .learnfast import Links
        arrays = Links(stats, rho, pi, omega, c)
    for it in range(sweeps + 1):
        m = [mu + e[tx[i]] + b[rx[i]] + beta * xc[i] - losses[i] for i in range(len(links))]
        if arrays is not None:
            post = list(zip(*(v.tolist() for v in arrays.posterior(m, tau))))
        else:
            post = [posterior(stats[i], m[i], tau, omega, c, rho[i], pi[i]) for i in range(len(links))]
        if it == sweeps or not (new_tx or new_rx):
            break
        eta, w = [p_[0] for p_ in post], [1.0 - p_[3] for p_ in post]
        for t_ in new_tx:
            ii = design.tx_idx[t_]
            e[t_] = sum(w[i] * (eta[i] + losses[i] - mu - b[rx[i]] - beta * xc[i]) for i in ii) / (sum(w[i] for i in ii) + t2 / s2e)
        for r_ in new_rx:
            ii = design.rx_idx[r_]
            b[r_] = sum(w[i] * (eta[i] + losses[i] - mu - e[tx[i]] - beta * xc[i]) for i in ii) / (sum(w[i] for i in ii) + t2 / s2b)
    eta = [p_[0] for p_ in post]
    out = {k: v for k, v in model.items() if k != "_state"}
    out.update(tx=dict(e), rx=dict(b), new_nodes=len(new_tx | new_rx),
               eta={(tx[i], rx[i]): (post[i][0], math.sqrt(max(post[i][1], 0.0)), post[i][3]) for i in range(len(links))})
    out["_state"] = {"design": design, "eta": eta, "w": [1.0 - p_[3] for p_ in post],
                     "measured": [not st["silent"] for st in stats]}
    return out


def link_stats(L: dict, d_km: float | None = None) -> dict:
    """What the likelihood of a link needs, in the radio model's terms (radio.RadioLinks.links)."""
    y, rc = L.get("y") or [], L.get("rc") or []
    att, succ = L.get("att"), L.get("succ")
    return {"y": y, "rc": rc, "att": att, "succ": succ, "_sy": sum(y), "syy": sum(v * v for v in y),
            "rcc": Counter(round(u, 1) for u in rc), "d": L.get("d") if d_km is None else d_km,
            "silent": not (y or rc or succ)}


def posterior(S: dict, mu: float, tau: float, omega: float, c: float, rho: float, pi_block: float):
    """(E[eta], Var[eta], log marginal likelihood, P(blocked)) of a link under N(mu, tau^2).

    Same likelihood terms as radio._link_posterior: exact values, right-censored values, the
    truncation of decodes nobody counted, the failures of counted attempts. A silent pair is a
    mixture: blocked (probability pi_block, likelihood 1) or open."""
    n = len(S["y"])
    att, succ = S["att"] or 0, S["succ"] or 0
    k_tr = n + len(S["rc"]) - succ
    f = max(att - succ, 0)
    if S["silent"] and f:
        got = _silent_moments(f, mu, tau, omega, c, rho)
        if got is not None:
            Z, E, V = got
            lz = math.log(max(Z, 1e-300))
            open_w = (1.0 - pi_block) * Z
            tot = pi_block + open_w
            return E, V, math.log(max(tot, 1e-300)), (pi_block / tot if tot > 0 else 1.0)
    mode, var = _link_posterior(S, mu, tau, omega, c, rho)
    sd = math.sqrt(max(min(var, tau * tau), 1e-4))
    lo, hi = min(mode, mu) - 6.0 * sd, max(mode, mu) + 6.0 * sd
    if S["silent"]:
        lo, hi = mu - 6.0 * tau, mu + 6.0 * tau
    step = (hi - lo) / (GRID - 1)
    w2 = omega * omega
    norm_y = -n * math.log(omega * SQRT2PI)
    logs = []
    for k in range(GRID):
        eta = lo + k * step
        lp = -0.5 * ((eta - mu) / tau) ** 2 - math.log(tau * SQRT2PI)
        if n:
            lp += norm_y - (S["syy"] - 2.0 * S["_sy"] * eta + n * eta * eta) / (2.0 * w2)
        for u, cnt in S["rcc"].items():
            lp += cnt * math.log(max(Phi((eta - u) / omega), 1e-300))
        if k_tr or f:
            P = Phi((eta - c) / omega)
            if k_tr:
                lp -= k_tr * math.log(max(P, 1e-300))
            if f:
                lp += f * math.log(max(1.0 - rho * P, 1e-300))
        logs.append(lp)
    top = max(logs)
    ws = [math.exp(v - top) for v in logs]
    z = sum(ws)
    E = sum(w * (lo + k * step) for k, w in enumerate(ws)) / z
    V = sum(w * (lo + k * step - E) ** 2 for k, w in enumerate(ws)) / z + step * step / 12.0
    lz = top + math.log(z * step)
    if S["silent"]:
        Z = math.exp(min(lz, 0.0))
        tot = pi_block + (1.0 - pi_block) * Z
        return E, V, math.log(max(tot, 1e-300)), (pi_block / tot if tot > 0 else 1.0)
    return E, V, math.log(max(1.0 - pi_block, 1e-300)) + lz, 0.0


def _golden(f, lo, hi, tol=0.01):
    g = (math.sqrt(5) - 1) / 2
    a, b = lo, hi
    c, d = b - g * (b - a), a + g * (b - a)
    fc, fd = f(c), f(d)
    while b - a > tol:
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - g * (b - a)
            fc = f(c)
        else:
            a, c, fc = c, d, fd
            d = a + g * (b - a)
            fd = f(d)
    return (a + b) / 2


class Problem:
    """Links, their physical means and feature rows, and the boosting objective on them."""

    def __init__(self, stats, m, rows, rho, pi, model):
        self.stats, self.m, self.rows, self.rho, self.pi = stats, m, rows, rho, pi
        self.tau, self.omega, self.c = model["tau"], model["omega"], model["c"]

    def score(self, idx, F, tau=None) -> float:
        tau = self.tau if tau is None else tau
        return sum(posterior(self.stats[i], self.m[i] + F[k], tau, self.omega, self.c, self.rho[i], self.pi[i])[2]
                   for k, i in enumerate(idx))

    def objective(self, idx, every: int):
        """F -> (g, h) for ml.fit on the rows ``idx``: Newton steps on the summed marginal log
        likelihood, posterior moments refreshed every ``every`` calls (linearised in between)."""
        state = {"calls": 0, "F0": None, "g0": None, "h0": None}
        t2 = self.tau * self.tau

        def fn(F):
            if state["calls"] % every == 0:
                g0, h0 = [], []
                for k, i in enumerate(idx):
                    E, V, _, r = posterior(self.stats[i], self.m[i] + F[k], self.tau, self.omega, self.c, self.rho[i], self.pi[i])
                    o = 1.0 - r
                    g0.append(-o * (E - self.m[i] - F[k]))
                    h0.append(max(0.02, o * (1.0 - V / t2)))
                state.update(F0=list(F), g0=g0, h0=h0)
            state["calls"] += 1
            F0, g0, h0 = state["F0"], state["g0"], state["h0"]
            return [g + h * (f - f0) for g, h, f, f0 in zip(g0, h0, F, F0)], h0
        return fn


def sector_residuals(keys, sectors, resid, weight, prior: float, leave_out=None) -> tuple[dict, list]:
    """Shrunk mean residual per (node, sector), both roles pooled: ({(node, sector): value},
    per-row (te_tx, te_rx) with the row's own link left out when ``leave_out`` holds it)."""
    acc = defaultdict(lambda: [0.0, 0.0])
    for (tx, rx), (st, sr), r, w in zip(keys, sectors, resid, weight):
        if w <= 0 or r is None:
            continue
        for key in ((tx, st), (rx, sr)):
            a = acc[key]
            a[0] += w * r
            a[1] += w
    table = {k: s / (w + prior) for k, (s, w) in acc.items() if w > 0}
    per_row = []
    for i, ((tx, rx), (st, sr)) in enumerate(zip(keys, sectors)):
        out = []
        for key in ((tx, st), (rx, sr)):
            s, w = acc.get(key, (0.0, 0.0))
            if leave_out is not None and i in leave_out and weight[i] > 0 and resid[i] is not None:
                s, w = s - weight[i] * resid[i], w - weight[i]
            out.append(s / (w + prior) if w > 1e-9 else None)
        per_row.append(tuple(out))
    return table, per_row


def _fold(key: str, k: int) -> int:
    return int.from_bytes(hashlib.blake2s(key.encode(), digest_size=4).digest(), "big") % k


def link_rx_height(kinds) -> float:
    return OBSERVER_HEIGHT_M if list(kinds) in (["obs"], ["attempts"]) else REPEATER_HEIGHT_M


def fit(model: dict, links: list[dict], locs: dict, geo: Geo, cfg: dict | None = None, prior: dict | None = None) -> dict:
    """Layer 1: boosted residuals on the radio model's links (see the module docstring).

    ``links`` are the radio model's (radio.RadioLinks.links, with terrain_loss_db), ``locs``
    {pk: (lat, lon)}. ``prior``: an earlier fit's payload; its trees are kept (not refit) unless
    it is older than ``retrain_hours``, and only the sector residuals are updated. Returns the
    report payload; ``applied`` says whether coverage and the planner use it."""
    use_fast = fast()
    if use_fast:
        from . import learnfast as LF
    o = {**DEFAULTS, **(LF.XGB_DEFAULTS if use_fast else {}), **(cfg or {})}
    if not o["enabled"]:
        return {"ok": False, "reason": "disabled"}
    if not model.get("ok") or "_state" not in model:
        return {"ok": False, "reason": "no-radio-model"}
    st = model["_state"]
    design = st["design"]
    by_key = {(L["tx"], L["rx"]): L for L in links}
    idx_all = [i for i in range(design.n) if (design.tx[i], design.rx[i]) in by_key
               and locs.get(design.tx[i]) and locs.get(design.rx[i])]
    if len(idx_all) < 40 or sum(1 for i in idx_all if st["measured"][i]) < 20:
        return {"ok": False, "reason": "not-enough-links", "n_links": len(idx_all)}
    tau = model["tau"]
    keys = [(design.tx[i], design.rx[i]) for i in idx_all]
    L_ = [by_key[k] for k in keys]
    stats = [link_stats(L) for L in L_]
    rho = [model["rho"].get(k[1], 0.8) for k in keys]
    pi = [1.0 - p_open(model, L["d"]) for L in L_]
    secs = [(sector(locs[tx], locs[rx]), sector(locs[rx], locs[tx])) for tx, rx in keys]
    eta_post = [model["eta"][k] for k in keys]
    n = len(idx_all)
    if use_fast:
        arrays = LF.Links(stats, rho, pi, model["omega"], model["c"])
        problem = lambda m_: LF.Problem(arrays, m_, model)
        boost = LF.boost
        predict = lambda gb_, rows: [float(v) for v in LF.predict(gb_, rows)] if rows else []
    else:
        problem = lambda m_: Problem(stats, m_, None, rho, pi, model)
        boost = ml.fit
        predict = lambda gb_, rows: [gb_.predict(r) for r in rows]

    def physical_means(e, b, mu, beta):
        return [mu + e.get(design.tx[i], 0.0) + b.get(design.rx[i], 0.0) + beta * design.xc[i] - design.losses[i]
                for i in idx_all]

    def rows_for(e, b, te):
        out = []
        for k, (tx, rx) in enumerate(keys):
            L = L_[k]
            out.append(geo.row(locs[tx], locs[rx], L["d"], h_rx=link_rx_height(L["kinds"]), e_tx=e.get(tx, 0.0),
                               b_rx=b.get(rx, 0.0), te_tx=te[k][0], te_rx=te[k][1], loss=L.get("terrain_loss_db")))
        return out

    # cached geometry: the feature columns that do not depend on the fold
    geo_rows = rows_for({}, {}, [(None, None)] * n)

    def with_effects(e, b, te):
        out = []
        for k, (tx, rx) in enumerate(keys):
            r = list(geo_rows[k])
            r[3], r[4], r[5], r[6] = e.get(tx, 0.0), b.get(rx, 0.0), te[k][0], te[k][1]
            out.append(r)
        return out

    def info_weight(k):
        _, sd, resp = eta_post[k]
        return (1.0 - resp) * max(0.0, 1.0 - sd * sd / (tau * tau))

    wts = [info_weight(k) for k in range(n)]
    params = dict(n_rounds=int(o["rounds"]), learning_rate=float(o["learning_rate"]), max_depth=int(o["max_depth"]),
                  min_child_weight=float(o["min_child_weight"]), reg_lambda=float(o["reg_lambda"]),
                  subsample=float(o["subsample"]), colsample=float(o["colsample"]), seed=int(o["seed"]))
    if use_fast:
        params["max_bin"] = int(o.get("max_bin", 64))
    full_e, full_b = dict(model["tx"]), dict(model["rx"])
    m_full = physical_means(full_e, full_b, model["mu"], model["beta"])
    resid_full = [eta_post[k][0] - m_full[k] for k in range(n)]

    # ---------------------------------------------------------------- refit or reuse the trees
    fresh = not (isinstance(prior, dict) and prior.get("version") == VERSION and prior.get("trees")
                 and prior.get("features") == list(FEATURES))
    cv = prior.get("cv") if not fresh else None
    rounds = prior.get("rounds") if not fresh else None
    if fresh:
        folds = [_fold("|".join(sorted(k)), int(o["folds"])) for k in keys]
        oof = [0.0] * n
        m_oof = [0.0] * n
        best_rounds = []
        imp = defaultdict(float)
        for f in range(int(o["folds"])):
            tr = [k for k in range(n) if folds[k] != f]
            te_ = [k for k in range(n) if folds[k] == f]
            if not te_ or len(tr) < 20:
                continue
            e, b = defaultdict(float, full_e), defaultdict(float, full_b)
            tr_design = [idx_all[k] for k in tr]
            mu_f, beta_f = design.mstep(st["eta"], st["w"], 4, tau, model["mu"], model["beta"], e, b, idx=tr_design)
            for t_ in set(design.tx[i] for i in idx_all) - {design.tx[i] for i in tr_design}:
                e[t_] = 0.0
            for r_ in set(design.rx[i] for i in idx_all) - {design.rx[i] for i in tr_design}:
                b[r_] = 0.0
            m_f = physical_means(e, b, mu_f, beta_f)
            resid = [eta_post[k][0] - m_f[k] if folds[k] != f else None for k in range(n)]
            _, te = sector_residuals(keys, secs, resid, wts, float(o["te_prior"]), leave_out=set(tr))
            X = with_effects(e, b, te)
            # inner split for early stopping, by pair as well
            inner = [k for k in tr if _fold("v|" + "|".join(sorted(keys[k])), 6) == 0]
            fit_rows = [k for k in tr if _fold("v|" + "|".join(sorted(keys[k])), 6) != 0]
            prob = problem(m_f)
            gb = boost([X[k] for k in fit_rows], prob.objective(fit_rows, int(o["estep_every"])), features=list(FEATURES),
                       X_val=[X[k] for k in inner], val_loss=lambda Fv, rows_=inner, p_=prob: -p_.score(rows_, Fv),
                       early_stopping=int(o["early_stopping"]), **params)
            best_rounds.append(len(gb.trees))
            for name, g in gb.gain.items():
                imp[name] += g
            for k, v in zip(te_, predict(gb, [X[k] for k in te_])):
                oof[k] = v
                m_oof[k] = m_f[k]
        cvp = problem(m_oof)
        every = list(range(n))
        oof = [max(-CLAMP_DB, min(CLAMP_DB, v)) for v in oof]
        # both sides get their best shadowing spread on the same Gaussian likelihood: the radio
        # model's tau is the scale of a Student-t, and comparing against it would credit the trees
        # with what a wider Gaussian alone explains
        tau_p = _golden(lambda t: -cvp.score(every, [0.0] * n, t), max(1.0, 0.5 * tau), tau * 2.0, 0.02)
        ll_phys = cvp.score(every, [0.0] * n, tau_p)
        # calibration slope: out of fold, trees fitted on 4/5 of the links overshoot (a residual of
        # 6 dB in sample is worth less on a link they never saw). kappa scales every leaf, with the
        # shadowing spread refit at each kappa; spread on top of an unchanged tau would otherwise
        # inflate the best link per sector, and coverage with it
        def best_tau(kp):
            F = [kp * v for v in oof]
            t = _golden(lambda t_: -cvp.score(every, F, t_), max(1.0, 0.4 * tau), tau * 2.0, 0.05)
            return t, cvp.score(every, F, t)
        kappa = _golden(lambda kp: -best_tau(kp)[1], 0.0, 1.5, 0.02)
        tau_l, ll_learn = best_tau(kappa)
        oof = [kappa * v for v in oof]
        heard = [k for k in range(n) if stats[k]["y"]]
        rmse = lambda F: math.sqrt(statistics.fmean((statistics.fmean(stats[k]["y"]) - m_oof[k] - F[k]) ** 2 for k in heard)) if heard else None
        rounds = max(5, int(statistics.median(best_rounds))) if best_rounds else 0
        tot = sum(imp.values()) or 1.0
        cv = {"folds": int(o["folds"]), "n_links": n, "n_heard": len(heard), "physical_ll": round(ll_phys, 1),
              "learned_ll": round(ll_learn, 1), "gain_per_link": round((ll_learn - ll_phys) / n, 4),
              "tau_model": round(tau, 2), "tau_physical": round(tau_p, 2), "tau_learned": round(tau_l, 2),
              "tau_ratio": round(tau_l / tau_p, 4), "kappa": round(kappa, 3),
              "rmse_heard_physical": round(rmse([0.0] * n), 2) if heard else None,
              "rmse_heard_learned": round(rmse(oof), 2) if heard else None,
              "rounds": best_rounds, "importance": [[k, round(v / tot, 3)] for k, v in sorted(imp.items(), key=lambda kv: -kv[1])]}
    # ---------------------------------------------------------------- final model on every link
    table, te_full = sector_residuals(keys, secs, resid_full, wts, float(o["te_prior"]), leave_out=set(range(n)))
    X_full = with_effects(full_e, full_b, te_full)
    if fresh:
        prob = problem(m_full)
        gb = boost(X_full, prob.objective(list(range(n)), int(o["estep_every"])), features=list(FEATURES),
                   **{**params, "n_rounds": rounds}) if rounds else ml.GBDT(list(FEATURES))
        kappa = cv["kappa"] if cv else 1.0
        gb.base *= kappa
        for t in gb.trees:
            t.value = [kappa * v for v in t.value]
        trees = gb.to_json()
    else:
        trees = prior["trees"]
        gb = ml.GBDT.from_json(trees)
    te_table = defaultdict(lambda: [None] * SECTORS)
    for (pk, s), v in table.items():
        te_table[pk][s] = round(v, 2)
    applied = bool(cv and cv["gain_per_link"] >= float(o["min_gain"]))
    in_sample = [max(-CLAMP_DB, min(CLAMP_DB, v)) for v in predict(gb, X_full)]
    spread = statistics.pstdev(in_sample) if len(in_sample) > 1 else 0.0
    return {
        "ok": True, "version": VERSION, "applied": applied,
        "reason": "applied" if applied else "no-gain",
        "trained": None if fresh else prior.get("trained"), "fresh": fresh,
        # the shadowing left once the residual is known: the trees split the radio model's spread
        # into a part they predict and a part they do not, and the two add up (total variance) to
        # what the model had, tau^2 = spread^2 + tau_left^2. Kept at half of tau at least
        "tau": round(math.sqrt(max(0.25 * tau * tau, tau * tau - spread * spread)), 3), "features": list(FEATURES),
        "rounds": rounds,
        "trees": trees, "te": dict(te_table), "cv": cv, "max_up": round(min(CLAMP_DB, max(0.0, max_gain(gb))), 2),
        "spread_in_sample": round(spread, 2),
        "n_links": n, "n_heard": sum(1 for s in stats if not s["silent"]),
        "engine": ("xgboost-" + LF._device()) if use_fast else "python",
    }


def max_gain(gb: ml.GBDT) -> float:
    """The largest residual the trees can output (bounds the reach cut-off distance)."""
    return gb.base + sum(max(t.value[k] for k in range(len(t.feature)) if t.feature[k] < 0) for t in gb.trees)


class Learned:
    """A published layer-1 payload, ready to score device links (coverage, wardrive, API)."""

    def __init__(self, payload: dict | None):
        p = payload or {}
        self.applied = bool(p.get("ok") and p.get("applied") and p.get("trees"))
        self.payload = p
        self.gb = ml.GBDT.from_json(p["trees"]) if self.applied else None
        self.tau = float(p.get("tau") or 0.0)
        self.te = p.get("te") or {}
        self.max_up = max(0.0, float(p.get("max_up") or 0.0))
        # device links (a handheld at 1.5 m) lie outside every training link's heights: their mean
        # residual is not identified, only how it varies from place to place. coverage.build
        # centres it on the region (the street offset, fitted on wardriving, sets the level)
        self.shift = float(p.get("device_shift") or 0.0)

    def te_of(self, pk, s):
        v = self.te.get(pk)
        return v[s] if v else None

    def device_residual(self, geo: Geo, dev, node, pk: str, d_km: float, *, h_dev: float, e_node: float, loss) -> float:
        """Residual dB of the link node -> device (both directions share it), 0 when not applied."""
        if not self.applied:
            return 0.0
        row = geo.row(node, dev, d_km, h_rx=h_dev, e_tx=e_node, b_rx=0.0, te_tx=self.te_of(pk, sector(node, dev)), te_rx=None,
                      loss=loss)
        return max(-CLAMP_DB, min(CLAMP_DB, self.gb.predict(row) + self.shift))
