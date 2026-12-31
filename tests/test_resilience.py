"""The site survives a database restart, a collector that stops, a stuck job, a bad deploy and a greedy client."""
import argparse
import contextlib
import http.client
import io
import json
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from meshinsight import cli, database
from meshinsight import wardrive as WD
from meshinsight.api import HEAVY_PER_MINUTE, LIVE_PATH, LIVE_PER_CLIENT, MCP_PATH, Snapshot, serve
from meshinsight.assistant import store as budget
from meshinsight.config import DEFAULT_CONFIG
from meshinsight.decoder import DecodeError
from meshinsight.mcp import MAX_BATCH, process_request
from meshinsight.store import Store
from tests.test_access import report
from tests.test_wardrive import KEY, NOW, ZONE, tx

ROOT = Path(__file__).resolve().parent.parent


class FakeServer:
    """Enough of psycopg for database.Postgres: a connection that the server can close."""

    def __init__(self):
        self.opened = []
        self.module = types.ModuleType("psycopg")
        self.module.ClientCursor = self.module.Error = None
        self.module.connect = self.connect
        self.module.sql = types.SimpleNamespace(SQL=lambda text: types.SimpleNamespace(format=lambda *a: text),
                                                Identifier=str)

    def connect(self, *_args, **_kw):
        connection = types.SimpleNamespace(closed=False, statements=[], fileno=lambda: self.line.fileno(), info=types.SimpleNamespace(transaction_status=0))

        def execute(query, params=None):
            if connection.closed:
                raise OSError("server closed the connection")
            connection.statements.append(query)
        connection.execute, connection.close = execute, lambda: setattr(connection, "closed", True)
        self.opened.append(connection)
        return connection


class TestDatabaseReconnect(unittest.TestCase):
    def open(self, **kw):
        server = FakeServer()
        for patcher in (patch.dict(sys.modules, {"psycopg": server.module}),
                        patch.dict("os.environ", {"MESHINSIGHT_POSTGRES_DSN": "x"})):
            patcher.start()
            self.addCleanup(patcher.stop)
        return server, database.Postgres("wardrive", **kw)

    def test_a_long_lived_store_opens_a_new_connection_between_transactions(self):
        server, db = self.open(reconnect=True)
        db.execute("INSERT INTO t VALUES (?)", (1,))
        server.opened[0].closed = True
        with self.assertRaises(OSError):                     # the transaction that met the break is lost, and says so
            db.execute("INSERT INTO t VALUES (?)", (2,))
        self.assertEqual(len(server.opened), 1)
        with self.assertRaises(OSError):
            db.rollback()
        db.execute("INSERT INTO t VALUES (?)", (3,))
        db.commit()
        self.assertEqual(server.opened[1].statements[-3:], ["BEGIN", "INSERT INTO t VALUES (%s)", "COMMIT"])

    def test_the_null_safe_equality_of_sqlite_is_translated(self):
        server, db = self.open()
        db.execute("SELECT 1 FROM receptions WHERE snr IS ? AND path IS NOT NULL", (-4.25,))
        self.assertEqual(server.opened[0].statements[-1],
                         "SELECT 1 FROM receptions WHERE snr IS NOT DISTINCT FROM %s AND path IS NOT NULL")

    def test_a_store_that_many_ask_at_once_keeps_a_few_connections(self):
        server, _ = self.open()
        server.opened.clear()
        server.line, far = socket.socketpair()
        self.addCleanup(server.line.close)
        self.addCleanup(far.close)
        pool = database.Pool("support", most=2, wait=0.05)

        def used(fail=False):
            with contextlib.suppress(ZeroDivisionError), contextlib.closing(pool.connect()) as db, db:
                db.execute("INSERT INTO t VALUES (?)", (1,))
                return 1 / (not fail)
        for fail in (False, True, False):
            used(fail)
        self.assertEqual((len(server.opened), server.opened[0].statements[-1]), (1, "COMMIT"))
        with contextlib.closing(pool.connect()), contextlib.closing(pool.connect()), self.assertRaises(sqlite3.OperationalError):
            pool.connect()
        with patch.object(server.module, "connect", side_effect=OSError), patch.object(pool, "free", []):
            for _ in range(3):      # the place of one that could not be opened is free again
                with self.assertRaises(OSError):
                    pool.connect()
        with patch("time.monotonic", return_value=time.monotonic() + 61):
            used()
        self.assertEqual([one.closed for one in server.opened], [True, True, False])
        far.close()         # the server restarts while nobody asks
        used()
        self.assertEqual([one.closed for one in server.opened], [True, True, True, False])

    def test_the_budget_of_the_assistant_keeps_its_connection(self):
        """A new one took 0.15 to 0.8 s in production, and an answer on the telephone needs the budget six times."""
        server, _ = self.open()
        server.line, far = socket.socketpair()
        self.addCleanup(server.line.close)
        self.addCleanup(far.close)
        server.opened.clear()
        with patch.object(database, "schema_for", return_value="assistant"), patch.object(server.module, "connect", MagicMock()):
            store = budget.Store("assistant.db")
        for _ in range(3):
            with contextlib.closing(store.connect()) as db, db:
                db.execute("INSERT INTO t VALUES (?)", (1,))
        self.assertEqual(len(server.opened), 1)

    def test_the_analysis_store_never_does(self):
        server, db = self.open()
        server.opened[0].closed = True
        with self.assertRaises(OSError):
            db.execute("SELECT 1")
        self.assertEqual(len(server.opened), 1)


