import math
import random
import unittest
from unittest.mock import patch

from meshinsight import radio as R


class TestReceiverCalibration(unittest.TestCase):
    def test_rssi_semantics_and_saturated_samples(self):
        readings = [snr for _ in range(10) for snr in range(-13, 1)]
        thermal = R.thermal_floor_dbm(62.5)
        for mode in ('signal', 'total'):
            samples = [(i * 160, snr, -108 + (snr if mode == 'signal' else 10 * math.log10(1 + 10 ** (snr / 10))))
                       for i, snr in enumerate(readings)]
            samples += [(0, 0, 127), (1, 0, 0)]
            result = R.calibrate_receiver(samples, thermal, reported_noise=0)
            self.assertEqual(result['semantics'], mode)
            self.assertEqual(result['n_rssi'], len(readings))
            self.assertAlmostEqual(result['noise_dbm'], -108)
            total = -108 + 10 * math.log10(1 + 10 ** 2)
            corrected, censored = R.true_snr(12, -88 if mode == 'signal' else total, result)
            self.assertAlmostEqual(corrected, 20)
            self.assertFalse(censored)
            self.assertEqual(R.true_snr(12, 0, result), (12, True))
        self.assertAlmostEqual(thermal, -120.04, places=1)

    def test_decode_edge_requires_samples_and_is_bounded(self):
        self.assertEqual(R.decode_threshold([-12.8] * 499, -10), -10)
        self.assertEqual(R.decode_threshold([-12.8] * 500, -10), -12.8)
        self.assertEqual(R.decode_threshold([-22] * 500, -10), -14)


class TestLinkModel(unittest.TestCase):
    def test_compiled_posteriors_match_scalar_fit(self):
        try:
            from meshinsight import radiofast
        except ImportError:
            self.skipTest("Numba unavailable")
        rng = random.Random(37)
        pairs = []
        for i in range(300):
            distance = rng.uniform(1, 25)
            mean = 23 - 28 * math.log10(distance)
            heard = i % 4 != 0
            exact = [rng.gauss(mean, 2) for _ in range(5 + i % 34)] if heard else []
            censored = [12.0] * (i % 3) if heard else []
            counted = i % 3 != 0 or not heard
            successes = (len(exact) + len(censored)) if counted else None
            pairs.append({"tx": f"tx{i // 15}", "rx": f"rx{i % 15}", "d": distance,
                          "y": exact, "rc": censored, "succ": successes,
                          "att": successes + (i % 40) + 1 if counted else None})
        with patch.object(radiofast, "Posteriors", return_value=None):
            reference = R.fit(pairs, -11, max_evals=32, boot=4)
        compiled = R.fit(pairs, -11, max_evals=32, boot=4, workers=2)
        self.assertEqual(compiled["iterations"], reference["iterations"])
        for key in ("mu", "beta", "tau", "block_a0", "block_a1", "blocked_expected"):
            self.assertAlmostEqual(compiled[key], reference[key], delta=1e-8)
        for key, values in reference["eta"].items():
            for expected, actual in zip(values, compiled["eta"][key]):
                self.assertAlmostEqual(actual, expected, delta=1e-8)

    def test_recovers_simulated_exponent_with_truncation_and_silent_pairs(self):
        rng = random.Random(37)
        links = R.RadioLinks()
        for j in range(12):
            links.censor_rx.add(f'r{j}')
        for i in range(14):
            for j in range(12):
                tx, rx = f't{i}', f'r{j}'
                d = 10 ** rng.uniform(0, 1.65)
                eta = 18 - 30 * math.log10(d) + rng.gauss(0, 2)
                blocked = rng.random() < 0.18
                successes = 0
                for _ in range(45):
                    value = rng.gauss(eta, 2.5)
                    if not blocked and value >= -11:
                        successes += 1
                        links.add(tx, rx, min(15, value), value >= 15, 'obs', d)
                links.attempt(tx, rx, True, d, count=successes)
                links.attempt(tx, rx, False, d, count=45 - successes)
        pairs = links.links()
        model = R.fit(pairs, -11, boot=8)
        self.assertTrue(model['ok'])
        self.assertAlmostEqual(model['path_loss_exponent'], 3, delta=0.45)
        self.assertEqual(model['attempts'], 14 * 12 * 45)
        self.assertGreater(model['n_never_decoded'], 20)
        self.assertGreater(model['n_right_censored'], 0)
        self.assertLess(R.p_link(model, 20), R.p_link(model, 3))
        self.assertGreater(R.range_km(model, 6), R.range_km(model))
        checks = R.calibration(model, pairs)
        self.assertTrue(checks)
        self.assertTrue(all(0 <= c['calibrated'] <= 1 for c in checks))

    def test_uncounted_receivers_never_contribute_misses(self):
        links = R.RadioLinks()
        links.add('t', 'r', 3, False, 'obs', 2)
        links.attempt('t', 'r', False, 2, count=30)
        links.attempt('t', 't', False, 2, count=30)
        pair, = links.links()
        self.assertIsNone(pair['att'])
        self.assertFalse(R.fit([pair], -10)['ok'])

    def test_calibration_curve_is_monotone(self):
        curve = R._isotonic([(0.1, 1, 10), (0.4, 8, 10), (0.8, 6, 10)])
        values = [R._interpolate(curve, x / 100) for x in range(101)]
        self.assertEqual(values, sorted(values))
        self.assertEqual((values[0], values[-1]), (0, 1))
