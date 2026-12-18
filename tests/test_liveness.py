"""Liveness on a bursty repeater: a short lull is not an alarm, hours of silence are."""
import copy
import random
import tempfile
import unittest
from pathlib import Path

from meshinsight.analysis import Analyzer
from meshinsight.config import DEFAULT_CONFIG
from meshinsight.store import Store

NOW = 1_800_000_000.0


def bursty_analyzer(silence_s: float, seed: int = 3) -> Analyzer:
    """One busy observer (a packet every 30 s) and one repeater relaying in bursts:
    mostly every 1-5 min, now and then a 30-50 min lull, over 24 h, then ``silence_s`` of nothing."""
    an = Analyzer(None, copy.deepcopy(DEFAULT_CONFIG), now=NOW)
    rng = random.Random(seed)
    an.data_now = NOW
    an.obs_clock = {"obs": [NOW - 86400 + 30 * k for k in range(int(86400 / 30) + 1)]}
    t, events = NOW - 86400, {}
    while True:
        t += rng.uniform(1800, 3000) if rng.random() < 0.04 else rng.uniform(60, 300)
        if t > NOW - silence_s:
            break
        events[f"h{len(events)}"] = [t, 1.0, {"obs"}]
    an.relay_events = {"pk": events}
    an.own_tx = {}
    an.node_meta = {"pk": {}}
    return an


class TestBurstyLiveness(unittest.TestCase):
    def test_short_lull_of_busy_repeater_stays_up(self):
        an = bursty_analyzer(22 * 60)
        lv = an.liveness(nodes={"pk"})["pk"]
        self.assertEqual(lv["status"], "up", lv)

    def test_long_silence_is_down(self):
        an = bursty_analyzer(4 * 3600)
        lv = an.liveness(nodes={"pk"})["pk"]
        self.assertIn(lv["status"], ("down", "likely-down"), lv)

    def test_failure_prior_grows_with_silence(self):
        an = bursty_analyzer(0)
        self.assertLess(an._p_failed(20 * 60), 0.001)
        self.assertAlmostEqual(an._p_failed(30 * 86400), 1 - 2.718281828 ** -1, places=4)
        self.assertEqual(an._p_failed(-5), 0.0)



class TestHistoryLiveness(unittest.TestCase):
    """The stored hourly history (store.hourly 'events') judges silences beyond the 24 h window."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "mesh.db")
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.store.conn.close)

    def analyzer(self, pattern, days=14):
        """``pattern(hour_of_day)`` -> active; ``days`` stored before the window, nothing in the window."""
        first = int((NOW - 86400) // 3600)
        self.store.conn.executemany("INSERT OR REPLACE INTO hourly VALUES (?,?,?,?)",
                                    [(h, "pk", "events", 3.0 if pattern(h % 24) else 0.0)
                                     for h in range(first - days * 24, first)])
        an = Analyzer(self.store, copy.deepcopy(DEFAULT_CONFIG), now=NOW)
        an.data_now = NOW
        an.obs_clock, an.relay_events, an.own_tx, an.node_meta = {"obs": [NOW]}, {}, {}, {"pk": {}}
        return an

    def test_silence_past_the_window_stays_an_outage(self):
        lv = self.analyzer(lambda h: True).liveness(nodes={"pk"})["pk"]
        self.assertEqual((lv["basis"], lv["status"]), ("packets", "down"), lv)
        self.assertAlmostEqual(lv["gap_h"], 24.0, places=3)

    def test_history_tolerates_the_repeaters_usual_silences(self):
        # quiet 8 h every night: a 3 h silence is ordinary for it, not for an always-busy one
        # this window alone: a relay every 2 min for 21 h, then 3 h of silence, which it calls an outage
        window = {f"h{k}": [NOW - 3 * 3600 - 120 * k, 1.0, {"obs"}] for k in range(630)}
        clock = {"obs": [NOW - 86400 + 30 * k for k in range(2881)]}
        for pattern, expected in ((lambda h: h >= 8, "up"), (lambda h: True, "down")):
            an = self.analyzer(pattern)
            an.relay_events, an.obs_clock = {"pk": dict(window)}, clock
            self.assertEqual(an.liveness(nodes={"pk"})["pk"]["status"], expected)

    def test_long_dead_repeater_retires(self):
        an = self.analyzer(lambda h: True)
        an.data_now = an.now = NOW + 40 * 86400
        self.assertEqual(an.liveness(nodes={"pk"})["pk"]["status"], "retired")


if __name__ == "__main__":
    unittest.main()
