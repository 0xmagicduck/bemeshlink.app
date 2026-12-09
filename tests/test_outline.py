import base64
import unittest

from meshinsight import belgium, coverage, summary


class OutlineTest(unittest.TestCase):
    def test_country_outline_is_simplified_and_closed_rings(self):
        rings = belgium.outline("be", 0.38)
        self.assertGreater(len(rings), 10)
        self.assertLess(sum(map(len, rings)), 4000)
        for ring in rings:
            self.assertGreaterEqual(len(ring), 4)
            for lat, lon in ring:
                self.assertTrue(49.4 < lat < 51.6 and 2.5 < lon < 6.5)

    def test_subareas(self):
        self.assertEqual(belgium.subareas("be"), ["be-bru", "be-vlg", "be-wal"])
        self.assertEqual(len(belgium.subareas("be-wal")), 5)
        self.assertEqual(belgium.subareas("be-bru"), [])


class InsideShareTest(unittest.TestCase):
    def grid(self, values, n):
        return {"size": n, "step_km": 1.0, "bounds": [[0.0, 0.0], [1.0, 1.0]],
                "data": base64.b64encode(bytes(values)).decode("ascii")}

    def test_only_cells_inside_the_rings_count(self):
        # 4 × 4 grid, north row first; the square ring covers the west half
        n = 4
        values = [250, 250, 0, 0] * n
        ring = [(0.0, 0.0), (1.0, 0.0), (1.0, 0.5), (0.0, 0.5)]
        got = coverage.inside_share(self.grid(values, n), [ring])
        self.assertEqual(got["share_50"], 1.0)
        self.assertEqual(got["area_km2"], 8.0)

    def test_a_hole_is_left_out(self):
        n = 4
        values = [250] * 4 + [250, 0, 0, 250] * 2 + [250] * 4
        outer = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
        hole = [(0.26, 0.26), (0.74, 0.26), (0.74, 0.74), (0.26, 0.74)]
        got = coverage.inside_share(self.grid(values, n), [outer, hole])
        self.assertEqual(got["share_50"], 1.0)
        self.assertEqual(got["area_km2"], 12.0)

    def test_nothing_without_rings(self):
        self.assertIsNone(coverage.inside_share(self.grid([0] * 4, 2), []))


class AreasTest(unittest.TestCase):
    def test_repeaters_counted_by_region(self):
        nodes = [
            {"lat": 50.85, "lon": 4.35, "status": "up"},          # Brussels
            {"lat": 51.05, "lon": 3.72, "status": "up"},          # Ghent
            {"lat": 51.22, "lon": 4.40, "status": "down"},        # Antwerp
            {"lat": 50.47, "lon": 4.87, "status": "up"},          # Namur
            {"lat": 0.0, "lon": 0.0, "status": "up"},             # not located
        ]
        got = {a["code"]: (a["up"], a["in_service"], a["down"]) for a in summary._areas("be", nodes)}
        self.assertEqual(got, {"be-bru": (1, 1, 0), "be-vlg": (1, 2, 1), "be-wal": (1, 1, 0)})
        self.assertEqual(summary._areas(None, nodes), [])


if __name__ == "__main__":
    unittest.main()


class PeopleShareTest(unittest.TestCase):
    def test_residents_weighted_by_their_cell(self):
        class Pop:
            points = [(0.9, 0.1, 300.0), (0.9, 0.9, 100.0), (0.1, 0.1, 50.0), (5.0, 5.0, 999.0)]
        grid = InsideShareTest.grid(None, [250, 0, 125, 0], 2)   # NW reached, SW at 0.5
        got = coverage.people_share(grid, Pop())
        self.assertEqual(got["residents"], 450)
        self.assertEqual(got["people_50"], round(350 / 450, 3))
        self.assertEqual(got["people_80"], round(300 / 450, 3))
        mask = bytearray([0, 1, 1, 1])                             # leave the NW cell out
        self.assertEqual(coverage.people_share(grid, Pop(), mask)["residents"], 150)
