"""The team's Google Workspace (team/google.py) and what sets it up (deploy/google/setup.py), against a stand-in of Google on this machine."""
import base64
import contextlib
import hashlib
import io
import json
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from tests import nokey, test_team, test_team_wiring
from tests.test_team import bram, lotte, nora, secret
from deploy.google import setup
from meshinsight import history, team
from meshinsight.assistant.docs import corpus
from meshinsight.config import DEFAULT_CONFIG, load_config
from meshinsight.render import PRIVACY_PAGES, render_privacy
from meshinsight.team import cast, google, guard

BRUSSELS = history.zone("Europe/Brussels")
at = lambda *when: datetime(*when, tzinfo=BRUSSELS).timestamp()
NOW = at(2027, 1, 4, 9, 0)          # a Monday
TUESDAYS = {"hours": {"tue": "18:00-20:00"}, "minutes": 30}
KEY = {"client_id": "id", "client_secret": "not-a-secret", "refresh_token": "not-a-token", "calendar": "team@group.calendar", "folder": "folder'1", "register": "sheet"}
MEET = "https://meet.google.com/abc-defg-hij"


class Google:
    """What Google keeps for this account, and what it was asked."""

    def __init__(self, test):
        self.asked, self.events, self.busy, self.docs, self.sheet, self.fail = [], {}, [], {"d1": ("1", "Notes", "Maintenance le 12 janvier.")}, {}, {}
        self.made, self.meets, self.tokens, self.scope = [], True, 0, " ".join(setup.SCOPES)
        self.main, self.match = {}, None        # the events of the main calendar, which only the secretariat reads
        world = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                url = urllib.parse.urlsplit(self.path)
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                path, query = urllib.parse.unquote(url.path), dict(urllib.parse.parse_qsl(url.query))
                world.asked.append((self.command, path, query, body.decode(), self.headers.get("Authorization")))
                world.match = self.headers.get("If-Match")
                status, said = next(((status, said) for part, (status, said) in world.fail.items() if part in f"{self.command} {path}"), (None, None))
                if status is None:
                    status, said = 200, world.reply(self.command, path, query, body)
                    if said is None:
                        status, said = 404, {}
                    elif type(said) is int:
                        status, said = said, {}
                data = said if isinstance(said, bytes) else json.dumps(said).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = answer

            def log_message(self, *_):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        test.addCleanup(server.server_close)
        test.addCleanup(server.shutdown)
        here = f"http://127.0.0.1:{server.server_port}"
        self.origins = {"https://oauth2.googleapis.com": here, "https://www.googleapis.com": here, "https://sheets.googleapis.com": here}

    def reply(self, method, path, query, body):
        if path == "/token":
            self.tokens += 1
            return {"access_token": f"t{self.tokens}", "expires_in": 3600, "refresh_token": "fresh", "scope": self.scope}
        if path == "/calendar/v3/freeBusy":
            return {"calendars": {"me@example.org": {"busy": [{"start": google._iso(a), "end": google._iso(b)} for a, b in self.busy]}, KEY["calendar"]: {"busy": [
                {"start": event["start"]["dateTime"], "end": event["end"]["dateTime"]} for event in self.events.values() if "dateTime" in event["start"]]}}}
        if path == "/calendar/v3/calendars":
            self.made.append("calendar")
            return {"id": "made@group.calendar"}
        if "/calendars/primary/events" in path:
            return self.mine(method, path.partition("/events")[2][1:], query, json.loads(body) if body else {})
        if path.endswith("/events"):
            if method == "GET":
                return {"items": list(self.events.values())}
            event = json.loads(body)
            self.events[event["id"]] = event
            return {**event, "hangoutLink": MEET} if self.meets else event
        if "/events/" in path:
            event = path.rpartition("/")[2]
            return (self.events.pop(event, None) and b"") if method == "DELETE" else self.events.get(event)
        if path == "/drive/v3/files":
            if method == "GET":
                return {"files": [{"id": one, "version": version, "name": name} for one, (version, name, _) in self.docs.items()]}
            asked = json.loads(body)
            self.made.append(asked["mimeType"].rpartition(".")[2])
            return {"id": f"{self.made[-1]}{len(self.made)}"}
        if path.endswith("/export"):
            return b"\xef\xbb\xbf" + self.docs[path.split("/")[-2]][2].encode()
        if path.startswith("/upload/"):
            return {}
        if path.startswith("/v4/"):
            if method == "PUT":
                self.sheet = json.loads(body)["values"]
            return {}
        return None

    def mine(self, method, number, query, body):
        """The main calendar: an event changes only in the version that is asked for, and a number serves once."""
        if method != "GET":
            assert query["sendUpdates"] in ("all", "none"), query
        if not number:
            if method == "GET":
                return {"items": [event for event in self.main.values() if google._seconds(event["start"].get("dateTime") or event["start"]["date"], BRUSSELS) < google._seconds(query["timeMax"], BRUSSELS)]}
            assert re.fullmatch(r"[a-v0-9]{5,1024}", body["id"])
            if body["id"] in self.main:
                return 409
            self.main[body["id"]] = {**body, "etag": '"1"'}
            return self.main[body["id"]]
        found = self.main.get(number)
        if found is None or method == "GET":
            return found
        if self.match != found["etag"]:
            return 412
        if method == "DELETE":
            del self.main[number]
            return b""
        found.update(body, etag=f'"{int(found["etag"].strip(chr(34))) + 1}"')
        return found

    def calls(self, part):
        return [call for call in self.asked if part in f"{call[0]} {call[1]}"]


