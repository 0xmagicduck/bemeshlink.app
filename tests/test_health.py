"""Health score per area (health.py): small provinces borrow from their region, the composite is
a weighted geometric mean, and a drop is only an alert when it outlasts the noise."""
import os
import random
import tempfile
import unittest

from meshinsight import health as H
from meshinsight.analysis import Analyzer, persist
from tests.test_scenarios import T_END, cfg, make_store

WEIGHTS = {"liveness": 20, "reliability": 15, "resilience": 15, "rf": 15, "coverage": 15, "congestion": 10, "flow": 10}


def rows(area, n, rng, **fixed):
    """n repeaters of ``area`` drawn from one distribution: provinces with no real difference."""
    return [{"area": area, "w": rng.uniform(0.2, 1.0), "serving": True, "up": True,
             "liveness": rng.uniform(0.6, 1.0), "reliability": rng.uniform(0.7, 1.0), "known7_h": 168.0,
             "resilience": rng.choice([0.3, 0.6, 0.7, 1.0]), "rf": rng.uniform(10, 90),
             "congestion": rng.uniform(70.0, 95.0), **fixed} for _ in range(n)]


def wallonia(**wlx):
    return wallonia_with(**wlx)


def wallonia_with(systematic=None, **wlx):
    rng = random.Random(3)
    leaf = {"be-wlg": rows("be-wlg", 100, rng), "be-wht": rows("be-wht", 30, rng), "be-wbr": rows("be-wbr", 10, rng, rf=None),
            "be-wlx": rows("be-wlx", 1, rng, **wlx), "be-wna": rows("be-wna", 1, rng, serving=False, up=False, congestion=None)}
    every = [r for rs in leaf.values() for r in rs]
    groups = {"be": every, "be-wal": every, **leaf}
    parent = {"be": None, "be-wal": "be", **{c: "be-wal" for c in leaf}}
    cover = {c: 20.0 for c in groups}
    return H.evaluate(groups, parent, set(leaf), cover, {"flow": 90.0}, WEIGHTS, systematic)


class TestShrinkage(unittest.TestCase):
    def test_a_one_repeater_province_borrows_almost_everything_from_its_region(self):
        out = wallonia(liveness=0.6)
        tiny, big, region = out["be-wlx"], out["be-wlg"], out["be-wal"]
        self.assertLess(tiny["pillars"]["liveness"]["gamma"], 0.2)
        self.assertEqual(tiny["evidence"], "weak")
        self.assertLess(abs(tiny["pillars"]["liveness"]["value"] - region["pillars"]["liveness"]["value"]),
                        abs(tiny["pillars"]["liveness"]["direct"] - region["pillars"]["liveness"]["value"]) * 0.2)
        self.assertGreaterEqual(big["pillars"]["liveness"]["gamma"], 0.8)
        self.assertEqual(big["evidence"], "solid")

    def test_a_province_without_rf_takes_the_region_value_with_a_wider_interval(self):
        out = wallonia()
        rf, region = out["be-wbr"]["pillars"]["rf"], out["be-wal"]["pillars"]["rf"]
        self.assertEqual((rf["value"], rf["gamma"], rf["direct"]), (region["value"], 0.0, None))
        self.assertGreater(rf["ci"][1] - rf["ci"][0], region["ci"][1] - region["ci"][0])

    def test_a_province_without_repeaters_in_service_has_no_score_but_keeps_coverage(self):
        out = wallonia()["be-wna"]
        self.assertEqual((out["value"], out["ci"], out["evidence"]), (None, [None, None], "none"))
        self.assertEqual(set(out["pillars"]), {"coverage"})

    def test_regions_are_not_shrunk_and_only_the_top_has_network_pillars(self):
        out = wallonia()
        self.assertTrue(all("gamma" not in p for p in out["be-wal"]["pillars"].values()))
        self.assertNotIn("flow", out["be-wal"]["pillars"])
        self.assertEqual(out["be"]["pillars"]["flow"]["value"], 90.0)
        self.assertEqual(out["be"]["pillars"]["liveness"], out["be-wal"]["pillars"]["liveness"])

    def test_a_lone_repeater_far_beyond_the_noise_is_believed(self):
        """A province whose only repeater is down sits six standard deviations below its region:
        the Fay-Herriot estimator takes that as a real difference, not as noise to smooth away."""
        out = wallonia(liveness=0.05)
        tiny, region = out["be-wlx"]["pillars"]["liveness"], out["be-wal"]["pillars"]["liveness"]
        self.assertGreater(tiny["gamma"], 0.5)
        self.assertLess(tiny["value"], region["value"] - 30)


