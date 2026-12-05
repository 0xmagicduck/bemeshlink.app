"""Observer-debiased signal model.

Why: an analyzer's SNR column is always "SNR measured *at an observer*".
A repeater next to a rooftop observer looks great, the same repeater heard
only by a basement observer looks terrible. Averaging observer SNRs measures
observer placement as much as mesh health.

Model (per directed link tx->rx, on the link's median SNR):

    snr = mu + a[tx] + b[rx] + beta * log10(distance_km) + noise

* a[tx]  transmit index: how much better/worse a node is heard than an
         average node at the same distance by the same receivers
         (antenna, height, power, obstruction). Observer-independent.
* b[rx]  receive index: the receiver's own bias (observer placement,
         antenna, local noise). This is the term that pollutes naive SNR.
* beta   fitted path-loss slope (dB/decade); -10*n with n the path-loss
         exponent (2 free space, 3-4 urban).

Samples come from three kinds of measurement:
  obs       last hop -> observer      (classic analyzer SNR)
  trace     hop i-1  -> hop i         (SNR written by the repeaters into TRACE packets)
  discover  requester-> responder     (repeater-measured SNR in DISCOVER_RESP, requester matched by tag)
Ridge penalties shrink nodes with few links toward 0 (= typical), i.e. an
empirical-Bayes random-effects fit solved by block coordinate descent.
"""
from __future__ import annotations

import math
import statistics
from collections import defaultdict


class LinkSamples:
    def __init__(self):
        self.samples: dict[tuple[str, str], list[float]] = defaultdict(list)
        self.kinds: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.dist: dict[tuple[str, str], float | None] = {}

    def add(self, tx: str, rx: str, snr: float, kind: str, d_km: float | None):
        if tx == rx or snr is None:
            return
        self.samples[(tx, rx)].append(float(snr))
        self.kinds[(tx, rx)].add(kind)
        if (tx, rx) not in self.dist or self.dist[(tx, rx)] is None:
            self.dist[(tx, rx)] = d_km

    def links(self, min_n: int = 1, exclude_rx: str | None = None):
        out = []
        for (tx, rx), xs in self.samples.items():
            if len(xs) < min_n or rx == exclude_rx:
                continue
            out.append({
                "tx": tx, "rx": rx, "n": len(xs), "median": statistics.median(xs),
                "q1": _q(xs, 0.25), "q3": _q(xs, 0.75), "d": self.dist.get((tx, rx)),
                "kinds": sorted(self.kinds[(tx, rx)]),
            })
        return out


def _q(xs, q):
    s = sorted(xs)
    if not s:
        return None
    k = (len(s) - 1) * q
    f, c = math.floor(k), math.ceil(k)
    return s[f] if f == c else s[f] + (s[c] - s[f]) * (k - f)


def fit(links: list[dict], lam: float = 2.0, iters: int = 60, max_d_km: float = 150.0) -> dict:
    if len(links) < 5:
        return {"ok": False, "reason": "not enough links", "n_links": len(links)}
    ys, ws, txs, rxs, xs, has_d = [], [], [], [], [], []
    for lk in links:
        ys.append(lk["median"])
        ws.append(math.sqrt(min(lk["n"], 25)))
        txs.append(lk["tx"])
        rxs.append(lk["rx"])
        d = lk.get("d")
        if d is not None and 0 <= d <= max_d_km:
            xs.append(math.log10(max(d, 0.3)))
            has_d.append(True)
        else:
            xs.append(0.0)
            has_d.append(False)
    n = len(ys)
    dxs = [x for x, h in zip(xs, has_d) if h]
    xbar = sum(dxs) / len(dxs) if dxs else 0.0
    xc = [(x - xbar) if h else 0.0 for x, h in zip(xs, has_d)]
    a = defaultdict(float)
    b = defaultdict(float)
    mu, beta = statistics.fmean(ys), 0.0
    tx_idx = defaultdict(list)
    rx_idx = defaultdict(list)
    for i in range(n):
        tx_idx[txs[i]].append(i)
        rx_idx[rxs[i]].append(i)
    for _ in range(iters):
        num = sum(ws[i] * (ys[i] - a[txs[i]] - b[rxs[i]] - beta * xc[i]) for i in range(n))
        mu = num / sum(ws)
        for t, ii in tx_idx.items():
            a[t] = sum(ws[i] * (ys[i] - mu - b[rxs[i]] - beta * xc[i]) for i in ii) / (sum(ws[i] for i in ii) + lam)
        for r, ii in rx_idx.items():
            b[r] = sum(ws[i] * (ys[i] - mu - a[txs[i]] - beta * xc[i]) for i in ii) / (sum(ws[i] for i in ii) + lam)
        den = sum(ws[i] * xc[i] ** 2 for i in range(n))
        if den > 1e-9:
            beta = sum(ws[i] * xc[i] * (ys[i] - mu - a[txs[i]] - b[rxs[i]]) for i in range(n)) / den
            beta = max(-60.0, min(0.0, beta))
    resid = [ys[i] - mu - a[txs[i]] - b[rxs[i]] - beta * xc[i] for i in range(n)]
    sw = sum(ws)
    sigma = math.sqrt(sum(ws[i] * resid[i] ** 2 for i in range(n)) / max(sw, 1e-9))
    ybar = sum(ws[i] * ys[i] for i in range(n)) / sw
    sst = sum(ws[i] * (ys[i] - ybar) ** 2 for i in range(n))
    r2 = 1 - sum(ws[i] * resid[i] ** 2 for i in range(n)) / sst if sst > 0 else 0.0
    tx_se = {t: sigma / math.sqrt(sum(ws[i] for i in ii) + lam) for t, ii in tx_idx.items()}
    rx_se = {r: sigma / math.sqrt(sum(ws[i] for i in ii) + lam) for r, ii in rx_idx.items()}
    return {
        "ok": True, "mu": mu, "beta": beta, "xbar": xbar, "sigma": sigma, "r2": r2, "n_links": n,
        "path_loss_exponent": -beta / 10.0,
        "tx": dict(a), "rx": dict(b), "tx_se": tx_se, "rx_se": rx_se,
        "tx_n": {t: len(ii) for t, ii in tx_idx.items()}, "rx_n": {r: len(ii) for r, ii in rx_idx.items()},
    }


def predict(model: dict, tx: str, rx: str | None, d_km: float | None) -> float | None:
    if not model.get("ok"):
        return None
    x = (math.log10(max(d_km, 0.3)) - model["xbar"]) if d_km is not None else 0.0
    return model["mu"] + model["tx"].get(tx, 0.0) + (model["rx"].get(rx, 0.0) if rx else 0.0) + model["beta"] * x