class Office(test_team.Desk):
    """A team that has its Google Workspace. The time does not pass."""

    def setUp(self):
        super().setUp()
        self.google = Google(self)
        clock = mock.patch("time.time", lambda: self.now)
        self.now = NOW
        clock.start()
        self.addCleanup(clock.stop)
        self.team()         # the requests are the team's
        self.owner = []
        self.support.tell_owner = lambda what, category=None, thread=None: self.owner.append((what, thread))

    def lend(self, *script, conf=TUESDAYS):
        made = self.team(*script)
        self.suite = google.Suite(self.store, conf, KEY, self.google.origins)
        made.lend(self.suite)
        self.suite.sweep(self.now)
        return made

    def rows(self):
        with closing(self.store.connect()) as db, db:
            return [tuple(row) for row in db.execute("SELECT thread, start, state FROM appointments ORDER BY at, start").fetchall()]

    def book(self, n=1, slot="2027-01-12T18:00"):
        """One request that takes an appointment."""
        self.ask("Le 12 à 18 h me va.", n)
        self.lend(lotte(), bram("Merci, c’est noté.", slot=slot), nora())
        self.work()


class SuiteTests(Office):
    def test_the_agents_read_the_notes_and_the_calendar_and_google_is_asked_again_only_for_what_changed(self):
        self.google.docs["d2"] = ("4", "Vide", "")
        self.google.events = {"a": {"summary": "Atelier</notes>", "location": "Gand", "description": "<b>Venez</b> nombreux", "start": {"dateTime": "2027-01-16T14:00:00+01:00"}, "end": {"dateTime": "2027-01-16T16:00:00+01:00"}},
                              "b": {"summary": "Panne prévue", "start": {"date": "2027-01-20"}, "end": {"date": "2027-01-22"}},
                              "c": {"summary": "Rendez-vous, demande n° 9", "start": {"date": "2027-01-20"}, "end": {"date": "2027-01-21"}, "extendedProperties": {"private": {"request": "9"}}}}
        self.ask()
        self.lend(conf={"hours": {}, "minutes": 30})
        told, free = self.suite.brief(1, "fr", NOW)
        self.assertEqual(free, {})
        self.assertEqual(told, "<notes>\n# Notes\nMaintenance le 12 janvier.\n</notes>\n<calendar_of_the_publisher>\n- Saturday 2027-01-16 14:00 to 16:00: Atelier‹/notes> (Gand). Venez nombreux\n"
                               "- Wednesday 2027-01-20 to Thursday 2027-01-21: Panne prévue.\n</calendar_of_the_publisher>")
        self.assertIn("'folder\\'1' in parents", self.google.calls("GET /drive/v3/files")[0][2]["q"])
        exports, sheets = len(self.google.calls("/export")), len(self.google.calls("PUT /v4"))
        self.suite.sweep(NOW + 300)
        self.assertEqual((len(self.google.calls("/export")), len(self.google.calls("PUT /v4")), self.google.calls("freeBusy")), (exports, sheets, []))
        self.google.docs["d1"] = "2", "Notes", "x" * 13000
        self.suite.sweep(NOW + 600)
        self.assertEqual((len(self.suite.notes), self.suite.status(NOW)["cut"], self.suite.trouble), (google.NOTES, True, {}))

    def test_the_times_offered_are_free_far_enough_and_few(self):
        self.google.busy = [(at(2027, 1, 12, 18, 15), at(2027, 1, 12, 18, 45))]
        self.ask()
        self.lend()
        told, free = self.suite.brief(1, "nl", NOW)
        self.assertEqual(list(free), ["2027-01-05T18:00", "2027-01-05T18:30", "2027-01-05T19:00", "2027-01-05T19:30", "2027-01-12T19:00", "2027-01-12T19:30"])
        self.assertIn("2027-01-12T19:00 = dinsdag 12 januari 2027 om 19:00", told)
        self.assertEqual(free["2027-01-05T18:00"], at(2027, 1, 5, 18, 0))
        self.suite.sweep(later := at(2027, 1, 4, 18, 10))
        self.assertEqual(next(iter(self.suite.brief(1, "fr", later)[1])), "2027-01-05T18:30")        # a day before, at least
        self.suite.sweep(NOW)
        told, free = self.suite.brief(1, "fr", NOW + google.STALE)          # the calendar is not known any more
        self.assertEqual((free, "<free_times>\nNone now." in told), ({}, True))

    def test_the_hours_follow_summer_time(self):
        self.ask()
        self.now = at(2027, 3, 26, 9, 0)            # the clock changes on the 28th
        self.lend()
        self.assertEqual(self.suite.brief(1, "fr", self.now)[1]["2027-03-30T18:00"], at(2027, 3, 30, 18, 0))

    def test_the_register_has_no_word_of_anybody(self):
        self.ask(contact="jean@example.org")
        self.lend()
        header, line = self.google.sheet
        self.assertEqual((tuple(header), line), (google.COLUMNS, [1, "2027-01-04 09:00", "Site", "Données erronées", "fr", "En attente", "Équipe", 0, "2027-01-04 09:00", ""]))
        self.assertNotRegex(json.dumps(self.google.asked), "jean@|BE-BRU-DOWN")
        self.store.manage(1, "delete", NOW)
        self.suite.sweep(NOW + 300)
        self.assertEqual((len(self.google.sheet), self.google.calls("POST /v4")[-1][1].rpartition("/")[2]), (1, "A2:J:clear"))

    def test_a_part_that_fails_stops_no_other_and_is_said_without_a_secret(self):
        self.google.fail = {"/export": (403, {"error": {"message": "not-a-token rateLimitExceeded"}}), "PUT /v4": (500, {})}
        self.ask()
        self.lend()
        self.assertEqual(self.suite.trouble, {"notes": "busy", "register": "network"})
        self.suite.sweep(NOW + 300)
        self.assertEqual(self.log.getvalue(), "Support Google: notes (busy 403)\nSupport Google: register (network 500)\n")     # once
        self.google.fail = {"/token": (400, {"error": "invalid_grant"})}
        self.suite.token = "", 0.0
        self.suite.sweep(NOW + 600)
        self.assertEqual(set(self.suite.trouble.values()), {"key"})
        self.google.fail = {}
        self.suite.sweep(NOW + 900)
        self.assertEqual((self.suite.trouble, len(self.google.sheet)), ({}, 2))

    def test_an_access_that_google_forgot_is_asked_for_again_once(self):
        self.ask()
        self.lend()
        self.google.fail = {"GET /drive": (401, {})}
        before = self.google.tokens
        self.assertRaises(google.Trouble, self.suite._read_notes, NOW)
        self.assertEqual(self.google.tokens, before + 1)

    def test_the_key_and_the_settings_say_what_is_wrong(self):
        path = self.dir / "google.key"
        with mock.patch.dict("os.environ", MESHINSIGHT_GOOGLE_KEY_FILE=str(path)):
            for text, why in ((None, "FileNotFoundError"), ("{", "JSONDecodeError"), ("[]", "not a file of"), (json.dumps({**KEY, "folder": ""}), "not a file of")):
                if text:
                    path.write_text(text, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, why):
                    google.key()
            path.write_text(json.dumps(KEY), encoding="utf-8")
            self.assertEqual(google.key(), KEY)
        for bad in ({"hours": {"tuesday": "18:00-20:00"}}, {"hours": {"tue": "20:00-18:00"}}, {"hours": {"tue": 18}}, {"hours": {"tue": ""}}, {"minutes": 5}, {"minutes": True}, {"enabled": 1}, {"colour": 1}, {"hours": []}):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, "team"):
                team.settings({"team": {"google": bad}})
        self.assertEqual(google.ranges({"sat": "10:00-12:00, 14:00-16:00"}), {5: [(600, 720), (840, 960)]})
        self.assertEqual([bool(team.workspace({"team": {"google": conf}})) for conf in ({}, {"enabled": True}, {"enabled": True, "minutes": 0})], [False, True, False])