class TestComposite(unittest.TestCase):
    def test_reliability_uses_known_repeater_hours_and_excludes_retired_rf(self):
        data = rows("a", 3, random.Random(1), w=1.0, reliability=1.0, rf=60)
        data[1].update(reliability=0.0, known7_h=1.0)
        data[2].update(serving=False, w=10.0, reliability=0.0, rf=0)
        direct = H.direct(data)
        self.assertAlmostEqual(direct["reliability"][0], 100 * 168 / 169)
        self.assertAlmostEqual(direct["reliability"][2], 169**2 / (168**2 + 1))
        self.assertEqual(direct["rf"][0], 60)
        data[0].update(known7_h=0.0)
        data[1].update(reliability=None)
        self.assertNotIn("reliability", H.direct(data))

    def test_volume_alone_when_no_recent_floods(self):
        self.assertEqual(H.continuity(0, None), 0)
        self.assertEqual(H.continuity(0.4, None), 50)
        self.assertEqual(H.continuity(1.0, 0.0), 70)
        self.assertEqual(H.continuity(1.0, 1.0), 100)
        self.assertIsNone(H.continuity(None, 1.0))

    def test_partial_week_scales_the_weight_not_the_uptime(self):
        data = rows("a", 3, random.Random(1), w=1.0, liveness=0.25, reliability=1.0, known7_h=84)
        data[1].update(reliability=None, known7_h=0)
        data[2].update(serving=False)
        result = H.evaluate({"a": data}, {"a": None}, set(), {}, {}, {"liveness": 1, "reliability": 1})["a"]
        self.assertEqual(result["pillars"]["reliability"]["history_share"], 0.25)
        self.assertEqual(result["pillars"]["reliability"]["value"], 100)
        self.assertEqual(result["value"], round(25 ** 0.8 * 100 ** 0.2, 1))

    def test_congestion_counts_the_sites_that_heard_the_channel_not_the_relays_near_them(self):
        # eight relays near two observers: two measures of the channel, and a fifth of the fleet has none
        data = rows("a", 10, random.Random(1), w=1.0, congestion=90.0)
        for r in data[:4]:
            r.update(congestion=70.0)
        for r in data[8:]:
            r.update(congestion=None)
        value, _var, sites = H.direct(data)["congestion"]
        self.assertEqual((value, sites), (80.0, 2))
        pillar = H.evaluate({"a": data}, {"a": None}, set(), {}, {}, {"liveness": 1, "congestion": 1})["a"]["pillars"]["congestion"]
        self.assertEqual(pillar["measured_share"], 0.8)
        self.assertEqual(pillar["ci"], [round(80 - H.Z90 * 10 / 2 ** 0.5, 1), round(80 + H.Z90 * 10 / 2 ** 0.5, 1)])

    def test_borrowed_history_has_only_the_parents_observed_time(self):
        out = wallonia(reliability=None, known7_h=0)
        small = out["be-wlx"]["pillars"]["reliability"]
        self.assertEqual(small["gamma"], 0)
        self.assertEqual(small["n_eff"], 0)
        self.assertEqual(small["history_share"], out["be-wal"]["pillars"]["reliability"]["history_share"])

    def test_rf_weighs_by_the_share_of_the_fleet_it_was_measured_on(self):
        data = rows("a", 4, random.Random(1), w=1.0, liveness=0.25, rf=100.0)
        for r in data[1:]:
            r.update(rf=None)
        result = H.evaluate({"a": data}, {"a": None}, set(), {}, {}, {"liveness": 1, "rf": 1})["a"]
        self.assertEqual(result["pillars"]["rf"]["measured_share"], 0.25)
        self.assertEqual(result["value"], round(25 ** 0.8 * 100 ** 0.2, 1))

    def test_an_error_shared_by_every_area_widens_each_interval_without_moving_a_value(self):
        plain, shared = wallonia(), wallonia_with(systematic={"rf": 36.0, "coverage": {"be-wlg": 4.0}})
        for code in ("be", "be-wal", "be-wlg"):
            a, b = plain[code]["pillars"]["rf"], shared[code]["pillars"]["rf"]
            self.assertEqual(a["value"], b["value"])
            self.assertGreater(b["ci"][1] - b["ci"][0], 2 * H.Z90 * 6.0 - 0.2)
            self.assertGreater(shared[code]["ci"][1] - shared[code]["ci"][0], plain[code]["ci"][1] - plain[code]["ci"][0])
            # a drop is judged against the repeaters' own spread, which the shared errors leave alone
            self.assertEqual(shared[code]["ci_sampling"], plain[code]["ci"])
        self.assertEqual(shared["be-wlg"]["pillars"]["coverage"]["ci"], [round(20 - 2 * H.Z90, 1), round(20 + 2 * H.Z90, 1)])
        self.assertIsNone(shared["be-wal"]["pillars"]["coverage"]["ci"])

    def test_composite_is_a_weighted_geometric_mean(self):
        p = lambda v, var=None: {"value": v, "var": var}
        self.assertAlmostEqual(H.composite({"a": p(100.0), "b": p(1.0)}, {"a": 1, "b": 1})[0], 10.0)
        self.assertAlmostEqual(H.composite({"a": p(100.0), "b": p(0.0)}, {"a": 1, "b": 1})[0], 10.0)   # floored at 1
        self.assertAlmostEqual(H.composite({"a": p(64.0), "b": p(None)}, {"a": 1, "b": 3})[0], 64.0)   # renormalised
        value, (lo, hi) = H.composite({"a": p(80.0, 25.0), "b": p(50.0)}, {"a": 2, "b": 1})
        self.assertLess(lo, value)
        self.assertLess(value, hi)
        self.assertEqual(H.composite({}, {"a": 1}), (None, [None, None]))

    def test_the_weighted_median_is_the_lower_one_on_a_tie(self):
        self.assertEqual(H.wmedian([(3.0, 1.0), (1.0, 1.0)]), 1.0)
        self.assertEqual(H.wmedian([(3.0, 5.0), (1.0, 1.0)]), 3.0)
        self.assertIsNone(H.wmedian([]))


