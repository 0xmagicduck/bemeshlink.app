"""Advanced radio model: receiver calibration and a censored, hierarchical link model.

Why a second model. The observer-debiased fit in signal.py works on link medians of the SNR the
radios report, and three things bend it:

* the SNR saturates: SX126x estimates stop near +12..+15 dB, so every short link reads the same;
* decoding truncates: below the demodulation threshold nothing is ever logged;
* whole links are missing: a pair that never decodes is never seen at all.

Together they squash the distance slope (an exponent below 1 on the Brussels data, where free
space is 2 and towns 3-4) and make every margin optimistic. This module:

1. calibrates every receiver from SNR *and* RSSI: what its RSSI reports (signal power after
   despreading, or total in-band power), its noise floor, its desense above thermal noise and
   how that noise moves through the day;
2. de-saturates strong receptions (SNR := RSSI - noise floor where the SNR estimate is pinned),
   or keeps them as right-censored values when the RSSI cannot be used;
3. counts reception *attempts* for observers that log every copy they hear: each transmission of
   R that another receiver witnessed is an attempt for observer O, so failures become censored
   observations (Tobit) instead of missing data, including pairs that never decoded at all;
4. fits, per reception j on directed link i = (tx, rx) at distance d,

       y_ij = mu + e[tx] + b[rx] + beta * (log10 d - xbar) + u_i + eps_ij
       u_i ~ t_4(0, tau^2)  link shadowing (terrain, buildings, antenna pattern), heavy-tailed
       eps ~ N(0, omega^2)  fading from one packet to the next
       e ~ N(0, sigma_tx^2), b ~ N(0, sigma_rx^2)   node effects, shrunk towards zero

   and, because most candidate pairs never decode at all, a blocked / open mixture as in
   LOS / NLOS channel models: a pair is blocked with probability pi(d) = logistic(a0 + a1 x)
   and then never decodes, whatever the budget. Links counted between repeaters (tree_attempts)
   have their own level, a0 + a2: 44 % of observer pairs are blocked at the mean distance of the
   national links, almost no repeater pair;
5. fits it by EM accelerated with SQUAREM: each link mean eta_i = m_i + u_i gets its posterior
   moments under its own truncated / censored likelihood (quadrature for links with few
   packets, a closed probit-normal form for silent pairs), the Student-t weights and the
   blockage responsibilities follow, then mu, e, b, beta are refit by weighted ridge least
   squares on those means, tau and pi(d) re-estimated. Each link counts once, whatever its
   packet count, so a few busy links cannot dominate the fit.

The node-effect spreads sigma_tx, sigma_rx are fixed priors, not estimated: with 5000 silent
pairs against 300 heard ones, an estimated sigma_rx runs to its bound while the blockage share
and the slope drift along a flat ridge. Predictions (p_link, range_km) integrate blockage and
shadowing out; calibration() checks them against counted attempts.

The standard-library implementation also supplies the formulas to the optional compiled E-step.
"""
from __future__ import annotations

import hashlib
import math
import random
import statistics
from collections import defaultdict

FIT_VERSION = 2                 # of what earlier fits leave in the store (warm start, RF curve): 2, since fits converge
SQRT2 = math.sqrt(2.0)
INV_SQRT2PI = 1.0 / math.sqrt(2.0 * math.pi)
ND = statistics.NormalDist()

BAND_MHZ = 869.618
EIRP_MAX_DBM = 29.2             # 500 mW ERP (+2.15 dB from ERP to EIRP)
RX_GAIN_MAX_DBI = 8.0
PLAUSIBLE_MARGIN_DB = 6.0       # a link's median SNR this far above snr_ceiling is left out
SAT_SNR = 10.0                  # above this the SNR estimate may be pinned: use RSSI - noise floor
VALID_SNR = (-25.0, 25.0)
VALID_RSSI = (-150.0, -5.0)     # 0 and positive values are "unknown" in several feeds
RSSI_COMPRESS = -45.0           # above this the front end compresses: the RSSI is only a lower bound
NOISE_PLAUSIBLE = (-130.0, -80.0)
MIN_LINK_KM = 0.1               # closer pairs share a mast or carry a placeholder position
NU = 4.0                        # Student-t degrees of freedom of the link shadowing
BETA_RANGE = (-60.0, -15.0)     # distance slope, dB per decade: path-loss exponent 1.5 to 6. No
                                # outdoor 868 MHz link loses less than 15 dB per decade; on a
                                # handful of links the fit could otherwise land on a flat law
BLOCK_PRIOR_VAR = 2.5 ** 2       # prior variance of the blockage logits a0, a1
RHO_PRIOR = 20.0                # expected decodes worth the typical receiver's availability
T_ROUNDS = 2                    # link posterior / t weight rounds per E-step
NOISE_FIGURE_DB = 6.0           # SX126x / SX127x receiver noise figure, roughly
MAX_PAIR_KM = 60.0              # never-decoded pairs farther apart than this are not modelled
RELAY_MIN_ATT = 10              # a relay pair counts from this many transmissions, decoded or not
Z90 = ND.inv_cdf(0.9)


# ------------------------------------------------------------------ normal helpers
def phi(z: float) -> float:
    return INV_SQRT2PI * math.exp(-0.5 * z * z) if z * z < 1400 else 0.0


def Phi(z: float) -> float:
    return 0.5 * math.erfc(-z / SQRT2)


def mills(z: float) -> float:
    """phi(z) / Phi(z), stable far into the lower tail (asymptotic series below -8)."""
    if z > -8.0:
        return phi(z) / max(Phi(z), 1e-300)
    z2 = z * z
    return -z / (1.0 - 1.0 / z2 + 3.0 / (z2 * z2))


def _clip(x, lo, hi):
    return max(lo, min(hi, x))


def _q(sorted_xs, q):
    if not sorted_xs:
        return None
    k = (len(sorted_xs) - 1) * q
    f = math.floor(k)
    c = min(f + 1, len(sorted_xs) - 1)
    return sorted_xs[f] + (sorted_xs[c] - sorted_xs[f]) * (k - f)


def thermal_floor_dbm(bw_khz: float, nf_db: float = NOISE_FIGURE_DB) -> float:
    """Receiver noise floor with no interference: kTB + noise figure."""
    return -174.0 + 10.0 * math.log10(bw_khz * 1000.0) + nf_db


def snr_ceiling(d_km: float, bw_khz: float, mhz: float = BAND_MHZ) -> float:
    """Highest SNR a link at ``d_km`` can show: the most the 869.4-869.65 MHz sub-band allows
    (500 mW ERP), a high-gain receive antenna and free-space loss, over the thermal floor of a
    perfect receiver. A link well above it was not sent from that distance: a hop resolved to a
    far node with the same prefix as a close one, or a wrong position."""
    fspl = 32.45 + 20.0 * math.log10(mhz) + 20.0 * math.log10(max(d_km, 1e-3))
    return EIRP_MAX_DBM + RX_GAIN_MAX_DBI - fspl - thermal_floor_dbm(bw_khz, 0.0)


def valid_snr(s) -> bool:
    return isinstance(s, (int, float)) and VALID_SNR[0] <= s <= VALID_SNR[1]


