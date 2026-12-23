"""Prospective validation cannot score training data; PDR needs denominators."""
import json
import os
import statistics
import tempfile
import unittest
from meshinsight.analysis import Analyzer
from meshinsight.assurance import delivery, enrich, metrics, path_reliability, temporal
from meshinsight.coverage import encode_grid
from tests.test_scenarios import T_END, cfg, make_store


class TestAssurance(unittest.TestCase):
    def test_metrics_and_tied_auc(self):
        rows = [{'p': .5, 'y': y, 'w': 1} for y in (0, 1)]
        m = metrics(rows)
        self.assertEqual(m['auc'], .5)
        self.assertEqual(m['brier'], .25)
        self.assertEqual(m['ece'], 0)
        self.assertEqual(m['reliability'][0]['n'], 2)
        self.assertIsNone(metrics(rows[:1])['auc'])
        self.assertIsNone(metrics([])['brier'])

    def test_a_constant_forecast_has_no_skill(self):
        rows = [{'p': .7, 'y': int(k < 7), 'w': 1} for k in range(10)]
        m = metrics(rows)
        self.assertAlmostEqual(m['skill'], 0)
        self.assertAlmostEqual(m['brier_reference'], .21)
        self.assertGreater(metrics([{**r, 'p': .9 if r['y'] else .2} for r in rows])['skill'], 0)
        self.assertIsNone(metrics(rows[:3])['skill'])          # one outcome only: no reference
        self.assertIsNone(metrics([])['skill'])

    def test_delivery_keeps_what_delivered_and_what_should_have(self):
        model = {'ok': True, 'mu': 6., 'beta': -28., 'xbar': 0., 'c': -10., 'tau': 4., 'omega': 2., 'block_a0': None, 'nu': 4,
                 'tx': {}, 'rx': {}, 'rho': {}}
        L = lambda rx, d, k, **kw: {'tx': 'a', 'rx': rx, 'd': d, 'att': 10, 'succ': k, **kw}
        d = delivery([L('far', 100, 0), L('lucky', 100, 1), L('good', 1, 8), L('deaf', 1, 0, kinds={'relay'})], model)
        self.assertEqual([l['rx'] for l in d['links']], ['deaf', 'good', 'lucky'])      # most packets missing first
        self.assertEqual((d['never_decoded'], d['links'][0]['kind'], d['links'][1]['kind']), (1, 'relay', 'observer'))
        self.assertEqual(d['emitters'][0]['receivers'], 4)                              # emitters still count every pair
        self.assertEqual(d['emitters'][0]['receiver_opportunities'], 40)

    def test_link_margins_stand_on_the_fitted_threshold(self):
        with tempfile.TemporaryDirectory() as d:
            st = make_store(os.path.join(d, 'mesh.db'))
            try:
                an = Analyzer(st, cfg(), now=T_END)
                r = an.run()
                got = r['link_margins']
                self.assertEqual(got['threshold_db'], an.radio['model']['c'] if an.radio['model'].get('ok') else an.floor)
                an.radio['model'] = {**an.radio['model'], 'ok': True, 'c': an.floor - 3}
                enrich(an, r)
                self.assertEqual(r['link_margins']['threshold_db'], an.floor - 3)
                (tx, rx), samples = next(iter(an.links.samples.items()))
                link = next(l for l in r['link_margins']['links'] if (l['tx'], l['rx']) == (tx, rx))
                self.assertAlmostEqual(link['median_db'], statistics.median(samples) - an.floor + 3)
            finally:
                st.close()

    def test_delivery_never_turns_decoded_only_samples_into_pdr(self):
        d = delivery([{'tx': 'a', 'rx': 'b', 'att': None, 'succ': None},
                      {'tx': 'a', 'rx': 'c', 'att': 10, 'succ': 7}])
        self.assertEqual(len(d['links']), 1)
        self.assertEqual(d['links'][0]['pdr'], .7)
        self.assertLess(d['links'][0]['ci95'][0], .7)
        self.assertEqual(path_reliability([.9, .8]), .9 * .8)
        self.assertIsNone(path_reliability([.9, None]))

    def test_probe_already_seen_with_advanced_clock_never_validates_its_fit(self):
        now = 1760000000
        grid = {'size': 3, 'step_km': 1, **encode_grid(bytes([200] * 9), 3)}
        report = {'meta': {'region': {'lat': 50.85, 'lon': 4.35, 'radius_km': 2}},
                  'coverage': {'ok': True, 'grid': grid, 'main': ['a']},
                  'planner': {'nodes': {'a': [50.85, 4.35, 0, 0]}}}
        sample = {'type': 'TX', 'ts': now + 60, 'ok': 1, 'lat': 50.85,
                  'lon': 4.35, 'contributor': 'tester', 'radio_freq': None}
        _, state = temporal(report, [sample], None, now)
        result, _ = temporal(report, [sample], state, now + 120)
        self.assertEqual(result['overall']['n'], 0)

    def test_future_only_and_repeat_run_deduplication(self):
        now = 1760000000
        grid = {'size': 3, 'step_km': 1, **encode_grid(bytes([200] * 9), 3)}
        report = {'meta': {'region': {'lat': 50.85, 'lon': 4.35, 'radius_km': 2}},
                  'coverage': {'ok': True, 'grid': grid, 'main': ['a']},
                  'planner': {'nodes': {'a': [50.85, 4.35, 0, 0]}}}
        sample = {'type': 'TX', 'ts': now + 1, 'ok': 1, 'lat': 50.85,
                  'lon': 4.35, 'contributor': 'tester', 'radio_freq': None}
        first, state = temporal(report, [], None, now)
        self.assertFalse(first['ok'])
        # Changing the current grid cannot change the prior forecast being evaluated.
        report['coverage']['grid'] = {**grid, **encode_grid(bytes([0] * 9), 3)}
        result, state = temporal(report, [sample, {**sample, 'ts': now - 1}], state, now + 2)
        self.assertEqual(result['overall']['n'], 1)
        self.assertAlmostEqual(result['overall']['brier'], .04)
        self.assertEqual(result['by_device']['roof']['n'], 0)
        again, _ = temporal(report, [sample], state, now + 3)
        self.assertEqual(again['overall']['n'], 1)
        json.dumps(again, allow_nan=False)
        self.assertNotIn('contributor', json.dumps(again))

    def test_the_forecast_is_also_scored_at_the_probe_itself(self):
        from meshinsight.coverage import DEVICES, Reach
        now = 1760000000
        grid = {'size': 3, 'step_km': 1, **encode_grid(bytes([200] * 9), 3)}
        model = {'mu': 6., 'beta': -28., 'xbar': 0., 'c': -10., 'tau': 4., 'block_a0': None, 'block_a1': None, 'nu': 4}
        report = {'meta': {'region': {'lat': 50.85, 'lon': 4.35, 'radius_km': 2}},
                  'coverage': {'ok': True, 'grid': grid, 'main': ['a'], 'sigma_db': 4.,
                               'devices': {k: {'db': v[0], 'height_m': v[1], 'spread_db': v[2]} for k, v in DEVICES.items()}},
                  'planner': {'model': model, 'nodes': {'a': [50.85, 4.35, 0, 0]}}}
        _, state = temporal(report, [], None, now)
        state = json.loads(json.dumps(state))
        report['planner'] = {'model': {**model, 'mu': -40.}, 'nodes': {'a': [50.85, 4.35, 0, 0]}}     # today's model is not asked
        sample = {'type': 'TX', 'ts': now + 1, 'ok': 1, 'lat': 50.855, 'lon': 4.35, 'contributor': 'tester', 'radio_freq': None}
        out, state = temporal(report, [sample], state, now + 2)
        p = Reach(model, {'a': [50.85, 4.35, 0, 0]}, ['a'], (50.85, 4.35), sigma_db=4.).probability(50.855, 4.35)[0]
        self.assertAlmostEqual(out['point']['brier'], (1 - p) ** 2)
        self.assertAlmostEqual(out['point']['grid']['brier'], .04)
        del state['rows'][0]['p_point']                        # a row scored before 2.72 stays in the map's series
        out, _ = temporal(report, [], state, now + 3)
        self.assertEqual((out['overall']['n'], out['point']['n']), (1, 0))

    def test_late_upload_uses_the_forecast_before_emission(self):
        now = 1760000000
        grid = {'size': 3, 'step_km': 1, **encode_grid(bytes([200] * 9), 3)}
        report = {'meta': {'region': {'lat': 50.85, 'lon': 4.35, 'radius_km': 2}},
                  'coverage': {'ok': True, 'grid': grid, 'main': ['a']},
                  'planner': {'nodes': {'a': [50.85, 4.35, 0, 0]}}}
        _, state = temporal(report, [], None, now)
        legacy = {**state, 'version': 2, 'anchor': state['anchors'][0]}
        del legacy['anchors']
        report['coverage']['grid'] = {**grid, **encode_grid(bytes([0] * 9), 3)}
        next_day = now + 86400
        _, state = temporal(report, [], legacy, next_day)
        probe = {'type': 'TX', 'ts': now + 60, 'ok': 1, 'lat': 50.85, 'lon': 4.35,
                 'contributor': 'tester', 'radio_freq': None}
        result, state = temporal(report, [probe], state, next_day + 1)
        self.assertEqual(len(state['anchors']), 2)
        self.assertEqual(result['forecasts'], {'count': 1, 'first': now, 'last': now})
        self.assertAlmostEqual(result['overall']['brier'], .04)

    def test_empty_snapshot_reports_absent_coverage(self):
        report = {'meta': {'region': {'lat': 50.85, 'lon': 4.35, 'radius_km': 2}}}
        result, _ = temporal(report, [], None, 1760000000)
        self.assertEqual(result['reason'], 'no-frozen-grid')
