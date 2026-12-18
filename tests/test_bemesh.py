import hashlib
import hmac
import unittest

from meshinsight import bemesh as BM

H = 3600.0


def code(region: str, payload_type: int, payload: bytes) -> int:
    key = hashlib.sha256(f"#{region}".encode()).digest()[:16]
    return int.from_bytes(hmac.new(key, bytes([payload_type]) + payload, hashlib.sha256).digest()[:2], "little")


def states(result):
    return {k: c[0] for k, c in result["checks"].items()}


class ScopeTest(unittest.TestCase):
    def test_belgian_scope_is_named(self):
        payload = bytes(range(40))
        self.assertEqual(BM.scope_of(4, payload, code("be-bru", 4, payload)), "be-bru")
        self.assertEqual(BM.scope_of(4, payload, code("be", 4, payload)), "be")

    def test_foreign_scope(self):
        payload = b"advert payload"
        self.assertEqual(BM.scope_of(4, payload, code("de", 4, payload)), BM.OTHER)


class AssessTest(unittest.TestCase):
    def test_compliant_repeater(self):
        flood = [(k * 47 * H, 2, "be-vwv") for k in range(4)]
        r = BM.assess(flood, zero_hop=1, direct=True, relays=200, deep=0, located=True, collision=None, clock="ok")
        self.assertEqual(r["state"], "ok")
        self.assertEqual(set(states(r).values()), {"ok"})
        self.assertEqual(r["checks"]["advert_interval"][1], 47.0)

    def test_clock_and_flood_max_do_not_set_the_verdict(self):
        flood = [(k * 47 * H, 2, "be") for k in range(4)]
        r = BM.assess(flood, zero_hop=1, direct=True, relays=100, deep=30, located=True, collision=None, clock="unset")
        self.assertEqual((r["checks"]["clock"][0], r["checks"]["flood_max"][0], r["state"]), ("warn", "warn", "ok"))

    def test_old_defaults_warn(self):
        flood = [(k * 12 * H, 1, None) for k in range(10)]
        r = BM.assess(flood, zero_hop=40, direct=True, relays=100, deep=30, located=False, collision="dead", clock="unset")
        self.assertEqual(r["state"], "warn")
        self.assertEqual(set(states(r).values()), {"warn"})

    def test_last_advert_counts_and_one_deep_relay_is_tolerated(self):
        flood = [(0.0, 1, None), (24 * H, 1, None), (48 * H, 2, "be")]
        s = states(BM.assess(flood, 0, False, 50, BM.DEEP_MIN - 1, True, None, None))
        self.assertEqual((s["path_hash"], s["scope"], s["advert_interval"], s["flood_max"]), ("ok", "ok", "ok", "ok"))
        self.assertEqual((s["zero_hop"], s["clock"]), ("unknown", "unknown"))

    def test_foreign_scope_warns(self):
        self.assertEqual(states(BM.assess([(0.0, 2, BM.OTHER)], 0, False, 0, 0, True, None, None))["scope"], "warn")

    def test_nothing_seen(self):
        s = states(BM.assess([], 0, False, 0, 0, True, None, None))
        for key in ("path_hash", "advert_interval", "zero_hop", "scope", "flood_max", "clock"):
            self.assertEqual(s[key], "unknown", key)


if __name__ == "__main__":
    unittest.main()
