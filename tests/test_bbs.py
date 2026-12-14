"""BBS: radio protocol, storage, backups, web access control, and the MeshCore adapter against a fake companion."""
import asyncio
import json
import sqlite3
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from bbs import radio as radio_mod
from bbs import feeds as feeds_mod
from bbs.core import REPLY_BYTES, Bbs
from bbs.feeds import Feeds, key as city_key, parse_feed
from bbs.radio import MeshCoreRadio, SimulatedRadio
from bbs.store import Store, restore
from bbs.web import App, hash_password, serve

WRITER = "a1b2c3d4e5f6" + "00" * 26   # full key of an authorized radio
WRITER_PREFIX = WRITER[:12]           # what a direct message carries
STRANGER = "0f0f0f0f0f0f"
NOW = 1_800_000_000


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "bbs.sqlite3")
        self.bbs = Bbs(self.store, writers=[WRITER], web="https://bbs.example")
        self.ts = NOW

    def dm(self, text, sender=WRITER_PREFIX, now=None):
        self.ts += 1
        return self.bbs.handle(sender, self.ts, text, now=now or self.ts)


class ProtocolTest(Base):
    def test_every_reply_fits_the_firmware_limit(self):
        self.store.add_post("news", "Réunion à Ixelles " * 40, "web", "published")
        for i in range(7):
            self.store.add_post("board", f"Message {i} é" * 12, "radio", "published")
        for text in ["MENU", "NEWS", "NEWS 2", "NEWS 3", "READ 1", "READ 1 2", "READ 1 9", "POST " + "à" * 150, "blah"]:
            for reply in self.dm(text):
                self.assertLessEqual(len(reply.encode()), REPLY_BYTES, text)
                self.assertLess(len(reply.encode()), 160)

    def test_news_pages_and_read_parts(self):
        long_id = self.store.add_post("news", "x" * 300, "web", "published")
        for i in range(4):
            self.store.add_post("board", f"msg {i}", "radio", "published")
        first = self.dm("NEWS")[0]
        self.assertIn("#5", first)
        self.assertTrue(first.endswith("NEWS 2"))
        self.assertIn(f"#{long_id}!", self.dm("NEWS 2")[0])
        self.assertTrue(self.dm(f"READ {long_id}")[0].startswith(f"#{long_id} 1/3 "))
        self.assertTrue(self.dm(f"READ {long_id} 3")[0].startswith(f"#{long_id} 3/3 "))
        self.assertEqual(self.dm("READ 99"), ["Message introuvable."])

    def test_post_needs_confirmation_then_moderation(self):
        self.assertIn("PUBLIC", self.dm("POST Bonjour le réseau")[0])
        self.assertEqual(self.store.published(), [])
        self.assertIn("modération", self.dm("OUI")[0])
        self.assertEqual(self.store.published(), [])  # still pending
        [pending] = self.store.pending()
        self.assertEqual(pending["body"], "Bonjour le réseau")
        self.assertTrue(self.store.decide(pending["id"], "published"))
        self.assertEqual([p["body"] for p in self.store.published()], ["Bonjour le réseau"])
        self.assertNotIn("sender", self.store.published()[0])
        self.assertEqual(self.dm("OUI"), ["Rien à confirmer. Envoyez POST <texte>."])

    def test_post_cancel_and_expiry(self):
        self.dm("POST un")
        self.assertEqual(self.dm("NON"), ["Annulé."])
        self.dm("POST deux")
        self.assertEqual(self.dm("OUI", now=self.ts + 400), ["Rien à confirmer. Envoyez POST <texte>."])
        self.assertEqual(self.store.pending(), [])

    def test_unauthorized_contact_cannot_write(self):
        self.assertEqual(self.dm("POST spam", sender=STRANGER), ["Écriture réservée aux contacts autorisés."])
        self.assertEqual(self.dm("OUI", sender=STRANGER), ["Écriture réservée aux contacts autorisés."])
        self.assertEqual(self.store.pending(), [])
        self.assertTrue(self.dm("MENU", sender=STRANGER)[0].startswith("BBS BeMeshLink"))

    def test_open_writing_still_goes_through_confirmation_and_caps(self):
        bbs = Bbs(self.store, writers=["*"])
        for i in range(50):
            self.store.add_post("board", f"attente {i}", "radio", "pending", sender=f"{i:012x}")
        full = ["File de modération pleine. Réessayez plus tard."]
        self.assertEqual(bbs.handle(STRANGER, NOW, "POST bonjour", now=NOW), full)
        self.store.decide(1, "rejected")
        self.assertIn("PUBLIC", bbs.handle(STRANGER, NOW + 1, "POST un", now=NOW + 1)[0])
        self.store.add_post("board", "la file se remplit entre-temps", "radio", "pending", sender="ffffffffffff")
        self.assertEqual(bbs.handle(STRANGER, NOW + 1, "OUI", now=NOW + 1), full)
        self.store.decide(2, "rejected")
        self.assertIn("PUBLIC", bbs.handle(STRANGER, NOW + 2, "POST bonjour", now=NOW + 2)[0])
        self.assertIn("modération", bbs.handle(STRANGER, NOW + 3, "OUI", now=NOW + 3)[0])
        self.assertEqual(self.store.pending_count(STRANGER), 1)
        self.assertEqual(self.store.published(), [])

    def test_without_moderation_oui_publishes_within_daily_caps(self):
        bbs = Bbs(self.store, writers=["*"], moderation=False)
        self.assertIn("PUBLIC (web et radio) dès confirmation", bbs.handle(STRANGER, NOW, "POST salut", now=NOW)[0])
        self.assertEqual(self.store.published(), [])
        self.assertEqual(bbs.handle(STRANGER, NOW + 1, "OUI", now=NOW + 1), ["Publié : message #1. Lisez-le avec READ 1."])
        self.assertEqual([p["body"] for p in self.store.published()], ["salut"])
        self.assertEqual(self.store.pending(), [])
        for i in range(9):
            self.store.add_post("board", f"b{i}", "radio", "published", sender=STRANGER, now=NOW)
        self.assertEqual(bbs.handle(STRANGER, NOW + 2, "POST encore", now=NOW + 2), ["Limite de 10 messages par 24 h atteinte."])
        self.assertIn("PUBLIC", bbs.handle(STRANGER, NOW + 86401, "POST demain", now=NOW + 86401)[0])
        for i in range(100):
            self.store.add_post("board", f"c{i}", "radio", "published", sender=f"{i:012x}", now=NOW + 86400)
        self.assertEqual(bbs.handle(WRITER_PREFIX, NOW + 86402, "POST x", now=NOW + 86402),
                         ["Limite du BBS atteinte pour aujourd'hui. Réessayez demain."])

    def test_duplicates_and_stale_messages_get_no_answer(self):
        self.assertTrue(self.bbs.handle(WRITER_PREFIX, NOW, "MENU", now=NOW))
        self.assertEqual(self.bbs.handle(WRITER_PREFIX, NOW, "MENU", now=NOW + 5), [])  # a retry of the same message
        fresh = Bbs(self.store, writers=[WRITER])  # after a restart
        self.assertEqual(fresh.handle(WRITER_PREFIX, NOW, "MENU", now=NOW + 5), [])
        self.assertEqual(self.bbs.handle(WRITER_PREFIX, NOW - 3600, "MENU", now=NOW), [])  # queued while offline

    def test_rate_limits(self):
        replies = [self.bbs.handle(STRANGER, NOW + i, "MENU", now=NOW) for i in range(8)]
        self.assertTrue(all(replies[:6]))
        self.assertIn("Trop de requêtes", replies[6][0])
        self.assertEqual(replies[7], [])
        self.assertTrue(self.bbs.handle(STRANGER, NOW + 100, "MENU", now=NOW + 61))
        sent = 0
        for i in range(60):
            sent += len(self.bbs.handle(f"{i:012x}", NOW + 200, "MENU", now=NOW + 200))
        self.assertEqual(sent, 40 - 8)  # the global budget already paid for the stranger's 8 replies

    def test_kill_switch(self):
        self.store.set_setting("radio_replies", "off")
        self.assertEqual(self.dm("MENU"), [])
        self.store.set_setting("radio_replies", "on")
        self.assertTrue(self.dm("MENU"))
        self.assertEqual(Bbs(self.store, replies_forced_off=True).handle(STRANGER, NOW, "MENU", now=NOW), [])


