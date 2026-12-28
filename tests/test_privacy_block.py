"""Node rights (privacy.py): a hidden node is named nowhere, its owner proves the key with one signed advert, and
an erasure leaves nothing behind but the block list."""
import contextlib
import gzip
import hashlib
import html
import http.client
import io
import json
import re
import socket
import struct
import tempfile
import threading
import time
import types
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from tests import nokey
from meshinsight import ed25519 as ED
from meshinsight import privacy as PV
from meshinsight.alerts import SCHEMA as PUSH_SCHEMA
from meshinsight.analysis import Analyzer, persist
from meshinsight.api import SECTIONS, RateLimiter, Snapshot, serve
from meshinsight.cli import main
from meshinsight.config import DEFAULT_CONFIG, load_config
from meshinsight.mynode import ALIASES, PAGES, MyNode
from meshinsight.s3 import S3Error
from meshinsight.render import WEB, _shell_links, render_node, render_privacy
from meshinsight.store import Store
from meshinsight.wardrive import WardriveStore

from tests import test_scenarios as SC

SEED = b"\x07" * 32


def _compress(point):
    x, y, z, _ = point
    zi = pow(z, ED.P - 2, ED.P)
    return ((y * zi % ED.P) | ((x * zi % ED.P & 1) << 255)).to_bytes(32, "little")


def _secret(seed):
    h = hashlib.sha512(seed).digest()
    return int.from_bytes(h[:32], "little") & ((1 << 254) - 8) | (1 << 254), h[32:]


def public(seed=SEED):
    return _compress(ED._mul(_secret(seed)[0], ED.G)).hex()


def advert(name, seed=SEED, ts=None, lat=50.85, lon=4.38, forged=False, kind=2):
    """A flood advert as the radio sends it, signed by ``seed``."""
    app = bytes([0x90 | kind]) + struct.pack("<ii", round(lat * 1e6), round(lon * 1e6)) + name.encode()
    a, prefix = _secret(seed)
    pk = bytes.fromhex(public(seed))
    stamp = struct.pack("<I", int(time.time() if ts is None else ts))
    msg = pk + stamp + app
    r = int.from_bytes(hashlib.sha512(prefix + msg).digest(), "little") % ED.L
    R = _compress(ED._mul(r, ED.G))
    k = int.from_bytes(hashlib.sha512(R + pk + msg).digest(), "little") % ED.L
    sig = R + ((r + k * a) % ED.L).to_bytes(32, "little")
    if forged:
        sig = sig[:-2] + bytes([sig[-2] ^ 1, sig[-1]])
    return (bytes([0x01 | (4 << 2), 0]) + pk + stamp + sig + app).hex()


KEY = public()


class PrivacyCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = self.dir / "mesh.db"
        patch = mock.patch.dict(SC.PK, {"C": KEY})
        patch.start()
        self.addCleanup(patch.stop)

    def store(self, **kw):
        st = Store(self.db, **kw)
        self.addCleanup(lambda: st.conn.close())
        return st

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            main(["--quiet", "--db", str(self.db), *map(str, args)])
        return out.getvalue()