class TestAlarm(unittest.TestCase):
    NOW = 10 * 86400.0

    def history(self, n=30, level=70.0, previous=None):
        rng = random.Random(5)
        old = [(self.NOW - 2 * 86400 + i * 600, level + rng.uniform(-1, 1)) for i in range(n)]
        return old + [(self.NOW - 900, level if previous is None else previous)]

    def test_alarm_fires_only_on_a_sustained_drop_beyond_noise_and_interval(self):
        drop = H.alarm(self.history(previous=50.0), 50.0, [48.0, 52.0], self.NOW)
        self.assertAlmostEqual(drop["baseline"], 70.0, delta=1.0)
        self.assertGreaterEqual(drop["threshold"], H.MIN_DROP)
        self.assertIsNone(H.alarm(self.history(), 50.0, [48.0, 52.0], self.NOW), "a single low run")
        self.assertIsNone(H.alarm(self.history(previous=50.0), 50.0, [20.0, 80.0], self.NOW), "inside its interval")
        self.assertIsNone(H.alarm(self.history(previous=67.0), 67.0, [66.0, 68.0], self.NOW), "smaller than MIN_DROP")
        self.assertIsNone(H.alarm(self.history(n=10, previous=50.0), 50.0, [48.0, 52.0], self.NOW), "too little history")
        self.assertIsNone(H.alarm(self.history(previous=50.0), None, [None, None], self.NOW))


