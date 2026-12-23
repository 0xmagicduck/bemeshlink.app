"""Resolver v2: exact marginals, pair marginals and joint path against brute force, the learned
distance prior, hash-size-aware unknown nodes, role weights, the observer anchor, a link memory
fed once by the memory-free pass only, and a calibrated built-in validation."""
import itertools
import math
import os
import random
import tempfile
import unittest

from meshinsight.analysis import MEMORY_HALF_LIFE_S, Analyzer, persist
from meshinsight.resolve import DIST_EDGES, DIST_MIDS, P_SAME, LinkPrior, NodeInfo, Resolver, pava_decreasing
from tests.test_scenarios import T_END, cfg, make_store

CENTER = (50.85, 4.35)


def at(dx_km, dy_km):
    return CENTER[0] + dy_km / 111.2, CENTER[1] + dx_km / (111.2 * math.cos(math.radians(CENTER[0])))


def node(pk, dx=None, dy=None, adv=2):
    lat, lon = at(dx, dy) if dx is not None else (None, None)
    return NodeInfo(pk, pk[:6], adv, lat, lon)


def brute(R, parents, hexes, anchors, root_loc=None, exclude=None, origin=None, heard=None):
    """Joint distribution by enumeration, with the factors built as Resolver.solve builds them."""
    heard = heard or {}
    states, phi = [], []
    for i, h in enumerate(hexes):
        ex = exclude if exclude and exclude.startswith(h) else None
        st, em = R._states(h, ex)
        f = list(em)
        if len(st) > 1:
            for a in anchors.get(i, ()):
                f = [x * y for x, y in zip(f, R._anchor(h, st, a, ex))]
            if parents[i] < 0:
                if origin is not None:
                    f = [x * R._pp(origin, v) for x, v in zip(f, st)]
                elif root_loc:
                    f = [x * y for x, y in zip(f, R._anchor(h, st, root_loc, ex))]
        states.append(st)
        phi.append(f)

    def t(p, i, a, b):
        u, v = states[p][a], states[i][b]
        if v is not None and v in heard.get(p, ()) and u != v:
            return R.prior.at0()
        return R._pp(u, v)
    joint = {}
    for combo in itertools.product(*[range(len(s)) for s in states]):
        w = 1.0
        for i, k in enumerate(combo):
            w *= phi[i][k]
            if parents[i] >= 0:
                w *= t(parents[i], i, combo[parents[i]], k)
        joint[combo] = w
    z = sum(joint.values())
    return states, {k: v / z for k, v in joint.items()}