class TestBlock(PrivacyCase):
    def filled(self):
        st = SC.make_store(self.db)
        self.addCleanup(lambda: st.conn.close())
        for i in range(4):
            st.ingest(advert("BE-BRU-C", ts=SC.T_END - 3600 * (i + 1)), SC.OBS_ID["O3"], SC.T_END - 3600 * (i + 1), 5, -90, "test", path=[])
        st.commit()
        return st

    def analyse(self, st):
        an = Analyzer(st, SC.cfg(), now=SC.T_END)
        report = PV.scrub_analysis(an, an.run(), {*an.hidden, *PV.blocked(st.conn)})
        persist(st, an, report)
        return an, report

    def everything(self, an, report):
        return "\n".join(json.dumps(doc, default=list) for doc in (report, an.history_file, an.packets_file))

    def test_a_blocked_node_comes_back_nowhere(self):
        st = self.filled()
        an, before = self.analyse(st)
        text = self.everything(an, before)
        for told in (KEY, "BE-BRU-C"):
            self.assertIn(told, text)
        PV.block(st.conn, KEY, "owner", time.time())
        st.conn.commit()
        st._hidden_due = 0.0
        # every way in: its advert, the directory, an observer row, its own receptions
        n = st.conn.execute("SELECT COUNT(*) FROM packets").fetchone()[0]
        self.assertEqual(st.ingest(advert("BE-BRU-C"), SC.OBS_ID["O1"], time.time(), 1, -90, "test"), (False, False))
        self.assertEqual(st.ingest(SC.raw(b"\x11abcdefgh", ["a1"]), KEY, time.time(), 1, -90, "test"), (False, False))
        st.conn.execute("DELETE FROM nodes WHERE pubkey=?", (KEY,))
        st.seed_node(KEY, "BE-BRU-C", 2, 50.85, 4.38, SC.T_END, "seed")
        st.upsert_observer({"id": KEY, "name": "BE-BRU-C"}, "test")
        self.assertEqual(st.conn.execute("SELECT COUNT(*) FROM packets").fetchone()[0], n)
        self.assertIsNone(st.conn.execute("SELECT 1 FROM nodes WHERE pubkey=?", (KEY,)).fetchone())
        self.assertIsNone(st.conn.execute("SELECT 1 FROM observers WHERE id=?", (KEY,)).fetchone())
        # rows stored before the block still name it: the analysis must not
        st.conn.execute("INSERT INTO nodes(pubkey, name, adv_type, lat, lon, source) VALUES (?,?,2,50.85,4.38,'advert')", (KEY, "BE-BRU-C"))
        an, after = self.analyse(st)
        text = self.everything(an, after)
        self.assertIsNone(PV.leaks(text, {KEY}))
        self.assertNotIn(KEY[:8], text)
        self.assertNotIn(PV.alias(KEY), text)
        self.assertNotIn("BE-BRU-C", text)
        # the others keep their hops: C's go to an anonymous relay, not to a neighbour
        names = {node["name"]: node for node in after["nodes"]}
        self.assertEqual({"BE-BRU-A", "BE-BRU-B", "BE-BRU-D"} - names.keys(), set())
        share = lambda r: r["quality"]["share_confident"]
        self.assertAlmostEqual(share(after), share(before), delta=0.02)
        # nothing new is stored under the key
        run = st.conn.execute("SELECT MAX(id) FROM runs").fetchone()[0]
        self.assertIsNone(st.conn.execute("SELECT 1 FROM node_history WHERE run_id=? AND pubkey=?", (run, KEY)).fetchone())
        PV.unblock(st.conn, KEY, time.time())
        st.conn.commit()
        an, back = self.analyse(st)
        self.assertIn(KEY, {node["pk"] for node in back["nodes"]})

    def test_blocked_observer(self):
        st = self.filled()
        oid = SC.OBS_ID["O3"]
        PV.block(st.conn, oid, "owner", time.time())
        an, report = self.analyse(st)
        self.assertNotIn(oid, self.everything(an, report))
        self.assertEqual({o["id"] for o in report["observers"]}, {SC.OBS_ID["O1"], SC.OBS_ID["O2"]})

    def test_block_during_the_run_and_the_last_guard(self):
        st = self.filled()
        st.close()
        site = self.dir / "site"
        config = self.dir / "config.json"
        config.write_text(json.dumps({"region": SC.cfg()["region"]}))
        args = ["--config", str(config), "--quiet", "--db", str(self.db), "analyze", "--out", str(site)]
        run = Analyzer.run

        def late(an):
            report = run(an)
            other = PV.connect(self.db)
            PV.block(other, KEY, "self", time.time())
            other.commit()
            other.close()
            return report

        with mock.patch("time.time", return_value=SC.T_END), contextlib.redirect_stdout(io.StringIO()):
            main(args)
            self.assertIn(KEY, (site / "report.json").read_text())
            with mock.patch.object(Analyzer, "run", late):
                main(args)
            for page in ("report.json", "dashboard.json", "history.json", "packets.json", "alerts.json", "index.html", "index.nl.html", "index.en.html"):
                self.assertNotIn(KEY[:8], (site / page).read_text(encoding="utf-8"), page)
            published = (site / "report.json").read_bytes()
            with mock.patch.object(PV, "scrub_analysis", lambda an, report, hidden: {**report, "extra": KEY[:8]}):
                with self.assertRaisesRegex(SystemExit, "nothing published"):
                    main(args)
        self.assertEqual((site / "report.json").read_bytes(), published)

    def test_no_published_file_names_a_hidden_node(self):
        """Every file of the site, whatever its name: after a hiding between two analyses, then after the next one."""
        from meshinsight.sources import meshcore_map as MAP
        st = self.filled()
        mapped = "9f" * 32                      # known from the MeshCore map only: it is in no packet
        entry = {"name": "BE-BRU-MAPPED", "type": "repeater", "lat": 50.85, "lon": 4.36, "sf": None, "claimed": SC.T_END - 3600}
        st.put_state(MAP.STATE, {"fetched": SC.T_END - 60, "url": "u", "nodes": {mapped: entry}})
        st.close()
        site, hidden = self.dir / "site", {KEY, mapped}
        config = self.dir / "config.json"
        config.write_text(json.dumps({"region": SC.cfg()["region"], "sources": [{"type": "meshcore_map", "name": "map", "enabled": True}],
                                      "assistant": {"enabled": True}}))
        args = ["--config", str(config), "--quiet", "--db", str(self.db), "analyze", "--out", str(site)]
        item = lambda pk: {"headline": {"fr": f"[[{pk[:8]}]] semble en panne"}, "causes": [{"text": {}, "ref": pk[:8]}]}
        with nokey.awake(), mock.patch.dict("os.environ", nokey.ADMIN), mock.patch("time.time", return_value=SC.T_END), contextlib.redirect_stdout(io.StringIO()):
            main(args)
        (site / "insights-ai.json").write_text(json.dumps({"schema": 1, "items": {"brief": item(KEY), "incident": item(SC.PK["A"])}}))

        def files():
            found = [path for path in site.rglob("*") if path.is_file() and path.suffix in (".json", ".html", ".js", ".webmanifest")]
            self.assertGreater(len(found), 15)
            return {str(path.relative_to(site)): path.read_text(encoding="utf-8") for path in found}
        texts = files()
        for page in ("report.json", "dashboard.json", "dashboard.v2.json", "history.json", "packets.json", "alerts.json", "insights-ai.json",
                     "index.html", "index.nl.html", "index.en.html"):
            self.assertIn(KEY if page != "insights-ai.json" else KEY[:8], texts[page], page)
        self.assertIn(mapped, texts["report.json"])
        # what the analysis writes is documented by the API and reaches the dashboard, whole sections at least
        report = json.loads(texts["report.json"])
        self.assertEqual(report.keys() - SECTIONS.keys(), set())
        self.assertEqual(report.keys(), json.loads(texts["dashboard.json"]).keys())
        self.assertIn('"ask":"Merle"', texts["index.html"])

        def clean(texts):
            for page, text in texts.items():
                for key in hidden:
                    self.assertNotIn(key, text, page)
                    if page.endswith(".json"):
                        self.assertIsNone(PV.leaks(text, {key}), page)
                for name in ("BE-BRU-C", "BE-BRU-MAPPED"):
                    self.assertNotIn(name, text, page)
        self.assertEqual(PV.scrub_site(site, frozenset()), [])
        done = PV.scrub_site(site, frozenset(hidden))
        self.assertLessEqual({"report.json", "history.json", "packets.json", "dashboard.json", "dashboard.v2.json", "insights-ai.json", "index.html"}, set(done))
        texts = files()
        clean(texts)
        for offered in ('"ask":"Merle"', '"support":true'):
            self.assertIn(offered, texts["index.html"])                 # the page keeps what it offered
        self.assertEqual(json.loads(texts["insights-ai.json"])["items"], {"incident": item(SC.PK["A"])})
        self.assertEqual(PV.scrub_site(site, frozenset(hidden)), [])
        # the map's stored list still holds the key until its next reading: the analysis leaves it out
        for key in hidden:
            self.cli("node", "block", key, "--yes")
        with mock.patch("time.time", return_value=SC.T_END), contextlib.redirect_stdout(io.StringIO()):
            main(args)
        texts = files()
        clean(texts)
        self.assertEqual(json.loads(texts["report.json"])["unheard"]["count"], 0)


