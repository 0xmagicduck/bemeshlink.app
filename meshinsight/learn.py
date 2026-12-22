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
from .radio import SQRT2, _link_posterior, _silent_moments, mean_snr, p_open
from .terrain import HANDHELD_HEIGHT_M, REPEATER_HEIGHT_M, OBSERVER_HEIGHT_M

VERSION = 9                      # 9: street links without the discoveries of success-only uploads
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
SHADOW_NU = 4.0                  # Student-t degrees of freedom of a heard link's shadowing (radio.NU)
SCALE_NODES = 8                  # scales of the t as a mixture of Gaussians (scale_nodes)
SCALE_LO, SCALE_HI = 0.004, 6.0  # precision range: spread from 0.4 to 16 times tau
_SCALES: dict = {}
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
    "device_level_prior": 15.0,  # dB: spread of each device class's level around the assumed street offset
    "device_block_km": 1.5,      # device links fall in folds by square (one drive spans several)
    "street_bags": 1,            # street ensembles averaged over seeds; 3 and 5 gained nothing on
                                 # 2026-12-06 -> 07 held out, and every bag adds trees to each map
    "retrain_device_growth": 0.2,  # retrain early once the device links grew by this share
    "retrain_drift_db": 3.0,     # retrain early once the physics under the street links moved this much (street_drift)
    "retrain_min_hours": 6.0,    # but never twice within this many hours for drift alone
    "shadow_nu": SHADOW_NU,      # Student-t shadowing of heard links (None: Gaussian, as before 2.22)
    "position_sd_km": None,      # km: spread of a declared node position, to weigh repeater links by position_trust
                                 # (0.3 is a typical value). Off by default: on simulated meshes with 400 m position
                                 # errors it did not beat equal weights out of fold (a node's error is shared by all
                                 # its links, which the sector residuals and localization.py already absorb)
    "street_effect_grid": (3.0, 6.0, 10.0),  # dB: prior spreads of the repeaters' street effects tried on held-out
                                 # squares (street_levels); empty or None: no street effects, as before 2.54
    "remote": None,              # "modal": train in a Modal container (remote.py), locally when it fails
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
    decoded at all. Relay days (decodes counted in the flood trees, no value) keep their attempts
    and decodes whole."""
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
                    att = (att or 0.0)
                    succ = (succ or 0.0)
                    if sc:                 # a relay day: decodes without values
                        att += a
                        succ += sc
                    else:
                        silent_att += a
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
            if total or succ:
                att += min(SILENT_ATT_CAP, silent_att * scale) if total else silent_att
            else:
                att += min(SILENT_ATT_CAP, silent_att)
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


def history_baseline(model: dict, links: list[dict], sweeps: int = 3, max_d_km: float = 150.0, *,
                     nu: float | None = SHADOW_NU, bw_khz: float | None = None) -> dict:
    """The physical baseline of the merged history links: the current window's radio model as it
    is (distance law, shadowing, blockage, detection, node effects), with effects refit on the
    history only for the nodes the window did not see, everything else held.

    Refitting the whole model on merged days does not work: a pair heard once in two weeks (a lift
    in propagation) becomes an open link, and the fit explains distance with blockage instead of
    path loss (exponent 3.15 on one day, 2.46 on three, 1.5, the bound, on sixteen). The trees
    must learn residuals of the very model coverage adds them to. Returns a model dict that
    ``fit`` accepts (``_state``, ``eta``, effects).

    With ``bw_khz``, a link whose median SNR (its censored values when it has no other) lies above
    what free space allows at its distance (radio.snr_ceiling + PLAUSIBLE_MARGIN_DB) is left out,
    as radio.fit leaves it out of the window: the history used to keep them (a 60 dB SNR at 22 km,
    pinned readings at 98 km). With ``nu``, heard links have Student-t shadowing (``posterior``)
    and weigh on the node effects with radio.fit's t weight (nu + 1) / (nu + residual^2 / tau^2)."""
    from .radio import _Design, MIN_LINK_KM, PLAUSIBLE_MARGIN_DB, snr_ceiling
    links = [L for L in links if L.get("d") is not None and MIN_LINK_KM <= L["d"] <= max_d_km
             and (L["y"] or L["rc"] or (L["att"] or 0) > 0)]
    implausible = 0
    if bw_khz:
        keep = []
        for L in links:
            vals = L["y"] or L["rc"]
            if vals and statistics.median(vals) > snr_ceiling(L["d"], bw_khz) + PLAUSIBLE_MARGIN_DB:
                implausible += 1
            else:
                keep.append(L)
        links = keep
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
    pi = [1.0 - p_open(model, L["d"], "relay" in L["kinds"]) for L in links]
    t2 = tau * tau
    post = []
    arrays = None
    if fast() and links:
        from .learnfast import Links
        arrays = Links(stats, rho, pi, omega, c, nu=nu)

    def weights(m):
        if nu is None:
            return [1.0 - p_[3] for p_ in post]
        return [(1.0 - p_[3]) * ((nu + 1.0) / (nu + ((p_[0] - m[i]) ** 2 + p_[1]) / t2) if not stats[i]["silent"] else 1.0)
                for i, p_ in enumerate(post)]
    for it in range(sweeps + 1):
        m = [mu + e[tx[i]] + b[rx[i]] + beta * xc[i] - losses[i] for i in range(len(links))]
        if arrays is not None:
            post = list(zip(*(v.tolist() for v in arrays.posterior(m, tau))))
        else:
            post = [posterior(stats[i], m[i], tau, omega, c, rho[i], pi[i], nu) for i in range(len(links))]
        if it == sweeps or not (new_tx or new_rx):
            break
        eta, w = [p_[0] for p_ in post], weights(m)
        for t_ in new_tx:
            ii = design.tx_idx[t_]
            e[t_] = sum(w[i] * (eta[i] + losses[i] - mu - b[rx[i]] - beta * xc[i]) for i in ii) / (sum(w[i] for i in ii) + t2 / s2e)
        for r_ in new_rx:
            ii = design.rx_idx[r_]
            b[r_] = sum(w[i] * (eta[i] + losses[i] - mu - e[tx[i]] - beta * xc[i]) for i in ii) / (sum(w[i] for i in ii) + t2 / s2b)
    eta = [p_[0] for p_ in post]
    out = {k: v for k, v in model.items() if k != "_state"}
    out.update(tx=dict(e), rx=dict(b), new_nodes=len(new_tx | new_rx), implausible=implausible,
               eta={(tx[i], rx[i]): (post[i][0], math.sqrt(max(post[i][1], 0.0)), post[i][3]) for i in range(len(links))})
    m = [mu + e[tx[i]] + b[rx[i]] + beta * xc[i] - losses[i] for i in range(len(links))]
    out["_state"] = {"design": design, "eta": eta, "w": weights(m),
                     "measured": [not st["silent"] for st in stats]}
    return out


