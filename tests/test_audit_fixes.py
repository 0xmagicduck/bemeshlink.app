"""Regressions from the December 2026 audit: the RF pillar and the radio fit's warm starts,
regional instances, trace packets, pruning, region names, the health route, HTML escaping and
the backup of regional state."""
import contextlib
import importlib.util
import io
import json
import os
import re
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from tests import nokey  # noqa: F401
from meshinsight import radio as RM
from meshinsight import summary as SUM
from meshinsight.analysis import Analyzer, persist
from meshinsight.api import Snapshot, serve
from meshinsight.decoder import decode
from meshinsight.directory import publish
from meshinsight.mcp import serve_stdio
from meshinsight.store import Store
from tests.test_scenarios import OBS_ID, PK, T_END, cfg, make_store

ROOT = Path(__file__).resolve().parent.parent
WEB_JS = ROOT / "meshinsight" / "web" / "js"


def temp_db(test):
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    test.addCleanup(lambda: [os.path.exists(p) and os.remove(p) for p in (path, path + "-wal", path + "-shm")])
    return path


def trace_hex(hops, snrs, tag=0x1234):
    """A TRACE packet that went through len(snrs) of the listed 1-byte hops."""
    payload = tag.to_bytes(4, "little") + (7).to_bytes(4, "little") + bytes([0]) + b"".join(bytes.fromhex(h) for h in hops)
    path = bytes((round(s * 4) & 0xFF) for s in snrs)
    return (bytes([0x02 | (9 << 2), len(snrs)]) + path + payload).hex()


class TestRfPillar(unittest.TestCase):
    """The RF score is the link probability at 5 km, which the counted attempts pin down, not
    Phi(open-path margin / fading), which moved with the fit's position along its ridge."""

    MODEL = {"ok": True, "mu": -40.0, "beta": -30.0, "xbar": 1.3, "c": -12.0, "tau": 9.0, "omega": 4.0,
             "block_a0": -1.0, "block_a1": 1.0, "tx": {"a": 4.0, "b": -2.0, "c": 1.0},
             "tx_measured": {"a": 3, "b": 1, "c": 0}}

    def analyzer(self, model):
        an = Analyzer.__new__(Analyzer)
        an.radio = {"model": model}
        an.region_relays = {"a", "b", "c"}
        an._rf_past = (0.0, None)           # a first run: no past environment
        return an

    def test_score_is_the_link_probability_of_the_weighted_median_repeater(self):
        an = self.analyzer(dict(self.MODEL))
        margins, to_score = an._rf_inputs()
        self.assertEqual(set(margins), {"a", "b"}, "only repeaters with measured links")
        importance = {"a": 3.0, "b": 1.0}
        expected = 100.0 * RM.p_link(self.MODEL, 5.0, self.MODEL["tx"]["a"])
        self.assertAlmostEqual(an.rf_score(margins, importance, to_score), expected, places=6)

    def test_same_link_probability_gives_the_same_score_wherever_the_ridge_puts_the_margin(self):
        blocked = dict(self.MODEL, block_a0=2.0, block_a1=0.5)
        target = RM.p_link(blocked, 5.0, blocked["tx"]["a"])
        # an open-link model (no blockage) with the margin that gives the same link probability
        lo, hi = -60.0, 30.0
        for _ in range(80):
            mid = (lo + hi) / 2
            if RM.t4_cdf(mid / blocked["tau"]) < target:
                lo = mid
            else:
                hi = mid
        open_model = dict(blocked, block_a0=None, block_a1=None, mu=blocked["mu"] + lo - (
            RM.mean_snr(blocked, 5.0, blocked["tx"]["a"]) - blocked["c"]))
        scores, margins = [], []
        for model in (blocked, open_model):
            an = self.analyzer(model)
            m, to_score = an._rf_inputs()
            margins.append(m["a"])
            scores.append(an.rf_score({"a": m["a"]}, {"a": 1.0}, to_score))
        self.assertGreater(abs(margins[0] - margins[1]), 5.0, "the two fits disagree on the margin")
        self.assertAlmostEqual(scores[0], scores[1], places=3)

    def test_scenario_reports_the_new_method(self):
        path = temp_db(self)
        st = make_store(path)
        self.addCleanup(st.close)
        rep = Analyzer(st, cfg(), now=T_END).run()
        rf = next(p for p in rep["score"]["pillars"] if p["key"] == "rf")
        self.assertEqual(rf["inputs"]["method"], "link-probability")
        self.assertEqual(rep["score"]["method"], "hierarchical-evidence")   # the composite's method (health.py)
        self.assertTrue(0.0 <= rf["value"] <= 100.0)


