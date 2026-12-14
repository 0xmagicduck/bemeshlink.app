"""The learned layer's heavy parts on arrays: link posteriors for every link at once, and the
boosted trees by XGBoost (on the GPU when there is one).

learn.fit spends nearly all of its time in learn.posterior: one link at a time, a damped Newton
search for the posterior mode, then a 48-point quadrature, for every link at every E-step,
every early-stopping check and every step of the golden searches over the shadowing spread and
the calibration slope (about two million calls on two weeks of Brussels links). ``Links`` holds
the same likelihood terms as padded NumPy arrays and returns the same moments for all links in
one pass.

``boost`` fits the trees with XGBoost's histogram method on the same Newton steps (a custom
objective: the gradient and curvature of the summed marginal log likelihood, posterior moments
refreshed every ``estep_every`` rounds) and early stopping on the same held-out likelihood, and
hands them back as an ml.GBDT, so the report, the dashboard and coverage score them unchanged.
With the trees this cheap the layer can afford more of them, deeper and with a smaller learning
rate (``XGB_DEFAULTS``).
"""
from __future__ import annotations

import json
import math
import statistics

from . import ml
from .radio import INV_SQRT2PI, ND, Phi as _Phi, phi as _phi

SQRT2 = math.sqrt(2.0)
SQRT2PI = math.sqrt(2.0 * math.pi)
# what the trees may use once they are cheap: more and deeper trees, a smaller step, the stopping
# rule left to the held-out likelihood (learn.DEFAULTS keeps the pure Python settings)
XGB_DEFAULTS = {"rounds": 1500, "learning_rate": 0.03, "max_depth": 4, "reg_lambda": 15.0, "early_stopping": 60, "max_bin": 64}


def available() -> bool:
    try:
        import numpy  # noqa: F401
        import xgboost  # noqa: F401
    except ImportError:
        return False
    return True


def _np():
    import numpy as np
    return np


class _Special:
    def __init__(self, np):
        self.np = np
        try:
            from scipy.special import erfc
            self.erfc = erfc
        except ImportError:
            from .fastgrid import _erfc_np
            self.erfc = lambda x: _erfc_np(np, x)

    def Phi(self, z):
        return 0.5 * self.erfc(-z / SQRT2)

    def phi(self, z):
        np = self.np
        return np.where(z * z < 1400, INV_SQRT2PI * np.exp(-0.5 * np.minimum(z * z, 1400.0)), 0.0)

    def mills(self, z):
        np = self.np
        hi = self.phi(z) / np.maximum(self.Phi(z), 1e-300)
        z2 = np.where(z > -8.0, 64.0, z * z)
        lo = -z / (1.0 - 1.0 / z2 + 3.0 / (z2 * z2))
        return np.where(z > -8.0, hi, lo)


