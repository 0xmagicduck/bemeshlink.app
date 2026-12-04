"""Clock health from signed advert timestamps: a reboot must not read as a broken clock."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from meshinsight import clock as CK
from meshinsight import decoder
from meshinsight.store import Store

FIX = Path(__file__).parent / "fixtures" / "corescope_sample.json"

NOW = 1_796_400_000.0
H = 3600.0


def series(*parts):
    """parts: (start_seen, n, step_s, offset_s) -> [(seen, claimed)]"""
    out = []
    for start, n, step, off in parts:
        for i in range(n):
            seen = start + i * step
            out.append((seen, seen + off))
    return out


class TestClockAssess(unittest.TestCase):
    def test_ok_and_drift_thresholds_match_corescope(self):
        self.assertEqual(CK.assess(series((NOW - 20 * H, 5, 4 * H, -40)), NOW)["category"], "ok")
        self.assertEqual(CK.assess(series((NOW - 20 * H, 5, 4 * H, 178)), NOW)["category"], "ok")     # 3 min: ok, not drift
        self.assertEqual(CK.assess(series((NOW - 20 * H, 5, 4 * H, -400)), NOW)["category"], "drift")
        self.assertEqual(CK.assess(series((NOW - 20 * H, 5, 4 * H, 100_700)), NOW)["category"], "wrong")

    def test_boot_advert_after_good_clock_is_a_reset_not_unset(self):
        s = series((NOW - 30 * H, 4, 4 * H, -30))
        s.append((NOW - 2 * H, CK.VOLATILE_EPOCH))            # advert sent at boot, clock back to the epoch
        a = CK.assess(s, NOW)
        self.assertEqual(a["category"], "reset")
        self.assertEqual(a["reboots"], 1)
        self.assertAlmostEqual(a["last_good"]["offset_s"], -30)
        self.assertEqual(a["uptime_s"], 0)

    def test_clock_set_after_reboot_is_ok_again(self):
        s = series((NOW - 30 * H, 3, 4 * H, 50))
        s.append((NOW - 10 * H, CK.VOLATILE_EPOCH + 5))
        s += series((NOW - 4 * H, 2, 2 * H, -4))
        a = CK.assess(s, NOW)
        self.assertEqual(a["category"], "ok")
        self.assertEqual(a["reboots"], 1)
        self.assertLess(abs(a["offset_s"]), 10)              # earlier regimes are not averaged in

    def test_never_set_clock_gives_uptime(self):
        boot = NOW - 9 * 86400
        s = [(boot + k * 12 * H, CK.VOLATILE_EPOCH + k * 12 * H) for k in range(1, 18)]
        a = CK.assess(s, NOW)
        self.assertEqual(a["category"], "unset")
        self.assertEqual(a["reboots"], 0)
        self.assertAlmostEqual(a["uptime_s"] / 86400, 8.5, places=3)

    def test_build_date_default_is_unset_without_uptime(self):
        s = [(NOW - 47 * H, 1_773_169_200), (NOW, 1_773_169_200 + 47 * H)]   # 2026-03-10 build-date clock
        a = CK.assess(s, NOW)
        self.assertEqual(a["category"], "unset")
        self.assertIsNone(a["uptime_s"])

    def test_repeated_boot_adverts_of_one_boot_count_once(self):
        boot = NOW - 20 * H
        s = [(boot + 400 + k * 25, CK.VOLATILE_EPOCH + 400 + k * 25) for k in range(3)]    # 3 adverts at boot
        boot2 = NOW - 10 * H                                                                # second boot
        s += [(boot2 + 3 * H, CK.VOLATILE_EPOCH + 3 * H)]
        self.assertEqual(CK.assess(s, NOW)["reboots"], 2)

    def test_single_outlier_does_not_move_the_median(self):
        s = series((NOW - 20 * H, 5, 4 * H, 20))
        s[2] = (s[2][0], s[2][0] + 900)                       # one late-forwarded / odd sample, within a regime
        self.assertEqual(CK.assess(s, NOW)["category"], "ok")

    def test_drift_rate(self):
        s = [(NOW - 72 * H + k * 4 * H, NOW - 72 * H + k * 4 * H - 80 - k * 5) for k in range(18)]   # loses 30 s/day
        a = CK.assess(s, NOW)
        self.assertAlmostEqual(a["drift_s_per_day"], -30.0, places=3)

    def test_observer_offsets(self):
        groups = []
        for k in range(30):
            t = 1000.0 * k
            groups.append([("a", t), ("b", t), ("c", t + 3), ("d", t - 1)])
        off = CK.observer_offsets(groups)
        self.assertAlmostEqual(off["c"], 3.0)       # group median is t: c runs 3 s fast, d 1 s slow
        self.assertAlmostEqual(off["d"], -1.0)
        self.assertAlmostEqual(off["a"], 0.0)
        # fewest-hop receptions only (the 3-hop copy is late), each corrected for its observer
        self.assertEqual(CK.receive_time([("c", 103.0, 0), ("d", 99.0, 0), ("x", 90, 3)], off), 100.0)

    def test_fmt_offset(self):
        self.assertEqual(CK.fmt_offset(100_708), "28 h ahead")
        self.assertEqual(CK.fmt_offset(-80_539_417), "2.6 y behind")
        self.assertEqual(CK.fmt_offset(-17), "17 s behind")


class TestAdvertFirstSeen(unittest.TestCase):
    def test_earliest_reception_wins(self):
        adv = next(x["raw_hex"] for x in json.loads(FIX.read_text()) if decoder.decode(x["raw_hex"]).payload_type == 4)
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.addCleanup(lambda: [os.path.exists(p) and os.remove(p) for p in (path, path + "-wal", path + "-shm")])
        st = Store(path)
        self.addCleanup(st.close)
        st.ingest(adv, "aa" * 32, 2000.0, 5, -90, "t", path=[])
        st.ingest(adv, "bb" * 32, 1990.0, 5, -90, "t", path=[])
        self.assertEqual(st.conn.execute("SELECT first_seen FROM adverts").fetchone()[0], 1990.0)


if __name__ == "__main__":
    unittest.main()
