"""The claim of a repeater (privacy.py): one signed advert makes an owner, the code is recognised as people type it and is
never published as a name, and the latest proof wins."""
import hashlib
import json
import time
import types
import unittest
from unittest import mock

from tests import nokey  # noqa: F401
from meshinsight import database
from meshinsight import privacy as PV
from meshinsight.config import load_config
from meshinsight.sources.meshcore_map import _entry
from tests import test_privacy_block as TB
from tests import test_scenarios as SC

KEY, OTHER = TB.KEY, b"\x08" * 32


class TestCode(unittest.TestCase):
    def test_a_code_is_recognised_as_people_type_it(self):
        for name in ("BML-7KQ2WXYZ", "bml-7kq2wxyz", " BML-7KQ2WXYZ", "Toit BML-7KQ2WXYZ", "bml-7kq2wxyz-toit", "Répéteur (Bml-7Kq2wXyz)"):
            self.assertEqual(PV.code_in(name), "BML-7KQ2WXYZ", name)
        for name in ("BML-REPEATER", "bml-repeater", "BML-7KQ2WXY", "BML-7KQ2WXYZA", "XBML-7KQ2WXYZ", "BML-7KQ2WXY0", "", None):
            self.assertIsNone(PV.code_in(name), name)

    def test_every_code_drawn_is_recognised(self):
        with mock.patch.object(PV.secrets, "choice", side_effect=[*"REPEATER", *"ABCDEFG2"]):
            self.assertEqual(PV.new_code(), "BML-ABCDEFG2")         # one in ten holds no digit: drawn again
        for _ in range(300):
            code = PV.new_code()
            self.assertEqual(PV.code_in(code), code)


class TestClaim(TB.PrivacyCase):
    def claim(self, st, key=KEY, now=None):
        made = PV.create_request(st.conn, key, "claim", time.time() if now is None else now)
        st.conn.commit()
        return made

    def heard(self, st, name, **kw):
        self.assertEqual(st.ingest(TB.advert(name, **kw), SC.OBS_ID["O1"], time.time(), 5, -90, "test"), (False, False))

    def test_the_signed_advert_makes_the_owner(self):
        st = self.store()
        st.ingest(TB.advert("Toit", ts=time.time() - 60), SC.OBS_ID["O1"], time.time(), 5, -90, "test")
        for typed in ("{}", " {}", "Toit {}"):
            for written in (str, str.lower):
                made = self.claim(st)
                name = written(typed.format(made["code"]))
                PV.disown(st.conn, KEY)
                self.heard(st, name, forged=True)
                self.heard(st, name, seed=OTHER)                         # somebody else's radio
                self.assertFalse(PV.owns(st.conn, KEY, made["token"]))
                self.heard(st, name, ts=1_715_770_351)                   # a radio without a clock restarts in May 2024
                self.assertTrue(PV.owns(st.conn, KEY, made["token"]), name)
                self.assertAlmostEqual(PV.owner_since(st.conn, KEY), time.time(), delta=60)
                self.assertEqual(PV.request_of(st.conn, made["id"], made["token"])["state"], "done")
        self.assertEqual([tuple(r) for r in st.conn.execute("SELECT pubkey, name FROM nodes")], [(KEY, "Toit")])
        self.assertEqual(st.conn.execute("SELECT COUNT(*) FROM adverts").fetchone()[0], 1)
        self.assertEqual(PV.blocked(st.conn), {})
        for token in ("", "x" * 43, PV._digest(made["token"])):
            self.assertFalse(PV.owns(st.conn, KEY, token))
        self.assertFalse(PV.owns(st.conn, TB.public(OTHER), made["token"]))
        self.assertIsNone(PV.owner_since(st.conn, TB.public(OTHER)))

    def test_no_directory_nor_map_publishes_a_code_as_a_name(self):
        st = self.store()
        for name in ("bml-7kq2wxyz", "Toit BML-7KQ2WXYZ"):
            st.seed_node(KEY, name, 2, 50.85, 4.38, time.time(), "seed:x")
            self.assertIsNone(st.conn.execute("SELECT name FROM nodes WHERE pubkey=?", (KEY,)).fetchone())
            st.upsert_observer({"id": KEY, "name": name}, "test")
            self.assertIsNone(st.conn.execute("SELECT name FROM observers WHERE id=?", (KEY,)).fetchone()[0])
            item = {"public_key": KEY, "adv_lat": 50.85, "adv_lon": 4.38}
            self.assertIsNone(_entry(item, "meshcore://" + TB.advert(name)))
            self.assertEqual(_entry(item, "meshcore://" + TB.advert("Toit"))["name"], "Toit")
        st.ingest(TB.advert("BML-Repeater"), SC.OBS_ID["O1"], time.time(), 5, -90, "test")       # a name like another
        self.assertEqual(st.conn.execute("SELECT name FROM nodes WHERE pubkey=?", (KEY,)).fetchone()[0], "BML-Repeater")

    def test_the_latest_proof_wins(self):
        st = self.store()
        first, second = self.claim(st), self.claim(st)
        self.heard(st, first["code"])
        self.heard(st, second["code"])
        self.assertEqual([PV.owns(st.conn, KEY, made["token"]) for made in (first, second)], [False, True])
        self.heard(st, first["code"])                                    # the first radio's advert, heard again later
        self.assertTrue(PV.owns(st.conn, KEY, second["token"]))

    def test_the_owner_outlives_the_request_and_not_the_node(self):
        st = self.store()
        made = self.claim(st)
        self.heard(st, made["code"])
        PV.purge(st.conn, time.time() + 31 * 86400)
        st.conn.commit()
        self.assertIsNone(PV.request_of(st.conn, made["id"], made["token"]))
        self.assertTrue(PV.owns(st.conn, KEY, made["token"]))
        with mock.patch("time.sleep"):
            doc = json.loads(self.cli("node", "export", KEY))
            self.assertAlmostEqual(doc["owner"][0]["since"], time.time(), delta=60)
            self.assertNotIn(hashlib.sha256(made["token"].encode()).hexdigest(), json.dumps(doc))
            self.assertEqual(json.loads(self.cli("node", "erase", KEY))["rows"]["owner"], 1)
            self.assertTrue(PV.owns(st.conn, KEY, made["token"]))        # a dry run
            self.cli("node", "erase", KEY, "--yes")
        self.assertIsNone(PV.owner_since(st.conn, KEY))
        self.assertFalse(PV.disown(st.conn, KEY))

    def test_a_hidden_node_is_claimed_and_stays_hidden(self):
        st = self.store()
        PV.block(st.conn, KEY, "self", time.time())
        made = self.claim(st)
        self.heard(st, made["code"])
        self.assertTrue(PV.owns(st.conn, KEY, made["token"]))
        self.assertIn(KEY, PV.blocked(st.conn))

    def test_only_a_repeater_or_a_room_is_claimed(self):
        """The site may never have heard the node: its proof then says what it is."""
        st = self.store()
        for kind, state in ((1, "cancelled"), (4, "cancelled"), (3, "done")):
            made = self.claim(st)
            self.heard(st, made["code"], kind=kind)
            self.assertEqual(PV.request_of(st.conn, made["id"], made["token"])["state"], state)
            self.assertEqual(PV.owns(st.conn, KEY, made["token"]), state == "done")


