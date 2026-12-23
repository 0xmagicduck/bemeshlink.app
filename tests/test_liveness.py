"""Liveness on a bursty repeater: a short lull is not an alarm, hours of silence are."""
import copy
import random
import tempfile
import unittest
from pathlib import Path

from tests import nokey  # noqa: F401
from meshinsight.alerts import key_outages
from meshinsight.analysis import Analyzer, backfill_sure_hours, persist, without_gone
from meshinsight.config import DEFAULT_CONFIG
from meshinsight.history import evidence_hours
from meshinsight.resolve import NodeInfo, Resolver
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


class TestAmbiguousHops(unittest.TestCase):
    """A one-byte hop is shared by many repeaters: it does not keep alive one that every packet
    naming its relays on two bytes or more has stopped naming."""

    PK, OTHER = "271b" + "0" * 60, "27aa" + "0" * 60

    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.conn.close)

    def analyzer(self, sure_days, silent_days, name="R", others=()):
        """Named on two bytes every hour for ``sure_days``, then only by a one-byte hop every three
        hours for ``silent_days``, up to NOW."""
        end = int(NOW // 3600)
        fell, first = end - silent_days * 24, end - (silent_days + sure_days) * 24
        rows = []
        for h in range(first, end - 24):
            sure = 5.0 if h < fell else 0.0
            rows += [(h, self.PK, "sure", sure), (h, self.PK, "events", sure or float(h % 3 == 0))]
        self.store.conn.executemany("INSERT OR REPLACE INTO hourly VALUES (?,?,?,?)", rows)
        an = Analyzer(self.store, copy.deepcopy(DEFAULT_CONFIG), now=NOW)
        an.data_now = NOW
        an.nodes = {pk: NodeInfo(pk, name, 2, 50.9, 4.38) for pk in (self.PK, self.OTHER, *others)}
        an.resolver_base = Resolver(an.nodes)
        an.obs_clock = {"obs": [NOW - 86400 + 30 * k for k in range(2881)]}
        an.relay_events = {self.PK: {f"h{h}": [h * 3600.0 + 60, 0.8, {"obs"}] for h in range(end - 24, end) if h % 3 == 0}}
        an.own_tx, an.node_meta, an.region_relays = {}, {self.PK: {}}, {self.PK}
        return an

    def test_one_byte_hops_do_not_keep_a_silent_repeater_up(self):
        lv = self.analyzer(sure_days=6, silent_days=3).liveness()[self.PK]
        self.assertEqual(lv["status"], "down", lv)
        self.assertAlmostEqual(lv["gap_h"], 72.0, delta=1.0)

    def test_a_repeater_only_ever_heard_on_one_byte_hops_is_still_judged_by_them(self):
        """An older firmware does not forward packets with longer hops."""
        lv = self.analyzer(sure_days=0, silent_days=6).liveness()[self.PK]
        self.assertEqual(lv["status"], "up", lv)

    def test_two_repeaters_sharing_two_bytes_are_judged_by_every_hop(self):
        """With a second candidate no two-byte hop names either of them for sure any more."""
        twin = "271b" + "f" * 60
        self.assertEqual(self.analyzer(6, 3, others=(twin,)).liveness()[self.PK]["status"], "up")

    def test_a_key_replaced_by_a_newer_one_is_retired(self):
        """Reinstalled with a new key under the same name, at the same place: gone, not failing."""
        an = self.analyzer(sure_days=0, silent_days=6)
        an.node_meta = {self.PK: {"last_advert": NOW - 5 * 86400, "first_seen": NOW - 6 * 86400},
                        self.OTHER: {"last_advert": NOW - 3600, "first_seen": NOW - 4 * 86400}}
        an.region_relays = {self.PK, self.OTHER}
        self.assertEqual(an.liveness()[self.PK]["status"], "retired")
        an.nodes[self.OTHER].name = "S"                   # another repeater of the same site
        self.assertEqual(an.liveness()[self.PK]["status"], "up")

    def test_silent_for_a_week_is_retired(self):
        self.assertEqual(self.analyzer(sure_days=20, silent_days=8).liveness()[self.PK]["status"], "retired")
        self.assertEqual(self.analyzer(sure_days=20, silent_days=6).liveness()[self.PK]["status"], "down")

    def test_gone_for_a_week_leaves_what_is_published_and_only_that(self):
        an = Analyzer(self.store, copy.deepcopy(DEFAULT_CONFIG), now=NOW)
        day = lambda k: NOW - k * 86400
        an.data_now, an.obs_clock = NOW, {"d": [day(1)]}
        an.observers, an.node_meta = {"d": {}}, {"f": {"last_advert": day(3)}}
        live = {pk: {"status": status, "last": last} for pk, status, last in (
            ("a" * 64, "retired", day(9)), ("b" * 64, "retired", day(4)), ("c" * 64, "down", day(6)), ("d", "retired", day(9)),
            ("e" * 64, "retired", None), ("f", "retired", None))}
        an.gone = an.gone_relays(live)
        self.assertEqual(an.gone, {"a" * 64, "e" * 64})
        an.history_file = {"nodes": {"a" * 64: {}, "c" * 64: {}}}
        report = {"nodes": [{"pk": pk} for pk in live], "edges": [{"a": "a" * 64, "b": "c" * 64}, {"a": "b" * 64, "b": "c" * 64}]}
        out = without_gone(an, report)
        self.assertEqual([n["pk"][0] for n in out["nodes"]], ["b", "c", "d", "f"])
        self.assertEqual((len(out["edges"]), list(an.history_file["nodes"])), (1, ["c" * 64]))
        self.assertEqual(len(report["nodes"]), 6)              # what persist() stored is untouched

    def test_hours_before_the_first_sure_relay_are_not_silences(self):
        """Heard on one-byte hops only for months, then named every other day: no busier than one
        named every other day from the start."""
        def p_alive(lead):
            self.store.conn.execute("DELETE FROM hourly")
            first = int(NOW // 3600) - 24
            self.store.conn.executemany("INSERT INTO hourly VALUES (?,?,'sure',?)",
                                        [(first - k, self.PK, float(k <= 293 and (k - 5) % 48 == 0)) for k in range(1, 294 + lead)])
            an = Analyzer(self.store, copy.deepcopy(DEFAULT_CONFIG), now=NOW)
            an.data_now, an.obs_clock, an.relay_events, an.own_tx = NOW, {"obs": [NOW]}, {}, {}
            an.node_meta = {self.PK: {}}
            return an.liveness(nodes={self.PK})[self.PK]["p_alive"]
        self.assertAlmostEqual(p_alive(0), p_alive(4320))

    def test_evidence_hours_prefer_sure_relays_where_they_were_counted(self):
        rows = [(1, "events", 3.0), (2, "events", 3.0), (2, "sure", 0.0), (3, "events", 3.0), (3, "sure", 1.0)]
        self.store.conn.executemany("INSERT INTO hourly VALUES (?,'pk',?,?)", rows)
        self.assertEqual(evidence_hours(self.store.conn, 0, {"pk"}), {"pk": {1, 3}})
        self.assertEqual(evidence_hours(self.store.conn, 0), {"pk": {1, 2, 3}})

    def test_what_is_stored_keeps_the_own_packets_and_the_hours_of_a_repeater_out_of_service(self):
        """An advert after an outage is a sign of life the next runs must still find; the hours stored
        as 'events' are those counted before run() cut the stray relays."""
        an = self.analyzer(sure_days=6, silent_days=3)
        end = int(NOW // 3600)
        an.own_tx, an.region_relays, an.n_obs, an.t0 = {self.PK: [(NOW - 2 * 3600, "obs")]}, {self.PK, self.OTHER}, 1, NOW - 86400
        an.relay_events[self.OTHER], an.own_tx[self.OTHER] = {}, [(NOW - 2 * 3600, "obs")]
        an.liveness()
        an.stored_hours = an.window_hours()
        an.relay_events[self.PK] = {}
        hours = [h * 3600 for h in range(end - 24, end)]
        keys = ("network_packets", "region_packets", "region_relays", "region_airtime_s")
        report = {"meta": {"generated": NOW, "counts": {}}, "nodes": [], "traffic": {"hours": hours, "series": {k: [1] * 24 for k in keys}},
                  "score": {"value": 50, "ci": [40, 60], "pillars": []}}
        persist(self.store, an, report)
        stored = lambda pk, metric: {h for h, v in self.store.conn.execute(
            "SELECT hour, value FROM hourly WHERE scope=? AND metric=? AND hour >= ? AND value > 0", (pk, metric, end - 24))}
        self.assertEqual(stored(self.PK, "sure"), {end - 2})
        self.assertEqual(stored(self.OTHER, "sure"), set())     # never identified: an advert does not make it so
        self.assertEqual(stored(self.PK, "events"), {h for h in range(end - 24, end) if h % 3 == 0} | {end - 2})

    def test_removed_relays_are_in_no_collision(self):
        twin = "271b" + "f" * 60
        an = self.analyzer(6, 3, others=(twin,))
        an.region_center, an.region_radius = (50.9, 4.38), 50
        pairs = lambda: [p for p in an.collisions()["pairs"] if {p["a"], p["b"]} == {self.PK, twin}]
        self.assertTrue(pairs())
        an.gone = frozenset({twin})
        self.assertFalse(pairs())

    def test_retired_repeaters_do_not_lower_the_bar_of_the_key_ones(self):
        node = lambda pk, imp, status: {"pk": pk, "region": True, "importance": imp, "status": status, "basis": "packets", "gap_h": 5}
        up = [node(f"u{k}", 0.5 + k / 100, "up") for k in range(20)]
        gone = [node(f"r{k}", 0.2, "retired") for k in range(60)]
        report = {"meta": {"generated": NOW}, "nodes": [*up, node("low", 0.3, "down"), node("key", 0.9, "down"), *gone]}
        self.assertEqual([n["pk"] for n in key_outages(report)], ["key"])

    def test_backfill_counts_the_relays_named_on_two_bytes(self):
        c, h0 = self.store.conn, int(NOW // 3600) - 10
        c.execute("INSERT INTO nodes(pubkey, adv_type, source) VALUES (?, 2, 'advert')", (self.PK,))
        c.executemany("INSERT INTO hourly VALUES (?,?,'events',1.0)", [(h, self.PK) for h in range(h0, h0 + 4)])
        for i, (h, path, route) in enumerate(((-1, "27", 1), (0, "271b,9999", 1), (0, "271b", 1), (1, "27", 1), (2, "271B00", 0), (3, "271b", 2))):
            c.execute("INSERT INTO packets(hash, first_seen, route_type, raw_hex) VALUES (?,?,?,'')", (f"p{i}", NOW, route))
            size = len(path.split(",")[0]) // 2
            for o in ("a", "b"):                       # two observers, one relay
                c.execute("INSERT INTO observations(hash, observer, ts, path, hash_size, source, ext_id) VALUES (?,?,?,?,?,'t',?)",
                          (f"p{i}", o, (h0 + h) * 3600 + 5, path, size, f"{i}{o}"))
        # left out of the analysis: a transmission, and a reception on another radio profile
        for x, (direction, radio) in enumerate((("tx", None), ("rx", "869.618,62.5,8,5"))):
            c.execute("INSERT INTO packets(hash, first_seen, route_type, raw_hex) VALUES (?,?,1,'')", (f"x{x}", NOW))
            c.execute("INSERT INTO observations(hash, observer, ts, path, hash_size, direction, radio, source, ext_id) "
                      "VALUES (?,'a',?,'271b',2,?,?,'t',?)", (f"x{x}", (h0 + 1) * 3600 + 5, direction, radio, f"x{x}"))
        c.execute("INSERT INTO adverts(hash, pubkey, first_seen) VALUES ('ad', ?, ?)", (self.PK, (h0 + 1) * 3600 + 5))   # not identified: no count
        self.assertEqual(backfill_sure_hours(self.store, DEFAULT_CONFIG["radio"]), 4)
        self.assertEqual([v for v, in c.execute("SELECT value FROM hourly WHERE metric='sure' ORDER BY hour")], [2, 0, 1, 0])
        self.assertEqual(backfill_sure_hours(self.store, DEFAULT_CONFIG["radio"]), 0)      # once


if __name__ == "__main__":
    unittest.main()
