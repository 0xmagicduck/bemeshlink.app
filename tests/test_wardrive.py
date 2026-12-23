import contextlib
import http.client
import io
import json
import math
import random
import re
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import nokey  # noqa: F401
from meshinsight import wardrive as WD
from meshinsight.api import Snapshot, openapi, serve
from meshinsight.coverage import Reach
from meshinsight.planner import Proj
from meshinsight.radio import mean_snr, p_open

NOW = 1796400000.0
KEY = "k" * 24
ZONE = {"code": "BRU", "name": "Brussels", "lat": 50.85, "lon": 4.35, "radius_km": 40.0}
# a signed MeshCore advert (tests/fixtures/corescope_sample.json), as a contact URI carries it
ADVERT = ("10541b00004214034e26c0cdee59e0db981b6d5441775fe3f117382c388b93e68a0307d7b20383bdefac9ecd126b4988fe35f221a6ad27ae5e"
          "37f022c9d58cd9849546d0b24af5cffe4d95cfd0d8cf5f5fa8f4908b8ce68ac163c5a2c01c1817d14a0631dd8c775be2f1c0035e0292f20f0a03"
          "7e2a520042452d5a48562d4f4e34415a50f09f948b")
ADVERT_KEY = "c0cdee59e0db981b6d5441775fe3f117382c388b93e68a0307d7b20383bdefac"


def tx(lat=50.85, lon=4.35, heard="4E(12.25),77(8.50)", ts=NOW - 60, **kw):
    return {"type": "TX", "lat": lat, "lon": lon, "timestamp": int(ts), "heard_repeats": heard, "noisefloor": -103,
            "external_antenna": False, "power": "0.3w", "radio_freq": "869.618,62.5,8,8", "contact": "D873B1F2", **kw}


class TestParsing(unittest.TestCase):
    def test_heard_repeats(self):
        self.assertEqual(WD.parse_heard("4E(12.25),77(8.50)"), [("4e", 12.25), ("77", 8.5)])
        self.assertEqual(WD.parse_heard("4E2F(null)"), [("4e2f", None)])
        self.assertEqual(WD.parse_heard("None"), [])
        for bad in ("4E", "4E(abc)", "XYZ(1.0)", "4E2(1.0)"):
            with self.assertRaises(WD.Rejected):
                WD.parse_heard(bad)

    def test_keys(self):
        self.assertEqual(WD.parse_keys(f"alice={KEY}, bob={'b' * 20}"), {KEY: "alice", "b" * 20: "bob"})
        self.assertEqual(WD.parse_keys(KEY), {KEY: "key1"})
        with self.assertRaises(ValueError):
            WD.parse_keys("alice=short")
        self.assertIsNone(WD.contributor_for({KEY: "alice"}, "nope"))
        self.assertEqual(WD.contributor_for({KEY: "alice"}, KEY), "alice")

    def test_items_of_every_type(self):
        # the shapes of MeshMapper's docs/CUSTOM_API_ENDPOINT.md
        row, hears = WD.normalise(tx(), contributor="c", now=NOW)
        self.assertEqual((row["ok"], row["power_w"], row["contact"]), (1, 0.3, "D873B1F2"))
        self.assertEqual([h["hop"] for h in hears], ["4e", "77"])
        row, hears = WD.normalise(tx(heard="None"), contributor="c", now=NOW)
        self.assertEqual((row["ok"], hears), (0, []))
        row, hears = WD.normalise({"type": "RX", "lat": 50.8, "lon": 4.3, "timestamp": NOW - 5, "heard_repeats": "4E(12.00)"},
                                  contributor="c", now=NOW)
        self.assertEqual(hears[0]["kind"], "rx")
        pk = "A3B2C1" + "D4" * 29
        row, hears = WD.normalise({"type": "DISC", "lat": 50.8, "lon": 4.3, "timestamp": NOW, "repeater_id": "A3B2C1",
                                   "node_type": "REPEATER", "local_snr": 11.75, "local_rssi": -85, "remote_snr": 9.5,
                                   "public_key": pk}, contributor="c", now=NOW)
        self.assertEqual((hears[0]["pubkey"], hears[0]["remote_snr"]), (pk.lower(), 9.5))
        row, hears = WD.normalise({"type": "DISC", "lat": 50.8, "lon": 4.3, "timestamp": NOW, "repeater_id": "None"},
                                  contributor="c", now=NOW)
        self.assertEqual((row["ok"], hears), (0, []))
        _, hears = WD.normalise({"type": "TRACE", "lat": 50.8, "lon": 4.3, "timestamp": NOW, "repeater_id": "4e2f",
                                 "local_snr": 0, "local_rssi": 0, "remote_snr": 8.25}, contributor="c", now=NOW)
        self.assertEqual((hears[0]["snr"], hears[0]["remote_snr"]), (None, 8.25))     # 0 means "could not read"
        for item in ({"type": "DEFER", "lat": 50.8, "lon": 4.3, "timestamp": NOW, "held": "tx"},
                     {"type": "SCOPES", "lat": 50.8, "lon": 4.3, "timestamp": NOW, "public_key": pk, "scopes": ["*"]}):
            row, hears = WD.normalise(item, contributor="c", now=NOW)
            self.assertIsNone(row["ok"])

    def test_rejections(self):
        for item in ({"type": "PING", "lat": 1, "lon": 1, "timestamp": NOW}, tx(lat=0, lon=0), tx(lat=91),
                     tx(ts=NOW + 3600), tx(ts=1000), {**tx(), "type": "RX", "heard_repeats": "None"},
                     {"type": "DISC", "lat": 50.8, "lon": 4.3, "timestamp": NOW, "repeater_id": "AB", "public_key": "CD" * 32}):
            with self.assertRaises(WD.Rejected):
                WD.normalise(item, contributor="c", now=NOW)

    def test_contact_uri(self):
        self.assertEqual(WD.contact_uri_key("meshcore://" + ADVERT), ADVERT_KEY)
        forged = ADVERT[:-2] + ("00" if ADVERT[-2:] != "00" else "01")
        self.assertIsNone(WD.contact_uri_key("meshcore://" + forged))
        self.assertIsNone(WD.contact_uri_key("meshcore://zz"))


