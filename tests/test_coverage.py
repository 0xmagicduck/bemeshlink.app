"""Can I connect here? P(reach the main mesh): device ordering, the shared device effect and the
one-chance-per-direction rule, the grid encoding, the API and MCP access, and parity with the
dashboard's JavaScript port."""
import io
import json
import math
import os
import random
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from meshinsight import coverage as C
from meshinsight.analysis import Analyzer
from meshinsight.api import APIError, Snapshot, openapi, reach_data
from meshinsight.mcp import serve_stdio
from meshinsight.planner import Proj
from meshinsight.population import Population
from meshinsight.radio import p_link
from tests.test_scenarios import T_END, cfg, make_store
from tests.js_models import HARNESS

WEB = Path(__file__).resolve().parent.parent / "meshinsight" / "web"
CENTER = (50.85, 4.35)
MODEL = {"mu": 6.0, "beta": -28.0, "xbar": 0.0, "c": -10.0, "tau": 4.0, "block_a0": None, "block_a1": None, "nu": 4}


def place(points):
    """{pk: [lat, lon, tx, rx, 1]} from {pk: (x_km, y_km, tx, rx)} around CENTER."""
    P = Proj(*CENTER)
    return {pk: [*P.ll(x, y), tx, rx, 1] for pk, (x, y, tx, rx) in points.items()}


STREET = C.DEVICES["street"][0]


def link(d, dev, tx=0.0, rx=0.0):
    return min(p_link(MODEL, d, dev, rx, normal=True), p_link(MODEL, d, tx, dev, normal=True))


def fake_report(nodes, main, sigma=4.0):
    return {
        "meta": {"generated": 1, "computed_at": 2, "region": {"name": "Brussels", "lat": CENTER[0], "lon": CENTER[1], "radius_km": 5}},
        "nodes": [{"pk": pk, "name": pk.upper()} for pk in nodes],
        "planner": {"ok": True, "model": MODEL, "nodes": nodes, "terrain": None,
                    "grid": {"step_km": 1.0, "lat0": CENTER[0], "lon0": CENTER[1], "kx": Proj(*CENTER).kx, "ky": Proj(*CENTER).ky}},
        "coverage": {"ok": True, "sigma_db": sigma, "main": sorted(main),
                     "devices": {k: {"db": v[0], "height_m": v[1], "spread_db": v[2]} for k, v in C.DEVICES.items()}},
    }


