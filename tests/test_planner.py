import json
import math
import random
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from meshinsight import planner as P
from meshinsight.population import DEFAULT, Population
from meshinsight.terrain import Terrain
from tests.js_models import HARNESS


class FakePopulation:
    """Residents per grid cell from a function of the cell index."""

    def __init__(self, fn):
        self.fn = fn

    def per_cell(self, proj, step, keys):
        return {k: self.fn(*k) for k in keys}

    def meta(self):
        return {"source": "test", "dataset": "test", "license": "test"}


def ring(projection, radius, n=8):
    nodes = {}
    for k in range(n):
        a = 2 * math.pi * k / n
        lat, lon = projection.ll(radius * math.sin(a), radius * math.cos(a))
        nodes[f"r{k}"] = dict(lat=lat, lon=lon, name=f"r{k}", tx=0, rx=0, region=True)
    adj = {f"r{k}": {f"r{(k - 1) % n}", f"r{(k + 1) % n}"} for k in range(n)}
    return nodes, adj


class TestPlanner(unittest.TestCase):
    center = (50.85, 4.35)
    model = {'ok': True, 'mu': 6, 'beta': -28, 'xbar': 0, 'c': -10, 'tau': 4,
             'omega': 2, 'block_a0': None, 'block_a1': None, 'nu': 4}
    graph = {'a': {'b'}, 'b': {'a', 'c'}, 'c': {'b'}}

    def test_projection_and_cut_vertices(self):
        projection = P.Proj(*self.center)
        self.assertEqual(projection.ll(0, 0), self.center)
        x, y = projection.xy(*projection.ll(-3, 2))
        self.assertAlmostEqual(x, -3)
        self.assertAlmostEqual(y, 2)
        exposed, main, two = P.resilience(self.graph, set(self.graph))
        self.assertEqual(main, set(self.graph))
        self.assertEqual(two, {'b'})
        self.assertEqual(exposed, {'c'})          # a symmetric split keeps the smaller key

    def test_an_island_is_outside_the_main_mesh_not_exposed(self):
        graph = {**self.graph, 'x': set()}
        exposed, main, _ = P.resilience(graph, set(graph))
        self.assertEqual(exposed, {'c'})
        self.assertNotIn('x', main)

    def test_incremental_gain_matches_a_rebuild(self):
        rnd = random.Random(7)
        checked = 0
        for _ in range(2000):
            n = rnd.randint(3, 14)
            names = [f"n{i}" for i in range(n)]
            adj = {u: set() for u in names}
            for u in names:
                for v in names:
                    if u < v and rnd.random() < 0.22:
                        adj[u].add(v)
                        adj[v].add(u)
            region = {u for u in names if rnd.random() < 0.7}
            mesh = P.Mesh(adj, region)
            links = set(rnd.sample(names, rnd.randint(1, min(5, n))))
            self.assertEqual(mesh.gain(links), mesh.recompute(links) if len(links) >= 2 else (0, 0, 0))
            anchor = rnd.choice(names)
            new = links - {anchor} - adj[anchor]
            if new:
                self.assertEqual(mesh.gain(new, anchor=anchor), mesh.recompute(new, anchor=anchor))
                checked += 1
        self.assertGreater(checked, 800)

    def test_plan_proposes_connected_sites_and_never_reduces_coverage(self):
        projection = P.Proj(*self.center)
        nodes = {}
        for key, x in zip(self.graph, (-2, 0, 2)):
            lat, lon = projection.ll(x, 0)
            nodes[key] = dict(lat=lat, lon=lon, name=key, tx=0, rx=0, region=True)
        res = P.plan(self.model.copy(), nodes, self.graph, set(self.graph), self.center, 4,
                     {'grid_km': 1, 'margin_km': 0, 'spacing_km': 2}, obs_count={'a': 0, 'c': 1})
        self.assertTrue(res['ok'])
        self.assertTrue(res['greedy'])
        self.assertTrue(res['observer_sites'])
        self.assertEqual(res['base']['two_neighbours'], 1)
        self.assertEqual(res['unit'], 'km2')
        coverage = [res['coverage']['expected_km2']] + [s['after']['expected_coverage_km2'] for s in res['greedy']]
        self.assertEqual(coverage, sorted(coverage))
        self.assertTrue(all(0.5 <= s['p_connected'] <= 1 for s in res['greedy']))
        # the first repeater takes both ends off their single point of failure
        self.assertGreater(res['greedy'][0]['exposed_fixed'], 0)
        json.dumps(res, allow_nan=False)
        again = P.plan(self.model.copy(), nodes, self.graph, set(self.graph), self.center, 4,
                       {'grid_km': 1, 'margin_km': 0, 'spacing_km': 2}, obs_count={'a': 0, 'c': 1})
        self.assertEqual(json.dumps(res, sort_keys=True), json.dumps(again, sort_keys=True))

    def test_a_gap_is_planned_without_any_single_likely_link(self):
        """Regression: a populated gap ringed by repeaters 4.5 km away, each link about 30 %.
        No link is more likely than not, yet the repeater joins the mesh with P ~ 0.94; the
        planner used to propose nothing there."""
        projection = P.Proj(*self.center)
        nodes, adj = ring(projection, 4.5)
        crowd = FakePopulation(lambda i, j: 5000 if abs(i) <= 1 and abs(j) <= 1 else 10)
        res = P.plan(self.model.copy(), nodes, adj, set(nodes), self.center, 6,
                     {'grid_km': 1, 'margin_km': 0, 'spacing_km': 2, 'picks': 1, 'companion_offset_db': -10.0},
                     population=crowd)
        first = res['greedy'][0]
        self.assertEqual(res['unit'], 'people')
        self.assertLessEqual(math.hypot(*projection.xy(first['lat'], first['lon'])), 1.5)
        self.assertEqual(first['n_links'], 0)
        self.assertGreater(first['p_connected'], 0.8)
        self.assertGreater(first['coverage_people'], 10000)
        self.assertGreater(first['people_50'], 0)
        self.assertIsNotNone(first['offset_p90_db'])
        self.assertEqual(res['sites']['coverage'][0]['lat'], first['lat'])

    def test_residents_steer_the_plan(self):
        projection = P.Proj(*self.center)
        nodes = {}
        for key, x in (('w', -1.0), ('e', 1.0)):
            lat, lon = projection.ll(x, 0)
            nodes[key] = dict(lat=lat, lon=lon, name=key, tx=0, rx=0, region=True)
        adj = {'w': {'e'}, 'e': {'w'}}
        cfg = {'grid_km': 1, 'margin_km': 0, 'spacing_km': 2, 'picks': 1}
        for side in (-1, 1):
            crowd = FakePopulation(lambda i, j, side=side: 3000 if i * side >= 3 else 0)
            res = P.plan(self.model.copy(), nodes, adj, set(nodes), self.center, 6, cfg, population=crowd)
            x, _ = projection.xy(res['greedy'][0]['lat'], res['greedy'][0]['lon'])
            self.assertGreater(x * side, 1.5)

    def test_evidence_links_join_rare_relays(self):
        projection = P.Proj(*self.center)
        nodes = {}
        for key, x in zip(('a', 'b', 'q'), (-1, 0, 1)):
            lat, lon = projection.ll(x, 0)
            nodes[key] = dict(lat=lat, lon=lon, name=key, tx=0, rx=0, region=True)
        adj = {'a': {'b'}, 'b': {'a'}}
        cfg = {'grid_km': 1, 'margin_km': 0}
        alone = P.plan(self.model.copy(), nodes, adj, set(nodes), self.center, 3, cfg)
        joined = P.plan(self.model.copy(), nodes, adj, set(nodes), self.center, 3, cfg, evidence=[('q', 'b')])
        self.assertEqual(alone['base']['in_main'], 2)
        self.assertEqual(joined['base']['in_main'], 3)
        self.assertEqual(joined['evidence_edges'], [['b', 'q']])
        self.assertIn('q', joined['main'])

    def test_joining_a_repeater_nobody_hears_relay_earns_nothing(self):
        projection = P.Proj(*self.center)
        nodes, adj = ring(projection, 2)
        lat, lon = projection.ll(0.3, 0)
        nodes["mute"] = dict(lat=lat, lon=lon, name="mute", tx=0, rx=0, region=True)
        lat, lon = projection.ll(0, 40)
        nodes["cut"] = dict(lat=lat, lon=lon, name="cut", tx=0, rx=0, region=True)
        res = P.plan(self.model.copy(), nodes, adj, set(nodes), self.center, 6, {'grid_km': 1.5, 'margin_km': 0, 'spacing_km': 1})
        self.assertEqual((res['unobserved'], res['base']['unobserved'], res['base']['region_alive']), (['mute'], 1, 10))
        self.assertTrue(res['sites']['balanced'])
        for s in res['sites']['balanced']:
            self.assertLess(s['joined_main'], 0.5)            # "cut", at the very end of its range
        self.assertNotIn('mute', {u['pk'] for u in res['upgrades']})

    def street_plan(self, town_km, **kw):
        """A mesh in the west, one town ``town_km`` east, a 5 km grid."""
        projection = P.Proj(*self.center)
        nodes, adj = ring(projection, 1.5)
        pop = Population({"scale": 1.0, "points": [[*projection.ll(town_km + a, b), 100] for a in (-.6, 0, .6) for b in (-2, 0, 2)]})
        model = {**self.model, 'mu': 14, 'sigma_tx': 3.0}
        kw = {"street": {"device": [-20.0, 1.5, 6.0], "clutter": None, "clutter_ref": None, "field": None}, **kw}
        return P.plan(model, nodes, adj, set(nodes), self.center, 10, {'grid_km': 5, 'margin_km': 0, 'picks': 2}, population=pop,
                      **kw), pop, nodes, model

    def test_residents_are_counted_where_they_live_not_by_the_cell(self):
        res, pop, nodes, model = self.street_plan(5.0)
        self.assertEqual(res["residents_basis"], "points")
        best = res["greedy"][0]
        # the same count by hand: "Can I connect here?" with and without the repeater, given that it joins
        from meshinsight.coverage import GH, Reach
        pts = {k: (n["lat"], n["lon"], n["tx"], n["rx"]) for k, n in nodes.items()}
        table = {"street": (-20.0, 1.5, 6.0)}
        gain = 0.0
        for z, w in GH[3]:
            new = {**pts, "new": (best["lat"], best["lon"], 3 * z, 3 * z)}
            a, b = (Reach(model, x, set(x), self.center, sigma_db=3.0, table=table) for x in (pts, new))
            gain += w * sum(n * (b.probability(la, lo, quad=3)[0] - a.probability(la, lo, quad=3)[0]) for la, lo, n in pop.points)
        self.assertGreater(best["p_connected"], 0.9)
        self.assertAlmostEqual(best["coverage_people"], gain, delta=0.12 * gain)
        self.assertLess(best["people_50"], 900)               # not the town because its cell crossed a half
        self.assertEqual(res["greedy"][-1]["after"]["people_gained"], sum(g["coverage_people"] for g in res["greedy"]))

    def test_a_site_is_placed_inside_its_cell_and_each_province_gets_one(self):
        res, *_ = self.street_plan(6.0)
        x, _ = P.Proj(*self.center).xy(res["sites"]["coverage"][0]["lat"], res["sites"]["coverage"][0]["lon"])
        self.assertNotEqual(round(x, 2) % 5, 0)               # nearer the town than the 5 km lattice allows
        self.assertEqual(len({p["area"] for p in res["provinces"]}), len(res["provinces"]))
        self.assertIn("be-bru", {p["area"] for p in res["provinces"]})
        with mock.patch("meshinsight.accel.backend", return_value=None):
            pure, *_ = self.street_plan(6.0)
        self.assertEqual(pure["sites"], res["sites"])

    def test_a_province_site_stays_in_its_province(self):
        from meshinsight.belgium import province
        res, *_ = self.street_plan(-4.0)                      # a town across the border from its cell's centre
        self.assertGreater(len(res["provinces"]), 1)
        for s in res["provinces"]:
            self.assertEqual(province(s["lat"], s["lon"]), s["area"])

    def test_places_tried_inside_a_cell_leave_the_rest_of_the_plan_alone(self):
        obs = {k: 0 for k in list(ring(P.Proj(*self.center), 1.5)[0])[:3]}
        fine, coarse = (self.street_plan(6.0, obs_count=obs, observer_rx=-8.0, **kw)[0] for kw in ({}, {"street": None}))
        self.assertTrue(coarse["observer_sites"] and coarse["upgrades"])
        self.assertEqual(fine["observer_sites"], coarse["observer_sites"])     # on the grid, not at the places tried
        self.assertEqual(fine["upgrades"], coarse["upgrades"])                 # grid residents over the grid's best

    def test_lattice_is_stratified_per_sector(self):
        pts = P.lattice(31)
        for s in range(P.SECTORS):
            col = sorted(p[s] for p in pts)
            self.assertTrue(all(abs(v - (k + 0.5) / 31) < 1e-12 for k, v in enumerate(col)))

    def test_unavailable_model_and_invalid_grid(self):
        self.assertFalse(P.plan({'ok': False}, {}, {}, set(), self.center, 4)['ok'])
        with self.assertRaises(ValueError):
            P.plan(self.model.copy(), {}, {}, set(), self.center, 4, {'grid_km': 0})