class Links:
    """learn.link_stats of many links as arrays, with the model's omega and c fixed."""

    GRID = 48

    def __init__(self, stats: list[dict], rho, pi, omega: float, c: float, nu: float | None = None):
        np = self.np = _np()
        self.S = _Special(np)
        self.omega, self.c = float(omega), float(c)
        self.nu = None if nu is None else float(nu)
        n = self.n = len(stats)
        self.ny = np.array([len(s["y"]) for s in stats], dtype=np.float64)
        self.sy = np.array([s["_sy"] for s in stats], dtype=np.float64)
        self.syy = np.array([s["syy"] for s in stats], dtype=np.float64)
        att = np.array([s["att"] or 0 for s in stats], dtype=np.float64)
        succ = np.array([s["succ"] or 0 for s in stats], dtype=np.float64)
        nrc = np.array([len(s["rc"]) for s in stats], dtype=np.float64)
        self.k_tr = self.ny + nrc - succ
        self.has_rc = nrc > 0
        self.f = np.maximum(att - succ, 0.0)
        self.silent = np.array([bool(s["silent"]) for s in stats])
        self.rho = np.asarray(rho, dtype=np.float64)
        self.pi = np.asarray(pi, dtype=np.float64)
        # raw censored values (the Newton search) and their rounded counts (the quadrature)
        r_raw = max([len(s["rc"]) for s in stats] + [1])
        self.rc = np.zeros((n, r_raw))
        self.rc_w = np.zeros((n, r_raw))
        r_cnt = max([len(s["rcc"]) for s in stats] + [1])
        self.rcu = np.zeros((n, r_cnt))
        self.rcu_w = np.zeros((n, r_cnt))
        for i, s in enumerate(stats):
            if s["rc"]:
                self.rc[i, :len(s["rc"])] = s["rc"]
                self.rc_w[i, :len(s["rc"])] = 1.0
            for k, (u, cnt) in enumerate(s["rcc"].items()):
                self.rcu[i, k], self.rcu_w[i, k] = u, cnt
        # silent pairs: the probit match of radio._silent_moments does not depend on the prior
        self.closed = np.zeros(n, dtype=bool)
        self.eta_s = np.zeros(n)
        self.s_probit = np.ones(n)
        for i in range(n):
            f, rho = self.f[i], self.rho[i]
            if not (self.silent[i] and f):
                continue
            q = (1.0 - 2.0 ** (-1.0 / f)) / rho
            if q >= 1.0 or (1.0 - rho) ** f > 0.02:
                continue
            zs = ND.inv_cdf(min(max(q, 1e-12), 1 - 1e-12))
            slope = 0.5 * f * rho * _phi(zs) / ((1.0 - rho * _Phi(zs)) * self.omega)
            self.closed[i] = True
            self.eta_s[i] = self.c + self.omega * zs
            self.s_probit[i] = INV_SQRT2PI / max(slope, 1e-12)

    def subset(self, idx) -> "Links":
        out = object.__new__(Links)
        np = self.np
        idx = np.asarray(idx, dtype=np.int64)
        for k, v in self.__dict__.items():
            if k != "_t_split":
                setattr(out, k, v[idx] if isinstance(v, np.ndarray) else v)
        out.n = int(idx.shape[0])
        return out

    def _split(self, k: int):
        """(rows with data, silent rows, the silent rows as Links, the rows with data repeated
        ``k`` times as Gaussian Links): what the t posterior needs, built once per Links."""
        got = self.__dict__.get("_t_split")
        if got is None or got[0] != k:
            np = self.np
            heard, silent = np.nonzero(~self.silent)[0], np.nonzero(self.silent)[0]
            quiet = self.subset(silent) if silent.shape[0] else None
            rep = self.subset(np.tile(heard, k))
            rep.nu = None
            if quiet is not None:
                quiet.nu = None
            got = self._t_split = (k, heard, silent, quiet, rep)
        return got[1:]

    # ------------------------------------------------------------------ posterior
    def _mode(self, mu, tau):
        """radio._link_posterior for every link: (mode, variance). ``tau`` a number or one per link.

        Each iteration works on the links still moving only, and the censored terms on the links
        that have censored values: the same arithmetic link by link, without carrying the links
        that converged (wide scales of the t take dozens of capped steps, most links three)."""
        np, S, om = self.np, self.S, self.omega
        w2, t2 = om * om, tau * tau
        n, sy = self.ny, self.sy
        eta = (sy / w2 + mu / t2) / (n / w2 + 1.0 / t2)
        H = -n / w2 - 1.0 / t2
        act = np.arange(self.n)
        arr = bool(np.ndim(t2))
        for _ in range(40):
            if not act.shape[0]:
                break
            e_, n_, sy_, mu_ = eta[act], n[act], sy[act], mu[act]
            t2_ = t2[act] if arr else t2
            g = (sy_ - n_ * e_) / w2 - (e_ - mu_) / t2_
            Hn = -n_ / w2 - 1.0 / t2_
            rcr = np.nonzero(self.has_rc[act])[0]
            if rcr.shape[0]:
                rows = act[rcr]
                z = (e_[rcr][:, None] - self.rc[rows]) / om
                h = S.mills(z) * self.rc_w[rows]
                g[rcr] = g[rcr] + h.sum(axis=1) / om
                Hn[rcr] = Hn[rcr] - (h * (z + h)).sum(axis=1) / w2
            kt, f, rho = self.k_tr[act], self.f[act], self.rho[act]
            z = (e_ - self.c) / om
            h = S.mills(z)
            g = g - kt * h / om
            Hn = Hn + kt * h * (z + h) / w2
            q = rho * S.phi(z) / np.maximum(1.0 - rho * S.Phi(z), 1e-12)
            g = g - f * q / om
            Hn = Hn - f * q * (q - z) / w2
            Hn = np.minimum(Hn, -0.25 / t2_)
            step = np.clip(-g / Hn, -6.0, 6.0)
            H[act] = Hn
            eta[act] = e_ + step
            act = act[np.abs(step) >= 1e-4]
        return eta, -1.0 / H

    def posterior(self, mu, tau: float):
        """learn.posterior for every link at prior means ``mu``: (E, Var, log marginal, P(blocked),
        G, H). With ``nu``, the links with data get the Student-t prior as a mixture of Gaussian
        scales (learn.scale_nodes): every scale of every such link in one quadrature."""
        np = self.np
        mu = np.asarray(mu, dtype=np.float64)
        t2 = tau * tau
        if self.nu is None or self.silent.all():
            E, V, LZ, R = self._gauss(mu, tau)
            return E, V, LZ, R, E - mu, 1.0 - V / t2
        from .learn import scale_nodes
        lams, ws = scale_nodes(self.nu)
        k = len(lams)
        heard, silent, quiet, rep = self._split(k)
        E, V, LZ, R, G, H = (np.zeros(self.n) for _ in range(6))
        if quiet is not None:
            m = mu[silent]
            e, v, lz, r = quiet._gauss(m, tau)
            E[silent], V[silent], LZ[silent], R[silent] = e, v, lz, r
            G[silent], H[silent] = e - m, 1.0 - v / t2
        m, nh = mu[heard], heard.shape[0]
        e, v, lz, _ = rep._quadrature(np.tile(m, k), np.repeat(np.asarray([tau / math.sqrt(lam) for lam in lams]), nh))
        Es, Vs = e.reshape(k, nh), v.reshape(k, nh)
        L = lz.reshape(k, nh) + np.asarray([math.log(w) for w in ws])[:, None]
        top = L.max(axis=0)
        r = np.exp(L - top)
        tot = r.sum(axis=0)
        r = r / tot
        lam = np.asarray(lams)[:, None]
        Em = (r * Es).sum(axis=0)
        E[heard] = Em
        V[heard] = np.maximum((r * (Vs + Es * Es)).sum(axis=0) - Em * Em, 0.0)
        LZ[heard] = top + np.log(tot)
        G[heard] = (r * lam * (Es - m)).sum(axis=0)
        H[heard] = (r * lam * (1.0 - lam * Vs / t2)).sum(axis=0)
        return E, V, LZ, R, G, H

    def _gauss(self, mu, tau: float):
        """learn._gauss_posterior for every link: (E, Var, log marginal, P(blocked))."""
        np, S, om, c = self.np, self.S, self.omega, self.c
        mu = np.asarray(mu, dtype=np.float64)
        t2 = tau * tau
        E = np.zeros(self.n)
        V = np.zeros(self.n)
        LZ = np.zeros(self.n)
        R = np.zeros(self.n)
        cl = self.closed
        if cl.any():
            m = mu[cl]
            S2 = t2 + self.s_probit[cl] ** 2
            Sd = np.sqrt(S2)
            k = (self.eta_s[cl] - m) / Sd
            lam = S.mills(k)
            Z = S.Phi(k)
            pi = self.pi[cl]
            tot = pi + (1.0 - pi) * Z
            E[cl] = m - t2 / Sd * lam
            V[cl] = np.maximum(t2 - tau ** 4 / S2 * lam * (lam + k), 1e-3)
            LZ[cl] = np.log(np.maximum(tot, 1e-300))
            R[cl] = np.where(tot > 0, pi / np.where(tot > 0, tot, 1.0), 1.0)
        rest = ~cl
        if rest.any():
            sub = self if not cl.any() else self.subset(np.nonzero(rest)[0])
            e, v, lz, r = sub._quadrature(mu[rest], tau)
            E[rest], V[rest], LZ[rest], R[rest] = e, v, lz, r
        return E, V, LZ, R

    def _quadrature(self, mu, tau):
        """The grid moments of every link not in closed form; ``tau`` a number or one per link."""
        np, S, om, c = self.np, self.S, self.omega, self.c
        mode, var = self._mode(mu, tau)
        sd = np.sqrt(np.maximum(np.minimum(var, tau * tau), 1e-4))
        lo = np.minimum(mode, mu) - 6.0 * sd
        hi = np.maximum(mode, mu) + 6.0 * sd
        lo = np.where(self.silent, mu - 6.0 * tau, lo)
        hi = np.where(self.silent, mu + 6.0 * tau, hi)
        step = (hi - lo) / (self.GRID - 1)
        eta = lo[:, None] + np.arange(self.GRID)[None, :] * step[:, None]
        w2 = om * om
        n = self.ny[:, None]
        if np.ndim(tau):
            lp = -0.5 * ((eta - mu[:, None]) / tau[:, None]) ** 2 - np.log(tau * SQRT2PI)[:, None]
        else:
            lp = -0.5 * ((eta - mu[:, None]) / tau) ** 2 - math.log(tau * SQRT2PI)
        norm_y = -self.ny * math.log(om * SQRT2PI)
        lp = lp + np.where(n > 0, norm_y[:, None] - (self.syy[:, None] - 2.0 * self.sy[:, None] * eta + n * eta * eta) / (2.0 * w2), 0.0)
        rcr = np.nonzero(self.has_rc)[0]
        if rcr.shape[0]:
            zz = (eta[rcr][:, None, :] - self.rcu[rcr][:, :, None]) / om
            lp[rcr] = lp[rcr] + (self.rcu_w[rcr][:, :, None] * np.log(np.maximum(S.Phi(zz), 1e-300))).sum(axis=1)
        P = S.Phi((eta - c) / om)
        lp = lp - self.k_tr[:, None] * np.log(np.maximum(P, 1e-300))
        lp = lp + self.f[:, None] * np.log(np.maximum(1.0 - self.rho[:, None] * P, 1e-300))
        top = lp.max(axis=1)
        ws = np.exp(lp - top[:, None])
        z = ws.sum(axis=1)
        E = (ws * eta).sum(axis=1) / z
        V = (ws * (eta - E[:, None]) ** 2).sum(axis=1) / z + step * step / 12.0
        lz = top + np.log(z * step)
        Zs = np.exp(np.minimum(lz, 0.0))
        tot = self.pi + (1.0 - self.pi) * Zs
        lz_silent = np.log(np.maximum(tot, 1e-300))
        r_silent = np.where(tot > 0, self.pi / np.where(tot > 0, tot, 1.0), 1.0)
        LZ = np.where(self.silent, lz_silent, np.log(np.maximum(1.0 - self.pi, 1e-300)) + lz)
        R = np.where(self.silent, r_silent, 0.0)
        return E, V, LZ, R


