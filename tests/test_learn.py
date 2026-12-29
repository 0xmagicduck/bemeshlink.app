"""The learned layer: pure-Python boosted trees (ml.py), the censored link likelihood and the
residual trees fitted on it (learn.py), and wardriving switching it on for handhelds, with the
spatial field correcting what is left (wardrive.py)."""
import json
import math
import random
import statistics
import unittest
from unittest import mock

from meshinsight import learn as LR
from meshinsight import ml
from meshinsight import radio as R
from meshinsight import wardrive as WD
from meshinsight.coverage import Reach
from meshinsight.planner import Proj
from meshinsight.radio import mean_snr, p_open

NOW = 1796400000.0


class TestBoostedTrees(unittest.TestCase):
    def data(self, n, seed):
        rng = random.Random(seed)
        X, y = [], []
        for _ in range(n):
            a, b = rng.random(), rng.random()
            missing = rng.random() < 0.2
            X.append([a, None if missing else b, rng.random()])
            y.append(3.0 * (a > 0.5) + (-2.0 if missing else 1.5 * b) + rng.gauss(0, 0.1))
        return X, y

    def squared(self, y):
        return lambda F: ([f - t for f, t in zip(F, y)], [1.0] * len(y))

    def test_learns_steps_missing_values_and_round_trips(self):
        X, y = self.data(600, 1)
        Xv, yv = self.data(200, 2)
        gb = ml.fit(X, self.squared(y), features=["a", "b", "noise"], X_val=Xv,
                    val_loss=lambda F: sum((f - t) ** 2 for f, t in zip(F, yv)) / len(yv), n_rounds=300, max_depth=3)
        rmse = math.sqrt(sum((gb.predict(r) - t) ** 2 for r, t in zip(Xv, yv)) / len(yv))
        self.assertLess(rmse, 0.35)
        self.assertAlmostEqual(gb.predict([0.8, None, 0.5]) - gb.predict([0.2, None, 0.5]), 3.0, delta=0.4)
        self.assertLess(gb.predict([0.8, None, 0.5]), gb.predict([0.8, 0.9, 0.5]))      # missing goes its own way
        self.assertEqual(gb.importance()[-1][0], "noise")
        back = ml.GBDT.from_json(json.loads(json.dumps(gb.to_json())))
        for r in Xv[:50]:
            self.assertAlmostEqual(back.predict(r), gb.predict(r), places=4)
        self.assertEqual(gb.predict([0.3, float("nan"), 0.1]), gb.predict([0.3, None, 0.1]))

    def test_early_stopping_keeps_the_best_round(self):
        X, y = self.data(80, 3)
        Xv, yv = self.data(80, 4)
        loss = lambda F: sum((f - t) ** 2 for f, t in zip(F, yv)) / len(yv)
        gb = ml.fit(X, self.squared(y), features=["a", "b", "noise"], X_val=Xv, val_loss=loss, n_rounds=400,
                    learning_rate=0.3, max_depth=4, min_child_weight=1.0, reg_lambda=0.0, early_stopping=10)
        self.assertLess(len(gb.trees), 400)
        self.assertAlmostEqual(loss(gb.predict_many(Xv)), gb.best_loss, places=9)


class TestLinkLikelihood(unittest.TestCase):
    def test_posterior_follows_the_data_and_silence(self):
        S = LR.link_stats({"y": [2.0, 4.0, 3.0, 3.5, 2.5] * 20, "rc": [], "att": None, "succ": None, "d": 3.0})
        E, V, ll, blocked, _, _ = LR.posterior(S, -5.0, 6.0, 3.0, -10.0, 0.9, 0.2)
        self.assertAlmostEqual(E, 3.0, delta=0.2)
        self.assertLess(V, 0.2)
        self.assertEqual(blocked, 0.0)
        silent = LR.link_stats({"y": [], "rc": [], "att": 400, "succ": 0, "d": 10.0})
        lls = [LR.posterior(silent, mu, 6.0, 3.0, -10.0, 0.9, 0.2)[2] for mu in (-30.0, -15.0, 0.0)]
        self.assertEqual(lls, sorted(lls, reverse=True))           # silence is likelier when the link is weak
        E2, _, _, blocked2, _, _ = LR.posterior(silent, 0.0, 6.0, 3.0, -10.0, 0.9, 0.2)
        self.assertLess(E2, 0.0)
        self.assertGreater(blocked2, 0.2)                           # a strong link that stays silent is blocked

    def test_t_shadowing_integrates_the_student_t(self):
        """The scale mixture against the t density integrated on a fine grid, for a link heard close
        to its prior mean, one far above it, one pinned (censored values only) and one counted.
        Eight scales give the marginal within 0.01 nat; the pinned link's t posterior reaches far
        above its censoring point, where the widest scales' grids are coarse (0.03 nat, and only
        its marginal is compared)."""
        tau, om, c, nu, mu = 8.0, 2.5, -13.0, 4.0, -6.0
        links = [{"y": [-4.0, -7.5, -5.0], "rc": [], "att": None, "succ": None},
                 {"y": [48.0, 52.0], "rc": [], "att": None, "succ": None},
                 {"y": [], "rc": [10.0, 10.0, 11.0], "att": None, "succ": None},
                 {"y": [-11.0], "rc": [], "att": 40, "succ": 1}]
        lt = math.lgamma((nu + 1) / 2) - math.lgamma(nu / 2) - 0.5 * math.log(nu * math.pi * tau * tau)
        for L in links:
            S = LR.link_stats({**L, "d": 5.0})
            E, V, lz, blocked, G, H = LR.posterior(S, mu, tau, om, c, 0.9, 0.2, nu)
            step, acc = 0.01, []
            for k in range(int(400 / step)):
                eta = -200.0 + k * step
                lp = lt - (nu + 1) / 2 * math.log1p((eta - mu) ** 2 / (nu * tau * tau))
                lp += sum(-0.5 * ((y - eta) / om) ** 2 - math.log(om * math.sqrt(2 * math.pi)) for y in S["y"])
                lp += sum(math.log(max(R.Phi((eta - u) / om), 1e-300)) for u in S["rc"])
                P = R.Phi((eta - c) / om)
                k_tr = len(S["y"]) + len(S["rc"]) - (S["succ"] or 0)
                f = max((S["att"] or 0) - (S["succ"] or 0), 0)
                lp += -k_tr * math.log(max(P, 1e-300)) + f * math.log(max(1.0 - 0.9 * P, 1e-300))
                acc.append((eta, lp))
            top = max(v for _, v in acc)
            z = sum(math.exp(v - top) for _, v in acc)
            m1 = sum(e * math.exp(v - top) for e, v in acc) / z
            m2 = sum((e - m1) ** 2 * math.exp(v - top) for e, v in acc) / z
            with self.subTest(L=L):
                self.assertEqual(blocked, 0.0)
                self.assertAlmostEqual(lz, math.log(0.8) + top + math.log(z * step), delta=0.01 if S["y"] else 0.035)
                if S["y"]:
                    self.assertAlmostEqual(E, m1, delta=0.05)
                    self.assertAlmostEqual(V, m2, delta=0.1 * m2)
                # G is the score of the marginal in units of tau^2; H a positive curvature no smaller
                # than the observed information
                h = 0.01
                up = LR.posterior(S, mu + h, tau, om, c, 0.9, 0.2, nu)[2]
                dn = LR.posterior(S, mu - h, tau, om, c, 0.9, 0.2, nu)[2]
                self.assertAlmostEqual(G / (tau * tau), (up - dn) / (2 * h), delta=2e-3)
                self.assertGreaterEqual(H, -1e-9)
                self.assertGreaterEqual(H / (tau * tau) + 1e-3, -(up - 2 * lz + dn) / (h * h))

    def test_t_shadowing_bounds_an_outlier_pull(self):
        """A link heard 60 dB above its prior mean (a mis-resolved hop, a wrong position): the
        Gaussian prior pulls the trees by the full 60 dB, the t barely, and gives it a better
        marginal than the Gaussian does."""
        S = LR.link_stats({"y": [54.0, 55.0, 53.0], "rc": [], "att": None, "succ": None, "d": 20.0})
        gauss = LR.posterior(S, -6.0, 8.0, 2.5, -13.0, 0.9, 0.2)
        t = LR.posterior(S, -6.0, 8.0, 2.5, -13.0, 0.9, 0.2, 4.0)
        self.assertGreater(gauss[4], 50.0)
        self.assertLess(t[4], 15.0)
        self.assertGreater(t[2], gauss[2] + 20.0)
        silent = LR.link_stats({"y": [], "rc": [], "att": 300, "succ": 0, "d": 10.0})
        self.assertEqual(LR.posterior(silent, -6.0, 8.0, 2.5, -13.0, 0.9, 0.2, 4.0),
                         LR.posterior(silent, -6.0, 8.0, 2.5, -13.0, 0.9, 0.2))   # silent pairs stay Gaussian

    def test_auc_ranks_heard_pairs_above_silent_ones(self):
        S = [{"silent": s} for s in (False, True, False, True, False)]
        m = [3.0, 1.0, 2.0, 2.0, -1.0]
        # pairs (heard, silent): (3,1) (3,2) (2,1) (2,2: tie) (-1,1) (-1,2) -> 3.5 of 6
        self.assertAlmostEqual(LR._auc(S, m, [0.0] * 5, range(5)), round(3.5 / 6, 4))
        self.assertEqual(LR._auc(S, m, [0.0, 0.0, 0.0, 0.0, 9.0], range(5)), round(5.5 / 6, 4))
        self.assertIsNone(LR._auc(S, m, [0.0] * 5, [0, 2]))

    def test_sectors_match_the_compass(self):
        a = (50.85, 4.35)
        self.assertEqual(LR.sector(a, (50.95, 4.35)), 0)
        self.assertEqual(LR.sector(a, (50.85, 4.50)), 2)
        self.assertEqual(LR.sector(a, (50.75, 4.35)), 4)
        self.assertEqual(LR.sector(a, (50.85, 4.20)), 6)


