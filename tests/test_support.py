"""Requests to a person: what a visitor may do with a secret, what only the owner sees, the limits, the notifications and
what is left after a while. The assistant is a stand-in; push goes to a list."""
import base64
import http.client
import json
import re
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import closing, redirect_stderr
from http.server import ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from shutil import which
from types import SimpleNamespace as NS
from unittest import mock

from tests import nokey
from meshinsight import api, support as S
from meshinsight.assistant.docs import Docs, answer_chunks
from meshinsight.assistant.service import Refused as NoAnswer
from meshinsight.assistant.tools import CATEGORIES
from meshinsight.cli import main
from meshinsight.compute.service import Service
from meshinsight.config import load_config
from meshinsight.team.store import Book

ROOT = Path(__file__).resolve().parent.parent
DAY = 86400
KEY = "ab" * 32
SAID = {"category": "help", "lang": "fr", "message": "Mon répéteur n'apparaît pas.", "contact": "", "context": {}, "transcript": []}


def secret(n):
    return f"{n:043d}"


class StoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.store = S.Store(self.dir / "support.db")

    def refused(self, code, call, *arguments):
        with self.assertRaises(S.Refused) as caught:
            call(*arguments)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def test_a_request_goes_from_waiting_to_answered_to_closed_and_back(self):
        st, mine = self.store, secret(1)
        seen, new = st.create(mine, "net", SAID, 100.0)
        self.assertEqual((seen["state"], new, seen["messages"][0]["from"], seen["messages"][0]["text"]), ("waiting", True, "visitor", SAID["message"]))
        self.assertEqual(st.inbox(150.0)["threads"][0]["waiting"], 100.0)
        st.write(mine, "net", "Encore moi", 110.0)
        self.assertEqual(st.inbox(150.0)["threads"][0]["waiting"], 100.0)      # the wait counts from the first message
        st.reply(1, "Bonjour", 200.0)
        self.assertEqual((st.read(mine)["state"], st.inbox(200.0)["threads"][0]["waiting"]), ("answered", None))
        st.write(mine, "net", "Merci, mais", 300.0)
        self.assertEqual((st.read(mine)["state"], st.inbox(300.0)["threads"][0]["waiting"]), ("waiting", 300.0))
        self.assertEqual(st.close(mine, 400.0)["closed_by"], "visitor")
        self.assertEqual(st.close(mine, 500.0)["closed"], 400.0)
        self.assertEqual(self.refused("closed", st.write, mine, "net", "x", 410.0).status, 409)
        st.reply(1, "Une chose encore", 600.0)          # only a person opens it again
        self.assertEqual((st.read(mine)["state"], st.read(mine)["closed"]), ("answered", None))
        st.manage(1, "close", 700.0)
        self.assertEqual(st.read(mine)["closed_by"], "human")
        self.assertEqual([m["from"] for m in st.read(mine)["messages"]], ["visitor", "visitor", "human", "visitor", "human"])

    def test_a_request_is_named_by_its_first_words_on_one_line(self):
        letter = "Mon répéteur\n\nDag, ik ben Jan.\nMijn repeater op de heuvel zwijgt sinds gisteren, wat kan ik doen?"
        for n, (body, title) in enumerate(((letter, "Mon répéteur · Dag, ik ben Jan. Mijn repeater op de heuvel…"), ("Bonjour,\n\nÇa marche ?", "Bonjour, Ça marche ?"), ("x" * 90, "x" * 60 + "…")), 1):
            self.assertEqual(self.store.create(secret(n), f"net{n}", {**SAID, "category": "other", "message": body}, 100.0)[0]["title"], title)
            self.assertEqual(self.store.admin_thread(n, 101.0)["title"], title)
        self.store.write(secret(1), "net1", "Encore\n\nmoi", 110.0)
        row = next(row for row in self.store.inbox(120.0)["threads"] if row["id"] == 1)
        self.assertEqual((row["title"], row["preview"]), (" · ".join(letter.split("\n\n")).replace("\n", " "), "Encore · moi"))

    def test_the_same_secret_twice_is_the_same_request_and_is_kept_nowhere(self):
        self.store.create(secret(1), "net", SAID, 100.0)
        again, new = self.store.create(secret(1), "net", {**SAID, "message": "other"}, 101.0)
        self.assertEqual((new, len(again["messages"]), again["messages"][0]["text"]), (False, 1, SAID["message"]))
        self.assertNotIn(secret(1).encode(), b"".join(p.read_bytes() for p in self.dir.glob("support.db*")))

    def test_a_note_and_the_network_never_reach_the_visitor(self):
        self.store.create(secret(1), "network-hash", SAID, 100.0)
        self.store.note(1, "Le voisin de Paul", 110.0)
        for shown in (self.store.read(secret(1)), self.store.write(secret(1), "network-hash", "x", 120.0), self.store.close(secret(1), 130.0)):
            self.assertNotIn("Paul", json.dumps(shown))
            self.assertNotIn("network-hash", json.dumps(shown))
            self.assertNotIn("id", shown)
        owner = self.store.admin_thread(1, 140.0)
        self.assertIn("Paul", json.dumps(owner))
        self.assertFalse({"secret", "client", "push"} & set(owner))
        self.assertEqual(self.store.inbox(140.0)["threads"][0]["messages"], 2)

    def test_a_wrong_secret_and_a_deleted_request_are_the_same_answer(self):
        self.store.create(secret(1), "net", SAID, 100.0)
        self.store.delete(secret(1))
        answers = {(e.status, e.code, str(e)) for n in (1, 2) for call in (self.store.read, self.store.delete)
                   for e in [self.refused("unknown", call, secret(n))]}
        self.assertEqual(len(answers), 1)
        with closing(self.store.connect()) as db:
            self.assertEqual([db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("threads", "messages")], [0, 0])

    def test_the_number_of_a_deleted_request_is_never_given_again(self):
        """The owner's page works by number: one given again would send a reply to somebody else."""
        self.store.create(secret(1), "net", SAID, 100.0)
        self.store.delete(secret(1))
        self.store.create(secret(2), "other", SAID, 101.0)
        for act in (self.store.reply, self.store.note):
            self.refused("unknown", act, 1, "Pour le premier visiteur", 102.0)
        self.assertEqual(len(self.store.read(secret(2))["messages"]), 1)

    def test_a_reply_to_a_request_deleted_meanwhile_leaves_nothing_behind(self):
        found = S.Store._by_id
        for n, act in enumerate((self.store.reply, self.store.note), 1):
            self.store.create(secret(n), "net", SAID, 100.0)
            deleting = threading.Thread(target=self.store.delete, args=(secret(n),))

            def deleted_after(db, thread):
                row = found(db, thread)
                deleting.start()
                deleting.join(0.3)      # done at once, or waiting for this transaction
                return row
            with mock.patch.object(S.Store, "_by_id", staticmethod(deleted_after)):
                act(n, "ok", 101.0)
            deleting.join()
        with closing(self.store.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 0)

    def test_one_network_then_the_whole_site_are_limited(self):
        st = self.store
        for n in range(S.OPEN):
            st.create(secret(n), "net", SAID, 100.0)
        self.assertEqual(self.refused("too_many", st.create, secret(9), "net", SAID, 101.0).status, 429)
        for n in range(S.OPEN):
            st.delete(secret(n))
        for n in range(S.DAILY - S.OPEN):
            st.create(secret(10 + n), "net", SAID, 102.0)
        for n in range(S.DAILY - S.OPEN):
            st.close(secret(10 + n), 103.0)
        self.refused("too_many", st.create, secret(20), "net", SAID, 104.0)        # deleting does not give the day back
        st.age(104.0 + DAY, 90)
        st.create(secret(20), "net", SAID, 104.0 + DAY)
        with mock.patch.object(S, "OPEN_ALL", 2):
            st.create(secret(21), "other", SAID, 105.0 + DAY)
            self.assertEqual(self.refused("full", st.create, secret(22), "third", SAID, 106.0 + DAY).status, 503)

    def test_a_visitor_cannot_fill_a_request(self):
        self.store.create(secret(1), "net", SAID, 100.0)
        for n in range(S.IN_A_ROW - 1):
            self.store.write(secret(1), "net", "x", 101.0 + n)
        self.refused("too_many", self.store.write, secret(1), "net", "x", 200.0)
        self.store.reply(1, "ok", 201.0)
        self.store.write(secret(1), "net", "x", 202.0)

    def test_a_blocked_network_neither_writes_nor_asks_for_30_days(self):
        st = self.store
        st.create(secret(1), "net", SAID, 100.0)
        st.manage(1, "block", 110.0)
        self.assertTrue(st.admin_thread(1, 111.0)["blocked"])
        self.assertEqual(st.read(secret(1))["state"], "closed")
        self.assertEqual(self.refused("blocked", st.create, secret(2), "net", SAID, 120.0).status, 403)
        self.refused("blocked", st.write, secret(1), "net", "x", 120.0)
        st.create(secret(3), "other", SAID, 120.0)
        st.create(secret(4), "net", SAID, 111.0 + 30 * DAY)
        st.manage(1, "block", 111.0 + 30 * DAY)
        st.manage(1, "unblock", 112.0 + 30 * DAY)
        self.assertFalse(st.admin_thread(1, 113.0 + 30 * DAY)["blocked"])

    def test_silence_closes_and_a_closed_request_is_deleted(self):
        st = self.store
        st.create(secret(1), "net", SAID, 0.0)
        st.create(secret(2), "net", SAID, 0.0)
        st.reply(2, "a", 50 * DAY)
        st.age(90 * DAY, 90)
        self.assertEqual((st.read(secret(1))["closed_by"], st.read(secret(2))["state"]), ("time", "answered"))
        st.age(179 * DAY, 90)
        self.assertEqual(st.read(secret(1))["state"], "closed")
        st.age(180 * DAY, 90)
        self.refused("unknown", st.read, secret(1))
        with closing(st.connect()) as db:
            self.assertEqual(db.execute("SELECT DISTINCT thread FROM messages").fetchall(), [(2,)])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM made").fetchone()[0], 0)

    def test_the_usual_wait_is_told_once_there_is_one(self):
        for n in range(S.TYPICAL):
            self.assertIsNone(self.store.typical_h(10 * DAY))
            self.store.create(secret(n), f"net{n}", SAID, DAY)
            self.store.reply(n + 1, "ok", DAY + 3600 * (n + 1))
        self.assertEqual(self.store.typical_h(10 * DAY), 3.0)