def link_stats(L: dict, d_km: float | None = None) -> dict:
    """What the likelihood of a link needs, in the radio model's terms (radio.RadioLinks.links)."""
    y, rc = L.get("y") or [], L.get("rc") or []
    att, succ = L.get("att"), L.get("succ")
    return {"y": y, "rc": rc, "att": att, "succ": succ, "_sy": sum(y), "syy": sum(v * v for v in y),
            "rcc": Counter(round(u, 1) for u in rc), "d": L.get("d") if d_km is None else d_km,
            "silent": not (y or rc or succ)}


def scale_nodes(nu: float, k: int | None = None) -> tuple[tuple, tuple]:
    """(lambda_j, w_j) with t_nu(0, tau^2) = sum_j w_j N(0, tau^2 / lambda_j): the Gamma(nu/2, nu/2)
    precision scale integrated by the trapezoid rule in log lambda over [SCALE_LO, SCALE_HI].

    In log lambda the integrand of a link's marginal is smooth, so a few nodes are enough: 8 nodes
    are within 1 nat of 48 over two weeks of Brussels links. Gauss-Laguerre nodes in lambda itself
    miss the small precisions that carry the tail (93 nats off with 6 nodes, 19 with 12)."""
    k = SCALE_NODES if k is None else int(k)
    key = (float(nu), k, SCALE_LO, SCALE_HI)
    got = _SCALES.get(key)
    if got is None:
        a = nu / 2.0
        z0, z1 = math.log(SCALE_LO), math.log(SCALE_HI)
        zs = [z0 + j * (z1 - z0) / (k - 1) for j in range(k)]
        lw = [a * math.log(a) - math.lgamma(a) + a * z - a * math.exp(z) for z in zs]
        top = max(lw)
        ws = [math.exp(v - top) for v in lw]
        s = sum(ws)
        got = _SCALES[key] = (tuple(math.exp(z) for z in zs), tuple(w / s for w in ws))
    return got


def posterior(S: dict, mu: float, tau: float, omega: float, c: float, rho: float, pi_block: float, nu: float | None = None):
    """(E[eta], Var[eta], log marginal likelihood, P(blocked), G, H) of a link with prior mean mu.

    G and H are the open link's score and information in units of tau^2: d log Z / d mu =
    (1 - P(blocked)) G / tau^2, and H / tau^2 the curvature the boosting steps use (always positive).

    Silent pairs, and every link when ``nu`` is None, have a Gaussian prior N(mu, tau^2):
    G = E - mu, H = 1 - Var / tau^2. Links with data have, with ``nu``, a Student-t prior t_nu(mu,
    tau^2) as in radio.fit: a mis-resolved hop or a position off by kilometres makes a link 40 to 100
    dB above anything its distance allows, and under a Gaussian prior those few links set the
    shadowing spread (14-15 dB best Gaussian spread held out, against 7.5-8 for the t of radio.fit)
    and pull the trees. The t is a scale mixture of Gaussians (scale_nodes): G = sum_j r_j lambda_j
    (E_j - mu) with r_j the posterior weight of scale j, H = sum_j r_j lambda_j (1 - lambda_j V_j /
    tau^2) (the information without the between-scales variance, which can make it negative)."""
    if nu is None or S["silent"]:
        E, V, lz, R = _gauss_posterior(S, mu, tau, omega, c, rho, pi_block)
        return E, V, lz, R, E - mu, 1.0 - V / (tau * tau)
    lams, ws = scale_nodes(nu)
    parts = []
    for lam, w in zip(lams, ws):
        E, V, lz, _ = _gauss_posterior(S, mu, tau / math.sqrt(lam), omega, c, rho, pi_block)
        parts.append((math.log(w) + lz, lam, E, V))
    top = max(p[0] for p in parts)
    rs = [math.exp(p[0] - top) for p in parts]
    tot = sum(rs)
    rs = [r / tot for r in rs]
    E = sum(r * p[2] for r, p in zip(rs, parts))
    V = max(sum(r * (p[3] + p[2] * p[2]) for r, p in zip(rs, parts)) - E * E, 0.0)
    t2 = tau * tau
    G = sum(r * p[1] * (p[2] - mu) for r, p in zip(rs, parts))
    H = sum(r * p[1] * (1.0 - p[1] * p[3] / t2) for r, p in zip(rs, parts))
    return E, V, top + math.log(tot), 0.0, G, H


def _gauss_posterior(S: dict, mu: float, tau: float, omega: float, c: float, rho: float, pi_block: float):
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
    # the hot loop of the pure Python layer: constants hoisted and Phi inlined, same arithmetic
    log, erfc = math.log, math.erfc
    two_w2 = 2.0 * omega * omega
    norm_y = -n * log(omega * SQRT2PI)
    lt = log(tau * SQRT2PI)
    syy, sy = S["syy"], S["_sy"]
    rcc = list(S["rcc"].items())
    etas = [lo + k * step for k in range(GRID)]
    logs = []
    for eta in etas:
        lp = -0.5 * ((eta - mu) / tau) ** 2 - lt
        if n:
            lp += norm_y - (syy - 2.0 * sy * eta + n * eta * eta) / two_w2
        for u, cnt in rcc:
            lp += cnt * log(max(0.5 * erfc(-((eta - u) / omega) / SQRT2), 1e-300))
        if k_tr or f:
            P = 0.5 * erfc(-((eta - c) / omega) / SQRT2)
            if k_tr:
                lp -= k_tr * log(max(P, 1e-300))
            if f:
                lp += f * log(max(1.0 - rho * P, 1e-300))
        logs.append(lp)
    top = max(logs)
    exp = math.exp
    ws = [exp(v - top) for v in logs]
    z = sum(ws)
    E = sum(w * eta for w, eta in zip(ws, etas)) / z
    V = sum(w * (eta - E) ** 2 for w, eta in zip(ws, etas)) / z + step * step / 12.0
    lz = top + log(z * step)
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


def position_trust(d_km: float, sd_a: float, sd_b: float, beta: float, tau: float) -> float:
    """How much a repeater link's likelihood can be trusted given how well both ends are placed.

    A node's position is the one its owner declared (often rounded, sometimes a neighbourhood
    away) unless localization.py moved it. An error of sd km at each end moves log10(d) by about
    sqrt(sd_a^2 + sd_b^2) / (d ln 10), and the link's mean by |beta| times that: 5 dB on a 1 km
    link with 300 m errors, 20 dB on a 300 m one, nothing on a 10 km one. Errors in the regressor
    flatten the distance law and inflate the shadowing a model fits on them. The link keeps the
    share tau^2 / (tau^2 + v) of its weight (v that variance), as weighted least squares weighs a
    measurement by its precision: short links between approximate positions barely steer the trees,
    long ones count in full."""
    x = max(d_km, 0.3) * math.log(10.0)
    v = beta * beta * (sd_a * sd_a + sd_b * sd_b) / (x * x)
    return tau * tau / (tau * tau + v)