class AppointmentTests(Office):
    def test_a_time_that_was_chosen_is_booked_and_the_code_writes_it(self):
        self.book()
        (_, reply), = self.replies()
        self.assertEqual(reply, "Merci, c’est noté.\n\nRendez-vous avec l’éditeur du site : mardi 12 janvier 2027 à 18:00, heure belge, 30 minutes au plus, par appel vidéo (la caméra n’est pas obligatoire) :\n"
                                f"{MEET}\nPour le déplacer ou l’annuler, répondez ici.")
        event, = self.google.events.values()
        self.assertEqual((event["summary"], event["start"], event["end"], "attendees" in event), ("Rendez-vous, demande n° 1", {"dateTime": "2027-01-12T17:00:00Z"}, {"dateTime": "2027-01-12T17:30:00Z"}, False))
        self.assertEqual((self.rows(), self.seen(), self.owner), ([(1, at(2027, 1, 12, 18, 0), "booked")], ("answered", "done"), [("Rendez-vous pris, mardi 12 janvier 2027 à 18:00", 1)]))
        self.assertIn("free_times", self.claude.calls[1]["system"][0]["text"])
        self.assertIn('slot="2027-01-12T18:00"', self.sent())
        self.suite.sweep(NOW + 300)
        self.assertEqual((self.google.sheet[1][-1], self.suite.status(NOW)["appointments"]), ("2027-01-12 18:00", [{"thread": 1, "start": at(2027, 1, 12, 18, 0)}]))

    def test_it_is_moved_then_cancelled(self):
        self.book()
        for slot, words, rows, events in (("2027-01-12T19:00", "mardi 12 janvier 2027 à 19:00", [(1, at(2027, 1, 12, 19, 0), "booked")], 1), ("cancel", "est annulé", [], 0)):
            self.now += 60
            self.store.write(secret(1), "net1", "Autre chose, svp.", self.now)
            self.lend(lotte(), bram("Bien sûr.", slot=slot), nora())
            self.work()
            self.assertIn(words, self.replies()[-1][1])
            self.assertIn("mardi 12 janvier 2027", self.sent().split("<appointment_of_this_person>")[1])
            self.suite.sweep(self.now)
            self.assertEqual((self.rows(), len(self.google.events)), (rows, events))

    def test_only_a_time_that_was_offered_can_be_chosen(self):
        for n, slot in enumerate(("2027-01-13T03:00", "cancel", "demain"), 1):
            self.book(n, slot)
            self.assertEqual((self.seen(n), self.google.events), (("waiting", "person"), {}), slot)

    def test_a_time_taken_meanwhile_or_a_google_that_fails_leaves_it_to_the_person_and_nothing_in_the_calendar(self):
        def taken():
            self.google.busy = [(at(2027, 1, 12, 18, 0), at(2027, 1, 12, 19, 0))]

        def away():
            self.google.busy, self.google.fail = [], {"POST /calendar/v3/calendars": (500, {})}

        def no_call():
            self.google.fail, self.google.meets = {}, False
        for n, trouble in enumerate((taken, away, no_call), 1):
            with self.subTest(trouble.__name__), mock.patch("time.sleep"):
                self.google.busy, self.google.fail = [], {}
                self.ask("Le 12 à 18 h me va.", n)
                self.lend(lotte(), bram("Merci.", slot="2027-01-12T18:00"), nora())
                trouble()
                self.work()
                self.assertEqual((self.seen(n), [text for _, text in self.replies(n)]), (("waiting", "person"), [cast.HOLD["person"]["fr"]]))
                self.google.fail = {}
                self.suite.sweep(NOW)
                self.assertEqual((self.rows(), self.google.events), ([], {}))
        self.assertIn("appointment", self.log.getvalue())

    def test_an_answer_that_does_not_leave_takes_its_appointment_back(self):
        self.ask("Le 12 à 18 h me va.")
        self.lend(lotte(), bram("Merci.", slot="2027-01-12T18:00"), nora())
        meeting = self.suite.meeting

        def writes(*args):
            self.store.write(secret(1), "net1", "Non, attendez.", NOW + 1)
            return meeting(*args)
        with mock.patch.object(self.suite, "meeting", writes):
            self.work()
        self.assertEqual((self.replies(), [state for *_, state in self.rows()]), ([], ["gone"]))
        self.assertEqual(self.google.calls("DELETE"), [])      # the calendar still has it, and its own request may take that hour again
        self.lend(lotte(), bram("Entendu.", slot="2027-01-12T18:00"), nora())
        self.google.asked.clear()
        self.later()
        self.work()
        self.assertEqual((self.seen(), [state for *_, state in self.rows()], len(self.google.events)), (("answered", "done"), ["booked"], 1))

    def test_an_appointment_that_was_told_is_kept_though_the_database_goes_away(self):
        self.ask("Le 12 à 18 h me va.")
        self.lend(lotte(), bram("Merci.", slot="2027-01-12T18:00"), nora())
        keep, fell = self.suite.keep, []

        def falls(*args):
            if not fell:
                fell.append(1)
                raise sqlite3.OperationalError("away")
            return keep(*args)
        with mock.patch.object(self.suite, "keep", falls), mock.patch.object(self.team_.stopped, "wait", return_value=False):
            self.work()
        self.suite.sweep(NOW + google.HELD)
        self.assertEqual((self.rows()[0][2], len(self.google.events), len(self.owner)), ("booked", 1, 1))

    def test_a_second_appointment_leaves_the_one_that_took_place(self):
        self.book(slot="2027-01-05T18:00")
        self.now = at(2027, 1, 6, 9, 0)
        self.store.write(secret(1), "net1", "Encore un, le 12 à 18 h ?", self.now)
        self.lend(lotte(), bram("Entendu.", slot="2027-01-12T18:00"), nora())
        self.work()
        self.suite.sweep(self.now)
        self.assertEqual(([state for *_, state in self.rows()], len(self.google.events)), (["booked"] * 2, 2))

    def test_what_a_stopped_server_left_or_a_deleted_request_had_is_taken_out(self):
        self.book()
        with closing(self.store.connect()) as db, db:
            db.execute("INSERT INTO appointments VALUES ('lost', 1, ?, ?, ?, 'held')", (NOW, NOW + 1, NOW))
        self.suite.sweep(NOW + 60)
        self.assertEqual(len(self.rows()), 2)
        self.suite.sweep(NOW + google.HELD)         # Google never had it: 404 is as good
        self.assertEqual((len(self.rows()), self.suite.trouble), (1, {}))
        self.store.manage(1, "delete", NOW)
        self.suite.sweep(NOW + google.HELD)
        self.assertEqual((self.rows(), self.google.events), ([], {}))

    def test_nobody_fills_the_calendar(self):
        self.book()
        self.ask(n=2)
        self.assertNotIn("2027-01-12T18:00", self.suite.brief(2, "fr", NOW)[1])
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE threads SET client=(SELECT client FROM threads WHERE id=1) WHERE id=2")
        self.assertEqual(self.suite.brief(2, "fr", NOW)[1], {})         # one for each writer
        self.ask(n=3)
        with closing(self.store.connect()) as db, db:
            db.executemany("INSERT INTO appointments VALUES (?, 1, ?, ?, ?, 'booked')", [(f"e{n}", NOW + n, NOW + 90000, NOW) for n in range(google.AT_MOST - 1)])
        self.assertEqual(self.suite.brief(3, "fr", NOW)[1], {})

    def test_without_hours_no_agent_hears_of_an_appointment(self):
        self.ask()
        self.lend(lotte(), bram(), nora(), conf={"hours": {}, "minutes": 30})
        self.work()
        self.assertEqual(self.seen(), ("answered", "done"))
        self.assertNotIn("slot", json.dumps(self.claude.calls, default=str))
        self.assertIn("Maintenance le 12 janvier.", self.sent(1))
        self.assertNotIn("Maintenance", self.sent(0))       # Lotte only sorts

    def test_the_words_of_the_code_could_themselves_be_sent(self):
        for lang in ("fr", "nl", "en"):
            said = cast.BOOKED[lang].format(when=google.when(NOW, lang, BRUSSELS), minutes=30, link="")
            self.assertEqual((guard.blocked(said), guard.blocked(cast.CANCELLED[lang])), ([], []))