class TestProvenanceTable(unittest.TestCase):
    def test_it_is_created_in_the_stores_own_schema(self):
        """pg_temp comes first in the search path: an unqualified CREATE TABLE would vanish with the connection."""
        store = Store.__new__(Store)
        store.schema, store.conn = "mesh", Mock()
        store.conn.execute.return_value.fetchone.return_value = (None,)
        self.assertTrue(store._open_provenance())
        created = [c.args[0] for c in store.conn.execute.call_args_list if "CREATE TABLE" in c.args[0]]
        self.assertEqual(len(created), 1)
        self.assertIn("mesh.observer_sources", created[0])


    def test_a_store_without_it_still_reads(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.closing(Store(Path(folder) / "mesh.db")) as store, \
                patch.object(store, "_exists", return_value=False), patch("sys.stderr", io.StringIO()):
            store.conn.execute("DROP TABLE observer_sources")
            store.provenance = store._open_provenance()
            self.assertFalse(store.provenance)
            self.assertEqual(store.sources_since(0), [])

    def test_a_refused_packet_takes_no_lock(self):
        """The transaction it opened would hold the ingest lock through the next network wait."""
        with tempfile.TemporaryDirectory() as folder, contextlib.closing(Store(Path(folder) / "mesh.db")) as store:
            store.schema, real, store.conn = "mesh", store.conn, Mock(in_transaction=False)
            with self.assertRaises(DecodeError):
                store.ingest("zz", "ab" * 32, NOW, 1, -90, "mqtt:own")
            store.conn.execute.assert_not_called()
            store.schema, store.conn = None, real


class TestPostgresText(unittest.TestCase):
    def test_a_poisoned_ping_does_not_lose_its_batch(self):
        with tempfile.TemporaryDirectory() as folder:
            store = WD.WardriveStore(Path(folder) / "wardrive.db")
            self.addCleanup(store.close)
            drive = WD.Wardrive(store, {KEY: "alice"}, ZONE)
            status, body, _ = drive.custom(KEY, {"data": [tx(), tx(ts=NOW - 30, radio_freq="869\0\ud800", power="a\0")]}, NOW)
            self.assertEqual((status, body["accepted"]), (200, 2))
            for row in store.conn.execute("SELECT * FROM samples"):
                for value in tuple(row):
                    if isinstance(value, str):
                        self.assertNotIn("\0", value)
                        value.encode("utf-8")


class ServerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "report.json"
        self.path.write_text(json.dumps(report()), encoding="utf-8")

    def start(self, **kw):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        threading.Thread(target=serve, args=(Snapshot(self.path), "127.0.0.1", self.port), kwargs=kw, daemon=True).start()
        for _ in range(100):
            with contextlib.suppress(OSError):
                return self.call("GET", "/api/v1")
            time.sleep(0.05)
        self.fail("API did not start")

    def call(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request(method, path, None if body is None else json.dumps(body),
                               {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **(headers or {})})
            response = connection.getresponse()
            return response.status, response.read(), response.headers
        finally:
            connection.close()


class TestGreedyClients(ServerTest):
    @staticmethod
    def tool(i, name="check_reach", **arguments):
        return {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": arguments}}

    def test_an_address_is_forgotten_once_its_minute_is_over(self):
        from meshinsight import api
        limiter = api.RateLimiter(5)
        limiter.allow("203.0.113.7", now=time.time() - 61)
        with patch.object(api.Event, "wait", lambda self, timeout=None: time.sleep(0.01)):
            self.start()
            time.sleep(0.2)
        self.assertEqual(limiter._hits, {})

    def test_a_batch_is_capped(self):
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        snapshot = Snapshot(self.path)
        self.assertEqual(len(process_request(snapshot, json.dumps([ping] * MAX_BATCH))[0]), MAX_BATCH)
        self.assertEqual(process_request(snapshot, json.dumps([ping] * (MAX_BATCH + 1)))[0]["error"]["code"], -32600)

    def test_a_batch_costs_what_it_holds(self):
        self.start()
        post = lambda body: self.call("POST", MCP_PATH, body)[0]
        statuses = [post([self.tool(i, lat=50.8, lon=4.3) for i in range(MAX_BATCH)]) for _ in range(5)]
        self.assertEqual(statuses.index(429), HEAVY_PER_MINUTE // MAX_BATCH)
        self.assertEqual(self.call("GET", "/api/v1/reach?lat=50.8&lon=4.3")[0], 429)       # the same budget
        self.assertEqual(post({"jsonrpc": "2.0", "id": 1, "method": "ping"}), 200)         # the cheap calls go on

    def test_one_address_cannot_hold_every_live_stream(self):
        Store(self.folder / "mesh.db").close()
        self.start(live_db=self.folder / "mesh.db")
        held = []
        self.addCleanup(lambda: [c.close() for c in held])
        for i in range(LIVE_PER_CLIENT + 1):
            connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            connection.request("GET", LIVE_PATH)
            held.append(connection)
            self.assertEqual(connection.getresponse().status, 503 if i == LIVE_PER_CLIENT else 200)

    def test_the_whole_report_is_served_as_published(self):
        self.start()
        status, body, headers = self.call("GET", "/api/v1/report")
        self.assertEqual((status, body), (200, self.path.read_bytes()))
        self.assertEqual(self.call("GET", "/api/v1/report", headers={"If-None-Match": headers["ETag"]})[0], 304)
        staged = self.path.with_suffix(".new")
        staged.write_text(json.dumps({**report(), "score": {"value": 7}}), encoding="utf-8")
        staged.replace(self.path)
        self.assertEqual(json.loads(self.call("GET", "/api/v1/report")[1])["score"]["value"], 7)


class TestStorageTrouble(ServerTest):
    def test_healthz_tells_a_silent_feed_from_a_dead_site(self):
        self.start(public_origin="https://mesh.example")
        for age, state in ((60, "ok"), (4 * 3600, "stale")):
            fresh = report()
            fresh["meta"].update(generated=time.time(), computed_at=time.time(), last_reception=time.time() - age)
            staged = self.path.with_suffix(".new")
            staged.write_text(json.dumps(fresh), encoding="utf-8")
            staged.replace(self.path)
            status, body, _ = self.call("GET", "/healthz")
            body = json.loads(body)
            self.assertEqual((status, body["status"], body["reception"]), (200, "ok", state))
            self.assertAlmostEqual(body["reception_age_seconds"], age, delta=5)

    def test_a_database_error_is_a_503(self):
        Store(self.folder / "mesh.db").close()
        push = Mock(public_key="key", origins=frozenset({"https://mesh.example"}))
        push.publish.return_value = None
        self.start(live_db=self.folder / "mesh.db", push=push)
        with patch("meshinsight.api.LiveFeed.heard", side_effect=sqlite3.OperationalError("gone")):
            status, _, headers = self.call("GET", f"/api/v1/heard?node={'ab' * 32}")
        self.assertEqual((status, headers["Retry-After"]), (503, "5"))
        push.change.side_effect = sqlite3.OperationalError("gone")
        self.assertEqual(self.call("POST", "/api/v1/push/subscriptions", {}, {"Origin": "https://mesh.example"})[0], 503)

    def test_the_alert_thread_survives_an_error(self):
        published = []

        def publish(*_args):
            published.append(1)
            if len(published) == 1:
                raise sqlite3.OperationalError("the database is starting up")
        push = Mock(public_key="key", origins=frozenset({"https://mesh.example"}))
        push.publish.side_effect = publish
        original = threading.Event.wait
        with patch.object(threading.Event, "wait", lambda event, timeout=None: original(event, 0.01 if timeout == 60 else timeout)), \
                patch("meshinsight.api.stderr", io.StringIO()) as log:
            self.start(push=push)
            until = time.monotonic() + 5
            while len(published) < 3 and time.monotonic() < until:
                time.sleep(0.02)
        self.assertGreaterEqual(len(published), 3)
        self.assertIn("the database is starting up", log.getvalue())


class TestStatusCommand(unittest.TestCase):
    def test_counts_without_sqlite_only_sums_of_booleans(self):
        with tempfile.TemporaryDirectory() as folder, patch("sys.stdout", io.StringIO()) as out:
            cli.cmd_status(argparse.Namespace(db=Path(folder) / "mesh.db", quiet=True), DEFAULT_CONFIG)
        self.assertIn("adverts (sig ok/bad) (0, 0)", out.getvalue())


class TestOriginSupervisor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        artifacts = types.ModuleType("deploy.home.artifacts")      # needs boto3, which the core does not install
        artifacts.sync = Mock()
        with patch.dict(sys.modules, {"deploy.home.artifacts": artifacts}):
            from deploy.home import run
        cls.run_module = run

    def setUp(self):
        patcher = patch("sys.stdout", io.StringIO())
        self.out = patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_collector_is_started_again_and_waits_longer_each_time(self):
        run = self.run_module
        starts = []
        with patch.object(run.subprocess, "Popen", side_effect=lambda command: starts.append(now) or Mock(poll=lambda: 1)):
            now = 0.0
            service = run.Service("live", ("live",))
            service.start(now)
            while now < 1500:
                now += 1
                service.watch(now)
        gaps = [b - a for a, b in zip(starts, starts[1:])]
        self.assertTrue(all(b >= a for a, b in zip(gaps, gaps[1:])), gaps)
        self.assertLess(gaps[0], 10)
        self.assertTrue(300 <= gaps[-1] < 310, gaps)
        self.assertIn("live exited with status 1", self.out.getvalue())
        service.child, service.started = Mock(poll=lambda: 1), now
        service.watch(now + run.STEADY_S)
        self.assertEqual(service.retry_at, now + run.STEADY_S + run.RETRY_S[0])     # it had run long enough

    def test_losing_the_api_stops_the_container(self):
        service = self.run_module.Service("api", ("api",), fatal=True)
        service.child, service.started = Mock(poll=lambda: 137), 0
        with self.assertRaisesRegex(RuntimeError, "api exited with status 137"):
            service.watch(1)

    def test_a_stuck_job_is_killed_with_what_it_started(self):
        run = self.run_module
        script = ("import signal, subprocess, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                  "p = subprocess.Popen(['sleep', '60']); print(p.pid, flush=True); time.sleep(60)")
        child = subprocess.Popen([sys.executable, "-c", script], start_new_session=True, stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.stdout.close)
        grandchild = int(child.stdout.readline())
        with patch.dict(run.LIMITS, national=10):
            self.assertFalse(run.watch_job("national", child, 0, 5))
            self.assertIsNone(child.poll())
            self.assertFalse(run.watch_job("national", child, 0, 11))      # asked; it ignores the request
            self.assertFalse(run.watch_job("national", child, 0, 41))
            self.assertEqual(child.wait(5), -signal.SIGKILL)
            self.assertTrue(run.watch_job("national", child, 0, 42))
        stat = Path(f"/proc/{grandchild}/stat")
        time.sleep(0.1)
        self.assertTrue(not stat.exists() or stat.read_text().split()[2] == "Z")

    def test_shutdown_stops_services_and_jobs(self):
        run = self.run_module
        service = run.Service("live", ("sleep", "60"))
        service.start(0)
        job = subprocess.Popen(["sleep", "60"], start_new_session=True)
        run.shut_down([service, run.Service("ingest", ("x",))], {"national": (job, 0)})
        self.assertEqual((service.child.returncode, job.returncode), (-signal.SIGTERM, -signal.SIGTERM))

    def lead(self, stood_by, tunnel, ends):
        """loop() on a lease that is had at once, the site ending with ``ends``: what happened, in order."""
        run, did = self.run_module, []
        lease = Mock(wait=lambda: did.append("wait") or stood_by, give=lambda: did.append("give") or True)

        def origin(got):
            self.assertIs(got, lease)
            did.append("origin")
            raise ends
        with patch.object(run, "schema_for", return_value="mesh"), patch.object(run.os, "statvfs", side_effect=[Mock(f_fsid=1), Mock(f_fsid=2)]), \
                patch.object(run, "runtime"), patch.object(run, "sync", side_effect=lambda group: did.append("sync")), \
                patch.object(run, "Lease", return_value=lease), patch.object(run, "TUNNEL", Mock(is_file=lambda: tunnel)), \
                patch.object(run, "origin", origin), patch.object(run.time, "sleep", side_effect=did.append), patch.dict(os.environ, BRUMESH_REHEARSAL="0"):
            with self.assertRaises(type(ends)):
                run.loop()
        return did

    def test_a_deploy_keeps_the_lease_and_a_failure_gives_it_to_the_other_machine(self):
        self.assertEqual(self.lead(False, True, SystemExit(143)), ["sync", "wait", "origin"])
        self.assertEqual(self.lead(False, False, RuntimeError("api exited")), ["sync", "wait", "origin", "give"])
        # the other machine asks first; its report was read again before the site opened
        self.assertEqual(self.lead(True, True, RuntimeError("api exited")),
                         ["sync", "wait", "sync", "origin", "give", self.run_module.AFTER_GIVE_S])

    def test_a_machine_that_no_longer_leads_does_not_publish_its_report(self):
        run = self.run_module
        with patch.object(run.subprocess, "run", return_value=Mock(returncode=0)), patch.object(run, "sync") as sync, \
                patch.object(run, "holder", return_value=("another", 3.0)), self.assertRaisesRegex(SystemExit, "another"):
            run.job("national")
        sync.assert_not_called()

    def test_every_job_has_a_period_a_first_run_and_a_limit(self):
        run = self.run_module
        self.assertEqual(run.PERIODS.keys(), run.FIRST.keys())
        self.assertEqual(run.PERIODS.keys(), run.LIMITS.keys())


class TestDeployRollsBack(unittest.TestCase):
    def test_a_failed_check_restores_the_previous_image(self):
        text = (ROOT / ".github/workflows/deploy.yml").read_text(encoding="utf-8")
        steps = re.split(r"\n      - ", text[text.index("Build the home image"):])
        order = [next(i for i, step in enumerate(steps) if mark in step)
                 for mark in ("PREVIOUS_IMAGE=", "docker stop -t 60", "Wait for this machine", "Check the national site", "if: failure()", "Drop old images")]
        self.assertEqual(order, sorted(order))
        rollback = steps[order[4]]
        self.assertIn('BRUMESH_HOME_IMAGE="$PREVIOUS_IMAGE" sh deploy/home/start.sh', rollback)
        self.assertIn("smoke.py --home --previous", rollback)     # the image before 2.72 has no /noeud
        self.assertNotIn("--previous", steps[order[3]])
        self.assertIn("! docker logs brumesh-origin 2>&1 | grep '^origin: gave the site away'", steps[order[3]])       # the public check may have been answered by the other machine
        self.assertNotIn("continue-on-error", text)          # the job stays red


if __name__ == "__main__":
    unittest.main()
