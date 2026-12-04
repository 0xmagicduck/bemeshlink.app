import json
import unittest

from meshinsight import planner as P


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
        self.assertTrue(exposed)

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
        coverage = [res['coverage']['expected_km2']] + [s['after']['expected_coverage_km2'] for s in res['greedy']]
        self.assertEqual(coverage, sorted(coverage))
        self.assertTrue(all(s['n_links'] and 0 <= s['p_connected'] <= 1 for s in res['greedy']))
        json.dumps(res, allow_nan=False)

    def test_unavailable_model_and_invalid_grid(self):
        self.assertFalse(P.plan({'ok': False}, {}, {}, set(), self.center, 4)['ok'])
        with self.assertRaises(ValueError):
            P.plan(self.model.copy(), {}, {}, set(), self.center, 4, {'grid_km': 0})
