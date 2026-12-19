"""Live feed: the SSE stream of /api/v1/live, the continuous collect loop, and the
dashboard logic that consumes the stream (frontend/src/lib/logic/live.js, run by tests/js/live.mjs)."""
import http.client
import json
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from meshinsight.api import LIVE_PATH, LiveFeed, SharedFeed, Snapshot, serve
from meshinsight.cli import live_collect, main
from meshinsight.store import Store

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
HEARD = ROOT / "frontend/src/lib/logic/heard.js"   # the "Am I heard?" logic, an ES module


def report(generated=1000):
    return {"meta": {"generated": generated, "computed_at": generated + 1, "last_reception": generated,
                     "window_h": 24, "region": {"name": "Brussels"}, "counts": {"observations": 1}},
            "score": {"value": 50}, "nodes": [], "observers": []}


def seed_packet(db_path, hash_, observer="obs1", ts=2000.5, snr=-3.5, rssi=-90, hops=2, payload_type=4):
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT OR IGNORE INTO packets(hash, first_seen, payload_type, payload_ver, hash_size, raw_hex)"
            " VALUES (?, ?, ?, 0, 1, '00')", (hash_, ts, payload_type))
        conn.execute(
            "INSERT INTO observations(hash, observer, ts, snr, rssi, hops, source, ext_id)"
            " VALUES (?, ?, ?, ?, ?, ?, 'test', ?)", (hash_, observer, ts, snr, rssi, hops, hash_ + observer))
        conn.commit()
    finally:
        conn.close()