class TestExactInference(unittest.TestCase):
    def setUp(self):
        rng = random.Random(4)
        self.nodes = {}
        for prefix in ("a1", "b2", "c3", "d4"):
            for j in range(rng.randint(1, 3)):
                pk = prefix + f"{j:02d}" + "0" * 58
                located = rng.random() > 0.2
                self.nodes[pk] = node(pk, rng.uniform(-30, 30) if located else None, rng.uniform(-30, 30) if located else None,
                                      adv=rng.choice((2, 2, 2, 3)))
        self.R = Resolver(self.nodes, LinkPrior.learn([5, 9, 12, 14, 15, 12, 9, 6, 4, 2, 1, 0, 0, 0, 0, 0],
                                                      [8, 16, 30, 40, 60, 70, 80, 90, 100, 120, 130, 140, 150, 160, 170, 180],
                                                      [1] * 16), p_unk=0.05, role_w={3: 0.3},
                          memory={tuple(sorted(rng.sample(sorted(self.nodes), 2))): 30.0})
        self.rng = rng

    def random_tree(self):
        rng = self.rng
        n = rng.randint(2, 5)
        parents = [-1] + [rng.randint(-1, i - 1) for i in range(1, n)]
        hexes = [rng.choice(("a1", "b2", "c3", "d4", "e5")) for _ in range(n)]
        anchors = {i: [at(rng.uniform(-30, 30), rng.uniform(-30, 30))] for i in range(n) if rng.random() < 0.4}
        origin = rng.choice([None, *self.nodes])
        heard = {}
        if rng.random() < 0.4:
            heard = {rng.randrange(n): {rng.choice(sorted(self.nodes))}}
        return parents, hexes, anchors, origin, heard

    def test_marginals_pairs_and_map_match_enumeration(self):
        differ = 0
        for _ in range(200):
            parents, hexes, anchors, origin, heard = self.random_tree()
            r = self.R.solve(parents, hexes, anchors, exclude=origin, origin=origin, heard=heard)
            states, joint = brute(self.R, parents, hexes, anchors, exclude=origin, origin=origin, heard=heard)
            for i, st in enumerate(states):
                marg = [sum(w for k, w in joint.items() if k[i] == j) for j in range(len(st))]
                for pk, p in r.top[i]:
                    self.assertAlmostEqual(p, marg[st.index(pk)], places=9)
                if parents[i] >= 0:
                    p = parents[i]
                    pair = {}
                    for k, w in joint.items():
                        pair[(k[p], k[i])] = pair.get((k[p], k[i]), 0.0) + w
                    (a, b), best = max(pair.items(), key=lambda kv: kv[1])
                    self.assertAlmostEqual(r.pairs[i][2], best, places=9)
                    self.assertAlmostEqual(pair[(states[p].index(r.pairs[i][0]), st.index(r.pairs[i][1]))], best, places=9)
            best_joint = max(joint.values())
            got = tuple(st.index(pk) for st, pk in zip(states, r.map))
            self.assertAlmostEqual(joint[got], best_joint, places=12)
            if tuple(r.map) != tuple(h[0] for h in r.hops):
                differ += 1
                argmax = tuple(st.index(h[0]) for st, h in zip(states, r.hops))
                self.assertGreaterEqual(joint[got], joint[argmax])
        self.assertGreater(differ, 0, "no tree where the joint path differs from the per-hop argmax")

    def test_version_1_interface(self):
        parents, hexes, anchors = [-1, 0, 1], ["a1", "b2", "c3"], {2: [at(5, 5)]}
        self.assertEqual(self.R.resolve_tree(parents, hexes, anchors), self.R.solve(parents, hexes, anchors).hops)


class TestPrior(unittest.TestCase):
    def test_learned_prior_recovers_a_planted_curve(self):
        rng = random.Random(9)
        pts = [(rng.uniform(0, 120), rng.uniform(0, 120)) for _ in range(500)]
        truth = lambda d: 0.8 * math.exp(-d / 6.0)
        bins = len(DIST_EDGES) - 1
        linked, pairs = [0] * bins, [0] * bins
        for i in range(len(pts)):
            for j in range(i + 1, len(pts)):
                d = math.dist(pts[i], pts[j])
                b = min(bins - 1, next(k for k in range(bins) if d < DIST_EDGES[k + 1]) if d < DIST_EDGES[-1] else bins - 1)
                pairs[b] += 1
                linked[b] += rng.random() < truth(d)
        prior = LinkPrior.learn(linked, pairs, pairs)
        self.assertTrue(all(a >= b for a, b in zip(prior.values, prior.values[1:])))
        for b, mid in enumerate(DIST_MIDS):
            if 2 <= mid <= 30:
                self.assertAlmostEqual(prior.values[b], truth(mid), delta=max(0.06, 0.35 * truth(mid)), msg=(mid, prior.values[b]))
        kbar = sum(v * a for v, a in zip(prior.values, pairs)) / sum(pairs)
        self.assertAlmostEqual(prior.kbar, kbar)
        self.assertLess(prior.kbar, prior(5.0))           # a node without position is no longer a free pass
        back = LinkPrior.from_json(prior.to_json())
        self.assertAlmostEqual(back(7.3), prior(7.3), places=5)

    def test_pava(self):
        self.assertEqual(pava_decreasing([3, 1, 2, 0], [1, 1, 1, 1]), [3, 1.5, 1.5, 0])

    def test_blend_keeps_most_of_the_previous_run(self):
        a = LinkPrior([1.0] * len(DIST_MIDS), 0.1, "learned")
        b = LinkPrior([0.0] * len(DIST_MIDS), 0.0, "learned")
        self.assertAlmostEqual(b.blend(a).values[3], 0.8)
        self.assertIs(b.blend(LinkPrior.legacy()), b)