class TestReach(unittest.TestCase):
    nodes = place({"n": (0, 3, 0, 0), "e": (4, 0, 2, -1), "s": (0, -2, -1, 1), "far": (0, 12, 0, 0)})

    def reach(self, sigma=4.0, nodes=None, main=None):
        nodes = nodes or self.nodes
        return C.Reach(MODEL, nodes, main or set(nodes), CENTER, sigma_db=sigma)

    def test_a_better_device_never_lowers_the_chance(self):
        R = self.reach()
        for lat, lon in [CENTER, Proj(*CENTER).ll(3, 3), Proj(*CENTER).ll(-6, 1)]:
            r = R.at(lat, lon)
            self.assertLessEqual(r["by_device"]["street"], r["by_device"]["window"])
            self.assertLessEqual(r["by_device"]["window"], r["by_device"]["roof"])
            self.assertTrue(0 <= r["p"] <= 1)

    def test_without_a_device_effect_one_repeater_per_direction_is_the_independent_formula(self):
        R = self.reach(sigma=0.0, nodes={k: v for k, v in self.nodes.items() if k != "far"})
        p, _ = R.probability(*CENTER, "roof")         # the roof has no local spread
        expected = 1 - (1 - link(3, 0)) * (1 - link(4, 0, 2, -1)) * (1 - link(2, 0, -1, 1))
        self.assertAlmostEqual(p, expected, places=12)

    def test_repeaters_in_the_same_direction_count_once(self):
        nodes = place({"a": (0, 2, 0, 0), "b": (0.3, 3, 0, 0)})
        p, _ = self.reach(sigma=0.0, nodes=nodes).probability(*CENTER, "roof")
        self.assertAlmostEqual(p, max(link(2, 0), link(math.hypot(0.3, 3), 0)), places=12)

    def test_never_above_independent_links_with_the_same_averages(self):
        rng = random.Random(3)
        for _ in range(5):
            pts = {f"r{i}": (rng.uniform(-8, 8), rng.uniform(-8, 8), rng.gauss(0, 3), rng.gauss(0, 3)) for i in range(12)}
            nodes = place(pts)
            p, _ = self.reach(sigma=4.0, nodes=nodes).probability(*CENTER, "street")
            sigma = math.hypot(4.0, C.DEVICES["street"][2])
            avg = [sum(w * link(math.hypot(x, y), STREET + z * sigma, tx, rx) for z, w in C.GH[5]) for x, y, tx, rx in pts.values()]
            self.assertLessEqual(p, 1 - math.prod(1 - a for a in avg) + 1e-12)

    def test_only_the_main_mesh_counts(self):
        alone = self.reach(main={"far"}).probability(*CENTER, "street")[0]
        self.assertLess(alone, self.reach().probability(*CENTER, "street")[0])

    def test_best_repeaters_and_advice(self):
        r = self.reach().at(*CENTER, "street")
        self.assertEqual([b["pk"] for b in r["best"]][0], "s")
        self.assertEqual(r["best"][0]["dir"], "S")
        self.assertIn(r["advice"], C.ADVICE)
        self.assertEqual(C.advice({"street": 0.9, "window": 1, "roof": 1}), "street_good")
        self.assertEqual(C.advice({"street": 0.6, "window": 1, "roof": 1}), "street_likely")
        self.assertEqual(C.advice({"street": 0.2, "window": 0.6, "roof": 1}), "window")
        self.assertEqual(C.advice({"street": 0.1, "window": 0.3, "roof": 0.7}), "roof")
        self.assertEqual(C.advice({"street": 0, "window": 0.1, "roof": 0.3}), "repeater")
        with self.assertRaises(ValueError):
            self.reach().at(*CENTER, "balloon")

    def test_grid_round_trip(self):
        R = self.reach()
        g = R.grid(3.0, 1.0)
        self.assertEqual(g["size"], 7)
        cells = C.decode_grid(g)
        self.assertIsNone(cells[0][0])                     # corner, outside the radius
        P = Proj(*CENTER)
        for r, c in [(3, 3), (1, 3), (3, 6), (5, 2)]:
            lat, lon = P.ll(c - 3, 3 - r)                  # north row first
            self.assertAlmostEqual(cells[r][c], R.probability(lat, lon, "street", 3)[0], delta=0.5 / 250 + 1e-9)
        inside = [v for row in cells for v in row if v is not None]
        self.assertEqual(g["area_km2"], len(inside))
        self.assertAlmostEqual(g["share_50"], sum(v >= 0.5 for v in inside) / len(inside), delta=0.01)
        (south, west), (north, east) = g["bounds"]
        self.assertLess(south, CENTER[0])
        self.assertGreater(north, CENTER[0])
        self.assertLess(west, CENTER[1])
        self.assertGreater(east, CENTER[1])

    def test_residents_are_read_where_they_live_not_at_their_cell(self):
        r = self.reach()
        lat, lon = r.P.ll(2.4, 0.0)
        pop = Population({"scale": 1.0, "points": [[lat, lon, 100], [*r.P.ll(-1.4, 0.3), 50]]})
        g = r.grid(6.0, 4.0, backend=None, workers=1)
        at = C.residents(r, pop, 6.0, 3, None, None, None, 1)
        for p, (la, lo, _) in zip(at, pop.points):
            self.assertEqual(p, r.probability(la, lo, "street", 3)[0])
        self.assertEqual(C.people_share(g, pop, at=at)["people_expected"], round((100 * at[0] + 50 * at[1]) / 150, 3))
        self.assertNotEqual(C.people_share(g, pop, at=at), C.people_share(g, pop))

    def test_the_street_device_follows_the_planner_offset(self):
        self.assertEqual(C.devices({"companion_offset_db": -12})["street"], (-12.0, 1.5, 6.0))
        self.assertEqual(C.devices({"companion_offset_db": -12})["window"], (-6.0, 6.0, 4.0))
        self.assertEqual(C.devices({})["street"], C.DEVICES["street"])


