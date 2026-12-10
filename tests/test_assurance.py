"""Prospective validation cannot score training data; PDR needs denominators."""
import json
import unittest
from meshinsight.assurance import delivery, metrics, path_reliability, temporal
from meshinsight.coverage import encode_grid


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