class TestStates(unittest.TestCase):
    def test_unknown_nodes_depend_on_the_hash_size(self):
        # a directory the size of Belgium's (1500 relays), one of them on "ab"
        others = (f"{i % 256:02x}{i // 256:02x}" + "1" * 60 for i in range(1600))
        nodes = {"ab" + "0" * 62: node("ab" + "0" * 62, 1, 1), **{pk: node(pk, 5, 5) for pk in others if not pk.startswith("ab")}}
        R = Resolver(nodes, p_unk=0.03)
        one = dict(zip(*R._states("ab", None)))[None]
        two = dict(zip(*R._states("ab00", None)))[None]
        self.assertGreater(one, 0.05)                       # a lone 1-byte candidate may well be someone else
        self.assertLess(two, 1e-3)                          # a lone 2-byte candidate hardly ever is

    def test_rooms_relay_less(self):
        rep, room = "aa" + "1" * 62, "aa" + "2" * 62
        nodes = {rep: node(rep, 3, 0), room: node(room, -3, 0, adv=3)}
        r = Resolver(nodes, role_w={3: 0.3}).resolve(["aa"], start=at(0, 0))
        self.assertEqual(r[0][0], rep)
        self.assertGreater(r[0][1], 0.7)

    def test_observer_that_heard_the_parent_is_the_next_hop(self):
        a, o, x = "aa" + "0" * 62, "bb" + "1" * 62, "bb" + "2" * 62
        nodes = {a: node(a, 0, 0), o: node(o, 6, 0), x: node(x, 0, 6)}
        R = Resolver(nodes)
        plain = R.solve([-1, 0], ["aa", "bb"])
        sure = R.solve([-1, 0], ["aa", "bb"], heard={0: {o}})
        self.assertAlmostEqual(dict(plain.top[1])[o], dict(plain.top[1])[x], places=6)
        self.assertEqual(sure.hops[1][0], o)
        self.assertGreater(sure.hops[1][1], 0.6)

    def test_a_link_read_off_unique_hashes_weighs_more_than_an_inferred_one(self):
        a, near, far = "aa" + "0" * 62, "bb" + "1" * 62, "bb" + "2" * 62
        nodes = {a: node(a, 0, 0), near: node(near, 6, 0), far: node(far, 0, 6)}
        ka, kb = (a, near), (a, far)
        r = Resolver(nodes, memory={ka: 20.0, kb: 20.0}, sure={kb: 20.0}).solve([-1, 0], ["aa", "bb"])
        p = dict(r.top[1])
        self.assertAlmostEqual(p[far] / p[near], 21.0 ** 0.4, places=3)
        plain = dict(Resolver(nodes, memory={ka: 20.0, kb: 20.0}).solve([-1, 0], ["aa", "bb"]).top[1])
        self.assertAlmostEqual(plain[near], plain[far], places=6)      # no proof on either side: nothing changes

    def test_receiver_never_heard_itself(self):
        o = "bb" + "1" * 62
        R = Resolver({o: node(o, 1, 1)})
        self.assertEqual(R._anchor("bb", [o, None], (*at(1, 1), o), None)[0], P_SAME)


