"""The ideas and bugs board: what visitors may do without an account, what only the owner may do,
the limits that stop a flood, and a page whose every string is translated."""
import html
import http.client
import json
import re
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from tests import nokey  # noqa: F401
from meshinsight import api, feedback as FB
from meshinsight.api import APIError
from meshinsight.render import render_feedback

WEB = Path(__file__).resolve().parent.parent / "meshinsight" / "web"
TOKEN = "owner-token-for-the-tests-0123456789"


class StoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = FB.Store(Path(folder.name) / "feedback.db")

    def test_a_post_starts_with_its_author_s_vote_and_one_vote_per_visitor(self):
        item = self.store.create("idea", "Dark mode", "", "Léa", "a", 100.0)
        self.assertEqual((item["votes"], item["voted"], item["status"]), (1, True, "new"))
        self.store.vote(item["id"], "b", True, 101.0)
        self.assertEqual(self.store.vote(item["id"], "b", True, 102.0), {"votes": 2, "voted": True})
        self.assertEqual(self.store.vote(item["id"], "b", False, 103.0), {"votes": 1, "voted": False})
        self.assertFalse(self.store.items("b")[0]["voted"])

    def test_the_timeline_keeps_comments_answers_and_status_changes_in_order(self):
        item = self.store.create("bug", "Empty map", "Firefox", "", "a", 100.0)["id"]
        self.store.comment(item, "Same here", "Tom", "b", 110.0)
        self.store.manage(item, "BeMeshLink", 120.0, status="planned", note="Next release")
        self.store.manage(item, "BeMeshLink", 130.0, status="planned", note="Which phone?")   # same status: an answer
        self.store.manage(item, "BeMeshLink", 140.0, kind="idea")
        detail = self.store.detail(item, "a")
        self.assertEqual([(e["kind"], e["owner"], e["status"], e["body"]) for e in detail["events"]], [
            ("comment", False, None, "Same here"), ("status", True, "planned", "Next release"),
            ("comment", True, None, "Which phone?")])
        self.assertEqual((detail["item"]["status"], detail["item"]["kind"], detail["item"]["comments"], detail["item"]["updated"]),
                         ("planned", "idea", 2, 130.0))

    def test_hidden_posts_and_comments_are_only_served_to_the_owner(self):
        item = self.store.create("idea", "Spam here", "", "", "a", 100.0)["id"]
        self.store.comment(item, "rude", "", "b", 101.0)
        event = self.store.detail(item, "a")["events"][0]["id"]
        self.store.hide_event(item, event, True)
        self.assertEqual(self.store.detail(item, "a")["events"], [])
        self.assertTrue(self.store.detail(item, "a", owner=True)["events"][0]["hidden"])
        self.store.manage(item, "BeMeshLink", 102.0, hidden=True)
        self.assertEqual(self.store.items("a"), [])
        self.assertTrue(self.store.items("a", owner=True)[0]["hidden"])
        for call in (lambda: self.store.detail(item, "a"), lambda: self.store.vote(item, "c", True, 103.0),
                     lambda: self.store.comment(item, "again", "", "c", 104.0)):
            with self.assertRaises(APIError) as caught:
                call()
            self.assertEqual(caught.exception.status, 404)

    def test_hashed_addresses_age_and_the_votes_stay(self):
        item = self.store.create("idea", "Dark mode", "", "", "a", 100.0)["id"]
        self.store.comment(item, "yes", "", "b", 101.0)
        self.store.manage(item, "BeMeshLink", 102.0, note="noted")
        self.store.vote(item, "b", True, 103.0)

        def rows(sql):
            with closing(sqlite3.connect(self.store.path)) as db:
                return [row[0] for row in db.execute(sql)]
        now = 100.0 + 10 * 86400
        self.store.age(now)
        self.assertEqual(rows("SELECT client FROM items"), ["a"])
        self.store.age(now, client_days=2, vote_days=90)
        self.assertEqual((rows("SELECT client FROM items"), rows("SELECT client FROM events ORDER BY id"), rows("SELECT client FROM votes ORDER BY client")),
                         ([""], ["", "owner"], ["a", "b"]))
        self.store.age(now, vote_days=5)
        anonymous = rows("SELECT client FROM votes ORDER BY client")
        self.assertTrue(all(c.startswith("x") for c in anonymous))
        self.store.age(now, vote_days=5)
        self.assertEqual(rows("SELECT client FROM votes ORDER BY client"), anonymous)
        self.assertEqual(self.store.items("a")[0]["votes"], 2)

    def test_daily_limits_stop_one_visitor_then_the_whole_board(self):
        with patch.object(FB, "DAILY", 2), patch.object(FB, "DAILY_ALL", 3):
            first = self.store.create("idea", "First idea", "", "", "a", 100.0)["id"]
            self.store.comment(first, "more", "", "a", 101.0)
            with self.assertRaises(APIError) as caught:
                self.store.create("idea", "Third from a", "", "", "a", 102.0)
            self.assertEqual(caught.exception.status, 429)
            self.store.manage(first, "BeMeshLink", 103.0, note="the owner's answers never count")
            self.store.create("idea", "From b", "", "", "b", 104.0)
            with self.assertRaises(APIError) as caught:
                self.store.create("idea", "From c", "", "", "c", 105.0)
            self.assertEqual(caught.exception.status, 503)
            self.store.create("idea", "A day later", "", "", "c", 105.0 + 86400)

    def test_text_is_cleaned_and_bounded(self):
        self.assertEqual(FB.text("  a‮  b\x00\r\nc ", 20, line=True), "a b c")
        self.assertEqual(FB.text("line 1\r\nline 2", 20), "line 1\nline 2")
        for value, limit, minimum in (("abc", 10, 4), ("x" * 11, 10, 0), (None, 10, 0), (12, 10, 0)):
            with self.assertRaises(APIError):
                FB.text(value, limit, minimum)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        board = FB.Feedback(FB.Store(Path(folder.name) / "feedback.db"), TOKEN)
        servers = []
        with patch.object(ThreadingHTTPServer, "serve_forever", lambda server: servers.append(server)), \
                patch.object(ThreadingHTTPServer, "__exit__", lambda *args: None):
            api.serve(api.Snapshot(Path(folder.name) / "report.json"), "127.0.0.1", 0, feedback=board)
        self.server = servers[0]
        quiet = patch.object(BaseHTTPRequestHandler, "log_message", lambda *args: None)
        quiet.start()
        self.addCleanup(quiet.stop)
        threading.Thread(target=ThreadingHTTPServer.serve_forever, args=(self.server,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, body=None, token=None, forwarded=None, content_type="application/json", method=None):
        headers = {"Content-Type": content_type} if body is not None else {}
        if token:
            headers["Authorization"] = "Bearer " + token
        if forwarded:
            headers["X-Forwarded-For"] = forwarded
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        try:
            connection.request(method or ("GET" if body is None else "POST"), path, None if body is None else json.dumps(body), headers)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def json(self, *args, **kwargs):
        status, _, raw = self.call(*args, **kwargs)
        return status, json.loads(raw)

    def test_pages_are_served_in_both_languages_with_a_strict_policy(self):
        status, headers, raw = self.call("/idees")
        self.assertEqual(status, 200)
        self.assertIn('<html lang="fr">', raw.decode())
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        self.assertIn('<html lang="en">', self.call("/ideas/")[2].decode())
        self.assertEqual(self.call("/idees", {})[0], 405)

    def test_a_visitor_posts_votes_and_comments_and_another_address_is_another_voter(self):
        status, item = self.json(FB.API, {"kind": "idea", "title": "  Offline   map ", "body": "For hikes", "author": "Lucas"})
        self.assertEqual((status, item["title"], item["votes"], item["voted"]), (200, "Offline map", 1, True))
        path = f"{FB.API}/{item['id']}"
        self.assertEqual(self.json(path + "/vote", {"on": True}, forwarded="203.0.113.7")[1], {"votes": 2, "voted": True})
        status, detail = self.json(path + "/comments", {"body": "Yes please", "author": "Tom"}, forwarded="203.0.113.7")
        self.assertEqual((status, detail["events"][0]["author"], detail["events"][0]["owner"]), (200, "Tom", False))
        status, board = self.json(FB.API, forwarded="203.0.113.7")
        self.assertEqual((board["owner"], board["items"][0]["voted"], board["items"][0]["comments"]), (False, True, 1))
        self.assertNotIn("hidden", board["items"][0])
        self.assertNotIn("client", json.dumps(board))
        self.assertEqual(self.call(path)[1]["Cache-Control"], "no-store")

    def test_invalid_posts_are_refused(self):
        for body in ({"kind": "idea", "title": "abc"}, {"kind": "wish", "title": "A valid title"}, {"kind": "bug"},
                     {"kind": "idea", "title": "A valid title", "website": "http://spam.example"},
                     {"kind": "idea", "title": "A valid title", "body": "x" * 4001}, ["not", "an", "object"]):
            self.assertEqual(self.call(FB.API, body)[0], 400, body)
        self.assertEqual(self.call(FB.API, {"kind": "idea", "title": "A valid title"}, content_type="text/plain")[0], 400)
        self.assertEqual(self.call(FB.API + "/999")[0], 404)
        self.assertEqual(self.call(FB.API + "/abc")[0], 404)
        self.assertEqual(self.json(FB.API)[1]["items"], [])

    def test_only_the_owner_moves_answers_and_hides(self):
        item = self.json(FB.API, {"kind": "bug", "title": "Broken search"})[1]["id"]
        path = f"{FB.API}/{item}"
        self.assertEqual(self.call(path + "/manage", {"status": "done"})[0], 401)
        self.assertEqual(self.call(path + "/manage", {"status": "done"}, token="wrong")[0], 401)
        self.assertEqual(self.call(FB.API, token="wrong")[0], 401)
        self.assertEqual(self.call(path + "/manage", {"status": "fixed"}, token=TOKEN)[0], 400)
        status, detail = self.json(path + "/manage", {"status": "done", "note": "Fixed in 2.63"}, token=TOKEN)
        self.assertEqual((status, detail["item"]["status"], detail["events"][0]["status"], detail["events"][0]["author"]),
                         (200, "done", "done", "BeMeshLink"))
        detail = self.json(path + "/comments", {"body": "Thanks for the report", "author": "ignored"}, token=TOKEN)[1]
        self.assertEqual((detail["events"][1]["owner"], detail["events"][1]["author"]), (True, "BeMeshLink"))
        self.json(path + "/comments", {"body": "rude words"}, forwarded="203.0.113.9")
        event = self.json(path)[1]["events"][2]["id"]
        self.assertEqual(self.call(f"{path}/events/{event}/manage", {"hidden": True})[0], 401)
        self.assertEqual(self.call(f"{path}/events/{event}/manage", {"hidden": True}, token=TOKEN)[0], 200)
        self.assertEqual(len(self.json(path)[1]["events"]), 2)
        self.assertEqual(self.call(path + "/manage", {"hidden": True}, token=TOKEN)[0], 200)
        self.assertEqual(self.call(path)[0], 404)
        self.assertTrue(self.json(FB.API, token=TOKEN)[1]["owner"])
        self.assertTrue(self.json(FB.API, token=TOKEN)[1]["items"][0]["hidden"])

    def test_only_the_owner_deletes_for_good(self):
        item = self.json(FB.API, {"kind": "bug", "title": "My home address"})[1]["id"]
        path = f"{FB.API}/{item}"
        for text in ("first", "second"):
            self.json(path + "/comments", {"body": text}, forwarded="203.0.113.9")
        event = self.json(path)[1]["events"][0]["id"]
        self.assertEqual(self.call(path, method="DELETE")[0], 401)
        status, detail = self.json(f"{path}/events/{event}", method="DELETE", token=TOKEN)
        self.assertEqual((status, [e["body"] for e in detail["events"]]), (200, ["second"]))
        self.assertEqual(self.call(f"{path}/events/{event}", method="DELETE", token=TOKEN)[0], 404)
        self.assertEqual(self.json(path, method="DELETE", token=TOKEN), (200, {"ok": True}))
        self.assertEqual(self.call(path, token=TOKEN)[0], 404)
        self.assertEqual(self.call(path, method="DELETE", token=TOKEN)[0], 404)

    def test_a_burst_of_posts_from_one_address_is_slowed(self):
        codes = [self.call(FB.API, {"kind": "idea", "title": f"Idea number {n}"})[0] for n in range(8)]
        self.assertEqual(codes, [200] * 6 + [429] * 2)
        self.assertEqual(self.call(FB.API, {"kind": "idea", "title": "From elsewhere"}, forwarded="203.0.113.5")[0], 200)

    def test_the_board_is_off_without_its_database(self):
        with patch.dict("os.environ", {}, clear=True), self.assertRaises(ValueError):
            FB.from_environment("unused.db")
        with patch.dict("os.environ", {"BEMESH_COMPUTE_ADMIN_SECRET": "s" * 43}, clear=True), tempfile.TemporaryDirectory() as folder:
            self.assertEqual(FB.from_environment(Path(folder) / "feedback.db").token, "s" * 43)


class PageTests(unittest.TestCase):
    def test_every_string_has_a_french_translation_and_no_dead_key(self):
        template = (WEB / "feedback.html").read_text(encoding="utf-8")
        keys = set()
        for match in re.finditer(r'\b(?:aria-label|placeholder|content)="(?P<a>[^"]+)"|>(?P<t>[^<>]+)<', template):
            key = html.unescape((match["a"] or match["t"]).strip())
            if key and not re.search(r"__[A-Z_]+__|^[#\w-]+=|^dark light$|^#", key):
                keys.add(key)
        keys |= set(re.findall(r'\bT\("((?:[^"\\]|\\.)*)"\)', (WEB / "feedback.js").read_text(encoding="utf-8")))
        keys.add("Leave owner mode")       # in the band (render_feedback)
        messages = json.loads((WEB / "feedback.fr.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(keys - set(messages)), [])
        self.assertEqual(sorted(set(messages) - keys), [])

    def test_rendered_pages(self):
        fr, en = render_feedback("fr"), render_feedback("en")
        self.assertIn("<title>Idées et bugs · BeMeshLink</title>", fr)
        self.assertIn("Proposer cette idée", fr)
        self.assertIn('href="/ideas"', fr)
        self.assertIn("Suggest this idea", en)
        self.assertIn('href="/idees"', en)
        self.assertNotRegex(fr + en, r"__[A-Z_]+__")


if __name__ == "__main__":
    unittest.main()