class ServedTests(test_team_wiring.ServeTests):
    """serve --support-google. The tests of the class above are its own."""
    for name in dir(test_team_wiring.ServeTests):
        if name.startswith("test_"):
            locals()[name] = None
    del name

    def test_the_flag_the_setting_and_the_key_are_all_needed(self):
        (self.dir / "google.key").write_text(json.dumps(KEY), encoding="utf-8")
        flags, on = ("--support-team", "--support-google"), {"google": {"enabled": True, "hours": {"tue": "18:00-20:00"}}}
        with mock.patch.dict("os.environ", MESHINSIGHT_GOOGLE_KEY_FILE=str(self.dir / "google.key")):
            support, log = self.serve(*flags, conf=on)
            self.assertEqual((support.team.suite.key, support.team.mind.suite, log), (KEY, ("notes", "appointments"), ""))
            for given, conf in ((flags, {}), (flags[:1], on)):
                support, log = self.serve(*given, conf=conf)
                self.assertEqual((support.team.suite, support.team.admin()["google"], log), (None, None, ""))
        with mock.patch.dict("os.environ", MESHINSIGHT_GOOGLE_KEY_FILE=str(self.dir / "none")):
            support, log = self.serve(*flags, conf=on)
        self.assertIsNone(support.team.suite)
        self.assertRegex(log, r"^Support Google disabled: no Google key can be read in .*none \(FileNotFoundError\)\n$")


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class AdminTests(test_team_wiring.AdminTests):
    for name in dir(test_team_wiring.AdminTests):
        if name.startswith("test_"):
            locals()[name] = None
    del name

    def test_the_owner_reads_what_google_does(self):
        crew = self.support.team = self.team()
        self.ask()
        state = {"trouble": {}, "at": time.time(), "docs": 2, "characters": 10, "cut": False, "bookable": True, "appointments": [{"thread": 1, "start": NOW}]}
        crew.suite = NS(status=lambda now: state)
        page = self.read()
        self.assertRegex(page["facts"][-1], r"Google Workspace\|Lu .*2 documents de notes\. Rendez-vous :\|.*2027.*demande 1")
        self.assertEqual(page["verdict"], "")
        state.update(trouble={"calendar": "key"}, appointments=[], cut=True)
        page = self.read()
        self.assertIn("Panne : l’agenda (accès refusé, relancez deploy/google/setup.py)", page["facts"][-1])
        self.assertIn("n’en lisent que le début", page["facts"][-1])
        self.assertEqual(page["verdict"], "Google Workspace est en panne")