class Problem:
    """Links, their physical means and feature rows, and the boosting objective on them."""

    def __init__(self, stats, m, rows, rho, pi, model, nu: float | None = None):
        self.stats, self.m, self.rows, self.rho, self.pi = stats, m, rows, rho, pi
        self.tau, self.omega, self.c = model["tau"], model["omega"], model["c"]
        self.nu = nu

    def score(self, idx, F, tau=None) -> float:
        tau = self.tau if tau is None else tau
        return sum(posterior(self.stats[i], self.m[i] + F[k], tau, self.omega, self.c, self.rho[i], self.pi[i], self.nu)[2]
                   for k, i in enumerate(idx))

    def objective(self, idx, every: int, weights=None):
        """F -> (g, h) for ml.fit on the rows ``idx``: Newton steps on the summed marginal log
        likelihood, posterior moments refreshed every ``every`` calls (linearised in between).
        ``weights`` (aligned with ``idx``): each link's log likelihood counts that much (position_trust)."""
        state = {"calls": 0, "F0": None, "g0": None, "h0": None}

        def fn(F):
            if state["calls"] % every == 0:
                g0, h0 = [], []
                for k, i in enumerate(idx):
                    _, _, _, r, G, H = posterior(self.stats[i], self.m[i] + F[k], self.tau, self.omega, self.c, self.rho[i],
                                                 self.pi[i], self.nu)
                    o = 1.0 - r
                    w = 1.0 if weights is None else weights[k]
                    g0.append(-w * o * G)
                    h0.append(w * max(0.02, o * H))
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


def _auc(stats, m, F, idx) -> float | None:
    """Ranking of the counted pairs ``idx`` by m + F: the probability that a pair that decoded at
    least once ranks above a pair that never did (ties count half). Independent of the shadowing
    spread, unlike the likelihood: what the coverage maps need to get right."""
    pts = sorted((m[k] + F[k], 0 if stats[k]["silent"] else 1) for k in idx)
    n1 = sum(y for _, y in pts)
    n0 = len(pts) - n1
    if not n1 or not n0:
        return None
    rank_sum, i = 0.0, 0
    while i < len(pts):
        j = i
        while j + 1 < len(pts) and pts[j + 1][0] == pts[i][0]:
            j += 1
        mid = (i + j) / 2.0 + 1.0
        rank_sum += mid * sum(pts[q][1] for q in range(i, j + 1))
        i = j + 1
    return round((rank_sum - n1 * (n1 + 1) / 2.0) / (n1 * n0), 4)


def _rmse(stats, m, F, heard):
    """RMS error (dB) of the mean SNR of the heard links ``heard`` against m + F."""
    if not heard:
        return None
    return round(math.sqrt(statistics.fmean((statistics.fmean(stats[k]["y"]) - m[k] - F[k]) ** 2 for k in heard)), 2)


STREET_GATE_M = (HANDHELD_HEIGHT_M + OBSERVER_HEIGHT_M) / 2     # h_rx below this: a device in the street


def gated(tree: "ml.Tree | None", value: float = 0.0) -> "ml.Tree":
    """``tree`` (or a constant ``value``) for the rows whose receiver height is below
    STREET_GATE_M, 0 for every other row: a new root on h_rx, missing heights going to 0."""
    j = FEATURES.index("h_rx")
    t = ml.Tree()
    if tree is None:
        t.feature, t.threshold, t.nan_left = [j, -1, -1], [STREET_GATE_M, 0.0, 0.0], [False, True, True]
        t.left, t.right, t.value = [1, -1, -1], [2, -1, -1], [0.0, value, 0.0]
        return t
    m = len(tree.feature)
    t.feature = [j] + list(tree.feature) + [-1]
    t.threshold = [STREET_GATE_M] + list(tree.threshold) + [0.0]
    t.nan_left = [False] + list(tree.nan_left) + [True]
    t.left = [1] + [c + 1 if c >= 0 else c for c in tree.left] + [-1]
    t.right = [m + 1] + [c + 1 if c >= 0 else c for c in tree.right] + [-1]
    t.value = [0.0] + list(tree.value) + [0.0]
    return t


def device_levels(dev, dev_base, F, idx, stats, rho, pi, e, model, prior_db: float) -> dict:
    """{external: dB} each device class's level over its assumed offset, on the street rows
    ``idx`` (``F``: what the trees already predict there, aligned with idx): EM on the link
    posteriors, shrunk towards 0 with a N(0, prior_db^2) prior.

    The links keep a Gaussian prior here, even when the trees use the t: the level is the class's
    mean offset where people measured. A t would make it a robust location instead, which a street
    device's steeper distance law pulls 3 to 4 dB lower on the test simulation."""
    tau, omega, c, mu = model["tau"], model["omega"], model["c"], model["mu"]
    t2 = tau * tau
    n0 = len(stats) - len(dev)
    lvl = {False: 0.0, True: 0.0}
    for _ in range(4):
        acc = {False: [0.0, 0.0], True: [0.0, 0.0]}
        for q, k in enumerate(idx):
            j = k - n0
            m0 = mu + e.get(dev[j]["tx"], 0.0) + dev_base[j] + F[q]
            E, V, _, r, _, _ = posterior(stats[k], m0 + lvl[dev[j]["ext"]], tau, omega, c, rho[k], pi[k])
            w = (1.0 - r) * max(0.0, 1.0 - V / t2)
            a = acc[dev[j]["ext"]]
            a[0] += w * (E - m0)
            a[1] += w
        lvl = {x: a[0] / (a[1] + t2 / (prior_db * prior_db)) for x, a in acc.items()}
    return lvl


def street_anchor(model: dict, device: list) -> dict:
    """{pk: [d_km, dB, links]} for each repeater the street links name: the physics' mean SNR at
    the median distance of its links (radio.mean_snr, its own effect, no device level), when the
    street stage was fitted. The stage is a residual over that physics: street_drift reads how far
    the radio model, refitted every run on the repeater links, has moved from it since."""
    by = defaultdict(list)
    for L in device or ():
        if L.get("d") is not None:
            by[L["tx"]].append(float(L["d"]))
    tx = model.get("tx") or {}
    return {pk: [round(statistics.median(ds), 3), round(mean_snr(model, statistics.median(ds), tx.get(pk, 0.0)), 2), len(ds)]
            for pk, ds in by.items()}


