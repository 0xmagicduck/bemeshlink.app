"""Forecast of "heard again within a day" (forecast.py): the logistic fit, the same inputs whether an
hour is read from the store or from the window, and a prospective score."""
import json
import math
import random
import tempfile
import unittest
from pathlib import Path

from meshinsight import forecast as F
from meshinsight import history as HI
from meshinsight.store import Store

HOUR0 = 1_800_000_000 // 3600


class TestFit(unittest.TestCase):
    def test_recovers_the_weights_that_made_the_outcomes(self):
        rng, w = random.Random(42), (0.4, -1.5, 0.8)
        rows = [((x := (1.0, rng.gauss(0, 1), rng.gauss(0, 1))), int(rng.random() < F.predict(w, x))) for _ in range(6000)]
        for got, want in zip(F.fit(rows), w):
            self.assertAlmostEqual(got, want, delta=0.12)

    def test_inputs_that_say_the_same_thing_do_not_break_it(self):
        rows = [((1.0, float(i % 2), float(i % 2)), i % 2) for i in range(200)]
        self.assertTrue(all(map(math.isfinite, F.fit(rows))))


class TestForecast(unittest.TestCase):
    """Repeaters heard in a share of the hours of their own, half of which die for good, one day or another."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "mesh.db")
        self.addCleanup(self.store.close)
        rng = random.Random(42)
        self.values = {}
        for i in range(120):
            rate, end = rng.choice((0.02, 0.1, 0.5, 0.9)), 18 * 24 if i % 2 else rng.randrange(3 * 24, 14 * 24)
            self.values[f"r{i}"] = [float(h < end and rng.random() < rate) for h in range(18 * 24)]

    def at(self, hour, state, rules=HI.RULES):
        """One run at ``hour`` (from the first), then stored like persist() does."""
        c, now = self.store.conn, (HOUR0 + hour) * 3600 + 60.0
        past = {pk: v[max(0, hour - 24):hour] for pk, v in self.values.items()}
        p_alive = {pk: 0.95 if any(v) else 0.3 for pk, v in past.items()}
        window = {pk: {HOUR0 + hour - len(v) + k: x for k, x in enumerate(v)} for pk, v in past.items()}
        # what the store holds when the analysis runs: the last hour only comes with this run
        out = F.run(c, state, p_alive, window, set(range(HOUR0 + hour - 24, HOUR0 + hour)), now)
        rid = c.execute("INSERT INTO runs(ts, summary_json) VALUES (?, ?)", (now, json.dumps({"liveness": rules}))).lastrowid
        c.executemany("INSERT INTO node_history(run_id, pubkey, p_alive) VALUES (?,?,?)", [(rid, pk, p) for pk, p in p_alive.items()])
        c.executemany("INSERT OR REPLACE INTO hourly VALUES (?,?,'events',?)",
                      [(h, pk, x) for pk, hrs in window.items() for h, x in hrs.items()])
        return out

    def replay(self, hours, **kw):
        state = None
        for hour in hours:
            chance, validation, new = self.at(hour, state, **kw)
            state = new or state
        return chance, validation, state

    def test_silent_until_trained_then_better_than_p_alive(self):
        chance, validation, state = self.replay(range(24, 24 * 5, 12))
        self.assertEqual(set(chance.values()), {None})
        self.assertEqual((validation["ok"], validation["reason"]), (False, "too-few-runs"))
        chance, validation, state = self.replay(range(24 * 5, 24 * 18, 12))
        self.assertTrue(all(0 <= p <= 1 for p in chance.values()))
        self.assertTrue(validation["ok"])
        self.assertLess(validation["forecast"]["log_loss"], validation["p_alive"]["log_loss"])
        self.assertLess(max(p for pk, p in chance.items() if not int(pk[1:]) % 2), 0.3)     # dead for days
        json.dumps([validation, state], allow_nan=False)

    def test_same_inputs_from_the_store_and_from_the_window(self):
        for hour in range(24, 24 * 9, 24):
            self.at(hour, None)
        hour = HOUR0 + 24 * 8
        window = {pk: {HOUR0 + k: x for k, x in enumerate(v)} for pk, v in self.values.items()}
        stored = F._Hours(self.store.conn, hour - F.LOOKBACK_H)
        now = F.current_inputs(self.store.conn, dict.fromkeys(self.values, 0.7), window, set(range(HOUR0, hour)), hour)
        for pk in self.values:
            for a, b in zip(now[pk], stored.inputs(pk, 0.7, hour)):
                self.assertAlmostEqual(a, b, places=9)

    def test_days_heard_tell_apart_what_the_hours_do_not(self):
        spread, burst = [(24, 1)] * 10 + [(24, 0)] * 4, [(24, 10)] + [(24, 0)] * 13
        a, b = (F.features(0.9, 5, 10, 336, 1, blocks) for blocks in (spread, burst))
        self.assertEqual(a[:-1], b[:-1])
        self.assertGreater(a[-1], b[-1])
        self.assertEqual(F.features(0.9, 5, 10, 336, 1, [*burst, (F.MIN_HOURS - 1, 0)]), b)     # a day hardly collected
        self.assertEqual(len(a), F.N_INPUTS)

    def test_weights_of_an_earlier_version_are_fitted_again(self):
        _, _, state = self.replay(range(24, 24 * 16, 12))
        chance, _, new = self.at(24 * 16 - 6, {**state, "w": state["w"][:-1]})
        self.assertEqual((len(new["w"]), new["fit_h"]), (F.N_INPUTS, HOUR0 + 24 * 16 - 6))
        self.assertTrue(all(p is not None for p in chance.values()))

    def test_runs_made_with_other_rules_do_not_train_it(self):
        chance, validation, state = self.replay(range(24, 24 * 14, 12), rules=HI.RULES - 1)
        self.assertEqual((state["n"], validation["reason"]), (0, "too-few-runs"))
        self.assertEqual(set(chance.values()), {None})


if __name__ == "__main__":
    unittest.main()
