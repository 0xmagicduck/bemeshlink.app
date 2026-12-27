"""The channels page: messages decrypted in the browser (lib/logic/channels.js, under Node), and what the server gives
for it: the same encrypted batch to everybody, a window, a way to withdraw a message, and nothing while it is off."""
import base64
import contextlib
import http.client
import io
import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from meshinsight import api, channels as CH, decoder, privobs
from meshinsight.cli import main
from meshinsight.config import load_config
from meshinsight.render import WEB, _shell_links, render_channels
from meshinsight.store import Store

ROOT = Path(__file__).resolve().parent.parent
LOGIC = ROOT / "frontend/src/lib/logic/channels.js"
PAGE = ROOT / "frontend/src/pages/channels.js"
NODE = shutil.which("node")
NOW = 1_797_000_000.0
DAY = 86400.0


def raw(n, kind=5):
    """A packet of 19 bytes of payload no key opens: flood route, empty path."""
    return bytes([kind << 2 | 1, 0]) + bytes([0xD9, 1, 2]) + n.to_bytes(16, "big")


def config(**values):
    cfg = load_config(None)
    cfg["channels"] = {**cfg["channels"], "enabled": True, **values}
    return cfg


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "mesh.db"
        Store(self.path).close()

    def heard(self, n, ts, kind=5):
        packet = decoder.decode(raw(n, kind))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO packets(hash, first_seen, payload_type, payload_len, raw_hex) VALUES (?, ?, ?, ?, ?)",
                       (packet.hash, ts, kind, len(packet.payload), raw(n, kind).hex()))
        return packet.hash

    @staticmethod
    def numbers(items):
        return [int.from_bytes(base64.b64decode(payload)[3:], "big") for _, payload in items]


