import math
import random
import unittest

from meshinsight.analysis import Analyzer
from meshinsight.config import load_config
from meshinsight.decoder import PT_ADVERT
from meshinsight.geo import haversine_km
from meshinsight.localization import direct_links, estimate
from meshinsight.planner import Proj
from meshinsight.resolve import NodeInfo
from meshinsight.store import Store


class TestLocalization(unittest.TestCase):
    def setUp(self):
        self.project = Proj(50.85, 4.35)
        self.stations = [(-6, -4), (0, -5), (5, -3), (6, 2), (3, 5), (-2, 6), (-5, 3), (-7, 0)]

    @staticmethod
    def level(x, y, a, b):
        return -26 * math.log10(max(0.3, math.hypot(a - x, b - y)))

    def test_out_of_station_validation_corrects_a_wrong_position(self):
        actual = self.project.ll(1.17, 0.62)
        wrong = self.project.ll(-4, 3)
        for power in (11, 34):
            readings = [(a, b, power + self.level(1.17, 0.62, a, b)) for a, b in self.stations]
            loc = estimate(self.project, readings, -26, wrong, 3)
            self.assertEqual(loc["status"], "accepted")
            self.assertLess(haversine_km(*actual, loc["lat"], loc["lon"]), 0.2)
            self.assertGreater(loc["held_out_gain_db"], 2)
            self.assertEqual(estimate(self.project, readings, -26, actual, 3)["status"], "retain-reported")
            self.assertEqual(estimate(self.project, readings, -26, None, 3)["status"], "accepted")
            self.assertEqual(estimate(self.project, readings, -26, None, 0.1)["status"], "uncertain")

    def test_rejects_stations_on_a_single_road(self):
        readings = [(a, 0, self.level(1, 3, a, 0)) for a in range(-5, 6, 2)]
        self.assertEqual(estimate(self.project, readings, -26, None, 3)["status"], "poor-geometry")

    def test_measures_only_direct_or_unique_long_flood_hops(self):
        tx, collision = "aabbc0" + "0" * 58, "aabbc1" + "0" * 58
        nodes = {pk: NodeInfo(pk, None, 2, None, None) for pk in (tx, collision)}
        rx = "fixed"
        packet = {"route": 1, "type": PT_ADVERT, "origin": tx, "signed": True}

        def copy(**kwargs):
            return {**packet, "obs": [(rx, 0, 0, None, [])], **kwargs}

        packets = [
            copy(),
            copy(obs=[(rx, 0, 1, None, [])] * 5),
            copy(origin=None, obs=[(rx, 0, 2, None, ["aabbc0"])]),
            copy(obs=[(rx, 0, -9, None, ["aa"])]),
            copy(obs=[(rx, 0, -9, None, ["aabb"])]),
            copy(signed=False),
            copy(route=2),
            copy(obs=[(rx, 0, 12, None, [])]),
        ]
        self.assertEqual(direct_links(packets, nodes, {rx: (50.85, 4.35)}, {}, 10),
                         [{"tx": tx, "rx": rx, "n": 3, "median": 1, "d": None}])

    def test_analyzer_uses_estimated_distances_and_preserves_the_directory(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        cfg = load_config(None)
        now = 1765000000
        target = f"{999:064x}"
        true_xy = (1.17, 0.62)
        reported = self.project.ll(-4, 3)
        stations = {f"station-{i}": pt for i, pt in enumerate(self.stations)}
        conn = store.conn
        for rx, (x, y) in stations.items():
            lat, lon = self.project.ll(x, y)
            conn.execute("INSERT INTO observers(id, lat, lon, noise_floor) VALUES (?, ?, ?, -110)", (rx, lat, lon))
        rng = random.Random(17)
        transmitters = [(f"{i:064x}", rng.uniform(-5, 5), rng.uniform(-4, 4)) for i in range(1, 33)]
        transmitters.append((target, *true_xy))
        for tx, x, y in transmitters:
            lat, lon = reported if tx == target else self.project.ll(x, y)
            conn.execute("INSERT INTO nodes(pubkey, adv_type, lat, lon, source) VALUES (?, 2, ?, ?, 'advert')", (tx, lat, lon))
            for attempt in range(3):
                h = f"{tx}-{attempt}"
                conn.execute("INSERT INTO packets(hash, first_seen, route_type, payload_type, payload_ver, hash_size,"
                             "transport, payload_len, raw_hex, origin) VALUES (?, ?, 1, ?, 0, 2, 0, 0, '', ?)",
                             (h, now - 60, PT_ADVERT, tx))
                conn.execute("INSERT INTO adverts(hash, pubkey, first_seen, sig_ok) VALUES (?, ?, ?, 1)",
                             (h, tx, now - 60))
                for i, (rx, (a, b)) in enumerate(stations.items()):
                    reading = 20 + i / 2 + self.level(x, y, a, b)
                    conn.execute("INSERT INTO observations(hash, observer, ts, snr, rssi, source, ext_id)"
                                 "VALUES (?, ?, ?, ?, ?, 'test', ?)",
                                 (h, rx, now - 60, min(reading, 12), reading - 110, f"{h}/{rx}"))
        analyzer = Analyzer(store, cfg, now=now)
        analyzer.load()
        original_distance = analyzer.dist(target, "station-0")
        analyzer.localize()
        loc = analyzer.locations[target]
        self.assertTrue(loc["applied"], loc)
        self.assertEqual(loc["reported"], dict(zip(("lat", "lon"), reported)))
        self.assertNotEqual(analyzer.dist(target, "station-0"), original_distance)
        self.assertLess(haversine_km(*self.project.ll(*true_xy), *analyzer.loc_of(target)), 0.5)
        self.assertEqual(tuple(conn.execute("SELECT lat, lon FROM nodes WHERE pubkey=?", (target,)).fetchone()), reported)

        cfg["localization"]["apply"] = False
        analyzer.load()
        analyzer.localize()
        self.assertFalse(analyzer.locations[target]["applied"])
        self.assertEqual(analyzer.loc_of(target), reported)