def street_drift(model: dict, anchor: dict | None) -> dict | None:
    """How far the physics under the street links moved since street_anchor: the link-weighted
    mean and root mean square of each repeater's change (dB), and the largest; None without an
    anchor. The street trees and effects were fitted against the old values, so past a few dB
    their residuals no longer describe the street (analysis retrains then)."""
    if not isinstance(anchor, dict) or not anchor:
        return None
    tx = model.get("tx") or {}
    rows = [(mean_snr(model, d, tx.get(pk, 0.0)) - level, n) for pk, (d, level, n) in anchor.items() if n > 0]
    sw = sum(n for _, n in rows)
    if not sw:
        return None
    return {"repeaters": len(rows), "mean_db": round(sum(v * n for v, n in rows) / sw, 2),
            "rms_db": round(math.sqrt(sum(v * v * n for v, n in rows) / sw), 2),
            "max_db": round(max(abs(v) for v, _ in rows), 2)}


EFFECT_STEP_DB = 6.0             # largest Newton step of a street level or effect in one sweep


def street_levels(dev, dev_base, F, rows, gauss, model, prior_db: float, effect_db: float, weights=None, sweeps: int = 6,
                  start=None) -> tuple[dict, dict]:
    """({external: dB}, {repeater: dB}): each device class's level and each repeater's street
    effect over the physics and the trees ``F`` (aligned with ``dev``), on the street rows ``rows``
    (indices into ``dev``), each link weighted by ``weights`` (its recency, wardrive w_time).

    A repeater's street effect is what its own street links say about it once the class level is
    known: its antenna's height over the roofs around it, its pattern towards the ground, a cable,
    a mast in a courtyard. The repeater links (rooftop to rooftop) never show it, and the trees
    cannot learn it (no feature names a repeater), so it is a random effect, N(0, effect_db^2):
    shrunk to 0 for a repeater measured a few times, close to its links' mean for one measured from
    hundreds of squares. The marginal log likelihood of every link, Gaussian prior as in
    device_levels, is maximised by blockwise Fisher scoring: levels given effects, effects given
    levels, the posterior moments of every link refreshed each sweep (``gauss(means) -> (E, V, r)``
    for every street link, learnfast.Links or learn.posterior)."""
    tau = model["tau"]
    t2 = tau * tau
    lvl, eff = ({False: 0.0, True: 0.0}, {}) if start is None else (dict(start[0]), dict(start[1]))
    w = weights or [1.0] * len(dev)
    base = [model["mu"] + model["tx"].get(D["tx"], 0.0) + dev_base[j] + F[j] for j, D in enumerate(dev)]
    for _ in range(sweeps):
        for block in ("level", "effect"):
            m = [base[j] + lvl[D["ext"]] + eff.get(D["tx"], 0.0) for j, D in enumerate(dev)]
            E, V, R = gauss(m)
            acc = defaultdict(lambda: [0.0, 0.0])
            for j in rows:
                D = dev[j]
                o = w[j] * (1.0 - R[j])
                a = acc[D["ext"] if block == "level" else D["tx"]]
                a[0] += o * (E[j] - m[j])
                a[1] += o * max(0.0, 1.0 - V[j] / t2)
            if block == "level":
                for x, (g, h) in acc.items():
                    step = (g - lvl[x] * t2 / prior_db ** 2) / (h + t2 / prior_db ** 2)
                    lvl[x] += max(-EFFECT_STEP_DB, min(EFFECT_STEP_DB, step))
            else:
                for pk, (g, h) in acc.items():
                    v = eff.get(pk, 0.0)
                    step = (g - v * t2 / effect_db ** 2) / (h + t2 / effect_db ** 2)
                    eff[pk] = v + max(-EFFECT_STEP_DB, min(EFFECT_STEP_DB, step))
    return lvl, eff


def _bagged(boost, bags: int, X, make_objective, params: dict, **kw) -> "ml.GBDT":
    """``bags`` boosted ensembles on the same rows, each with its own seed (its own row and
    column subsamples), averaged: one ml.GBDT whose trees carry 1/bags of their values. Street
    links are few and their shadowing large; averaging lowers the variance a single run keeps."""
    bags = max(1, int(bags))
    if bags == 1:
        return boost(X, make_objective(), **kw, **params)
    out = None
    for b in range(bags):
        gb = boost(X, make_objective(), **kw, **{**params, "seed": int(params.get("seed", 13)) + 101 * b})
        for t in gb.trees:
            t.value = [v / bags for v in t.value]
        if out is None:
            out = gb
            out.base = gb.base / bags
        else:
            out.trees += gb.trees
            out.base += gb.base / bags
            for name, g in gb.gain.items():
                out.gain[name] = out.gain.get(name, 0.0) + g
    return out