class TestEmptyRegion(unittest.TestCase):
    def test_a_region_without_repeaters_in_service_has_no_liveness_score(self):
        """Regional instances now see every reception: a province whose only repeater is retired
        got a liveness of 0 and a score of 0 instead of an unavailable score."""
        path = temp_db(self)
        st = make_store(path)
        self.addCleanup(st.close)
        c = cfg()
        c["region"].update({"lat": 49.68, "lon": 5.81, "radius_km": 5.0})   # far from every node
        rep = Analyzer(st, c, now=T_END).run()
        liveness = next(p for p in rep["score"]["pillars"] if p["key"] == "liveness")
        self.assertIsNone(liveness["value"])
        self.assertIsNone(rep["score"]["value"])


class TestRegionalMemoryRebuild(unittest.TestCase):
    def test_a_regional_state_database_rebuilds_its_link_memory_from_the_collector(self):
        """Each regional instance keeps its own link memory: it must be recountable from the shared
        observations, as analyze reads them, or a young instance resolves ambiguous hops worse."""
        from unittest import mock
        from meshinsight import cli
        collector = temp_db(self)
        make_store(collector).close()
        state = temp_db(self)
        out = io.StringIO()
        with mock.patch("time.time", return_value=T_END), mock.patch("sys.stdout", out):
            cli.main(["--db", state, "memory-rebuild", "--days", "1", "--region-code", "be-bru",
                      "--observations-db", collector])
        result = json.loads(out.getvalue())
        self.assertGreater(result["days"][0]["packets"], 0)
        self.assertGreater(result["pairs"], 0)


class TestRadioAnchor(unittest.TestCase):
    """Warm starts come from the day's cold fit, not from the previous run."""

    def test_cold_fit_anchors_later_runs_until_it_is_a_day_old(self):
        path = temp_db(self)
        st = make_store(path)
        self.addCleanup(st.close)
        first = Analyzer(st, cfg(), now=T_END)
        rep = first.run()
        self.assertFalse(first.radio["model"]["warm_start"])
        anchor = first.persist_out["radio_anchor"]
        self.assertEqual(anchor["t"], T_END)
        self.assertNotIn("radio_fit", first.persist_out, "runs no longer chain their own state")
        persist(st, first, rep)
        second = Analyzer(st, cfg(), now=T_END + 900)
        rep = second.run()
        self.assertTrue(second.radio["model"]["warm_start"])
        self.assertNotIn("radio_anchor", second.persist_out, "a warm run keeps the anchor")
        persist(st, second, rep)
        self.assertEqual(st.get_state("radio_anchor")["t"], T_END)
        st.put_state("radio_anchor", {**anchor, "t": T_END + 900 - Analyzer.RADIO_ANCHOR_S - 1})
        third = Analyzer(st, cfg(), now=T_END + 900)
        third.run()
        self.assertFalse(third.radio["model"]["warm_start"], "a stale anchor gives a cold start")
        self.assertEqual(third.persist_out["radio_anchor"]["t"], T_END + 900)
        self.assertEqual(len(third.persist_out["radio_anchor"]["exponents"]), 2)
        self.assertNotIn("exponent_range", third.radio["model"], "two days say nothing of the spread")
        week = [[T_END - 86400 * k, 2.0 + k / 10] for k in range(1, 8)]
        st.put_state("radio_anchor", {**anchor, "t": T_END + 900 - Analyzer.RADIO_ANCHOR_S - 1, "exponents": week})
        with mock.patch.object(RM, "fit", return_value={**third.radio["model"], "path_loss_exponent": 3.1}):
            fourth = Analyzer(st, cfg(), now=T_END + 900)
            fourth.radio_links = lambda: {k: v for k, v in third.radio.items() if k != "model"}
            fourth.radio_model()
        self.assertEqual(fourth.radio["model"]["exponent_range"], [2.1, 3.1])

    def test_handheld_range_uses_the_offset_the_map_serves(self):
        path = temp_db(self)
        st = make_store(path)
        self.addCleanup(st.close)
        an = Analyzer(st, cfg(), now=T_END)
        an.run()
        m = an.radio["model"]
        pk = next(k for k in an.region_relays if m["tx_measured"].get(k))
        an.wardrive = {"calibration": {"applied": True, "offset_db": -12.0}}
        self.assertEqual(an._tx_ranges()[pk]["handheld50_km"], round(RM.range_km(m, m["tx"][pk], -12.0), 2))
        m["tx"][pk] = -80.0                 # not even next to it: no range, rather than one of 0 km
        self.assertEqual(set(an._tx_ranges()[pk].values()), {None})
        an.region_relays = an.region_relays - {pk}      # beyond the region it is measured as well, and shown
        self.assertIn(pk, an._tx_ranges())

    def test_an_unfinished_fit_never_anchors(self):
        path = temp_db(self)
        st = make_store(path)
        self.addCleanup(st.close)
        an = Analyzer(st, cfg(), now=T_END)
        an.radio_links = lambda: {"links": [], "c": -10.0}
        with mock.patch.object(RM, "fit", return_value={"ok": True, "converged": False, "iterations": 803, "last_change": 4.6,
                                                        "warm_start": False}), contextlib.redirect_stderr(io.StringIO()) as err:
            an.radio_model()
        self.assertNotIn("radio_anchor", an.persist_out)
        self.assertIn("without converging", err.getvalue())


