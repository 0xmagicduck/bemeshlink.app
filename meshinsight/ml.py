"""Gradient-boosted decision trees in pure Python, for the learned radio model (learn.py).

Histogram boosting as in LightGBM / XGBoost "hist", kept small enough for the standard library:

* every feature is cut once into at most ``max_bins`` quantile bins; bin 0 holds missing values
  (None or NaN), and each split learns which side its missing values go to;
* each round fits one tree to the Newton step of an arbitrary twice-differentiable loss: the
  caller passes a function F -> (gradients, hessians), so the same trees fit squared error,
  a binomial likelihood or the censored link likelihood of learn.py;
* trees grow level by level to ``max_depth``; a split needs ``min_child_weight`` hessian on each
  side and a gain above ``gamma``; leaves are -G / (H + lambda), shrunk by ``learning_rate``;
* rows and features are subsampled per tree (stochastic gradient boosting), with a seeded RNG
  so a run is reproducible;
* with a validation set, boosting stops after ``early_stopping`` rounds without improving its
  loss and keeps the best round.

A fitted model serialises to plain lists (``to_json``), small enough for the report: the
dashboard's JavaScript evaluates the same trees.
"""
from __future__ import annotations

import math
import random

MISSING = 0


def _is_missing(v) -> bool:
    return v is None or (isinstance(v, float) and v != v)