class BackupTest(Base):
    def test_backup_restore_round_trip(self):
        self.store.add_post("news", "avant", "web", "published")
        backup = self.store.backup(Path(self.tmp.name) / "backups")
        self.store.add_post("news", "après", "web", "published")
        self.assertEqual(sqlite3.connect(backup).execute("PRAGMA integrity_check").fetchone()[0], "ok")
        restore(backup, self.store.path)
        self.assertEqual([p["body"] for p in Store(self.store.path).published()], ["avant"])

    def test_restore_refuses_a_broken_file(self):
        bad = Path(self.tmp.name) / "bad.sqlite3"
        bad.write_bytes(b"not a database" * 100)
        with self.assertRaises(sqlite3.DatabaseError):
            restore(bad, self.store.path)

    def test_backups_are_rotated(self):
        folder = Path(self.tmp.name) / "backups"
        for i in range(16):
            self.store.backup(folder, now=NOW + i)
        self.assertEqual(len(list(folder.glob("bbs-*.sqlite3"))), 14)


class WebTest(Base):
    ORIGIN = "https://bbs.example"

    def setUp(self):
        super().setUp()
        self.radio = SimulatedRadio(self.bbs)
        app = App(self.store, self.bbs, self.radio, hash_password("correct horse battery"), origin=self.ORIGIN, sim_api=True)
        self.server = serve(app, "127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.cookie = None

    def call(self, path, body=None, origin=ORIGIN, cookie=True):
        headers = {"Origin": origin} if origin else {}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if cookie and self.cookie:
            headers["Cookie"] = self.cookie
        req = urllib.request.Request(self.base + path, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req) as res:
                set_cookie = res.headers.get("Set-Cookie")
                if set_cookie:
                    self.cookie = set_cookie.split(";")[0]
                return res.status, json.loads(res.read()), res.headers
        except urllib.error.HTTPError as err:
            with err:
                return err.code, json.loads(err.read()), err.headers

    def login(self):
        status, _, headers = self.call("/api/admin/login", {"password": "correct horse battery"})
        self.assertEqual(status, 200)
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])

    def test_every_admin_action_is_checked_server_side(self):
        for path in ["/api/admin/logout", "/api/admin/posts/1/publish", "/api/admin/posts/1/reject",
                     "/api/admin/posts/1/delete", "/api/admin/news", "/api/admin/radio", "/api/admin/advert"]:
            self.assertEqual(self.call(path, {"body": "x", "replies": "off"})[0], 401, path)
        self.assertEqual(self.call("/api/admin/state")[0], 401)
        self.cookie = "__Host-bbs=" + "0" * 64
        self.assertEqual(self.call("/api/admin/state")[0], 401)
        self.assertEqual(self.call("/api/admin/login", {"password": "nope"})[0], 401)
        self.assertEqual(self.call("/api/admin/login", {"password": "correct horse battery"}, origin="https://evil.example")[0], 403)

    def test_radio_post_reaches_the_web_after_moderation(self):
        self.assertIn("PUBLIC", self.call("/api/sim/dm", {"sender": WRITER_PREFIX, "text": "POST Salut BXL"})[1]["replies"][0])
        self.call("/api/sim/dm", {"sender": WRITER_PREFIX, "text": "OUI"})
        self.assertEqual(self.call("/api/posts")[1]["items"], [])
        self.login()
        state = self.call("/api/admin/state")[1]
        [pending] = state["pending"]
        self.assertEqual(self.call(f"/api/admin/posts/{pending['id']}/publish", {})[0], 200)
        status, page, _ = self.call("/api/posts", cookie=False)
        self.assertEqual([i["body"] for i in page["items"]], ["Salut BXL"])
        public = json.dumps(page) + json.dumps(self.call(f"/api/posts/{pending['id']}")[1])
        self.assertNotIn(WRITER_PREFIX, public)
        self.assertNotIn("sender", public)
        self.assertIn("Salut BXL", self.call("/api/sim/dm", {"sender": STRANGER, "text": "NEWS"})[1]["replies"][0])

    def test_kill_switch_and_health(self):
        status, health, headers = self.call("/healthz")
        self.assertEqual((status, health["web"], health["radio"]["state"], health["radio"]["validated"]), (200, "ok", "simulated", False))
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(self.call("/healthz/radio")[0], 503)  # a simulated radio is never reported as available
        self.login()
        self.assertEqual(self.call("/api/admin/radio", {"replies": "off"})[1]["radio"]["replies"], "off")
        self.assertEqual(self.call("/api/sim/dm", {"sender": STRANGER, "text": "MENU"})[1]["replies"], [])

    def test_announcement_and_pages(self):
        self.login()
        self.assertEqual(self.call("/api/admin/news", {"body": "  Ligne 1\nLigne 2 "})[0], 200)
        self.assertEqual(self.call("/api/admin/news", {"body": "x" * 2001})[0], 400)
        items = self.call("/api/posts?kind=news")[1]["items"]
        self.assertEqual(items[0]["body"], "Ligne 1\nLigne 2")
        self.assertEqual(self.call("/api/posts?kind=board")[1]["items"], [])
        with urllib.request.urlopen(self.base + "/") as res:
            self.assertIn(b"BeMeshLink BBS", res.read())

    def test_feeds_api(self):
        self.bbs.feeds = Feeds(fetch=fake_fetch())
        self.bbs.feeds.refresh_weather()
        self.bbs.feeds.refresh_rss()
        cities = self.call("/api/meteo")[1]["cities"]
        self.assertEqual(len(cities), len(feeds_mod.CITIES))
        self.assertEqual(cities[0]["sky"], "averses de neige")
        self.assertTrue(self.call("/api/rss")[1]["items"])
        self.assertIsNotNone(self.call("/healthz")[1]["feeds"]["weather"])