def simulate(masked: bool, seed: int = 5):
    """Transmitters and counting receivers around Brussels; with ``masked`` every transmitter loses
    12 dB towards two compass sectors of its own (an antenna pattern the physical model cannot see)."""
    rng = random.Random(seed)
    P = Proj(50.85, 4.35)
    locs, mask = {}, {}
    for i in range(36):
        locs[f"t{i:02d}"] = P.ll(rng.uniform(-20, 20), rng.uniform(-20, 20))
        mask[f"t{i:02d}"] = rng.randrange(8)
    for j in range(10):
        locs[f"r{j}"] = P.ll(rng.uniform(-20, 20), rng.uniform(-20, 20))
    links = R.RadioLinks()
    links.censor_rx = {f"r{j}" for j in range(10)}
    for i in range(36):
        for j in range(10):
            tx, rx = f"t{i:02d}", f"r{j}"
            d = max(0.3, math.hypot(*(a - b for a, b in zip(P.xy(*locs[tx]), P.xy(*locs[rx])))))
            eta = 30 - 30 * math.log10(d) + rng.gauss(0, 3)
            if masked and LR.sector(locs[tx], locs[rx]) in (mask[tx], (mask[tx] + 1) % 8):
                eta -= 12
            ok = 0
            for _ in range(40):
                v = rng.gauss(eta, 2.5)
                if v >= -11:
                    ok += 1
                    links.add(tx, rx, min(15, v), v >= 15, "obs", d)
            links.attempt(tx, rx, True, d, count=ok)
            links.attempt(tx, rx, False, d, count=40 - ok)
    pairs = links.links()
    model = R.fit(pairs, -11, boot=4, keep_state=True)
    return model, pairs, locs


class TestLinkHistory(unittest.TestCase):
    """Days of radio links kept in the store and merged for the learned layer."""

    def link(self, n, att=None, succ=None, rc=0, base=5.0):
        return {"tx": "a" * 64, "rx": "b" * 64, "d": 4.2, "y": [base + (k % 7) * 0.5 for k in range(n)],
                "rc": [20.0] * rc, "att": att, "succ": succ, "kinds": ["obs"]}

    def test_a_day_keeps_a_sample_and_its_counts(self):
        row = LR.compact_link(self.link(1000, att=1300, succ=1000, rc=50))
        tx, rx, d, kinds, y, rc, n_y, n_rc, att, succ = row
        self.assertEqual((n_y, n_rc, att, succ, kinds, d), (1000, 50, 1300, 1000, "obs", 4.2))
        self.assertLessEqual(len(json.loads(y)) + len(json.loads(rc)), LR.DAY_SAMPLE)
        self.assertGreater(len(json.loads(rc)), 0)

    def test_merging_days_keeps_the_attempt_balance(self):
        rows = [(NOW - 86400 * k, *LR.compact_link(self.link(n, att=a, succ=s))) for k, (n, a, s) in
                enumerate([(1000, 2000, 1000), (10, 20, 10), (0, 300, 0)])]
        rows[2] = (rows[2][0], *LR.compact_link({**self.link(0), "att": 300, "succ": 0}))
        (L,) = LR.merge_days(rows)
        self.assertEqual(L["days"], 3)
        self.assertLessEqual(len(L["y"]), LR.MERGED_SAMPLE + 1)
        # decodes no attempt explains stay at zero, and about half the attempts still fail
        self.assertAlmostEqual(len(L["y"]) + len(L["rc"]) - L["succ"], 0.0, delta=1e-6)
        self.assertGreater(L["att"] - L["succ"], 0.4 * len(L["y"]))
        # the busy day weighs as much as its readings: its whole day sample is kept, the quiet day
        # gives one value
        self.assertEqual(len(L["y"]), LR.DAY_SAMPLE + 1)

    def test_relay_days_keep_their_decodes_and_misses(self):
        relay = {**self.link(0), "att": 400, "succ": 100, "kinds": ["relay"]}
        quiet = {**self.link(0), "att": 500, "succ": 0, "kinds": ["relay"]}
        rows = [(NOW - 86400 * k, *LR.compact_link(L)) for k, L in enumerate([relay, quiet, quiet])]
        (L,) = LR.merge_days(rows)
        # the pair decoded: nothing caps the misses of its quiet days
        self.assertEqual((L["y"], L["att"], L["succ"]), ([], 1400.0, 100.0))

    def test_a_pair_that_never_decoded_keeps_capped_failures(self):
        rows = [(NOW - 86400 * k, *LR.compact_link({**self.link(0), "att": 500, "succ": 0})) for k in range(3)]
        (L,) = LR.merge_days(rows)
        self.assertEqual((L["y"], L["rc"]), ([], []))
        self.assertEqual(L["att"], LR.SILENT_ATT_CAP)
        self.assertEqual(L["succ"], 0.0)

    def test_the_store_keeps_one_day_a_day(self):
        import tempfile
        from pathlib import Path
        from meshinsight.analysis import Analyzer
        from meshinsight.store import Store
        with tempfile.TemporaryDirectory() as tmp:
            st = Store(Path(tmp) / "m.db")
            an = Analyzer.__new__(Analyzer)
            an.W, an.store, an.persist_out = 24.0, st, {}
            an.radio = {"links": [self.link(12, att=20, succ=12)]}
            an.now = NOW
            self.assertEqual(an.link_history(), NOW)
            st.put_link_day(*an.persist_out["link_day"])
            an.persist_out = {}
            an.now = NOW + 6 * 3600              # the window overlaps the day kept
            self.assertIsNone(an.link_history())
            an.now = NOW + 86400
            self.assertEqual(an.link_history(), NOW + 86400)
            rows = st.link_days()
            self.assertEqual(len(rows), 1)
            (L,) = LR.merge_days(rows)
            self.assertEqual((L["att"], L["succ"], len(L["y"])), (20, 12, 12))
            st.close()


