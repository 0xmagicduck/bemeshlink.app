"""Live feed: the SSE stream of /api/v1/live, the continuous collect loop, and the
dashboard code that consumes the stream (tests/js/live.mjs)."""
import http.client
import json
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from meshinsight.api import LIVE_PATH, LiveFeed, Snapshot, serve
from meshinsight.cli import live_collect
from meshinsight.store import Store

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")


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

    def start_server(self, live_db=True):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        target = serve
        kwargs = {"live_db": self.db_path if live_db else None}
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

    def connect_live(self, port):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", LIVE_PATH)
        response = conn.getresponse()
        self.assertEqual(response.status, 200)
        self.assertTrue(response.getheader("Content-Type").startswith("text/event-stream"))
        return conn, response

    def read_event(self, response):
        event, data = None, []
        for _ in range(200):
            line = response.readline()
            self.assertTrue(line, "stream closed before an event arrived")
            line = line.decode("utf-8").strip()
            if not line:
                if event and data:
                    return event, json.loads("\n".join(data))
                continue
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event = line.split(":", 1)[1].strip()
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


@unittest.skipUnless(NODE, "Node.js is not installed")
class TestLiveJs(unittest.TestCase):
    def test_dashboard_live_code(self):
        with tempfile.TemporaryDirectory() as directory:
            errors = Path(directory) / "failures.txt"
            run = subprocess.run([NODE, str(ROOT / "tests/js/live.mjs"),
                                  str(ROOT / "meshinsight/web/js/87-live.js"), str(errors)],
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertFalse(errors.exists(), errors.read_text() if errors.exists() else "")


if __name__ == "__main__":
    unittest.main()
