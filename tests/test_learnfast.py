"""The learned layer on arrays (learnfast.py) against the Python reference: link posteriors of
every kind of link, the score and the Newton objective, XGBoost's trees read back as ml trees,
and learn.fit end to end. Skipped without NumPy and XGBoost."""
import math
import os
import random
import unittest

from meshinsight import accel, learn as LR, ml

try:
    from meshinsight import learnfast as LF
    OK = LF.available()
except ImportError:          # pragma: no cover
    OK = False


def setUpModule():
    if not OK:
        raise unittest.SkipTest("NumPy and XGBoost are not installed")


def random_links(rng, n=300):
    out = []
    for i in range(n):
        kind = i % 6
        y = [round(rng.gauss(-4, 5), 1) for _ in range(rng.randint(1, 40))] if kind in (0, 1, 2) else []
        rc = [round(rng.gauss(8, 2), 1) for _ in range(rng.randint(1, 12))] if kind in (1, 4) else []
        att = succ = None
        if kind in (2, 3, 5):
            succ = len(y) if kind == 2 else 0
            att = succ + rng.randint(1, 400) if kind != 5 else succ + rng.randint(1, 3)
        if kind == 4:
            succ, att = len(rc) + 2, len(rc) + 9
        out.append({"y": y, "rc": rc, "att": att, "succ": succ, "d": rng.uniform(0.5, 40)})
    return out


class TestPosterior(unittest.TestCase):
    def test_every_kind_of_link_matches(self):
        rng = random.Random(5)
        links = random_links(rng)
        stats = [LR.link_stats(L) for L in links]
        rho = [rng.uniform(0.5, 0.95) for _ in links]
        pi = [rng.uniform(0.0, 0.6) for _ in links]
        mu = [rng.gauss(-6, 8) for _ in links]
        omega, c = 2.0, -12.0
        for nu in (None, 4.0):
            arr = LF.Links(stats, rho, pi, omega, c, nu=nu)
            for tau in (4.0, 9.0):
                E, V, LZ, R, G, H = arr.posterior(mu, tau)
                for i, S in enumerate(stats):
                    e, v, lz, r, g, h = LR.posterior(S, mu[i], tau, omega, c, rho[i], pi[i], nu)
                    with self.subTest(i=i, tau=tau, nu=nu):
                        self.assertAlmostEqual(E[i], e, delta=1e-6 * max(1, abs(e)))
                        self.assertAlmostEqual(V[i], v, delta=1e-6 * max(1, abs(v)))
                        self.assertAlmostEqual(LZ[i], lz, delta=1e-6 * max(1, abs(lz)))
                        self.assertAlmostEqual(R[i], r, delta=1e-9)
                        self.assertAlmostEqual(G[i], g, delta=1e-6 * max(1, abs(g)))
                        self.assertAlmostEqual(H[i], h, delta=1e-6 * max(1, abs(h)))

    def test_score_and_objective_match(self):
        rng = random.Random(8)
        links = random_links(rng, 120)
        stats = [LR.link_stats(L) for L in links]
        rho, pi = [0.8] * len(links), [0.2] * len(links)
        m = [rng.gauss(-5, 6) for _ in links]
        model = {"tau": 7.0, "omega": 2.0, "c": -11.0}
        idx = list(range(0, len(links), 2))
        F0 = [rng.gauss(0, 2) for _ in idx]
        for nu in (None, 4.0):
            ref = LR.Problem(stats, m, None, rho, pi, model, nu)
            fast = LF.Problem(LF.Links(stats, rho, pi, model["omega"], model["c"], nu=nu), m, model)
            F = list(F0)
            self.assertAlmostEqual(fast.score(idx, F), ref.score(idx, F), delta=1e-6)
            self.assertAlmostEqual(fast.score(idx, F, 5.0), ref.score(idx, F, 5.0), delta=1e-6)
            w = [rng.uniform(0.05, 1.0) for _ in idx]          # learn.position_trust weights
            for weights in (None, w):
                F = list(F0)
                fr, ff = ref.objective(idx, 3, weights=weights), fast.objective(idx, 3, weights=weights)
                for _ in range(4):
                    (g1, h1), (g2, h2) = fr(F), ff(F)
                    for a, b in zip(g1, g2):
                        self.assertAlmostEqual(a, float(b), delta=1e-7)
                    for a, b in zip(h1, h2):
                        self.assertAlmostEqual(a, float(b), delta=1e-7)
                    F = [f + 0.3 for f in F]
            # a weight scales the link's gradient and curvature, nothing else
            (g0, h0), (gw, hw) = ref.objective(idx, 3)(list(F0)), ref.objective(idx, 3, weights=w)(list(F0))
            for a, b, c, d, k in zip(g0, gw, h0, hw, w):
                self.assertAlmostEqual(b, k * a, delta=1e-12)
                self.assertAlmostEqual(d, k * c, delta=1e-12)


