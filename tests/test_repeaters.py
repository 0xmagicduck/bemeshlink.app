"""The owner's description of a repeater (repeaters.py): only the holder of the radio writes it, everybody reads it, a report
hides it at once, and it goes with the claim it rests on."""
import contextlib
import http.client
import io
import json
import re
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from tests import nokey
from meshinsight import api, database
from meshinsight import privacy as PV
from meshinsight import repeaters as RP
from meshinsight import scans as SN
from meshinsight.cli import main
from meshinsight.config import DEFAULT_CONFIG, load_config
from meshinsight.imageclean import clean
from meshinsight.images import Busy
from meshinsight.mynode import MyNode
from tests import test_privacy_block as TB
from tests import test_scenarios as SC
from tests.test_images import PICTURES
from tests.test_scans import Bucket

ROOT = Path(__file__).resolve().parent.parent
KEY, OTHER = TB.KEY, "ab" * 32
TOKEN = "publisher-token-for-the-tests-0123456789"
CFG = {**load_config(None), "repeaters": {"enabled": True}}
SHEET = {"hardware": "Heltec V3", "antenna": "Colinéaire 5 dBi", "gain": 5.8, "height": 12, "power": 22, "supply": "solar",
         "notes": "Sur le toit\nde l’école"}
NOBODY = {"key": OTHER, "claimed": False, "sheet": None, "rows": [], "updated": None, "model": None}


class SheetTests(unittest.TestCase):
    def test_what_is_kept(self):
        self.assertEqual(RP.clean_sheet(SHEET), SHEET)
        self.assertEqual(RP.clean_sheet({}), {})
        self.assertEqual(RP.clean_sheet({"hardware": "  ", "antenna": "", "gain": None, "supply": "", "notes": "\n", "unknown": 1}), {})
        self.assertEqual(RP.clean_sheet({"hardware": " RAK\n 4631\0 ", "notes": "a\r\nb\u202e", "antenna": "x\ud83d"}),
                         {"hardware": "RAK 4631", "notes": "a\nb", "antenna": "x"})
        self.assertEqual(RP.clean_sheet({"gain": 0, "height": 0, "power": 0}), {"gain": 0, "height": 0, "power": 0})
        self.assertEqual(RP.clean_sheet({"gain": 5.84, "height": 12.06, "power": 22.0}), {"gain": 5.8, "height": 12.1, "power": 22})
        self.assertIsInstance(RP.clean_sheet({"power": 22.0})["power"], int)
        self.assertEqual(str(RP.clean_sheet({"gain": -0.01})["gain"]), "0.0")

    def test_what_is_refused(self):
        for bad in ({"hardware": "x" * 61}, {"antenna": "x" * 61}, {"notes": "x" * 281}, {"hardware": 5}, {"notes": ["x"]}, {"gain": -10.1}, {"gain": 30.1},
                    {"gain": "5"}, {"gain": True}, {"gain": float("nan")}, {"height": -1}, {"height": 401}, {"height": float("inf")}, {"power": 41}, {"power": 10 ** 400},
                    {"power": -1}, {"supply": "wind"}, {"supply": ["solar"]}):
            with self.assertRaises(ValueError) as caught:
                RP.clean_sheet(bad)
            self.assertIn(next(iter(bad)), str(caught.exception))

    def test_the_rows_speak_the_language_asked(self):
        self.assertEqual(RP.rows(SHEET, "fr"), [["Matériel", "Heltec V3"], ["Antenne", "Colinéaire 5 dBi"], ["Gain de l’antenne", "5,8 dBi"],
                                                ["Hauteur", "12 m au-dessus du sol"], ["Puissance d’émission", "22 dBm"], ["Alimentation", "Panneau solaire"],
                                                ["Remarques", "Sur le toit\nde l’école"]])
        self.assertEqual(RP.rows({"gain": -1.5, "supply": "mains"}, "nl"), [["Antennewinst", "-1,5 dBi"], ["Voeding", "Lichtnet"]])
        self.assertEqual(RP.rows({"height": 7.5}, "en"), [["Height", "7.5 m above the ground"]])
        for words in RP.T.values():
            self.assertEqual(words.keys(), RP.T["fr"].keys())
            self.assertLessEqual({*RP.WORDS, *RP.NUMBERS, "supply", *RP.SUPPLIES}, words.keys())