class TestLearnedSettings(unittest.TestCase):
    def test_the_analysis_passes_only_the_configured_settings(self):
        """learn.fit lays the config over its defaults, which differ on the array path
        (learnfast.XGB_DEFAULTS): the analysis must not pin the pure Python ones."""
        import tempfile
        from pathlib import Path
        from meshinsight.analysis import Analyzer
        from meshinsight.store import Store
        seen = {}

        def fake_fit(base, links, locs, geo, cfg=None, prior=None, device=None, pos_sd=None):
            seen["cfg"] = cfg
            return {"ok": False, "reason": "test"}
        saved = LR.fit, LR.history_baseline
        LR.fit, LR.history_baseline = fake_fit, lambda model, links, **kw: {"tau": model["tau"]}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                st = Store(Path(tmp) / "m.db")
                an = Analyzer.__new__(Analyzer)
                an.cfg = {"learned": {"seed": 5}}
                an.store, an.persist_out, an.now, an.bw = st, {}, NOW, 62.5
                an.radio = {"model": {"ok": True, "tau": 8.0}, "links": [TestLinkHistory.link(None, 12)]}
                an.terrain_links = an.clutter_links = None
                an.dist = lambda tx, rx: 5.0
                an._link_terrain = lambda links: None
                an.loc_of = lambda pk: (50.85, 4.35)
                self.assertEqual(an.learned_model(), {"ok": False, "reason": "test"})
                st.close()
        finally:
            LR.fit, LR.history_baseline = saved
        self.assertEqual(seen["cfg"], {"seed": 5})


class TestLinkLayer(unittest.TestCase):
    CFG = {"rounds": 60, "folds": 4, "estep_every": 5}

    def test_learns_an_antenna_pattern_out_of_fold(self):
        model, pairs, locs = simulate(True)
        out = LR.fit(model, pairs, locs, LR.Geo(), self.CFG)
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["applied"], out["cv"])
        self.assertGreater(out["cv"]["gain_per_link"], 0.05)
        self.assertLess(out["cv"]["rmse_heard_learned"], out["cv"]["rmse_heard_physical"])
        self.assertGreater(out["cv"]["auc_learned"], out["cv"]["auc_physical"])
        self.assertEqual(out["cv"]["shadow_nu"], LR.SHADOW_NU)
        top = [k for k, _ in out["cv"]["importance"][:3]]
        self.assertIn("te_tx", top)
        self.assertLessEqual(out["tau"], model["tau"])
        json.dumps(out, allow_nan=False)
        # the kept trees serve the next runs: only the sector residuals are recomputed
        again = LR.fit(model, pairs, locs, LR.Geo(), self.CFG, prior={**out, "trained": NOW})
        self.assertFalse(again["fresh"])
        self.assertEqual(again["trees"], out["trees"])
        self.assertEqual(again["applied"], out["applied"])

    def test_position_trust_weighs_short_links_by_their_ends(self):
        trust = lambda d, sd=0.3: LR.position_trust(d, sd, sd, -30.0, 9.0)
        self.assertLess(trust(0.3), 0.5)
        self.assertLess(trust(0.3), trust(1.0))
        self.assertLess(trust(1.0), trust(10.0))
        self.assertGreater(trust(10.0), 0.98)
        self.assertEqual(trust(0.1), trust(0.3))              # the distance law is flat below 300 m
        self.assertGreater(trust(0.5, 0.02), trust(0.5))      # a node localization.py placed counts more
        model, pairs, locs = simulate(True)
        cfg = {**self.CFG, "shadow_nu": None, "rounds": 20}
        plain = LR.fit(model, pairs, locs, LR.Geo(), cfg)
        self.assertEqual(plain["cv"]["trust"], {"position_sd_km": None, "mean_weight": 1.0, "under_half": 0})
        out = LR.fit(model, pairs, locs, LR.Geo(), {**cfg, "position_sd_km": 3.0})
        self.assertLess(out["cv"]["trust"]["mean_weight"], 1.0)
        self.assertGreater(out["cv"]["trust"]["under_half"], 0)
        self.assertNotEqual(out["trees"], plain["trees"])
        placed = LR.fit(model, pairs, locs, LR.Geo(), {**cfg, "position_sd_km": 3.0}, pos_sd={pk: 0.01 for pk in locs})
        self.assertGreater(placed["cv"]["trust"]["mean_weight"], out["cv"]["trust"]["mean_weight"])
        # held-out scores count every link once, whatever its weight in the fit
        self.assertEqual(out["cv"]["n_links"], plain["cv"]["n_links"])

    def test_history_keeps_the_window_physics(self):
        # the window's model saw every node but one; the history adds that node's links
        model, pairs, locs = simulate(True)
        gone = pairs[0]["tx"]
        window = {k: v for k, v in model.items() if k != "_state"}
        window["tx"] = {t: v for t, v in model["tx"].items() if t != gone}
        base = LR.history_baseline(window, pairs)
        self.assertEqual((base["mu"], base["beta"], base["tau"]), (model["mu"], model["beta"], model["tau"]))
        self.assertEqual(base["new_nodes"], 1)
        self.assertAlmostEqual(base["tx"][gone], model["tx"][gone], delta=2.5)
        for t, v in window["tx"].items():
            self.assertEqual(base["tx"][t], v)
        out = LR.fit(base, pairs, locs, LR.Geo(), self.CFG)
        self.assertTrue(out["applied"], out["cv"])

    def test_history_baseline_leaves_out_implausible_links(self):
        """A pair heard far above what free space allows at its distance (a hop resolved to the
        wrong node, a wrong position) is left out of the history, as radio.fit leaves it out of
        the window."""
        model, pairs, locs = simulate(True)
        window = {k: v for k, v in model.items() if k != "_state"}
        far = next(L for L in pairs if L["y"] and L["d"] > 10.0)
        bad = {**far, "y": [R.snr_ceiling(far["d"], 62.5) + 20.0] * 4, "rx": "ghost"}
        base = LR.history_baseline(window, pairs + [bad], bw_khz=62.5)
        self.assertEqual(base["implausible"], 1)
        self.assertNotIn((bad["tx"], "ghost"), base["eta"])
        kept = LR.history_baseline(window, pairs + [bad])
        self.assertEqual(kept["implausible"], 0)
        self.assertIn((bad["tx"], "ghost"), kept["eta"])

    def test_without_structure_the_gain_is_small(self):
        masked = LR.fit(*simulate(True), LR.Geo(), self.CFG)["cv"]["gain_per_link"]
        plain = LR.fit(*simulate(False), LR.Geo(), self.CFG)["cv"]["gain_per_link"]
        self.assertLess(plain, masked / 3)

    def test_tau_follows_the_held_out_links(self):
        self.assertEqual(LR.tau_scale({"tau_ratio": 1.01}, 8.0, 7.5), 1.0)       # out of fold the spread did not move
        self.assertEqual(LR.tau_scale({"tau_ratio": 0.3}, 8.0, 7.5), 0.5)
        self.assertAlmostEqual(LR.tau_scale({"tau_ratio": 0.8}, 8.0, 7.5), 0.8)
        self.assertAlmostEqual(LR.tau_scale(None, 8.0, 4.0), math.sqrt(0.75))     # no cv: the in-sample split

    def test_too_few_links_is_reported(self):
        model, pairs, locs = simulate(False)
        out = LR.fit(model, pairs, {}, LR.Geo(), self.CFG)
        self.assertEqual((out["ok"], out["reason"]), (False, "not-enough-links"))
        self.assertEqual(LR.fit({"ok": False}, pairs, locs, LR.Geo())["reason"], "no-radio-model")