class TestRedact(unittest.TestCase):
    H, A, B = "ab12cd34" + "e" * 56, "11" * 32, "22" * 32

    def test_every_shape_of_the_report(self):
        H, A, B = self.H, self.A, self.B
        report = {
            "meta": {"counts": 3},
            "nodes": [{"pk": H, "name": "Tour Hidden"}, {"pk": A, "name": "a", "cuts_off": [H, B]}],
            "edges": [{"a": A, "b": H}, {"a": A, "b": B}], "observers": [{"id": H}, {"id": A}],
            "resilience": {"articulation_points": [A, H], "bridges": [[A, H], [A, B]], "impact": {H: [A], A: [H, B]}},
            "planner": {"main": [A, H], "evidence_edges": [[H, B], [A, B]], "blind": {H: 1, B: 2},
                        "sites": {"balanced": [{"links": [[H, .5, 2.0], [A, .4, 3.0]], "near": {"pk": H, "km": 1}, "lat": 50.0}]},
                        "upgrades": [{"pk": H, "new_links": []}, {"pk": A, "new_links": [[H, .5, 1], [B, .5, 1]]}]},
            "coverage": {"main": [H, A], "learned": {"te": {H: 1.0, A: 2.0}}},
            "delivery": {"links": [{"tx": A, "rx": H}, {"tx": A, "rx": B}], "paths": [{"nodes": [A, H, B], "p": .5}, {"nodes": [A, B], "p": .5}]},
            "insights": [{"title": "Tour Hidden is down", "nodes": [H]}, {"title": "x ab12cd34 y", "nodes": []},
                         {"title": "Three down: Tour Hidden, a", "nodes": [H, A]}, {"title": "Two quiet", "nodes": [H, A]}],
            "summary": {"level": "ok", "problems": [{"text": "Tour Hidden", "nodes": [H]}, {"text": "a", "nodes": [A]}]},
            "prefixes": {"occupants": [[H[:8], 50.0, 4.0, 1.0, "Tour Hidden"], [H[:8], None, None, .5], [A[:8], 50.0, 4.0, 1.0]]},
            "collisions": {"pairs": [{"a": H, "b": A}, {"a": A, "b": B}]}, "clock": {"observer_offsets": [{"id": H, "offset_s": 1}]},
            "bemesh": {"nodes": {H: {"state": "ok"}, A: {"state": "ok"}}}, "sets": {A, H},
        }
        kept = json.dumps(report, default=sorted)
        out = PV.redact_report(report, frozenset({H}))
        self.assertEqual(json.dumps(report, default=sorted), kept)          # a copy
        self.assertIsNone(PV.leaks(json.dumps(out, default=sorted), {H}))
        self.assertNotIn("Tour Hidden", json.dumps(out, default=sorted))
        self.assertEqual(out.keys(), report.keys())
        self.assertEqual(out["nodes"], [{"pk": A, "name": "a", "cuts_off": [B]}])
        self.assertEqual(out["resilience"], {"articulation_points": [A], "bridges": [[A, B]], "impact": {A: [B]}})
        self.assertEqual(out["planner"]["evidence_edges"], [[A, B]])
        self.assertEqual(out["planner"]["sites"]["balanced"], [{"links": [[A, .4, 3.0]], "near": None, "lat": 50.0}])
        self.assertEqual(out["planner"]["upgrades"], [{"pk": A, "new_links": [[B, .5, 1]]}])
        self.assertEqual(out["coverage"], {"main": [A], "learned": {"te": {A: 2.0}}})
        self.assertEqual(out["delivery"], {"links": [{"tx": A, "rx": B}], "paths": [{"nodes": [A, B], "p": .5}]})
        self.assertEqual(out["insights"], [{"title": "Two quiet", "nodes": [A]}])
        self.assertEqual(out["summary"]["problems"], [{"text": "a", "nodes": [A]}])
        self.assertEqual(out["prefixes"]["occupants"], [[A[:8], 50.0, 4.0, 1.0]])
        self.assertEqual((out["collisions"]["pairs"], out["clock"]["observer_offsets"]), ([{"a": A, "b": B}], []))

    def test_numbers_are_not_keys(self):
        digits = "12345678" + "a" * 56
        self.assertIsNone(PV.leaks('{"t":12345678}', {digits}))
        self.assertEqual(PV.leaks('{"t":"12345678"}', {digits}), "12345678")
        self.assertIsNone(PV.leaks(f'{{"h":"{self.H[:8]}99887766"}}', {self.H}))     # a packet hash, by chance

    def test_nobody_can_stop_the_publication_with_a_prefix(self):
        # a name that quotes the hidden key, and a key made to start like a colour of the page
        doc = {"nodes": [[self.A, "near ab12cd34", 1, 2]], "observers": [], "packets": []}
        out = PV.redact_packets(doc, frozenset({self.H}))
        self.assertEqual(out["nodes"], [[self.A, self.A[:6], 1, 2]])
        self.assertIsNone(PV.leaks(json.dumps(out), {self.H}))
        self.assertIsNone(PV.leaks(f"<style>a{{color:#{self.H[:8]}}}</style>", {self.H}, page=True))
        self.assertEqual(PV.leaks(f"<script>{self.H}</script>", {self.H}, page=True), self.H)

    def test_packets_keep_consistent_indexes(self):
        H, A, B = self.H, self.A, self.B
        packet = lambda **kw: {"h": "x", "o": 1, "nobs": 2, "tx": [[-1, "ab12cd34", 0, 90, 2, 1, 10], [0, "11", 1, 80, 1, 0, 5]],
                               "rx": [[0, 0, 0, 1.0, -90], [1, 1, 5, 1.0, -90]], **kw}
        doc = {"nodes": [[H, "Tour Hidden", 1, 2], [A, "a", 1, 2]], "observers": [[H, "Tour Hidden", None, None], [B, "b", 1, 2]],
               "packets": [packet(), packet(o=0), packet(rx=[[0, 0, 0, 1.0, -90]], nobs=1)], "count": 3}
        out = PV.redact_packets(doc, frozenset({H}))
        self.assertIsNone(PV.leaks(json.dumps(out), {H}))
        self.assertEqual((out["nodes"], out["observers"], out["count"]), ([[A, "a", 1, 2]], [[B, "b", 1, 2]], 1))
        self.assertEqual(out["packets"][0], {"h": "x", "o": 0, "nobs": 1, "rx": [[1, 0, 5, 1.0, -90]],
                                             "tx": [[-1, "ab12cd", None, 0, 2, 0, 10], [0, "11", 0, 80, 1, None, 0]]})


