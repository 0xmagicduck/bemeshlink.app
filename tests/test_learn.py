"""The learned layer: pure-Python boosted trees (ml.py), the censored link likelihood and the
residual trees fitted on it (learn.py), and wardriving switching it on for handhelds, with the
spatial field correcting what is left (wardrive.py)."""
import json
import math
import random
import unittest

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
        E, V, ll, blocked = LR.posterior(S, -5.0, 6.0, 3.0, -10.0, 0.9, 0.2)
        self.assertAlmostEqual(E, 3.0, delta=0.2)
        self.assertLess(V, 0.2)
        self.assertEqual(blocked, 0.0)
        silent = LR.link_stats({"y": [], "rc": [], "att": 400, "succ": 0, "d": 10.0})
        lls = [LR.posterior(silent, mu, 6.0, 3.0, -10.0, 0.9, 0.2)[2] for mu in (-30.0, -15.0, 0.0)]
        self.assertEqual(lls, sorted(lls, reverse=True))           # silence is likelier when the link is weak
        E2, _, _, blocked2 = LR.posterior(silent, 0.0, 6.0, 3.0, -10.0, 0.9, 0.2)
        self.assertLess(E2, 0.0)
        self.assertGreater(blocked2, 0.2)                           # a strong link that stays silent is blocked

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


class TestLinkLayer(unittest.TestCase):
    CFG = {"rounds": 60, "folds": 4, "estep_every": 5}

    def test_learns_an_antenna_pattern_out_of_fold(self):
        model, pairs, locs = simulate(True)
        out = LR.fit(model, pairs, locs, LR.Geo(), self.CFG)
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["applied"], out["cv"])
        self.assertGreater(out["cv"]["gain_per_link"], 0.05)
        self.assertLess(out["cv"]["rmse_heard_learned"], out["cv"]["rmse_heard_physical"])
        top = [k for k, _ in out["cv"]["importance"][:3]]
        self.assertIn("te_tx", top)
        self.assertLessEqual(out["tau"], model["tau"])
        json.dumps(out, allow_nan=False)
        # the kept trees serve the next runs: only the sector residuals are recomputed
        again = LR.fit(model, pairs, locs, LR.Geo(), self.CFG, prior={**out, "trained": NOW})
        self.assertFalse(again["fresh"])
        self.assertEqual(again["trees"], out["trees"])
        self.assertEqual(again["applied"], out["applied"])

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

    def test_without_structure_the_gain_is_small(self):
        masked = LR.fit(*simulate(True), LR.Geo(), self.CFG)["cv"]["gain_per_link"]
        plain = LR.fit(*simulate(False), LR.Geo(), self.CFG)["cv"]["gain_per_link"]
        self.assertLess(plain, masked / 3)

    def test_too_few_links_is_reported(self):
        model, pairs, locs = simulate(False)
        out = LR.fit(model, pairs, {}, LR.Geo(), self.CFG)
        self.assertEqual((out["ok"], out["reason"]), (False, "not-enough-links"))
        self.assertEqual(LR.fit({"ok": False}, pairs, locs, LR.Geo())["reason"], "no-radio-model")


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

    def test_centring_takes_the_level_out(self):
        pts = {pk: list(n[:4]) for pk, n in self.nodes.items()}
        R2 = Reach(self.MODEL, pts, set(pts), self.center, sigma_db=3.0, table={"street": (-20.0, 1.5, 6.0)},
                   learned={**LEARNED, "trees": {**TREES, "base": 4.0}})
        shift = R2.centre_learned(10.0)
        self.assertLess(shift, -1.0)              # the trees' level for devices goes, their contrasts stay
        self.assertEqual(R2.learned.shift, shift)
        self.assertEqual(Reach(self.MODEL, pts, set(pts), self.center, sigma_db=3.0).centre_learned(10.0), 0.0)


if __name__ == "__main__":
    unittest.main()