def street_links(model, locs, level: float, seed: int = 11, n: int = 160, effects: dict | None = None):
    """Discoveries as wardrive.device_links gives them, drawn from the fitted model: the street
    device sits ``level`` dB over its assumed offset (-20 dB), and loses 12 dB more per decade of
    distance than a rooftop link (what street clutter does, and what no repeater link shows).
    ``effects``: {repeater: dB} how much better each repeater serves the street than its rooftop
    links say (its height over the roofs around it, its pattern towards the ground)."""
    rng = random.Random(seed)
    effects = effects or {}
    P = Proj(50.85, 4.35)
    txs = sorted(t for t in locs if t.startswith("t"))
    out = []
    for k in range(n):
        lat, lon = P.ll(rng.uniform(-15, 15), rng.uniform(-15, 15))
        for t in txs:
            d = max(0.3, math.hypot(*(a - b for a, b in zip(P.xy(lat, lon), P.xy(*locs[t])))))
            if d > 12:
                continue
            x = math.log10(d) - model["xbar"]
            eta = (model["mu"] + model["tx"].get(t, 0.0) - 20.0 + level + effects.get(t, 0.0) + model["beta"] * x - 12.0 * x
                   + rng.gauss(0, 3))
            y, rc = [], []
            att = 4
            for _ in range(att):
                v = rng.gauss(eta, 2.5)
                if v >= 10.0:
                    rc.append(10.0)             # pinned by the radio, no RSSI: a lower bound
                elif v >= model["c"]:
                    y.append(v)
            out.append({"tx": t, "rx": f"wd:0:{k}:0", "ext": False, "lat": lat, "lon": lon, "d": d, "y": y, "rc": rc,
                        "att": att, "succ": len(y) + len(rc), "kinds": ["wardrive"], "off": -20.0})
    return out