def valid_rssi(r) -> bool:
    return isinstance(r, (int, float)) and VALID_RSSI[0] <= r <= VALID_RSSI[1]


# ------------------------------------------------------------- receiver calibration
def calibrate_receiver(samples, thermal: float, reported_noise: float | None = None, sat_snr: float = SAT_SNR) -> dict:
    """``samples``: (ts, snr, rssi) of every reception logged by one receiver.

    RSSI semantics are read from the data. Below 0 dB SNR the noise dominates the band, so a
    radio reporting *total* power shows an RSSI that barely moves with the SNR (slope ~0.15),
    while one reporting *signal* power (SX126x SignalRssiPkt) follows it dB for dB (slope ~1).
    The noise floor is then RSSI - SNR (signal) or RSSI - 10log10(1 + SNR_lin) (total), taken on
    receptions below 5 dB SNR, where neither the SNR estimate nor the RSSI saturates."""
    snrs = [s for _, s, _ in samples if valid_snr(s)]
    pts = [(t, s, r) for t, s, r in samples if valid_snr(s) and valid_rssi(r)]
    low = [(s, r) for _, s, r in pts if -13.0 <= s <= 0.0]
    semantics, sem_basis, slope = "signal", "assumed", None
    if len(low) >= 40:
        xs = [s for s, _ in low]
        mx, my = statistics.fmean(xs), statistics.fmean(r for _, r in low)
        sxx = sum((x - mx) ** 2 for x in xs)
        if sxx / len(xs) >= 1.5 ** 2:
            slope = sum((s - mx) * (r - my) for s, r in low) / sxx
            semantics, sem_basis = ("signal" if slope >= 0.5 else "total"), "fitted"

    def noise_of(s, r):
        return r - s if semantics == "signal" else r - 10.0 * math.log10(1.0 + 10.0 ** (s / 10.0))

    est = [(t, noise_of(s, r)) for t, s, r in pts if s <= 5.0]
    noise, n_basis = None, None
    if len(est) >= 50:
        noise, n_basis = statistics.median(v for _, v in est), "rssi"
        if not NOISE_PLAUSIBLE[0] <= noise <= NOISE_PLAUSIBLE[1]:
            noise, n_basis = None, "implausible"
    if noise is None and reported_noise is not None and NOISE_PLAUSIBLE[0] <= reported_noise <= NOISE_PLAUSIBLE[1]:
        noise, n_basis = float(reported_noise), "reported"
    by_h = defaultdict(list)
    if noise is not None and n_basis == "rssi":
        for t, v in est:
            by_h[int(t // 3600) % 24].append(v)
    hourly = [round(statistics.median(by_h[h]), 1) if len(by_h[h]) >= 10 else None for h in range(24)]
    have = [v for v in hourly if v is not None]
    swing = (max(have) - min(have)) if len(have) >= 6 else None
    ss = sorted(snrs)
    return {
        "n": len(snrs), "n_rssi": len(pts), "n_noise": len(est), "semantics": semantics, "semantics_basis": sem_basis,
        "slope": slope, "noise_dbm": noise, "noise_basis": n_basis,
        "desense_db": (noise - thermal) if noise is not None else None,
        "hourly_noise": hourly, "noise_swing_db": swing,
        "snr_p99": _q(ss, 0.99), "sat_share": (sum(1 for s in snrs if s >= sat_snr) / len(snrs)) if snrs else None,
    }


def true_snr(snr: float, rssi, cal: dict | None, sat_snr: float = SAT_SNR):
    """(value, right_censored). Below the saturation zone the reported SNR is used as is; above,
    RSSI minus the receiver's noise floor replaces it (never below the pinned value, which is a
    lower bound). Without a usable RSSI the reading is kept as a right-censored value."""
    if snr < sat_snr:
        return snr, False
    if cal and cal.get("noise_dbm") is not None and valid_rssi(rssi):
        n = cal["noise_dbm"]
        if rssi > RSSI_COMPRESS:
            return max(RSSI_COMPRESS - n, snr), True
        if cal["semantics"] == "signal":
            v = rssi - n
        else:
            x = 10.0 ** ((rssi - n) / 10.0) - 1.0
            v = 10.0 * math.log10(x) if x > 0 else snr
        return max(v, snr), False
    return snr, True


def decode_threshold(snrs, datasheet_floor: float, q: float = 0.003) -> float:
    """Where receptions stop: a low quantile of every logged SNR, kept within 4 dB below the
    datasheet figure (which is the SNR for ~1 % packet loss, not the edge of decoding)."""
    if len(snrs) < 500:
        return datasheet_floor
    return _clip(_q(sorted(snrs), q), datasheet_floor - 4.0, datasheet_floor)


# --------------------------------------------------------------------- link model
def tree_attempts(tree: dict, seen: dict, origin: str | None = None) -> tuple[set, set]:
    """(decoded, missed) ordered pairs (tx, rx) of one flood, read off its path tree.

    ``tree`` maps each observed path prefix (a tuple of hops) to the node that relayed at that
    place, or None when the hop is unknown or ambiguous; ``seen`` counts the observations whose
    path starts with each prefix (the empty one included); ``origin`` is the sender when known.

    A node relays the first copy it decodes, and its path says whose copy that was: the hop
    before it. Every hop further up had transmitted earlier still, and the node did not decode
    that transmission, or it would have relayed that copy instead. So the hop before is a decoded
    attempt, each earlier hop a missed one. Nodes on other branches say nothing: nobody knows who
    transmitted first.

    An attempt counts only when the transmission is known from elsewhere than the receiver's own
    branch (``seen`` larger at the transmitter than at the receiver): a transmission known only
    because this receiver relayed it would always count as decoded. One bias remains: a node that
    no copy reached at all shows nothing, so the misses of badly connected nodes are undercounted."""
    decoded, missed = set(), set()
    for key, rx in tree.items():
        if not rx:
            continue
        k, below = len(key), seen.get(key, 0)
        for i in range(k):
            tx = tree.get(key[:i]) if i else origin
            if tx and tx != rx and seen.get(key[:i], 0) > below:
                (decoded if i == k - 1 else missed).add((tx, rx))
    return decoded, missed - decoded


class RadioLinks:
    """Per directed link: de-saturated SNR values, right-censored values, distance, kinds, and
    attempts / successes: for receivers that log every copy, and between repeaters as the flood
    trees show them (``relay``, see tree_attempts)."""

    def __init__(self):
        self.relay_att: dict[tuple, int] = defaultdict(int)
        self.relay_succ: dict[tuple, int] = defaultdict(int)
        self.y: dict[tuple, list[float]] = defaultdict(list)
        self.rc: dict[tuple, list[float]] = defaultdict(list)
        self.kinds: dict[tuple, set] = defaultdict(set)
        self.dist: dict[tuple, float | None] = {}
        self.att: dict[tuple, int] = defaultdict(int)
        self.succ: dict[tuple, int] = defaultdict(int)
        self.censor_rx: set[str] = set()     # receivers whose attempts are counted

    def add(self, tx, rx, value, censored, kind, d):
        if tx == rx:
            return
        k = (tx, rx)
        (self.rc if censored else self.y)[k].append(float(value))
        self.kinds[k].add(kind)
        if self.dist.get(k) is None:
            self.dist[k] = d

    def attempt(self, tx, rx, ok: bool, d, *, count: int = 1):
        if tx == rx:
            return
        k = (tx, rx)
        self.att[k] += count
        self.succ[k] += count if ok else 0
        if self.dist.get(k) is None:
            self.dist[k] = d

    def relay(self, tx, rx, ok: bool, d):
        """One transmission of tx in a flood that reached rx: rx relayed that very copy (ok), or
        a later one."""
        if tx == rx:
            return
        k = (tx, rx)
        self.relay_att[k] += 1
        self.relay_succ[k] += 1 if ok else 0
        if self.dist.get(k) is None:
            self.dist[k] = d

    def links(self, max_pair_km: float = MAX_PAIR_KM) -> list[dict]:
        keys = set(self.y) | set(self.rc) | {k for k, a in self.att.items() if a > 0} | set(self.relay_att)
        out = []
        for k in sorted(keys):
            y, rc = self.y.get(k, []), self.rc.get(k, [])
            att = self.att.get(k) if k[1] in self.censor_rx else None
            succ = self.succ.get(k, 0) if att is not None else None
            kinds = set(self.kinds.get(k, ()))
            if att is None and k in self.relay_att:
                # a receiver that logs every copy already counts these transmissions itself
                ra, rs, d = self.relay_att[k], self.relay_succ[k], self.dist.get(k)
                # the same floor whether it decoded or not: keeping every pair with one decode
                # and dropping the quiet ones below the floor would count luck as reach
                if ra >= RELAY_MIN_ATT and d is not None and (rs or d <= max_pair_km):
                    att, succ = ra, rs
                    kinds.add("relay")
            if not y and not rc and not att:
                continue
            out.append({"tx": k[0], "rx": k[1], "d": self.dist.get(k), "y": y, "rc": rc,
                        "att": att, "succ": succ, "kinds": sorted(kinds) or ["attempts"]})
        return out


def _link_posterior(L, m, tau, omega, c, rho, eta0=None):
    n, sy, rc, tr, failures = _link_stats(L)
    return _posterior(n, sy, rc, tr, failures, m, tau, omega, c, rho, eta0)


def _link_stats(L):
    n, rc, succ = len(L["y"]), L["rc"], L["succ"] or 0
    return n, L["_sy"], rc, n + len(rc) - succ, max((L["att"] or 0) - succ, 0)


def _posterior(n, sy, rc, k_tr, f, m, tau, omega, c, rho, eta0):
    """Mode and curvature of p(eta | link data) under the prior N(m, tau^2).

    Terms (z = (eta - level) / omega):
      exact values      -sum (y - eta)^2 / 2 omega^2
      right-censored    + log Phi((eta - u) / omega)           (true value >= u)
      truncation        - k log Phi((eta - c) / omega)          k decoded with no attempt count
      failures          + f log(1 - rho Phi((eta - c) / omega)) f counted attempts not decoded
    All are concave in eta except the truncation term, which never outweighs the exact terms it
    conditions; Newton steps are damped anyway."""
    w2, t2 = omega * omega, tau * tau
    eta = eta0 if eta0 is not None else ((sy / w2 + m / t2) / (n / w2 + 1.0 / t2))
    H = -n / w2 - 1.0 / t2
    for _ in range(40):
        g = (sy - n * eta) / w2 - (eta - m) / t2
        H = -n / w2 - 1.0 / t2
        for u in rc:
            z = (eta - u) / omega
            h = mills(z)
            g += h / omega
            H -= h * (z + h) / w2
        if k_tr or f:
            z = (eta - c) / omega
            if k_tr:
                h = mills(z)
                g -= k_tr * h / omega
                H += k_tr * h * (z + h) / w2
            if f:
                q = rho * phi(z) / max(1.0 - rho * Phi(z), 1e-12)
                g -= f * q / omega
                H -= f * q * (q - z) / w2
        H = min(H, -0.25 / t2)
        step = _clip(-g / H, -6.0, 6.0)
        eta += step
        if abs(step) < 1e-4:
            break
    return eta, -1.0 / H


def _moments(n, sy, rc, k_tr, f, heard, m, tau, omega, c, rho, mode, var):
    """Posterior mean, variance (and, with no decoded value, the marginal likelihood) of eta by
    quadrature, for links whose posterior is skewed: few or no decoded values, so the prior is cut
    by the failures or the threshold. The Laplace mode of a cut Gaussian sits at the cut, which
    biases tau and the slope."""
    grid = 64
    if heard:
        lo = min(mode, m) - 4.0 * tau
        hi = max(mode, m) + 4.0 * math.sqrt(min(var, tau * tau)) + 1.0
    else:
        lo, hi = m - 5.0 * tau, m + 5.0 * tau
    step = (hi - lo) / (grid - 1)
    w2, t2 = omega * omega, tau * tau
    logs = []
    for k in range(grid):
        eta = lo + k * step
        lp = -(eta - m) ** 2 / (2 * t2) - (n * eta * eta - 2 * sy * eta) / (2 * w2)
        for u in rc:
            lp += math.log(max(Phi((eta - u) / omega), 1e-300))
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
    weighted_sum = 0.0
    for k, wk in enumerate(ws):
        weighted_sum += wk * (lo + k * step)
    mean = weighted_sum / z
    squared_sum = 0.0
    for k, wk in enumerate(ws):
        squared_sum += wk * (lo + k * step - mean) ** 2
    var2 = squared_sum / z + step * step / 12.0
    Z = z * math.exp(top) * step / (tau * math.sqrt(2 * math.pi)) if not (n or len(rc)) else 0.0
    return mean, var2, Z


def _heard_moments(n, sy, rc, tr, failures, m, tau, omega, c, rho, mode, quad_max_n):
    # Start latent Student-t precision from 1 at each E-step so EM is path independent.
    lam = 1.0
    for _ in range(T_ROUNDS):
        tau_i = tau / math.sqrt(lam)
        mode, var = _posterior(n, sy, rc, tr, failures, m, tau_i, omega, c, rho, mode)
        if n <= quad_max_n:
            eta, v, _ = _moments(n, sy, rc, tr, failures, True, m, tau_i, omega, c, rho, mode, var)
        else:
            eta, v = mode, var
        lam = (NU + 1.0) / (NU + ((eta - m) ** 2 + v) / (tau * tau))
    return eta, v, mode, lam


def _silent_moments(f, m, tau, omega, c, rho):
    """(Z, mean, var) for a pair with f counted attempts and no decode, under an open link.

    The likelihood L(eta) = (1 - rho Phi((eta - c)/omega))^f is a smooth step down. With many
    attempts it is matched by a probit Phi((eta* - eta)/s) (same half point and slope), and the
    probit-normal posterior has closed forms: Z = Phi(k), mean = m - tau^2/S lambda,
    var = tau^2 - tau^4/S^2 lambda (lambda + k), with S^2 = tau^2 + s^2, k = (eta* - m)/S."""
    q = (1.0 - 2.0 ** (-1.0 / f)) / rho
    if q >= 1.0 or (1.0 - rho) ** f > 0.02:
        return None
    zs = ND.inv_cdf(_clip(q, 1e-12, 1 - 1e-12))
    eta_s = c + omega * zs
    slope = 0.5 * f * rho * phi(zs) / ((1.0 - rho * Phi(zs)) * omega)
    s = INV_SQRT2PI / max(slope, 1e-12)
    S2 = tau * tau + s * s
    S = math.sqrt(S2)
    k = (eta_s - m) / S
    lam = mills(k)
    return Phi(k), m - tau * tau / S * lam, max(tau * tau - tau ** 4 / S2 * lam * (lam + k), 1e-3)


def t4_cdf(t: float) -> float:
    """CDF of Student's t with 4 degrees of freedom (closed form)."""
    u = t / math.sqrt(4.0 + t * t)
    return 0.5 + 0.75 * u * (1.0 - u * u / 3.0)


def _logistic(z):
    return 1.0 / (1.0 + math.exp(-z)) if z > -40 else 0.0


class _Design:
    """Fixed design of the link regression: who transmits / receives on each link, its centred
    log-distance and terrain loss, and the node-effect priors. The ridge M-step lives here so a
    fitted model can be refit on a subset of links (leave one receiver out) without a new EM."""

    def __init__(self, tx, rx, xc, losses, s2e, s2b):
        self.tx, self.rx, self.xc, self.losses = tx, rx, xc, losses
        self.n = len(tx)
        self.s2e, self.s2b = s2e, s2b
        self.tx_idx, self.rx_idx = self.index(range(self.n))

    def index(self, idx):
        tl, rl = defaultdict(list), defaultdict(list)
        for i in idx:
            tl[self.tx[i]].append(i)
            rl[self.rx[i]].append(i)
        return tl, rl

    def mstep(self, eta_, w_, sweeps, tau_, mu_, beta_, e_, b_, idx=None):
        """Weighted ridge least squares of the link means on mu + e[tx] + b[rx] + beta x, by block
        coordinate descent (``sweeps`` passes). Updates ``e_`` / ``b_`` in place."""
        tx, rx, xc = self.tx, self.rx, self.xc
        ii_all = range(self.n) if idx is None else idx
        tl, rl = (self.tx_idx, self.rx_idx) if idx is None else self.index(idx)
        le, lb = tau_ * tau_ / self.s2e, tau_ * tau_ / self.s2b
        adjusted = [y + loss for y, loss in zip(eta_, self.losses)]
        for _ in range(sweeps):
            sw = sum(w_[i] for i in ii_all) or 1.0
            mu_ = sum(w_[i] * (adjusted[i] - e_[tx[i]] - b_[rx[i]] - beta_ * xc[i]) for i in ii_all) / sw
            for t_, ii in tl.items():
                e_[t_] = sum(w_[i] * (adjusted[i] - mu_ - b_[rx[i]] - beta_ * xc[i]) for i in ii) / (sum(w_[i] for i in ii) + le)
            for r_, ii in rl.items():
                b_[r_] = sum(w_[i] * (adjusted[i] - mu_ - e_[tx[i]] - beta_ * xc[i]) for i in ii) / (sum(w_[i] for i in ii) + lb)
            den = sum(w_[i] * xc[i] ** 2 for i in ii_all)
            if den > 1e-9:
                beta_ = sum(w_[i] * xc[i] * (adjusted[i] - mu_ - e_[tx[i]] - b_[rx[i]]) for i in ii_all) / den
                beta_ = _clip(beta_, *BETA_RANGE)
        return mu_, beta_


# scale of a negligible change per parameter: one EM cycle moving every parameter by less than its
# scale, twice in a row, is convergence (mu, slope and node effects in dB; tau relative; blockage
# logits). The slope and the blockage share trade off along a flat ridge where EM creeps: looser
# scales stop it early, part-way along the ridge (0.08 of exponent on the Brussels data). A warm
# start from the previous run then continues from where that run stopped.
CONVERGENCE_SCALE = {"mu": 0.006, "beta": 0.015, "log_tau": 0.0015, "a0": 0.006, "a1": 0.006, "effects": 0.015}


def fit(links: list[dict], c: float, *, max_d_km: float = 150.0, max_evals: int = 800, boot: int = 40,
        seed: int = 7, quad_max_n: int = 30, mixture: bool = True, sigma_tx: float = 4.0, sigma_rx: float = 6.0,
        init: dict | None = None, keep_state: bool = False, bw_khz: float | None = None,
        workers: int | None = None) -> dict:
    """EM fit of the censored hierarchical model (see the module docstring).

    With counted attempts most candidate pairs never decode: a building or a hill is in the way.
    Gaussian shadowing alone would explain them with a huge tau and wipe out every node effect,
    so links are a two-part mixture, as in LOS / NLOS channel models: *blocked* with probability
    pi(d) = logistic(a0 + a1 (log10 d - xbar)), never decoding, or *open* with the Gaussian
    model. A pair that decoded even once is open; a silent pair is blocked with responsibility
    pi Z_blocked / (pi + (1 - pi) Z_open), and only the open share of it weighs on the fit.
    Relay links ("relay" in their kinds) shift the blockage logit by ``block_relay``, estimated
    when the fit has counted links of both kinds.

    ``init`` (from :func:`export_state` of an earlier fit) starts EM from those parameters instead
    of a fixed-effects cold start: consecutive 24 h windows share most of their links, so a warm
    start converges in a few cycles. ``keep_state`` keeps the design and link posteriors in
    ``model["_state"]`` (not serialisable) for :func:`refit_without_rx`. With ``bw_khz``, links
    whose median SNR is above what free space allows at their distance (:func:`snr_ceiling`) are
    left out and listed: two such links (66 dB at 22 and 63 km) moved the exponent from 2.8 to 3.3."""
    links = [L for L in links if L["y"] or L["rc"] or (L["att"] or 0) > 0]
    n_all = len(links)
    # a distance is required: path loss is the point, and co-located pairs (own repeater on the
    # same mast, placeholder positions) read 60-90 dB SNR that no distance law describes
    links = [L for L in links if L.get("d") is not None and MIN_LINK_KM <= L["d"] <= max_d_km]
    implausible = []
    if bw_khz:
        for L in links:
            # censored values when the link has no other, as learn.history_baseline: they are lower
            # bounds (a front end compressing at -45 dBm, 21.7 km away, stayed in the fit at 60 dB)
            vals = L["y"] or L["rc"]
            if vals:
                med = statistics.median(vals)
                ceiling = snr_ceiling(L["d"], bw_khz)
                if med > ceiling + PLAUSIBLE_MARGIN_DB:
                    implausible.append({"tx": L["tx"], "rx": L["rx"], "d_km": round(L["d"], 2), "snr_median": round(med, 1),
                                        "ceiling": round(ceiling, 1), "n": len(vals)})
        if implausible:
            out = {(r["tx"], r["rx"]) for r in implausible}
            links = [L for L in links if (L["tx"], L["rx"]) not in out]
            implausible.sort(key=lambda r: r["ceiling"] - r["snr_median"])
    if len(links) < 8 or sum(1 for L in links if L["y"]) < 5:
        return {"ok": False, "reason": "not enough links", "n_links": len(links)}
    xs = [math.log10(max(L["d"], 0.3)) for L in links]
    xbar = statistics.fmean(xs)
    xc = [x - xbar for x in xs]
    losses = [L.get("terrain_loss_db") or 0.0 for L in links]
    for L in links:
        L["_sy"] = sum(L["y"])
    n = len(links)
    tx = [L["tx"] for L in links]
    rx = [L["rx"] for L in links]
    silent = [not (L["y"] or L["rc"] or L["succ"]) for L in links]
    counted = [i for i, L in enumerate(links) if L["att"] is not None]
    s2e, s2b = sigma_tx * sigma_tx, sigma_rx * sigma_rx
    design = _Design(tx, rx, xc, losses, s2e, s2b)
    tx_idx, rx_idx = design.tx_idx, design.rx_idx
    mstep = design.mstep

    def pooled(cands):
        ss = dof = 0.0
        for L in cands:
            y = L["y"]
            mu_ = statistics.fmean(y)
            ss += sum((v - mu_) ** 2 for v in y)
            dof += len(y) - 1
        return math.sqrt(ss / dof) if dof >= 20 else None
    multi = [L for L in links if len(L["y"]) >= 3]
    omega = pooled([L for L in multi if statistics.fmean(L["y"]) >= c + 8.0 and not L["rc"]]) or pooled(multi) or 3.0
    omega = _clip(omega, 1.0, 8.0)

    eta = [statistics.fmean(L["y"] + L["rc"]) if L["y"] or L["rc"] else c - 2.0 * omega * silent[i]
           for i, L in enumerate(links)]
    v = [omega * omega] * n
    mode_ = list(eta)
    resp = [0.0] * n                          # P(blocked | data)
    share_silent = sum(silent[i] for i in counted) / len(counted) if counted else 0.0
    use_mix = mixture and share_silent > 0.02
    # relay counts are between repeaters on their masts, observers often sit lower and indoors:
    # blockage gets its own level for relay links (a2) once both kinds are counted
    relay = [1.0 if "relay" in (L.get("kinds") or ()) else 0.0 for L in links]
    use_cls = use_mix and 0 < sum(relay[i] for i in counted) < len(counted)
    if use_mix:
        for i in range(n):
            resp[i] = 0.5 if silent[i] else 0.0
    w = [1.0 - r for r in resp]
    lam = [1.0] * n                           # Student-t latent precision of each link's shadowing
    tx_keys, rx_keys = sorted(tx_idx), sorted(rx_idx)
    nt = len(tx_keys)
    stats = [_link_stats(link) for link in links]
    fast = None
    if n >= 256:
        try:
            from .radiofast import Posteriors
        except ImportError:
            pass
        else:
            fast = Posteriors(stats, silent, workers)

    def posteriors(m, tau, rho, warm):
        solved = [_silent_moments(links[i]["att"], m[i], tau, omega, c, rho[i]) if silent[i] else None
                  for i in range(n)]
        if fast is not None:
            return fast.evaluate(m, tau, omega, c, rho, mode_, warm, quad_max_n, solved)
        out = []
        for i, (nn, sy, rc, tr, failures) in enumerate(stats):
            if silent[i]:
                if solved[i] is None:
                    mean, var, Z = _moments(nn, sy, rc, tr, failures, False, m[i], tau, omega, c, rho[i], m[i], tau * tau)
                else:
                    Z, mean, var = solved[i]
                out.append((mean, var, mode_[i], 1.0, Z))
            else:
                mean, var, mode, weight = _heard_moments(nn, sy, rc, tr, failures, m[i], tau, omega, c,
                                                        rho[i], mode_[i] if warm else None, quad_max_n)
                out.append((mean, var, mode, weight, 0.0))
        return out

    def em(P, warm=True):
        """One EM iteration: E-step at P (link posteriors, blockage responsibilities, t weights),
        then M-step. The E-step caches (eta, v, resp, lam) are left at P."""
        mu, beta, tau, a0, a1 = P["mu"], P["beta"], P["tau"], P["a0"], P["a1"]
        a2 = P.get("a2", 0.0) if use_cls else 0.0          # a warm start may carry a level this fit cannot estimate
        e, b, rho_rx = defaultdict(float, P["e"]), defaultdict(float, P["b"]), P["rho"]
        m = [mu + e[tx[i]] + b[rx[i]] + beta * xc[i] - losses[i] for i in range(n)]
        rho = [rho_rx.get(r, 0.8) for r in rx]
        for i, (eta[i], v[i], mode_[i], lam[i], Z) in enumerate(posteriors(m, tau, rho, warm)):
            if use_mix and silent[i]:
                pi = _logistic(a0 + a1 * xc[i] + a2 * relay[i])
                resp[i] = pi / (pi + (1.0 - pi) * Z) if pi > 0 else 0.0
        for i in range(n):
            w[i] = lam[i] * (1.0 - resp[i])
        mu, beta = mstep(eta, w, 3, tau, mu, beta, e, b)
        m = [mu + e[tx[i]] + b[rx[i]] + beta * xc[i] - losses[i] for i in range(n)]
        so = sum(1.0 - resp[i] for i in range(n))
        tau = _clip(math.sqrt(sum(w[i] * ((eta[i] - m[i]) ** 2 + v[i]) for i in range(n)) / so), 1.0, 15.0)
        # blocked share vs distance: weighted logistic regression on the counted pairs
        if use_mix:
            for _ in range(4):
                g0 = g1 = h00 = h01 = h11 = 0.0
                for i in counted:
                    p_ = _logistic(a0 + a1 * xc[i] + a2 * relay[i])
                    r_ = resp[i] - p_
                    wv = p_ * (1 - p_)
                    g0 += r_
                    g1 += r_ * xc[i]
                    h00 += wv
                    h01 += wv * xc[i]
                    h11 += wv * xc[i] * xc[i]
                # weakly informative N(0, 2.5^2) on both logits (Gelman et al. 2008). Silent pairs
                # are explained either by blockage with a gentle slope or by open links far below
                # the floor with a steep one; unregularised, the fit picked one or the other from
                # one window to the next (exponent 2.6 or 3.4) and could run into complete
                # separation (a0 -> -inf, a1 -> +inf)
                g0 -= a0 / BLOCK_PRIOR_VAR
                g1 -= a1 / BLOCK_PRIOR_VAR
                h00 += 1.0 / BLOCK_PRIOR_VAR
                h11 += 1.0 / BLOCK_PRIOR_VAR
                det = h00 * h11 - h01 * h01
                if det <= 1e-12:
                    break
                a0 += (h11 * g0 - h01 * g1) / det
                a1 = max(a1 + (h00 * g1 - h01 * g0) / det, 0.0)   # blockage never gets rarer with distance
                if use_cls:                                       # then the relay level, the other two held
                    g2, h22 = -a2 / BLOCK_PRIOR_VAR, 1.0 / BLOCK_PRIOR_VAR
                    for i in counted:
                        if relay[i]:
                            p_ = _logistic(a0 + a1 * xc[i] + a2)
                            g2 += resp[i] - p_
                            h22 += p_ * (1 - p_)
                    a2 = _clip(a2 + g2 / h22, -30.0, 30.0)
        # receiver availability (collisions, own transmissions, upload gaps): on links that should decode
        num, den = defaultdict(float), defaultdict(float)
        for i, L in enumerate(links):
            if L["att"] and not silent[i]:
                pr = Phi((eta[i] - c) / omega)
                # weight ramps from 0 at pr = 0.7 to 1 at pr = 0.9: a hard cut made the EM map
                # jump whenever a link crossed it, and SQUAREM stalls on a discontinuous map
                g_ = _clip((pr - 0.7) / 0.2, 0.0, 1.0)
                if g_ > 0.0:
                    num[rx[i]] += g_ * L["succ"]
                    den[rx[i]] += g_ * L["att"] * pr
        fb = _clip(statistics.median([num[r] / den[r] for r in den if den[r] >= 20] or [0.8]), 0.2, 0.98)
        # shrunk towards the typical receiver by 20 packets, never switched at 20: a small receiver
        # crossing a hard threshold on alternate steps kept the fit in a limit cycle
        rho_rx = {r: _clip((num.get(r, 0.0) + RHO_PRIOR * fb) / (den.get(r, 0.0) + RHO_PRIOR), 0.2, 0.98) for r in rx_idx}
        return {"mu": mu, "beta": beta, "tau": tau, "a0": a0, "a1": a1, "a2": a2, "e": dict(e), "b": dict(b), "rho": rho_rx}

    def pack(P):
        return ([P["mu"], P["beta"], math.log(P["tau"]), P["a0"], P["a1"], P.get("a2", 0.0)]
                + [P["e"].get(k, 0.0) for k in tx_keys] + [P["b"].get(k, 0.0) for k in rx_keys])

    def unpack(vec, Q):
        return {"mu": vec[0], "beta": _clip(vec[1], *BETA_RANGE), "tau": _clip(math.exp(_clip(vec[2], -5, 5)), 1.0, 15.0),
                "a0": _clip(vec[3], -30.0, 30.0), "a1": _clip(vec[4], 0.0, 30.0), "a2": _clip(vec[5], -30.0, 30.0),
                "e": dict(zip(tx_keys, vec[6:6 + nt])), "b": dict(zip(rx_keys, vec[6 + nt:])), "rho": Q["rho"]}

    def head(P):
        return (P["mu"], P["beta"], P["tau"], P["a0"], P["a1"])

    S = CONVERGENCE_SCALE

    def change(P, Q):
        """Largest parameter move between two parameter sets, in units of its negligible scale."""
        moves = [abs(P["mu"] - Q["mu"]) / S["mu"], abs(P["beta"] - Q["beta"]) / S["beta"],
                 abs(math.log(P["tau"] / Q["tau"])) / S["log_tau"]]
        if use_mix:
            moves += [abs(P["a0"] - Q["a0"]) / S["a0"], abs(P["a1"] - Q["a1"]) / S["a1"],
                      abs(P.get("a2", 0.0) - Q.get("a2", 0.0)) / S["a0"]]
        moves.append(max((abs(P["e"].get(k, 0.0) - Q["e"].get(k, 0.0)) for k in tx_keys), default=0.0) / S["effects"])
        moves.append(max((abs(P["b"].get(k, 0.0) - Q["b"].get(k, 0.0)) for k in rx_keys), default=0.0) / S["effects"])
        return max(moves)

    start = _start_from(init, tx_keys, rx_keys, use_mix)
    warm = start is not None
    if start is None:
        # cold start: plain fixed effects on the starting link means
        e0, b0 = defaultdict(float), defaultdict(float)
        mu0, beta0 = mstep(eta, w, 8, 6.0, statistics.fmean(eta), -20.0, e0, b0)
        a00 = math.log(max(share_silent, 0.01) / max(1 - share_silent, 0.01)) if use_mix else -40.0
        start = {"mu": mu0, "beta": beta0, "tau": 6.0, "a0": a00, "a1": 0.0, "e": dict(e0), "b": dict(b0),
                 "rho": {r: 0.8 for r in rx_idx}}
    P = em(start, warm=False)
    # SQUAREM (Varadhan & Roland 2008): EM creeps along the ridge between blockage and a steep
    # slope; two EM steps give a direction and a curvature, one extrapolated jump follows, and one
    # EM step from there keeps the result a fixed point of EM
    evals, converged, stepmax, calm, last_change = 1, False, 4.0, 0, None
    while evals < max_evals:
        P1 = em(P)
        P2 = em(P1)
        evals += 2
        t0, t1, t2 = pack(P), pack(P1), pack(P2)
        r = [y - x for x, y in zip(t0, t1)]
        vv = [z - 2 * y + x for x, y, z in zip(t0, t1, t2)]
        nr, nv = math.sqrt(sum(x * x for x in r)), math.sqrt(sum(x * x for x in vv))
        if nv > 1e-12 and nr > 1e-12:
            alpha = max(-nr / nv, -stepmax)
            alpha = min(alpha, -1.0)
            if alpha == -stepmax:
                stepmax *= 4.0
            P3 = em(unpack([x - 2 * alpha * a + alpha * alpha * q for x, a, q in zip(t0, r, vv)], P2))
            evals += 1
            if not all(math.isfinite(x) for x in head(P3)):
                P3 = P2
        else:
            P3 = P2
        # over a whole cycle (three EM steps and a jump), not just its last step, twice in a row
        last_change = change(P, P3)
        calm = calm + 1 if last_change < 1.0 else 0
        P = P3
        if calm >= 2:
            converged = True
            break
    P = em(P)                                  # leave the E-step caches and parameters consistent
    evals += 1
    mu, beta, tau, a0, a1 = head(P)
    a2 = P.get("a2", 0.0)
    e, b, rho_rx = defaultdict(float, P["e"]), defaultdict(float, P["b"]), P["rho"]
    it = evals
    m = [mu + e[tx[i]] + b[rx[i]] + beta * xc[i] - losses[i] for i in range(n)]
    sw = sum(w)
    ebar = sum(w[i] * eta[i] for i in range(n)) / sw
    sst = sum(w[i] * (eta[i] - ebar) ** 2 for i in range(n))
    r2 = 1.0 - sum(w[i] * (eta[i] - m[i]) ** 2 for i in range(n)) / sst if sst > 0 else 0.0
    # slope uncertainty: links resampled, link means held at their posterior means
    rng = random.Random(seed)
    betas = []
    for _ in range(boot):
        idx = [rng.randrange(n) for _ in range(n)]
        e2, b2 = defaultdict(float, e), defaultdict(float, b)
        _, bb = mstep(eta, w, 4, tau, mu, beta, e2, b2, idx=idx)
        betas.append(bb)
    betas.sort()
    eff_n = lambda ii: sum(1.0 - resp[i] for i in ii)
    e_se = {t_: 1.0 / math.sqrt(eff_n(ii) / tau ** 2 + 1.0 / s2e) for t_, ii in tx_idx.items()}
    b_se = {r_: 1.0 / math.sqrt(eff_n(ii) / tau ** 2 + 1.0 / s2b) for r_, ii in rx_idx.items()}
    model = {
        "ok": True, "mu": mu, "beta": beta, "xbar": xbar, "c": c, "tau": tau, "omega": omega,
        "sigma_tx": math.sqrt(s2e), "sigma_rx": math.sqrt(s2b),
        "block_a0": a0 if use_mix else None, "block_a1": a1 if use_mix else None,
        "block_relay": a2 if use_cls else None,
        "path_loss_exponent": -beta / 10.0,
        "exponent_ci": [-_q(betas, 0.95) / 10.0, -_q(betas, 0.05) / 10.0] if betas else None,
        "r2": r2, "iterations": it, "converged": converged, "warm_start": warm,
        "last_change": last_change,
        "n_terrain_links": sum(L.get("terrain_loss_db") is not None for L in links),
        "n_terrain_obstructed": sum(loss > 0 for loss in losses),
        "n_links": n, "n_excluded_no_distance": n_all - n - len(implausible), "n_samples": sum(len(L["y"]) for L in links),
        "implausible": implausible[:10], "n_implausible": len(implausible),
        "n_right_censored": sum(len(L["rc"]) for L in links),
        "n_attempt_links": len(counted), "n_never_decoded": sum(silent),
        "blocked_expected": sum(resp), "attempts": sum(L["att"] or 0 for L in links),
        "failures": sum(max((L["att"] or 0) - (L["succ"] or 0), 0) for L in links),
        "tx": dict(e), "rx": dict(b), "tx_se": e_se, "rx_se": b_se,
        "tx_n": {t_: len(ii) for t_, ii in tx_idx.items()}, "rx_n": {r_: len(ii) for r_, ii in rx_idx.items()},
        "tx_measured": {t_: sum(not silent[i] for i in ii) for t_, ii in tx_idx.items()},
        "rx_measured": {r_: sum(not silent[i] for i in ii) for r_, ii in rx_idx.items()},
        "rho": rho_rx, "eta": {(tx[i], rx[i]): (eta[i], math.sqrt(v[i]), resp[i]) for i in range(n)},
        "downweighted": sum(1 for x in lam if x < 0.5), "nu": NU,
    }
    if keep_state:
        model["_state"] = {"design": design, "eta": list(eta), "w": list(w), "measured": [not x for x in silent]}
    if fast is not None:
        model["compute"] = {"backend": "numba", "threads": fast.threads}
    return model


def _start_from(init, tx_keys, rx_keys, use_mix):
    """Parameters of an earlier fit, restricted to the links of this one, or None when unusable."""
    if not isinstance(init, dict):
        return None
    try:
        mu, beta, tau = float(init["mu"]), float(init["beta"]), float(init["tau"])
        a0 = float(init.get("a0") if init.get("a0") is not None else -40.0)
        a1 = float(init.get("a1") or 0.0)
        a2 = float(init.get("a2") or 0.0)
        e_in, b_in, rho_in = init.get("e") or {}, init.get("b") or {}, init.get("rho") or {}
        e = {k: float(e_in.get(k, 0.0)) for k in tx_keys}
        b = {k: float(b_in.get(k, 0.0)) for k in rx_keys}
        rho = {k: _clip(float(rho_in.get(k, 0.8)), 0.2, 0.98) for k in rx_keys}
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    head = [mu, beta, tau, a0, a1, a2, *e.values(), *b.values()]
    if not all(math.isfinite(x) for x in head) or not 1.0 <= tau <= 15.0:
        return None
    if not use_mix:
        a0, a1 = -40.0, 0.0
    return {"mu": mu, "beta": _clip(beta, *BETA_RANGE), "tau": tau, "a0": _clip(a0, -30.0, 30.0) if use_mix else a0,
            "a1": _clip(a1, 0.0, 30.0), "a2": _clip(a2, -30.0, 30.0) if use_mix else 0.0, "e": e, "b": b, "rho": rho}


def export_state(model: dict) -> dict | None:
    """Compact, JSON-safe parameters of a fit, to warm-start the next one."""
    if not model.get("ok"):
        return None
    r = lambda x, nd=4: None if x is None else round(float(x), nd)
    return {"mu": r(model["mu"]), "beta": r(model["beta"]), "tau": r(model["tau"]),
            "a0": r(model.get("block_a0")), "a1": r(model.get("block_a1")), "a2": r(model.get("block_relay")),
            "e": {k: r(v, 3) for k, v in model["tx"].items()}, "b": {k: r(v, 3) for k, v in model["rx"].items()},
            "rho": {k: r(v, 3) for k, v in model["rho"].items()}}


def refit_without_rx(model: dict, rx: str, sweeps: int = 4) -> dict | None:
    """Transmit effects (and mu, slope) refit without the links received by ``rx``, the other links'
    posterior means held fixed: the leave-one-observer-out check of the score, at a few ridge
    sweeps instead of a full EM. A transmitter heard by nobody else drops out (``tx_measured``
    counts the decoded links left). None when the model kept no state."""
    st = model.get("_state")
    if not st:
        return None
    design = st["design"]
    idx = [i for i in range(design.n) if design.rx[i] != rx]
    if not idx:
        return None
    e, b = defaultdict(float, model["tx"]), defaultdict(float, model["rx"])
    mu, beta = design.mstep(st["eta"], st["w"], sweeps, model["tau"], model["mu"], model["beta"], e, b, idx=idx)
    left = defaultdict(int)
    for i in idx:
        left[design.tx[i]] += st["measured"][i]
    return {**{k: model[k] for k in ("xbar", "c", "tau", "omega", "block_a0", "block_a1", "block_relay")},
            "ok": True, "mu": mu, "beta": beta, "rx": {k: v for k, v in b.items() if k != rx},
            "tx": {k: v for k, v in e.items() if left.get(k)}, "tx_measured": {k: n for k, n in left.items() if n}}


def predict_link(model: dict, tx: str, rx: str, d_km: float | None, terrain_loss_db: float = 0.0, *,
                 works: bool = False) -> float | None:
    """Expected SNR on the directed link tx -> rx: the link's posterior mean when the fit saw it,
    otherwise the distance law with both nodes' effects, minus the terrain loss.

    ``works``: packets are known to cross the link (a hop of resolved paths) although no receiver
    measured it. The expectation then covers only the shadowing that lets it decode,
    E[m + u | m + u > c] = m + tau phi(a) / (1 - Phi(a)), a = (c - m) / tau: the unconditional
    distance law put links that carried a hundred packets 10 dB under the decode threshold. The
    Gaussian core of the shadowing is used here: the Student-t tail, there for mis-resolved hops,
    would put a working 60 km link above a working 5 km one."""
    if not model.get("ok"):
        return None
    post = model.get("eta", {}).get((tx, rx))
    if post is not None:
        return post[0]
    if d_km is None:
        return None
    m = mean_snr(model, d_km, model["tx"].get(tx, 0.0), model["rx"].get(rx, 0.0)) - (terrain_loss_db or 0.0)
    if not works:
        return m
    return m + model["tau"] * mills((m - model["c"]) / model["tau"])


# -------------------------------------------------------------------- predictions
def mean_snr(model: dict, d_km: float | None, tx_eff: float = 0.0, rx_eff: float = 0.0) -> float:
    """Expected link SNR of an open link (before shadowing) with given transmit / receive effects."""
    x = (math.log10(max(d_km, 0.3)) - model["xbar"]) if d_km is not None else 0.0
    return model["mu"] + tx_eff + rx_eff + model["beta"] * x


def p_open(model: dict, d_km: float | None, relay: bool = False) -> float:
    """Probability that nothing blocks a path of this length; ``relay``: between two repeaters
    (the level of the links counted in the flood trees) rather than towards an observer."""
    if model.get("block_a0") is None:
        return 1.0
    x = (math.log10(max(d_km, 0.3)) - model["xbar"]) if d_km is not None else 0.0
    return 1.0 - _logistic(model["block_a0"] + model["block_a1"] * x + (model.get("block_relay") or 0.0) * relay)


def p_link(model: dict, d_km: float | None, tx_eff: float = 0.0, rx_eff: float = 0.0, *, terrain_loss_db: float = 0.0,
           normal: bool = False, relay: bool = False) -> float:
    """Probability that a link never measured works: open, and its typical SNR clears the decode
    threshold over the unknown shadowing: (1 - pi(d)) T4((m - c) / tau), T4 the Student-t CDF.

    ``normal``: use the Gaussian core of the shadowing, Phi((m - c) / tau), instead. The Student-t
    tail is there for mis-resolved hops between repeaters; for a device that was never heard it
    leaves a few percent to every hopeless link, and those long shots add up over directions.
    ``relay``: between two repeaters (p_open)."""
    z = (mean_snr(model, d_km, tx_eff, rx_eff) - model["c"] - terrain_loss_db) / model["tau"]
    return p_open(model, d_km, relay) * (Phi(z) if normal else t4_cdf(z))


_FADING_GRID = tuple(ND.inv_cdf((i + 0.5) / 32) for i in range(32))


def p_packet(model: dict, d_km: float | None, tx_eff: float = 0.0, rx_eff: float = 0.0, *, terrain_loss_db: float = 0.0,
             relay: bool = False) -> float:
    """Expected share of packets decoded (blockage, shadowing and fading all unknown)."""
    m = mean_snr(model, d_km, tx_eff, rx_eff) - model["c"] - terrain_loss_db
    # Marginalize normal packet fading over the Student-t link shadowing.
    return p_open(model, d_km, relay) * statistics.fmean(
        t4_cdf((m + z * model["omega"]) / model["tau"]) for z in _FADING_GRID
    )


def range_km(model: dict, tx_eff: float = 0.0, rx_eff: float = 0.0, p: float = 0.5, lo: float = 0.1, hi: float = 200.0,
             relay: bool = False):
    """Distance at which p_link falls to p (bisection in log-distance; p_link only falls with
    distance), 0.0 when it is below p at any distance. Cached on the summed effect and the blockage level, which is all it depends on."""
    cache = model.setdefault("_range_cache", {})
    key = (tx_eff + rx_eff, p, lo, hi, relay)
    r = cache.get(key)
    if r is None:
        eff = tx_eff + rx_eff
        if p_link(model, lo, eff, relay=relay) < p:
            r = 0.0
        elif p_link(model, hi, eff, relay=relay) >= p:
            r = hi
        else:
            a, b_ = math.log10(lo), math.log10(hi)
            for _ in range(40):
                mid = 0.5 * (a + b_)
                if p_link(model, 10 ** mid, eff, relay=relay) >= p:
                    a = mid
                else:
                    b_ = mid
            r = 10 ** (0.5 * (a + b_))
        cache[key] = r
    return r


def _isotonic(points):
    """Pool adjacent probability groups until their reception rates are monotone."""
    blocks = []
    for x, successes, weight in points:
        blocks.append((x * weight, successes, weight))
        while len(blocks) > 1 and blocks[-2][1] / blocks[-2][2] > blocks[-1][1] / blocks[-1][2]:
            right = blocks.pop()
            blocks[-1] = tuple(a + b for a, b in zip(blocks[-1], right))
    return [(0.0, 0.0), *((x / w, y / w) for x, y, w in blocks), (1.0, 1.0)]


def _interpolate(curve, probability):
    for (a, pa), (b, pb) in zip(curve, curve[1:]):
        if probability <= b:
            return pa if a == b else pa + (pb - pa) * (probability - a) / (b - a)
    return curve[-1][1]


def expected_share(model: dict, L: dict) -> float:
    """Packets a link this long between these two nodes usually decodes, as a share of its attempts."""
    return model["rho"].get(L["rx"], 0.8) * p_packet(
        model, L.get("d"), model["tx"].get(L["tx"], 0.0), model["rx"].get(L["rx"], 0.0),
        terrain_loss_db=L.get("terrain_loss_db") or 0.0, relay="relay" in (L.get("kinds") or ()))


def usual_share(model: dict, links: list[dict]):
    """Function giving the share of its packets a counted link like ``L`` usually decodes: expected_share
    corrected by what the window's counted links did, each link counting once.

    Only for a link that has attempts. Between repeaters a pair gets them mostly when it works (the
    miss of a node no copy reached is not seen, tree_attempts), so counted links do better than
    expected_share says while a pair taken at random does not: this never corrects a planned link."""
    bins = [[0.0, 0.0, 0] for _ in range(50)]
    for L in links:
        if L.get("att") and model.get("eta", {}).get((L["tx"], L["rx"])):
            p = expected_share(model, L)
            b = bins[min(int(p * 50), 49)]
            b[0] += p
            b[1] += L["succ"] / L["att"]
            b[2] += 1
    # a sparse bin leans on the physical prediction, as in calibration()
    curve = _isotonic([(x / n, y + min(10, n) * x / n, n + min(10, n)) for x, y, n in bins if n])
    return lambda L: _interpolate(curve, expected_share(model, L))


def calibration(model: dict, links: list[dict], bins: int = 10) -> list[dict]:
    """Compare fitted and calibrated packet rates, with the calibration cross-fitted by transmitter.

    The physical fit itself sees all links. This test isolates transfer of the calibration curve
    across transmitter groups, not the physical fit's future-window performance.
    """
    if not model.get("ok"):
        return []
    folds = 5
    groups = [[[0.0, 0, 0] for _ in range(50)] for _ in range(folds)]
    rows = []
    for L in links:
        if not L.get("att") or not model.get("eta", {}).get((L["tx"], L["rx"])):
            continue
        p = expected_share(model, L)
        fold = int.from_bytes(hashlib.blake2s(L["tx"].encode(), digest_size=2).digest(), "big") % folds
        bucket = groups[fold][min(int(p * 50), 49)]
        n = L["att"]
        bucket[0] += p * n
        bucket[1] += L["succ"]
        bucket[2] += n
        rows.append((fold, p, L["succ"], n))
    curves = []
    for fold in range(folds):
        points = []
        for i in range(50):
            x, y, w = (sum(groups[f][i][k] for f in range(folds) if f != fold) for k in range(3))
            if w:
                # Shrink sparse probability bins toward the physical prediction.
                prior = min(100, w)
                points.append((x / w, y + prior * x / w, w + prior))
        curves.append(_isotonic(points))
    acc = [[0.0, 0.0, 0, 0, 0.0] for _ in range(bins)]
    for fold, p, successes, n in rows:
        k = min(int(p * bins), bins - 1)
        acc[k][0] += p * n
        acc[k][1] += successes
        acc[k][2] += n
        acc[k][3] += 1
        acc[k][4] += _interpolate(curves[fold], p) * n
    return [{"bin": [k / bins, (k + 1) / bins], "predicted": a[0] / a[2], "observed": a[1] / a[2],
             "calibrated": a[4] / a[2], "attempts": a[2], "links": a[3]}
            for k, a in enumerate(acc) if a[2] >= 30]