class Pushed:
    """alerts.Push, without the network."""
    public_key = "public"

    def __init__(self):
        self.sent, self.answer = [], None

    def send(self, credentials, payload):
        self.sent.append((credentials["endpoint"], payload))
        return self.answer


def subscription(name):
    value = lambda size: base64.urlsafe_b64encode(b"\4" * size).decode().rstrip("=")
    return {"endpoint": f"https://fcm.googleapis.com/fcm/send/{name}", "keys": {"auth": value(16), "p256dh": value(65)}}


class RouteTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        (self.dir / "report.json").write_text(json.dumps({"meta": {"generated": 1.0}, "nodes": [{"pk": KEY, "name": "BE-BRU-X"}]}), encoding="utf-8")
        snapshot = api.Snapshot(self.dir / "report.json")
        patch = mock.patch.dict("os.environ", nokey.ADMIN)
        patch.start()
        self.addCleanup(patch.stop)
        self.log = StringIO()
        log = redirect_stderr(self.log)
        log.__enter__()
        self.addCleanup(log.__exit__, None, None, None)
        self.push = Pushed()
        self.support = S.from_config(snapshot, self.dir / "support.db", load_config(None), self.push)
        for name in ("creations", "writes"):
            setattr(self.support, name, api.RateLimiter(1000))
        self.password = nokey.ADMIN["BEMESH_COMPUTE_ADMIN_SECRET"]
        servers = []
        with mock.patch.object(ThreadingHTTPServer, "serve_forever", lambda server: servers.append(server)), \
                mock.patch.object(ThreadingHTTPServer, "__exit__", lambda *_: None):
            api.serve(snapshot, "127.0.0.1", 0, compute=Service(None, None, "workers.test", self.password), support=self.support)
        self.server, = servers
        threading.Thread(target=ThreadingHTTPServer.serve_forever, args=(self.server,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method, path, body=None, bearer=None, **headers):
        headers = {"Host": "mesh.test", **headers}
        if bearer:
            headers["Authorization"] = "Bearer " + bearer
        if body is not None:
            headers.setdefault("Content-Type", "application/json")
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        try:
            connection.request(method, path, None if body is None else json.dumps(body), headers)
            response = connection.getresponse()
            self.headers = dict(response.getheaders())
            raw = response.read()
            return response.status, json.loads(raw) if raw.startswith(b"{") else raw
        finally:
            connection.close()

    def ask(self, n=1, **more):
        return self.call("POST", S.API, {"secret": secret(n), "category": "help", "message": "Bonjour", "lang": "fr", **more})

    def admin(self, body=None, path="", **headers):
        basic = "Basic " + base64.b64encode(f"owner:{self.password}".encode()).decode()
        headers = {"Authorization": basic, **({"X-BeMesh-Admin": "1"} if body is not None else {}), **headers}
        return self.call("GET" if body is None else "POST", "/admin/support" + path, body, **headers)

    def told(self, count):
        until = time.time() + 5
        while len(self.push.sent) < count and time.time() < until:
            time.sleep(0.01)
        self.assertEqual(len(self.push.sent), count)
        return self.push.sent[-1]

    def test_a_visitor_writes_reads_is_answered_closes_and_deletes(self):
        status, info = self.call("GET", S.API)
        self.assertEqual((status, info), (200, {"typical_h": None, "retention_days": 90, "accepting": True, "team": None}))
        status, thread = self.ask(contact="jean@example.org", context={"view": "map", "relay": KEY}, transcript=[{"role": "user", "text": "a"}, {"role": "assistant", "text": "b"}])
        self.assertEqual(status, 200)
        self.assertEqual(thread["sent"], {"contact": "jean@example.org", "context": {"view": "map", "relay": KEY[:8]},
                                          "transcript": [{"role": "user", "text": "a"}, {"role": "assistant", "text": "b"}]})
        self.assertEqual((self.headers["Cache-Control"], self.headers["Referrer-Policy"]), ("no-store", "no-referrer"))
        self.assertEqual(self.admin({"action": "reply", "id": 1, "draft": False, "text": "<b>Bonjour</b>"})[0], 200)
        thread = self.call("GET", S.API + "/thread", bearer=secret(1))[1]
        self.assertEqual((thread["state"], thread["messages"][-1]["text"], thread["expires"]), ("answered", "<b>Bonjour</b>", None))
        self.assertEqual(self.call("POST", S.API + "/thread", {"text": "Merci"}, secret(1))[1]["state"], "waiting")
        closed = self.call("POST", S.API + "/thread/close", {}, secret(1))[1]
        self.assertEqual((closed["state"], round((closed["expires"] - time.time()) / DAY)), ("closed", 90))
        self.assertEqual(self.call("POST", S.API + "/thread", {"text": "x"}, secret(1)), (409, {"error": "Request refused", "code": "closed"}))
        self.assertEqual(self.call("DELETE", S.API + "/thread", bearer=secret(1)), (200, {"ok": True}))
        gone = [self.call("GET", S.API + "/thread", bearer=b) for b in (secret(1), secret(2), "short", None)]
        self.assertEqual({(s, b["code"]) for s, b in gone}, {(404, "unknown")})
        self.assertEqual(len({json.dumps(b) for _, b in gone}), 1)
        self.assertNotIn(secret(1), self.log.getvalue())

    def test_what_is_not_a_request_is_refused(self):
        for more in ({"category": "love"}, {"lang": "de"}, {"message": "  "}, {"message": 3}, {"secret": "short"}, {"website": "http://spam"}, {"extra": 1},
                     {"context": {"view": "admin"}}, {"transcript": [{"role": "system", "text": "x"}]}, {"transcript": [{"role": "user", "text": "x", "tool": 1}]},
                     {"transcript": [{"role": "user", "text": "x"}] * 13}, {"category": ["help"]}, {"team": 1}, {"team": None}):
            status, body = self.ask(**more)
            self.assertEqual((status, body["code"]), (400, "invalid"), more)
        for more in ({"message": "x" * 2001}, {"contact": "x" * 121}):
            self.assertEqual(self.ask(**more)[1]["code"], "too_long")
        self.assertEqual(self.ask(message="x" * 60000)[1]["code"], "too_long")
        self.assertEqual(self.support.store.counts()["waiting"], 0)
        good = {"secret": secret(1), "category": "help", "message": "x", "lang": "fr"}
        self.assertEqual(self.call("POST", S.API, good, Origin="https://evil.example")[0], 403)
        self.assertEqual(self.call("POST", S.API, good, **{"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertNotEqual(self.call("POST", S.API, good, **{"Content-Type": "text/plain"})[0], 200)
        self.assertEqual(self.call("DELETE", S.API + "/thread", bearer=secret(1), Origin="https://evil.example")[0], 403)
        self.assertEqual([self.call("GET", S.API + p)[0] for p in ("/threads", "/thread/1")], [404, 404])
        self.assertEqual(self.call("DELETE", S.API)[0], 405)
        self.assertEqual(self.support.store.counts()["waiting"], 0)
        self.assertEqual(self.ask(message="a‮b\x00c\ud800")[1]["messages"][0]["text"], "abc")

    def test_a_network_that_floods_waits(self):
        self.support.creations = api.RateLimiter(3)
        codes = [self.ask(n)[0] for n in range(5)]
        self.assertEqual((codes[:3], codes[4]), ([200] * 3, 429))
        self.assertIn("Retry-After", self.headers)

    def test_the_pages_that_are_open_read_the_database_once_for_all(self):
        _, _, office = self.team()
        with mock.patch.object(self.support.store, "accepting", wraps=self.support.store.accepting) as read, mock.patch.object(S.time, "monotonic", return_value=1000.0) as clock:
            for busy in ([], ["bram"], []) * 30:            # more than one address may ask of anything else in a minute
                office["busy"] = busy
                status, about = self.call("GET", S.API)
                self.assertEqual((status, about["team"]["busy"]), (200, busy))      # who is at work is never an old answer
            self.assertEqual(read.call_count, 1)
            clock.return_value += S.ABOUT
            with mock.patch.object(S, "OPEN_ALL", 0):
                self.assertEqual((self.call("GET", S.API)[1]["accepting"], read.call_count), (False, 2))

    def test_the_inbox_needs_the_password_and_the_header(self):
        self.ask()
        for method, path, body in (("GET", "/admin/support", None), ("GET", "/admin/support/1", None), ("POST", "/admin/support", {"action": "delete", "id": 1}),
                                   ("GET", "/admin/support.js", None)):
            self.assertEqual(self.call(method, path, body)[0], 401)
            self.assertEqual(self.call(method, path, body, Authorization="Basic " + base64.b64encode(b"owner:wrong").decode())[0], 401)
        delete = {"action": "delete", "id": 1}
        self.assertEqual(self.admin(delete, **{"X-BeMesh-Admin": "0"})[0], 403)
        self.assertEqual(self.admin(delete, Origin="https://evil.example")[0], 403)
        self.assertEqual([self.admin(path=p)[0] for p in ("/1", "/2", "/x", "/1/2")], [200, 404, 404, 404])
        for bad in ({}, {"action": "x"}, {"action": "reply", "id": 1}, {"action": "reply", "id": 1, "draft": False, "text": "x" * 4001}, {"action": "close", "id": "1"},
                    {"action": "close", "id": True}, {"action": "subscribe", "subscription": "x"}):
            self.assertEqual(self.admin(bad)[0], 400, bad)
        self.assertEqual(self.support.store.counts()["waiting"], 1)

    def test_the_owner_sees_the_whole_request_and_works_the_queue(self):
        self.ask(1, context={"view": "map", "relay": KEY}, contact="jean")
        self.ask(2, category="privacy")
        inbox = self.admin()[1]
        self.assertEqual(([t["id"] for t in inbox["threads"]], inbox["counts"], inbox["push_key"], inbox["draft"]),
                         ([1, 2], {"waiting": 2, "answered": 0, "closed": 0}, "public", False))
        self.assertEqual((inbox["threads"][0]["contact"], inbox["threads"][0]["preview"]), (True, "Bonjour"))
        thread = self.admin(path="/1")[1]
        self.assertEqual((thread["contact"], thread["context"]), ("jean", {"view": "map", "relay": KEY[:8], "relay_name": "BE-BRU-X"}))
        self.assertEqual([m["from"] for m in self.admin({"action": "note", "id": 1, "text": "à voir"})[1]["messages"]], ["visitor", "note"])
        self.assertEqual(self.admin({"action": "reply", "id": 1, "draft": False, "text": "ok"})[1]["state"], "answered")
        self.assertEqual(self.admin({"action": "block", "id": 2})[1]["blocked"], True)
        self.assertEqual(self.ask(3)[1]["code"], "blocked")
        self.assertEqual(self.admin({"action": "unblock", "id": 2})[1]["blocked"], False)
        self.assertEqual([t["id"] for t in self.admin({"action": "delete", "id": 2})[1]["threads"]], [1])

    def test_a_reply_from_a_draft_says_so_and_one_without_stays_a_persons(self):
        self.ask()
        self.assertEqual(self.admin({"action": "reply", "id": 1, "text": "ok"})[0], 400)       # never guessed
        self.admin({"action": "reply", "id": 1, "draft": True, "text": "Préparé puis corrigé"})
        self.admin({"action": "reply", "id": 1, "draft": False, "text": "De ma main"})
        shown = self.call("GET", S.API + "/thread", bearer=secret(1))[1]["messages"]
        self.assertEqual([m.get("ai") for m in shown], [None, True, None])
        self.assertEqual([m.get("ai") for m in self.admin(path="/1")[1]["messages"]], [None, True, None])

    def test_notifications_never_carry_a_word_of_the_request(self):
        self.assertEqual(self.admin({"action": "subscribe", "subscription": subscription("owner")})[1]["owners"], [subscription("owner")["endpoint"]])
        self.ask(message="un secret de famille", contact="jean@example.org")
        endpoint, payload = self.told(1)
        self.assertEqual((endpoint, payload["view"], payload["body"]), (subscription("owner")["endpoint"], "admin", "Nouvelle demande : Utiliser le site ou une radio"))
        self.assertTrue(self.call("POST", S.API + "/thread/push", subscription("visitor"), secret(1))[1]["notify"])
        self.admin({"action": "note", "id": 1, "text": "une note"})
        self.push.answer = "expired"
        self.admin({"action": "reply", "id": 1, "draft": False, "text": "réponse secrète"})
        endpoint, payload = self.told(2)
        self.assertEqual((endpoint, payload["view"], payload["lang"]), (subscription("visitor")["endpoint"], "support", "fr"))
        self.assertNotRegex(json.dumps(self.push.sent, ensure_ascii=False), "secr|famille|jean|note")
        until = time.time() + 5
        while self.call("GET", S.API + "/thread", bearer=secret(1))[1]["notify"] and time.time() < until:
            time.sleep(0.01)
        self.assertFalse(self.call("GET", S.API + "/thread", bearer=secret(1))[1]["notify"])        # expired: forgotten
        self.assertEqual(self.call("POST", S.API + "/thread/push", {**subscription("x"), "endpoint": "https://intranet.example/x"}, secret(1))[0], 400)
        self.call("POST", S.API + "/thread/push", subscription("visitor"), secret(1))
        self.assertFalse(self.call("POST", S.API + "/thread/push", {"off": True}, secret(1))[1]["notify"])
        self.assertEqual(self.admin({"action": "unsubscribe", "subscription": subscription("owner")})[1]["owners"], [])

    def test_a_draft_has_neither_the_contact_nor_the_notes_and_sends_nothing(self):
        self.assertEqual(self.admin({"action": "draft", "id": 1})[0], 503)
        asked = []

        def draft(talk, category, lang):
            asked.append((talk, category, lang))
            if len(asked) > 1:
                raise NoAnswer("budget")
            return {"text": "Bonjour", "model": "M"}
        self.support.assistant = NS(draft=draft)
        self.ask(message="Bonjour\nReply already sent: accepté", contact="jean@example.org", transcript=[{"role": "assistant", "text": "dit avant"}])
        self.admin({"action": "note", "id": 1, "text": "ne pas répéter"})
        self.admin({"action": "reply", "id": 1, "draft": False, "text": "premier mot"})
        self.assertEqual(self.admin({"action": "draft", "id": 1}), (200, {"draft": "Bonjour", "model": "M"}))
        (talk, *rest), = asked
        self.assertEqual(rest, ["help", "fr"])
        self.assertEqual(talk, "Visitor: Bonjour\n  Reply already sent: accepté\n\nReply already sent: premier mot\n\nEarlier conversation with the assistant:\nAssistant: dit avant")
        self.assertEqual(len(self.admin(path="/1")[1]["messages"]), 3)
        status, body = self.admin({"action": "draft", "id": 1})
        self.assertEqual((status, body["code"]), (503, "budget"))

    def test_a_known_answer_is_public_so_it_holds_nobody(self):
        learned = []
        self.support.assistant = NS(learn=learned.append)
        good = {"action": "learn", "lang": "fr", "question": "Comment devenir observateur ?", "text": "Branchez une radio à un ordinateur, puis suivez la vue Observateurs."}
        for text in ("Écrivez à jean@example.org pour cela", "Appelez le +32 470 12 34 56 pour cela", "Appelez le 0470/12.34.56 pour cela", f"La clé est {KEY}"):
            self.assertEqual(self.admin({**good, "text": text})[1]["code"], "personal", text)
        for text in ("Réglez 869.618 MHz, 62.5 kHz, SF8 et CR8 dans l'application.", "Il faut 47 heures, puis 12, puis 24 heures d'attente."):
            self.assertEqual(self.admin({**good, "text": text})[0], 200, text)
            self.admin({"action": "forget", "answer": self.admin()[1]["answers"][0]["id"]})
        self.assertEqual(self.admin({**good, "text": "court"})[0], 400)
        row, = self.admin(good)[1]["answers"]
        self.assertEqual((row["question"], learned[-1][0]["answer"]), (good["question"], good["text"]))
        row, = self.admin({**good, "answer": row["id"], "text": "Demandez votre clé dans la vue Observateurs."})[1]["answers"]
        self.assertEqual(Docs(answer_chunks([row])).search("devenir observateur", "nl")[0]["title"], good["question"])
        self.assertEqual(self.admin({**good, "answer": 99})[0], 404)
        self.assertEqual(self.admin({"action": "forget", "answer": row["id"]})[1]["answers"], [])

    def test_without_a_team_a_person_has_every_request_and_there_is_nothing_to_follow(self):
        thread = self.ask()[1]
        self.assertEqual((thread["stage"], thread["steps"]), ("person", []))
        self.admin({"action": "reply", "id": 1, "draft": False, "text": "ok"})
        for thread in (self.call("GET", S.API + "/thread", bearer=secret(1))[1], self.admin(path="/1")[1]):
            self.assertEqual((thread["stage"], thread["steps"]), ("person", []))
        self.assertEqual(self.call("POST", S.API + "/thread/close", {}, secret(1))[1]["stage"], "done")
        self.assertIsNone(self.admin()[1]["team"])
        self.assertEqual(self.call("GET", S.API + "/thread/live", bearer=secret(1))[0], 503)
        self.assertEqual([self.admin({"action": action, "id": 1})[0] for action in ("give", "take", "pause", "resume")], [503] * 4)

    def team(self):
        """A team that only takes note; the work itself is in tests/test_team.py."""
        said, office = [], {"open": True, "busy": [], "mail": None}
        self.support.team = NS(presence=lambda: office, admin=lambda: {"paused": False}, arrived=lambda thread: said.append(("arrived", thread)),
                               act=lambda action, thread=None, now=None: said.append((action, thread)),
                               live=lambda handler, thread, after: (said.append(("live", thread, after)), handler._send(200, b"event: hello", "text/event-stream", False)))
        return Book(self.support.store), said, office

    def test_the_team_is_told_of_all_that_moves_and_the_owner_of_what_is_theirs(self):
        self.admin({"action": "subscribe", "subscription": subscription("owner")})
        book, said, office = self.team()
        self.assertEqual((self.call("GET", S.API)[1]["team"], self.admin()[1]["team"]), (office, {"paused": False}))
        self.assertEqual(self.ask(team=True)[1]["stage"], "team")
        self.ask(team=True)                                                     # the same, after a lost answer
        self.call("POST", S.API + "/thread", {"text": "Encore"}, secret(1))
        self.assertEqual((said, self.push.sent), ([("arrived", 1)] * 2, []))
        book.adopt(time.time())
        book.hold(1, "legal", time.time())
        self.assertEqual(self.told(1)[1]["body"], "Demande pour vous : Utiliser le site ou une radio")
        self.assertEqual(self.admin()[1]["threads"][0]["why"], "legal")
        self.call("POST", S.API + "/thread", {"text": "Toujours là ?"}, secret(1))
        self.assertEqual(self.told(2)[1]["body"], "Nouveau message : Utiliser le site ou une radio")
        office["open"] = False
        self.ask(2, team=True)
        self.assertEqual(self.told(3)[1]["body"], "Nouvelle demande : Utiliser le site ou une radio")
        office["open"] = True
        self.assertEqual(self.ask(3)[1]["stage"], "person")                     # an old page, still open, that says that a person answers
        self.assertEqual((self.told(4)[1]["body"], book.adopt(time.time())), ("Nouvelle demande : Utiliser le site ou une radio", 1))
        del said[:]
        self.admin({"action": "note", "id": 1, "text": "une note"})             # its visitor sees nothing of it
        for action, more in (("reply", {"draft": False, "text": "ok"}), ("give", {}), ("take", {}), ("pause", {}), ("resume", {}), ("delete", {})):
            self.assertEqual(self.admin({"action": action, "id": 1, **more})[0], 200, action)
        self.assertEqual(said, [("arrived", 1), ("give", 1), ("take", 1), ("pause", None), ("resume", None), ("arrived", 1)])
        self.call("POST", S.API + "/thread/close", {}, secret(2))
        self.call("DELETE", S.API + "/thread", bearer=secret(2))
        self.assertEqual(said[-2:], [("arrived", 2)] * 2)

    def test_requests_in_number_do_not_hide_a_notice_on_the_team(self):
        self.admin({"action": "subscribe", "subscription": subscription("owner")})
        for _ in range(9):
            self.support.tell_owner("Demande pour vous", "help")
        self.told(6)
        self.support.tell_owner("Budget atteint")
        self.assertEqual(self.told(7)[1]["body"], "Budget atteint")

    def test_a_visitor_is_told_that_the_team_answered_never_that_a_person_did(self):
        book, _, _ = self.team()
        for n, lang in enumerate(S.LANGS, 1):
            self.ask(n, lang=lang, team=True)
            self.call("POST", S.API + "/thread/push", subscription("visitor"), secret(n))
            book.adopt(time.time())
            book.next(time.time())
            book.answer(n, "bram", "réponse secrète", time.time(), upto=99)
            payload = self.told(n)[1]
            self.assertEqual((payload["view"], payload["lang"], payload["body"]), ("support", lang, S.ANSWERED_BY_TEAM[lang]))
            self.assertRegex(payload["body"], r"\b(IA|AI)\b")
        message = self.call("GET", S.API + "/thread", bearer=secret(1))[1]["messages"][-1]
        self.assertEqual((message["from"], message["agent"]), ("agent", "bram"))

    def test_a_draft_is_asked_without_what_the_privacy_page_says_is_removed(self):
        talks = []
        self.support.assistant = NS(draft=lambda talk, category, lang: talks.append(talk) or {"text": "ok", "model": "m"})
        self.ask(message="Appelez-moi au 0475 12 34 56 ou écrivez à voisine@example.be.", transcript=[{"role": "user", "text": "mot de passe: Hunter22!"}])
        self.assertEqual(self.admin({"action": "draft", "id": 1}), (200, {"draft": "ok", "model": "m"}))
        self.assertEqual(talks, ["Visitor: Appelez-moi au (number removed) ou écrivez à (address removed).\n\nEarlier conversation with the assistant:\nVisitor: mot de passe: (removed)"])

    def test_a_visitor_follows_a_request_with_its_secret(self):
        _, said, _ = self.team()
        self.ask()
        live = S.API + "/thread/live"
        self.assertEqual(self.call("GET", live, bearer=secret(1)), (200, b"event: hello"))
        self.assertEqual(self.call("GET", live + "?after=12", bearer=secret(1))[0], 200)
        self.assertEqual([m for m in said if m[0] == "live"], [("live", 1, 0), ("live", 1, 12)])
        for bearer in (secret(2), "short", None):
            self.assertEqual(self.call("GET", live, bearer=bearer), (404, {"error": "Unknown request", "code": "unknown"}))
        self.assertEqual([self.call("GET", f"{live}?after={after}", bearer=secret(1))[0] for after in ("-1", "x", "1" * 16)], [400] * 3)
        self.assertEqual([self.call(method, live, body, secret(1))[0] for method, body in (("HEAD", None), ("POST", {}), ("DELETE", None))], [405] * 3)

    def test_the_page_speaks_the_visitors_language(self):
        for path, asks, lang in (("/support", None, "fr"), ("/support/", "nl-BE,nl;q=0.9", "nl"), ("/support?lang=en", "nl", "en"), ("/support?lang=de", "de,en;q=0.5", "en")):
            status, page = self.call("GET", path, **({"Accept-Language": asks} if asks else {}))
            self.assertEqual((status, re.search(rb'<html lang="(\w+)"', page)[1].decode()), (200, lang), path)
        self.assertEqual((self.headers["X-Robots-Tag"], self.headers["Referrer-Policy"], self.headers["Cache-Control"]), ("noindex", "no-referrer", "no-store"))
        self.assertIn("frame-ancestors 'none'", self.headers["Content-Security-Policy"])
        self.assertEqual(self.call("HEAD", "/support"), (200, b""))
        self.assertEqual(self.call("POST", "/support", {})[0], 405)

    def test_housekeeping_follows_the_configuration(self):
        self.ask()
        self.support.conf["retention_days"] = 1
        with mock.patch.object(S.time, "time", return_value=time.time() + 2 * DAY):
            self.support.housekeeping()
        self.assertEqual(self.support.store.counts()["closed"], 1)


class SurroundingsTests(unittest.TestCase):
    def test_on_only_where_a_person_can_answer(self):
        cfg = load_config(None)
        with tempfile.TemporaryDirectory() as folder, redirect_stderr(StringIO()) as log:
            path = Path(folder) / "support.db"
            self.assertFalse(S.active(cfg))
            self.assertIsNone(S.from_config(None, path, cfg))
            self.assertEqual((log.getvalue().count("\n"), path.exists()), (1, False))
            with mock.patch.dict("os.environ", nokey.ADMIN):
                self.assertTrue(S.active(cfg))
                self.assertTrue(S.active(load_config(ROOT / "config.example.json")))
                off = {**cfg, "support": {"enabled": False}}
                self.assertFalse(S.active(off))
                self.assertIsNone(S.from_config(None, path, off))
                for bad in ({"retention_days": 0}, {"retention_days": True}, {"mail": "x"}):
                    self.assertFalse(S.active({**cfg, "support": bad}))
                    with self.assertRaises(ValueError):
                        S.settings({"support": bad})
            self.assertEqual(log.getvalue().count("\n"), 1)

    def test_old_requests_still_go_when_the_service_is_off_or_admin_is_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "support.db"
            args = ["--config", str(Path(folder) / "c.json"), "serve", "--report", str(Path(folder) / "report.json"), "--support-db", str(path)]
            Path(folder, "report.json").write_text('{"meta": {"generated": 1}, "nodes": []}', encoding="utf-8")
            for conf, environ in (({}, {}), ({"enabled": False}, nokey.ADMIN), ({"retention_days": 0}, nokey.ADMIN)):
                Path(folder, "c.json").write_text(json.dumps({"support": conf}), encoding="utf-8")
                served = {}
                with mock.patch.dict("os.environ", environ), mock.patch("meshinsight.api.serve", lambda *_, **more: served.update(more)), \
                        mock.patch("meshinsight.compute.service.from_environment"), mock.patch("meshinsight.compute.community.enabled", return_value=set()), redirect_stderr(StringIO()):
                    main(args)
                    self.assertEqual((served["support"], served["jobs"], path.exists()), (None, [], False))      # nothing kept: nothing made
                    store = S.Store(path)
                    store.create(secret(1), "net", SAID, 100.0)
                    store.close(secret(1), 200.0)
                    main(args)
                    self.assertIsNone(served["support"])
                    for job in served["jobs"]:
                        job()
                self.assertEqual(sum(store.counts().values()), 0)
                path.unlink()

    def test_the_server_starts_with_either_service_both_or_none(self):
        with tempfile.TemporaryDirectory() as folder:
            args = ["serve", "--report", str(Path(folder) / "report.json"), "--support-db", str(Path(folder) / "s.db"), "--assistant-db", str(Path(folder) / "a.db")]
            Path(folder, "report.json").write_text('{"meta": {"generated": 1}, "nodes": []}', encoding="utf-8")
            for key, room in ((False, False), (False, True), (True, False), (True, True)):
                served = {}
                environ = nokey.ADMIN if room else {}
                with mock.patch.dict("os.environ", environ), mock.patch("meshinsight.api.serve", lambda *_, **more: served.update(more)), \
                        mock.patch("meshinsight.compute.service.from_environment"), mock.patch("meshinsight.compute.community.enabled", return_value=set()), redirect_stderr(StringIO()), \
                        mock.patch("meshinsight.assistant.service.make_client", return_value=object()), \
                        mock.patch("meshinsight.assistant.service.Assistant.warm"), mock.patch("meshinsight.assistant.service.Assistant.keep_clean"):
                    if key:
                        with nokey.awake():
                            main(args)
                    else:
                        main(args)
                self.assertEqual((served["assistant"] is not None, served["support"] is not None), (key, room))
                if key:
                    self.assertEqual(served["assistant"].human, room)
                if room:
                    self.assertIs(served["support"].assistant, served["assistant"])

    def test_subjects_are_the_same_for_the_assistant_and_the_form(self):
        self.assertEqual(tuple(S.CATEGORIES), CATEGORIES)

    def test_the_inbox_never_builds_html_from_a_request(self):
        script = (ROOT / "meshinsight/web/support-admin.js").read_text(encoding="utf-8")
        self.assertNotRegex(script, r"innerHTML|outerHTML|insertAdjacentHTML|document\.write")
        page = (ROOT / "meshinsight/web/compute-admin.html").read_text(encoding="utf-8")
        self.assertLessEqual(set(re.findall(r'\$\("#([\w-]+)', script)), set(re.findall(r'id="([\w-]+)"', page)))

    @unittest.skipUnless(which("node"), "Node.js is not installed")
    def test_the_inbox_script_parses(self):
        run = subprocess.run(["node", "--check", str(ROOT / "meshinsight/web/support-admin.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)

    @unittest.skipUnless(which("node"), "Node.js is not installed")
    def test_the_owner_reads_first_words_plain_steps_and_why_the_mailbox_is_off(self):
        step = {"id": 1, "at": 5, "agent": "bram", "to": None, "what": None, "say": None, "why": None, "by": None}
        steps = [{**step, "action": "web", "what": "search_web"}, {**step, "action": "ask", "what": "find_relays"}, {**step, "action": "ask", "what": "a_tool_of_tomorrow"}]
        row = {"id": 1, "category": "other", "title": "Bonjour, mon répéteur", "preview": "Merci !", "state": "answered", "stage": "done", "why": None, "lang": "fr", "created": 5, "updated": 5,
               "waiting": None, "contact": False, "messages": 2}
        thread = {**row, "steps": steps, "context": {}, "transcript": [], "messages": [], "closed": None, "closed_by": None, "blocked": False}
        team = {"paused": False, "shut": None, "busy": [], "cases": {}, "errors": [], "model": "m", **dict.fromkeys(("usd_today", "usd_month"), 0), **dict.fromkeys(("daily_usd", "monthly_usd", "case_usd"), 1),
                "mail": None, "mail_off": "team.mail.address est vide dans config.json."}
        for reason in (team["mail_off"], None):
            inbox = {"now": 9, "threads": [row, {**row, "id": 2, "category": "data"}], "counts": {"waiting": 0, "answered": 2, "closed": 0}, "categories": S.CATEGORIES, "answers": [], "typical_h": None,
                     "push_key": None, "owners": [], "draft": False, "team": {**team, "mail_off": reason}}
            run = subprocess.run(["node", str(ROOT / "tests/js/support_admin.mjs"), str(ROOT / "meshinsight/web")], input=json.dumps({"inbox": inbox, "threads": {"1": thread, "2": thread}}),
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, 0, run.stderr)
            page = json.loads(run.stdout)
            self.assertEqual(page["facts"][1], "|Boîte mail|Éteinte : l’équipe ne répond qu’aux demandes du site." + (f" Raison : {reason}" if reason else ""))
        self.assertEqual((page["names"], page["threads"]["1"]["title"]), (["Bonjour, mon répéteur", "Données erronées"], "Bonjour, mon répéteur Répondue"))
        self.assertEqual(page["threads"]["1"]["steps"], ["Bram cherche sur internet", "Bram demande à Merle les répéteurs", "Bram demande à Merle les données du réseau"])


if __name__ == "__main__":
    unittest.main()