class TestStreetLinks(unittest.TestCase):
    """MeshMapper discoveries as street-level links: wardrive.device_links, then learn.fit.

    The street stage's folds, levels and held-out scores do not depend on the shadowing prior, and
    in pure Python the Student-t costs eight Gaussian posteriors per heard link (learnfast runs it
    in production; test_learnfast holds its posterior and objective to the arrays): these fits use
    the Gaussian prior, which keeps them as fast as before 2.22."""
    A, B, C = "a" * 64, "b" * 64, "c" * 64
    CFG = {**TestLinkLayer.CFG, "shadow_nu": None}

    def disc(self, ts, lat, lon, heard, ext=False):
        hears = [{"kind": "disc", "hop": pk[:4], "pubkey": pk, "snr": snr, "rssi": rssi, "remote_snr": None}
                 for pk, snr, rssi in heard]
        return {"id": ts, "type": "DISC", "ts": ts, "lat": lat, "lon": lon, "contributor": "brumesh", "contact": "0A0B0C0D",
                "external_antenna": int(ext), "radio_freq": None, "noisefloor": -115.0, "ok": int(bool(heard)), "hears": hears}

    def test_discoveries_become_street_links(self):
        locs = {self.A: (50.852, 4.352), self.B: (50.86, 4.37), self.C: (51.10, 4.35)}
        samples = [self.disc(1000, 50.850, 4.350, [(self.A, 5.0, -100.0), (self.B, 12.0, -80.0)]),
                   self.disc(1100, 50.8502, 4.3501, [(self.A, 3.0, -101.0)]),
                   self.disc(1200, 50.8501, 4.3502, []),
                   self.disc(1300, 51.099, 4.350, [(self.C, 1.0, -110.0)])]
        links = {(L["tx"], L["rx"]): L for L in WD.device_links(samples, locs, center=(50.85, 4.35), radius_km=40, band=None)}
        here = [L for L in links.values() if abs(L["lat"] - 50.85) < 0.01]
        a = next(L for L in here if L["tx"] == self.A)
        b = next(L for L in here if L["tx"] == self.B)
        self.assertEqual((a["y"], a["att"], a["succ"]), ([5.0, 3.0], 3, 2))
        self.assertEqual((b["y"], b["rc"], b["att"], b["succ"]), ([], [35.0], 3, 1))   # pinned: RSSI over the floor
        self.assertNotIn(self.C, {L["tx"] for L in here})                    # 28 km away: beyond the reach of answers
        self.assertTrue(all(L["rx"].startswith("wd:0:") for L in links.values()))
        capped = WD.device_links(samples, locs, center=(50.85, 4.35), radius_km=40, band=None, cfg={"disc_max_att": 2})
        self.assertTrue(all(L["att"] <= 2 for L in capped))
        ext = WD.device_links([{**s, "external_antenna": 1} for s in samples], locs, center=(50.85, 4.35), radius_km=40, band=None)
        self.assertTrue(all(L["ext"] and L["rx"].startswith("wd:1:") for L in ext))
        self.assertEqual(WD.device_links(samples[2:3], locs, center=(50.85, 4.35), radius_km=40, band=None), [])

    def test_street_trees_that_miss_the_heard_links_by_more_are_refused(self):
        model, pairs, locs = simulate(True)
        rmse = LR._rmse
        worse = lambda stats, m, F, heard: rmse(stats, m, F, heard) + (5.0 if any(F) else 0.0)
        with mock.patch.object(LR, "_rmse", worse):
            out = LR.fit(model, pairs, locs, LR.Geo(), self.CFG, device=street_links(model, locs, level=12.0))
        cvd = out["cv"]["device"]
        self.assertGreater(cvd["gain_per_link"], 0)
        self.assertEqual((cvd["applied"], cvd["reason"], out["device"]["street_applied"]), (False, "heard-links", False))
        self.assertLessEqual(cvd["kappa"], 1.0)

    def test_street_links_teach_the_layer_their_level_and_slope(self):
        model, pairs, locs = simulate(True)
        street = street_links(model, locs, level=12.0)
        out = LR.fit(model, pairs, locs, LR.Geo(), self.CFG, device=street)
        self.assertTrue(out["applied"], out["cv"])
        dev = out["device"]
        self.assertEqual(dev["links"], len(street))
        # the level is the street device's mean offset where people measured: 12 dB plus the
        # mean of the steeper slope over those links
        slope = statistics.fmean(-12.0 * (math.log10(L["d"]) - model["xbar"]) for L in street)
        self.assertAlmostEqual(dev["level_db"]["handheld"], 12.0 + slope, delta=3.0)
        cvd = out["cv"]["device"]
        self.assertTrue(cvd["applied"], cvd)
        self.assertGreater(cvd["gain_per_link"], cvd["repeater_trees_gain_per_link"])
        self.assertFalse([pk for pk in out["te"] if pk.startswith("wd:")])      # street links stay out of the sectors
        json.dumps(out, allow_nan=False)
        # the trees now know the street slope: farther street links lose more than the physics says
        learned = LR.Learned(out)
        self.assertTrue(learned.street_trained)
        a, t = (50.85, 4.35), sorted(k for k in locs if k.startswith("t"))[0]
        near = learned.device_residual(LR.Geo(), a, locs[t], t, 1.0, h_dev=1.5, e_node=model["tx"][t], loss=None)
        far = learned.device_residual(LR.Geo(), a, locs[t], t, 10.0, h_dev=1.5, e_node=model["tx"][t], loss=None)
        self.assertGreater(near - far, 3.0)
        # the street trees are gated on the receiver height: repeater links score exactly as without them
        plain = LR.fit(model, pairs, locs, LR.Geo(), self.CFG)
        self.assertEqual(out["cv"]["gain_per_link"], plain["cv"]["gain_per_link"])
        gb, gp = ml.GBDT.from_json(out["trees"]), ml.GBDT.from_json(plain["trees"])
        geo = LR.Geo()
        for L in pairs[:40]:
            row = geo.row(locs[L["tx"]], locs[L["rx"]], L["d"], h_rx=5.0, e_tx=1.0, b_rx=0.5, te_tx=None, te_rx=None, loss=None)
            self.assertAlmostEqual(gb.predict(row), gp.predict(row), places=9)


    def test_street_folds_follow_the_pings_and_score_them_held_out(self):
        model, pairs, locs = simulate(True)
        street = street_links(model, locs, level=12.0)
        P = Proj(50.85, 4.35)
        for L in street:
            L["fold"] = WD.fold_of(P, L["lat"], L["lon"])
        out = LR.fit(model, pairs, locs, LR.Geo(), {**self.CFG, "street_bags": 2}, device=street)
        cvd = out["cv"]["device"]
        self.assertTrue(cvd["applied"], cvd)
        self.assertEqual((cvd["folds"], cvd["bags"]), (len({L["fold"] for L in street}), 2))
        self.assertTrue(out["device"]["street_applied"])
        sf = out["street_folds"]
        self.assertEqual(set(sf["folds"]), {str(f) for f in {L["fold"] for L in street}})
        trees = out["trees"]["trees"]
        n1 = sf["n_stage1"]
        plain = LR.fit(model, pairs, locs, LR.Geo(), self.CFG)
        self.assertEqual(trees[:n1], plain["trees"]["trees"])          # the repeater trees, untouched
        # each fold's model leaves out that fold's links: it differs from the final one, and the
        # street links of its own fold are scored by trees that never saw them
        geo = LR.Geo()
        for f, v in sf["folds"].items():
            self.assertNotEqual(v["trees"], trees[n1:])
            self.assertGreaterEqual(v["max_up"], 0.0)
            g = ml.GBDT.from_json({**out["trees"], "trees": trees[:n1] + v["trees"]})
            L = next(L for L in street if str(L["fold"]) == f)
            row = geo.row(locs[L["tx"]], (L["lat"], L["lon"]), L["d"], h_rx=1.5, e_tx=model["tx"][L["tx"]], b_rx=0.0,
                          te_tx=None, te_rx=None, loss=None)
            self.assertTrue(math.isfinite(g.predict(row)))
        json.dumps(out, allow_nan=False)

    def test_street_effects_follow_each_repeater(self):
        """Each repeater serves the street its own way: the street stage learns it from the street
        links alone, held out by square, and every device link of that repeater carries it."""
        model, pairs, locs = simulate(True)
        rng = random.Random(3)
        txs = sorted(t for t in locs if t.startswith("t"))
        truth = {t: rng.choice([-9.0, -4.0, 0.0, 4.0, 9.0]) for t in txs}
        P = Proj(50.85, 4.35)
        street = street_links(model, locs, level=12.0, n=120, effects=truth)
        for L in street:
            L["fold"] = WD.fold_of(P, L["lat"], L["lon"])
        out = LR.fit(model, pairs, locs, LR.Geo(), self.CFG, device=street)
        cvd = out["cv"]["device"]
        eff = cvd["effects"]
        self.assertTrue(eff["applied"], eff)
        self.assertGreater(eff["gain_per_link"], 0.1)
        self.assertIn(eff["prior_db"], [v for v, _ in eff["grid"]])
        self.assertGreater(cvd["gain_per_link"], cvd["repeater_trees_gain_per_link"] + eff["gain_per_link"] / 2)
        got = out["street_effects"]
        self.assertGreater(statistics.correlation([truth[t] for t in txs], [got.get(t, 0.0) for t in txs]), 0.9)
        self.assertGreater(out["max_up"], 0.0)
        # served: two repeaters at the same distance differ by their effects, the window does not see them
        learned = LR.Learned(out)
        a, b = min(txs, key=lambda t: got.get(t, 0.0)), max(txs, key=lambda t: got.get(t, 0.0))
        dev = (50.85, 4.35)
        res = lambda t, h: learned.device_residual(LR.Geo(), dev, locs[t], t, 3.0, h_dev=h, e_node=0.0, loss=None)
        plain = LR.Learned({**out, "street_effects": {}})
        for t in (a, b):
            base = plain.device_residual(LR.Geo(), dev, locs[t], t, 3.0, h_dev=1.5, e_node=0.0, loss=None)
            self.assertAlmostEqual(res(t, 1.5), max(-LR.CLAMP_DB, min(LR.CLAMP_DB, base + got[t])), places=9)
        self.assertLess(res(a, 1.5), res(b, 1.5))
        self.assertEqual(res(a, 6.0), plain.device_residual(LR.Geo(), dev, locs[a], a, 3.0, h_dev=6.0, e_node=0.0, loss=None))
        # each fold's pings are scored with the effects fitted without that fold
        folds = out["street_folds"]["folds"]
        self.assertTrue(all("street_effects" in v for v in folds.values()))
        self.assertTrue(any(v["street_effects"] != got for v in folds.values()))
        json.dumps(out, allow_nan=False)
        # without repeater-specific service, the effects stay small
        flat = street_links(model, locs, level=12.0, n=120)
        for L in flat:
            L["fold"] = WD.fold_of(P, L["lat"], L["lon"])
        quiet = LR.fit(model, pairs, locs, LR.Geo(), self.CFG, device=flat)
        self.assertLess(statistics.fmean(abs(v) for v in quiet["street_effects"].values()) if quiet["street_effects"] else 0.0, 1.5)
        # switched off, the stage is the one before 2.54
        off = LR.fit(model, pairs, locs, LR.Geo(), {**self.CFG, "street_effect_grid": None}, device=street)
        self.assertNotIn("effects", off["cv"]["device"])
        self.assertEqual(off["street_effects"], {})

    def ping(self, ts, lat, lon, heard, ext=False):
        hears = [{"kind": "echo", "hop": hop, "pubkey": None, "snr": snr, "rssi": None, "remote_snr": None} for hop, snr in heard]
        return {"id": ts, "type": "TX", "ts": ts, "lat": lat, "lon": lon, "contributor": "brumesh", "contact": "0A0B0C0D",
                "external_antenna": int(ext), "radio_freq": None, "noisefloor": -115.0, "ok": int(bool(heard)), "hears": hears}

    def test_tx_echoes_become_street_links(self):
        # A and A2 share the prefix "aa"; B is alone on "bb"; C ("cc") never echoes anything
        A, A2, B, C = "aa" + "1" * 62, "aa" + "2" * 62, "bb" + "3" * 62, "cc" + "4" * 62
        locs = {A: (50.852, 4.352), A2: (50.98, 4.60), B: (50.86, 4.37), C: (50.851, 4.351)}
        here = (50.850, 4.350)
        samples = [self.ping(1000, *here, [("aa", 4.0), ("bb", 12.0)]),
                   self.ping(1100, 50.8501, 4.3501, [("bb", 2.0)]),
                   self.ping(1200, 50.8502, 4.3502, []),
                   # midway between A and A2: "aa" cannot be told apart, so neither gets this ping
                   self.ping(1300, 50.916, 4.476, [("aa", -3.0)])]
        links = WD.device_links(samples, locs, center=(50.85, 4.35), radius_km=40, band=None, cfg={"disc_min_km": 12.0})
        by = {(L["tx"], round(L["lat"], 2)): L for L in links}
        a, b = by[(A, 50.85)], by[(B, 50.85)]
        self.assertEqual((a["y"], a["att"], a["succ"], a["sources"]), ([4.0], 3, 1, {"disc": 0, "tx": 3}))
        self.assertEqual((b["y"], b["rc"], b["att"], b["succ"]), ([2.0], [12.0], 3, 2))   # pinned, no RSSI: a lower bound
        self.assertNotIn(C, {L["tx"] for L in links})              # never echoed: it takes no attempt
        self.assertNotIn(A2, {L["tx"] for L in links})
        far = [L for L in links if L["lat"] > 50.9]
        self.assertEqual({L["tx"] for L in far}, {B})              # the ambiguous ping still fails B
        self.assertEqual((far[0]["att"], far[0]["succ"]), (1, 0))
        # without the TX door only discoveries count: nothing here
        self.assertEqual(WD.device_links(samples, locs, center=(50.85, 4.35), radius_km=40, band=None,
                                         cfg={"street_tx": False}), [])
        # the radio model decides between candidates: here it says A2 is the likelier one
        pick = WD.device_links(samples, locs, center=(50.85, 4.35), radius_km=40, band=None,
                               score=lambda pk, d: 1.0 if pk == A2 else 0.01)
        self.assertIn(A2, {L["tx"] for L in pick})
        # discoveries and pings of one square share one link; recency weights halve every half-life
        disc = self.disc(1050, *here, [(A, 6.0, -100.0)])
        both = WD.device_links(samples + [disc], locs, center=(50.85, 4.35), radius_km=40, band=None,
                               now=1000 + 30 * 86400, cfg={"street_half_life_days": 30.0})
        a = next(L for L in both if L["tx"] == A and L["lat"] < 50.9)
        self.assertEqual((a["sources"], sorted(a["y"])), ({"disc": 1, "tx": 3}, [4.0, 6.0]))
        self.assertAlmostEqual(a["w_time"], 0.5, places=3)
        self.assertEqual(next(L for L in links if L["tx"] == A)["w_time"], 1.0)

    def test_distant_tx_echo_does_not_extend_other_repeaters(self):
        locs = {self.A: (50.85, 4.35), self.B: (50.96, 4.35)}
        samples = [self.ping(1000, 50.851, 4.35, [("aa", 4), ("bb", -6)]),
                   self.ping(1100, 50.930, 4.35, [])]
        links = WD.device_links(samples, locs, center=(50.85, 4.35), radius_km=40, band=None)
        self.assertEqual({L["tx"] for L in links if L["lat"] > 50.90}, {self.B})
        self.assertEqual(sum(L["succ"] for L in links), 2)

    def test_street_links_split_by_fold(self):
        locs = {self.A: (50.852, 4.352)}
        samples = [self.disc(1000 + 60 * k, 50.850 + 0.0001 * k, 4.350, [(self.A, 5.0, -100.0)]) for k in range(4)]
        links = WD.device_links(samples, locs, center=(50.85, 4.35), radius_km=40, band=None,
                                fold=lambda lat, lon: int(lat > 50.85015))
        self.assertEqual(sorted(L["fold"] for L in links), [0, 1])
        self.assertEqual(sum(L["att"] for L in links), 4)
        self.assertEqual(len({L["rx"] for L in links}), 2)


