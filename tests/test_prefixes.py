"""Free prefixes: risk falls with distance, a prefix nobody holds is free, suggestions skip prefixes
held nearby and the reserved 00/FF, an unlocated holder in the region counts, and the API, MCP and
the dashboard's JavaScript give the same answer."""
import io
import json
import math
import os
import random
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from meshinsight import prefixes as PX
from meshinsight.analysis import Analyzer
from meshinsight.api import APIError, Snapshot, openapi, prefixes_data
from meshinsight.mcp import serve_stdio
from tests.test_scenarios import T_END, cfg, make_store

WEB = Path(__file__).resolve().parent.parent / "meshinsight" / "web"
CENTER = (50.85, 4.35)
KM_LAT = 1 / 111.2
KM_LON = 1 / (111.2 * math.cos(math.radians(CENTER[0])))


def at(dx_km, dy_km):
    return CENTER[0] + dy_km * KM_LAT, CENTER[1] + dx_km * KM_LON


def occupant(prefix, dx=None, dy=None, a=1.0, name=None):
    pk = (prefix + "0" * 64)[:64]
    lat, lon = at(dx, dy) if dx is not None else (None, None)
    return {"pk": pk, "lat": lat, "lon": lon, "a": a, "name": name}


def section(occupants):
    return PX.section(occupants, CENTER, 18.0, [{"lat": at(3, 4)[0], "lon": at(3, 4)[1]}, {"lat": at(-5, 1)[0], "lon": at(-5, 1)[1]}])


class TestRisk(unittest.TestCase):
    def test_kernel_falls_with_distance(self):
        values = [PX.kappa(d) for d in (0, 1, 3, 8, 15, 30, 60, 100, 150)]
        self.assertAlmostEqual(values[0], 1.0)
        self.assertTrue(all(a >= b for a, b in zip(values, values[1:])), values)

    def test_risk_falls_with_distance_and_activity(self):
        near = section([occupant("a1", 2, 0)])
        far = section([occupant("a1", 40, 0)])
        quiet = section([occupant("a1", 2, 0, a=0.1)])
        r = lambda sec: PX.risks(sec, *CENTER)["a1"]["risk"]
        self.assertGreater(r(near), r(far))
        self.assertGreater(r(near), r(quiet))
        self.assertEqual(PX.check(near, *CENTER, "a1")["tier"], "high")
        self.assertEqual(PX.check(far, *CENTER, "a1")["tier"], "low")

    def test_free_prefix(self):
        sec = section([occupant("a1", 2, 0), occupant("b2", 70, 0)])
        free = PX.check(sec, *CENTER, "c3")
        self.assertEqual((free["risk"], free["tier"], free["holders"]), (0.0, "free", 0))
        self.assertEqual(PX.check(sec, *CENTER, "b2")["tier"], "free")      # nearest holder beyond 60 km

    def test_unlocated_holder_in_the_region_counts(self):
        sec = section([occupant("d4", a=0.8)])
        c = PX.check(sec, *CENTER, "d4")
        self.assertNotEqual(c["tier"], "free")
        self.assertAlmostEqual(c["risk"], 0.8 * sec["k_noloc"], places=3)
        self.assertIsNone(c["nearest"][0]["km"])

    def test_activity(self):
        now = 1_800_000_000
        self.assertAlmostEqual(PX.activity(0.9, now, now), 1.0)              # seen just now
        self.assertAlmostEqual(PX.activity(0.2, now - 60 * 86400, now), 0.2)  # liveness wins once recency fades
        self.assertLess(PX.activity(None, now - 60 * 86400, now), 0.02)
        self.assertEqual(PX.activity(None, None, now), 0.0)