@unittest.skipUnless(NODE, "Node.js is not installed")
class TestBrowserSide(unittest.TestCase):
    def test_messages_keys_and_what_strangers_write(self):
        run = subprocess.run([NODE, str(ROOT / "tests/js/channels.mjs"), str(LOGIC)], capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        out = json.loads(run.stdout)
        self.assertEqual(out["reference"], decoder.decode("1500" + out["payload"]).hash)
        self.assertEqual(out["digests"], {name: CH.name_digest(name) for name in out["digests"]})


class TestWindow(Base):
    def test_only_group_texts_of_the_window_without_who_heard_them(self):
        self.heard(1, NOW - 8 * DAY)
        self.heard(2, NOW - 6 * DAY)
        self.heard(3, NOW - 60)
        self.heard(4, NOW - 60, kind=2)         # a direct message
        self.heard(5, NOW - 60, kind=6)         # a group datagram
        with closing(Store(self.path)) as store:
            store.ingest("1500" + "d9" * 8000, "station", NOW - 60, None, None, "test")             # longer than a radio can send: nobody could open it
            store.conn.commit()
        window = CH.Window(self.path, 7)
        _, items = window.items(NOW)
        self.assertEqual(self.numbers(items), [2, 3])
        self.assertEqual(items[1], [round(NOW - 60), base64.b64encode(raw(3)[2:]).decode()])
        self.assertEqual(self.numbers(window.items(NOW, since=NOW - DAY)[1]), [3])

    def test_a_cursor_gives_only_what_came_since(self):
        window = CH.Window(self.path, 7)
        self.heard(1, NOW - 60)
        cursor, _ = window.items(NOW)
        self.assertEqual(window.items(NOW + 5, after=cursor), (cursor, []))
        self.heard(2, NOW + 6)
        self.assertEqual(window.items(NOW + 9, after=cursor)[1], [])            # the store is not read at every request
        cursor, items = window.items(NOW + 16, after=cursor)
        self.assertEqual(self.numbers(items), [2])
        self.heard(3, NOW - 3 * 3600)                                         # delivered hours late by its station
        late = window.items(NOW + CH.FULL_S + 1, after=cursor)[1]
        self.assertEqual(self.numbers(late), [3])
        again = CH.Window(self.path, 7)                                         # restarted: another cursor, everything since
        self.assertEqual(self.numbers(again.items(NOW + 400, since=NOW - DAY, after=cursor)[1]), [3, 1, 2])

    def test_a_withdrawn_message_leaves_and_never_comes_back(self):
        window = CH.Window(self.path, 7)
        first, second = self.heard(1, NOW - 60), self.heard(2, NOW - 50)
        direct = self.heard(4, NOW - 60, kind=2)
        window.items(NOW)
        self.assertEqual(CH.withdraw(self.path, [first, direct, "0" * 16]), 1)
        self.assertEqual(CH.withdraw(self.path, [first]), 0)
        self.assertEqual(self.numbers(window.items(NOW + CH.FULL_S)[1]), [2])
        store = Store(self.path)                                                # heard again by another station
        self.addCleanup(store.close)
        store.conn.execute("INSERT OR IGNORE INTO packets(hash, first_seen, payload_type, raw_hex) VALUES (?, ?, 5, ?)", (first, NOW, raw(1).hex()))
        store.conn.commit()
        self.assertEqual(self.numbers(window.items(NOW + 2 * CH.FULL_S)[1]), [2])
        self.assertEqual(self.numbers(window.items(NOW + 8 * DAY)[1]), [])
        for wrong in ("xyz", second + "0", "'; DROP TABLE packets"):
            with self.assertRaises(ValueError):
                CH.withdraw(self.path, [second, wrong])
        self.assertEqual(CH.withdraw(self.path, [second]), 1)                   # a wrong one stopped the whole call

    def test_the_command_also_empties_the_private_observers_database(self):
        first, second = self.heard(1, NOW - 60), self.heard(2, NOW - 50)
        private = self.path.with_name("private.db")
        with closing(sqlite3.connect(private)) as db, db:
            db.executescript(privobs.SCHEMA)
            for n, h in enumerate((first, second)):
                db.execute("INSERT INTO receptions(msg_key, observer, session, seq, hash, raw_hex, path, hops, hash_size, payload_type, ts, ts_source, source, received)"
                           " VALUES (?, 'o', 's', 1, ?, 'aa', '', 0, 1, 5, 1, 'collector', 'test', 1)", (str(n), h))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            main(["--db", str(self.path), "channel", "withdraw", first.upper()])
        self.assertEqual(json.loads(out.getvalue()), {"withdrawn": 1, "unknown_or_gone": 0})
        with closing(sqlite3.connect(private)) as db:
            self.assertEqual(db.execute("SELECT hash FROM receptions").fetchall(), [(second,)])

    def test_a_dead_store_does_not_stop_what_is_held(self):
        window = CH.Window(self.path, 7)
        self.heard(1, NOW - 60)
        window.items(NOW)
        with patch.object(CH, "LiveFeed", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                window.items(NOW + 20)
            self.assertEqual(self.numbers(window.items(NOW + 21)[1]), [1])


class TestService(Base):
    def start(self, **values):
        return self.serve(CH.Channels(self.path, config(**values)))

    def serve(self, channels):
        servers = []
        with patch.object(ThreadingHTTPServer, "serve_forever", lambda server: servers.append(server)), \
                patch.object(ThreadingHTTPServer, "__exit__", lambda *args: None):
            api.serve(api.Snapshot(self.path.parent / "report.json"), "127.0.0.1", 0, channels=channels)
        quiet = patch.object(BaseHTTPRequestHandler, "log_message", lambda *args: None)
        quiet.start()
        self.addCleanup(quiet.stop)
        threading.Thread(target=ThreadingHTTPServer.serve_forever, args=(servers[0],), daemon=True).start()
        self.addCleanup(servers[0].server_close)
        self.addCleanup(servers[0].shutdown)
        self.port = servers[0].server_port
        return channels

    def call(self, path, method="GET"):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(connection.close)
        connection.request(method, path, headers={"Content-Length": "0"} if method == "POST" else {})
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()

    def test_everybody_gets_the_same_encrypted_batch(self):
        self.heard(1, time.time() - 60)
        self.start(hidden_names=["Alpha"])
        status, headers, body = self.call(CH.API)
        doc = json.loads(body)
        self.assertEqual((status, set(doc), doc["whole"], doc["days"]), (200, {"days", "cursor", "whole", "hidden_names", "items"}, True, 7.0))
        self.assertEqual(self.numbers(doc["items"]), [1])
        self.assertEqual(doc["hidden_names"], [CH.name_digest("alpha")])
        self.assertNotIn(b"lpha", body)
        self.assertEqual((headers["Cache-Control"], headers["X-Robots-Tag"], headers["Referrer-Policy"]), ("no-store", "noindex", "no-referrer"))
        after = json.loads(self.call(f"{CH.API}?after={doc['cursor']}&since=0")[2])
        self.assertEqual((after["whole"], after["items"]), (False, []))

    def test_refusals(self):
        channels = self.start()
        for query in ("since=-1", "since=x", "since=%D9%A1", "since=" + "9" * 13, "after=" + "a" * 41, "channel=d9", "since=0&since=1&a=1&b=1&c=1"):
            self.assertEqual(self.call(f"{CH.API}?{query}")[0], 400, query)      # nobody can say which channel they read
        self.assertEqual(self.call(CH.API + "?after=other.12")[0], 200)
        self.assertEqual(self.call(CH.API, "POST")[0], 405)
        channels.limiter = api.RateLimiter(6)
        self.assertEqual([self.call(CH.API)[0] for _ in range(2)], [200, 429])
        channels.limiter = api.RateLimiter(60)
        with patch.object(CH, "BEHIND", 0):                                     # a whole window costs the same however it is asked
            self.heard(1, time.time() - 60)
            channels.window = CH.Window(self.path, 7)
            cursor = json.loads(self.call(CH.API)[2])["cursor"]
            for after, cost in ((cursor, 1), ("x", 5), (cursor.split(".")[0] + ".0", 5)):
                with patch.object(channels.limiter, "allow", return_value=0) as allow:
                    self.call(f"{CH.API}?after={after}")
                self.assertEqual(allow.call_args.kwargs["cost"], cost, after)
        self.path.unlink()
        channels.window = CH.Window(self.path, 7)
        self.assertEqual(self.call(CH.API)[0], 503)

    def test_the_pages_are_not_indexed(self):
        self.start()
        for lang, address in CH.PAGES.items():
            for path in (address, address + "/"):
                status, headers, body = self.call(path)
                self.assertEqual((status, headers["X-Robots-Tag"]), (200, "noindex"))
            self.assertIn(f'<html lang="{lang}"'.encode(), body)
            self.assertIn(b'<meta name="robots" content="noindex">', body)

    def test_nothing_while_it_is_off(self):
        self.serve(None)
        for path in (CH.API, *CH.PAGES.values()):
            self.assertEqual(self.call(path)[0], 404, path)
        self.assertIs(load_config(None)["channels"]["enabled"], False)
        for lang, address in CH.PAGES.items():
            for on in (False, True):
                links = [link["href"] for link in _shell_links({"code": "be", "channels": on}, lang)]
                self.assertEqual(address in links, on)

    def test_a_wrong_configuration_is_refused(self):
        file = self.path.parent / "config.json"
        for values in ({"days": 0}, {"days": 90}, {"days": None}, {"days": "7"}, {"hidden_names": "Alpha"}, {"hidden_names": [""]}, {"hidden_names": [3]}):
            with self.assertRaisesRegex(ValueError, "channels"):
                CH.Channels(self.path, config(**values))
            file.write_text(json.dumps({"channels": values}))                   # the privacy page and the analysis read it too
            with self.assertRaisesRegex(ValueError, "channels"):
                load_config(file)


class TestPage(unittest.TestCase):
    def test_every_string_is_translated(self):
        script = PAGE.read_text(encoding="utf-8")
        said = set(re.findall(r'"((?:[^"\\]|\\.)*)"', "\n".join(line for line in script.splitlines() if not line.startswith("import"))))
        html = (WEB / "channels.html").read_text(encoding="utf-8")
        texts = {t.strip() for t in re.findall(r">([^<>]+)<", html)} | set(re.findall(r'(?:aria-label|content)="([^"]+)"', html))
        for lang in ("fr", "nl"):
            words = json.loads((WEB / f"channels.{lang}.json").read_text(encoding="utf-8"))
            self.assertEqual({t for t in texts if re.search(r"[A-Za-z]{2}", t)} - set(words), set(), lang)
            self.assertEqual(set(words) - texts - said, set(), lang)                                # no dead key
            self.assertEqual({s for s in said if re.match(r"[A-Z{].*[ .…]", s)} - set(words) - {"New: {n}"}, set(), lang)
            for key, value in words.items():
                self.assertEqual(sorted(re.findall(r"\{\w+\}|__\w+__", key)), sorted(re.findall(r"\{\w+\}|__\w+__", value)), key)

    def test_the_page_never_makes_markup_nor_names_a_channel_in_a_request(self):
        for path in (PAGE, WEB / "channels.js"):
            script = re.sub(r"(^|\s)//.*", "", path.read_text(encoding="utf-8"))
            self.assertNotRegex(script, r"innerHTML|insertAdjacentHTML|outerHTML|document\.write|console\.|localStorage|location\b|eval\(")
            self.assertEqual(len(re.findall(r"\bfetch\(", script)), 1)
            self.assertNotRegex(script, r"XMLHttpRequest|sendBeacon|WebSocket|EventSource|postMessage")
        self.assertRegex(PAGE.read_text(encoding="utf-8"), r"fetch\(API \+ \(whole \? `\?since=\$\{start\}` : `\?after=\$\{cursor\}&since=\$\{from\}`\), \{ cache: \"no-store\" \}\)")

    def test_the_page_carries_its_window(self):
        page = render_channels("fr", config(days=3))
        self.assertIn("3 derniers jours", page)
        self.assertIn('href="privacy.html#channels"', page)


if __name__ == "__main__":
    unittest.main()
