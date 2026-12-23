import json
import math
import random
import struct
import unittest
from pathlib import Path

from tests import nokey  # noqa: F401
from meshinsight import decoder, ed25519, graph, signal
from meshinsight.geo import lora_airtime_ms
from meshinsight.resolve import NodeInfo, Resolver

FIX = Path(__file__).parent / "fixtures" / "corescope_sample.json"


def build(route, ptype, payload: bytes, path=(), hash_size=1, transport=None):
    raw = bytes([route | (ptype << 2)])
    if route in (0, 3):
        raw += struct.pack("<HH", *(transport or (0, 0)))
    raw += bytes([((hash_size - 1) << 6) | len(path)])
    for h in path:
        raw += bytes.fromhex(h)
    return raw + payload


class TestDecoder(unittest.TestCase):
    def test_real_packets_hash_matches_corescope(self):
        for x in json.loads(FIX.read_text()):
            p = decoder.decode(x["raw_hex"])
            self.assertEqual(p.hash, x["hash"], x["decoded_json"][:60])
            self.assertEqual(p.payload_type, x["payload_type"])
            self.assertEqual(p.route_type, x["route_type"])
            self.assertNotIn("error", p.fields)

    def test_real_paths_match_observations(self):
        for x in json.loads(FIX.read_text()):
            p = decoder.decode(x["raw_hex"])
            if p.payload_type == decoder.PT_TRACE:
                continue
            paths = [[h.lower() for h in json.loads(o["path_json"] or "[]")] for o in x["observations"]]
            # raw_hex is one observer's copy; its decoded path is one of the observed paths
            # (fixtures keep at most 6 observations, so only check when the list is complete)
            if len(x["observations"]) < 6:
                self.assertIn(p.path, paths)

    def test_multibyte_path_and_transport(self):
        raw = build(0, 5, bytes([0x76, 0xAA, 0xBB]) + b"x" * 16, path=["c925", "ae6b", "ef15"], hash_size=2, transport=(0x2DF5, 0))
        p = decoder.decode(raw)
        self.assertEqual(p.hash_size, 2)
        self.assertEqual(p.path, ["c925", "ae6b", "ef15"])
        self.assertEqual(p.transport_codes, (0x2DF5, 0))
        self.assertEqual(p.fields["channel_hash"], "76")
        self.assertEqual(p.wire_length(), len(raw))
        self.assertEqual(p.wire_length(5), len(raw) + 4)

    def test_advert_fields(self):
        app = bytes([0x92]) + struct.pack("<ii", 50850300, 4351700) + "BE-BRU-Test☀".encode()
        payload = bytes(range(32)) + struct.pack("<I", 1796000000) + bytes(64) + app
        p = decoder.decode(build(1, 4, payload))
        f = p.fields
        self.assertEqual(f["adv_type"], 2)
        self.assertAlmostEqual(f["lat"], 50.8503)
        self.assertAlmostEqual(f["lon"], 4.3517)
        self.assertEqual(f["name"], "BE-BRU-Test☀")
        self.assertEqual(p.origin_pubkey, bytes(range(32)).hex())

    def test_trace_snr_and_hash_includes_path_len(self):
        payload = struct.pack("<II", 7, 0) + bytes([1]) + bytes.fromhex("aaaa bbbb cccc".replace(" ", ""))
        a = decoder.decode(bytes([0x02 | (9 << 2), 2, 0x28, 0xF4]) + payload)    # SNR +10, -3
        b = decoder.decode(bytes([0x02 | (9 << 2), 1, 0x28]) + payload)
        self.assertEqual(a.fields["hop_snr"], [10.0, -3.0])
        self.assertEqual(a.fields["trace_hops"], ["aaaa", "bbbb", "cccc"])
        self.assertNotEqual(a.hash, b.hash)

    def test_discover_resp(self):
        pk = bytes(range(32))
        p = decoder.decode(build(2, 11, bytes([0x92, 0xF6]) + struct.pack("<I", 99) + pk))
        self.assertEqual(p.fields["ctrl"], "DISCOVER_RESP")
        self.assertEqual(p.fields["inbound_snr"], -2.5)
        self.assertEqual(p.fields["pubkey"], pk.hex())

    def test_truncated(self):
        with self.assertRaises(decoder.DecodeError):
            decoder.decode("05")
        with self.assertRaises(decoder.DecodeError):
            decoder.decode(build(1, 2, b"", path=["aa", "bb"])[:-1])


