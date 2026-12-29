"""Report schema v2 and the single radio model behind every node effect: shape and size of the
report, EM convergence, warm starts and the leave-one-receiver-out refit."""
import json
import math
import os
import random
import tempfile
import unittest
from decimal import Decimal
from unittest.mock import Mock, patch

from meshinsight import radio as R
from meshinsight.analysis import Analyzer, persist
from meshinsight.api import node_detail
from meshinsight.store import Store
from tests.test_scenarios import PK, T_END, cfg, make_store


class TestSources(unittest.TestCase):
    def test_postgres_totals_publish_as_json_integers(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        database = store.conn

        def execute(query, *args):
            if "FROM ingest_stats GROUP BY" in query:
                return Mock(fetchall=lambda: [("corescope", Decimal(123), Decimal(405), Decimal(1), Decimal(2))])
            return database.execute(query, *args)

        with patch.object(store, "conn", Mock(wraps=database, execute=execute)):
            report = Analyzer(store, cfg(), now=T_END).run()
        self.assertEqual(len(json.loads(json.dumps(report))["meta"]["sources"]), 1)
        self.assertEqual(report["meta"]["sources"][0]["packets"], 123)
        self.assertIsInstance(report["meta"]["sources"][0]["packets"], int)


def simulated_links(seed=37, n_tx=14, n_rx=12, attempts=45):
    rng = random.Random(seed)
    links = R.RadioLinks()
    for j in range(n_rx):
        links.censor_rx.add(f'r{j}')
    truth = {f't{i}': rng.gauss(0, 3) for i in range(n_tx)}
    for i in range(n_tx):
        for j in range(n_rx):
            tx, rx = f't{i}', f'r{j}'
            d = 10 ** rng.uniform(0, 1.65)
            eta = 18 + truth[tx] - 30 * math.log10(d) + rng.gauss(0, 2)
            blocked = rng.random() < 0.18
            successes = 0
            for _ in range(attempts):
                value = rng.gauss(eta, 2.5)
                if not blocked and value >= -11:
                    successes += 1
                    links.add(tx, rx, min(15, value), value >= 15, 'obs', d)
            links.attempt(tx, rx, True, d, count=successes)
            links.attempt(tx, rx, False, d, count=attempts - successes)
    return links.links(), truth


class TestRadioFit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pairs, cls.truth = simulated_links()
        cls.cold = R.fit([dict(L) for L in cls.pairs], -11, boot=4, keep_state=True)

    def test_converges_and_recovers_transmit_effects(self):
        m = self.cold
        self.assertTrue(m['ok'])
        self.assertTrue(m['converged'])
        self.assertFalse(m['warm_start'])
        self.assertLess(m['last_change'], 1.0)
        self.assertLess(m['iterations'], 400)
        # effects are identified up to the shared intercept: compare centred values
        est = {k: m['tx'][k] for k in self.truth}
        mt, me = sum(self.truth.values()) / len(est), sum(est.values()) / len(est)
        err = [abs((est[k] - me) - (self.truth[k] - mt)) for k in est]
        self.assertLess(sum(err) / len(err), 1.5)

    def test_warm_start_is_faster_and_consistent(self):
        state = R.export_state(self.cold)
        json.dumps(state, allow_nan=False)                 # stored in model_state as JSON
        warm = R.fit([dict(L) for L in self.pairs], -11, boot=4, init=state)
        self.assertTrue(warm['warm_start'])
        self.assertTrue(warm['converged'])
        self.assertLess(warm['iterations'], self.cold['iterations'])
        self.assertAlmostEqual(warm['path_loss_exponent'], self.cold['path_loss_exponent'], delta=0.05)
        for k in self.truth:
            self.assertAlmostEqual(warm['tx'][k], self.cold['tx'][k], delta=0.3)

    def test_unusable_state_falls_back_to_cold_start(self):
        for bad in ({'mu': float('nan'), 'beta': -20, 'tau': 5}, {'mu': 1}, {'mu': 0, 'beta': -20, 'tau': 99}, 'x'):
            m = R.fit([dict(L) for L in self.pairs], -11, boot=2, init=bad, max_evals=12)
            self.assertTrue(m['ok'])
            self.assertFalse(m['warm_start'])

    def test_state_is_never_serialised(self):
        self.assertIn('_state', self.cold)
        self.assertNotIn('_state', R.fit([dict(L) for L in self.pairs], -11, boot=2, max_evals=12))

    def test_refit_without_receiver(self):
        same = R.refit_without_rx(self.cold, 'nobody')
        for k in self.truth:
            self.assertAlmostEqual(same['tx'][k], self.cold['tx'][k], delta=0.05)
        loo = R.refit_without_rx(self.cold, 'r0')
        self.assertNotIn('r0', loo['rx'])
        moved = max(abs(loo['tx'][k] - self.cold['tx'][k]) for k in self.truth)
        self.assertGreater(moved, 0.0)
        self.assertLess(moved, 3.0)
        self.assertIsNone(R.refit_without_rx({'ok': True}, 'r0'))

    def test_transmitter_heard_by_one_receiver_drops_out(self):
        pairs = [dict(L) for L in self.pairs]
        for j in range(12):
            pairs.append({**pairs[0], 'tx': 'lonely', 'rx': f'r{j}', 'y': [-3.0, -2.0] if j == 0 else [],
                          'rc': [], 'succ': 2 if j == 0 else 0, 'att': 45, 'd': 3.0})
        m = R.fit(pairs, -11, boot=2, keep_state=True)
        self.assertEqual(m['tx_measured']['lonely'], 1)
        loo = R.refit_without_rx(m, 'r0')
        self.assertNotIn('lonely', loo['tx'])
        self.assertNotIn('lonely', loo['tx_measured'])

    def test_predict_link_prefers_the_link_posterior(self):
        (tx, rx), (eta, _sd, _blocked) = next(iter(self.cold['eta'].items()))
        self.assertAlmostEqual(R.predict_link(self.cold, tx, rx, 5.0), eta)
        unseen = R.predict_link(self.cold, 't0', 'nobody', 5.0)
        self.assertAlmostEqual(unseen, R.mean_snr(self.cold, 5.0, self.cold['tx']['t0'], 0.0))
        self.assertAlmostEqual(R.predict_link(self.cold, 't0', 'nobody', 5.0, 4.0), unseen - 4.0)
        self.assertIsNone(R.predict_link(self.cold, 't0', 'nobody', None))
        self.assertIsNone(R.predict_link({'ok': False}, 't0', 'r0', 5.0))


    def test_snr_ceiling_follows_free_space(self):
        self.assertAlmostEqual(R.snr_ceiling(10, 62.5) - R.snr_ceiling(100, 62.5), 20.0, places=6)
        self.assertGreater(R.snr_ceiling(1, 62.5), 60)
        self.assertLess(R.snr_ceiling(60, 62.5), 40)

    def test_impossible_link_is_left_out(self):
        # a 1-byte hop resolved to a far node sharing the prefix of the observer's neighbour:
        # hundreds of de-saturated 66 dB readings "from" 60 km (free space allows about 37 dB)
        pairs = [dict(L) for L in self.pairs]
        bad = {"tx": "t0", "rx": "r0", "d": 60.0, "y": [66.0] * 600, "rc": [], "att": None, "succ": None, "kinds": ["obs"]}
        clean = R.fit([dict(L) for L in pairs], -11, boot=0, bw_khz=62.5)
        m = R.fit([dict(L) for L in pairs if (L["tx"], L["rx"]) != ("t0", "r0")] + [bad], -11, boot=0, bw_khz=62.5)
        self.assertEqual(clean["n_implausible"], 0)
        self.assertEqual(m["n_implausible"], 1)
        self.assertEqual((m["implausible"][0]["tx"], m["implausible"][0]["rx"]), ("t0", "r0"))
        self.assertTrue(m["converged"])
        self.assertAlmostEqual(m["path_loss_exponent"], clean["path_loss_exponent"], delta=0.15)
        unchecked = R.fit([dict(L) for L in pairs if (L["tx"], L["rx"]) != ("t0", "r0")] + [bad], -11, boot=0)
        self.assertNotIn(("t0", "r0"), {(r["tx"], r["rx"]) for r in unchecked["implausible"]})
        # the same link with pinned readings only (right-censored lower bounds) is no more plausible
        pinned = {**bad, "y": [], "rc": [66.0] * 600}
        m = R.fit([dict(L) for L in pairs if (L["tx"], L["rx"]) != ("t0", "r0")] + [pinned], -11, boot=0, bw_khz=62.5)
        self.assertEqual((m["n_implausible"], m["implausible"][0]["n"]), (1, 600))

    def test_single_link_node_with_contradicting_counts_converges(self):
        # a transmitter heard on one link only, 17 decodes logged but none of 4 counted attempts
        # succeeded: its effect used to oscillate from one EM cycle to the next and stall SQUAREM
        pairs = [dict(L) for L in self.pairs]
        pairs.append({"tx": "lonely", "rx": "r1", "d": 7.5, "y": [-10.5 + 0.1 * k for k in range(17)], "rc": [], "att": 4, "succ": 0, "kinds": ["obs"]})
        m = R.fit(pairs, -11, boot=0)
        self.assertTrue(m["converged"])
        self.assertLess(m["iterations"], 400)
        self.assertAlmostEqual(m["path_loss_exponent"], self.cold["path_loss_exponent"], delta=0.15)


class TestReportV2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fd, cls.path = tempfile.mkstemp(suffix='.db')
        os.close(fd)
        cls.store = make_store(cls.path)
        cls.an = Analyzer(cls.store, cfg(), now=T_END)
        cls.rep = cls.an.run()

    @classmethod
    def tearDownClass(cls):
        cls.store.close()
        for p in (cls.path, cls.path + '-wal', cls.path + '-shm'):
            if os.path.exists(p):
                os.remove(p)

    def test_measured_layer_does_not_export_wardrive_predictions(self):
        import copy
        from meshinsight.assurance import enrich
        r = copy.deepcopy(self.rep)
        r['wardrive']['cells'] = {'step_m': 300, 'rows': [[50.85, 4.35, 10, 1, .9, .8]]}
        enrich(self.an, r)
        cells = r['evidence_layers']['measured']['cells']
        self.assertEqual(cells['source'], 'measured')
        self.assertEqual(cells['rows'], [[50.85, 4.35, 10, 1]])
        self.assertNotIn('p_model', cells['columns'])

    def test_public_evidence_sources_and_observed_costs(self):
        r = self.rep
        self.assertEqual(r['coverage']['source'], 'predicted')
        self.assertEqual(r['evidence_layers']['measured']['source'], 'measured')
        self.assertEqual(r['evidence_layers']['measured']['cells']['columns'],
                         ['lat', 'lon', 'pings', 'answered'])
        self.assertIsNone(r['validation']['overall']['brier'])
        self.assertGreater(r['airtime_accounting']['total_s'], 0)
        self.assertLessEqual(r['airtime_accounting']['relay_s'], r['airtime_accounting']['total_s'])
        self.assertTrue(all(n['source'] in ('declared', 'predicted') for n in r['nodes']))
        self.assertTrue(all(l['median_db'] >= l['p10_db'] for l in r['link_margins']['links']))
        weakest = [l['p10_db'] for l in r['link_margins']['links']]
        self.assertEqual(weakest, sorted(weakest))      # the page shows the head of the list
        for path in r['delivery']['paths']:
            self.assertEqual(path['source'], 'predicted')
        json.dumps(r, allow_nan=False)

    def test_meta(self):
        meta = self.rep['meta']
        self.assertEqual(meta['schema_version'], 2)
        self.assertEqual(set(meta['timings']), {'load', 'localization', 'resolve', 'evidence', 'liveness', 'topology', 'positions', 'signal',
                                                'radio', 'link_history', 'learned', 'wardrive', 'planner', 'coverage', 'report_observers', 'report', 'history', 'health', 'prefixes', 'packets', 'assurance', 'forecast', 'area_reach', 'incidents'})
        self.assertIn('preset', meta['radio'])

    def test_counts_agree_with_the_published_nodes(self):
        gone = PK['D']
        with patch.object(Analyzer, 'gone_relays', lambda an, live: frozenset({gone})):
            store = make_store(':memory:')
            self.addCleanup(store.close)
            an = Analyzer(store, cfg(), now=T_END)
            rep = an.run()
        self.assertIn(gone, an.region_relays)
        counts = rep['meta']['counts']
        self.assertEqual(sum(counts['region_relays_identity'].values()), counts['region_relays'])
        self.assertEqual(sum(rep['meta']['localization']['statuses'].values()), len(an.locations.keys() & (an.region_relays - {gone})))
        liveness = next(p for p in rep['score']['pillars'] if p['key'] == 'liveness')
        self.assertEqual(liveness['inputs']['retired'], sum(n['region'] and n['status'] == 'retired' for n in rep['nodes']))
        if rep['planner'].get('ok'):
            self.assertEqual(rep['planner']['base']['exposed'], len(rep['planner']['exposed']))
            self.assertEqual(rep['planner']['base']['exposed'], len({x for cut in rep['resilience']['impact'].values() for x in cut}))

    def test_no_duplicated_or_retired_fields(self):
        gone = {'neighbors', 'ref_margin', 'clock', 'airtime_1h_s', 'airtime_24h_s', 'radio_tx', 'radio_tx_se'}
        for n in self.rep['nodes']:
            self.assertFalse(gone & set(n), n['name'])
            if not n['region']:
                self.assertIsNone(n['spark'])
            else:
                self.assertTrue(all(isinstance(x, int) for x in n['spark']))
        self.assertNotIn('transmitters', self.rep['radio'])
        self.assertLessEqual(len(self.rep['radio'].get('scatter') or []), Analyzer.SCATTER_MAX)
        for r in self.rep['radio'].get('receivers') or []:
            self.assertNotIn('hourly_noise', r)
        planner = self.rep['planner']
        self.assertNotIn('adj', planner)
        if planner.get('terrain'):
            self.assertTrue(all(isinstance(z, int) for z in planner['terrain']['elevation_m']))

    def test_edges_carry_directed_predictions_and_liveness(self):
        self.assertTrue(self.rep['edges'])
        for e in self.rep['edges']:
            self.assertTrue({'pred_ab', 'pred_ba', 'live', 'snr_ab', 'snr_ba'} <= set(e))
            self.assertNotIn('pred_min', e)
        status = {n['pk']: n['status'] for n in self.rep['nodes']}
        relays = set(PK.values())
        for e in self.rep['edges']:
            if {e['a'], e['b']} <= relays:                                  # healthy relays: every link usable
                self.assertTrue(e['live'], e)
            elif 'retired' in (status.get(e['a']), status.get(e['b'])):
                self.assertFalse(e['live'], e)

    def test_bemesh_check_covers_regional_repeaters(self):
        b = self.rep['bemesh']
        repeaters = {n['pk'] for n in self.rep['nodes'] if n['region'] and n['type'] == 'repeater'}
        self.assertTrue(repeaters)
        self.assertEqual(set(b['nodes']), repeaters)
        self.assertEqual(sum(b['summary'].values()), len(repeaters))
        for a in b['nodes'].values():
            self.assertEqual(a['checks']['location'][0], 'ok')

    def test_compact_nodes(self):
        for n in self.rep['nodes']:
            self.assertLess(len(json.dumps(n, separators=(',', ':'))), 1300, n['name'])
        json.dumps(self.rep, allow_nan=False, default=list)

    def test_node_effects_come_from_the_radio_model(self):
        radio = self.an.radio['model']
        for n in self.rep['nodes']:
            if radio.get('ok') and radio['tx_measured'].get(n['pk']):
                self.assertAlmostEqual(n['tx_index'], round(radio['tx'][n['pk']], 2))
                self.assertIsNotNone(n['radio_margin_db'])
            else:
                self.assertIsNone(n['tx_index'])

    def test_api_rebuilds_neighbours_and_clock(self):
        node = next(n for n in self.rep['nodes'] if n['pk'] == PK['C'])
        detail = node_detail(self.rep, node)
        others = {x['pk'] for x in detail['neighbors']}
        self.assertTrue({PK['B'], PK['D']} <= others)
        self.assertEqual(len(detail['neighbors']), node['degree'])
        self.assertIn('clock', detail)
        for x in detail['neighbors']:
            e = next(e for e in self.rep['edges'] if {e['a'], e['b']} == {PK['C'], x['pk']})
            self.assertEqual(x['pred_out'], e['pred_ab'] if e['a'] == PK['C'] else e['pred_ba'])

    def test_persist_saves_the_radio_state_for_a_warm_start(self):
        fd, path = tempfile.mkstemp(suffix='.db')
        os.close(fd)
        self.addCleanup(lambda: [os.path.exists(p) and os.remove(p) for p in (path, path + '-wal', path + '-shm')])
        st = make_store(path, seed=11)
        self.addCleanup(st.close)
        an = Analyzer(st, cfg(), now=T_END)
        rep = an.run()
        self.assertIsNone(st.get_state('radio_fit'))         # the analysis itself never writes
        persist(st, an, rep)
        self.assertEqual(st.get_state('radio_fit'), an.persist_out.get('radio_fit'))
        st.put_state('radio_fit', None)
        self.assertIsNone(st.get_state('radio_fit'))


if __name__ == '__main__':
    unittest.main()