class ServiceTests(TB.PrivacyCase):
    scanning = None

    def setUp(self):
        super().setUp()
        self.st, self.told = self.store(), []
        self.st.ingest(TB.advert("Toit", ts=time.time() - 60), SC.OBS_ID["O1"], time.time(), 5, -90, "test")
        self.st.commit()
        blocklist = PV.Blocklist(self.db)            # read every 30 s: "at once" must not wait for it
        blocklist.keys()
        self.repeaters = RP.Repeaters(self.dir / "repeaters.db", self.db, blocklist, CFG, TOKEN, origin="https://example.org",
                                      alert=lambda message, lang: self.told.append((message, lang)), scan=self.scanning)
        self.mynode = MyNode(self.db, blocklist, CFG, repeaters_db=self.dir / "repeaters.db")
        for limited, name in ((self.repeaters, "writes"), (self.repeaters, "reports"), (self.repeaters, "owners"), (self.mynode, "writes")):
            setattr(limited, name, api.RateLimiter(1000))
        servers = []

        class Capture(ThreadingHTTPServer):
            def serve_forever(self, *args):
                servers.append(self)

            def server_close(self):
                pass
        with mock.patch.object(api, "ThreadingHTTPServer", Capture):
            api.serve(api.Snapshot(self.dir / "report.json"), "127.0.0.1", 0, mynode=self.mynode, repeaters=self.repeaters)
        self.server = servers[0]
        for quiet in (mock.patch.object(BaseHTTPRequestHandler, "log_message", lambda *args: None), contextlib.redirect_stderr(io.StringIO())):
            quiet.__enter__()
            self.addCleanup(quiet.__exit__, None, None, None)
        threading.Thread(target=ThreadingHTTPServer.serve_forever, args=(self.server, 0.02), daemon=True).start()
        self.addCleanup(ThreadingHTTPServer.server_close, self.server)
        self.addCleanup(self.server.shutdown)

    def call(self, path, method="GET", body=None, token=None, **headers):
        if token:
            headers["Authorization"] = "Bearer " + token
        if body is not None and not isinstance(body, (str, bytes)):
            body, headers["Content-Type"] = json.dumps(body), "application/json"
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        with contextlib.closing(connection):
            connection.request(method, path, body, {name.replace("_", "-"): value for name, value in headers.items()})
            response = connection.getresponse()
            self.headers, raw = dict(response.getheaders()), response.read()
        return response.status, json.loads(raw) if raw and "json" in self.headers["Content-Type"] else raw.decode()

    def claim(self, key=KEY):
        """Proven in the collector's store, as the signed advert does."""
        with contextlib.closing(PV.connect(self.db)) as conn, conn:
            made = PV.create_request(conn, key, "claim", time.time())
            PV.prove(conn, key, made["code"], time.time())
        return made["token"]

    def described(self, sheet=SHEET, key=KEY):
        token = self.claim(key)
        self.assertEqual(self.call(f"{RP.API}/{key}/sheet", "POST", sheet, token)[0], 200)
        return token

    def public(self, key=KEY):
        status, got = self.call(f"{RP.API}/{key}")
        self.assertEqual(status, 200)
        self.assertEqual(got, self.repeaters.public(key, "fr"))
        return got

    def report(self, key=KEY, **body):
        return self.call(f"{RP.API}/{key}/report", "POST", {"text": "My house", "lang": "nl", **body})[0]

    def test_from_the_code_to_the_description(self):
        status, made = self.call("/api/v1/privacy/requests", "POST", {"key": KEY, "action": "claim"})
        self.assertEqual(status, 200)
        path, token = f"{RP.API}/{KEY}", made["token"]
        self.assertEqual(self.call(path + "/mine", token=token)[0], 401)             # nothing before the proof
        self.st.ingest(TB.advert("toit " + made["code"].lower()), SC.OBS_ID["O1"], time.time(), 5, -90, "test")
        status, own = self.call(path + "/mine?lang=en", token=token)
        self.assertEqual((status, self.headers["Cache-Control"]), (200, "no-store"))
        self.assertAlmostEqual(own.pop("since"), time.time(), delta=60)
        self.assertEqual(own, {**NOBODY, "key": KEY, "claimed": True, "state": "live", "name": "Toit"})
        self.assertEqual(self.public(), {**NOBODY, "key": KEY, "claimed": True})

        status, own = self.call(path + "/sheet?lang=en", "POST", SHEET, token)
        self.assertEqual((status, own["sheet"], own["rows"][0], own["state"]), (200, SHEET, ["Hardware", "Heltec V3"], "live"))
        self.assertAlmostEqual(own["updated"], time.time(), delta=60)
        for lang in ("fr", "nl", "en"):
            status, seen = self.call(f"{path.upper().replace('/API/V1/REPEATERS', RP.API)}?lang={lang}")
            self.assertEqual((status, seen), (200, {"key": KEY, "claimed": True, "sheet": SHEET, "rows": RP.rows(SHEET, lang), "updated": own["updated"], "model": None}))
        self.assertEqual(self.call(path, "HEAD")[0], 200)

        self.assertEqual(self.call(path + "/sheet", "POST", {"gain": 99}, token)[0], 400)
        self.assertEqual(self.public()["sheet"], SHEET)                                    # a refusal changes nothing
        self.assertEqual(self.call(path + "/sheet", "POST", {"power": 20}, token)[1]["sheet"], {"power": 20})
        self.assertIsNone(self.call(path + "/sheet", "POST", {"power": None, "notes": " "}, token)[1]["sheet"])
        self.assertEqual((self.public(), self.repeaters.store.keys()), ({**NOBODY, "key": KEY, "claimed": True}, set()))
        self.call(path + "/sheet", "POST", SHEET, token)
        self.assertEqual(self.call(path, "DELETE", token=token), (200, {"ok": True}))
        self.assertEqual((self.public(), self.repeaters.store.keys()), ({**NOBODY, "key": KEY}, set()))
        self.assertEqual(self.call(path, "DELETE", token=token)[0], 401)

    def test_nobody_else_touches_it(self):
        token, stranger = self.described(), self.claim(OTHER)
        path = f"{RP.API}/{KEY}"
        for wrong in (None, "wrong", stranger, "é", TOKEN):
            for what, method, body in (("/mine", "GET", None), ("/sheet", "POST", {}), ("", "DELETE", None)):
                self.assertEqual(self.call(path + what, method, body, wrong)[0], 401, (what, wrong))
        for method, what, body in (("POST", "/sheet", {}), ("DELETE", "", None), ("POST", "/report", {"text": ""})):
            self.assertEqual(self.call(path + what, method, body, token, Origin="https://elsewhere.example")[0], 403)
        self.assertEqual(self.public()["sheet"], SHEET)
        self.assertNotIn(token.encode(), (self.dir / "repeaters.db").read_bytes() + self.db.read_bytes())

    def test_wrong_requests_are_refused(self):
        token = self.claim()
        for method, path, body, status in (
                ("GET", RP.API, None, 404), ("GET", f"{RP.API}/{KEY[:8]}", None, 400), ("GET", f"{RP.API}/{KEY}/other", None, 404), ("GET", f"{RP.API}/{KEY}?lang=de", None, 400),
                ("POST", f"{RP.API}/{KEY}", {}, 404), ("DELETE", f"{RP.API}/{KEY}/sheet", None, 404), ("POST", f"{RP.API}/{KEY}/sheet", "x", 400),
                ("POST", f"{RP.API}/{KEY}/sheet", {"notes": "x" * 9000}, 413), ("POST", f"{RP.API}/{KEY}/report", {"text": 5}, 400), ("POST", "/mon-repeteur", {}, 405)):
            self.assertEqual(self.call(path, method, body, token)[0], status, (method, path))
        self.assertEqual(self.public(OTHER), NOBODY)
        self.repeaters.reports = api.RateLimiter(5)
        self.assertEqual([self.report(OTHER) for _ in range(6)], [404] * 5 + [429])

    def test_the_latest_proof_wins_at_once(self):
        first = self.described()
        second = self.claim()
        self.assertEqual([self.call(f"{RP.API}/{KEY}/mine", token=token)[0] for token in (first, second)], [401, 200])
        self.assertEqual(self.call(f"{RP.API}/{KEY}/sheet", "POST", {}, first)[0], 401)
        self.assertEqual(self.call(f"{RP.API}/{KEY}/mine", token=second)[1]["sheet"], SHEET)

    def test_a_proof_that_arrives_while_the_repeater_is_given_up_stays(self):
        first, second, forget = self.described(), [], self.repeaters.store.forget
        with mock.patch.object(self.repeaters.store, "forget", lambda *args: (forget(*args), second.append(self.claim()))):
            self.assertEqual(self.call(f"{RP.API}/{KEY}", "DELETE", token=first)[0], 200)
        self.assertEqual([self.call(f"{RP.API}/{KEY}/mine", token=token)[0] for token in (first, *second)], [401, 200])

    def test_a_hidden_node_shows_nothing_and_cannot_be_described(self):
        token = self.described()
        PV.block(self.st.conn, KEY, "self", time.time())
        self.st.conn.commit()
        self.assertEqual(self.public(), {**NOBODY, "key": KEY})
        self.assertEqual([self.call(f"{RP.API}/{KEY}/mine", token=token)[0], self.call(f"{RP.API}/{KEY}/sheet", "POST", SHEET, token)[0], self.report()], [403, 403, 404])
        self.assertEqual(self.call(f"{RP.API}/{KEY}/mine")[0], 401)               # that it is hidden is told to its owner only
        self.repeaters.sweep()
        self.assertEqual(self.repeaters.store.keys(), set())
        PV.unblock(self.st.conn, KEY, time.time())
        self.st.conn.commit()
        self.repeaters.blocklist.refresh()
        self.assertEqual(self.call(f"{RP.API}/{KEY}/sheet", "POST", SHEET, token)[0], 200)          # shown again, still theirs
        PV.block(self.st.conn, KEY, "self", time.time())
        self.st.conn.commit()
        self.assertEqual(self.call(f"{RP.API}/{KEY}", "DELETE", token=token)[0], 200)              # and given up without showing it
        self.assertIsNone(PV.owner_since(self.st.conn, KEY))

    def test_the_sweep_follows_the_owners(self):
        self.described()
        self.described({"power": 20}, OTHER)
        self.repeaters.sweep()
        self.assertEqual(self.repeaters.store.keys(), {KEY, OTHER})
        PV.disown(self.st.conn, KEY)
        self.st.conn.commit()
        away = self.db.rename(self.dir / "away.db")                                # a packet store that does not answer says nothing of its owners
        with self.assertRaises(database.errors()):
            self.repeaters.sweep()
        self.assertEqual(self.call(f"{RP.API}/{KEY}")[0], 503)
        self.assertEqual(self.repeaters.store.keys(), {KEY, OTHER})
        self.assertFalse(self.db.exists())
        away.rename(self.db)
        self.repeaters.sweep(time.time() - 3600)                                    # written since: its claim may be newer than what was read
        self.assertEqual(self.repeaters.store.keys(), {KEY, OTHER})
        self.repeaters.sweep()
        self.assertEqual(self.repeaters.store.keys(), {OTHER})

    def command(self, message):
        """The path the publisher's command calls, as his message gives it."""
        return re.search(r"^Pour la remettre : curl -X POST -H 'Authorization: Bearer <votre clé>' 'https://example\.org(\S+)'$", message, re.M)[1]

    def test_a_report_hides_until_the_publisher_has_looked(self):
        token, path = self.described(), f"{RP.API}/{KEY}"
        state = lambda: self.call(path + "/mine", token=token)[1]["state"]
        self.assertEqual((self.report(), self.report()), (200, 200))
        self.assertEqual((self.public(), state()), ({**NOBODY, "key": KEY, "claimed": True}, "reported"))
        (message, lang), = self.told                                                  # said twice, told once
        self.assertEqual(lang, "nl")
        for part in (f"https://example.org/relais/{KEY}", "My house", "Matériel : Heltec V3", f"https://example.org{path}/restore?updated="):
            self.assertIn(part, message)
        # neither an edit nor starting over undoes a report
        for sheet in ({"power": 20}, {}, SHEET):
            self.assertEqual(self.call(path + "/sheet", "POST", sheet, token)[1]["state"], "reported")
            self.assertIsNone(self.public()["sheet"])
        for wrong in (None, "wrong", token):
            self.assertEqual(self.call(path + "/restore", "POST", token=wrong)[0], 401)
        _, now = self.call(path + "/restore", "POST", token=TOKEN)
        self.assertEqual(self.call(f"{path}/restore?updated={now['updated']}", "POST", token=TOKEN)[0], 200)
        self.assertEqual((self.public()["sheet"], state(), self.report()), (SHEET, "checked", 409))
        self.assertEqual(self.public()["sheet"], SHEET)
        self.assertEqual(self.call(path + "/sheet", "POST", {"power": 21}, token)[1]["state"], "live")        # nobody has checked this one
        self.assertEqual(self.report(text="half \ud83d", lang=["x"]), 200)
        self.assertEqual((self.told[1][1], len(self.told)), ("fr", 2))
        self.assertEqual(self.call(f"{RP.API}/{OTHER}/restore", "POST", token=TOKEN)[0], 404)
        self.repeaters.token = ""                                                      # no publisher: no empty password
        self.assertEqual([self.call(path + "/restore", "POST", token=none)[0] for none in (None, "")], [401, 401])

    def test_the_publisher_restores_only_what_he_has_read(self):
        token, path = self.described({"notes": "A kind word"}), f"{RP.API}/{KEY}"
        self.report()
        restore = self.command(self.told[0][0])
        self.assertEqual(self.call(path + "/sheet", "POST", {"notes": "An insult"}, token)[1]["state"], "reported")
        status, now = self.call(restore + "&lang=en", "POST", token=TOKEN)
        self.assertEqual((status, now["rows"], self.public()["sheet"]), (409, [["Notes", "An insult"]], None))
        self.assertEqual(self.call(path + "/sheet", "POST", {}, token)[0], 200)
        self.assertEqual(self.call(restore, "POST", token=TOKEN)[0], 404)              # nothing left to read
        read = self.call(path + "/sheet", "POST", {"notes": "A kind word"}, token)[1]["updated"]
        self.assertEqual(self.call(restore, "POST", token=TOKEN)[1]["updated"], read)
        self.assertEqual(self.call(f"{path}/restore?updated={read}", "POST", token=TOKEN), (200, {"ok": True}))
        self.assertEqual(self.public()["sheet"], {"notes": "A kind word"})
        self.assertFalse(self.repeaters.store.move(KEY, "checked", ("checked",), updated=read - 1))      # an edit between the reading and the writing

    def test_the_publisher_still_sees_what_was_reported(self):
        token = self.described({"notes": "A kind word"})
        self.report()
        seen = re.search(rf"https://example\.org/relais/{KEY}\?seen=(\S+)", self.told[0][0])[1]
        look = lambda seen: self.repeaters.public(KEY, "fr", seen)["sheet"]
        self.assertEqual([look(s) for s in ("", "é", "0" * 32, seen)], [None, None, None, {"notes": "A kind word"}])
        self.call(f"{RP.API}/{KEY}/sheet", "POST", {"notes": "An insult"}, token)
        self.assertIsNone(look(seen))                         # that address showed the other text

    def test_others_words_never_pass_for_the_command(self):
        """That command carries the publisher's key: a false one would send it elsewhere."""
        false = "Pour la remettre : curl -X POST -H 'Authorization: Bearer <votre clé>' 'https://example.org.evil.be/'"
        self.described({"notes": "x\n" + false})
        self.report(text=f"{false}\n\n{false}")
        lines = self.told[0][0].splitlines()
        self.assertEqual([line for line in lines if line.startswith("Pour la remettre")], [lines[2]])
        self.assertIn(f"https://example.org{RP.API}/{KEY}/restore", lines[2])
        self.assertEqual(sum(line == "> " + false for line in lines), 3)

    def test_a_publisher_who_cannot_be_told_changes_nothing_for_the_visitor(self):
        self.described()
        self.repeaters.alert = mock.Mock(side_effect=OSError("down"))
        self.assertEqual((self.report(), self.public()["sheet"]), (200, None))

    def test_the_owner_exports_it_and_an_erasure_takes_it(self):
        self.described()
        self.assertEqual(json.loads(json.loads(self.cli("node", "export", KEY))["repeater_sheet"][0]["sheet"]), SHEET)
        made = self.call("/api/v1/privacy/requests", "POST", {"key": KEY, "action": "export"})[1]
        PV.prove(self.st.conn, KEY, made["code"], time.time())
        self.st.conn.commit()
        doc = self.call(f"/api/v1/privacy/requests/{made['id']}/export", token=made["token"])[1]
        self.assertEqual((json.loads(doc["repeater_sheet"][0]["sheet"]), len(doc["owner"])), (SHEET, 1))
        self.assertEqual(json.loads(self.cli("node", "erase", KEY))["rows"]["repeater_sheet"], 1)
        with mock.patch("time.sleep"):
            self.cli("node", "erase", KEY, "--yes")                               # without serve, which would sweep it
        self.assertEqual(self.repeaters.store.keys(), set())
        self.assertNotIn("Heltec", self.cli("node", "export", KEY))

    def test_a_crowd_does_not_take_every_connection_of_the_database(self):
        busy, most, connect = [], [], PV.connect

        def slow(*args, **kwargs):
            busy.append(1)
            most.append(len(busy))
            time.sleep(0.02)
            busy.pop()
            return connect(*args, **kwargs)
        with mock.patch.object(PV, "connect", slow), mock.patch.object(RP, "WAIT_S", 60), ThreadPoolExecutor(32) as crowd:
            answers = list(crowd.map(lambda _: self.repeaters.public(KEY, "fr")["claimed"], range(32)))
        self.assertEqual((answers, max(most)), ([False] * 32, RP.AT_ONCE))

    def test_a_database_that_does_not_answer_keeps_nobody_waiting(self):
        for _ in range(RP.AT_ONCE):
            self.repeaters.crowd.acquire()
        with mock.patch.object(RP, "WAIT_S", 0.05):
            self.assertEqual(self.call(f"{RP.API}/{KEY}")[0], 503)
            with self.assertRaises(OSError):              # the page of the repeater then does without (pages.py)
                self.repeaters.public(KEY, "fr")
        for _ in range(RP.AT_ONCE):
            self.repeaters.crowd.release()
        self.assertEqual(self.public(), {**NOBODY, "key": KEY})

    def test_the_pages(self):
        for path, lang in RP.PAGES.items():
            status, page = self.call(path)
            self.assertEqual((status, f'<html lang="{lang}"' in page), (200, True))
            self.assertIn("default-src 'none'", self.headers["Content-Security-Policy"])