class TestEd25519(unittest.TestCase):
    VECTORS = [  # RFC 8032 section 7.1
        ("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
         "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
        ("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
         "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
        ("fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025", "af82",
         "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a"),
    ]

    def test_rfc_vectors(self):
        for pk, msg, sig in self.VECTORS:
            self.assertTrue(ed25519.verify(bytes.fromhex(pk), bytes.fromhex(msg), bytes.fromhex(sig)))
            bad = bytearray(bytes.fromhex(sig))
            bad[5] ^= 1
            self.assertFalse(ed25519.verify(bytes.fromhex(pk), bytes.fromhex(msg), bytes(bad)))

    def test_real_adverts(self):
        n = 0
        for x in json.loads(FIX.read_text()):
            p = decoder.decode(x["raw_hex"])
            if p.payload_type == 4:
                f = p.fields
                self.assertTrue(ed25519.verify(bytes.fromhex(f["pubkey"]), decoder.advert_signed_message(f), bytes.fromhex(f["signature"])))
                n += 1
        self.assertGreater(n, 0)


class TestAirtime(unittest.TestCase):
    def test_semtech_reference(self):
        # SF7/125 kHz/CR4-5, 8-symbol preamble, 10 bytes: 41.2 ms (Semtech calculator)
        self.assertAlmostEqual(lora_airtime_ms(10, 7, 125.0, 5, preamble=8), 41.216, places=2)

    def test_meshcore_eu_narrow(self):
        # SF8 / 62.5 kHz / CR4-8 with MeshCore's 32-symbol preamble, 50 bytes
        self.assertAlmostEqual(lora_airtime_ms(50, 8, 62.5, 8), 607.232, places=2)
        self.assertGreater(lora_airtime_ms(60), lora_airtime_ms(50))


class TestResolver(unittest.TestCase):
    def setUp(self):
        # three repeaters on a line in Brussels + an impostor sharing B's 1-byte prefix 120 km away
        self.nodes = {
            "aa" + "0" * 62: NodeInfo("aa" + "0" * 62, "A", 2, 50.85, 4.30),
            "bb" + "1" * 62: NodeInfo("bb" + "1" * 62, "B", 2, 50.85, 4.37),
            "bb" + "2" * 62: NodeInfo("bb" + "2" * 62, "B-far", 2, 51.90, 4.37),
            "cc" + "3" * 62: NodeInfo("cc" + "3" * 62, "C", 2, 50.85, 4.44),
            "dd" + "4" * 62: NodeInfo("dd" + "4" * 62, "companion", 1, 50.85, 4.40),
        }
        self.r = Resolver(self.nodes)

    def test_geography_disambiguates(self):
        res = self.r.resolve(["aa", "bb", "cc"], end=(50.85, 4.45))
        self.assertEqual(res[1][0], "bb" + "1" * 62)
        self.assertGreater(res[1][1], 0.95)
        self.assertEqual(res[1][2], 2)

    def test_companions_never_relay(self):
        res = self.r.resolve(["dd"])
        self.assertIsNone(res[0][0])

    def test_tree_anchor_far_observer(self):
        # an observer next to the far impostor flips the posterior of that branch
        res = self.r.resolve_tree([-1, 0], ["aa", "bb"], {1: [(51.90, 4.37)]})
        self.assertEqual(res[1][0], "bb" + "2" * 62)

    def test_tree_equals_chain(self):
        t = self.r.resolve_tree([-1, 0, 1], ["aa", "bb", "cc"], {2: [(50.85, 4.45)]})
        c = self.r.resolve(["aa", "bb", "cc"], end=(50.85, 4.45))
        for x, y in zip(t, c):
            self.assertEqual(x[0], y[0])
            self.assertAlmostEqual(x[1], y[1], places=6)


class TestGraph(unittest.TestCase):
    def brute_aps(self, adj):
        base = len(graph.components(adj))
        out = set()
        for v in adj:
            sub = {k: {w for w in vs if w != v} for k, vs in adj.items() if k != v}
            if sub and len(graph.components(sub)) > base:
                out.add(v)
        return out

    def test_articulation_random(self):
        rng = random.Random(3)
        for _ in range(40):
            n = rng.randint(3, 14)
            adj = {i: set() for i in range(n)}
            for _ in range(rng.randint(n - 1, 2 * n)):
                a, b = rng.randrange(n), rng.randrange(n)
                if a != b:
                    adj[a].add(b)
                    adj[b].add(a)
            adj = {str(k): {str(x) for x in v} for k, v in adj.items()}
            aps, bridges = graph.articulation_points(adj)
            self.assertEqual(aps, self.brute_aps(adj))
            for a, b in bridges:
                sub = {k: set(v) for k, v in adj.items()}
                sub[a].discard(b)
                sub[b].discard(a)
                self.assertGreater(len(graph.components(sub)), len(graph.components(adj)))

    def test_betweenness_path(self):
        adj = {"a": {"b"}, "b": {"a", "c"}, "c": {"b"}}
        bc = graph.betweenness(adj)
        self.assertAlmostEqual(bc["b"], 1.0)
        self.assertAlmostEqual(bc["a"], 0.0)

    def test_peer_paths_match_removing_each_relay_and_link(self):
        # A redundant pair must remain connected after any one other node or edge fails.
        rng = random.Random(12)
        for n in range(3, 12):
            for _ in range(12):
                adj = {v: set() for v in range(n)}
                for a in adj:
                    for b in range(a):
                        if rng.random() < 0.35:
                            adj[a].add(b)
                            adj[b].add(a)
                peers = set(adj) - {0}  # a transit relay outside the region
                blocks = []
                graph.articulation_points(adj, blocks=blocks)
                paths = graph.peer_connectivity(graph.components(adj), blocks, peers)
                for a in peers:
                    others = peers - {a}
                    def reached(g, nodes):
                        return next(c for c in graph.components(g, nodes) if a in c) & others
                    connected = reached(adj, set(adj))
                    safe = connected.copy()
                    for v in set(adj) - {a}:
                        safe &= reached(adj, set(adj) - {v}) | {v}
                    # Adjacent peers also need a second route around their direct link.
                    for b in adj[a] & others:
                        sub = {**adj, a: adj[a] - {b}, b: adj[b] - {a}}
                        if b not in reached(sub, set(adj)):
                            safe.discard(b)
                    self.assertEqual(paths[a], (len(connected) / len(others), len(safe) / len(others)), adj)

    def test_peer_paths_distinguish_a_chain_a_ring_and_a_partition(self):
        def paths(edges):
            adj = {k: set() for k in "abcdef"}
            for a, b in edges:
                adj[a].add(b)
                adj[b].add(a)
            blocks = []
            graph.articulation_points(adj, blocks=blocks)
            return graph.peer_connectivity(graph.components(adj), blocks, set(adj))
        self.assertEqual(set(paths(["ab", "bc", "cd", "de", "ef"]).values()), {(1, 0)})
        self.assertEqual(set(paths(["ab", "bc", "cd", "de", "ef", "fa"]).values()), {(1, 1)})
        self.assertEqual(set(paths(["ab", "bc", "ca", "de", "ef", "fd"]).values()), {(0.4, 0.4)})
        self.assertEqual(paths(["ab", "bc", "ca"])["f"], (0, 0))
        self.assertEqual(graph.peer_connectivity([], [], {"a"}), {})

    def test_cut_does_not_claim_nodes_already_off_the_main_mesh(self):
        adj = {"a": {"b"}, "b": {"a", "c"}, "c": {"b", "d"}, "d": {"c"},
               "x": {"y"}, "y": {"x", "z"}, "z": {"y"}}
        aps, _ = graph.articulation_points(adj)
        self.assertEqual(graph.isolation_impact(adj, aps), {"b": ["a"], "c": ["d"]})

    def test_isolation_impact(self):
        adj = {"a": {"b", "c", "f"}, "b": {"a", "c", "f"}, "f": {"a", "b"}, "c": {"a", "b", "d"}, "d": {"c", "e"}, "e": {"d"}}
        aps, _ = graph.articulation_points(adj)
        self.assertEqual(aps, {"c", "d"})
        imp = graph.isolation_impact(adj, aps)
        self.assertEqual(imp["c"], ["d", "e"])
        self.assertEqual(imp["d"], ["e"])

    def test_isolation_impact_symmetric_split_is_deterministic(self):
        # removing c leaves {a,b} and {d,e}: same size, same links -> stable choice, whatever the hash seed
        import subprocess, sys
        code = ("from meshinsight import graph;"
                "adj={'a':{'b','c'},'b':{'a','c'},'c':{'a','b','d','e'},'d':{'c','e'},'e':{'c','d'}};"
                "print(graph.isolation_impact(adj,{'c'})['c'])")
        root = str(Path(__file__).resolve().parent.parent)
        outs = {subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True,
                               env={"PYTHONHASHSEED": str(seed), "PATH": ""}).stdout.strip() for seed in range(6)}
        self.assertEqual(outs, {"['d', 'e']"})


class TestSignalModel(unittest.TestCase):
    def test_recovers_effects(self):
        rng = random.Random(1)
        txs = {f"t{i}": rng.uniform(-6, 6) for i in range(25)}
        rxs = {f"r{i}": rng.uniform(-5, 5) for i in range(12)}
        links = []
        for t, a in txs.items():
            for r, b in rng.sample(list(rxs.items()), 6):
                d = rng.uniform(0.5, 30)
                y = 2.0 + a + b - 25.0 * (math.log10(d) - 0.8) + rng.gauss(0, 1.0)
                links.append({"tx": t, "rx": r, "n": 10, "median": y, "d": d})
        m = signal.fit(links, lam=0.5, iters=200)
        self.assertTrue(m["ok"])
        self.assertAlmostEqual(m["beta"], -25.0, delta=2.0)
        # effects are identified up to a constant shared with mu: compare centred values
        ca = sum(txs.values()) / len(txs)
        ea = sum(m["tx"].values()) / len(m["tx"])
        err = [abs((m["tx"][t] - ea) - (a - ca)) for t, a in txs.items()]
        self.assertLess(sum(err) / len(err), 0.8)
        self.assertGreater(m["r2"], 0.9)


if __name__ == "__main__":
    unittest.main()
