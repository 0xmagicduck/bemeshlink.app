import json
import math
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import nokey  # noqa: F401
from meshinsight import coverage as COV, packets
from meshinsight.analysis import Analyzer
from meshinsight.config import load_config
from meshinsight.decoder import PT_ADVERT
from meshinsight.geo import haversine_km
from meshinsight.localization import _estimate_with_street, direct_links, estimate, street_block
from meshinsight.planner import Proj
from meshinsight.resolve import NodeInfo
from meshinsight.store import Store
from meshinsight.wardrive import WardriveStore, fold_of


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

    def test_hybrid_fits_separate_levels_for_the_fixed_observers_and_each_handheld(self):
        x, y = 0.6, 0.4
        fixed = [(a, b, 25 + self.level(x, y, a, b)) for a, b in self.stations[:3]]
        street = []
        for i, power in enumerate((-3, 10)):
            points = [(a / 2 + i * 0.2, b / 2) for a, b in self.stations]
            street.append((
                [(a, b, power - 30 * math.log10(math.hypot(a - x, b - y))) for a, b in points],
                [street_block(self.project, *self.project.ll(a, b)) for a, b in points],
            ))
        result = _estimate_with_street(self.project, fixed, -26, street, None, 3)
        self.assertEqual(result["status"], "accepted", result)
        self.assertLess(haversine_km(*self.project.ll(x, y), result["lat"], result["lon"]), 0.2)

    def test_analyzer_locates_from_wardriving_and_rejects_a_single_road(self):
        cfg = load_config(None)
        project = Proj(cfg["region"]["lat"], cfg["region"]["lon"])
        store = Store(":memory:")
        self.addCleanup(store.close)
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        cfg["wardrive_db"] = Path(work.name) / "wardrive.db"
        wardrive = WardriveStore(cfg["wardrive_db"])
        self.addCleanup(wardrive.close)
        target, road, off_band = ("aa" * 32, "bb" * 32, "cc" * 32)
        silent = "dd" * 32          # as well measured as the target, but it declares no position
        declared = project.ll(3, -2)
        store.conn.executemany("INSERT INTO nodes(pubkey, name, adv_type, lat, lon, source) VALUES (?, 'BE-BRU', 2, ?, ?, 'advert')",
                               ((target, *declared), (road, None, None), (off_band, None, None), (silent, None, None)))
        now = 1765000000 // 86400 * 86400 + 6 * 3600        # the first report that reads the day before
        true_xy = (0.25, 0.35)
        track = [(a / 2 + 0.15, b / 2 + 0.15) for a in range(-8, 9) for b in range(-8, 9)
                 if 1.5 <= math.hypot(a / 2, b / 2) <= 4 and (a + b) % 2 == 0]
        items = []
        for pk, points in ((target, track + [track[0]] * 20), (off_band, track), (silent, track),
                           (road, [(x / 2 + 0.15, 0.15) for x in range(-10, 11) if abs(x) > 2])):
            for i, (x, y) in enumerate(points):
                lat, lon = project.ll(x, y)
                snr = 8 - 30 * math.log10(math.hypot(x - true_xy[0], y - true_xy[1]))
                item = {"timestamp": now - 7 * 3600 - i * 5, "lat": lat, "lon": lon,
                        "radio_freq": "869.618,62.5,9,8" if pk == off_band else "869.618,62.5,8,8"}
                if pk == target and i % 2:
                    item.update(type="RX", heard_repeats=f"{pk[:4]}({snr:.2f})")
                else:
                    item.update(type="DISC", repeater_id=pk[:2], public_key=pk, local_snr=snr)
                items.append(item)
        self.assertEqual(wardrive.add(items, contributor="test", via="test", now=now)["accepted"], len(items))
        analyzer = Analyzer(store, cfg, now=now)
        analyzer.load()
        analyzer.localize()
        loc = analyzer.locations[target]
        self.assertTrue(loc["applied"], loc)
        self.assertEqual(loc["method"], "wardrive")
        self.assertEqual(loc["stations"], 0)
        self.assertLessEqual(loc["wardrive_cells"], len(track))
        self.assertLess(haversine_km(*project.ll(*true_xy), *analyzer.loc_of(target)), 0.3)
        self.assertEqual(analyzer.locations[road]["status"], "poor-geometry")
        self.assertNotIn(off_band, analyzer.locations)
        self.assertEqual(tuple(store.conn.execute("SELECT lat, lon FROM nodes WHERE pubkey=?", (target,)).fetchone()), declared)
        self.assertEqual(analyzer.public_loc(target), declared)
        self.assertEqual({k: analyzer.locations[silent][k] for k in ("status", "applied", "reason")},
                         {"status": "accepted", "applied": False, "reason": "undeclared"})
        self.assertIsNone(analyzer.loc_of(silent))
        self.assertEqual(analyzer.public_loc(silent), (None, None))

        used = analyzer._location_training_blocks
        self.assertTrue(used)
        self.assertTrue(all(street_block(project, s["lat"], s["lon"]) not in used
                            for s in items if fold_of(project, s["lat"], s["lon"]) == 0))
        cfg["localization"]["apply"] = False
        analyzer.load()
        analyzer.localize()
        self.assertFalse(analyzer.locations[target]["applied"])
        self.assertFalse(analyzer._location_training_blocks)
        cfg["localization"]["wardrive"] = False
        analyzer.load()
        analyzer.localize()
        self.assertEqual(analyzer.locations, {})
        self.assertFalse(analyzer._location_training_blocks)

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

        with patch("meshinsight.analysis.COV.build", wraps=COV.build) as mapped:
            report = Analyzer(store, cfg, now=now).run()
        # the coverage map, and the tiles volunteers compute, start from the published position too
        self.assertEqual(tuple(mapped.call_args.args[0]["nodes"][target][:2]), reported)
        node = next(n for n in report["nodes"] if n["pk"] == target)
        self.assertEqual((node["lat"], node["lon"], node["source"]), (*reported, "declared"))
        self.assertTrue(node["location_estimate"]["applied"])
        self.assertIn(target, {n["pk"] for n in report["evidence_layers"]["declared"]["nodes"]})
        for estimate_out in (n["location_estimate"] for n in report["nodes"] if "location_estimate" in n):
            self.assertFalse({"lat", "lon", "reported"} & estimate_out.keys())
        self.assertNotIn(str(round(loc["lat"], 5)), json.dumps(report))

        cfg["localization"]["apply"] = False
        analyzer.load()
        analyzer.localize()
        self.assertFalse(analyzer.locations[target]["applied"])
        self.assertEqual(analyzer.loc_of(target), reported)

    def test_companions_and_sensors_are_shown_to_about_a_kilometre(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        keys = {1: "a1" * 32, 2: "a2" * 32, 3: "a3" * 32, 4: "a4" * 32}
        for kind, pk in keys.items():
            store.conn.execute("INSERT INTO nodes(pubkey, name, adv_type, lat, lon, source) VALUES (?, 'n', ?, 50.84567, 4.35678, 'advert')",
                               (pk, kind))
            store.conn.execute("INSERT INTO observers(id, lat, lon) VALUES (?, 50.84567, 4.35678)", (pk,))
        an = Analyzer(store, load_config(None), now=1765000000)
        an.load()
        an.localize()
        for kind, pk in keys.items():
            self.assertEqual(an.public_loc(pk), (50.85, 4.36) if kind in (1, 4) else (50.84567, 4.35678))
            self.assertEqual(an.loc_of(pk), (50.84567, 4.35678))
        stats = {"ts": 0, "region": True, "hash": "h"}
        an.data_now = an.now
        an.packets, an.pkt_stats = {"h": {"type": 4}}, [stats]
        with patch("meshinsight.packets._packet", lambda an, h, s, node, obs: [node(keys[1]), obs(keys[4])]):
            doc = packets.export(an)
        self.assertEqual((doc["nodes"][0][2:], doc["observers"][0][2:]), ([50.85, 4.36], [50.85, 4.36]))