class TestLiveFeed(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.report_path = self.directory / "report.json"
        self.report_path.write_text(json.dumps(report()), encoding="utf-8")
        self.db_path = self.directory / "mesh.db"
        Store(self.db_path).close()
        env = patch.dict("os.environ", {"MESHINSIGHT_LIVE_POLL_SECONDS": "0.2",
                                        "MESHINSIGHT_LIVE_MAX_STREAMS": "5"})
        env.start()
        self.addCleanup(env.stop)

    def start_server(self, live_db=True, mqtt_db=None):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        target = serve
        kwargs = {"live_db": self.db_path if live_db else None, "live_mqtt_db": mqtt_db}
        threading.Thread(target=target, args=(Snapshot(self.report_path), "127.0.0.1", port),
                         kwargs=kwargs, daemon=True).start()
        for _ in range(100):
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                conn.request("GET", "/api/v1")
                response = conn.getresponse()
                response.read()
                conn.close()
                return port
            except OSError:
                time.sleep(0.05)
        self.fail("API did not start")

    def connect_live(self, port, last_id=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", LIVE_PATH, headers={"Last-Event-ID": last_id} if last_id else {})
        response = conn.getresponse()
        self.assertEqual(response.status, 200)
        self.assertTrue(response.getheader("Content-Type").startswith("text/event-stream"))
        return conn, response

    def read_event(self, response, with_id=False):
        event, cursor, data = None, None, []
        for _ in range(200):
            line = response.readline()
            self.assertTrue(line, "stream closed before an event arrived")
            line = line.decode("utf-8").strip()
            if not line:
                if event and data:
                    value = json.loads("\n".join(data))
                    return (event, value, cursor) if with_id else (event, value)
                continue
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event = line.split(":", 1)[1].strip()
            elif line.startswith("id:"):
                cursor = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data.append(line.split(":", 1)[1].strip())
        self.fail("no complete event read")

    def test_stream_hello_packets_then_report(self):
        seed_packet(self.db_path, "aa" * 32)
        port = self.start_server()
        conn, response = self.connect_live(port)
        try:
            event, payload = self.read_event(response)
            self.assertEqual(event, "hello")
            self.assertEqual(payload["generated"], 1000)
            self.assertEqual(payload["last_id"], 1)
            self.assertTrue(payload["reset"])
            self.assertEqual([p["id"] for p in payload["packets"]], [1])
            seed_packet(self.db_path, "bb" * 32, ts=2001.5)
            event, payload = self.read_event(response)
            self.assertEqual(event, "packets")
            self.assertEqual(len(payload["packets"]), 1)
            packet = payload["packets"][0]
            self.assertEqual(packet["id"], 2)
            self.assertEqual(packet["hash"], "bb" * 32)
            self.assertEqual(packet["observer"], "obs1")
            self.assertEqual(packet["ts"], 2001.5)
            self.assertEqual(packet["snr"], -3.5)
            self.assertEqual(packet["hops"], 2)
            self.assertEqual(packet["type"], "ADVERT")
            staged = self.report_path.with_suffix(".new")
            staged.write_text(json.dumps(report(2000)), encoding="utf-8")
            staged.replace(self.report_path)
            event, payload = self.read_event(response)
            self.assertEqual(event, "report")
            self.assertEqual(payload["generated"], 2000)
        finally:
            conn.close()

    def test_resume_replays_missed_receptions_and_old_stream_resets(self):
        seed_packet(self.db_path, "11" * 32)
        port = self.start_server()
        conn, response = self.connect_live(port)
        try:
            event, _, cursor = self.read_event(response, with_id=True)
            self.assertEqual(event, "hello")
            self.assertTrue(cursor.endswith(":1"))
        finally:
            response.close()
            conn.close()

        seed_packet(self.db_path, "22" * 32)
        seed_packet(self.db_path, "33" * 32)
        conn, response = self.connect_live(port, cursor)
        try:
            event, payload = self.read_event(response)
            self.assertEqual(event, "hello")
            self.assertFalse(payload["reset"])
            self.assertEqual(payload["packets"], [])
            event, payload, cursor = self.read_event(response, with_id=True)
            self.assertEqual(event, "packets")
            self.assertEqual([p["id"] for p in payload["packets"]], [2, 3])
            self.assertTrue(cursor.endswith(":3"))
        finally:
            response.close()
            conn.close()

        conn, response = self.connect_live(port, "old-stream:2")
        try:
            _, payload = self.read_event(response)
            self.assertTrue(payload["reset"])
            self.assertEqual([p["id"] for p in payload["packets"]], [1, 2, 3])
        finally:
            response.close()
            conn.close()

    def test_mqtt_and_collector_have_independent_cursors(self):
        mqtt_db = self.directory / "mqtt.db"
        Store(mqtt_db).close()
        seed_packet(self.db_path, "11" * 32)
        port = self.start_server(mqtt_db=mqtt_db)
        conn, response = self.connect_live(port)
        try:
            event, payload, cursor = self.read_event(response, with_id=True)
            self.assertEqual(event, "hello")
            self.assertTrue(cursor.endswith(":1:0"))
            self.assertEqual([p["feed"] for p in payload["packets"]], ["collector"])
            seed_packet(mqtt_db, "22" * 32)
            event, payload, cursor = self.read_event(response, with_id=True)
            self.assertEqual(event, "packets")
            self.assertEqual([(p["feed"], p["id"]) for p in payload["packets"]], [("mqtt", 1)])
            self.assertTrue(cursor.endswith(":1:1"))
        finally:
            response.close()
            conn.close()

    def test_live_unavailable_without_store(self):
        port = self.start_server(live_db=False)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", LIVE_PATH)
        response = conn.getresponse()
        self.assertEqual(response.status, 404)
        self.assertEqual(json.loads(response.read())["error"], "Live feed unavailable")
        conn.close()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("HEAD", LIVE_PATH)
        self.assertEqual(conn.getresponse().status, 404)
        conn.close()

    def test_feed_cursor_and_limit(self):
        feed = LiveFeed(self.db_path)
        self.addCleanup(feed.close)
        self.assertEqual(feed.latest_id(), 0)
        self.assertEqual(feed.since(0), [])
        for i in range(3):
            seed_packet(self.db_path, f"{i:064x}")
        self.assertEqual(feed.latest_id(), 3)
        self.assertEqual([p["id"] for p in feed.since(0, limit=2)], [1, 2])
        self.assertEqual([p["id"] for p in feed.since(2)], [3])
        self.assertEqual(feed.since(3), [])
        self.assertEqual([p["id"] for p in feed.recent(3, limit=2)], [2, 3])

    def test_shared_feed_serves_many_streams_with_one_query_per_poll(self):
        shared = SharedFeed(self.db_path, 60)
        self.addCleanup(shared.close)
        seed_packet(self.db_path, "00" * 32)
        self.assertEqual(shared.latest_id(), 1)
        seed_packet(self.db_path, "11" * 32)
        seed_packet(self.db_path, "22" * 32)
        shared.fetched = 0.0      # the poll interval has elapsed
        reads = []
        original = LiveFeed.since

        def counted(feed, last_id, limit=100):
            reads.append(last_id)
            return original(feed, last_id, limit)

        with patch.object(LiveFeed, "since", counted):
            seen = [[p["id"] for p in shared.since(1)] for _ in range(50)]
            self.assertEqual(shared.since(2)[0]["id"], 3)
            self.assertEqual([p["id"] for p in shared.since(1, limit=1)], [2])
            self.assertEqual(shared.since(3), [])
        self.assertEqual(seen, [[2, 3]] * 50)
        self.assertEqual(reads, [1])

    def test_shared_feed_reads_directly_behind_its_buffer(self):
        for i in range(3):
            seed_packet(self.db_path, f"{i:064x}")
        shared = SharedFeed(self.db_path, 0.01)
        self.addCleanup(shared.close)
        self.assertEqual(shared.latest_id(), 3)
        seed_packet(self.db_path, "33" * 32)
        time.sleep(0.02)
        self.assertEqual([p["id"] for p in shared.since(3)], [4])
        self.assertEqual([p["id"] for p in shared.since(1)], [2, 3, 4])

    def test_journal_prune_preserves_the_sqlite_cursor(self):
        seed_packet(self.db_path, "aa" * 32)
        seed_packet(self.db_path, "bb" * 32)
        store = Store(self.db_path)
        try:
            store.prune(1, preserve_latest=True)
        finally:
            store.close()
        seed_packet(self.db_path, "cc" * 32)
        feed = LiveFeed(self.db_path)
        self.addCleanup(feed.close)
        self.assertEqual([p["id"] for p in feed.since(0)], [2, 3])

    def test_heard_lists_receptions_of_one_nodes_adverts(self):
        now = time.time()
        mine, other = "ab12cd34" + "00" * 28, "ab12cd35" + "00" * 28
        for hash_, pk, ts in (("11" * 32, mine, now - 60), ("22" * 32, other, now - 30),
                              ("33" * 32, mine, now - 9 * 86400)):
            seed_packet(self.db_path, hash_, ts=ts)
            seed_packet(self.db_path, hash_, observer="obs2", ts=ts + 1)
            conn = sqlite3.connect(self.db_path)
            conn.execute("UPDATE packets SET origin = ? WHERE hash = ?", (pk, hash_))
            conn.execute("INSERT INTO adverts(hash, pubkey, first_seen) VALUES (?, ?, ?)", (hash_, pk, ts))
            conn.commit()
            conn.close()
        seed_packet(self.db_path, "44" * 32, ts=now, payload_type=2)
        port = self.start_server()

        def get(query):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/api/v1/heard" + query)
            response = conn.getresponse()
            body = json.loads(response.read())
            conn.close()
            return response.status, body

        status, body = get("?node=AB12CD34")
        self.assertEqual(status, 200)
        items = body["data"]["items"]
        # the old advert is out of the window, the other node's key only shares a prefix
        self.assertEqual([(p["observer"], p["hash"]) for p in items], [("obs2", "11" * 32), ("obs1", "11" * 32)])
        self.assertEqual({p["origin"] for p in items}, {mine})
        self.assertEqual(items[0]["feed"], "collector")
        for query in ("", "?node=ab12cd", "?node=zz12cd34", "?node=ab12cd34&limit=5", "?node=" + "a" * 65):
            self.assertEqual(get(query)[0], 400, query)

    def test_heard_unavailable_without_store(self):
        port = self.start_server(live_db=False)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/v1/heard?node=ab12cd34")
        self.assertEqual(conn.getresponse().status, 404)
        conn.close()


class StubSource:
    name = "stub"

    def __init__(self):
        self.calls = 0

    def collect(self, store, backfill_hours=6.0, overlap_min=20.0):
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("boom")
        return {"packets": 1, "observations": 2, "new_packets": 1, "errors": 0, "mismatch": 0}


class TestLiveCollect(unittest.TestCase):
    def test_loop_survives_a_failing_source(self):
        source = StubSource()
        lines = []
        cycles = live_collect(object(), [source], interval=0.01, duration=0.06, log=lines.append)
        self.assertGreaterEqual(cycles, 2)
        self.assertGreater(source.calls, cycles)
        self.assertTrue(any("boom" in line for line in lines))
        self.assertTrue(any("observations" in line for line in lines))

    def test_loop_rejects_a_nonpositive_interval(self):
        with self.assertRaises(ValueError):
            live_collect(object(), [StubSource()], interval=0, duration=0.01)

    def test_loop_prunes_on_its_interval(self):
        class StubStore:
            def __init__(self):
                self.pruned = []

            def prune(self, days):
                self.pruned.append(days)

        store = StubStore()
        live_collect(store, [StubSource()], interval=0.01, duration=0.05,
                     retention_days=7, prune_interval=0.01)
        self.assertTrue(store.pruned)
        self.assertEqual(store.pruned[0], 7.0)

    def test_loop_survives_a_failing_prune(self):
        class FailingStore:
            def prune(self, days):
                raise RuntimeError("prune boom")

        cycles = live_collect(FailingStore(), [StubSource()], interval=0.01, duration=0.05,
                              retention_days=7, prune_interval=0.01, log=lambda line: None)
        self.assertGreaterEqual(cycles, 1)


class TestLiveMqtt(unittest.TestCase):
    def test_default_websocket_endpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            journal = Path(directory) / "mqtt.db"
            with patch.dict("os.environ", {"MESHINSIGHT_MQTT_USER": "reader", "MESHINSIGHT_MQTT_PASSWORD": "test"}):
                with patch("meshinsight.sources.mqtt.run_mqtt", return_value=0) as run:
                    main(["--db", str(journal), "mqtt", "--retention-days", "1"])
            self.assertEqual(run.call_args.args[1:7], ("mqtt.bemeshlink.app", 443, None, "reader", "test", True))
            self.assertEqual(run.call_args.kwargs, {"websocket_path": "/mqtt", "retention_days": 1.0})

    def test_ingests_meshcore_reception_for_live_feed(self):
        from meshinsight.sources.mqtt import run_mqtt

        fixture = json.loads((ROOT / "tests/fixtures/corescope_sample.json").read_text())
        record = {"raw": fixture[0]["raw_hex"], "origin": "Test observer",
                  "timestamp": time.time(), "SNR": 3.5, "RSSI": -83, "direction": "rx"}
        client = SimpleNamespace(
            connect_async=lambda *args, **kwargs: None, disconnect=lambda: None,
            loop_stop=lambda: None, subscribe=lambda topics: self.assertEqual(topics, [("meshcore/+/+/packets", 1)]),
        )

        def publish():
            client.on_connect(client, None, None, 0)
            for payload, retained in ((b"{", False), (json.dumps(record).encode(), True),
                                      (json.dumps(record).encode(), False)):
                client.on_message(client, None, SimpleNamespace(
                    topic="meshcore/BRU/TESTKEY/packets", payload=payload, retain=retained))

        client.loop_start = publish
        mqtt = SimpleNamespace(Client=lambda **kwargs: client)
        modules = {"paho": SimpleNamespace(mqtt=SimpleNamespace(client=mqtt)),
                   "paho.mqtt": SimpleNamespace(client=mqtt), "paho.mqtt.client": mqtt}
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, modules):
            path = Path(directory) / "mqtt.db"
            store = Store(path)
            self.addCleanup(store.close)
            self.assertEqual(run_mqtt(store, "broker.test", duration_s=0.01), 1)
            feed = LiveFeed(path)
            self.addCleanup(feed.close)
            packet, = feed.recent(feed.latest_id())
            self.assertEqual((packet["observer"], packet["observer_name"]), ("testkey", "Test observer"))
            self.assertEqual((packet["source"], packet["direction"], packet["snr"], packet["rssi"]),
                             ("mqtt", "rx", 3.5, -83))


@unittest.skipUnless(NODE, "Node.js is not installed")
class TestLiveJs(unittest.TestCase):
    def test_dashboard_live_code(self):
        with tempfile.TemporaryDirectory() as directory:
            errors = Path(directory) / "failures.txt"
            run = subprocess.run([NODE, str(ROOT / "tests/js/live.mjs"),
                                  str(ROOT / "frontend/src/lib/logic/live.js"), str(errors)],
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertFalse(errors.exists(), errors.read_text() if errors.exists() else "")

    def test_heard_pick_skips_retired_and_flags_shared_names(self):
        script = """
const { heardPick } = await import(process.argv[1]);
const nodes = [
  { pk: "aa11", name: "BE-X-R3", status: "retired" }, { pk: "bb22", name: "BE-X-R3", status: "up" },
  { pk: "cc33", name: "BE-Y", status: "up" }, { pk: "dd44", name: "BE-Y", status: "down" },
  { pk: "ee55aa11", name: "Old", status: "retired" }];
console.log(JSON.stringify([heardPick(nodes, "be-x-r3"), heardPick(nodes, "BE-Y"), heardPick(nodes, "nothing"),
  heardPick(nodes, "ee55aa11")]));
"""
        run = subprocess.run([NODE, "--input-type=module", "-e", script, HEARD.as_uri()],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        # a retired namesake is ignored, two live namesakes are ambiguous, keys still reach retired nodes
        self.assertEqual(json.loads(run.stdout), ["bb22", False, None, "ee55aa11"])

if __name__ == "__main__":
    unittest.main()
