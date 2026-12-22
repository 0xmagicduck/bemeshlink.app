"""Node rights (privacy.py): a hidden node is named nowhere, its owner proves the key with one signed advert, and
an erasure leaves nothing behind but the block list."""
import contextlib
import hashlib
import io
import json
import re
import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from meshinsight import ed25519 as ED
from meshinsight import privacy as PV
from meshinsight.alerts import SCHEMA as PUSH_SCHEMA
from meshinsight.analysis import Analyzer, persist
from meshinsight.cli import main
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


def advert(name, seed=SEED, ts=None, lat=50.85, lon=4.38, forged=False):
    """A flood advert as the radio sends it, signed by ``seed``."""
    app = bytes([0x92]) + struct.pack("<ii", round(lat * 1e6), round(lon * 1e6)) + name.encode()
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

    def test_restored_site_is_rewritten(self):
        st = self.filled()
        st.close()
        site = self.dir / "site"
        config = self.dir / "config.json"
        config.write_text(json.dumps({"region": SC.cfg()["region"]}))
        with mock.patch("time.time", return_value=SC.T_END), contextlib.redirect_stdout(io.StringIO()):
            main(["--config", str(config), "--quiet", "--db", str(self.db), "analyze", "--out", str(site)])
        self.assertEqual(PV.scrub_site(site, frozenset()), [])
        done = PV.scrub_site(site, frozenset({KEY}))
        self.assertLessEqual({"report.json", "history.json", "packets.json", "dashboard.json", "index.html"}, set(done))
        for page in site.glob("*.*"):
            if page.suffix in (".json", ".html"):
                text = page.read_text(encoding="utf-8")
                self.assertNotIn(KEY, text, page.name)
                self.assertNotIn("BE-BRU-C", text, page.name)
        self.assertEqual(PV.scrub_site(site, frozenset({KEY})), [])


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
        made = [self.request(st, "hide", now=time.time() + i) for i in range(PV.OPEN_PER_KEY + 1)]
        self.assertIsNone(PV.request_of(st.conn, made[0]["id"], made[0]["token"]))      # the oldest makes room
        self.assertIsNone(PV.request_of(st.conn, made[1]["id"], made[2]["token"]))
        st.verify_signatures = False
        self.heard(st, made[1]["code"])
        self.assertEqual(PV.blocked(st.conn), {})
        with mock.patch.object(PV, "OPEN_ALL", 1), self.assertRaises(OverflowError):
            self.request(st, "hide")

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


if __name__ == "__main__":
    unittest.main()