class TestRequests(PrivacyCase):
    def request(self, st, action, key=KEY, now=None, delay=0.0):
        made = PV.create_request(st.conn, key, action, time.time() if now is None else now, delay)
        st.conn.commit()
        return made

    def heard(self, st, code, **kw):
        self.assertEqual(st.ingest(advert(code, **kw), SC.OBS_ID["O1"], time.time(), 5, -90, "test"), (False, False))

    def test_the_signed_advert_proves_the_request_once(self):
        st = self.store()
        st.ingest(advert("My node", ts=time.time() - 60), SC.OBS_ID["O1"], time.time(), 5, -90, "test")
        made = self.request(st, "hide")
        self.assertRegex(made["code"], r"^BML-[A-Z2-9]{8}$")
        self.heard(st, made["code"], forged=True)
        self.heard(st, made["code"], seed=b"\x08" * 32)                 # somebody else's radio
        self.assertEqual(PV.blocked(st.conn), {})
        self.heard(st, made["code"])
        self.assertEqual(PV.blocked(st.conn), {KEY: 2})
        self.assertEqual(PV.request_of(st.conn, made["id"], made["token"])["state"], "done")
        # the code never becomes the node's name, and neither copy is stored
        self.assertEqual(st.conn.execute("SELECT name FROM nodes WHERE pubkey=?", (KEY,)).fetchone()[0], "My node")
        self.assertEqual(st.conn.execute("SELECT COUNT(*) FROM adverts").fetchone()[0], 1)
        PV.unblock(st.conn, KEY, time.time())
        self.heard(st, made["code"])                                       # a replay does nothing
        self.assertEqual(PV.blocked(st.conn), {})

    def test_show_works_while_hidden_and_cancels_the_erasure(self):
        st = self.store()
        self.heard(st, self.request(st, "erase", delay=7 * 86400.0)["code"])
        self.assertIn(KEY, PV.blocked(st.conn))
        self.assertEqual(PV.due(st.conn, time.time() + 6 * 86400), [])
        self.assertEqual(PV.due(st.conn, time.time() + 8 * 86400), [KEY])
        self.heard(st, self.request(st, "show")["code"])
        self.assertEqual((PV.blocked(st.conn), PV.due(st.conn, time.time() + 8 * 86400)), ({}, []))
        self.assertEqual({r["state"] for r in PV.requests(st.conn)}, {"cancelled", "done"})

    def test_expiry_limits_and_unsigned_stores(self):
        st = self.store()
        old = self.request(st, "hide", now=time.time() - PV.CODE_TTL_S - 1)
        self.heard(st, old["code"])
        self.assertEqual(PV.blocked(st.conn), {})
        made = [self.request(st, "hide", now=time.time() + i) for i in range(6)]
        self.assertEqual(PV.request_of(st.conn, made[0]["id"], made[0]["token"])["state"], "open")   # strangers asking for the same key
        self.assertIsNone(PV.request_of(st.conn, made[1]["id"], made[2]["token"]))
        st.verify_signatures = False
        self.heard(st, made[1]["code"])
        self.assertEqual(PV.blocked(st.conn), {})
        with mock.patch.object(PV, "OPEN_ALL", 1), self.assertRaises(OverflowError):
            self.request(st, "hide")

    def test_old_requests_go_without_a_new_one_and_a_promised_delay_holds(self):
        st = self.store()
        now = time.time()
        self.request(st, "hide", now=now - PV.CODE_TTL_S - 1)
        st.conn.execute("UPDATE privacy_requests SET pubkey=?", ("00" * 32,))
        self.heard(st, self.request(st, "erase", delay=7 * 86400.0)["code"])
        PV.queue_erase(st.conn, KEY, now)                                  # the publisher does not cut the delay short
        st.conn.commit()
        self.assertEqual(PV.due(st.conn, now + 6 * 86400), [])
        self.cli("node", "run-queue")                                       # erasures off: the old requests still go
        self.assertEqual([r["key"] for r in PV.requests(st.conn)], [KEY])

    def test_private_observers_and_wardrives_do_not_keep_a_hidden_node(self):
        from tests import test_privobs as TP
        st = self.store()
        PV.block(st.conn, KEY, "owner", time.time())
        st.conn.commit()
        private = TP.P.PrivateStore(self.dir / "private.db")
        self.addCleanup(private.close)
        firmware = TP.P.firmware_observers(TP.fw_conf())
        put = lambda topic, text: private.ingest(topic, text, "test", TP.T0, None, firmware)
        private.blocklist = PV.Blocklist(self.db, ttl=0.0)
        self.assertEqual(put(TP.FW_PACKETS, TP.fw_packet(TP.T0, advert("My node"))), "ignored")
        self.assertEqual(put(TP.FW_PACKETS, TP.fw_packet(TP.T0, SC.raw(b"\x11abcdefgh", ["a1"]))), "new")
        PV.block(st.conn, TP.FW_PK.lower(), "owner", time.time())
        st.conn.commit()
        self.assertEqual(put(TP.FW_STATUS, TP.fw_status(TP.T0, 60, 1)), "ignored")
        wd = WardriveStore(self.dir / "wardrive.db")
        self.addCleanup(wd.close)
        wd.blocklist = private.blocklist
        now = time.time()
        wd.add([{"type": "DISC", "lat": 50.85, "lon": 4.35, "timestamp": now - i, "repeater_id": k[:8], "public_key": k, "local_snr": 5}
                for i, k in enumerate((KEY, "ab" * 32))], contributor="someone", via="test", now=now)
        self.assertEqual({tuple(r) for r in wd.conn.execute("SELECT hop, pubkey FROM hears")}, {(KEY[:6], None), ("ab" * 4, "ab" * 32)})
        self.assertNotIn(KEY[:8], " ".join(r[0] for r in wd.conn.execute("SELECT item_json FROM samples")))

    def test_journal_reads_the_list_of_the_store(self):
        st = self.store()
        journal = Store(self.dir / "journal.db")
        self.addCleanup(lambda: journal.conn.close())
        journal.blocklist = PV.Blocklist(self.db, ttl=0.0)
        PV.block(st.conn, KEY, "owner", time.time())
        st.conn.commit()
        self.assertEqual(journal.ingest(advert("My node"), SC.OBS_ID["O1"], time.time(), 5, -90, "mqtt:x"), (False, False))
        gone = PV.Blocklist(self.dir / "none.db")
        with self.assertRaises(OSError):            # no list at all: nobody works unfiltered
            gone.keys()