class Binner:
    """Quantile cut points per feature; ``transform`` maps a row to bin indices (0 = missing)."""

    def __init__(self, max_bins: int = 32):
        self.max_bins = max_bins
        self.cuts: list[list[float]] = []

    def fit(self, X: list[list]) -> "Binner":
        nf = len(X[0]) if X else 0
        self.cuts = []
        for j in range(nf):
            vals = sorted(float(r[j]) for r in X if not _is_missing(r[j]))
            cuts: list[float] = []
            if vals:
                distinct = sorted(set(vals))
                if len(distinct) <= self.max_bins - 1:
                    cuts = [(a + b) / 2 for a, b in zip(distinct, distinct[1:])]
                else:
                    n = len(vals)
                    for k in range(1, self.max_bins - 1):
                        c = vals[min(n - 1, k * n // (self.max_bins - 1))]
                        if not cuts or c > cuts[-1]:
                            cuts.append(c)
            self.cuts.append(cuts)
        return self

    def bin_of(self, j: int, v) -> int:
        if _is_missing(v):
            return MISSING
        cuts, v = self.cuts[j], float(v)
        lo, hi = 0, len(cuts)
        while lo < hi:                      # first cut >= v: bins are (cut[k-1], cut[k]]
            mid = (lo + hi) // 2
            if cuts[mid] < v:
                lo = mid + 1
            else:
                hi = mid
        return lo + 1

    def columns(self, X: list[list]) -> list[list[int]]:
        """Bin indices column by column (the layout the histogram loop wants)."""
        return [[self.bin_of(j, r[j]) for r in X] for j in range(len(self.cuts))]

    def n_bins(self, j: int) -> int:
        return len(self.cuts[j]) + 2


class Tree:
    """Flat arrays: node k splits on feature[k] at threshold[k] (value <= threshold goes left),
    missing values go left when nan_left[k]; a leaf has feature -1 and its value."""
    __slots__ = ("feature", "threshold", "nan_left", "left", "right", "value")

    def __init__(self):
        self.feature: list[int] = []
        self.threshold: list[float] = []
        self.nan_left: list[bool] = []
        self.left: list[int] = []
        self.right: list[int] = []
        self.value: list[float] = []

    def add(self, feature=-1, threshold=0.0, nan_left=True, value=0.0) -> int:
        self.feature.append(feature)
        self.threshold.append(threshold)
        self.nan_left.append(nan_left)
        self.left.append(-1)
        self.right.append(-1)
        self.value.append(value)
        return len(self.feature) - 1

    def predict(self, row) -> float:
        k = 0
        f = self.feature
        while f[k] >= 0:
            v = row[f[k]]
            if _is_missing(v):
                k = self.left[k] if self.nan_left[k] else self.right[k]
            else:
                k = self.left[k] if v <= self.threshold[k] else self.right[k]
        return self.value[k]

    def to_json(self) -> list:
        return [self.feature, [round(t, 6) for t in self.threshold], [int(b) for b in self.nan_left], self.left,
                self.right, [round(v, 6) for v in self.value]]

    @classmethod
    def from_json(cls, data) -> "Tree":
        t = cls()
        t.feature, t.threshold, nl, t.left, t.right, t.value = (list(x) for x in data)
        t.nan_left = [bool(b) for b in nl]
        return t


class GBDT:
    """A boosted ensemble: ``base`` + sum of trees. ``features`` names the columns."""

    def __init__(self, features: list[str], base: float = 0.0):
        self.features = list(features)
        self.base = base
        self.trees: list[Tree] = []
        self.gain: dict[str, float] = {}

    def predict(self, row) -> float:
        # one pass over every tree with locals bound: a coverage grid scores ~10^5 links
        row = [None if (v is None or v != v) else v for v in row]
        s = self.base
        for t in self.trees:
            feat, thr, nl, left, right = t.feature, t.threshold, t.nan_left, t.left, t.right
            k = 0
            f = feat[0]
            while f >= 0:
                v = row[f]
                if v is None:
                    k = left[k] if nl[k] else right[k]
                elif v <= thr[k]:
                    k = left[k]
                else:
                    k = right[k]
                f = feat[k]
            s += t.value[k]
        return s

    def predict_many(self, X) -> list[float]:
        return [self.predict(r) for r in X]

    def importance(self) -> list[tuple[str, float]]:
        total = sum(self.gain.values()) or 1.0
        return sorted(((k, v / total) for k, v in self.gain.items()), key=lambda kv: -kv[1])

    def to_json(self) -> dict:
        return {"features": self.features, "base": round(self.base, 6), "trees": [t.to_json() for t in self.trees]}

    @classmethod
    def from_json(cls, data: dict) -> "GBDT":
        m = cls(data["features"], data.get("base", 0.0))
        m.trees = [Tree.from_json(t) for t in data["trees"]]
        return m


def _build_tree(cols, binner, g, h, rows, feats, p) -> tuple[Tree, dict]:
    """One tree on the rows ``rows``, with the split gain it earned per feature index."""
    tree = Tree()
    lam, mcw, gamma, depth_max = p["reg_lambda"], p["min_child_weight"], p["gamma"], p["max_depth"]
    gains: dict[int, float] = {}
    root = tree.add(value=0.0)
    frontier = [(root, rows)]
    leaves: list[tuple[int, list[int]]] = []
    for depth in range(depth_max + 1):
        nxt = []
        for node, idx in frontier:
            G = sum(g[i] for i in idx)
            H = sum(h[i] for i in idx)
            best = None
            if depth < depth_max and H >= 2 * mcw and len(idx) >= 2:
                parent = G * G / (H + lam)
                for j in feats:
                    nb = binner.n_bins(j)
                    hg, hh = [0.0] * nb, [0.0] * nb
                    col = cols[j]
                    for i in idx:
                        b = col[i]
                        hg[b] += g[i]
                        hh[b] += h[i]
                    g_nan, h_nan = hg[0], hh[0]
                    gl = hl = 0.0
                    for b in range(1, nb - 1):        # split after bin b
                        gl += hg[b]
                        hl += hh[b]
                        if hl == 0.0:
                            continue
                        gr, hr = G - gl - g_nan, H - hl - h_nan
                        if hr <= 0.0:
                            break
                        for nan_left in ((True, False) if h_nan > 0 else (True,)):
                            GL, HL = (gl + g_nan, hl + h_nan) if nan_left else (gl, hl)
                            GR, HR = G - GL, H - HL
                            if HL < mcw or HR < mcw:
                                continue
                            gain = GL * GL / (HL + lam) + GR * GR / (HR + lam) - parent
                            if gain > gamma and (best is None or gain > best[0]):
                                best = (gain, j, b, nan_left)
            if best is None:
                tree.value[node] = -G / (H + lam) * p["learning_rate"]
                leaves.append((node, idx))
                continue
            gain, j, b, nan_left = best
            gains[j] = gains.get(j, 0.0) + gain
            cuts = binner.cuts[j]
            tree.feature[node] = j
            tree.threshold[node] = cuts[b - 1] if b - 1 < len(cuts) else math.inf
            tree.nan_left[node] = nan_left
            col = cols[j]
            li = [i for i in idx if (col[i] == 0 and nan_left) or (col[i] != 0 and col[i] <= b)]
            ri = [i for i in idx if not ((col[i] == 0 and nan_left) or (col[i] != 0 and col[i] <= b))]
            lk, rk = tree.add(), tree.add()
            tree.left[node], tree.right[node] = lk, rk
            nxt += [(lk, li), (rk, ri)]
        frontier = nxt
        if not frontier:
            break
    return tree, gains


def fit(X: list[list], objective, *, features: list[str], X_val=None, val_objective=None, val_loss=None,
        n_rounds: int = 200, learning_rate: float = 0.08, max_depth: int = 4, min_child_weight: float = 5.0,
        reg_lambda: float = 5.0, gamma: float = 0.0, subsample: float = 0.8, colsample: float = 0.8,
        early_stopping: int = 25, max_bins: int = 32, base: float = 0.0, seed: int = 11, binner: Binner | None = None) -> GBDT:
    """Boost trees on ``objective(F) -> (g, h)``, F the current scores of the training rows.

    ``val_loss(F_val) -> float`` with ``X_val`` enables early stopping (the model keeps its best
    round). ``base`` is the starting score of every row."""
    p = {"learning_rate": learning_rate, "max_depth": max_depth, "min_child_weight": min_child_weight,
         "reg_lambda": reg_lambda, "gamma": gamma}
    binner = binner or Binner(max_bins).fit(X)
    cols = binner.columns(X)
    n, nf = len(X), len(features)
    rng = random.Random(seed)
    model = GBDT(features, base)
    F = [base] * n
    Fv = [base] * len(X_val) if X_val is not None else None
    best_loss, best_round, gains_at = math.inf, 0, {}
    all_rows = list(range(n))
    total_gain: dict[int, float] = {}
    for r in range(n_rounds):
        g, h = objective(F)
        rows = [i for i in all_rows if rng.random() < subsample] if subsample < 1 else all_rows
        feats = [j for j in range(nf) if rng.random() < colsample] if colsample < 1 else list(range(nf))
        if not feats:
            feats = [rng.randrange(nf)]
        tree, gains = _build_tree(cols, binner, g, h, rows, feats, p)
        if len(tree.feature) == 1 and abs(tree.value[0]) < 1e-12:
            break
        model.trees.append(tree)
        for j, v in gains.items():
            total_gain[j] = total_gain.get(j, 0.0) + v
        for i in all_rows:
            F[i] += tree.predict(X[i])
        if Fv is not None:
            for i, row in enumerate(X_val):
                Fv[i] += tree.predict(row)
            loss = val_loss(Fv)
            if loss < best_loss - 1e-9:
                best_loss, best_round = loss, len(model.trees)
                gains_at = dict(total_gain)
            elif len(model.trees) - best_round >= early_stopping:
                break
    if Fv is not None:
        model.trees = model.trees[:best_round]
        total_gain = gains_at
    model.gain = {features[j]: v for j, v in total_gain.items()}
    model.best_loss = best_loss if Fv is not None else None
    return model
