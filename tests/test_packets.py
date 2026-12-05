"""Packet explorer: packets.json selection, pruning, size cap and compact indices, and its API
and MCP access."""
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from meshinsight import packets as PK
from meshinsight.analysis import Analyzer
from meshinsight.api import APIError, Snapshot, openapi, packet_data, packets_data
from meshinsight.mcp import serve_stdio
from tests.test_scenarios import PK as KEYS, T_END, cfg, make_store


class TestPacketExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fd, cls.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        cls.store = make_store(cls.path)
        cls.an = Analyzer(cls.store, cfg(), now=T_END)
        cls.report = cls.an.run()
        cls.doc = cls.an.packets_file

    @classmethod
    def tearDownClass(cls):
        cls.store.close()
        for p in (cls.path, cls.path + "-wal", cls.path + "-shm"):
            if os.path.exists(p):
                os.remove(p)

    def check_indices(self, doc):
        for p in doc["packets"]:
            for k, t in enumerate(p["tx"]):
                self.assertTrue(t[0] == -1 or 0 <= t[0] < k, "a parent comes before its children")
                for ref in (t[2], t[5]):
                    self.assertTrue(ref is None or 0 <= ref < len(doc["nodes"]))
                self.assertTrue(0 <= t[3] <= 100 and 0 <= t[6] <= 100)
            for x in p["rx"]:
                self.assertTrue(x[0] == -1 or 0 <= x[0] < len(p["tx"]))
                self.assertTrue(0 <= x[1] < len(doc["observers"]))
                self.assertGreaterEqual(x[2], 0)
            self.assertEqual([x[2] for x in p["rx"]], sorted(x[2] for x in p["rx"]))
            self.assertTrue(p["o"] is None or 0 <= p["o"] < len(doc["nodes"]))

    def test_selection_order_and_indices(self):
        doc = self.doc
        self.assertGreater(doc["count"], 0)
        self.assertLessEqual(doc["count"], PK.COUNT)
        self.assertEqual(doc["count"], len(doc["packets"]))
        times = [p["t"] for p in doc["packets"]]
        self.assertEqual(times, sorted(times, reverse=True), "newest first")
        self.check_indices(doc)
        json.dumps(doc, allow_nan=False)
        self.assertIn("packets", self.report["meta"]["timings"])

    def test_joint_path_names_the_relays(self):
        names = {n[0] for n in self.doc["nodes"]}
        self.assertTrue(names & set(KEYS.values()), "the synthetic repeaters appear on the paths")
        relayed = [t for p in self.doc["packets"] for t in p["tx"] if t[2] is not None]
        self.assertTrue(relayed)
        self.assertTrue(all(t[3] > 0 for t in relayed))

    def test_size_cap_drops_the_oldest(self):
        full = PK._size(self.doc)
        small = PK.export(self.an, max_bytes=full // 3)
        self.assertLessEqual(PK._size(small), full // 3)
        self.assertLess(small["count"], self.doc["count"])
        self.assertEqual([p["h"] for p in small["packets"]], [p["h"] for p in self.doc["packets"]][:small["count"]])

    def test_pruning_keeps_ancestors(self):
        saved = PK.MAX_TX
        PK.MAX_TX = 2
        try:
            doc = PK.export(self.an)
        finally:
            PK.MAX_TX = saved
        self.check_indices(doc)
        self.assertTrue(all(len(p["tx"]) <= 2 for p in doc["packets"]))
        self.assertTrue(any(p["cut"] > 0 for p in doc["packets"]), "deep trees were cut")
        for p in doc["packets"]:
            for t in p["tx"]:
                self.assertTrue(t[0] == -1 or t[0] < len(p["tx"]))

    def test_count_and_trace_quota(self):
        doc = PK.export(self.an, count=5)
        self.assertLessEqual(doc["count"], 5)
        self.assertLessEqual(sum(p["type"] == "ADVERT" for p in doc["packets"]), max(1, int(PK.ADVERT_SHARE * 5)) + 1)


def explorer_doc():
    return {
        "generated": 2000, "window_h": 24, "count": 2,
        "nodes": [["a1" * 32, "Moris", 50.85, 4.35], ["b2" * 32, "Nord", 50.9, 4.4], ["c3" * 32, "Sud", None, None]],
        "observers": [["obs1", "Moniteur", 50.86, 4.36]],
        "packets": [
            {"h": "beef01", "t": 1990, "type": "GRP_TXT", "route": "flood", "scope": False, "hs": 1, "o": None, "len": 40,
             "tx": [[-1, "a1", 0, 92, 3, 2, 6], [0, "b2", 1, 71, 2, None, 0]], "rx": [[1, 0, 0, 4.5, -101]], "nobs": 3, "cut": 1},
            {"h": "cafe02", "t": 1900, "type": "ADVERT", "route": "flood", "scope": False, "hs": 2, "o": 1, "len": 101,
             "tx": [], "rx": [[-1, 0, 0, None, None]], "nobs": 1, "cut": 0},
        ],
    }


class TestPacketAccess(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / "report.json").write_text(json.dumps({"meta": {"computed_at": 2001, "generated": 2000}}), encoding="utf-8")
        (root / "packets.json").write_text(json.dumps(explorer_doc()), encoding="utf-8")
        self.snapshot = Snapshot(root / "report.json")

    def test_list_filters_and_pages(self):
        data = packets_data(self.snapshot, {})["data"]
        self.assertEqual([x["hash"] for x in data["items"]], ["beef01", "cafe02"])
        self.assertEqual(data["items"][0]["hops"], 2)
        self.assertEqual(data["items"][1]["origin"]["name"], "Nord")
        self.assertEqual(packets_data(self.snapshot, {"type": "ADVERT"})["data"]["total"], 1)
        # a node takes part as sender, chosen relay or runner-up; a key prefix is enough
        self.assertEqual([x["hash"] for x in packets_data(self.snapshot, {"node": "c3c3"})["data"]["items"]], ["beef01"])
        self.assertEqual(packets_data(self.snapshot, {"node": "B2B2"})["data"]["total"], 2)
        page = packets_data(self.snapshot, {"limit": "1", "offset": "1"})["data"]
        self.assertEqual((page["items"][0]["hash"], page["next_offset"]), ("cafe02", None))
        for bad in ({"node": "zz"}, {"node": "a"}, {"type": "NOPE"}, {"limit": "0"}, {"colour": "red"}):
            with self.assertRaises(APIError):
                packets_data(self.snapshot, bad)

    def test_one_packet(self):
        p = packet_data(self.snapshot, "BEEF01")["data"]
        self.assertEqual(p["transmissions"][0]["node"]["name"], "Moris")
        self.assertAlmostEqual(p["transmissions"][0]["confidence"], 0.92)
        self.assertEqual(p["transmissions"][0]["alternative"]["name"], "Sud")
        self.assertIsNone(p["transmissions"][1]["alternative"])
        self.assertEqual(p["receptions"][0]["observer"]["name"], "Moniteur")
        self.assertEqual(p["pruned"], 1)
        with self.assertRaises(APIError) as ctx:
            packet_data(self.snapshot, "dead00")
        self.assertEqual(ctx.exception.status, 404)

    def test_missing_file_is_404(self):
        (self.snapshot.path.parent / "packets.json").unlink()
        with self.assertRaises(APIError) as ctx:
            packets_data(self.snapshot, {})
        self.assertEqual(ctx.exception.status, 404)

    def test_openapi_and_mcp(self):
        paths = openapi()["paths"]
        self.assertIn("/api/v1/packets", paths)
        self.assertIn("/api/v1/packets/{hash}", paths)
        req = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"id": 2, "method": "tools/call", "params": {"name": "list_packets", "arguments": {"type": "GRP_TXT"}}},
            {"id": 3, "method": "tools/call", "params": {"name": "get_packet", "arguments": {"hash": "cafe02"}}},
            {"id": 4, "method": "tools/call", "params": {"name": "get_packet", "arguments": {"hash": "nope"}}},
        ]
        output = io.StringIO()
        serve_stdio(self.snapshot, io.StringIO("\n".join(json.dumps({"jsonrpc": "2.0", **r}) for r in req) + "\n"), output)
        replies = {x["id"]: x for x in map(json.loads, output.getvalue().splitlines())}
        self.assertEqual(replies[2]["result"]["structuredContent"]["data"]["total"], 1)
        self.assertEqual(replies[3]["result"]["structuredContent"]["data"]["origin"]["name"], "Nord")
        self.assertTrue(replies[4]["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