class TestSuggest(unittest.TestCase):
    def setUp(self):
        rng = random.Random(3)
        occ = [occupant(f"{i:02x}", rng.uniform(-10, 10), rng.uniform(-10, 10)) for i in range(0, 256, 2)]   # even bytes held nearby
        occ += [occupant(f"{i:02x}{rng.randrange(256):02x}", 70, 0) for i in range(1, 256, 2)]   # odd bytes held 70 km away
        occ += [occupant("1352", 30, 30)]
        self.sec = section(occ)

    def test_suggestions_skip_held_and_reserved_prefixes(self):
        s = PX.suggest(self.sec, *CENTER, limit=10)
        firsts = [e["prefix"] for e in s["one_byte"]]
        self.assertTrue(all(int(p, 16) % 2 for p in firsts), firsts)
        self.assertNotIn("ff", firsts)
        self.assertEqual(sum(s["counts"].values()), 254)
        self.assertEqual(s["counts"]["free"], 126)       # odd bytes, less 0xff (reserved) and 0x13 (held 42 km away)
        for p in s["two_byte"]:
            self.assertEqual(len(p["prefix"]), 4)
            self.assertIn(p["first"], firsts)
            self.assertNotIn(p["prefix"], {o[0][:4] for o in self.sec["occupants"]})

    def test_ties_rotate_with_the_site(self):
        a = PX.suggest(self.sec, *at(0, 0), limit=5)["one_byte"]
        b = PX.suggest(self.sec, *at(9, -7), limit=5)["one_byte"]
        self.assertNotEqual([e["prefix"] for e in a], [e["prefix"] for e in b])
        same = PX.suggest(self.sec, *at(0.1, 0.1), limit=5)["one_byte"]                  # same 2 km cell, same answer
        self.assertEqual([e["prefix"] for e in a], [e["prefix"] for e in same])

    def test_site_limit(self):
        PX.site_ok(self.sec, *at(30, 0))
        with self.assertRaises(ValueError):
            PX.site_ok(self.sec, *at(60, 0))

    def test_check_names_the_nearest_holders(self):
        sec = section([occupant("a1", 2, 0, name="BE-BRU-Near"), occupant("a1", 9, 0, name="BE-BRU-Far")])
        c = PX.check(sec, *CENTER, "a1")
        self.assertEqual([h["name"] for h in c["nearest"]], ["BE-BRU-Near", "BE-BRU-Far"])
        self.assertTrue(PX.check(sec, *CENTER, "ff")["reserved"])