class TestTrees(unittest.TestCase):
    def test_xgboost_trees_read_back_exactly(self):
        import numpy as np
        import xgboost as xgb
        rng = random.Random(3)
        X = [[rng.uniform(0, 3), rng.choice([None, rng.gauss(0, 2)]), rng.uniform(-5, 5)] for _ in range(800)]
        y = [(2.0 if r[0] > 1.4 else -1.0) + (1.5 if r[1] is None else 0.3 * r[1]) + rng.gauss(0, 0.3) for r in X]
        obj = lambda F: ([f - t for f, t in zip(F, y)], [1.0] * len(F))
        Xn = [[math.nan if v is None else v for v in r] for r in X]
        gb = LF.boost(Xn, obj, features=["a", "b", "c"], n_rounds=60, learning_rate=0.2, max_depth=3,
                      min_child_weight=1.0, reg_lambda=1.0, subsample=1.0, colsample=1.0)
        self.assertEqual(len(gb.trees), 60)
        py = [gb.predict(r) for r in X]
        arr = LF.predict(gb, Xn)
        for a, b in zip(py, arr):
            self.assertAlmostEqual(a, float(b), delta=1e-9)
        rmse = math.sqrt(sum((a - t) ** 2 for a, t in zip(py, y)) / len(y))
        self.assertLess(rmse, 0.6)
        back = ml.GBDT.from_json(gb.to_json())
        self.assertAlmostEqual(back.predict(X[0]), py[0], delta=1e-5)
        self.assertIn("a", gb.gain)

    def test_early_stopping_keeps_the_best_round(self):
        rng = random.Random(4)
        X = [[rng.uniform(0, 1)] for _ in range(600)]
        y = [rng.gauss(0, 1) for _ in X]          # nothing to learn: validation loss rises quickly
        Xv = [[rng.uniform(0, 1)] for _ in range(300)]
        yv = [rng.gauss(0, 1) for _ in Xv]
        obj = lambda F: ([f - t for f, t in zip(F, y)], [1.0] * len(F))
        val = lambda Fv: sum((f - t) ** 2 for f, t in zip(Fv, yv))
        gb = LF.boost(X, obj, features=["a"], X_val=Xv, val_loss=val, n_rounds=300, learning_rate=0.3, max_depth=4,
                      min_child_weight=1.0, reg_lambda=0.0, subsample=1.0, colsample=1.0, early_stopping=10)
        self.assertLess(len(gb.trees), 60)


class TestFit(unittest.TestCase):
    def test_fit_learns_on_the_fast_path(self):
        from tests.test_learn import TestLinkLayer as TestLayer1
        case = TestLayer1("test_learns_an_antenna_pattern_out_of_fold")
        self.assertTrue(LR.fast())
        case.test_learns_an_antenna_pattern_out_of_fold()


if __name__ == "__main__":
    unittest.main()
