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

    def test_tree_attempts_reads_decodes_and_misses_off_a_flood(self):
        # origin O -> A -> B -> C, and A -> D: observers heard A, C and D
        tree = {('a',): 'A', ('a', 'b'): 'B', ('a', 'b', 'c'): 'C', ('a', 'd'): 'D'}
        seen = {(): 3, ('a',): 3, ('a', 'b'): 1, ('a', 'b', 'c'): 1, ('a', 'd'): 1}
        decoded, missed = R.tree_attempts(tree, seen, 'O')
        # B -> C is known only because C relayed it: no attempt; neither is O -> A
        self.assertEqual(decoded, {('A', 'B'), ('A', 'D')})
        self.assertEqual(missed, {('O', 'B'), ('O', 'D'), ('O', 'C'), ('A', 'C')})
        # an unknown hop breaks nothing: its neighbours keep the attempts that do not involve it
        tree[('a', 'b')] = None
        decoded, missed = R.tree_attempts(tree, seen, None)
        self.assertEqual((decoded, missed), ({('A', 'D')}, {('A', 'C')}))

    def test_relay_attempts_fill_links_no_observer_counts(self):
        links = R.RadioLinks()
        links.censor_rx = {'obs'}
        n = R.RELAY_MIN_ATT
        for k in range(n):
            links.relay('a', 'b', k < 4, 3.0)
            links.relay('a', 'far', False, 3.0)
            links.relay('a', 'beyond', False, 90.0)                # silent and past the pair range
            links.relay('a', 'lift', k < 1, 90.0)                  # decoded once: kept at any range
        for ok in (True, False, False):
            links.relay('a', 'lucky', ok, 3.0)                     # below the floor, decoded or not
        links.relay('a', 'obs', True, 3.0)
        links.attempt('a', 'obs', False, 3.0, count=5)             # the observer's own count wins
        got = {L['rx']: L for L in links.links()}
        self.assertEqual(set(got), {'b', 'far', 'lift', 'obs'})
        self.assertEqual((got['b']['att'], got['b']['succ'], got['b']['kinds']), (n, 4, ['relay']))
        self.assertEqual((got['far']['att'], got['far']['succ']), (n, 0))
        self.assertEqual((got['obs']['att'], got['obs']['succ'], got['obs']['kinds']), (5, 0, ['attempts']))

    def test_relay_links_get_their_own_blockage_level(self):
        # same distances, same silence towards observers; between repeaters most pairs decode
        rng = random.Random(3)
        links = R.RadioLinks()
        links.censor_rx = {f'o{j}' for j in range(6)}
        for i in range(40):
            tx = f't{i}'
            for j in range(6):
                d = rng.uniform(1.0, 20.0)
                if rng.random() < 0.2:
                    for _ in range(20):
                        links.add(tx, f'o{j}', rng.gauss(5.0, 2.0), False, 'obs', d)
                        links.attempt(tx, f'o{j}', True, d)
                else:
                    links.attempt(tx, f'o{j}', False, d, count=40)
                ok = 20 if rng.random() < 0.8 else 0
                for k in range(20):
                    links.relay(tx, f'r{j}', k < ok, d)
        m = R.fit(links.links(), -10, boot=0)
        self.assertTrue(m['ok'])
        self.assertLess(m['block_relay'], -1.0)
        self.assertGreater(R.p_open(m, 5.0, relay=True), R.p_open(m, 5.0) + 0.3)
        self.assertGreater(R.p_link(m, 5.0, relay=True), R.p_link(m, 5.0) + 0.3)
        self.assertGreater(R.range_km(m, relay=True), R.range_km(m))
        # the calibration scores each pair at its own level: relay pairs decode 80 % here
        relay = [L for L in links.links() if "relay" in L["kinds"]]
        rows = R.calibration(m, relay)
        n = sum(r["attempts"] for r in rows)
        predicted, observed = (sum(r[k] * r["attempts"] for r in rows) / n for k in ("predicted", "observed"))
        self.assertAlmostEqual(predicted, observed, delta=0.12)
        self.assertAlmostEqual(R.p_open({**m, "block_relay": None}, 5.0, relay=True), R.p_open(m, 5.0))   # older models

    def test_a_small_receiver_has_no_availability_threshold(self):
        # num / den or the typical value, switched at 20 expected decodes: a receiver next to the
        # switch crossed it on alternate steps and the national fit never converged
        def availability(extra):
            rng = random.Random(3)
            links = []
            for i in range(12):
                for j in range(6):
                    d = 10 ** rng.uniform(0, 0.8)
                    y = [v for _ in range(40) if (v := rng.gauss(18 - 30 * math.log10(d), 2.5)) >= -11 and rng.random() < 0.6]
                    links.append({"tx": f"t{i}", "rx": f"r{j}", "d": d, "y": y, "rc": [], "att": 40, "succ": len(y), "kinds": ["obs"]})
            links.append({"tx": "t0", "rx": "small", "d": 1.0, "y": [18.0] * extra, "rc": [], "att": extra, "succ": extra, "kinds": ["obs"]})
            model = R.fit(links, -11, boot=0)
            self.assertTrue(model["converged"])
            return model["rho"]["small"]
        below, above = availability(19), availability(21)
        self.assertGreater(above, below)
        self.assertLess(above - below, 0.02)

    def test_usual_share_counts_each_link_once(self):
        links = [{"tx": f"t{k}", "rx": "r", "d": d, "kinds": ["relay"], "att": 10, "succ": good}
                 for d, good in ((2.0, 9), (12.0, 6), (80.0, 0)) for k in range(200)]
        links = [{**L, "tx": f"{L['tx']}-{L['d']}"} for L in links]
        model = {"ok": True, "mu": -10.0, "beta": -28.0, "xbar": 1.0, "c": -10.0, "tau": 6.0, "omega": 3.0, "block_a0": None,
                 "tx": {}, "rx": {}, "rho": {}, "eta": {(L["tx"], L["rx"]): (0.0, 1.0, 0.0) for L in links}}
        busy = {**links[200], "tx": "busy", "att": 100_000, "succ": 0}      # one busy dead link does not speak for the others
        model["eta"]["busy", "r"] = (0.0, 1.0, 0.0)
        usual = R.usual_share(model, [*links, busy, {"tx": "a", "rx": "r", "d": 12.0, "att": None, "succ": None}])
        self.assertLess(R.expected_share(model, links[200]), 0.5)
        self.assertAlmostEqual(usual(links[200]), 0.6, delta=0.02)
        self.assertLess(usual(links[400]), usual(links[200]))
        self.assertLess(usual(links[200]), usual(links[0]))

    def test_calibration_curve_is_monotone(self):
        curve = R._isotonic([(0.1, 1, 10), (0.4, 8, 10), (0.8, 6, 10)])
        values = [R._interpolate(curve, x / 100) for x in range(101)]
        self.assertEqual(values, sorted(values))
        self.assertEqual((values[0], values[-1]), (0, 1))