# a hand-made learned layer: links from a repeater with a positive transmit effect gain 9 dB,
# the others lose 9 dB (feature 3 is e_tx)
TREES = {"features": list(LR.FEATURES), "base": 0.0,
         "trees": [[[3, -1, -1], [0.0, 0.0, 0.0], [1, 0, 0], [1, -1, -1], [2, -1, -1], [0.0, -9.0, 9.0]]]}
LEARNED = {"ok": True, "applied": True, "tau": 5.0, "max_up": 9.0, "features": list(LR.FEATURES), "trees": TREES, "te": {}}


class TestFieldGate(unittest.TestCase):
    MODEL = {"mu": 0.0, "beta": -35.0, "xbar": 0.5, "c": -10.0, "tau": 5.0, "block_a0": -3.0, "block_a1": 1.0,
             "nu": 4.0, "sigma_tx": 3.0}

    def setUp(self):
        rng = random.Random(9)
        self.center = (50.85, 4.35)
        self.nodes = {f"{k:02x}" + "0" * 62: (50.85 + rng.uniform(-0.08, 0.08), 4.35 + rng.uniform(-0.12, 0.12),
                                              (-3.0 if k % 50 else 3.0), rng.gauss(0, 1), f"R{k}") for k in range(0, 250, 25)}
        pts = {pk: list(n[:4]) for pk, n in self.nodes.items()}
        table = {"street": (-20.0, 1.5, 6.0)}
        self.reach = Reach(self.MODEL, pts, set(pts), self.center, sigma_db=3.0, table=table)
        self.learned = Reach(self.MODEL, pts, set(pts), self.center, sigma_db=3.0, table=table, learned=LEARNED)
        self.rng = rng

    def pings(self, n, residual=False, dead=None, true_db=-20.0):
        """TX pings; ``residual``: the world follows the hand-made layer; ``dead``: (lat, lon, km) where
        nothing ever answers."""
        out, m, P = [], self.MODEL, self.reach.P
        for k in range(n):
            if k % 50 == 0:
                delta = self.rng.gauss(0, math.hypot(3.0, 6.0))
            lat, lon = 50.85 + self.rng.uniform(-0.1, 0.1), 4.35 + self.rng.uniform(-0.15, 0.15)
            e = true_db + delta
            ok = False
            if not (dead and math.hypot(*(a - b for a, b in zip(P.xy(lat, lon), P.xy(dead[0], dead[1])))) < dead[2]):
                for pk, (vlat, vlon, t, r, _) in self.nodes.items():
                    d = max(0.05, math.hypot(*(a - b for a, b in zip(P.xy(lat, lon), P.xy(vlat, vlon)))))
                    extra = (9.0 if t > 0 else -9.0) if residual else 0.0
                    s = self.rng.gauss(0, 5.0 if residual else m["tau"])
                    if self.rng.random() < p_open(m, d) and min(mean_snr(m, d, e, r), mean_snr(m, d, t, e)) + extra + s > m["c"]:
                        ok = True
            out.append({"type": "TX", "lat": lat, "lon": lon, "ts": int(NOW) - 86400 * (k // 50 % 6) + k, "ok": int(ok),
                        "contributor": "sim", "contact": f"{k // 50:08X}", "external_antenna": 0, "radio_freq": None, "hears": []})
        return out

    def evaluate(self, samples, learned=True, **cfg):
        return WD.evaluate(samples, model=self.MODEL, reach=self.reach, nodes=self.nodes, base_db=-20.0, spread_db=6.0,
                           center=self.center, radius_km=15, band=None, now=NOW, cfg=cfg,
                           reach_learned=self.learned if learned else None)

    def test_the_pings_switch_the_learned_layer_on(self):
        out = self.evaluate(self.pings(600, residual=True))
        self.assertTrue(out["learned"]["applied"], out["learned"])
        self.assertLess(out["learned"]["learned"]["log_loss"], out["learned"]["physical"]["log_loss"])

    def test_the_pings_keep_it_off_when_it_does_not_help(self):
        out = self.evaluate(self.pings(600))
        self.assertFalse(out["learned"]["applied"])
        self.assertEqual(out["learned"]["reason"], "no-gain")
        few = self.evaluate(self.pings(60, residual=True))
        self.assertEqual(few["learned"]["reason"], "too-few-pings")
        self.assertEqual(self.evaluate(self.pings(20), learned=False)["learned"]["reason"], "unavailable")

    def test_trained_on_these_discoveries_it_needs_their_held_out_score(self):
        pts = {pk: list(n[:4]) for pk, n in self.nodes.items()}
        table = {"street": (-20.0, 1.5, 6.0)}
        pings = self.pings(600, residual=True)
        street = lambda gain, trees=TREES: Reach(
            self.MODEL, pts, set(pts), self.center, sigma_db=3.0, table=table,
            learned={**LEARNED, "trees": trees, "device": {"heard": 40, "street_applied": True}, "street_cv": {"gain_per_link": gain}})
        folds = range(WD.DEFAULTS["folds"])
        # the trees the pings' own folds would get without their discoveries: the opposite residual
        wrong = {**TREES, "trees": [[[3, -1, -1], [0.0, 0.0, 0.0], [1, 0, 0], [1, -1, -1], [2, -1, -1], [0.0, 9.0, -9.0]]]}

        def run(gain, by_fold):
            out = WD.evaluate(pings, model=self.MODEL, reach=self.reach, nodes=self.nodes, base_db=-20.0, spread_db=6.0,
                              center=self.center, radius_km=15, band=None, now=NOW, reach_learned=street(gain),
                              reach_folds=by_fold)
            cv = out["scores"]["cross_validated"]             # the offset's gain is that of the layer in service
            self.assertAlmostEqual(out["served"]["shift"]["gain"], cv["model"]["log_loss"] - cv["calibrated"]["log_loss"], delta=2e-4)
            return out["learned"]

        # without held-out models, in-sample trees are never judged on their own pings
        self.assertEqual(run(0.05, None)["reason"], "no-held-out")
        self.assertEqual(run(0.05, {0: street(0.05)})["reason"], "no-held-out")
        for gain, by_fold, applied in ((0.05, {f: street(0.05) for f in folds}, True),
                                       (-0.01, {f: street(-0.01) for f in folds}, False),
                                       (0.05, {f: street(0.05, wrong) for f in folds}, False)):
            out = run(gain, by_fold)
            self.assertEqual(out["applied"], applied, out)
            self.assertTrue(out["street_trained"] and out["held_out"])
        # the in-sample score is reported, the gate reads the held-out one
        out = run(0.05, {f: street(0.05, wrong) for f in folds})
        self.assertLess(out["learned_in_sample"]["log_loss"], out["physical"]["log_loss"])
        self.assertGreater(out["learned"]["log_loss"], out["physical"]["log_loss"])
        # street trees rejected on their held-out squares: the layer is the repeater trees alone,
        # which never saw a ping, so the pings judge it directly
        plain = Reach(self.MODEL, pts, set(pts), self.center, sigma_db=3.0, table=table,
                      learned={**LEARNED, "device": {"heard": 40, "street_applied": False}})
        self.assertFalse(plain.learned.street_trained)
        out = WD.evaluate(pings, model=self.MODEL, reach=self.reach, nodes=self.nodes, base_db=-20.0, spread_db=6.0,
                          center=self.center, radius_km=15, band=None, now=NOW, reach_learned=plain)["learned"]
        self.assertTrue(out["applied"], out)

    def test_prospective_pings_judge_physics_and_layer(self):
        """Pings after the layer's training are recorded once each, with what both pipelines
        predicted, and decide between them paired; a layer that loses that way stops serving."""
        pings = self.pings(600, residual=True)
        trained = NOW - 3 * 86400
        out = self.evaluate(pings)
        self.assertNotIn("prospective", out)                          # no training time, nothing is prospective
        run = lambda state, ps=pings: WD.evaluate(ps, model=self.MODEL, reach=self.reach, nodes=self.nodes, base_db=-20.0,
                                                  spread_db=6.0, center=self.center, radius_km=15, band=None, now=NOW,
                                                  reach_learned=self.learned, trained=trained, prospective=state)
        first = run(None)
        pro, state = first["prospective"], first["_prospective_state"]
        after = [p for p in pings if p["ts"] > trained and not p["external_antenna"]]
        self.assertEqual(pro["n"], len(after))
        self.assertEqual(pro["added"], len(after))
        self.assertTrue(all(r["ts"] > trained for r in state["rows"]))
        self.assertEqual(set(state["shift"]), {"physical", "learned"})
        # the world follows the layer: it wins the pings it never saw
        self.assertLess(pro["learned"]["log_loss"], pro["physical"]["log_loss"])
        self.assertLess(pro["difference"], 0)
        self.assertEqual(pro["verdict"], "learned")
        self.assertEqual(first["learned"]["prospective"], "learned")
        self.assertTrue(first["learned"]["applied"])
        self.assertNotIn("sim", json.dumps(pro))
        # the next run adds nothing it already holds, and reads the offsets of the run before
        again = run(state)
        self.assertEqual((again["prospective"]["n"], again["prospective"]["added"]), (pro["n"], 0))
        # pings of a world where the layer is wrong, recorded earlier: the paired verdict turns,
        # and the layer stops serving handhelds although its held-out folds still favour it
        bad = {**state, "rows": [{**r, "id": "x" + r["id"], "pl": round(1.0 - r["pl"], 5)} for r in state["rows"]] * 3}
        veto = run(bad)
        self.assertEqual(veto["prospective"]["verdict"], "physical")
        self.assertFalse(veto["learned"]["applied"])
        self.assertEqual(veto["learned"]["reason"], "prospective-regression")
        # too few pings never decide
        few = run(None, pings[:80])["prospective"]
        self.assertEqual(few["verdict"], "undecided")

    def test_parked_phone_cannot_decide_the_prospective_verdict(self):
        ping = self.pings(1)[0]
        parked = [{**ping, "ts": NOW - k} for k in range(120)]
        out = WD.evaluate(parked, model=self.MODEL, reach=self.reach, reach_learned=self.learned,
                          nodes=self.nodes, base_db=-20, spread_db=6, center=self.center, radius_km=15,
                          band=None, now=NOW, trained=NOW - 1000)
        self.assertEqual(out["tx"]["n_effective_handheld"], 1)
        pro = out["prospective"]
        self.assertEqual((pro["n"], pro["n_effective"]), (120, 1))
        self.assertIsNone(pro["se"])
        self.assertEqual(pro["verdict"], "undecided")

    def test_paired_error_uses_cell_means(self):
        rows = [{"id": str(i), "ts": NOW, "group": group, "y": 1, "p": 0.5, "pl": pl, "trained": NOW - 1}
                for i, (group, pl) in enumerate([("a", 0.25), ("a", 1.0 - 1e-4), ("b", 0.25)])]
        pro, _ = WD.prospective_rows([], [], {"version": WD.PROSPECTIVE_VERSION, "rows": rows},
                                     trained=NOW, now=NOW, shifts={}, quad=(), cfg={})
        self.assertEqual(pro["n_effective"], 2)
        self.assertAlmostEqual(pro["se"], math.log(0.9999 / 0.25) / 4, places=4)

    def test_external_antennas_cannot_overrule_handhelds(self):
        hand = self.pings(180)
        ext = [{**p, "external_antenna": 1, "contact": "ext" + p["contact"]}
               for p in self.pings(900, residual=True)]
        alone = self.evaluate(hand)["learned"]
        mixed = self.evaluate(hand + ext)
        self.assertLess(alone["physical"]["log_loss"], alone["learned"]["log_loss"])
        self.assertEqual(mixed["learned"], alone)
        self.assertFalse(mixed["learned"]["applied"])
        only_ext = self.evaluate(ext)
        self.assertFalse(only_ext["learned"]["applied"])
        self.assertFalse(only_ext["field"]["applied"])

    def test_disabled_calibration_scores_the_unshifted_offset(self):
        out = self.evaluate(self.pings(220, true_db=-8), apply=False)
        self.assertFalse(out["calibration"]["applied"])
        selected = "learned" if out["learned"]["applied"] else "physical"
        self.assertEqual(out["learned"][selected], out["scores"]["cross_validated"]["model"])
        self.assertEqual(out["field"]["cross_validated"]["model"], out["scores"]["cross_validated"]["model"])

    def test_one_drive_still_gets_held_out_folds(self):
        # one phone, one afternoon: folds by contributor and day would hold a single fold
        drive = [{**p, "contact": "0A0B0C0D", "ts": int(NOW) - k} for k, p in enumerate(self.pings(300, true_db=-8.0))]
        out = self.evaluate(drive, learned=False)
        self.assertGreaterEqual(out["scores"]["cross_validated"]["folds"], 3)
        self.assertTrue(out["calibration"]["applied"], out["calibration"])
        self.assertGreater(out["calibration"]["shift_db"], 5.0)

    def test_external_antennas_get_their_own_level(self):
        hand = self.pings(300)
        ext = [{**p, "external_antenna": 1, "contact": "E" + p["contact"][1:]} for p in self.pings(300, true_db=-6.0)]
        out = self.evaluate(hand + ext, learned=False)
        cal = out["calibration"]
        alone = self.evaluate(hand, learned=False)["calibration"]
        self.assertAlmostEqual(cal["shift_db"], alone["shift_db"], delta=0.05)   # the car does not pull the handheld up
        self.assertGreater(cal["external_shift_db"], cal["shift_db"] + 6.0)
        self.assertEqual(out["tx"]["external_antenna"], 300)
        self.assertLess(out["tx"]["n_effective_handheld"], out["tx"]["n_effective"])

    def test_the_field_learns_a_dead_zone(self):
        dead = (50.86, 4.36, 3.0)
        out = self.evaluate(self.pings(1500, dead=dead, true_db=-8.0))
        f = out["field"]
        self.assertTrue(f["applied"], f)
        self.assertLess(f["cross_validated"]["corrected"]["log_loss"], f["cross_validated"]["model"]["log_loss"])
        field = WD.Field.from_json(self.reach.P, f)
        self.assertLess(field.delta(dead[0], dead[1]), -0.2)
        self.assertEqual(field.delta(52.0, 4.35), 0.0)                 # nobody measured there
        self.assertLess(field.apply(0.7, dead[0], dead[1]), 0.7)
        # the coverage card reads it back: lower in the dead zone, unchanged elsewhere
        pts = {pk: list(n[:4]) for pk, n in self.nodes.items()}
        corrected = Reach(self.MODEL, pts, set(pts), self.center, sigma_db=3.0, table={"street": (-20.0, 1.5, 6.0)}, field=f)
        self.assertLess(corrected.probability(dead[0], dead[1])[0], self.reach.probability(dead[0], dead[1])[0])
        self.assertEqual(corrected.probability(51.2, 4.35)[0], self.reach.probability(51.2, 4.35)[0])
        self.assertNotIn("sim", json.dumps(out))

    def test_the_centring_lattice_follows_the_size_of_the_region(self):
        from meshinsight.coverage import centre_step_km
        self.assertEqual([centre_step_km(r) for r in (10.0, 76.0, 152.0)], [2.0, 2.0, 4.0])
        pts = {pk: list(n[:4]) for pk, n in self.nodes.items()}
        def shift(radius, *step):
            return Reach(self.MODEL, pts, set(pts), self.center, sigma_db=3.0, table={"street": (-20.0, 1.5, 6.0)},
                         learned={**LEARNED, "trees": {**TREES, "base": 4.0}}).centre_learned(radius, *step)
        self.assertEqual(shift(10.0), shift(10.0, 2.0))
        self.assertEqual(shift(152.0), shift(152.0, 4.0))

    def test_centring_takes_the_level_out(self):
        pts = {pk: list(n[:4]) for pk, n in self.nodes.items()}
        R2 = Reach(self.MODEL, pts, set(pts), self.center, sigma_db=3.0, table={"street": (-20.0, 1.5, 6.0)},
                   learned={**LEARNED, "trees": {**TREES, "base": 4.0}})
        shift = R2.centre_learned(10.0)
        self.assertLess(shift, -1.0)              # the trees' level for devices goes, their contrasts stay
        self.assertEqual(R2.learned.shift, shift)
        self.assertEqual(Reach(self.MODEL, pts, set(pts), self.center, sigma_db=3.0).centre_learned(10.0), 0.0)
        # trained on street links the level is identified: nothing to centre
        R3 = Reach(self.MODEL, pts, set(pts), self.center, sigma_db=3.0, table={"street": (-20.0, 1.5, 6.0)},
                   learned={**LEARNED, "trees": {**TREES, "base": 4.0}, "device": {"heard": 12}})
        self.assertEqual(R3.centre_learned(10.0), 0.0)
        self.assertEqual(R3.learned.shift, 0.0)


if __name__ == "__main__":
    unittest.main()