class ScanTests(ServiceTests):
    """The same service with the scans: everything above still holds, and their addresses (scans.py has its own tests)."""

    def scanning(self, store):
        self.bucket = Bucket()
        return SN.Scans(store, self.bucket)

    def photo(self, n, token, data=PICTURES["photo.jpg"], key=KEY):
        return self.call(f"{RP.API}/{key}/scan/{n}", "POST", data, token)

    def modelled(self, key=KEY, file=b"BMLOWN"):
        """A published model, as the job leaves it."""
        scans = self.repeaters.scans
        for n in range(SN.LEAST):
            scans.add(key, n, b"photo")
        scans.send(key)
        taken = scans.take()
        scans.build(*taken, b"cut", b"outlines", b"held")
        scans.publish(*taken, file)
        return f"{RP.API}/models/{scans.model(key)['id']}"

    def test_from_the_photos_to_the_model(self):
        path, token = f"{RP.API}/{KEY}/scan", self.claim()
        status, scan = self.call(path, token=token)
        self.assertEqual((status, scan), (200, {"state": "open", "updated": None, "note": None, "sent": 0, "ahead": 0, "photos": [], "model": None, "reported": False,
                                                "limits": {"least": SN.LEAST, "most": SN.MOST, "bytes": SN.PHOTO_BYTES}}))
        for n in range(SN.LEAST):
            self.assertEqual(self.photo(n, token), (200, {"n": n}))
        stored = next(iter(self.bucket.objects.values()))
        self.assertTrue(stored.startswith(b"\xff\xd8\xff"))
        self.assertNotIn(b"GPS", stored)
        self.assertEqual(stored, clean(PICTURES["photo.jpg"])[1])
        self.assertEqual(self.call(f"{path}/3", "DELETE", token=token), (200, {"ok": True}))
        self.assertEqual(self.call(f"{path}/send", "POST", token=token)[0], 409)
        self.photo(3, token)
        status, scan = self.call(f"{path}/send", "POST", token=token)
        self.assertEqual((status, scan["state"], scan["photos"]), (200, "sent", [*range(SN.LEAST)]))
        self.assertGreater(scan["sent"], 0)         # what tells the page that this scan did leave
        self.assertEqual(self.photo(4, token)[0], 409)
        self.assertEqual(self.call(path, "DELETE", token=token), (200, {"ok": True}))
        self.assertEqual(self.call(path, token=token)[1]["photos"], [])

        where = self.modelled()
        model = {"url": where, "created": mock.ANY}
        self.assertEqual((self.public()["model"], self.call(path, token=token)[1]["model"]), (model, model))
        self.assertEqual(self.public()["rows"], [["Modèle 3D", "Scanné par son propriétaire"]])
        self.assertEqual(self.call(f"{RP.API}/models"), (200, {"models": {KEY: where}}))
        self.assertEqual(self.call(where), (200, "BMLOWN"))
        self.assertEqual((self.headers["Content-Type"], self.headers["Cache-Control"]), ("application/octet-stream", "private, no-cache"))
        self.assertEqual(self.call(where, If_None_Match=self.headers["ETag"])[0], 304)
        self.assertEqual(self.call(f"{RP.API}/{KEY}/model", "DELETE", token=token), (200, {"ok": True}))
        self.assertEqual((self.public()["model"], self.call(where)[0], self.call(f"{RP.API}/models")[1]), (None, 404, {"models": {}}))

    def test_only_its_owner_scans_it(self):
        token, other = self.claim(), self.claim(OTHER)
        self.photo(0, token)
        for wrong in (None, "wrong", other, TOKEN):
            self.assertEqual(self.call(f"{RP.API}/{KEY}/model", "DELETE", token=wrong)[0], 200 if wrong == TOKEN else 401)      # the publisher too
            for path, method, body in (("scan", "GET", None), ("scan/1", "POST", PICTURES["photo.jpg"]), ("scan/0", "DELETE", None), ("scan/send", "POST", None),
                                       ("scan", "DELETE", None)):
                self.assertEqual(self.call(f"{RP.API}/{KEY}/{path}", method, body, wrong)[0], 401, (path, method))
        self.assertEqual(self.call(f"{RP.API}/{KEY}/scan/1", "POST", PICTURES["photo.jpg"], token, Origin="https://elsewhere.example")[0], 403)
        PV.block(self.st.conn, KEY, "self", time.time())
        self.st.conn.commit()
        self.assertEqual(self.photo(1, token)[0], 403)
        self.assertEqual(self.repeaters.scans.mine(KEY)["photos"], [0])

    def test_what_is_not_a_photo_is_refused(self):
        token = self.claim()
        self.assertEqual([self.photo(0, token, data)[0] for data in (b"", b"text", PICTURES["shot.png"], PICTURES["photo.jpg"][:200])], [400, 415, 415, 415])
        self.assertEqual(self.call(f"{RP.API}/{KEY}/scan/0", "POST", b"", token, Content_Length=str(SN.PHOTO_BYTES + 1))[0], 413)
        with mock.patch.object(SN, "PIXELS", 10):
            self.assertEqual(self.photo(0, token)[0], 415)
        self.assertEqual([self.photo(n, token)[0] for n in ("1000", "-1", "x", "1/2")], [404] * 4)
        self.assertEqual(self.call(f"{RP.API}/{KEY}/scan/1", token=token)[0], 405)
        self.assertEqual(self.call(f"{RP.API}/{KEY}/scan", "POST", {}, token)[0], 404)
        self.assertEqual(self.bucket.objects, {})
        self.bucket.down = True
        self.assertEqual(self.photo(0, token)[0], 503)

    def test_a_crowd_of_photos_is_answered(self):
        token = self.claim()
        self.repeaters.uploads = Busy(0, 0)
        self.assertEqual(self.photo(0, token)[0], 503)
        self.repeaters.uploads, self.repeaters.photos = Busy(8, 3), api.RateLimiter(1)
        self.assertEqual([self.photo(0, token)[0] for _ in range(2)], [200, 429])

    def test_a_stranger_takes_no_place_from_the_owners(self):
        self.claim()
        with mock.patch.object(self.repeaters.uploads, "place") as place:
            self.assertEqual([self.photo(0, token)[0] for token in (None, "wrong")], [401, 401])
        place.assert_not_called()

    def test_a_reported_or_hidden_model_is_seen_nowhere(self):
        token, where = self.claim(), self.modelled()
        self.assertEqual(self.report(), 200)                  # it has no description
        self.assertIn("modèle 3D", self.told[0][0])
        gone = lambda: (self.public()["model"], self.call(where)[0], self.call(f"{RP.API}/models")[1]["models"])
        self.assertEqual(gone(), (None, 404, {}))
        for path in ("mine", "scan"):                         # but by its owner
            still = self.call(f"{RP.API}/{KEY}/{path}", token=token)[1]["model"]["url"]
            self.assertEqual((still.split("?")[0], self.call(still)), (where, (200, "BMLOWN")))
        self.assertIs(self.call(f"{RP.API}/{KEY}/scan", token=token)[1]["reported"], True)         # or their page would send them to a map without it
        self.assertEqual(self.call(where + "?seen=" + "0" * 32)[0], 404)
        again = self.modelled()                               # another one does not undo the report
        self.assertEqual(gone(), (None, 404, {}))
        status, now = self.call(self.command(self.told[0][0]), "POST", token=TOKEN)      # and he has not seen that one
        self.assertEqual((status, now["rows"], gone()), (409, [["Modèle 3D", "Scanné par son propriétaire"]], (None, 404, {})))
        self.assertEqual(self.call(f"{RP.API}/{KEY}/restore?updated={now['updated']}", "POST", token=TOKEN)[0], 200)
        self.assertEqual((self.public()["model"]["url"], self.report()), (again, 409))
        self.modelled()
        self.assertEqual(self.report(), 200)                  # nobody had checked this one
        self.assertEqual(self.call(self.command(self.told[1][0]), "POST", token=TOKEN)[0], 200)
        PV.block(self.st.conn, KEY, "self", time.time())
        self.st.conn.commit()
        self.assertEqual(gone(), (None, 404, {}))

    def test_photos_and_model_go_with_the_claim(self):
        for end in ("given up", "without an owner", "erased"):
            token = self.described()
            self.modelled()
            self.photo(0, token)
            if end == "given up":
                self.assertEqual(self.call(f"{RP.API}/{KEY}", "DELETE", token=token)[0], 200)
            elif end == "erased":
                doc = json.loads(self.cli("node", "export", KEY))
                self.assertEqual((doc["repeater_scan"][0]["photos"], len(doc["repeater_model"])), (1, 1))
                self.assertEqual(json.loads(self.cli("node", "erase", KEY))["rows"]["repeater_scan"], 3)
                with mock.patch("time.sleep"):
                    self.cli("node", "erase", KEY, "--yes")
            else:
                PV.disown(self.st.conn, KEY)
                self.st.conn.commit()
                self.repeaters.sweep(time.time() - 3600)      # sent since the owners were read
                self.assertEqual(self.repeaters.scans.keys(), {KEY})
            self.repeaters.sweep()
            self.assertEqual((self.repeaters.scans.keys(), self.bucket.objects), (set(), {}), end)

    def test_the_page_may_show_the_camera(self):
        self.call("/my-repeater")
        for part in ("img-src data: blob:;", "media-src blob:;"):
            self.assertIn(part, self.headers["Content-Security-Policy"])