class TestBelgianInstance(unittest.TestCase):
    def run_be(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.addCleanup(lambda: [os.path.exists(p) and os.remove(p) for p in (path, path + "-wal", path + "-shm")])
        st = make_store(path)
        self.addCleanup(st.close)
        c = cfg()
        c["region"]["code"] = "be"
        an = Analyzer(st, c, now=T_END)
        return st, an, an.run()

    def test_every_area_is_scored_and_national_liveness_is_unchanged(self):
        _st, an, rep = self.run_be()
        areas = rep["areas"]
        self.assertEqual(len(areas), 13)                      # 3 regions and 10 provinces below Belgium
        self.assertIsNotNone(areas["be-bru"]["value"])
        self.assertEqual(areas["be-wal"]["evidence"], "none")
        self.assertIn("outline", areas["be-vbr"])
        self.assertNotIn("outline", areas["be-vlg"])
        self.assertEqual(rep["score"]["method"], H.METHOD)
        liveness = next(p for p in rep["score"]["pillars"] if p["key"] == "liveness")
        expected = an._liveness_pillar(an.liveness(), an._report_importance(an._topo, an.live))[0]
        self.assertAlmostEqual(liveness["value"], round(expected, 1))

    def test_score_history_keeps_area_scores_and_flags_a_sustained_drop(self):
        st, an, rep = self.run_be()
        ts = rep["meta"]["generated"]
        old = '{"score_method":"%s","areas":{"be-bru":80.0}}' % H.METHOD
        st.conn.executemany("INSERT INTO runs(ts, score, pillars_json, summary_json) VALUES (?,?,?,?)",
                            [(ts - 2 * 86400 + i * 600, 70.0, "[]", old) for i in range(30)]
                            + [(ts - 900, 60.0, "[]", '{"score_method":"%s","areas":{"be-bru":40.0}}' % H.METHOD)])
        rep["areas"]["be-bru"].update(value=40.0, ci=[38.0, 42.0])
        persist(st, an, rep)
        self.assertEqual(rep["score"]["history"][-1]["areas"]["be-bru"], 40.0)
        self.assertEqual(rep["areas"]["be-bru"]["alert"]["baseline"], 80.0)
        self.assertIsNone(rep["areas"]["be-vbr"]["alert"])

    def test_the_state_of_today_is_scored_beside_the_composite_and_alerts_when_it_drops(self):
        st, an, rep = self.run_be()
        score, by = rep["score"], {p["key"]: p for p in rep["score"]["pillars"]}
        for name, keys in (("now", H.NOW), ("build", H.BUILD)):
            values = [by[k]["value"] for k in keys if by.get(k, {}).get("value") is not None]
            self.assertTrue(min(values) - 0.1 <= score[name]["value"] <= max(values) + 0.1, (name, values))
        self.assertEqual(sorted(H.NOW + H.BUILD), sorted(by))
        ts, fallen = rep["meta"]["generated"], {"value": 60.0, "ci_sampling": [58.0, 62.0]}
        def runs(method):
            st.conn.execute("DELETE FROM runs")
            st.conn.executemany("INSERT INTO runs(ts, score, pillars_json, summary_json) VALUES (?,70,'[]',?)",
                                [(ts - 2 * 86400 + i * 600, '{"now":92.0,"now_method":"%s"}' % method) for i in range(30)]
                                + [(ts - 1800, '{"now":60.0,"now_method":"%s"}' % method)])
        runs(H.NOW_METHOD)
        self.assertEqual(an.score_alert(fallen, ts)["baseline"], 92.0)
        self.assertIsNone(an.score_alert({"value": 91.0, "ci_sampling": [90.0, 92.0]}, ts))
        runs("another")                                       # another meaning: no comparison
        self.assertIsNone(an.score_alert(fallen, ts))
        persist(st, an, rep)
        self.assertEqual(rep["score"]["history"][-1]["now"], score["now"]["value"])

    def test_change_of_method_cannot_trigger_a_drop_or_a_delta(self):
        st, an, rep = self.run_be()
        ts = rep["meta"]["generated"]
        old = '{"score_method":"hierarchical","areas":{"be-bru":90.0}}'
        st.conn.executemany("INSERT INTO runs(ts, score, pillars_json, summary_json) VALUES (?,?,?,?)",
                            [(ts - 2 * 86400 + i * 600, 90.0, "[]", old) for i in range(30)]
                            + [(ts - 900, 50.0, "[]", '{"score_method":"hierarchical","areas":{"be-bru":40.0}}')])
        rep["areas"]["be-bru"].update(value=40.0, ci=[38.0, 42.0])
        persist(st, an, rep)
        self.assertIsNone(rep["score"]["prev"])
        self.assertIsNone(rep["areas"]["be-bru"]["alert"])


if __name__ == "__main__":
    unittest.main()
