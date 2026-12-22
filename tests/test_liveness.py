"""Liveness on a bursty repeater: a short lull is not an alarm, hours of silence are."""
import copy
import random
import tempfile
import unittest
from pathlib import Path

from tests import nokey  # noqa: F401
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

    def follow(self, events, start, hours, step=3):
        """One analysis every ``step`` hours from ``start``, each saved like persist() does, of a
        repeater heard at ``events`` under an observer that always listens."""
        out, saved = [], int(min(events) // 3600)
        for k in range(0, hours, step):
            now = start + k * 3600
            first = int(-(-(now - 86400) // 3600))
            c = self.store.conn
            c.executemany("INSERT OR REPLACE INTO hourly VALUES (?,'pk','events',?)",
                          [(h, float(sum(h <= t / 3600 < h + 1 for t in events if t <= now))) for h in range(saved, int(now // 3600))])
            saved = first
            an = Analyzer(self.store, copy.deepcopy(DEFAULT_CONFIG), now=now)
            an.data_now = now
            an.obs_clock = {"obs": [now - 86400 + 60 * i for i in range(1441)]}
            an.relay_events = {"pk": {f"h{t}": [t, 1.0, {"obs"}] for t in events if now - 86400 < t <= now}}
            an.own_tx, an.node_meta = {}, {"pk": {}}
            an.region_relays = {"pk"}
            out.append(an.liveness()["pk"])
            for name, value in an.persist_out.items():
                self.store.put_state(name, value)
        return out

    def test_chance_of_life_never_rises_during_one_silence(self):
        """The packet that left the 24 h window used to take the silence it ended with it: the
        chance rose by a jump at hour 24 and an outage closed without a sign of life."""
        base = NOW - 20 * 86400
        for gap in (2, 5, 11, 26):                                # hours between two packets
            events = [base + h * 3600 + 900 for h in range(0, 14 * 24, gap)]
            with self.subTest(gap=gap):
                self.store.conn.execute("DELETE FROM hourly")
                self.store.conn.execute("DELETE FROM model_state")
                p = [lv["p_alive"] for lv in self.follow(events, events[-1] + 1800, 75)]
                self.assertTrue(all(b <= a + 1e-4 for a, b in zip(p, p[1:])), p)

    def test_an_outage_of_a_repeater_without_history_does_not_turn_into_advert_only(self):
        """Heard for a few hours only, then silent: once its last packet left the window it went from
        down to "advert only", and the outage left the list with nothing heard."""
        events = [NOW - 5 * 86400 + 900 + 120 * i for i in range(120)]           # four busy hours
        rows = self.follow(events, events[-1] + 1800, 96)
        down = [i for i, lv in enumerate(rows) if lv["status"] == "down"]
        self.assertGreater(len(down), 15)
        self.assertEqual({lv["status"] for lv in rows[down[0]:24]}, {"down"})    # to 72 h of silence
        self.assertEqual(rows[-1]["status"], "retired")

    def test_last_sign_of_life_stays_exact_after_it_left_the_window(self):
        events = [NOW - 20 * 86400 + h * 3600 + 777 for h in range(0, 14 * 24, 2)]
        rows = self.follow(events, events[-1] + 1800, 60)
        self.assertEqual({lv["last"] for lv in rows}, {events[-1]})
        self.assertEqual({lv["since_basis"] for lv in rows}, {"relay"})

    def test_hours_before_an_outage_shows(self):
        busy, rare = ([NOW - 20 * 86400 + h * 3600 + 900 for h in range(0, 14 * 24, gap)] for gap in (1, 40))
        detect = []
        for events in (busy, rare):
            self.store.conn.execute("DELETE FROM hourly")
            self.store.conn.execute("DELETE FROM model_state")
            detect.append(self.follow(events, events[-1] + 1800, 1)[0]["detect_h"])
        self.assertLess(detect[0], 12)
        self.assertTrue(detect[1] is None or detect[1] > 24, detect)

    def test_long_dead_repeater_retires(self):
        an = self.analyzer(lambda h: True)
        an.data_now = an.now = NOW + 40 * 86400
        self.assertEqual(an.liveness(nodes={"pk"})["pk"]["status"], "retired")


if __name__ == "__main__":
    unittest.main()