class TestReachAccess(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        nodes = TestReach.nodes
        self.report = fake_report(nodes, nodes)
        self.path = Path(d.name) / "report.json"
        self.path.write_text(json.dumps(self.report), encoding="utf-8")
        self.snapshot = Snapshot(self.path)

    def test_reach_from_report_matches_the_model(self):
        r = C.reach_from_report(self.report, *CENTER, "window")
        direct = C.Reach(MODEL, TestReach.nodes, TestReach.nodes, CENTER, sigma_db=4.0).at(*CENTER, "window")
        self.assertEqual(r["by_device"], direct["by_device"])
        self.assertEqual(r["best"][0]["name"], "S")
        with self.assertRaises(ValueError):
            C.reach_from_report(self.report, 51.6, 4.35)    # 80 km north
        national = {**self.report, "meta": {**self.report["meta"], "region": {**self.report["meta"]["region"], "radius_km": 160}}}
        self.assertEqual(C.reach_from_report(national, 51.6, 4.35)["p"], 0)     # inside a national instance: an answer, not a refusal
        with self.assertRaises(LookupError):
            C.reach_from_report({**self.report, "coverage": {"ok": False}}, *CENTER)

    def test_a_country_wide_region_answers_everywhere_in_it(self):
        self.report["meta"]["region"]["radius_km"] = 152
        P = Proj(*CENTER)
        self.assertEqual(C.reach_from_report(self.report, *P.ll(0, 100))["p"], 0.0)
        with self.assertRaisesRegex(ValueError, "152 km"):
            C.reach_from_report(self.report, *P.ll(0, 160))

    def test_api_route_validates_and_answers(self):
        self.assertIn("/api/v1/reach", openapi()["paths"])
        data = reach_data(self.snapshot, {"lat": str(CENTER[0]), "lon": str(CENTER[1])})["data"]
        self.assertEqual(data["device"], "street")
        self.assertTrue(0 <= data["p"] <= 1)
        for params in ({"lat": "50.85"}, {"lat": "x", "lon": "4"}, {"lat": "50.85", "lon": "4.35", "device": "kite"},
                       {"lat": "nan", "lon": "4"}, {"lat": "95", "lon": "4"}, {"lat": "50.85", "lon": "4.35", "limit": "3"},
                       {"lat": "51.6", "lon": "4.35"}):
            with self.assertRaises(APIError) as caught:
                reach_data(self.snapshot, params)
            self.assertEqual(caught.exception.status, 400, params)
        self.path.write_text(json.dumps({**self.report, "coverage": {"ok": False}}), encoding="utf-8")
        with self.assertRaises(APIError) as caught:
            reach_data(self.snapshot, {"lat": "50.85", "lon": "4.35"})
        self.assertEqual(caught.exception.status, 404)

    def test_mcp_check_reach(self):
        req = [{"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
               {"id": 2, "method": "tools/call", "params": {"name": "check_reach", "arguments": {"lat": CENTER[0], "lon": CENTER[1], "device": "roof"}}},
               {"id": 3, "method": "tools/call", "params": {"name": "check_reach", "arguments": {"lat": "50.8", "lon": 4.3}}},
               {"id": 4, "method": "tools/call", "params": {"name": "check_reach", "arguments": {"lat": True, "lon": 4.3}}}]
        out = io.StringIO()
        serve_stdio(self.snapshot, io.StringIO("\n".join(json.dumps({"jsonrpc": "2.0", **r}) for r in req) + "\n"), out)
        replies = {r["id"]: r["result"] for r in map(json.loads, out.getvalue().splitlines())}
        self.assertEqual(replies[2]["structuredContent"]["data"]["device"], "roof")
        self.assertTrue(replies[3]["isError"])
        self.assertTrue(replies[4]["isError"])


class TestReportCoverage(unittest.TestCase):
    def test_report_section_and_summary(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        store = make_store(path)
        try:
            rep = Analyzer(store, cfg(), now=T_END).run()
        finally:
            store.close()
            for p in (path, path + "-wal", path + "-shm"):
                if os.path.exists(p):
                    os.remove(p)
        cov = rep["coverage"]
        self.assertTrue(cov["ok"], cov)
        self.assertTrue(set(cov["main"]) <= set(rep["planner"]["nodes"]))
        cells = [v for row in C.decode_grid(cov["grid"]) for v in row if v is not None]
        self.assertTrue(cells and all(0 <= v <= 1 for v in cells))
        self.assertEqual(rep["summary"]["coverage_share"], cov["share_50"])
        self.assertIn("coverage", rep["meta"]["timings"])
        json.dumps(cov, allow_nan=False)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestJavaScriptParity(unittest.TestCase):
    def test_reach_matches_python(self):
        terrain = json.loads((Path(__file__).resolve().parent.parent / "meshinsight" / "brussels-eudem.json").read_text(encoding="utf-8"))
        rng = random.Random(11)
        pts = {f"r{i:02d}": (rng.uniform(-15, 15), rng.uniform(-15, 15), rng.gauss(0, 3), rng.gauss(0, 4)) for i in range(40)}
        nodes = place(pts)
        main = [pk for i, pk in enumerate(nodes) if i % 5]
        report = fake_report(nodes, main, sigma=4.0)
        report["planner"]["terrain"] = {**terrain, "mhz": 869.6}
        points = [Proj(*CENTER).ll(rng.uniform(-18, 18), rng.uniform(-18, 18)) for _ in range(12)]
        expected = [C.reach_from_report(report, lat, lon, dev) for (lat, lon), dev in zip(points, ["street", "window", "roof"] * 4)]
        harness = HARNESS + """
  const input = JSON.parse(require("fs").readFileSync(process.argv[2], "utf8"));
  const R = reachContext(input.planner, input.coverage);
  console.log(JSON.stringify(input.points.map(([lat, lon, dev]) => reachAt(R, lat, lon, dev))));
"""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "h.mjs").write_text(harness, encoding="utf-8")
            (Path(d) / "in.json").write_text(json.dumps({"planner": report["planner"], "coverage": report["coverage"],
                                                         "points": [[lat, lon, e["device"]] for (lat, lon), e in zip(points, expected)]}))
            out = subprocess.run(["node", str(Path(d) / "h.mjs"), str(Path(d) / "in.json")], capture_output=True, text=True, check=True)
        got = json.loads(out.stdout)
        for js, py in zip(got, expected):
            for dev, p in py["by_device"].items():
                self.assertAlmostEqual(js["byDevice"][dev], p, delta=6e-4)    # Python rounds to 3 decimals
            self.assertEqual(js["advice"], py["advice"])
            self.assertEqual([b["pk"] for b in js["best"]], [b["pk"] for b in py["best"]])
            self.assertEqual([b["dir"] for b in js["best"]], [b["dir"] for b in py["best"]])

    def test_learned_layer_and_field_match_python(self):
        """The learned residual (trees on distance, terrain, clutter and sector residuals) and the
        wardriving field give the browser the same probabilities as the API."""
        root = Path(__file__).resolve().parent.parent / "meshinsight"
        terrain = json.loads((root / "brussels-eudem.json").read_text(encoding="utf-8"))
        clutter = json.loads((root / "brussels-clutter.json").read_text(encoding="utf-8"))
        rng = random.Random(23)
        pts = {f"r{i:02d}": (rng.uniform(-12, 12), rng.uniform(-12, 12), rng.gauss(0, 3), rng.gauss(0, 4)) for i in range(25)}
        nodes = place(pts)
        main = sorted(nodes)
        report = fake_report(nodes, main, sigma=4.0)
        report["planner"]["terrain"] = {**terrain, "mhz": 869.6}
        report["coverage"]["clutter"] = {**clutter, "ref_db": {"street": 12.0, "window": 4.0}}
        # trees reading distance, terrain (missing outside the grid), receiver height, the node's effect,
        # its sector residual, clutter at the device and along the path
        trees = [
            [[0, 1, -1, -1, 1, -1, -1], [0.6, 3.0, 0, 0, 0.0, 0, 0], [1, 0, 0, 0, 1, 0, 0], [1, 3, -1, -1, 5, -1, -1],
             [2, 4, -1, -1, 6, -1, -1], [0, 0, 4.0, -2.0, 0, -6.0, 1.0]],
            [[5, -1, 11, -1, -1], [-1.0, 0, 0.2, 0, 0], [0, 0, 1, 0, 0], [1, -1, 3, -1, -1], [2, -1, 4, -1, -1], [0, -5.0, 0, 2.5, -1.5]],
            [[3, -1, 12, -1, -1], [0.5, 0, 8.0, 0, 0], [1, 0, 0, 0, 0], [1, -1, 3, -1, -1], [2, -1, 4, -1, -1], [0, 1.5, 0, 3.0, -2.0]],
        ]
        report["coverage"]["learned"] = {"ok": True, "applied": True, "tau": 3.5, "max_up": 7.0, "features": [], "device_shift": -0.7,
                                         "trees": {"features": [], "base": 0.4, "trees": trees},
                                         "te": {pk: [round(rng.gauss(0, 3), 2) if rng.random() < 0.7 else None for _ in range(8)]
                                                for pk in nodes}}
        cells = [[i, j, round(rng.uniform(-1.5, 1.5), 3)] for i in range(-40, 41, 2) for j in range(-40, 41, 2)]
        report["coverage"]["field"] = {"step_km": 0.5, "bandwidth_km": 0.4, "columns": ["i", "j", "logit"], "cells": cells}
        points = [Proj(*CENTER).ll(rng.uniform(-14, 14), rng.uniform(-14, 14)) for _ in range(15)]
        expected = [C.reach_from_report(report, lat, lon, dev) for (lat, lon), dev in zip(points, ["street", "window", "roof"] * 5)]
        plain = {**report, "coverage": {**report["coverage"], "learned": None, "field": None}}
        self.assertNotEqual([e["by_device"] for e in expected], [C.reach_from_report(plain, lat, lon, e["device"])["by_device"]
                                                                for (lat, lon), e in zip(points, expected)])
        harness = HARNESS + """
  const input = JSON.parse(require("fs").readFileSync(process.argv[2], "utf8"));
  const R = reachContext(input.planner, input.coverage);
  console.log(JSON.stringify(input.points.map(([lat, lon, dev]) => reachAt(R, lat, lon, dev))));
"""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "h.mjs").write_text(harness, encoding="utf-8")
            (Path(d) / "in.json").write_text(json.dumps({"planner": report["planner"], "coverage": report["coverage"],
                                                         "points": [[lat, lon, e["device"]] for (lat, lon), e in zip(points, expected)]}))
            out = subprocess.run(["node", str(Path(d) / "h.mjs"), str(Path(d) / "in.json")], capture_output=True, text=True, check=True)
        for js, py in zip(json.loads(out.stdout), expected):
            for dev, p in py["by_device"].items():
                self.assertAlmostEqual(js["byDevice"][dev], p, delta=6e-4)
            self.assertEqual([b["pk"] for b in js["best"]], [b["pk"] for b in py["best"]])
        # trained on street links, each repeater carries its street effect: the street handheld
        # moves, the window and the roof (above learn.STREET_GATE_M) do not
        street = {**report["coverage"]["learned"], "device": {"heard": 40, "street_applied": True},
                  "street_effects": {pk: round(rng.uniform(-8, 8), 2) for pk in nodes if rng.random() < 0.8}}
        report2 = {**report, "coverage": {**report["coverage"], "learned": street}}
        expected2 = [C.reach_from_report(report2, lat, lon, e["device"]) for (lat, lon), e in zip(points, expected)]
        moved = [a["by_device"]["street"] != b["by_device"]["street"] for a, b in zip(expected, expected2)]
        self.assertTrue(any(moved))
        for a, b in zip(expected, expected2):
            self.assertEqual(a["by_device"]["roof"], b["by_device"]["roof"])
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "h.mjs").write_text(harness, encoding="utf-8")
            (Path(d) / "in.json").write_text(json.dumps({"planner": report2["planner"], "coverage": report2["coverage"],
                                                         "points": [[lat, lon, e["device"]] for (lat, lon), e in zip(points, expected2)]}))
            out = subprocess.run(["node", str(Path(d) / "h.mjs"), str(Path(d) / "in.json")], capture_output=True, text=True, check=True)
        for js, py in zip(json.loads(out.stdout), expected2):
            for dev, p in py["by_device"].items():
                self.assertAlmostEqual(js["byDevice"][dev], p, delta=6e-4)


if __name__ == "__main__":
    unittest.main()