def street_stage(gb1, dev, dev_base, dev_pos, X_dev, dev_idx, stats, rho, pi, e, model, o, params, problem, boost,
                 predict, m_all, gauss=None) -> tuple[list, dict, dict, dict, dict, dict]:
    """The second stage on the street links: trees boosted on what the repeater trees ``gb1``
    leave there, each class at its level, held out by squares (neighbouring discoveries share
    their shadowing). A link's ``fold``, when wardrive.device_links set it, is the square fold of
    the pings (wardrive.fold_of), so the pings of one fold can be scored by the trees that never
    saw their discoveries; otherwise squares of ``device_block_km``.

    With ``gauss`` (the Gaussian posterior of every street link, see street_levels) and a
    ``street_effect_grid``, each repeater also gets its street effect: the prior spread is chosen
    on the held-out squares among the grid's, and the effects are kept only when they beat the
    levels alone there; the street trees are then fitted on top of them.

    Returns (gated trees to append to gb1, {external: level dB}, the held-out scores: the physics
    alone at the fold's level, the repeater trees alone, with the street effects, and every stage;
    {fold: gated trees fitted without that fold}, each scaled like the final trees; {repeater:
    street effect dB}; {fold: street effects fitted without that fold})."""
    n0 = len(stats) - len(dev)
    nd = len(dev)
    prior_db = float(o["device_level_prior"])
    bags = int(o["street_bags"])
    tau = model["tau"]
    F1 = [max(-CLAMP_DB, min(CLAMP_DB, v)) for v in predict(gb1, X_dev)]
    blk = float(o["device_block_km"])
    kx = 111.32 * math.cos(math.radians(dev_pos[0][0]))
    split = [f"wd|{math.floor(lo * kx / blk)}|{math.floor(la * 110.574 / blk)}" for la, lo in dev_pos]
    k_folds = int(o["folds"])
    folds = [int(D["fold"]) if D.get("fold") is not None else _fold(sq, k_folds) for D, sq in zip(dev, split)]
    w_time = [float(D.get("w_time") or 1.0) for D in dev]
    grid = [float(v) for v in (o.get("street_effect_grid") or ()) if v and float(v) > 0] if gauss is not None else []

    def means(lvl, with_f1, eff=None):
        """Every row's mean (repeater rows as given), the street rows at ``lvl`` and ``eff``, plus F1."""
        out = list(m_all)
        eff = eff or {}
        for j in range(nd):
            D = dev[j]
            out[n0 + j] = (model["mu"] + e.get(D["tx"], 0.0) + dev_base[j] + lvl[D["ext"]] + eff.get(D["tx"], 0.0)
                           + (F1[j] if with_f1 else 0.0))
        return out

    idx = [dev_idx[j] for j in range(nd)]

    def best(prob, F):
        t = _golden(lambda t_: -prob.score(idx, F, t_), max(1.0, 0.4 * tau), tau * 2.0, 0.05)
        return t, prob.score(idx, F, t)

    plan = []
    for f in sorted(set(folds)):
        tr = [j for j in range(nd) if folds[j] != f]
        te = [j for j in range(nd) if folds[j] == f]
        if te and len(tr) >= 20:
            plan.append((f, tr, te))
    # ---- the levels (and the street effects) of every fold, from its training squares
    fold_lvl, fold_eff = {}, {}
    eff_cv = None
    sigma = 0.0
    if grid:
        def held_out(effect_db, warm):
            m_ = list(m_all)
            for f, tr, te in plan:
                lv, ef = street_levels(dev, dev_base, F1, tr, gauss, model, prior_db, effect_db, w_time,
                                       start=warm.get(f))
                warm[f] = (lv, ef)
                mf = means(lv, False, ef)
                for j in te:
                    m_[n0 + j] = mf[n0 + j]
            return m_, best(problem(m_), F1)[1]
        warm0: dict = {}
        m_base, ll_base = held_out(1e-6, warm0)       # the levels alone, by the same estimator
        scores, warm, by_sigma = [], {f: v for f, v in warm0.items()}, {}
        for sg in sorted(grid):
            m_s, ll_s = held_out(sg, warm)
            by_sigma[sg] = (m_s, ll_s, {f: v for f, v in warm.items()})
            scores.append([sg, round(ll_s, 1)])
        top = max(by_sigma, key=lambda sg: by_sigma[sg][1])
        eff_cv = {"grid": scores, "levels_ll": round(ll_base, 1), "prior_db": None, "gain_per_link": 0.0, "applied": False}
        if by_sigma[top][1] > ll_base:
            sigma = top
            fold_fit = by_sigma[top][2]
            eff_cv.update(prior_db=top, gain_per_link=round((by_sigma[top][1] - ll_base) / nd, 4), applied=True)
        else:
            fold_fit = warm0
        for f, _, _ in plan:
            fold_lvl[f], fold_eff[f] = fold_fit[f][0], (fold_fit[f][1] if sigma else {})
    else:
        for f, tr, _ in plan:
            fold_lvl[f] = device_levels(dev, dev_base, [F1[j] for j in tr], [dev_idx[j] for j in tr], stats, rho, pi, e,
                                        model, prior_db)
            fold_eff[f] = {}
    m_phys = list(m_all)          # out of fold: the physics at the fold's level
    m_eff = list(m_all)           # and with the fold's street effects
    oof2 = [0.0] * nd
    best_rounds = []
    fold_trees = {}
    for f, tr, te in plan:
        lvl, eff = fold_lvl[f], fold_eff[f]
        base_f, phys_f, eff_f = means(lvl, True, eff), means(lvl, False), means(lvl, False, eff)
        for j in te:
            m_phys[n0 + j] = phys_f[n0 + j]
            m_eff[n0 + j] = eff_f[n0 + j]
        inner = [j for j in tr if _fold("v|" + split[j], 6) == 0]
        fit_rows = [j for j in tr if _fold("v|" + split[j], 6) != 0]
        prob = problem(base_f)
        rows = [dev_idx[j] for j in fit_rows]
        val = [dev_idx[j] for j in inner]
        gb = _bagged(boost, bags, [X_dev[j] for j in fit_rows], lambda: prob.objective(rows, int(o["estep_every"])), params,
                     features=list(FEATURES), X_val=[X_dev[j] for j in inner],
                     val_loss=lambda Fv, rows_=val, p_=prob: -p_.score(rows_, Fv), early_stopping=int(o["early_stopping"]))
        best_rounds.append(round(len(gb.trees) / max(1, bags)))
        fold_trees[f] = gb
        for j, v in zip(te, predict(gb, [X_dev[j] for j in te])):
            oof2[j] = max(-CLAMP_DB, min(CLAMP_DB, v))
    cvp, cve = problem(m_phys), problem(m_eff)
    tau_p, ll_p = best(cvp, [0.0] * nd)
    _, ll_1 = best(cvp, F1)
    _, ll_e = best(cve, F1)
    kappa2 = _golden(lambda kp: -best(cve, [a + kp * b for a, b in zip(F1, oof2)])[1], 0.0, 1.0, 0.02)     # shrink, never stretch, what was learned
    F12 = [a + kappa2 * b for a, b in zip(F1, oof2)]
    tau_l, ll_12 = best(cve, F12)
    heard = [j for j in range(nd) if stats[dev_idx[j]]["y"]]
    ms = [m_phys[n0 + j] for j in range(nd)]
    me = [m_eff[n0 + j] for j in range(nd)]
    st = [stats[k] for k in idx]
    rounds2 = max(5, int(statistics.median(best_rounds))) if best_rounds else 0
    cv = {"n_links": nd, "n_heard": len(heard), "folds": len(set(folds)), "block_km": blk, "bags": bags,
          "physical_ll": round(ll_p, 1), "repeater_trees_ll": round(ll_1, 1), "learned_ll": round(ll_12, 1),
          "gain_per_link": round((ll_12 - ll_p) / nd, 4), "repeater_trees_gain_per_link": round((ll_1 - ll_p) / nd, 4),
          "tau_physical": round(tau_p, 2), "tau_learned": round(tau_l, 2), "kappa": round(kappa2, 3), "rounds": best_rounds,
          "rmse_heard_physical": _rmse(st, ms, [0.0] * nd, heard),
          "rmse_heard_learned": _rmse(st, [me[j] for j in range(nd)], F12, heard)}
    if eff_cv is not None:
        cv["effects"] = {**eff_cv, "effects_ll": round(ll_e, 1),
                         "effects_gain_per_link": round((ll_e - ll_1) / nd, 4)}
    # the final levels, effects and street trees on every street link
    if grid:
        lvl, eff = street_levels(dev, dev_base, F1, list(range(nd)), gauss, model, prior_db, sigma or 1e-6, w_time)
        eff = eff if sigma else {}
    else:
        lvl, eff = device_levels(dev, dev_base, F1, idx, stats, rho, pi, e, model, prior_db), {}
    # The spread is refitted on each side, so trees that miss the SNR heard by more can still gain
    # likelihood by widening it: 19.3 dB against 15.2 on 21 December 2026, while the pings after the
    # training preferred the physics. They must not miss the heard links by more
    # than the standard error of that figure, or 0.01 dB of rounding would decide.
    rp, rl = cv["rmse_heard_physical"], cv["rmse_heard_learned"]
    margin = 1.0 + 1.0 / math.sqrt(2.0 * max(1, cv["n_heard"]))
    cv["reason"] = "no-gain" if not rounds2 or cv["gain_per_link"] <= 0 else \
        "heard-links" if rp is not None and rl is not None and rl > rp * margin else "applied"
    if cv["reason"] != "applied":
        return [], lvl, {**cv, "applied": False}, {}, {}, {}
    prob = problem(means(lvl, True, eff))
    gb2 = _bagged(boost, bags, X_dev, lambda: prob.objective(idx, int(o["estep_every"])), {**params, "n_rounds": rounds2},
                  features=list(FEATURES))
    shown = lambda ef: {pk: round(v, 2) for pk, v in sorted(ef.items()) if abs(v) >= 0.05}
    return (_gate(gb2, kappa2), lvl, {**cv, "applied": True}, {f: _gate(g, kappa2) for f, g in fold_trees.items()},
            shown(eff), {f: shown(ef) for f, ef in fold_eff.items()} if sigma else {})