class Problem:
    """learn.Problem on arrays: the same score and the same Newton objective."""

    def __init__(self, links: Links, m, model):
        np = self.np = links.np
        self.L = links
        self.m = np.asarray(m, dtype=np.float64)
        self.tau = float(model["tau"])

    def score(self, idx, F, tau=None) -> float:
        np = self.np
        tau = self.tau if tau is None else tau
        idx = np.asarray(idx, dtype=np.int64)
        return float(self._subset(idx).posterior(self.m[idx] + np.asarray(F, dtype=np.float64), tau)[2].sum())

    def _subset(self, idx) -> Links:
        """The Links of rows ``idx``, kept for the next call on the same rows (early stopping
        scores the same held-out rows every round, golden searches the same rows every step)."""
        if idx.shape[0] == self.L.n and (idx == self.np.arange(self.L.n)).all():
            return self.L
        key = idx.tobytes()
        cache = self.__dict__.setdefault("_subs", {})
        got = cache.get(key)
        if got is None:
            if len(cache) >= 8:
                cache.clear()
            got = cache[key] = self.L.subset(idx)
        return got

    def objective(self, idx, every: int, weights=None):
        np = self.np
        idx = np.asarray(idx, dtype=np.int64)
        sub = self._subset(idx)
        m = self.m[idx]
        w = 1.0 if weights is None else np.asarray(weights, dtype=np.float64)
        state = {"calls": 0}

        def fn(F):
            F = np.asarray(F, dtype=np.float64)
            if state["calls"] % every == 0:
                _, _, _, r, G, H = sub.posterior(m + F, self.tau)
                o = 1.0 - r
                state.update(F0=F.copy(), g0=-w * o * G, h0=w * np.maximum(0.02, o * H))
            state["calls"] += 1
            return state["g0"] + state["h0"] * (F - state["F0"]), state["h0"]
        return fn