class TestServer(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.store = WD.WardriveStore(self.dir / "wardrive.db")
        self.addCleanup(self.store.close)
        self.w = WD.Wardrive(self.store, {KEY: "alice"}, ZONE)

    def test_custom_endpoint_stores_and_deduplicates(self):
        self.assertEqual(self.w.custom(None, {"data": [tx()]}, NOW)[0], 401)
        self.assertEqual(self.w.custom(KEY, {"data": []}, NOW)[0], 400)
        self.assertEqual(self.w.custom(KEY, {"data": [tx()] * 51}, NOW)[0], 413)
        status, body, _ = self.w.custom(KEY, {"data": [tx(), tx(heard="None", ts=NOW - 30), {"type": "?"}]}, NOW)
        self.assertEqual((status, body["accepted"], body["rejected"]), (200, 2, 1))
        status, body, _ = self.w.custom(KEY, {"data": [tx()]}, NOW)
        self.assertEqual((body["accepted"], body["duplicates"]), (0, 1))
        rows = self.store.samples((50.85, 4.35), 5, NOW - 3600, NOW)
        self.assertEqual(sorted(len(r["hears"]) for r in rows), [0, 2])
        self.assertEqual(self.store.stats()["contributors"], 1)

    def test_analysis_reads_whole_days_from_the_next_morning(self):
        """Two reports a few minutes apart must never show the square someone is in (PRIV-04)."""
        from meshinsight.analysis import Analyzer
        from meshinsight.config import DEFAULT_CONFIG
        from meshinsight.store import Store

        store = Store(self.dir / "mesh.db")
        self.addCleanup(store.close)
        cfg = {**DEFAULT_CONFIG, "wardrive_db": self.dir / "wardrive.db"}
        day = NOW // 86400 * 86400
        self.w.custom(KEY, {"data": [tx(ts=day + 60), tx(ts=day + 86400 + 60)]}, day + 86400 + 120)
        for t, expected in ((day + 7200, []), (day + 86400 + 6 * 3600 - 1, []), (day + 86400 + 6 * 3600, [day + 60]),
                            (day + 2 * 86400, [day + 60]), (day + 2 * 86400 + 6 * 3600, [day + 60, day + 86400 + 60])):
            analyzer = Analyzer(store, cfg, now=t)
            analyzer.load()
            for days in (30, 90):
                self.assertEqual([s["ts"] for s in analyzer._wardrive_samples(days)], expected)

    def test_a_radio_is_erased_by_its_contact_whatever_the_key(self):
        self.store.add([tx(contact="A1B2C3D4")], contributor="mesh", via="custom", now=NOW)
        self.store.add([tx(contact="FFFFFFFF")], contributor="mesh", via="custom", now=NOW)
        self.store.open_session("a1b2c3d4" + "0" * 56, "mesh", None, "BRU", NOW, {})
        for bad in ({}, {"contact": "a1"}, {"contact": "a1b2c3d%"}, {"contact": "a1b2c3d4", "contributor": "x"}, {"radio": "a1b2c3d4"}):
            with self.assertRaises(ValueError):
                self.store.erase(**bad)
        self.assertEqual(self.store.erase(contact="a1b2c3d4" + "0" * 56), {"samples": 1, "sessions": 1})
        self.assertEqual(self.store.stats()["samples"], {"TX": 1})

    def test_the_owner_answers_a_request_from_the_command_line(self):
        from meshinsight.cli import main
        self.store.add([tx(contact="A1B2C3D4")], contributor="mesh", via="custom", now=NOW)

        def run(command, *args, db="wardrive.db"):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                main(["--db", str(self.dir / "mesh.db"), command, "--contact", "a1b2c3d4", "--wardrive-db", str(self.dir / db), *args])
            return json.loads(out.getvalue())
        self.assertEqual(len(run("wardrive-mine")["data"]), 1)
        self.assertEqual(run("wardrive-erase")["would_erase"], {"samples": 1, "sessions": 0})
        self.assertEqual(self.store.stats()["samples"], {"TX": 1})
        self.assertEqual(run("wardrive-erase", "--yes"), {"erased": {"samples": 1, "sessions": 0}})
        self.assertEqual(self.store.stats()["samples"], {})
        with self.assertRaises(SystemExit):
            run("wardrive-mine", db="typo.db")
        self.assertFalse((self.dir / "typo.db").exists())

    def test_uploads_age_only_when_configured_and_never_while_still_read(self):
        from meshinsight.config import DEFAULT_CONFIG
        old = NOW - 130 * 86400
        self.store.add([tx(ts=old)], contributor="alice", via="custom", now=old)
        self.store.add([tx(ts=old - 9)], contributor="alice", via="custom", now=NOW)      # an old drive uploaded today
        self.w.housekeeping(NOW)
        self.assertEqual(self.store.stats()["samples"], {"TX": 2})
        self.w.retention_days = 125
        self.w.housekeeping(NOW)
        self.assertEqual(self.store.stats()["samples"], {"TX": 1})
        with self.assertRaisesRegex(ValueError, "retention_days"):
            WD.from_environment(self.dir / "other.db", {**DEFAULT_CONFIG, "wardrive": {"retention_days": 30}})

    def test_native_api_session_lifecycle(self):
        self.assertEqual(self.w.native("status", {"key": "bad", "lat": 50.85, "lng": 4.35}, NOW)[1]["reason"], "bad_key")
        status = self.w.native("status", {"key": KEY, "lat": 50.85, "lng": 4.35, "accuracy_m": 5, "timestamp": NOW}, NOW)[1]
        self.assertTrue(status["in_zone"])
        self.assertEqual(status["zone"]["code"], "BRU")
        far = self.w.native("status", {"key": KEY, "lat": 48.85, "lng": 2.35, "accuracy_m": 5, "timestamp": NOW}, NOW)[1]
        self.assertEqual((far["in_zone"], far["nearest_zone"]["code"]), (False, "BRU"))
        self.assertEqual(self.w.native("status", {"key": KEY, "lat": 50.85, "lng": 4.35, "accuracy_m": 80}, NOW)[1]["reason"],
                         "gps_inaccurate")
        pk = "AB" * 32
        auth = self.w.native("auth", {"key": KEY, "reason": "connect", "public_key": pk, "who": "car",
                                      "coords": {"lat": 50.85, "lng": 4.35}}, NOW)[1]
        self.assertTrue(auth["success"])
        self.assertRegex(auth["session_id"], r"^BRU-\d{8}-0001$")        # what the app's wire-tag codec needs
        self.assertEqual((auth["tx_allowed"], auth["rx_allowed"], auth["expires_at"]), (True, True, int(NOW) + WD.SESSION_TTL_S))
        self.assertTrue(re.fullmatch(r"[0-9a-f]{32}", auth["wire_key"]))
        sid = auth["session_id"]
        up = self.w.native("wardrive", {"key": KEY, "session_id": sid, "data": [{**tx(), "ping_counter": 7}]}, NOW + 10)[1]
        self.assertEqual((up["success"], up["accepted"]), (True, 1))
        again = self.w.native("auth", {"key": KEY, "reason": "connect", "public_key": pk}, NOW + 20)[1]
        self.assertEqual((again["session_id"], again["resume_counter"]), (sid, 7))     # reused, counter resumes
        beat = self.w.native("wardrive", {"key": KEY, "session_id": sid, "heartbeat": True,
                                          "coords": {"lat": 50.85, "lon": 4.35, "timestamp": NOW}}, NOW + 100)[1]
        self.assertEqual(beat["expires_at"], int(NOW) + 100 + WD.SESSION_TTL_S)
        late = self.w.native("wardrive", {"key": KEY, "session_id": sid, "heartbeat": True}, NOW + 100 + WD.SESSION_TTL_S + 1)[1]
        self.assertEqual(late["reason"], "session_expired")
        self.assertEqual(self.w.native("wardrive", {"key": KEY, "session_id": "XXX-1-1", "data": [tx()]}, NOW)[1]["reason"],
                         "session_invalid")
        bye = self.w.native("auth", {"key": KEY, "reason": "disconnect", "public_key": pk, "session_id": sid}, NOW + 30)[1]
        self.assertEqual(bye, {"success": True, "disconnected": True})
        self.assertEqual(self.w.native("wardrive", {"key": KEY, "session_id": sid, "heartbeat": True}, NOW + 31)[1]["reason"],
                         "session_revoked")
        outside = self.w.native("auth", {"key": KEY, "reason": "connect", "public_key": pk, "coords": {"lat": 48.85, "lng": 2.35}}, NOW)[1]
        self.assertEqual(outside["reason"], "outside_zone")
        reg = self.w.native("auth", {"key": KEY, "reason": "register", "contact_uri": "meshcore://" + ADVERT}, NOW)[1]
        self.assertTrue(reg["success"])
        self.assertTrue(reg["session_id"].endswith("-0002"))
        stored = self.store.samples((50.85, 4.35), 5, NOW - 3600, NOW)
        self.assertEqual(stored[0]["contact"], "D873B1F2")

    def test_public_key(self):
        w = WD.Wardrive(self.store, {KEY: "alice"}, ZONE, public_keys=["brumesh", "lggmesh"], public_rate=2)
        status, body, _ = w.custom("brumesh", {"data": [tx()]}, NOW)
        self.assertEqual((status, body["accepted"]), (200, 1))
        row = self.store.conn.execute("SELECT contributor, contact FROM samples").fetchone()
        self.assertEqual(tuple(row), ("brumesh", "D873B1F2"))    # the dashboard, and the device
        self.assertEqual(w.custom("lggmesh", {"data": [tx(ts=NOW - 5)]}, NOW)[0], 200)
        self.assertEqual([r[0] for r in self.store.conn.execute("SELECT contributor FROM samples ORDER BY id")], ["brumesh", "lggmesh"])
        status, body, _ = w.custom("wrong", {"data": [tx()]}, NOW)
        self.assertEqual(status, 401)
        self.assertIn("brumesh", body["error"])
        self.assertTrue(w.native("status", {"key": "brumesh", "lat": 50.85, "lng": 4.35}, NOW)[1]["in_zone"])
        # the public key gets the tighter rate, a named key the usual one
        self.assertEqual([w.allow("9.9.9.9", NOW, "brumesh") for _ in range(2)], [0, 0])
        self.assertGreater(w.allow("9.9.9.9", NOW, "brumesh"), 0)
        self.assertEqual(w.allow("8.8.8.8", NOW + 1, KEY), 0)
        with mock.patch.dict("os.environ", {}, clear=True):
            env = WD.from_environment(self.dir / "env.db", {"region": {"name": "B", "lat": 50.85, "lon": 4.35}})
            self.addCleanup(env.store.close)
            self.assertEqual((env.who("brumesh"), env.who("lggmesh"), env.who("nope")), ("brumesh", "lggmesh", None))
            with self.assertRaises(ValueError):
                WD.from_environment(self.dir / "env2.db", {"region": {"lat": 50.85, "lon": 4.35}, "wardrive": {"public_key": None}})
        # each dashboard shows its own key: its Belgian host name
        self.assertEqual(WD.public_key_for({"region": {"code": "be-wlg"}}), "lggmesh")
        self.assertEqual(WD.public_key_for({"region": {"code": "be"}}), "mesh")
        self.assertEqual(WD.public_key_for({"region": {}}), "brumesh")
        self.assertIsNone(WD.public_key_for({"region": {"code": "be-wlg"}, "wardrive": {"public_key": None}}))
        self.assertIn("vlimesh", WD.public_keys({"region": {}}))

    def test_rate_limit(self):
        w = WD.Wardrive(self.store, {KEY: "alice"}, ZONE, rate=2)
        self.assertEqual([w.allow("1.2.3.4", NOW, KEY) for _ in range(2)], [0, 0])
        self.assertGreater(w.allow("1.2.3.4", NOW, KEY), 0)
        self.assertEqual(w.allow("5.6.7.8", NOW, KEY), 0)
        self.assertEqual(w.allow("1.2.3.4", NOW + 61, KEY), 0)

    def test_zone_code_must_fit_session_ids(self):
        with self.assertRaises(ValueError):
            WD.Wardrive(self.store, {KEY: "a"}, {**ZONE, "code": "BRUX"})

    def test_archive_round_trip(self):
        from meshinsight.archive import restore, snapshot
        self.w.custom(KEY, {"data": [tx()]}, NOW)
        info = snapshot(self.dir / "wardrive.db", self.dir / "archive")
        self.assertEqual((info["counts"]["samples"], info["counts"]["hears"]), (1, 2))
        self.assertEqual(restore(self.dir / "archive", self.dir / "restored.db")["counts"], info["counts"])

    def test_import_offline_export(self):
        path = self.dir / "offline.json"
        path.write_text(json.dumps({"offline": True, "created_at": "x", "ping_count": 2, "pings": [tx(), tx(heard="None", ts=NOW - 10)]}))
        self.assertEqual(WD.import_file(self.store, path, "me", now=NOW)["accepted"], 2)
        path.write_text("\n".join(json.dumps({"data": [tx(ts=NOW - k)]}) for k in (100, 200)))
        self.assertEqual(WD.import_file(self.store, path, "me", now=NOW)["accepted"], 2)


class TestHTTP(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        directory = Path(d.name)
        (directory / "report.json").write_text(json.dumps({"meta": {"generated": 1, "computed_at": 1, "region": {"name": "B"}},
                                                           "wardrive": {"ok": False}}))
        store = WD.WardriveStore(directory / "wardrive.db")
        self.addCleanup(store.close)
        self.store = store
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        wardrive = WD.Wardrive(store, {KEY: "alice"}, ZONE, public_keys=["mesh"])
        self.thread = threading.Thread(target=serve, args=(Snapshot(directory / "report.json"), "127.0.0.1", self.port),
                                       kwargs={"wardrive": wardrive}, daemon=True)
        self.thread.start()
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.1).close()
                break
            except OSError:
                time.sleep(0.02)

    def request(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        data = json.dumps(body).encode() if body is not None else None
        c.request(method, path, data, {"Content-Type": "application/json", **(headers or {})})
        r = c.getresponse()
        out = r.status, dict(r.getheaders()), r.read()
        c.close()
        return out

    def test_custom_endpoint_over_http(self):
        status, headers, _ = self.request("OPTIONS", "/api/v1/wardrive")
        self.assertEqual(status, 204)
        self.assertIn("X-API-Key", headers["Access-Control-Allow-Headers"])
        status, _, body = self.request("POST", "/api/v1/wardrive", {"data": [tx(ts=time.time() - 5)]})
        self.assertEqual(status, 401)
        status, headers, body = self.request("POST", "/api/v1/wardrive", {"data": [tx(ts=time.time() - 5)]}, {"X-API-Key": KEY})
        self.assertEqual((status, json.loads(body)["accepted"]), (200, 1))
        self.assertEqual(headers["Access-Control-Allow-Origin"], "*")
        status, _, body = self.request("POST", "/wardrive-api.php/status",
                                       {"key": KEY, "lat": 50.85, "lng": 4.35, "accuracy_m": 4, "timestamp": int(time.time())})
        self.assertTrue(json.loads(body)["in_zone"])
        status, _, body = self.request("GET", "/api/v1/wardrive")
        self.assertEqual((status, json.loads(body)["data"]), (200, {"ok": False}))
        self.assertIn("post", openapi()["paths"]["/api/v1/wardrive"])

    def test_the_holder_of_an_individual_key_takes_or_erases_their_measurements(self):
        mine, now = "/api/v1/wardrive/mine", time.time() - 5
        self.request("POST", "/api/v1/wardrive", {"data": [tx(ts=now), tx(ts=now - 60, contact="a1b2c3d4")]}, {"X-API-Key": KEY})
        self.store.add([tx(ts=now, contact="ffffffff")], contributor="mesh", via="custom")
        self.store.open_session("a1" * 32, "alice", None, "BRU", now, {})
        for method in ("GET", "DELETE"):
            self.assertEqual(self.request(method, mine)[0], 401)
            self.assertEqual(self.request(method, mine, headers={"X-API-Key": "mesh"})[0], 403)     # shared: proves nothing
        status, headers, body = self.request("GET", mine, headers={"X-API-Key": KEY})
        self.assertEqual((status, headers["Cache-Control"]), (200, "no-store"))
        copy = json.loads(body)
        self.assertEqual((len(copy["data"]), len(copy["sessions"])), (2, 1))
        self.assertNotIn("wire_key", body.decode())
        other = WD.WardriveStore(self.store.path.with_name("copy.db"))
        self.addCleanup(other.close)
        self.assertEqual(other.add(copy["data"], contributor="alice", via="import")["accepted"], 2)
        status, _, body = self.request("DELETE", mine, headers={"X-API-Key": KEY})
        self.assertEqual((status, json.loads(body)), (200, {"erased": {"samples": 2, "sessions": 1}}))
        self.assertEqual(self.store.stats()["samples"], {"TX": 1})
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM hears WHERE sample_id NOT IN (SELECT id FROM samples)").fetchone()[0], 0)
        self.assertEqual(set(openapi()["paths"][mine]), {"get", "delete"})


class TestModelCheck(unittest.TestCase):
    """Pings drawn from the coverage model itself with a known street offset: the fit finds it."""
    MODEL = {"mu": 0.0, "beta": -35.0, "xbar": 0.5, "c": -10.0, "tau": 5.0, "block_a0": -3.0, "block_a1": 1.0,
             "nu": 4.0, "sigma_tx": 3.0}

    def setUp(self):
        rng = random.Random(7)
        self.center = (50.85, 4.35)
        self.nodes = {f"{k:02x}" + "0" * 62: (50.85 + rng.uniform(-0.08, 0.08), 4.35 + rng.uniform(-0.12, 0.12),
                                              rng.gauss(0, 2), rng.gauss(0, 2), f"R{k}") for k in range(0, 250, 25)}
        self.reach = Reach(self.MODEL, {pk: list(n[:4]) for pk, n in self.nodes.items()}, set(self.nodes), self.center,
                           sigma_db=self.MODEL["sigma_tx"], table={"street": (-20.0, 1.5, 6.0)})
        self.rng = rng

    def pings(self, true_db, n):
        out, m = [], self.MODEL
        for k in range(n):
            if k % 50 == 0:
                delta = self.rng.gauss(0, math.hypot(3.0, 6.0))
            lat, lon = 50.85 + self.rng.uniform(-0.1, 0.1), 4.35 + self.rng.uniform(-0.15, 0.15)
            e = true_db + delta
            heard = []
            for pk, (vlat, vlon, t, r, _) in self.nodes.items():
                d = max(0.05, self.reach.P and math.hypot(*(a - b for a, b in zip(self.reach.P.xy(lat, lon), self.reach.P.xy(vlat, vlon)))))
                s = self.rng.gauss(0, m["tau"])
                if self.rng.random() < p_open(m, d) and min(mean_snr(m, d, e, r), mean_snr(m, d, t, e)) + s > m["c"]:
                    heard.append({"kind": "echo", "hop": pk[:2], "snr": round(mean_snr(m, d, t, e) + s, 2)})
            out.append({"type": "TX", "lat": lat, "lon": lon, "ts": int(NOW) - 86400 * (k // 50 % 6) + k, "ok": int(bool(heard)),
                        "contributor": "sim", "contact": f"{k // 50:08X}", "external_antenna": 0, "radio_freq": None,
                        "hears": heard})
        return out

    def evaluate(self, samples, served=None, live=None, **cfg):
        return WD.evaluate(samples, served=served, live=live, model=self.MODEL, reach=self.reach, nodes=self.nodes, base_db=-20.0, spread_db=6.0,
                           center=self.center, radius_km=15, band=(869.618, 62.5, 8), now=NOW, cfg=cfg)

    def test_fit_recovers_the_offset_and_applies_it(self):
        out = self.evaluate(self.pings(-27.0, 600))
        cal = out["calibration"]
        self.assertTrue(out["ok"])
        self.assertAlmostEqual(cal["fitted_offset_db"], -27.0, delta=2.5)
        self.assertTrue(cal["applied"], cal)
        self.assertEqual(cal["offset_db"], cal["fitted_offset_db"])
        cv = out["scores"]["cross_validated"]
        self.assertLess(cv["calibrated"]["log_loss"], cv["model"]["log_loss"])
        self.assertGreater(out["scores"]["model"]["predicted"], out["scores"]["model"]["observed"])   # -20 dB was too kind
        # published cells carry no time and no contributor
        self.assertEqual(out["cells"]["columns"], ["lat", "lon", "pings", "answered", "p_model", "p_calibrated"])
        self.assertTrue(all(len(r) == 6 for r in out["cells"]["rows"]))
        self.assertNotIn("sim", json.dumps(out))
        # every echo resolves to its repeater; the truncated bias stays near zero, the raw median does not
        snr = out["snr"]
        self.assertEqual(snr["hearings"]["resolved"], snr["hearings"]["hearings"])
        self.assertLess(abs(snr["down_bias_db"]), abs(snr["down_raw_db"]))

    def test_the_model_and_its_correction_are_scored_on_the_same_handheld_pings(self):
        pings = self.pings(-20.0, 300)
        for s in pings[::3]:
            s["external_antenna"] = 1
        out = self.evaluate(pings)
        sc = out["scores"]
        n = out["tx"]["n"] - out["tx"]["external_antenna"]
        self.assertEqual([r["n"] for r in (sc["model"], sc["fitted_in_sample"], sc["cross_validated"]["model"], sc["cross_validated"]["calibrated"])], [n] * 4)
        self.assertEqual(sc["model"]["observed"], sc["fitted_in_sample"]["observed"])
        self.assertEqual(sum(b["n"] for b in out["reliability"]["model"]), n)

    def test_the_bias_of_truncated_hearings_never_claims_more_than_it_knows(self):
        tau, floor = 5.776, lambda n: 1 / math.sqrt(n / 5.776 ** 2 + 1 / 36)
        b, se = WD._truncated_bias([(5.0 + k % 5, -40.0) for k in range(50)], tau)        # nothing cut off
        self.assertAlmostEqual(b, 6.8, delta=0.3)
        self.assertGreaterEqual(se, round(floor(50), 1))
        b, se = WD._truncated_bias([(30.0, -40.0)] * 60, tau)                              # beyond the former limit of 25
        self.assertGreater(b, 28)
        self.assertGreaterEqual(se, round(floor(60), 1))
        # everything heard sits just above the threshold, far above any likely bias: only a bound
        b, se = WD._truncated_bias([(20.6, 20.0)] * 22, tau)
        self.assertLess(b, 10)
        self.assertIsNone(se)
        self.assertEqual(WD._bound((b, se), (None, None)), {"bound": True})
        self.assertEqual(WD._bound((1.0, 0.5), (None, None)), {})
        for x in (0.0, 5.0, 29.9):
            self.assertAlmostEqual(WD._log_sf(x), math.log(0.5 * math.erfc(x / math.sqrt(2))))
        self.assertAlmostEqual(WD._log_sf(30.0), math.log(0.5 * math.erfc(30 / math.sqrt(2))), places=6)
        self.assertLess(WD._log_sf(100.0), WD._log_sf(50.0))

    def test_a_correction_switches_only_beyond_its_own_error(self):
        rng = random.Random(42)
        plain = [(rng.random() < 0.5, 0.5, 1.0) for _ in range(200)]
        groups = list(range(200))
        tilt = lambda s: [(y, 0.5 + (s if y else -s) + rng.uniform(-0.35, 0.35), w) for y, _, w in plain]
        near, state, seen = [tilt(s) for s in (0.05, 0.03) * 10], True, set()
        for other in near:                              # some score better, some worse, all within one error
            on, d = WD._switch(plain, other, groups, state)
            if abs(d["gain"]) <= d["se"]:
                seen.add(d["gain"] > 0)
                self.assertEqual((on, WD._switch(plain, other, groups, False)[0]), (True, False))
        self.assertEqual(seen, {True, False})
        self.assertTrue(WD._switch(plain, tilt(0.15), groups, False)[0])
        self.assertFalse(WD._switch(plain, tilt(-0.15), groups, True)[0])
        one, many = (WD._switch(plain, near[0], g, None)[1]["se"] for g in (groups, [k // 10 for k in groups]))
        self.assertNotEqual(one, many)

    def test_the_served_offset_stays_until_the_pings_contradict_it(self):
        samples = self.pings(-19.0, 300)
        plain = self.evaluate(samples)
        d = plain["served"]["shift"]
        self.assertLessEqual(abs(d["gain"]), d["se"])                 # these pings decide nothing
        for on in (True, False):
            out = self.evaluate(samples, served={"shift": {"on": on, "since": 5}})
            self.assertEqual((out["calibration"]["applied"], out["served"]["shift"]["since"]), (on, 5))
        self.assertEqual(sum(b["n"] for b in plain["snr"]["by_distance"]), plain["snr"]["n_down"])

    def test_one_source_cannot_steer_the_fit(self):
        honest = self.pings(-20.0, 600)
        fake = [{**p, "ok": 0, "hears": [], "contact": "BADBAD00", "ts": int(NOW) - 3600 + k}
                for k, p in enumerate(self.pings(-20.0, 500))]
        clean = self.evaluate(honest)["calibration"]["fitted_offset_db"]
        capped = self.evaluate(honest + fake)["calibration"]["fitted_offset_db"]
        uncapped = self.evaluate(honest + fake, max_per_day=1e9)["calibration"]["fitted_offset_db"]
        self.assertLess(abs(capped - clean), 1.5)
        self.assertGreater(abs(uncapped - clean), 2 * abs(capped - clean))

    def test_few_pings_are_reported_not_applied(self):
        out = self.evaluate(self.pings(-27.0, 30))
        self.assertFalse(out["calibration"]["applied"])
        self.assertEqual(out["calibration"]["reason"], "too-few-pings")
        self.assertEqual(out["calibration"]["offset_db"], -20.0)

    def test_discovery_probes_count_as_pings(self):
        """MeshMapper's discovery mode: one DISC item per repeater that answered, or one with no
        repeater when nobody did. Each discovery is one ping, and the map gets its cells."""
        tx = self.pings(-27.0, 300)
        for i, p in enumerate(tx):
            p["ts"] += 9 * i                 # a discovery takes a few seconds: never two in one
        disc, k = [], 0
        for p in tx:
            answers = [{"kind": "disc", "hop": h["hop"], "pubkey": None, "snr": h["snr"]} for h in p["hears"]] or [None]
            for a in answers:
                k += 1
                disc.append({**p, "id": k, "type": "DISC", "ok": int(a is not None), "hears": [a] if a else []})
        a, b = self.evaluate(tx, apply=False), self.evaluate(disc, apply=False)
        self.assertEqual(b["tx"]["kinds"], {"TX": 0, "DISC": len(tx)})
        self.assertEqual((b["tx"]["n"], b["tx"]["success"]), (a["tx"]["n"], a["tx"]["success"]))
        self.assertEqual(b["cells"]["rows"], a["cells"]["rows"])
        self.assertAlmostEqual(b["calibration"]["fitted_offset_db"], a["calibration"]["fitted_offset_db"], delta=1e-9)
        self.assertGreater(len(disc), len(tx))
        # two discoveries a minute apart at the same place stay two pings
        two = [{**disc[0], "id": 1}, {**disc[0], "id": 2, "ts": disc[0]["ts"] + 60}]
        self.assertEqual(len(WD.probes(two)), 2)

    def test_success_only_uploads_are_left_out(self):
        # a discovery every 37 s; "silent" never uploads the ones nobody answered (one in three),
        # "honest" uploads them as failures: only the honest day can count as outcomes
        base = {"type": "DISC", "lat": 50.85, "lon": 4.35, "contact": None, "hears": []}
        day = 86400 * 20800
        honest = [{**base, "id": k, "contributor": "honest", "ts": day + 37 * k, "ok": int(k % 3 != 0)} for k in range(30)]
        silent = [{**base, "id": 100 + k, "contributor": "silent", "ts": day + 37 * k, "ok": 1} for k in range(30) if k % 3]
        steady = [{**base, "id": 200 + k, "contributor": "steady", "ts": day + 37 * k, "ok": 1} for k in range(30)]
        self.assertEqual(WD.success_only(WD.probes(honest + steady)), set())
        counts = {}
        kept = WD.probes(honest + silent + steady, counts=counts)
        self.assertEqual({g["contributor"] for g in kept}, {"honest", "steady"})     # all answered, no hole: kept
        self.assertEqual(counts["success_only"], len(silent))

    def test_a_repeater_gone_since_does_not_vouch_for_the_map(self):
        # half the repeaters have left: the map no longer draws them, and the pings only they
        # answered are failures of today's mesh, not proof that the map is too pessimistic
        pings = self.pings(-20.0, 600)
        stay = sorted(self.nodes)[::2]
        self.nodes = {pk: self.nodes[pk] for pk in stay}
        self.reach = Reach(self.MODEL, {pk: list(n[:4]) for pk, n in self.nodes.items()}, set(stay), self.center,
                           sigma_db=self.MODEL["sigma_tx"], table={"street": (-20.0, 1.5, 6.0)})
        live = {*stay, "ee" + "0" * 62}                       # a live repeater without a position still answers
        pings[0].update(ok=1, hears=[{"kind": "echo", "hop": "EE", "snr": 1.0}])
        pings[1].update(ok=1, hears=[{"kind": "disc", "hop": None, "pubkey": "ff" + "0" * 62, "snr": 1.0}])
        self.assertFalse(WD.answer_gone(pings[0], live, {"ee"}))
        self.assertTrue(WD.answer_gone(pings[1], live, {"ee"}))
        before, after = self.evaluate(pings), self.evaluate(pings, live=live)
        self.assertGreater(before["calibration"]["fitted_offset_db"], -15.0)
        self.assertAlmostEqual(after["calibration"]["fitted_offset_db"], -20.0, delta=2.5)
        self.assertLess(after["scores"]["model"]["log_loss"], before["scores"]["model"]["log_loss"])
        self.assertGreater(after["tx"]["answer_gone"], 0)
        self.assertEqual((after["tx"]["success"], [r[:4] for r in after["cells"]["rows"]]),
                         (before["tx"]["success"], [r[:4] for r in before["cells"]["rows"]]))

    def test_filters(self):
        samples = self.pings(-20.0, 10)
        samples[0]["lat"] = 52.0                              # far outside the region
        samples[1]["radio_freq"] = "910.525,62.5,7,5"          # another radio profile
        out = self.evaluate(samples, apply=False)
        self.assertEqual((out["counts"]["outside"], out["counts"]["other_profile"]), (1, 1))
        self.assertEqual(out["tx"]["n"], 8)

    def test_location_training_samples_do_not_contribute_to_coverage_scores(self):
        samples = self.pings(-20.0, 10)
        excluded = {samples[0]["ts"], samples[1]["ts"]}
        out = WD.evaluate(samples, model=self.MODEL, reach=self.reach, nodes=self.nodes, base_db=-20.0,
                          spread_db=6.0, center=self.center, radius_km=15, band=(869.618, 62.5, 8),
                          now=NOW, cfg={"apply": False}, exclude=lambda s: s["ts"] in excluded)
        self.assertEqual(out["counts"]["location_training_excluded"], 2)
        self.assertEqual(out["tx"]["n"], 8)


if __name__ == "__main__":
    unittest.main()


class TestSurvey(unittest.TestCase):
    """Where to measure next: unmeasured squares by residents x p (1 - p), spaced apart."""

    def survey(self, measured=(), **kw):
        from types import SimpleNamespace
        from meshinsight.coverage import GRID_NODATA, encode_grid
        from meshinsight.planner import Proj
        P = Proj(50.0, 4.0)
        # a 4 x 4 grid of 5 km cells: P = 0.5 in the west half, 0.96 in the east, no data in the north row
        raw = bytes([GRID_NODATA] * 4 + [125, 125, 240, 240] * 3)
        (south, west), (north, east) = P.ll(-10, -10), P.ll(10, 10)
        grid = {"size": 4, "bounds": [[south, west], [north, east]], **encode_grid(raw, 4)}
        at = lambda x, y, n: (*P.ll(x, y), float(n))
        people = [at(-7, -7, 1000), at(-6, -7, 900), at(-7, 2, 100),      # where the model hesitates
                  at(7, -7, 5000), at(7, 8, 9999)]                        # nearly sure, and outside the map
        return WD.survey(grid, SimpleNamespace(points=people), measured, P, lambda lat, lon: "be-x", **kw), P

    def test_targets_are_where_people_live_and_the_model_hesitates(self):
        out, P = self.survey()
        self.assertEqual((out["residents"], out["squares"], out["measured_squares"], out["measured_share"]), (7000, 4, 0, 0.0))
        # 1000 x 0.25 beats 5000 x 0.96 x 0.04; the neighbour 1 km away is skipped, the far small one kept
        self.assertEqual([t[2:] for t in out["targets"]], [[1000, 0.5, "be-x"], [5000, 0.96, "be-x"], [100, 0.5, "be-x"]])
        self.assertLess(haversine_m(out["targets"][0][:2], P.ll(-7, -7)), 5)

    def test_every_province_gets_targets_before_the_densest_takes_the_rest(self):
        from types import SimpleNamespace
        from meshinsight.coverage import encode_grid
        P = Proj(50.0, 4.0)
        (south, west), (north, east) = P.ll(-20, -20), P.ll(20, 20)
        grid = {"size": 4, "bounds": [[south, west], [north, east]], **encode_grid(bytes([125] * 16), 4)}
        dense = [(*P.ll(-19 + 3 * a, -19 + 3 * b), 9000.0) for a in range(6) for b in range(12)]
        sparse = [(*P.ll(5 + 4 * a, 0), 50.0) for a in range(3)]
        area = lambda lat, lon: None if P.xy(lat, lon)[1] > 13 else "be-a" if P.xy(lat, lon)[0] < 0 else "be-b"
        out = WD.survey(grid, SimpleNamespace(points=dense + sparse), [[*P.ll(5, 0), 1, 1, .5, .5]], P, area, top=10)
        got = [t[4] for t in out["targets"]]
        self.assertEqual((len(got), got.count("be-b")), (10, 2))
        self.assertEqual(out["by_province"]["be-b"], {"residents": 150, "measured_squares": 1, "measured_share": 0.3333, "targets": 2})
        self.assertNotIn(None, out["by_province"])

    def test_a_measured_square_leaves_the_list_and_counts_its_residents(self):
        out, P = self.survey(measured=[[*P_LL(-7, -7), 3, 2, 0.5, 0.5]])
        self.assertEqual((out["measured_squares"], out["measured_share"]), (1, round(1000 / 7000, 4)))
        self.assertEqual(out["targets"][0][2], 900)

    def test_pings_that_confirm_the_assumed_street_offset_narrow_its_error(self):
        from meshinsight.analysis import street_offset_error
        self.assertEqual(street_offset_error(None), (4.0, "assumed"))
        self.assertEqual(street_offset_error({"applied": True, "se_db": 1.18, "shift_db": 3.8}), (1.18, "fitted"))
        # fitted and left aside: the assumed offset is off by the shift, known to its error
        se, basis = street_offset_error({"applied": False, "se_db": 1.61, "shift_db": 1.34, "reason": "no-gain"})
        self.assertEqual((round(se, 2), basis), (2.09, "checked"))
        # a fit that says less than the assumption, or none (too few pings), leaves the assumption
        self.assertEqual(street_offset_error({"applied": False, "se_db": 3.0, "shift_db": 5.0}), (4.0, "assumed"))
        self.assertEqual(street_offset_error({"applied": False, "reason": "too-few", "se_db": None, "shift_db": None}), (4.0, "assumed"))

    def test_an_instance_that_takes_uploads_publishes_the_survey_before_the_first_ping(self):
        from meshinsight.analysis import Analyzer
        from tests.test_scenarios import T_END, cfg, make_store
        st = make_store(":memory:")
        self.addCleanup(st.close)
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        rep = Analyzer(st, {**cfg(), "wardrive_db": str(Path(work.name) / "wardrive.db")}, now=T_END).run()
        self.assertFalse(rep["wardrive"]["ok"])
        survey = rep["wardrive"]["survey"]
        self.assertEqual((survey["measured_squares"], survey["measured_share"]), (0, 0.0))
        self.assertTrue(survey["targets"])
        coverage = next(p for p in rep["score"]["pillars"] if p["key"] == "coverage")
        self.assertEqual(coverage["inputs"]["field_measured_share"], 0.0)
        # no ping yet: the street offset is an assumption, and the range says what its error allows
        self.assertEqual(coverage["inputs"]["street_offset_se_db"], 4.0)
        self.assertLess(coverage["ci"][0], coverage["value"])
        self.assertLess(coverage["value"], coverage["ci"][1])
        self.assertLessEqual(rep["score"]["ci"][0], rep["score"]["value"])
        self.assertNotIn("survey", Analyzer(st, cfg(), now=T_END).run()["wardrive"])     # no uploads taken: no plan

    def test_a_shifted_grid_moves_every_cell_on_the_logit_scale_and_keeps_the_ends(self):
        from meshinsight.coverage import GRID_NODATA, shift_grid
        raw = bytes([0, 25, 125, 225, 250, GRID_NODATA])
        up, down = shift_grid(raw, 1.0), shift_grid(raw, -1.0)
        self.assertEqual((up[0], up[4], up[5]), (0, 250, GRID_NODATA))
        self.assertEqual(up[2], round(250 / (1 + math.exp(-1.0))))
        self.assertTrue(all(d < r < u for d, r, u in zip(down[1:4], raw[1:4], up[1:4])))
        self.assertEqual(shift_grid(raw, 0.0), raw)

    def test_the_mask_leaves_out_residents_outside_the_border(self):
        everyone, _ = self.survey()
        west, _ = self.survey(mask=bytes([1, 1, 0, 0] * 4))
        self.assertEqual((everyone["residents"], west["residents"]), (7000, 2000))

    def test_no_resident_on_the_map_gives_no_survey(self):
        from types import SimpleNamespace
        from meshinsight.coverage import encode_grid
        from meshinsight.planner import Proj
        grid = {"size": 1, "bounds": [[0.0, 0.0], [1.0, 1.0]], **encode_grid(bytes([100]), 1)}
        self.assertIsNone(WD.survey(grid, SimpleNamespace(points=[(50.0, 4.0, 10.0)]), (), Proj(50.0, 4.0)))


def P_LL(x, y):
    from meshinsight.planner import Proj
    return Proj(50.0, 4.0).ll(x, y)


def haversine_m(a, b):
    from meshinsight.geo import haversine_km
    return 1000 * haversine_km(a[0], a[1], b[0], b[1])