class TestAccess(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        report = {"meta": {"generated": 10, "computed_at": 11},
                  "prefixes": section([occupant("a1b2c3", 1, 1, name="BE-BRU-A"), occupant("b2", 5, 5)])}
        (self.dir / "report.json").write_text(json.dumps(report), encoding="utf-8")
        self.snapshot = Snapshot(self.dir / "report.json")

    def test_api(self):
        self.assertIn("/api/v1/prefixes/suggest", openapi()["paths"])
        data = prefixes_data(self.snapshot, {})["data"]
        self.assertEqual(data["distance_from_center_km"], 0.0)
        self.assertNotIn("a1", [e["prefix"] for e in data["one_byte"]])
        lat, lon = at(2, 2)
        data = prefixes_data(self.snapshot, {"lat": str(lat), "lon": str(lon), "limit": "3", "prefix": "A1B2C3D4"})["data"]
        self.assertEqual(len(data["one_byte"]), 3)
        self.assertEqual((data["check"]["prefix"], data["check"]["nearest"][0]["name"]), ("a1b2c3", "BE-BRU-A"))
        self.assertEqual(prefixes_data(self.snapshot, {"prefix": "a1"})["data"]["check"]["nearest"][0]["name"], "BE-BRU-A")
        for bad in ({"lat": "50.8"}, {"lat": "x", "lon": "4"}, {"limit": "0"}, {"limit": "x"}, {"prefix": "abc"},
                    {"prefix": "zz"}, {"lat": "52.5", "lon": "4.35"}, {"device": "roof"}):
            with self.assertRaises(APIError) as caught:
                prefixes_data(self.snapshot, bad)
            self.assertEqual(caught.exception.status, 400, bad)
        (self.dir / "report.json").write_text(json.dumps({"meta": {"generated": 12, "computed_at": 13}}), encoding="utf-8")
        with self.assertRaises(APIError) as caught:
            prefixes_data(Snapshot(self.dir / "report.json"), {})
        self.assertEqual(caught.exception.status, 404)

    def test_mcp(self):
        req = [{"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
               {"id": 2, "method": "tools/call", "params": {"name": "suggest_prefixes", "arguments": {"limit": 2, "prefix": "b2"}}},
               {"id": 3, "method": "tools/call", "params": {"name": "suggest_prefixes", "arguments": {"lat": True, "lon": 4.3}}},
               {"id": 4, "method": "tools/call", "params": {"name": "suggest_prefixes", "arguments": {"limit": 2.5}}}]
        out = io.StringIO()
        serve_stdio(self.snapshot, io.StringIO("\n".join(json.dumps({"jsonrpc": "2.0", **r}) for r in req) + "\n"), out)
        replies = {r["id"]: r["result"] for r in map(json.loads, out.getvalue().splitlines())}
        data = replies[2]["structuredContent"]["data"]
        self.assertEqual((len(data["one_byte"]), data["check"]["prefix"]), (2, "b2"))
        self.assertTrue(replies[3]["isError"])
        self.assertTrue(replies[4]["isError"])


class TestReportPrefixes(unittest.TestCase):
    def test_section(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        store = make_store(path)
        try:
            an = Analyzer(store, cfg(), now=T_END)
            rep = an.run()
            relay_pks = {pk[:8] for pk, n in an.nodes.items() if n.adv_type in PX.RELAY_TYPES}
        finally:
            store.close()
            for p in (path, path + "-wal", path + "-shm"):
                if os.path.exists(p):
                    os.remove(p)
        sec = rep["prefixes"]
        self.assertTrue(sec["ok"])
        self.assertTrue(sec["occupants"] and {o[0] for o in sec["occupants"]} <= relay_pks)
        self.assertTrue(all(0 < o[3] <= 1 for o in sec["occupants"]))
        self.assertIn("prefixes", rep["meta"]["timings"])
        s = PX.suggest(sec, *sec["center"])
        near = {o[0][:2] for o in sec["occupants"] if o[1] is not None
                and PX.haversine_km(sec["center"][0], sec["center"][1], o[1], o[2]) <= PX.FREE_KM}
        self.assertTrue(near)
        self.assertFalse({e["prefix"] for e in s["one_byte"] if e["tier"] == "free"} & near)
        json.dumps(sec, allow_nan=False)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestJavaScriptParity(unittest.TestCase):
    def test_suggest_matches_python(self):
        rng = random.Random(5)
        occ = [occupant(f"{rng.randrange(256):02x}{rng.randrange(256):02x}", rng.uniform(-60, 60), rng.uniform(-60, 60),
                        a=round(rng.uniform(0.05, 1), 2)) for _ in range(300)]
        occ += [occupant(f"{rng.randrange(256):02x}", a=0.7) for _ in range(5)]
        sec = section(occ)
        points = [at(rng.uniform(-25, 25), rng.uniform(-25, 25)) for _ in range(8)]
        expected = [PX.suggest(sec, lat, lon, 8) for lat, lon in points]
        harness = (WEB / "js" / "30-models.js").read_text(encoding="utf-8") + """
  const input = JSON.parse(require("fs").readFileSync(process.argv[2], "utf8"));
  console.log(JSON.stringify(input.points.map(([lat, lon]) => prefixSuggest(input.sec, lat, lon, 8))));
"""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "h.js").write_text(harness, encoding="utf-8")
            (Path(d) / "in.json").write_text(json.dumps({"sec": sec, "points": points}))
            out = subprocess.run(["node", str(Path(d) / "h.js"), str(Path(d) / "in.json")], capture_output=True, text=True, check=True)
        for js, py in zip(json.loads(out.stdout), expected):
            self.assertEqual(js["counts"], py["counts"])
            self.assertEqual([e["prefix"] for e in js["oneByte"]], [e["prefix"] for e in py["one_byte"]])
            for a, b in zip(js["oneByte"], py["one_byte"]):
                self.assertAlmostEqual(a["risk"], b["risk"], places=4)
                self.assertEqual(a["tier"], b["tier"])
            self.assertEqual([p["prefix"] for p in js["twoByte"]], [p["prefix"] for p in py["two_byte"]])


if __name__ == "__main__":
    unittest.main()