class TestMemory(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.store = make_store(self.path)

    def tearDown(self):
        self.store.close()
        for p in (self.path, self.path + "-wal", self.path + "-shm"):
            if os.path.exists(p):
                os.remove(p)

    def test_memory_is_fed_once_by_the_memory_free_pass(self):
        an = Analyzer(self.store, cfg(), now=T_END)
        rep = an.run()
        first = an.persist_out_links["counts"]
        self.assertTrue(first and an.memory_stats["cold_start"])
        persist(self.store, an, rep)
        w1 = sum(w for w, _u in self.store.decayed_links(T_END, MEMORY_HALF_LIFE_S).values())
        # same packets again: nothing new to count, the memory only decays
        an2 = Analyzer(self.store, cfg(), now=T_END + 3600)
        rep2 = an2.run()
        self.assertEqual(an2.persist_out_links["counts"], {})
        self.assertFalse(an2.memory_stats["cold_start"])
        persist(self.store, an2, rep2)
        w2 = sum(w for w, _u in self.store.decayed_links(T_END + 3600, MEMORY_HALF_LIFE_S).values())
        self.assertAlmostEqual(w2, w1 * 0.5 ** (3600 / MEMORY_HALF_LIFE_S), delta=1e-6 * w1)
        # a link that got nothing keeps the time it was last seen
        self.assertEqual(set(self.store.link_last_seen().values()), {T_END})
        # the memory never shapes what pass A counts: a planted link and a reset cursor change nothing
        self.store.add_link_evidence({tuple(sorted(first)[0]): (500.0, 0.0)}, T_END, MEMORY_HALF_LIFE_S)
        self.store.set_cursor("analysis:memory", "0.0")
        an3 = Analyzer(self.store, cfg(), now=T_END)
        an3.run()
        self.assertEqual(an3.persist_out_links["counts"], first)
        self.assertIn("resolver", rep["models"])
        self.assertIn("validation", rep["quality"])


class TestValidation(unittest.TestCase):
    def test_truncated_hops_are_resolved_and_calibrated(self):
        """A line of repeaters with 2-byte keys; decoys share their first byte far away."""
        rng = random.Random(2)
        nodes, line = {}, []
        for i in range(12):
            pk = f"{0x10 + i:02x}{i:02x}" + "0" * 60
            nodes[pk] = node(pk, i * 4.0, rng.uniform(-1, 1))
            line.append(pk)
            for j in range(3):
                decoy = f"{0x10 + i:02x}{0x80 + j:02x}" + "1" * 60
                nodes[decoy] = node(decoy, rng.uniform(-90, 90), rng.uniform(40, 90))
        an = Analyzer.__new__(Analyzer)
        an.nodes, an.now, an.packets = nodes, 1000.0, {}
        an.resolver_base = Resolver(nodes)
        jobs = {}
        for k in range(120):
            start = rng.randrange(0, 8)
            chain = line[start:start + rng.randint(3, 5)]
            h = f"{k:04x}"
            an.packets[h] = {"first_seen": 900.0}
            end = nodes[chain[-1]].loc
            jobs[h] = ("chain", list(range(-1, len(chain) - 1)), [pk[:4] for pk in chain], {len(chain) - 1: [(end[0] + 0.01, end[1])]},
                       None, None, None, {})
        prior = LinkPrior.learn([0, 0, 0, 2, 9, 3, 2, 1, 0, 0, 0, 0, 0, 0, 0, 0], [1, 2, 3, 6, 12, 20, 30, 40, 60, 80, 100, 120, 150, 160, 170, 180], [1] * 16)
        v = an._validate(jobs, prior, 0.02, {}, {}, {})
        self.assertTrue(v["ok"])
        self.assertEqual(v["ambiguous_share"], 1.0)
        self.assertGreater(v["accuracy_map"], 0.9)
        self.assertLess(abs(v["mean_confidence"] - v["accuracy_marginal"]), 0.1)
        self.assertLess(v["ece"], 0.1)
        self.assertEqual(sum(b["n"] for b in v["reliability"]), v["hops"])


if __name__ == "__main__":
    unittest.main()