def _gate(gb: "ml.GBDT", kappa: float) -> list:
    """A street ensemble as trees to append to the repeater trees: gated on h_rx, scaled by kappa,
    its base as one more gated constant."""
    trees = [gated(t) for t in gb.trees]
    for t in trees:
        t.value = [kappa * v for v in t.value]
    if gb.base:
        trees.append(gated(None, kappa * gb.base))
    return trees


def _fold(key: str, k: int) -> int:
    return int.from_bytes(hashlib.blake2s(key.encode(), digest_size=4).digest(), "big") % k


def link_rx_height(kinds) -> float:
    kinds = [k for k in kinds if k != "relay"]          # relay counts do not say what the receiver is
    return OBSERVER_HEIGHT_M if kinds in (["obs"], ["attempts"]) else REPEATER_HEIGHT_M


def fit(model: dict, links: list[dict], locs: dict, geo: Geo, cfg: dict | None = None, prior: dict | None = None,
        device: list[dict] | None = None, pos_sd: dict | None = None) -> dict:
    """Layer 1: boosted residuals on the radio model's links (see the module docstring).

    ``links`` are the radio model's (radio.RadioLinks.links, with terrain_loss_db), ``locs``
    {pk: (lat, lon)}. ``prior``: an earlier fit's payload; its trees are kept (not refit) unless
    it is older than ``retrain_hours``, and only the sector residuals are updated. Returns the
    report payload; ``applied`` says whether it beats the physics on held-out repeater links. The
    coverage map uses it only once the wardriving pings back it too (wardrive.evaluate, the report's
    ``wardrive.learned.applied``), and the planner never does.

    ``device``: links measured from a repeater to a device in the street (wardrive.device_links,
    each with ``off``, the device's assumed effect at its place), as the rows coverage scores for
    a handheld (h_rx at handheld height, no receiver effect), which the repeater links never show.
    They train a second stage of trees on top of the first (``street_stage``): the repeater
    trees are fitted without them, exactly as before, and the street trees, boosted on what the
    first stage leaves on the street links, are gated on h_rx so that they never touch a repeater
    link. Each device class (handheld, external antenna) gets its own level, fitted with a
    N(0, device_level_prior^2) prior around ``off``: the trees learn how street links vary from
    place to place, not the assumed offset (the wardrive calibration sets the level). Street links
    are held out by square (``cv.device``) and stay out of the sector residuals; ``applied``
    still follows the repeater links' gain.

    ``pos_sd``: {pk: km} how well each node is placed (localization.py's estimates), the others at
    ``position_sd_km``: each repeater link weighs position_trust in the trees' objective and in the
    sector residuals, while every held-out score still counts each link once."""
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
    pi = [1.0 - p_open(model, L["d"], "relay" in L["kinds"]) for L in L_]
    secs = [(sector(locs[tx], locs[rx]), sector(locs[rx], locs[tx])) for tx, rx in keys]
    eta_post = [model["eta"][k] for k in keys]
    n = len(idx_all)
    # device links after the repeater links: rows n.. of every list
    dev = [D for D in (device or ()) if D.get("d") is not None and locs.get(D["tx"])]
    dev_pos = [(D["lat"], D["lon"]) for D in dev]
    dev_loss = [geo.loss(p_, locs[D["tx"]], max(D["d"], 0.05), HANDHELD_HEIGHT_M, REPEATER_HEIGHT_M) for D, p_ in zip(dev, dev_pos)]
    # the physical mean without the transmitter's effect and the class level
    dev_base = [model["beta"] * (math.log10(max(D["d"], 0.3)) - model["xbar"]) + float(D.get("off") or 0.0) - (ls or 0.0)
                for D, ls in zip(dev, dev_loss)]
    keys += [(D["tx"], D["rx"]) for D in dev]
    L_ += dev
    stats += [link_stats(D) for D in dev]
    rho += [model["rho"].get(D["rx"], 0.8) for D in dev]
    pi += [1.0 - p_open(model, D["d"]) for D in dev]
    secs += [(sector(locs[D["tx"]], p_), sector(p_, locs[D["tx"]])) for D, p_ in zip(dev, dev_pos)]
    eta_post += [(0.0, tau, 1.0)] * len(dev)        # no weight in the sector residuals
    N = len(keys)
    dev_idx = list(range(n, N))
    omega, c_dec = model["omega"], model["c"]
    nu = o.get("shadow_nu")
    if use_fast:
        arrays = LF.Links(stats, rho, pi, model["omega"], model["c"], nu=nu)
        problem = lambda m_: LF.Problem(arrays, m_, model)
        boost = LF.boost
        predict = lambda gb_, rows: [float(v) for v in LF.predict(gb_, rows)] if rows else []
    else:
        problem = lambda m_: Problem(stats, m_, None, rho, pi, model, nu)
        boost = ml.fit
        predict = lambda gb_, rows: [gb_.predict(r) for r in rows]

    def physical_means(e, b, mu, beta, lvl=None):
        out = [mu + e.get(design.tx[i], 0.0) + b.get(design.rx[i], 0.0) + beta * design.xc[i] - design.losses[i]
               for i in idx_all]
        lvl = lvl or {False: 0.0, True: 0.0}
        out += [mu + e.get(D["tx"], 0.0) + dev_base[j] + lvl[D["ext"]] for j, D in enumerate(dev)]
        return out

    def rows_for(e, b, te):
        out = []
        for k, (tx, rx) in enumerate(keys[:n]):
            L = L_[k]
            out.append(geo.row(locs[tx], locs[rx], L["d"], h_rx=link_rx_height(L["kinds"]), e_tx=e.get(tx, 0.0),
                               b_rx=b.get(rx, 0.0), te_tx=te[k][0], te_rx=te[k][1], loss=L.get("terrain_loss_db")))
        # a device link as coverage.Reach scores it (learn.Learned.device_residual)
        for j, D in enumerate(dev):
            out.append(geo.row(locs[D["tx"]], dev_pos[j], max(D["d"], 0.05), h_rx=HANDHELD_HEIGHT_M, e_tx=0.0, b_rx=0.0,
                               te_tx=None, te_rx=None, loss=dev_loss[j]))
        return out

    # cached geometry: the feature columns that do not depend on the fold
    geo_rows = rows_for({}, {}, [(None, None)] * n)

    def with_effects(e, b, te):
        out = []
        for k, (tx, rx) in enumerate(keys):
            r = list(geo_rows[k])
            if k < n:
                r[3], r[4], r[5], r[6] = e.get(tx, 0.0), b.get(rx, 0.0), te[k][0], te[k][1]
            else:
                r[3], r[5] = e.get(tx, 0.0), te[k][0]
            out.append(r)
        return out

    def info_weight(k):
        _, sd, resp = eta_post[k]
        return (1.0 - resp) * max(0.0, 1.0 - sd * sd / (tau * tau))

    # how far each repeater link can be trusted given its ends' positions (1 on the street links,
    # whose device position is the phone's GPS)
    sd0 = o.get("position_sd_km")
    if sd0:
        sd_of = lambda pk: float((pos_sd or {}).get(pk, sd0))
        trust = [position_trust(L_[k]["d"], sd_of(keys[k][0]), sd_of(keys[k][1]), model["beta"], tau) for k in range(n)]
    else:
        trust = [1.0] * n
    trust += [1.0] * len(dev)
    wts = [info_weight(k) * trust[k] for k in range(N)]       # 0 on the street links
    weighted = any(t < 1.0 for t in trust)
    w_of = lambda rows: [trust[k] for k in rows] if weighted else None
    params = dict(n_rounds=int(o["rounds"]), learning_rate=float(o["learning_rate"]), max_depth=int(o["max_depth"]),
                  min_child_weight=float(o["min_child_weight"]), reg_lambda=float(o["reg_lambda"]),
                  subsample=float(o["subsample"]), colsample=float(o["colsample"]), seed=int(o["seed"]))
    if use_fast:
        params["max_bin"] = int(o.get("max_bin", 64))
    full_e, full_b = dict(model["tx"]), dict(model["rx"])
    m_full = physical_means(full_e, full_b, model["mu"], model["beta"])
    effects: dict = {}

    def street_gauss():
        """(E, V, P(blocked)) of every street link at prior means m (aligned with ``dev``) under the
        Gaussian prior, for street_levels: one array pass with learnfast, else link by link."""
        if not dev or not o.get("street_effect_grid"):
            return None
        rows = dev_idx
        if use_fast:
            Ld = LF.Links([stats[k] for k in rows], [rho[k] for k in rows], [pi[k] for k in rows], omega, c_dec, nu=None)

            def arrays(m):
                E, V, _, R, _, _ = Ld.posterior(m, tau)
                return E.tolist(), V.tolist(), R.tolist()
            return arrays

        def go(m):
            got = [posterior(stats[k], m[j], tau, omega, c_dec, rho[k], pi[k]) for j, k in enumerate(rows)]
            return [g[0] for g in got], [g[1] for g in got], [g[3] for g in got]
        return go
    resid_full = [eta_post[k][0] - m_full[k] for k in range(N)]

    # ---------------------------------------------------------------- refit or reuse the trees
    fresh = not (isinstance(prior, dict) and prior.get("version") == VERSION and prior.get("trees")
                 and prior.get("features") == list(FEATURES))
    cv = prior.get("cv") if not fresh else None
    rounds = prior.get("rounds") if not fresh else None
    if fresh:
        split = ["|".join(sorted(keys[k])) for k in range(n)]
        folds = [_fold(split[k], int(o["folds"])) for k in range(n)]
        oof = [0.0] * N
        m_oof = list(m_full)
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
            resid = [eta_post[k][0] - m_f[k] if k < n and folds[k] != f else None for k in range(N)]
            _, te = sector_residuals(keys, secs, resid, wts, float(o["te_prior"]), leave_out=set(tr))
            X = with_effects(e, b, te)
            # inner split for early stopping, by pair as well
            inner = [k for k in tr if _fold("v|" + split[k], 6) == 0]
            fit_rows = [k for k in tr if _fold("v|" + split[k], 6) != 0]
            prob = problem(m_f)
            gb = boost([X[k] for k in fit_rows], prob.objective(fit_rows, int(o["estep_every"]), weights=w_of(fit_rows)),
                       features=list(FEATURES),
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
        # both sides get their best shadowing spread on the same likelihood (the t of the heard
        # links with ``shadow_nu``, a Gaussian otherwise): comparing against the radio model's tau
        # would credit the trees with what a wider spread alone explains
        tau_p = _golden(lambda t: -cvp.score(every, [0.0] * n, t), max(1.0, 0.5 * tau), tau * 2.0, 0.02)
        # calibration slope: out of fold, trees fitted on 4/5 of the links overshoot (a residual of
        # 6 dB in sample is worth less on a link they never saw). kappa scales every leaf, with the
        # shadowing spread refit at each kappa; spread on top of an unchanged tau would otherwise
        # inflate the best link per sector, and coverage with it
        def best_tau(kp):
            F = [kp * oof[k] for k in every]
            t = _golden(lambda t_: -cvp.score(every, F, t_), max(1.0, 0.4 * tau), tau * 2.0, 0.05)
            return t, cvp.score(every, F, t)
        kappa = _golden(lambda kp: -best_tau(kp)[1], 0.0, 1.5, 0.02)
        tau_l, ll_learn = best_tau(kappa)
        oof = [kappa * v for v in oof]
        zero = [0.0] * N
        heard = [k for k in every if stats[k]["y"]]
        counted = [k for k in every if stats[k]["att"]]
        ll_phys = cvp.score(every, zero[:n], tau_p)
        rounds = max(5, int(statistics.median(best_rounds))) if best_rounds else 0
        tot = sum(imp.values()) or 1.0
        cv = {"folds": int(o["folds"]), "n_links": n, "n_heard": len(heard), "physical_ll": round(ll_phys, 1),
              "learned_ll": round(ll_learn, 1), "gain_per_link": round((ll_learn - ll_phys) / n, 4),
              "tau_model": round(tau, 2), "tau_physical": round(tau_p, 2), "tau_learned": round(tau_l, 2),
              "tau_ratio": round(tau_l / tau_p, 4), "kappa": round(kappa, 3),
              "rmse_heard_physical": _rmse(stats, m_oof, zero, heard), "rmse_heard_learned": _rmse(stats, m_oof, oof, heard),
              "auc_physical": _auc(stats, m_oof, zero, counted), "auc_learned": _auc(stats, m_oof, oof, counted),
              "shadow_nu": nu, "rounds": best_rounds,
              "trust": {"position_sd_km": sd0, "mean_weight": round(statistics.fmean(trust[:n]), 3),
                        "under_half": sum(1 for t in trust[:n] if t < 0.5)}, "importance": [[k, round(v / tot, 3)] for k, v in sorted(imp.items(), key=lambda kv: -kv[1])]}
    # ---------------------------------------------------------------- final model on every link
    table, te_full = sector_residuals(keys, secs, resid_full, wts, float(o["te_prior"]), leave_out=set(range(N)))
    X_full = with_effects(full_e, full_b, te_full)
    lvl_full = {False: 0.0, True: 0.0}
    street_folds = None
    if fresh:
        prob = problem(m_full)
        gb = boost(X_full[:n], prob.objective(list(range(n)), int(o["estep_every"]), weights=w_of(range(n))),
                   features=list(FEATURES),
                   **{**params, "n_rounds": rounds}) if rounds else ml.GBDT(list(FEATURES))
        kappa = cv["kappa"] if cv else 1.0
        gb.base *= kappa
        for t in gb.trees:
            t.value = [kappa * v for v in t.value]
        n_stage1 = len(gb.trees)
        if dev and cv:
            street, lvl_full, cv["device"], by_fold, effects, fold_effects = street_stage(
                gb, dev, dev_base, dev_pos, [X_full[k] for k in dev_idx], dev_idx, stats, rho, pi, full_e, model, o, params,
                problem, boost, predict, m_full, gauss=street_gauss())
            if street:
                # the repeater trees with each fold's street trees (and street effects): what scores
                # a ping of that fold without its own discoveries (wardrive.evaluate, the gate for handhelds)
                street_folds = {"n_stage1": n_stage1, "folds": {}}
                for f, ts in by_fold.items():
                    g = ml.GBDT(list(FEATURES), gb.base)
                    g.trees = gb.trees + ts
                    fe = fold_effects.get(f, {})
                    street_folds["folds"][str(f)] = {"trees": [t.to_json() for t in ts], "street_effects": fe,
                                                     "max_up": round(min(CLAMP_DB, max(0.0, max_gain(g) + max(fe.values(), default=0.0))), 2)}
            else:
                effects = {}
            gb.trees += street
        trees = gb.to_json()
    else:
        trees = prior["trees"]
        gb = ml.GBDT.from_json(trees)
        lv = (prior.get("device") or {}).get("level_db") or {}
        lvl_full = {False: float(lv.get("handheld") or 0.0), True: float(lv.get("external") or 0.0)}
        street_folds = prior.get("street_folds")
        effects = dict(prior.get("street_effects") or {})
    te_table = defaultdict(lambda: [None] * SECTORS)
    for (pk, s), v in table.items():
        te_table[pk][s] = round(v, 2)
    applied = bool(cv and cv["gain_per_link"] >= float(o["min_gain"]))
    in_sample = [max(-CLAMP_DB, min(CLAMP_DB, v)) for v in predict(gb, X_full[:n])]
    spread = statistics.pstdev(in_sample) if len(in_sample) > 1 else 0.0
    device_out = None
    if dev:
        device_out = {"links": len(dev), "heard": sum(1 for k in dev_idx if not stats[k]["silent"]),
                      "repeaters": len({D["tx"] for D in dev}),
                      "level_db": {"handheld": round(lvl_full[False], 2), "external": round(lvl_full[True], 2)},
                      "classes": {"handheld": sum(1 for D in dev if not D["ext"]), "external": sum(1 for D in dev if D["ext"])},
                      # attempts by kind: discoveries, TX pings (wardrive.device_links)
                      "sources": {k: sum(int((D.get("sources") or {}).get(k, 0)) for D in dev) for k in ("disc", "tx")},
                      "street_effects": len(effects),
                      # the street trees are part of the layer only when they beat the physics on held-out squares
                      "street_applied": bool(((cv or {}).get("device") or {}).get("applied"))}
    return {
        "ok": True, "version": VERSION, "applied": applied,
        "reason": "applied" if applied else "no-gain",
        "trained": None if fresh else prior.get("trained"), "fresh": fresh,
        # the shadowing left once the residual is known, as the held-out links measure it: the
        # spread that fits them best with the trees over the one without (cv tau_ratio, kept
        # between 1/2 and 1). The in-sample split tau^2 = spread^2 + tau_left^2 halved tau while
        # out of fold the best spread did not move (ratio 1.01): every map was overconfident
        "tau": round(tau * tau_scale(cv, tau, spread), 3), "features": list(FEATURES),
        "rounds": rounds,
        "trees": trees, "street_folds": street_folds, "te": dict(te_table), "cv": cv,
        # each repeater's street effect (street_levels), part of every device link's residual
        "street_effects": effects,
        "max_up": round(min(CLAMP_DB, max(0.0, max_gain(gb) + max(effects.values(), default=0.0))), 2),
        "spread_in_sample": round(spread, 2),
        "n_links": n, "n_heard": sum(1 for s in stats[:n] if not s["silent"]), "device": device_out,
        "engine": ("xgboost-" + LF._device()) if use_fast else "python",
    }


def tau_scale(cv: dict | None, tau: float, spread: float) -> float:
    """The factor on the radio model's tau once the layer is applied: the held-out ratio when the
    fit was cross-validated, else the in-sample variance split (tau^2 = spread^2 + tau_left^2)."""
    if cv and cv.get("tau_ratio"):
        return max(0.5, min(1.0, float(cv["tau_ratio"])))
    return math.sqrt(max(0.25, 1.0 - (spread / tau) ** 2)) if tau > 0 else 1.0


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
        # without wardrive discoveries, device links (a handheld at 1.5 m) lie outside every
        # training link's heights: their mean residual is not identified, only how it varies from
        # place to place, and coverage.build centres it on the region (the street offset, fitted
        # on wardriving, sets the level). Trained on street links, it is identified as it stands
        dev = p.get("device") or {}
        self.street_trained = bool(dev.get("heard")) and bool(dev.get("street_applied", True))
        self.shift = float(p.get("device_shift") or 0.0)
        # each repeater's street effect (street_levels): only with the street stage it was fitted in
        self.street_effects = {k: float(v) for k, v in (p.get("street_effects") or {}).items()} if self.street_trained else {}

    def te_of(self, pk, s):
        v = self.te.get(pk)
        return v[s] if v else None

    def device_residual(self, geo: Geo, dev, node, pk: str, d_km: float, *, h_dev: float, e_node: float, loss) -> float:
        """Residual dB of the link node -> device (both directions share it), 0 when not applied."""
        if not self.applied:
            return 0.0
        row = geo.row(node, dev, d_km, h_rx=h_dev, e_tx=e_node, b_rx=0.0, te_tx=self.te_of(pk, sector(node, dev)), te_rx=None,
                      loss=loss)
        eff = self.street_effects.get(pk, 0.0) if h_dev <= STREET_GATE_M else 0.0     # gated like the street trees
        return max(-CLAMP_DB, min(CLAMP_DB, self.gb.predict(row) + self.shift + eff))