class TestAsking(TB.PrivacyCase):
    serve, call = TB.TestService.serve, TB.TestService.call

    def test_a_companion_is_refused_unless_it_is_hidden(self):
        st = self.store()
        for key, kind in ((KEY, 1), ("ab" * 32, 2), ("cd" * 32, 3), ("ef" * 32, 4)):
            st.conn.execute("INSERT INTO nodes(pubkey, name, adv_type, source) VALUES (?,?,?,'advert')", (key, "x", kind))
        st.commit()
        self.serve({**load_config(None), "repeaters": {"enabled": True}})
        self.mynode.writes = TB.RateLimiter(100)
        ask = lambda key, action="claim": self.call("/api/v1/privacy/requests", {"key": key, "action": action})[0]
        self.assertEqual([ask(key) for key in (KEY, "ab" * 32, "cd" * 32, "ef" * 32, "12" * 32)], [400, 200, 200, 400, 200])
        self.assertEqual(ask(KEY, "hide"), 200)
        PV.block(st.conn, KEY, "self", time.time())
        st.commit()
        self.assertEqual(ask(KEY), 200)                  # answers like a node nobody ever heard: a refusal would name it

    def test_nobody_is_an_owner_where_the_page_is_not_served(self):
        self.store()
        self.serve(load_config(None))
        self.assertEqual(self.call("/api/v1/privacy/requests", {"key": KEY, "action": "claim"})[0], 400)      # the privacy page would not say it is kept
        self.assertEqual(self.call("/api/v1/privacy/requests", {"key": KEY, "action": "hide"})[0], 200)


class TestProduction(unittest.TestCase):
    def test_the_owners_table_is_added_beside_the_two_older_ones(self):
        """Production has had the first two since 2.72: looking only for them would never create the third."""
        statements, tables = [], {"mesh.blocked", "mesh.privacy_requests"}

        class Connection(database.Postgres):
            def __init__(self):
                self.schema, self.in_transaction = "mesh", False

            def execute(self, query, params=None):
                statements.append(query)
                return types.SimpleNamespace(fetchone=lambda: [set(params or ()) <= tables])

            def commit(self):
                statements.append("COMMIT")

        PV.ensure(Connection())
        self.assertTrue(any("CREATE TABLE IF NOT EXISTS mesh.owners" in s for s in statements), statements)
        self.assertEqual(statements[-1], "COMMIT")
        tables.add("mesh.owners")
        statements.clear()
        PV.ensure(Connection())
        self.assertEqual(len(statements), 1)


if __name__ == "__main__":
    unittest.main()