# --------------------------------------------------------------------------- trees
def _device():
    from . import accel
    B = accel.backend()
    return "cuda" if B is not None and B.gpu else "cpu"


def boost(X, objective, *, features, X_val=None, val_loss=None, n_rounds=200, learning_rate=0.08, max_depth=4,
          min_child_weight=5.0, reg_lambda=5.0, gamma=0.0, subsample=0.8, colsample=0.8, early_stopping=25,
          max_bin=64, seed=11, **_) -> ml.GBDT:
    """ml.fit's contract on XGBoost: trees on ``objective(F) -> (g, h)``, early stopping on
    ``val_loss(F_val)``; returns an ml.GBDT with the kept rounds (its ``gain`` per feature)."""
    import xgboost as xgb
    np = _np()
    X = np.asarray(X, dtype=np.float64)
    dtrain = xgb.DMatrix(X, missing=np.nan, base_margin=np.zeros(X.shape[0]))
    params = {"tree_method": "hist", "device": _device(), "eta": learning_rate, "max_depth": max_depth,
              "min_child_weight": min_child_weight, "lambda": reg_lambda, "alpha": 0.0, "gamma": gamma,
              "subsample": subsample, "colsample_bytree": colsample, "max_bin": int(max_bin), "seed": seed,
              "base_score": 0.0, "verbosity": 0, "nthread": 0, "disable_default_eval_metric": 1}

    def obj(preds, _dm):
        g, h = objective(np.asarray(preds, dtype=np.float64))
        return np.asarray(g, dtype=np.float64), np.asarray(h, dtype=np.float64)

    evals, metric, kw = [], None, {}
    if X_val is not None and len(X_val):
        Xv = np.asarray(X_val, dtype=np.float64)
        dval = xgb.DMatrix(Xv, missing=np.nan, base_margin=np.zeros(Xv.shape[0]))
        evals = [(dval, "val")]

        def metric(preds, dm):
            if dm is dval:
                return "nll", float(val_loss(np.asarray(preds, dtype=np.float64)))
            return "nll", 0.0
        kw = {"custom_metric": metric, "early_stopping_rounds": int(early_stopping)}
    bst = xgb.train(params, dtrain, num_boost_round=int(n_rounds), obj=obj, evals=evals, verbose_eval=False, **kw)
    keep = (bst.best_iteration + 1) if evals else bst.num_boosted_rounds()
    model = to_gbdt(bst, features, keep)
    if evals:
        model.best_loss = float(bst.best_score)
    return model