class TestWorkingLinkPrediction(unittest.TestCase):
    MODEL = {"ok": True, "mu": -49.5, "beta": -34.5, "xbar": 1.46, "c": -12.7, "tau": 11.5,
             "tx": {}, "rx": {}, "eta": {("m", "n"): (-20.0, 2.0, 0.0)}}

    def test_a_link_known_to_carry_packets_is_predicted_above_the_threshold(self):
        values = [RM.predict_link(self.MODEL, "a", "b", d, works=True) for d in (1, 5.4, 20, 60, 150)]
        self.assertTrue(all(v > self.MODEL["c"] for v in values))
        self.assertEqual(values, sorted(values, reverse=True), "still weaker with distance")
        self.assertLess(RM.predict_link(self.MODEL, "a", "b", 5.4), self.MODEL["c"] - 10)

    def test_a_measured_link_keeps_its_posterior(self):
        self.assertEqual(RM.predict_link(self.MODEL, "m", "n", 5.0, works=True), -20.0)


class TestRegionalNames(unittest.TestCase):
    def test_french_place_names_take_the_right_preposition(self):
        cases = {"Bruxelles": "de Bruxelles", "Belgique": "de Belgique", "Brabant flamand": "du Brabant flamand",
                 "Anvers": "d’Anvers", "Hainaut": "du Hainaut", "Limbourg": "du Limbourg", "Liège": "de Liège"}
        for name, expected in cases.items():
            self.assertEqual(SUM._of_fr(name), expected)

    def test_summary_uses_the_configured_french_name(self):
        report = {"meta": {"region": {"name": "Flemish Brabant", "name_fr": "Brabant flamand"},
                           "computed_at": 100, "last_reception": 100}, "nodes": [], "insights": []}
        out = SUM.build(report)
        self.assertIn("Le réseau du Brabant flamand", out["sentence_fr"])
        self.assertIn("The Flemish Brabant mesh", out["sentence"])
        report["meta"]["region"] = {"name": "Brussels"}
        self.assertIn("Le réseau de Bruxelles", SUM.build(report)["sentence_fr"])

    def test_mcp_tools_name_the_instance_region(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            path.write_text(json.dumps({"meta": {"region": {"name": "Flemish Brabant", "code": "be-vbr"},
                                                 "computed_at": 1, "generated": 1}}), encoding="utf-8")
            req = [{"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
                   {"id": 2, "method": "tools/list"}]
            out = io.StringIO()
            serve_stdio(Snapshot(path), io.StringIO("\n".join(json.dumps({"jsonrpc": "2.0", **r}) for r in req) + "\n"), out)
            tools = json.loads(out.getvalue().splitlines()[1])["result"]["tools"]
        text = " ".join(t["description"] for t in tools)
        self.assertIn("reach the Flemish Brabant main mesh", text)
        self.assertNotIn("Brussels", text)
        self.assertNotIn("{region}", text)

    def test_directory_states_the_brussels_radius(self):
        with tempfile.TemporaryDirectory() as tmp:
            publish(Path(tmp))
            fr = (Path(tmp) / "belgium.html").read_text(encoding="utf-8")
            en = (Path(tmp) / "belgium.en.html").read_text(encoding="utf-8")
        self.assertIn("rayon radio de 18 km", fr)
        self.assertIn("18 km radio radius", en)


class TestHealthRoute(unittest.TestCase):
    def request_health(self, age, max_age=None):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            now = time.time()
            path.write_text(json.dumps({"meta": {"region": {"name": "Brussels"}, "computed_at": now - age,
                                                 "generated": now, "last_reception": now}}), encoding="utf-8")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            overrides = {"MESHINSIGHT_REGIONAL_HEALTH_MAX_AGE_SECONDS": str(max_age or 3600)}
            with patch.dict("os.environ", overrides):
                threading.Thread(target=serve, args=(Snapshot(path), "127.0.0.1", port),
                                 kwargs={"public_origin": "https://example.test"}, daemon=True).start()
                for _ in range(100):
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2) as response:
                            return response.status, json.load(response)
                    except urllib.error.HTTPError as error:
                        with error:
                            return error.code, json.load(error)
                    except OSError:
                        time.sleep(0.05)
            self.fail("API did not start")

    def test_health_route_answers_for_a_region_without_code(self):
        status, body = self.request_health(age=0)
        self.assertEqual(status, 200)
        self.assertEqual(body["region"], "Brussels")

    def test_doks_regional_health_reports_real_age_with_a_longer_limit(self):
        for age, limit, expected in ((5400, None, 503), (5400, 10800, 200), (10900, 10800, 503)):
            with self.subTest(age=age, limit=limit):
                status, body = self.request_health(age, limit)
                self.assertEqual(status, expected)
                self.assertAlmostEqual(body["analysis_age_seconds"], age, delta=2)
                self.assertEqual(body["max_analysis_age_seconds"], limit or 3600)


class TestTracePackets(unittest.TestCase):
    """A trace hash covers its path length, so every copy of it was sent by the same repeater."""

    @classmethod
    def setUpClass(cls):
        fd, cls.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        cls.store = make_store(cls.path)
        cls.hops = [PK[k][:2] for k in "BCD"]
        cls.raw = trace_hex(cls.hops, [6.0, 4.5])            # two hops done: sent by C
        cls.ts = T_END - 600
        for i, obs in enumerate(("O1", "O3")):
            cls.store.ingest(cls.raw, OBS_ID[obs], cls.ts + i, 3.0, -100, "test")
        cls.store.commit()
        cls.hash = decode(cls.raw).hash
        cls.an = Analyzer(cls.store, cfg(), now=T_END)
        cls.an.run()

    @classmethod
    def tearDownClass(cls):
        cls.store.close()
        for p in (cls.path, cls.path + "-wal", cls.path + "-shm"):
            if os.path.exists(p):
                os.remove(p)

    def test_receptions_are_heard_from_the_last_repeater(self):
        p = next(x for x in self.an.packets_file["packets"] if x["h"] == self.hash)
        self.assertEqual(len(p["rx"]), 2)
        for x in p["rx"]:
            self.assertGreaterEqual(x[0], 0, "not the sender")
            self.assertEqual(p["tx"][x[0]][1], self.hops[1])

    def test_the_trace_transmission_counts_as_airtime(self):
        p = self.an.packets[self.hash]
        seconds = self.an.toa(2 + 2 + p["payload_len"])
        self.assertIn((self.ts, seconds), self.an.airtime[PK["C"]])


class TestPrune(unittest.TestCase):
    def test_expired_advert_packets_are_pruned_with_their_advert(self):
        path = temp_db(self)
        st = Store(path, verify_signatures=False)
        self.addCleanup(st.close)
        now = time.time()
        rows = [("old-advert", now - 90 * 86400, 4), ("recent-advert", now - 30 * 86400, 4),
                ("old-message", now - 30 * 86400, 5)]
        st.conn.executemany("INSERT INTO packets(hash, first_seen, payload_type, raw_hex) VALUES (?, ?, ?, '')", rows)
        st.conn.executemany("INSERT INTO adverts(hash, pubkey, first_seen) VALUES (?, 'k', ?)",
                            [(h, t) for h, t, kind in rows if kind == 4])
        st.prune(7)
        left = {r[0] for r in st.conn.execute("SELECT hash FROM packets")}
        self.assertEqual(left, {"recent-advert"})

    def test_a_live_journal_forgets_adverts_nodes_and_observers_too(self):
        st = Store(temp_db(self), verify_signatures=False)
        self.addCleanup(st.close)
        now = time.time()
        for name, t in (("old", now - 20 * 86400), ("new", now - 60)):
            st.conn.execute("INSERT INTO packets(hash, first_seen, payload_type, raw_hex) VALUES (?, ?, 4, '')", (name, t))
            st.conn.execute("INSERT INTO adverts(hash, pubkey, first_seen) VALUES (?, ?, ?)", (name, name, t))
            st.conn.execute("INSERT INTO nodes(pubkey, first_seen, last_advert, source) VALUES (?, ?, ?, 'advert')", (name, t, t))
            st.conn.execute("INSERT INTO observers(id, last_seen) VALUES (?, ?)", (name, t))
            st.conn.execute("INSERT INTO observations(hash, observer, ts, source, ext_id) VALUES (?, ?, ?, 'mqtt', ?)", (name, name, t, name))
        st.prune(1, preserve_latest=True, journal=True)
        for table, column in (("packets", "hash"), ("adverts", "hash"), ("nodes", "pubkey"), ("observers", "id"), ("observations", "hash")):
            self.assertEqual([r[0] for r in st.conn.execute(f"SELECT {column} FROM {table}")], ["new"], table)


class TestCiphertext(unittest.TestCase):
    """What an encrypted packet leaves behind: its sender's key never, its bytes for ``ciphertext_days``."""

    def setUp(self):
        self.store = Store(temp_db(self), verify_signatures=False)
        self.addCleanup(self.store.close)
        self.now = time.time()

    def put(self, kind, body, ts):
        raw = bytes([kind << 2 | 1, 1, 0xAA]) + body        # flood, one hop
        self.store.ingest(raw.hex(), "observer", ts, 1.0, -90.0, "test")
        return decode(raw).hash

    def row(self, h):
        return tuple(self.store.conn.execute("SELECT raw_hex, fields_json, payload_len FROM packets WHERE hash=?", (h,)).fetchone())

    def test_a_login_keeps_no_sender_key(self):
        sender = bytes(range(32))
        h = self.put(7, b"\x55" + sender + b"mac+secret", self.now)
        raw, fields, length = self.row(h)
        self.assertNotIn(sender.hex(), raw + fields)
        self.assertEqual((raw, length), ("1d01aa55", 43))

    def test_a_bogus_early_date_does_not_stall_the_first_passes(self):
        self.put(5, b"\x01" + bytes(20), 1000.0)
        old = self.put(5, b"\x02" + bytes(20), self.now - 40 * 86400)
        self.store.ciphertext_days = 30
        self.assertEqual(self.store.age_ciphertext(self.now), 2)
        self.assertEqual(self.row(old)[0], "")

    def test_old_bytes_go_once_configured_and_the_row_stays(self):
        old, recent = self.now - 40 * 86400, self.now - 3600
        first = self.put(5, b"\x01" + bytes(20), old)
        second = self.put(5, b"\x02" + bytes(20), recent)
        trace = self.put(9, bytes(9) + b"\xaa", old)
        login = self.put(7, b"\x55" + bytes(range(32)) + b"xx", old)
        self.store.conn.execute("UPDATE packets SET raw_hex='1d01aa55ff', fields_json=? WHERE hash=?",
                                (json.dumps({"dest": "55", "ephemeral_pubkey": "ff" * 32}), login))     # as 2.71 stored it
        self.assertEqual(self.store.age_ciphertext(self.now), 0)        # off unless the configuration says so
        self.assertTrue(self.row(first)[0])
        self.store.ciphertext_days = 30
        for _ in range(3):      # ten days a pass
            self.store.age_ciphertext(self.now)
        self.assertEqual([self.row(h)[0] == "" for h in (first, second, trace, login)], [True, False, False, True])
        self.assertEqual(json.loads(self.row(login)[1]), {"dest": "55"})
        self.assertEqual(self.row(first)[2], 21)
        self.assertGreater(float(self.store.get_cursor("ciphertext")), old)
        late = self.put(5, b"\x03" + bytes(20), old)        # a backfill behind the cursor
        self.assertEqual(self.row(late)[0], "")
        self.put(5, b"\x02" + bytes(20), old)
        self.assertEqual(self.row(second)[0], "")


class TestEscaping(unittest.TestCase):
    def test_map_tooltips_escape_node_names(self):
        """Names come from adverts anyone can send: never interpolate one raw into a tooltip."""
        bad = []
        for js in sorted(WEB_JS.glob("*.js")):
            for no, line in enumerate(js.read_text(encoding="utf-8").splitlines(), 1):
                if "bindTooltip(" not in line:
                    continue
                for expr in re.findall(r"\$\{([^{}]*)\}", line):
                    if re.search(r"\.name\b", expr) and not expr.strip().startswith("esc("):
                        bad.append(f"{js.name}:{no}: ${{{expr}}}")
        self.assertEqual(bad, [])


class TestRegionalBackup(unittest.TestCase):
    """spaces.py backup-regions, with boto3 replaced by an in-memory Space."""

    def setUp(self):
        stub = types.ModuleType("boto3")
        stub.client = lambda *a, **k: None
        config = types.ModuleType("botocore.config")
        config.Config = lambda *a, **k: None
        saved = {name: sys.modules.get(name) for name in ("boto3", "botocore", "botocore.config")}
        sys.modules.update({"boto3": stub, "botocore": types.ModuleType("botocore"), "botocore.config": config})
        self.addCleanup(lambda: [sys.modules.pop(n, None) if m is None else sys.modules.__setitem__(n, m)
                                 for n, m in saved.items()])
        spec = importlib.util.spec_from_file_location("spaces_under_test", ROOT / "deploy" / "digitalocean" / "spaces.py")
        self.spaces = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.spaces)

    def test_each_regional_state_goes_to_its_own_durable_prefix(self):
        objects = {}

        class Space:
            def upload_file(self, path, bucket, key, ExtraArgs):
                objects[key] = (Path(path).stat().st_size, ExtraArgs.get("Metadata", {}))

            def head_object(self, Bucket, Key):
                size, meta = objects[Key]
                return {"ContentLength": size, "Metadata": meta}

            def put_object(self, Bucket, Key, Body, ContentType):
                objects[Key] = (len(Body), {})

            def copy(self, source, bucket, key, ExtraArgs):
                objects[key] = (objects[source["Key"]][0], ExtraArgs["Metadata"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for code in ("be-vbr", "be-wal"):
                (root / code / "data").mkdir(parents=True)
                Store(str(root / code / "data" / "state.db")).close()
            self.spaces.backup_regions(Space(), "bucket", root)
            for code in ("be-vbr", "be-wal"):
                self.assertIn(f"current/regions/{code}/mesh.sqlite3.gz", objects)
                status = json.loads((root / code / "data" / "archived.json").read_text())
                self.assertTrue(status["prefix"].startswith("snapshots/") and status["prefix"].endswith(f"/regions/{code}"))
                self.assertIn(status["prefix"] + "/manifest.json", objects)
                self.assertTrue(objects[f"current/regions/{code}/mesh.sqlite3.gz"][1]["manifest"])


if __name__ == "__main__":
    unittest.main()