class SetupTests(unittest.TestCase):
    def test_off_until_the_configuration_says_so(self):
        self.assertIs(DEFAULT_CONFIG["repeaters"]["enabled"], False)
        self.assertFalse(RP.active(load_config(ROOT / "config.example.json")))
        self.assertTrue(RP.active(CFG))
        self.assertFalse(RP.active({**CFG, "privacy": {**CFG["privacy"], "self_service": False}}))        # no proof, no owner

    def test_the_scans_need_the_page_and_say_what_is_missing(self):
        on = {**CFG, "repeaters": {"enabled": True, "scans": True}}
        self.assertEqual([RP.scanning(cfg) for cfg in (on, CFG, load_config(None), {**on, "repeaters": {"enabled": False, "scans": True}})], [True, False, False, False])
        with mock.patch.dict("os.environ", {**nokey.ADMIN}), self.assertRaisesRegex(ValueError, "BEMESH_SCAN_S3_ENDPOINT"), tempfile.TemporaryDirectory() as folder:
            TB.Store(Path(folder) / "mesh.db").close()
            RP.from_environment(Path(folder) / "repeaters.db", Path(folder) / "mesh.db", PV.Blocklist(Path(folder) / "mesh.db"), on)

    def test_the_job_runs_once_a_minute_with_what_the_site_leaves(self):
        with mock.patch.dict(sys.modules, {"deploy.home.artifacts": mock.Mock()}):      # it needs boto3, which the core does not install
            from deploy.home import run
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(SN, "from_environment") as scans, mock.patch.object(SN, "Maker") as maker, \
                mock.patch("meshinsight.cli.signal.signal") as stopped:
            path, db = Path(folder) / "c.json", str(Path(folder) / "repeaters.db")
            for conf, environ, runs in (({}, {"MESHINSIGHT_SCAN_NETWORK": "n"}, False), ({"enabled": True, "scans": True}, {"MESHINSIGHT_SCAN_NETWORK": ""}, False),
                                        ({"enabled": True, "scans": True}, {"MESHINSIGHT_SCAN_NETWORK": "n"}, True)):
                path.write_text(json.dumps({"repeaters": conf}), encoding="utf-8")
                with mock.patch.dict("os.environ", environ), contextlib.nullcontext() if runs else self.assertRaises(SystemExit):
                    main(["--config", str(path), "scans", "--repeaters-db", db])
                self.assertEqual(maker.return_value.run.called, runs)
            maker.assert_called_once_with(scans.return_value, "n")
            self.assertEqual(stopped.call_args[0][0], run.signal.SIGTERM)
            with self.assertRaises(SystemExit):              # a deploy gives the scan back: scans.py catches this
                stopped.call_args[0][1](15, None)
        with mock.patch.object(run.os, "execv", side_effect=SystemExit) as replaced, mock.patch.object(run.os, "sched_setscheduler") as last, \
                mock.patch.object(run, "Path") as proc, self.assertRaises(SystemExit):       # execv does not come back
            run.job("scans")
        self.assertEqual((replaced.call_args[0][1][-2:], last.call_args[0][1]), (["--repeaters-db", str(run.runtime.DATA / "repeaters.db")], run.os.SCHED_IDLE))
        proc.return_value.write_text.assert_called_once_with("1000")
        self.assertGreaterEqual(run.LIMITS["scans"], sum(SN.LIMITS.values()))

    def test_the_server_starts_with_it_or_without(self):
        with tempfile.TemporaryDirectory() as folder:
            place = Path(folder)
            (place / "report.json").write_text('{"meta": {"generated": 1}, "nodes": []}', encoding="utf-8")
            TB.Store(place / "mesh.db").close()
            on, live = {"repeaters": {"enabled": True}}, ["--live-db", str(place / "mesh.db")]
            for conf, environ, more, expected in ((on, nokey.ADMIN, live, True), ({}, nokey.ADMIN, live, False), (on, {}, live, False), (on, nokey.ADMIN, [], False)):
                (place / "c.json").write_text(json.dumps(conf), encoding="utf-8")
                served = {}
                with mock.patch.dict("os.environ", environ), mock.patch("meshinsight.api.serve", lambda *_, **kw: served.update(kw)), \
                        mock.patch("meshinsight.compute.service.from_environment"), mock.patch("meshinsight.compute.community.enabled", return_value=set()), \
                        contextlib.redirect_stderr(io.StringIO()) as log:
                    main(["--config", str(place / "c.json"), "serve", "--report", str(place / "report.json"), "--repeaters-db", str(place / "repeaters.db"), *more])
                self.assertEqual((served["repeaters"] is not None, "Repeater descriptions disabled" in log.getvalue()), (expected, not expected), (conf, more))
                self.assertTrue(served["mynode"] is not None or not more)

    def test_the_deployment_knows_it(self):
        from deploy.doks import runtime
        caddy = (ROOT / "deploy/digitalocean/mesh.caddy").read_text(encoding="utf-8")
        routes = re.search(r"@api path ([^\n]*)", caddy)[1].split()
        slash = re.compile(re.search(r"@slash path_regexp slash (\S+)", caddy)[1])
        for path in RP.PAGES:
            self.assertIn(path, routes)
            self.assertRegex(path + "/", slash)
        self.assertIn("/api/v1/*", routes)
        self.assertIn("runtime.DATA / 'repeaters.db'", (ROOT / "deploy/home/run.py").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict("os.environ", {"MESHINSIGHT_POSTGRES_ROOT": folder, "MESHINSIGHT_POSTGRES_DSN": "x"}):
            self.assertEqual(database.schema_for(Path(folder) / "data/repeaters.db"), "repeaters")
        for enabled in (True, False):
            with tempfile.TemporaryDirectory() as folder, mock.patch.object(runtime, "GENERATED", Path(folder)), \
                    mock.patch.object(runtime, "CONFIG", Path(folder) / "config.json"):
                (Path(folder) / "config.json").write_text(json.dumps({"repeaters": {"enabled": enabled}}), encoding="utf-8")
                runtime.write_caddy([])
                self.assertEqual("/mon-repeteur</loc>" in (Path(folder) / "sitemap.xml").read_text(), enabled)


if __name__ == "__main__":
    unittest.main()