def to_gbdt(bst, features, rounds: int | None = None) -> ml.GBDT:
    """XGBoost's trees as an ml.GBDT. XGBoost sends x left when float32(x) < split; ml.Tree when
    x <= threshold: the threshold is the midpoint between the split and the float32 just below."""
    np = _np()
    raw = json.loads(bst.save_raw(raw_format="json"))
    trees = raw["learner"]["gradient_booster"]["model"]["trees"]
    if rounds is not None:
        trees = trees[:rounds]
    out = ml.GBDT(list(features), 0.0)
    gain: dict[str, float] = {}
    for t in trees:
        tree = ml.Tree()
        left, right = t["left_children"], t["right_children"]
        split, cond = t["split_indices"], t["split_conditions"]
        dleft, loss_chg = t["default_left"], t.get("loss_changes") or [0.0] * len(left)
        for k in range(len(left)):
            if left[k] == -1:
                tree.add(value=float(cond[k]))
                continue
            c32 = np.float32(cond[k])
            c = float(c32)
            below = float(np.nextafter(c32, np.float32(-np.inf)))
            if not math.isfinite(c):          # every row on one side
                thr = math.copysign(1e300, c)
            elif not math.isfinite(below):    # the lowest float32: only -inf would go left
                thr = -1e300
            else:
                thr = (below + c) / 2.0
            tree.add(feature=int(split[k]), threshold=thr, nan_left=bool(dleft[k]))
            gain[features[int(split[k])]] = gain.get(features[int(split[k])], 0.0) + float(loss_chg[k])
        tree.left = [int(v) for v in left]
        tree.right = [int(v) for v in right]
        out.trees.append(tree)
    out.gain = gain
    return out


def predict(gb: ml.GBDT, X):
    """Every row's sum of trees, on the CPU arrays (fastgrid.Trees): the scores the layer reports."""
    from . import accel
    from .fastgrid import Trees
    np = _np()
    B = accel.Backend(np, "cpu", np)
    exact = {"base": gb.base, "trees": [[t.feature, t.threshold, [int(b) for b in t.nan_left], t.left, t.right, t.value]
                                        for t in gb.trees]}
    return Trees(B, exact).predict(np.asarray(X, dtype=np.float64))


def fmean(xs):
    return statistics.fmean(xs)
