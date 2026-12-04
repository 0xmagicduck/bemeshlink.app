"""Liveness on a bursty repeater: a short lull is not an alarm, hours of silence are."""
import copy
import random
import unittest

from meshinsight.analysis import Analyzer
from meshinsight.config import DEFAULT_CONFIG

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


if __name__ == "__main__":
    unittest.main()