class TestEraseAndExport(PrivacyCase):
    def test_erase_everywhere_and_export(self):
        st = SC.make_store(self.db)
        now = time.time()
        st.verify_signatures = True
        for i in range(3):
            st.ingest(advert("My node", ts=now - i), SC.OBS_ID["O1"], now - i, 5, -90, "test")
        st.ingest(advert("My node", ts=now - 9, forged=True), SC.OBS_ID["O1"], now, 5, -90, "test")
        control = bytes([0x92, 20]) + struct.pack("<I", 9) + bytes.fromhex(KEY)
        st.ingest((bytes([0x02 | (11 << 2), 0]) + control).hex(), SC.OBS_ID["O2"], now, 5, -90, "test")
        st.upsert_observer({"id": KEY, "name": "My node"}, "test")
        only = SC.raw(b"\x11only-heard-by-it", ["a1"])
        st.ingest(only, KEY, now, 5, -90, "test", path=["a1"])
        both = SC.raw(b"\x11heard-by-both", ["a1"])
        for o in (KEY, SC.OBS_ID["O1"]):
            st.ingest(both, o, now, 5, -90, "test", path=["a1"])
        an = Analyzer(st, SC.cfg(), now=SC.T_END)
        persist(st, an, an.run())
        st.conn.execute("INSERT OR REPLACE INTO link_memory VALUES (?,?,1,1,1,?)", (*sorted((KEY, SC.PK["B"])), now))
        st.put_state("x", {"te": {KEY: 1.0, SC.PK["B"]: 2.0}})
        st.close()
        import sqlite3
        push = sqlite3.connect(self.dir / "push.db")
        push.executescript(PUSH_SCHEMA)
        push.execute("INSERT INTO subscriptions VALUES ('e','c','fr',?,?)",
                     (json.dumps(["low-score", "watch:" + KEY, f"repeaters:{SC.PK['B']},{KEY}"]), json.dumps([KEY, SC.PK["B"]])))
        push.commit()
        wd = WardriveStore(self.dir / "wardrive.db")
        wd.add([{"type": "DISC", "lat": 50.85, "lon": 4.35, "timestamp": now - 5, "repeater_id": KEY[:8].upper(), "public_key": KEY.upper(),
                 "local_snr": 5}], contributor="someone", via="test", now=now)
        wd.close()

        doc = json.loads(self.cli("node", "export", KEY))
        self.assertEqual(len(doc["adverts"]), 4)
        self.assertEqual(len(doc["receptions_as_observer"]), 2)
        self.assertEqual(doc["directory"][0]["name"], "My node")
        self.assertTrue(doc["availability"] and doc["links"] and doc["activity_per_hour"])
        self.assertNotIn(hashlib.sha256(b"").hexdigest(), json.dumps(doc))
        self.assertEqual(PV.export(KEY, self.db, limit=2)["truncated"][:2], ["adverts", "receptions_of_its_adverts"])

        plan = json.loads(self.cli("node", "erase", KEY))
        self.assertEqual((plan["applied"], plan["rows"]["packets"], plan["rows"]["receptions_as_observer"]), (False, 5, 2))
        self.assertIn(KEY, self.dump())
        with self.assertRaises(ValueError):
            PV.erase(KEY, self.db, apply=True)             # never before the block
        with mock.patch("time.sleep") as sleep:
            self.assertTrue(json.loads(self.cli("node", "erase", KEY, "--yes"))["applied"])
        self.assertGreater(sleep.call_args[0][0], 25)     # the collectors have re-read the list
        left = self.dump()
        self.assertEqual(re.findall(f"(?i)(\\w+).{{0,40}}{KEY}", left), ["blocked"] * left.lower().count(KEY))
        self.assertNotIn("My node", left)
        self.assertNotIn(hashlib.sha256(b"").hexdigest(), left)
        db = sqlite3.connect(self.db)
        packets = {r[0] for r in db.execute("SELECT raw_hex FROM packets")}
        self.assertNotIn(only, packets)
        self.assertIn(both, packets)
        self.assertEqual(json.loads(push.execute("SELECT seen FROM subscriptions").fetchone()[0]), ["low-score", f"repeaters:{SC.PK['B']}"])
        self.assertEqual(sqlite3.connect(self.dir / "wardrive.db").execute("SELECT hop, pubkey FROM hears").fetchone(), (KEY[:6], None))
        self.assertEqual(set(json.loads(self.cli("node", "erase", KEY))["rows"].values()), {0})

    def test_eight_digits_give_nobody_the_movements_of_another(self):
        """An upload that declares only the start of the key is neither handed over nor deleted through a node."""
        self.store().commit()
        wd = WardriveStore(self.dir / "wardrive.db")
        now = time.time()
        mine = wd.open_session(KEY, "mesh", None, "BRU", now, {})["id"]
        twin = wd.open_session(KEY[:8] + "0" * 56, "mesh", None, "BRU", now, {})["id"]
        for i, session in enumerate((mine, twin, None)):
            wd.add([{"type": "TX", "lat": 50.85, "lon": 4.35, "timestamp": now - i, "heard_repeats": "None", "contact": KEY[:8]}],
                   contributor="mesh", via="test", session=session, now=now)
        wd.close()
        left = lambda: [r[0] for r in WardriveStore(self.dir / "wardrive.db").conn.execute("SELECT session FROM samples ORDER BY ts DESC")]
        self.assertEqual(left(), [mine, twin, None])
        doc = PV.export(KEY, self.db, wardrive=self.dir / "wardrive.db")["wardrive_uploads"]
        self.assertEqual(([s["id"] for s in doc["sessions"]], [d["session"] for d in doc["data"]]), ([mine], [mine]))
        with mock.patch("time.sleep"):
            rows = json.loads(self.cli("node", "erase", KEY, "--yes"))["rows"]
        self.assertEqual(rows["wardrive_uploads"], {"samples": 1, "sessions": 1})
        self.assertEqual(left(), [twin, None])

    def test_erase_covers_the_texts_of_the_assistant(self):
        from meshinsight.assistant.store import Store as Assistant
        self.store().commit()
        kept = Assistant(self.dir / "assistant.db")
        kept.put("insights", {"items": {"brief": {"headline": f"[[{KEY[:8]}]]"}, "incident": {"headline": "x"}}, "day": "d",
                              "batch": {"id": "b", "facts": [["E1", {"up": 3}], ["E2", {"ref": KEY[:8]}]]}})
        with mock.patch("time.sleep"):
            rows = json.loads(self.cli("node", "erase", KEY, "--yes"))["rows"]
        self.assertEqual(rows["ai_texts"], 2)
        self.assertEqual(kept.get("insights"), {"items": {"incident": {"headline": "x"}}, "day": "d", "batch": {"id": "b", "facts": [["E1", {"up": 3}]]}})

    def test_erase_covers_the_requests_to_a_person(self):
        from meshinsight.support import Store as Support
        self.store().commit()
        kept = Support(self.dir / "support.db")
        said = {"lang": "fr", "category": "data", "contact": KEY, "message": f"Mon nœud {KEY.upper()} est faux",
                "context": {"view": "map", "relay": KEY[:8]}, "transcript": [{"role": "user", "text": f"et {KEY} ?"}]}
        kept.create("s" * 43, "client", said, 1.0)
        kept.learn(None, "fr", "Une question", f"Une réponse sur {KEY}", 1.0)
        with closing(kept.connect()) as db, db:         # a call under way (team/phone.py)
            db.execute("INSERT INTO calls(call, at, client, state, words) VALUES ('c', 1, 'x', 'talk', ?)", (json.dumps({"letter": f"Mon nœud {KEY}"}),))
        with mock.patch("time.sleep"):
            rows = json.loads(self.cli("node", "erase", KEY, "--yes"))["rows"]
        self.assertEqual(rows["support"], 6)
        with closing(kept.connect()) as db, db:
            words, = db.execute("SELECT words FROM calls").fetchone()
        self.assertEqual(json.loads(words), {"letter": "Mon nœud […]"})
        left = json.dumps([kept.read("s" * 43), kept.answers()], ensure_ascii=False)
        self.assertNotIn(KEY[:8], left.lower())
        self.assertIn("Mon nœud […] est faux", left)

    def test_erase_covers_an_observer_firmware(self):
        from tests import test_privobs as TP
        key = TP.FW_PK.lower()
        private = TP.P.PrivateStore(self.dir / "private.db")
        firmware = TP.P.firmware_observers(TP.fw_conf())
        for topic, text in ((TP.FW_PACKETS, TP.fw_packet(TP.T0, SC.raw(b"\x11abcdefgh", ["a1"]))), (TP.FW_STATUS, TP.fw_status(TP.T0, 60, 1))):
            self.assertEqual(private.ingest(topic, text, "test", TP.T0, None, firmware), "new")
        private.close()
        self.store().commit()
        with mock.patch("time.sleep"):
            rows = json.loads(self.cli("node", "erase", key, "--yes"))["rows"]
        self.assertEqual((rows["private_receptions"], rows["private_heartbeats"]), (1, 1))      # it writes its key in capitals
        self.assertNotIn(key, self.dump().lower().replace(f"blocked ('{key}'", "").replace(f"'{key}', 'erase'", ""))

    def test_erase_drops_the_shared_map_inputs_that_name_the_key(self):
        from meshinsight.compute import grid, service, store
        from tests.test_compute import Artifacts
        queue, files = store.Store(self.dir / "compute.db"), Artifacts()
        queue.migrate()
        with queue.connect(write=True) as conn:
            for digest, text in (("named", KEY), ("other", "00" * 32), ("lost", None)):
                conn.execute("INSERT INTO blobs VALUES (?,1,0)", (digest,))
                if text:
                    files.put(grid.blob_key(digest), gzip.compress(json.dumps([text]).encode()))

        def get_to(key, stream, limit):
            if key not in files.objects:
                raise S3Error(404, "NoSuchKey")
            stream.write(files.objects[key])

        files.get_to = get_to
        with mock.patch.dict("os.environ", BEMESH_COMPUTE_ENABLED="1"), \
                mock.patch.object(service, "store_from_env", lambda: queue), \
                mock.patch.object(service, "spaces_from_env", lambda: files):
            for apply, left in ((False, {"named", "other", "lost"}), (True, {"other", "lost"})):
                out = {}
                PV._erase_compute(KEY, apply, out)
                with queue.connect() as conn:
                    self.assertEqual({r["digest"] for r in conn.execute("SELECT digest FROM blobs").fetchall()}, left)
                self.assertEqual(out, {"shared_map_inputs": 1})
        self.assertEqual(list(files.objects), [grid.blob_key("other")])

    def dump(self):
        import sqlite3
        out = []
        for path in self.dir.glob("*.db"):
            db = sqlite3.connect(path)
            for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                out += [f"{table} {tuple(row)}" for row in db.execute(f"SELECT * FROM {table}")]
            db.close()
        return "\n".join(out)

    def test_the_queue_deletes_nothing_until_the_configuration_says_so(self):
        st = self.store()
        st.ingest(advert("My node"), SC.OBS_ID["O1"], time.time(), 5, -90, "test")
        PV.queue_erase(st.conn, KEY, time.time() - 60)
        st.conn.commit()
        self.assertIn("off", self.cli("node", "run-queue"))
        self.assertEqual(st.conn.execute("SELECT COUNT(*) FROM adverts").fetchone()[0], 1)
        config = self.dir / "config.json"
        config.write_text('{"privacy": {"erase_queue": true}}')
        with contextlib.redirect_stdout(io.StringIO()):
            main(["--config", str(config), "--db", str(self.db), "node", "run-queue"])
        self.assertEqual(st.conn.execute("SELECT COUNT(*) FROM adverts").fetchone()[0], 0)
        self.assertEqual([r["state"] for r in PV.requests(st.conn)], ["done"])
        saved = self.dir / "list.txt"
        saved.write_text(f"# saved\n{KEY} 1 owner\n")
        self.cli("node", "unblock", KEY, "--yes")
        self.assertFalse(json.loads(self.cli("node", "block", "--from", saved))["hidden"])
        self.assertTrue(json.loads(self.cli("node", "block", "--from", saved, "--yes"))["hidden"])
        with self.assertRaises(ValueError):
            self.cli("node", "block", KEY[:8])