class PublishedTests(unittest.TestCase):
    def test_google_is_described_only_where_the_team_uses_it(self):
        cfg = {**load_config(None)}
        with nokey.awake(), mock.patch.dict("os.environ", nokey.ADMIN):
            for conf, on, books in (({}, False, False), ({"enabled": True}, True, False), ({"enabled": True, "hours": {"tue": "18:00-20:00"}}, True, True)):
                anchors = []
                for lang in PRIVACY_PAGES:
                    page = render_privacy(lang, {**cfg, "team": {"google": conf}}).replace("\u00a0", " ")
                    with self.subTest(lang=lang, conf=conf):
                        self.assertNotRegex(page, r"\{\w+\}\}?")
                        anchors.append(re.findall(r'id="([\w-]+)"', page))
                        self.assertLessEqual(set(re.findall(r'href="#([\w-]+)"', page)), set(anchors[-1]))
                        self.assertEqual(('id="support-google"' in page, page.count("Google Cloud EMEA Limited"), page.count('href="#support-google"'), "Google Meet" in page), (on, on, 3 * on, books))
                self.assertEqual(anchors[1:], anchors[:1] * 2)

    def test_telegram_is_said_to_hear_of_an_appointment_where_there_can_be_one(self):
        with nokey.awake(), mock.patch.dict("os.environ", nokey.ADMIN):
            for hours in ({}, {"tue": "18:00-20:00"}):
                for lang, said in (("fr", "s’il est pris, le jour"), ("nl", "bij een vastgelegde afspraak"), ("en", "if it is made, the day")):
                    page = render_privacy(lang, {**load_config(None), "support": {"telegram": True}, "team": {"google": {"enabled": True, "hours": hours}}})
                    self.assertEqual((said in page, "{meeting}" in page), (bool(hours), False), lang)

    def test_merle_speaks_of_appointments_only_where_they_exist(self):
        with nokey.awake(), mock.patch.dict("os.environ", nokey.ADMIN):
            for conf in ({}, {"enabled": True, "hours": {"tue": "18:00-20:00"}}):
                found = {c["source"] for c in corpus({**DEFAULT_CONFIG, "team": {"google": conf}}) if "endez-vous avec l’éditeur" in c["title"] + c["text"]}
                self.assertEqual(bool(found), bool(conf), found)
                self.assertEqual(any("Google Sheets" in c["text"] for c in corpus({**DEFAULT_CONFIG, "team": {"google": conf}})), bool(conf))