ATOM_SAMPLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>x</title>
<entry><title>Release v1.20.0 &amp; fixes</title><link rel="alternate" href="https://github.com/meshcore-dev/MeshCore/releases/v1.20.0"/><updated>2026-12-10T10:00:00Z</updated></entry>
<entry><title>  </title><link href="https://x"/></entry>
</feed>"""
RSS_SAMPLE = """<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>RTBF</title>
<item><title>Inondations : l'alerte levée à Liège, après une très longue nuit pour les habitants du bord de Meuse</title><link>https://www.rtbf.be/article/1</link><pubDate>Mon, 14 Dec 2026 18:00:00 +0100</pubDate></item>
<item><title><![CDATA[Un titre <b>gras</b>]]></title><link>javascript:alert(1)</link><pubDate>pas une date</pubDate></item>
</channel></rss>""".encode()
METEO_SAMPLE = [{"current": {"time": "2026-12-14T20:00", "temperature_2m": -2.4, "weather_code": 86, "wind_speed_10m": 24.6},
                 "daily": {"temperature_2m_min": [-5.1], "temperature_2m_max": [1.2], "precipitation_sum": [12.3]}}]


def fake_fetch(fail=()):
    def fetch(url):
        if any(f in url for f in fail):
            raise OSError("down")
        if "open-meteo" in url:
            return json.dumps(METEO_SAMPLE * len(feeds_mod.CITIES)).encode()
        return ATOM_SAMPLE if url.endswith(".atom") or "vrt" in url else RSS_SAMPLE
    return fetch


class FeedsTest(Base):
    def test_parse_atom_and_rss(self):
        [atom] = parse_feed("MeshCore", ATOM_SAMPLE)
        self.assertEqual(atom["title"], "Release v1.20.0 & fixes")
        self.assertTrue(atom["link"].startswith("https://github.com/"))
        self.assertEqual(atom["ts"], 1796896800)
        first, second = parse_feed("RTBF", RSS_SAMPLE)
        self.assertEqual(first["ts"], 1797267600)
        self.assertEqual(second["title"], "Un titre gras")
        self.assertIsNone(second["link"])  # only http(s) links reach the web page
        self.assertIsNone(second["ts"])

    def test_failed_source_keeps_its_last_items(self):
        feeds = Feeds(fetch=fake_fetch())
        feeds.refresh_rss()
        self.assertEqual({i["source"] for i in feeds.items}, {"MeshCore", "RTBF", "VRT"})
        feeds.fetch = fake_fetch(fail=("rtbf",))
        feeds.refresh_rss()
        self.assertIn("RTBF", {i["source"] for i in feeds.items})

    def test_radio_weather_and_rss(self):
        feeds = Feeds(fetch=fake_fetch())
        bbs = Bbs(self.store, feeds=feeds)
        self.assertIn("pas encore", bbs.handle(STRANGER, NOW, "METEO", now=NOW)[0])
        feeds.refresh_weather()
        feeds.refresh_rss()
        self.assertEqual(city_key("Luik"), "liege")
        self.assertEqual(city_key("  liège "), "liege")
        replies = [bbs.handle(f"{i:012x}", NOW + i, text, now=NOW + i)[0]  # one sender each: no rate limit
                   for i, text in enumerate(["METEO", "meteo Gent", "MÉTÉO liège", "METEO Paris", "RSS", "RSS 2", "RSS 9"], 1)]
        self.assertTrue(replies[0].startswith("Bruxelles 20h : -2°C, averses de neige, vent 25 km/h."))
        self.assertTrue(replies[1].startswith("Gand "))
        self.assertTrue(replies[2].startswith("Liège "))
        self.assertTrue(replies[3].startswith("Ville inconnue."))
        self.assertTrue(replies[4].endswith("| RSS 2"))
        self.assertEqual(replies[6], "Plus rien. Envoyez RSS.")
        filtered = [bbs.handle(f"f{i:011x}", NOW + i, text, now=NOW + i)[0]
                    for i, text in enumerate(["RSS meshcore", "rss MeshCore 2", "RSS vrt", "RSS bidon", "RSS meshcore x"], 1)]
        self.assertEqual(filtered[0], "MeshCore: Release v1.20.0 & fixes")
        self.assertEqual(filtered[1], "Plus rien. Envoyez RSS meshcore.")
        self.assertTrue(filtered[2].startswith("VRT: "))
        self.assertTrue(filtered[3].startswith("Usage : RSS [meshcore|rtbf|vrt]"))
        self.assertTrue(filtered[4].startswith("Usage : RSS"))
        for reply in replies:
            self.assertLessEqual(len(reply.encode()), REPLY_BYTES, reply)


class FakeEvent:
    def __init__(self, type, payload=None):
        self.type, self.payload = type, payload or {}


class FakeCompanion:
    """Just enough of meshcore_py: a device queue, a cable that can be pulled, sent messages."""

    def __init__(self):
        self.queue, self.sent, self.plugged, self.connects = [], [], True, 0

    def module(self):
        T = types.SimpleNamespace(CONTACT_MSG_RECV="msg", DISCONNECTED="disc", ERROR="err", NO_MORE_MSGS="none",
                                  CURRENT_TIME="time", OK="ok", MSG_SENT="sent")
        world = self

        class MC:
            def __init__(self):
                self.subs, self.commands = {}, self

            @staticmethod
            async def create_serial(port, baud):
                if not world.plugged:
                    raise OSError("no such device")
                world.connects += 1
                world.mc = MC()
                return world.mc

            def subscribe(self, kind, callback):
                self.subs.setdefault(kind, []).append(callback)

            def emit(self, kind, payload):
                for callback in self.subs.get(kind, []):
                    callback(FakeEvent(kind, payload))

            async def start_auto_message_fetching(self):
                await self.get_msg()

            async def set_time(self, _t):
                return FakeEvent(T.OK)

            async def get_time(self):
                return FakeEvent(T.CURRENT_TIME) if world.plugged else None

            async def get_msg(self, timeout=None):
                if world.queue and world.plugged:
                    msg = world.queue.pop(0)
                    self.emit(T.CONTACT_MSG_RECV, msg)
                    return FakeEvent(T.CONTACT_MSG_RECV, msg)
                return FakeEvent(T.NO_MORE_MSGS)

            async def send_msg_with_retry(self, dst, msg, **_kw):
                world.sent.append((dst, msg))
                return FakeEvent(T.MSG_SENT)

            async def disconnect(self):
                pass

        return types.SimpleNamespace(MeshCore=MC, EventType=T)


class MeshCoreAdapterTest(Base):
    def wait(self, predicate, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            if predicate():
                return True
            time.sleep(0.02)
        self.fail("condition not reached")

    def test_unplug_replug_without_replaying_answers(self):
        fake = FakeCompanion()
        self.addCleanup(sys.modules.pop, "meshcore", None)
        sys.modules["meshcore"] = fake.module()
        old = radio_mod.PROBE_S, radio_mod.RETRY_S
        radio_mod.PROBE_S, radio_mod.RETRY_S = 0.05, 0.05
        self.addCleanup(lambda: setattr(radio_mod, "PROBE_S", old[0]) or setattr(radio_mod, "RETRY_S", old[1]))
        msg = {"pubkey_prefix": WRITER_PREFIX, "txt_type": 0, "sender_timestamp": int(time.time()), "text": "MENU"}
        fake.queue.append(dict(msg))
        radio = MeshCoreRadio(self.bbs, "/dev/meshcore")
        radio.start()
        self.wait(lambda: len(fake.sent) == 1)
        self.assertEqual(radio.status()["state"], "connected")
        fake.plugged = False
        self.wait(lambda: radio.status()["state"] == "disconnected")
        fake.queue += [dict(msg), {**msg, "txt_type": 1, "text": "CLI"}, {**msg, "sender_timestamp": msg["sender_timestamp"] + 1}]
        fake.plugged = True
        self.wait(lambda: fake.connects >= 2 and radio.status()["state"] == "connected")
        self.wait(lambda: not fake.queue)
        time.sleep(0.2)
        # The redelivered MENU and the CLI frame get nothing; only the new message is answered.
        self.assertEqual(len(fake.sent), 2)
        self.assertTrue(all(dst == WRITER_PREFIX and len(text.encode()) <= REPLY_BYTES for dst, text in fake.sent))


if __name__ == "__main__":
    unittest.main()