class TestService(PrivacyCase):
    """The page, the requests and the filtering of the server, over HTTP."""

    def serve(self, cfg=None):
        site = self.dir / "site"
        site.mkdir(exist_ok=True)
        blocklist = PV.Blocklist(self.db, ttl=0.0)
        mynode = self.mynode = MyNode(self.db, blocklist, cfg or load_config(None))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        threading.Thread(target=serve, args=(Snapshot(site / "report.json", blocklist), "127.0.0.1", self.port),
                         kwargs={"live_db": self.db, "mynode": mynode}, daemon=True).start()
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=1).close()
                return
            except OSError:
                time.sleep(0.05)

    def call(self, path, body=None, token=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {**({"Authorization": "Bearer " + token} if token else {}), "Content-Type": "application/json"}
        conn.request("POST" if body is not None else "GET", path, body=None if body is None else json.dumps(body), headers=headers)
        response = conn.getresponse()
        return response.status, response.read().decode()

    def live(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(b"GET /api/v1/live HTTP/1.1\r\nHost: x\r\n\r\n")
            got = b""
            while not (b"event: hello" in got and got.endswith(b"\n\n")):
                got += sock.recv(65536)
        return got.decode()

    def test_from_the_page_to_the_export(self):
        st = self.store()
        now = time.time()
        for i in range(2):
            st.ingest(advert("My node", ts=now - i), SC.OBS_ID["O1"], now - i, 5, -90, "test")
        st.ingest(SC.raw(b"\x11someone else", ["a1"]), SC.OBS_ID["O1"], now, 5, -90, "test", path=["a1"])
        st.commit()
        (self.dir / "site").mkdir()
        (self.dir / "site" / "report.json").write_text(json.dumps({"meta": {"generated": 1}, "nodes": [{"pk": KEY, "name": "My node"}]}))
        self.serve()
        for path, text in (("/noeud", "Mon nœud"), ("/mon-noeud", "Mon nœud"), ("/mijn-node", "Mijn node"), ("/node", "My node")):
            status, page = self.call(path)
            self.assertEqual(status, 200)
            self.assertIn(f"<h1 class=\"page-title\">{text}</h1>", page)
            self.assertNotRegex(page, r"__[A-Z_]+__")
        self.assertIn(KEY, self.call("/api/v1/nodes")[1])
        self.assertEqual(len(json.loads(self.call(f"/api/v1/heard?node={KEY[:8]}")[1])["data"]["items"]), 2)
        self.assertIn(KEY, self.live())

        ask = lambda action, key=KEY: self.call("/api/v1/privacy/requests", {"key": key, "action": action})
        self.assertEqual(ask("export", KEY[:10])[0], 400)
        self.assertEqual(ask("wipe")[0], 400)
        made = json.loads(ask("export")[1])
        path = "/api/v1/privacy/requests/" + made["id"]
        self.assertEqual(self.call(path)[0], 404)
        self.assertEqual(self.call(path, token="x" * 43)[0], 404)
        waiting = json.loads(self.call(path, token=made["token"])[1])
        self.assertEqual((waiting["state"], "hidden" in waiting), ("open", False))
        self.assertEqual(self.call(path + "/export", token=made["token"])[0], 403)       # nothing before the proof
        st.ingest(advert(made["code"]), SC.OBS_ID["O1"], now, 5, -90, "test")
        self.assertEqual(json.loads(self.call(path, token=made["token"])[1])["state"], "done")
        self.assertEqual(self.call(path + "/export", token="x" * 43)[0], 404)
        status, body = self.call(path + "/export", token=made["token"])
        self.assertEqual((status, len(json.loads(body)["adverts"])), (200, 2))
        self.assertNotIn(b"someone else".hex(), body)

        made = json.loads(ask("hide")[1])
        self.assertEqual(self.call("/api/v1/privacy/requests/" + made["id"] + "/export", token=made["token"])[0], 403)
        st.ingest(advert(made["code"]), SC.OBS_ID["O1"], now, 5, -90, "test")
        self.assertNotIn(KEY[:8], self.call("/api/v1/nodes")[1])
        self.assertEqual(json.loads(self.call(f"/api/v1/heard?node={KEY[:8]}")[1])["data"]["items"], [])
        self.assertNotIn(KEY, self.live())
        for _ in range(8):
            status = ask("hide")[0]
        self.assertEqual(status, 429)

    def test_no_stranger_cancels_a_request_nor_fills_the_queue(self):
        self.store().commit()
        self.serve()
        self.mynode.writes = RateLimiter(10_000)

        def ask(address, key=KEY):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            conn.request("POST", "/api/v1/privacy/requests", json.dumps({"key": key, "action": "erase"}),
                         {"Content-Type": "application/json", "X-Forwarded-For": address})
            response = conn.getresponse()
            return response.status, json.loads(response.read())

        opened = lambda made: self.call("/api/v1/privacy/requests/" + made["id"], token=made["token"])[0]
        owner = ask("203.0.113.7")[1]
        for i in range(25):
            status, last = ask(f"2001:db8:0:{i:x}::1", f"{i:064x}" if i % 2 else KEY)      # one /56
            self.assertEqual(status, 200)
        self.assertEqual((opened(owner), opened(last)), (200, 200))
        with closing(PV.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM privacy_requests").fetchone()[0], 1 + 10)

    def test_the_raw_report_hides_a_node_even_when_its_file_cannot_be_rewritten(self):
        self.store().commit()
        path = self.dir / "report.json"
        path.write_text(json.dumps({"meta": {"generated": 1}, "nodes": [{"pk": KEY, "name": "My node"}]}))
        hidden = set()
        snapshot = Snapshot(path, types.SimpleNamespace(keys=lambda: frozenset(hidden)))
        self.assertEqual(snapshot.body()[0], path.read_bytes())
        hidden.add(KEY)
        self.assertNotIn(KEY.encode(), snapshot.body()[0])

    def test_switched_off(self):
        self.store().commit()
        self.serve({**load_config(None), "privacy": {"self_service": False, "erase_delay_days": 7, "erase_queue": False}})
        for path in ("/noeud", "/api/v1/privacy/requests/x"):
            self.assertEqual(self.call(path)[0], 404)
        self.assertEqual(self.call("/api/v1/privacy/requests", {"key": KEY, "action": "hide"})[0], 404)

    def test_pages_say_what_the_configuration_does(self):
        off = {**DEFAULT_CONFIG, "privacy": {"self_service": True, "erase_delay_days": 3, "erase_queue": False}}
        on = {**off, "privacy": {**off["privacy"], "erase_queue": True}}
        for page in (render_node, render_privacy):
            self.assertIn("au plus tôt 3 jours après votre preuve", page("fr", off))
            self.assertIn("est supprimé 3 jours après votre preuve", page("fr", on))
        self.assertIn('href="/noeud"', render_privacy("fr", on))
        self.assertNotIn('href="/noeud"', render_privacy("fr", {**off, "privacy": {"self_service": False}}))
        links = lambda **region: [link["href"] for link in _shell_links({"code": "be", **region}, "nl")]
        self.assertIn("/mijn-node", links(node_page=True))
        self.assertNotIn("/mijn-node", links())
        source = html.unescape((WEB / "node.html").read_text(encoding="utf-8")) + (WEB / "node.js").read_text(encoding="utf-8")
        fr, nl = (json.loads((WEB / f"node.{lang}.json").read_text(encoding="utf-8")) for lang in ("fr", "nl"))
        self.assertEqual(fr.keys(), nl.keys())
        self.assertEqual([key for key in fr if key not in source], [])
        said = set(re.findall(r'"([A-Z][^"]+[.…])"', (WEB / "node.js").read_text(encoding="utf-8")))
        self.assertEqual(said - fr.keys(), set())

    def test_every_address_is_proxied_checked_and_listed(self):
        root = Path(__file__).resolve().parent.parent / "deploy"
        api = re.search(r"@api path ([^\n]*)", (root / "digitalocean/mesh.caddy").read_text(encoding="utf-8"))[1].split()
        self.assertLessEqual({*PAGES.values(), *ALIASES}, set(api))


if __name__ == "__main__":
    unittest.main()