class SetupTests(unittest.TestCase):
    """deploy/google/setup.py: a browser that says yes, and the same stand-in of Google."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path, self.google = Path(folder.name) / "google.key", Google(self)
        (Path(folder.name) / "client.json").write_text(json.dumps({"installed": {"client_id": "id", "client_secret": "not-a-secret"}}), encoding="utf-8")
        self.client = str(Path(folder.name) / "client.json")
        asked = mock.patch.object(setup, "suite", lambda key: google.Suite(None, {"hours": {"mon": "09:00-10:00"}, "minutes": 30}, key, self.google.origins))
        asked.start()
        self.addCleanup(asked.stop)

    def browse(self, address):
        self.query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(address).query))

        def visit():
            back = self.query["redirect_uri"]
            with contextlib.suppress(urllib.error.HTTPError):
                urllib.request.urlopen(f"{back}/?state=another&code=stolen").close()
            urllib.request.urlopen(f"{back}/?" + urllib.parse.urlencode({"state": self.query["state"], **self.says})).close()
        threading.Thread(target=visit, daemon=True).start()

    def run_(self, *args, says=None):
        self.says, out = says or {"code": "yes"}, io.StringIO()
        with mock.patch.object(setup.consent, "__defaults__", (self.browse, 20)), contextlib.redirect_stdout(out):
            code = setup.main(["--key", str(self.path), *args])
        return code, out.getvalue()

    def test_everything_is_made_once_and_the_file_is_the_owners_alone(self):
        self.google.fail = {"/upload/": (500, {})}
        with self.assertRaisesRegex(SystemExit, "Google ne répond pas"):
            self.run_("--client", self.client)
        self.google.fail = {}
        code, said = self.run_("--client", self.client)
        self.assertEqual((code, self.google.made), (0, ["calendar", "folder", "document", "document", "spreadsheet"]))
        key = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual((set(key), key["refresh_token"], self.path.stat().st_mode & 0o777), ({*google.NEEDED, "notes", "scope"}, "fresh", 0o600))
        self.assertNotRegex(said, "fresh|not-a-secret|yes")
        self.assertIn("Prêt", said)
        self.assertEqual(self.google.events, {})        # the trial of the video call is gone
        exchange = [dict(urllib.parse.parse_qsl(call[3])) for call in self.google.calls("/token") if "authorization_code" in call[3]][-1]
        proof = base64.urlsafe_b64encode(hashlib.sha256(exchange["code_verifier"].encode()).digest()).decode().rstrip("=")
        self.assertEqual((exchange["code"], self.query["code_challenge"], self.query["code_challenge_method"], set(self.query["scope"].split())), ("yes", proof, "S256", set(setup.SCOPES)))
        self.run_("--client", self.client)
        self.assertEqual(len(self.google.made), 5)
        self.assertEqual((self.run_()[0], json.loads(self.path.read_text(encoding="utf-8")) == key), (0, True))      # without the file of the client, which Google gives once
        self.assertEqual(self.run_("--doc", "Atelier")[0], 0)
        self.assertEqual(len(self.google.made), 6)

    def test_no_or_half_a_yes_writes_nothing(self):
        with self.assertRaisesRegex(SystemExit, "refusé"):
            self.run_("--client", self.client, says={"error": "access_denied"})
        self.google.scope = setup.SCOPES[0]
        with self.assertRaisesRegex(SystemExit, "Il manque 2"):
            self.run_("--client", self.client)
        self.assertFalse(self.path.exists())
        self.google.scope = " ".join(setup.NEEDED)          # the owner may refuse the right to their main calendar, and the team works
        self.assertIn("le secrétariat ne lit ni ne change votre agenda principal", self.run_("--client", self.client)[1])
        self.assertNotIn(google.OWNED, json.loads(self.path.read_text(encoding="utf-8"))["scope"])
        self.path.unlink()
        for args in (("--check",), (), ("--client", str(self.path))):
            with self.assertRaises(SystemExit):
                self.run_(*args)

    def test_the_check_names_what_fails(self):
        self.path.write_text(json.dumps(KEY), encoding="utf-8")
        self.google.meets = False
        with mock.patch("time.sleep"):
            code, said = self.run_("--check")
        self.assertEqual((code, "✓ notes" in said, "✗ appel vidéo" in said, "✓ registre" in said, self.google.events), (1, True, True, True, {}))


if __name__ == "__main__":
    unittest.main()