class TestPopulation(unittest.TestCase):
    def test_cells_receive_the_nearest_hexagons(self):
        projection = P.Proj(50.85, 4.35)
        pop = Population({"scale": 1e-4, "points": [
            [round(lat * 1e4), round(lon * 1e4), n] for lat, lon, n in (
                (*projection.ll(0.2, 0.1), 100), (*projection.ll(1.1, -0.2), 40), (*projection.ll(30, 30), 7))]})
        cells = pop.per_cell(projection, 1.0, [(0, 0), (1, 0), (2, 0)])
        self.assertEqual(cells, {(0, 0): 100, (1, 0): 40, (2, 0): 0})

    def test_packaged_belgian_grid(self):
        pop = Population.load(DEFAULT)
        total = sum(n for *_, n in pop.points)
        self.assertGreater(total, 11_000_000)
        self.assertLess(total, 12_500_000)
        projection = P.Proj(50.8503, 4.3517)
        brussels = pop.per_cell(projection, 1.0, [(i, j) for i in range(-6, 7) for j in range(-6, 7)])
        self.assertGreater(sum(brussels.values()), 500_000)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestJavaScriptParity(unittest.TestCase):
    def test_what_if_matches_the_planner(self):
        """The dashboard's click-to-test (planSite) scores the published sites as planner.py does."""
        center = (50.8503, 4.3517)
        projection = P.Proj(*center)
        rng = random.Random(5)
        nodes, adj = {}, {}
        for k in range(22):
            x, y = rng.uniform(-9, 9), rng.uniform(-9, 9)
            lat, lon = projection.ll(x, y)
            # as published: positions to 5 decimals, effects to 2
            nodes[f"n{k:02d}"] = dict(lat=round(lat, 5), lon=round(lon, 5), name=f"n{k}", tx=round(rng.gauss(0, 2), 2),
                                      rx=round(rng.gauss(0, 3), 2), region=k % 7 != 0)
        keys = sorted(nodes)
        for u in keys:
            for v in keys:
                if u < v:
                    d = math.hypot(*(a - b for a, b in zip(projection.xy(nodes[u]["lat"], nodes[u]["lon"]),
                                                           projection.xy(nodes[v]["lat"], nodes[v]["lon"]))))
                    if d < 3.2 and rng.random() < 0.6:
                        adj.setdefault(u, set()).add(v)
                        adj.setdefault(v, set()).add(u)
        lat, lon = projection.ll(1.0, 1.0)
        nodes["n99"] = dict(lat=round(lat, 5), lon=round(lon, 5), name="mute", tx=3.0, rx=3.0, region=True)   # heard by nobody
        region = {k for k in nodes if nodes[k]["region"]}
        model = {'ok': True, 'mu': -38.5, 'beta': -28.3, 'xbar': 1.456, 'c': -12.8, 'tau': 8.07, 'sigma_tx': 4.0,
                 'omega': 2, 'block_a0': -1.2, 'block_a1': 1.0, 'block_relay': -2.5, 'nu': 4}
        crowd = FakePopulation(lambda i, j: 400 + 300 * ((i * 7 + j * 3) % 5))
        grid = json.loads((Path(__file__).resolve().parent.parent / "meshinsight" / "brussels-eudem.json").read_text())
        terrain = Terrain({**grid, "elevation_m": [round(z) for z in grid["elevation_m"]]})   # as published
        res = P.plan(model, nodes, adj, region, center, 10, {'grid_km': 1.5, 'margin_km': 1.5, 'picks': 1, 'top': 4},
                     terrain=terrain, population=crowd, evidence=[("n03", "n11")])
        sites = res['sites']['balanced'] + res['sites']['coverage'] + res['sites']['resilience']
        self.assertTrue(sites)
        self.assertIn("n99", res["unobserved"])
        harness = HARNESS + """
  const input = JSON.parse(require("fs").readFileSync(process.argv[2], "utf8"));
  const C = planContext(input.planner, input.edges);
  console.log(JSON.stringify(input.sites.map(([lat, lon]) => planSite(C, lat, lon, input.off))));
"""
        edges = sorted({tuple(sorted((u, v))) for u, vs in adj.items() for v in vs})
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "h.mjs").write_text(harness, encoding="utf-8")
            (Path(d) / "in.json").write_text(json.dumps({"planner": json.loads(json.dumps(res)), "edges": edges,
                                                         "sites": [[s['lat'], s['lon']] for s in sites], "off": 0.0}))
            out = subprocess.run(["node", str(Path(d) / "h.mjs"), str(Path(d) / "in.json")], capture_output=True, text=True, check=True)
        for js, py in zip(json.loads(out.stdout), sites):
            self.assertAlmostEqual(js["p_connected"], py["p_connected"], delta=2e-3)
            # published positions are rounded to about a metre, which moves a street-level knife-edge
            # loss near its onset by a few tenths of a dB: a few percent of a site's coverage, more for
            # a street-level handheld (-20 dB), whose links sit on the steep part of the curve
            self.assertAlmostEqual(js["coverage_people"], py["coverage_people"], delta=max(3, 0.03 * py["coverage_people"]))
            self.assertAlmostEqual(js["coverage_km2"], py["coverage_km2"], delta=max(0.06, 0.03 * py["coverage_km2"]))
            for key in ("resilience", "exposed_fixed", "joined_main", "second_neighbour"):
                self.assertAlmostEqual(js[key], py[key], delta=0.06, msg=key)
            self.assertEqual(js["offset_p50_db"], py["offset_p50_db"])
            self.assertEqual(js["offset_p90_db"], py["offset_p90_db"])
            self.assertEqual(js["n_links"], py["n_links"])
            self.assertEqual([l[0] for l in js["links"][:3]], [l[0] for l in py["links"][:3]])
