from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import base64
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import select
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Thread
from time import perf_counter
import unittest
from unittest.mock import patch

from tests import nokey  # noqa: F401
from meshinsight import api, coverage
from meshinsight import __version__
KERNEL_V = "learned-fit-v1@" + __version__
from meshinsight.compute import tasks
from meshinsight.compute.__main__ import assemble, cycle, work_units
from meshinsight.compute.experiment import compare, save
from meshinsight.compute.service import Service
from meshinsight.compute.store import BLOB_LEASE, LEASE, MAX_ATTEMPTS, QueueError, Store
from meshinsight.compute import worker as worker_module
from meshinsight.compute.worker import Worker
from tests import test_coverage as cov_fixtures


class Artifacts:
    def __init__(self):
        self.objects = {}
        self.endpoint = None
        self.downloaded = 0

    def host(self):
        return "bucket.fra1.example.test"

    def put(self, key, body):
        self.objects[key] = body

    def presign(self, method, key, ttl, **kwargs):
        # inputs live for the lease; a private job's result upload for its whole runtime
        assert (method == "GET" and 0 < ttl <= BLOB_LEASE) or (method == "PUT" and ttl > LEASE)
        return self.endpoint + "/" + key

    def delete(self, key):
        return self.objects.pop(key, None) is not None

    def get_to(self, key, stream, limit):
        raw = self.objects[key]
        assert len(raw) <= limit
        stream.write(raw)
        return len(raw)


@contextmanager
def http_servers(compute, artifacts, community=None, *, downloads=None, mynode=None):
    ready = Event()
    instances = []
    failures = []

    def make(address, handler):
        server = ThreadingHTTPServer(address, handler)
        instances.append(server)
        ready.set()
        return server

    def serve_api():
        try:
            api.serve(None, "127.0.0.1", 0, compute=compute, community=community, mynode=mynode)
        except BaseException as exc:
            failures.append(exc)
            ready.set()

    class Objects(BaseHTTPRequestHandler):
        def do_GET(self):
            if downloads:
                downloads.wait(timeout=10)
            raw = artifacts.objects[self.path[1:]]
            artifacts.downloaded += len(raw)
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            try:
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_PUT(self):
            artifacts.objects[self.path[1:]] = self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Objects) as objects, patch.object(api, "ThreadingHTTPServer", make):
        artifacts.endpoint = f"http://127.0.0.1:{objects.server_port}"
        artifact_thread = Thread(target=objects.serve_forever)
        api_thread = Thread(target=serve_api)
        artifact_thread.start()
        api_thread.start()
        try:
            if not ready.wait(10):
                raise RuntimeError("API did not start")
            if failures:
                raise failures[0]
            yield instances[0].server_port
        finally:
            if instances:
                instances[0].shutdown()
            objects.shutdown()
            artifact_thread.join(timeout=10)
            api_thread.join(timeout=10)


def call(port, path, *, host="bemeshlink.test", token=None, body=None, headers=None, basic=None):
    headers = {"Host": host, **(headers or {})}
    if token:
        headers["Authorization"] = "Bearer " + token
    if basic:
        authorization = base64.b64encode(("owner:" + basic).encode()).decode()
        headers["Authorization"] = "Basic " + authorization
    if body is not None:
        body = tasks.encode(body)
        headers["Content-Type"] = "application/json"
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET" if body is None else "POST", path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


class QueueFixture:
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now = 1_800_000_000.0
        self.store = Store(self.root / "compute.db", clock=lambda: self.now)
        self.store.migrate()
        self.artifacts = Artifacts()
        self.admin = "a" * 43
        self.service = Service(self.store, self.artifacts, "127.0.0.1", self.admin)
        self.cpu1 = self.store.invite("trusted", "cpu", visible=True)["token"]
        self.cpu2 = self.store.invite("trusted", "cpu")["token"]

    def enqueue(self, name, *, public=True, resource="cpu"):
        task = next(tasks.tiles(bytes([0, 100, 250, 255] * 64)))
        job = self.store.enqueue(tasks.digest(name.encode()), task, resource, public, self.artifacts.put)
        return job, tasks.execute(task)

class QueueTests(QueueFixture, unittest.TestCase):
    def test_two_workers_active_cutoff_recovery_duplicate_and_late_result(self):
        job_a, result = self.enqueue("A")
        job_b, _ = self.enqueue("B")
        with ThreadPoolExecutor(2) as pool:
            a, b = list(pool.map(self.store.claim, (self.cpu1, self.cpu2)))
        self.assertEqual({a["id"], b["id"]}, {job_a, job_b})
        self.assertIsNone(self.store.claim(self.cpu1))
        self.now += LEASE - 3
        self.store.heartbeat(self.cpu2, b["id"], b["lease"])
        self.now += 4
        self.store.submit(self.cpu2, b["id"], b["lease"], result, self.artifacts.put)
        replay = self.store.claim(self.cpu2)
        self.assertEqual(replay["id"], a["id"])
        self.assertNotEqual(replay["lease"], a["lease"])
        with self.assertRaisesRegex(QueueError, "périmé"):
            self.store.submit(self.cpu1, a["id"], a["lease"], result, self.artifacts.put)
        self.store.submit(self.cpu2, replay["id"], replay["lease"], result, self.artifacts.put)
        self.store.submit(self.cpu2, replay["id"], replay["lease"], result, self.artifacts.put)
        self.assertEqual(self.enqueue("A")[0], job_a)
        self.assertEqual(self.enqueue("A", public=False, resource="gpu")[0], job_a)
        state = self.store.dashboard()
        self.assertEqual([x["status"] for x in state["jobs"]], ["validated", "validated"])
        self.assertEqual(sum(row["attempts"] for row in state["jobs"]), 3)
        self.assertEqual(sum("results" in key for key in self.artifacts.objects), 2)

    def test_private_inaccessible_pause_quarantine_resume_and_revocation(self):
        volunteer = self.store.invite("volunteer", "cpu")["token"]
        private, _ = self.enqueue("private", public=False)
        self.enqueue("gpu", resource="gpu")
        with self.assertRaisesRegex(QueueError, "fermé"):
            self.store.claim(volunteer)
        self.store.control("flag", "community", True)
        self.assertIsNone(self.store.claim(volunteer))
        self.store.control("flag", "cpu_paused", True)
        self.assertIsNone(self.store.claim(self.cpu1))
        self.store.control("flag", "cpu_paused", False)
        job = self.store.claim(self.cpu1)
        self.assertEqual(job["id"], private)
        with self.assertRaisesRegex(QueueError, "périmé"):
            self.store.heartbeat(volunteer, private, job["lease"])
        with self.assertRaisesRegex(QueueError, "quarantaine"):
            self.store.submit(self.cpu1, private, job["lease"], {"version": 2}, self.artifacts.put)
        self.assertIn("quarantined", {j["status"] for j in self.store.dashboard()["jobs"]})
        self.assertFalse(any("results" in key for key in self.artifacts.objects))
        self.store.control("retry", private, None)
        self.store.control("revoke", self.cpu1.split(".")[0], None)
        with self.assertRaisesRegex(QueueError, "Jeton invalide"):
            self.store.claim(self.cpu1)
        self.assertEqual(self.store.claim(self.cpu2)["id"], private)
        self.assertNotIn(self.cpu1, json.dumps(self.store.dashboard()))

    def test_bounded_attempts_and_spaces_failure(self):
        job, result = self.enqueue("retries")
        for attempt in range(MAX_ATTEMPTS):
            current = self.store.claim(self.cpu1)
            if attempt == 0:
                def offline(*_):
                    raise OSError("Spaces unavailable")
                with self.assertRaises(OSError):
                    self.store.submit(self.cpu1, job, current["lease"], result, offline)
            self.now += LEASE + 1
        self.assertIsNone(self.store.claim(self.cpu1))
        self.assertEqual(self.store.dashboard()["jobs"][0]["status"], "failed")
        self.store.control("retry", job, None)
        self.assertEqual(Store(self.store.path, clock=lambda: self.now).claim(self.cpu1)["id"], job)

    def raw_job(self, name, *, resource="any", public=1, needs=None, priority=0):
        job = tasks.digest(name.encode())
        with self.store.connect(write=True) as conn:
            conn.execute("INSERT INTO jobs(id,category,resource,public,input_key,input_hash,expected,status,created,"
                         "queued,needs,priority) VALUES (?,'x',?,?,'k','h','{}','queued',?,?,?,?)",
                         (job, resource, public, self.now, self.now, needs and json.dumps(needs), priority))
        return job

    def test_capabilities_accept_a_gpu_profile_and_refuse_bad_values(self):
        good = {"slots": 1, "gpu_memory_mb": 8192, "gpu_name": "RTX 4060", "cuda": "8.9"}
        self.assertEqual(Store.capabilities(good), good)
        for bad in ({"gpu_memory_mb": -1}, {"cuda": "x" * 9}, {"gpu_name": 3}, {"gpu_name": "x" * 41}):
            with self.assertRaises(QueueError) as caught:
                Store.capabilities({"slots": 1, **bad})
            self.assertEqual(caught.exception.status, 400)

    def test_needs_send_a_job_only_to_a_machine_that_holds_it(self):
        job = self.raw_job("big", resource="gpu", needs={"gpu_memory_mb": 20000})
        small = self.store.invite("trusted", "gpu")["token"]
        big = self.store.invite("trusted", "gpu")["token"]
        bare = self.store.invite("trusted", "gpu")["token"]
        self.assertIsNone(self.store.claim(small, {"slots": 1, "gpu_memory_mb": 8192}))
        self.assertIsNone(self.store.claim(bare))
        self.assertEqual(self.store.claim(big, {"slots": 1, "gpu_memory_mb": 24576})["id"], job)

    def test_priority_beats_queue_order(self):
        self.enqueue("first")
        second, _ = self.enqueue("second")
        with self.store.connect(write=True) as conn:
            conn.execute("UPDATE jobs SET priority=10 WHERE id=?", (second,))
        self.assertEqual(self.store.claim(self.cpu1)["id"], second)

    def test_trusted_only_job_never_reaches_a_volunteer_even_if_it_fits(self):
        job = self.raw_job("private", public=0)
        self.store.control("flag", "community", True)
        volunteer = self.store.enroll("cpu")["token"]
        self.assertIsNone(self.store.claim(volunteer, {"slots": 1, "memory_mb": 1 << 20}))
        self.assertEqual(self.store.claim(self.cpu1)["id"], job)

    def private(self, name="fit", *, runtime=3600, category="learned-fit-v1"):
        job = tasks.digest(name.encode())
        return self.store.enqueue_private(job, category, KERNEL_V, "any", {"memory_mb": 4096}, 10, runtime,
                                          f"compute/v1/private/{job}.bin", "b" * 64)

    def test_private_job_goes_to_a_trusted_worker_with_urls_and_returns_a_digest(self):
        job = self.private()
        caps = {"slots": 1, "memory_mb": 8192, "kernels": {"learned-fit-v1": KERNEL_V}}
        self.store.control("flag", "community", True)
        volunteer = self.store.enroll("cpu")["token"]
        self.assertIsNone(self.store.claim(volunteer, caps))
        self.assertEqual(self.store.trusted_workers(KERNEL_V), 0)        # the volunteer does not count
        with http_servers(self.service, self.artifacts) as port:
            status, _, body = call(port, "/api/compute/v1/claim", host="127.0.0.1", token=self.cpu1, body={"capabilities": caps})
        claimed = json.loads(body)["job"]
        self.assertEqual(status, 200)
        self.assertEqual((claimed["id"], claimed["private"], claimed["max_seconds"]), (job, True, 3600))
        self.assertTrue(claimed["input_url"].endswith(f"compute/v1/private/{job}.bin"))
        from meshinsight.compute.store import private_result_key
        self.assertTrue(claimed["result_url"].endswith(private_result_key(job, claimed["lease"])))
        self.assertEqual(self.store.trusted_workers(KERNEL_V), 1)
        self.assertEqual([self.store.trusted_workers(KERNEL_V, None, r) for r in ("cpu", "gpu")], [1, 0])
        for _ in range(10):                                               # 300 s of renewals: past the tile cap
            self.now += 30
            self.store.heartbeat(self.cpu1, job, claimed["lease"])
        self.store.submit(self.cpu1, job, claimed["lease"], {"sha256": "a" * 64, "size": 10}, self.artifacts.put)
        state = self.store.private_state(job)
        self.assertEqual((state["status"], state["result_hash"], state["result_key"]),
                         ("validated", "a" * 64, private_result_key(job, claimed["lease"])))

    def test_the_parts_of_a_stage_go_to_as_many_machines_and_out_only_once(self):
        from meshinsight.compute.store import STAGE
        first, second = self.private("one", category=STAGE), self.private("two", category=STAGE)
        caps = {"slots": 4, "memory_mb": 24576, "kernels": {STAGE: KERNEL_V}}
        mine = self.store.claim(self.cpu1, caps)
        self.assertIsNone(self.store.claim(self.cpu1, caps))         # its other slots leave the second part
        self.assertEqual([self.store.trusted_workers(KERNEL_V, None, "cpu", free) for free in (False, True)], [1, 0])
        other = self.store.claim(self.cpu2, caps)
        self.assertEqual({mine["id"], other["id"]}, {first, second})
        self.store.fail(self.cpu1, mine["id"], mine["lease"])
        self.assertEqual(self.store.private_state(mine["id"])["status"], "failed")
        third = self.private("three", category=STAGE)
        self.assertEqual(self.store.claim(self.cpu1, caps)["id"], third)

    def test_private_result_with_a_bad_shape_is_quarantined(self):
        job = self.private()
        claimed = self.store.claim(self.cpu1, {"slots": 1, "memory_mb": 8192, "kernels": {"learned-fit-v1": KERNEL_V}})
        with self.assertRaises(QueueError) as caught:
            self.store.submit(self.cpu1, job, claimed["lease"], {"sha256": "x", "size": 10}, self.artifacts.put)
        self.assertEqual(caught.exception.status, 422)
        self.assertEqual(self.store.private_state(job)["status"], "quarantined")

    def test_private_jobs_do_not_count_in_tile_rates_and_survive_prune(self):
        job = self.private()
        caps = {"slots": 1, "memory_mb": 8192, "kernels": {"learned-fit-v1": KERNEL_V}}
        claimed = self.store.claim(self.cpu1, caps)
        self.now += 3000
        with self.store.connect(write=True) as conn:
            conn.execute("UPDATE jobs SET expires=? WHERE id=?", (self.now + 60, job))
        self.store.submit(self.cpu1, job, claimed["lease"], {"sha256": "a" * 64, "size": 10}, self.artifacts.put)
        with self.store.connect() as conn:
            self.assertEqual(Store.rates(conn, 0), {})
        other = self.private("other")
        self.store.claim(self.cpu2, caps)
        self.now += 5400
        with self.store.connect(write=True) as conn:
            conn.execute("UPDATE jobs SET expires=? WHERE id=?", (self.now + 60, other))
        self.store.prune()
        self.assertEqual(self.store.private_state(other)["status"], "running")

    def test_unclaimed_private_job_is_closed(self):
        job = self.private()
        self.store.close_private(job, "Non prise")
        self.assertEqual(self.store.private_state(job)["status"], "failed")
        self.assertIsNone(self.store.claim(self.cpu1, {"slots": 1, "memory_mb": 8192,
                                                       "kernels": {"learned-fit-v1": KERNEL_V}}))

    def test_worker_runs_a_private_job_and_uploads_its_result(self):
        from hashlib import sha256
        if worker_module.engine_for("cpu") is None:
            self.skipTest("NumPy absent: the worker announces no private category")
        payload = b"pickled job"
        job = tasks.digest(b"fit")
        key = f"compute/v1/private/{job}.bin"
        self.artifacts.put(key, payload)
        self.store.enqueue_private(job, "learned-fit-v1", KERNEL_V, "any", None, 10, 3600, key,
                                   sha256(payload).hexdigest())
        seen = []
        with http_servers(self.service, self.artifacts) as port, \
                patch("meshinsight.remote.run_job", lambda raw: seen.append(raw) or b"out"):
            with patch("meshinsight.learnfast.available", return_value=True):   # XGBoost: training announced
                worker = Worker(f"http://127.0.0.1:{port}", self.cpu1, "cpu", loopback=True)
            worker.run_once(Event())
        self.assertEqual(seen, [payload])
        uploaded = [v for k, v in self.artifacts.objects.items() if k.startswith(f"compute/v1/private/{job}.")
                    and k.endswith(".result")]
        self.assertEqual(uploaded, [b"out"])
        state = self.store.private_state(job)
        self.assertEqual((state["status"], state["result_hash"]), ("validated", sha256(b"out").hexdigest()))
        # An input that is not the announced one is never run.
        other = tasks.digest(b"other")
        okey = f"compute/v1/private/{other}.bin"
        self.artifacts.put(okey, b"tampered")
        self.store.enqueue_private(other, "learned-fit-v1", KERNEL_V, "any", None, 10, 3600, okey, "0" * 64)
        with http_servers(self.service, self.artifacts) as port, patch("meshinsight.remote.run_job") as run:
            with patch("meshinsight.learnfast.available", return_value=True):   # XGBoost: training announced
                worker = Worker(f"http://127.0.0.1:{port}", self.cpu1, "cpu", loopback=True)
            worker.run_once(Event())
        run.assert_not_called()
        self.assertEqual(self.store.private_state(other)["status"], "queued")      # failed once, retried

    # ---- offload.run: the site's side of a trusted-only job
    def fake_worker(self, token, transform, announce=None):
        """Claim the next private job as a trusted worker does and upload ``transform(input)``."""
        from hashlib import sha256
        caps = {"slots": 1, "memory_mb": 8192, "kernels": {"learned-fit-v1": KERNEL_V}}
        for _ in range(400):
            job = self.store.claim(token, caps)
            if job:
                out = transform(self.artifacts.objects[job["input_key"]])
                from meshinsight.compute.store import private_result_key
                self.artifacts.put(private_result_key(job["id"], job["lease"]), out)
                digest = sha256(announce if announce is not None else out).hexdigest()
                self.store.submit(token, job["id"], job["lease"], {"sha256": digest, "size": len(out)},
                                  self.artifacts.put)
                return
            time.sleep(0.01)

    def offload(self, **kwargs):
        from meshinsight.compute import offload
        return offload.run("learned-fit-v1", b"payload", resource="any", needs={"memory_mb": 4096}, priority=10,
                           runtime=3600, store=self.store, spaces=self.artifacts, poll=0.01, **kwargs)

    def test_offload_round_trip_through_a_trusted_worker(self):
        self.store.claim(self.cpu1, {"slots": 1, "memory_mb": 8192, "kernels": {"learned-fit-v1": KERNEL_V}})     # seen, announces it
        helper = Thread(target=self.fake_worker, args=(self.cpu1, lambda raw: raw.upper()))
        helper.start()
        self.assertEqual(self.offload(), b"PAYLOAD")
        helper.join()
        self.assertFalse([k for k in self.artifacts.objects if k.startswith("compute/v1/private/")])

    def test_offload_gives_up_when_nobody_can_take_it(self):
        self.assertIsNone(self.offload())                                  # no trusted worker: nothing queued
        self.assertEqual(self.store.dashboard()["jobs"], [])
        small = {"slots": 1, "memory_mb": 2048, "kernels": {"learned-fit-v1": KERNEL_V}}
        self.store.claim(self.cpu1, small)
        self.assertIsNone(self.offload())                                  # too small for it: no minute lost waiting
        self.assertEqual(self.store.dashboard()["jobs"], [])
        self.store.claim(self.cpu1, {**small, "memory_mb": 8192})
        ticks = iter(range(0, 10_000, 30))
        self.assertIsNone(self.offload(clock=lambda: next(ticks), sleep=lambda _: None))
        job, = self.store.dashboard()["jobs"]
        self.assertEqual((job["status"], job["error"]), ("failed", "Non prise"))
        self.assertFalse([k for k in self.artifacts.objects if k.startswith("compute/v1/private/")])

    def test_a_deploy_during_the_wait_leaves_nothing_behind(self):
        self.store.claim(self.cpu1, {"slots": 1, "memory_mb": 8192, "kernels": {"learned-fit-v1": KERNEL_V}})

        def deploy(_):
            self.assertTrue([k for k in self.artifacts.objects if k.startswith("compute/v1/private/")])
            raise SystemExit(143)
        with patch("sys.stderr"), self.assertRaises(SystemExit):
            self.offload(sleep=deploy)
        job, = self.store.dashboard()["jobs"]
        self.assertEqual((job["status"], job["error"]), ("failed", "Erreur du site"))
        self.assertFalse([k for k in self.artifacts.objects if k.startswith("compute/v1/private/")])

    def test_offload_refuses_a_result_whose_digest_differs(self):
        self.store.claim(self.cpu1, {"slots": 1, "memory_mb": 8192, "kernels": {"learned-fit-v1": KERNEL_V}})
        helper = Thread(target=self.fake_worker, args=(self.cpu1, lambda raw: b"x"), kwargs={"announce": b"y"})
        helper.start()
        with patch("sys.stderr"):
            self.assertIsNone(self.offload())
        helper.join()

    def test_each_lease_uploads_to_its_own_result_key(self):
        job = self.private()
        caps = {"slots": 1, "memory_mb": 8192, "kernels": {"learned-fit-v1": KERNEL_V}}
        with http_servers(self.service, self.artifacts) as port:
            first = json.loads(call(port, "/api/compute/v1/claim", host="127.0.0.1", token=self.cpu1,
                                    body={"capabilities": caps})[2])["job"]
            self.now += LEASE + 1                                         # lost: requeued
            second = json.loads(call(port, "/api/compute/v1/claim", host="127.0.0.1", token=self.cpu2,
                                     body={"capabilities": caps})[2])["job"]
        self.assertEqual(second["id"], job)
        self.assertNotEqual(first["result_url"], second["result_url"])
        self.store.submit(self.cpu2, job, second["lease"], {"sha256": "a" * 64, "size": 10}, self.artifacts.put)
        self.assertTrue(second["result_url"].endswith(self.store.private_state(job)["result_key"]))

    def test_offload_gives_up_when_a_lost_job_is_not_taken_again(self):
        self.store.claim(self.cpu1, {"slots": 1, "memory_mb": 8192, "kernels": {"learned-fit-v1": KERNEL_V}})
        clock = {"t": 0.0}

        def sleep(_):
            clock["t"] += 10
            if clock["t"] == 10:                                          # taken, then the lease is lost
                self.store.claim(self.cpu1, {"slots": 1, "memory_mb": 8192, "kernels": {"learned-fit-v1": KERNEL_V}})
            if clock["t"] == 20:
                self.now += LEASE + 1

        self.assertIsNone(self.offload(clock=lambda: clock["t"], sleep=sleep))
        self.assertLess(clock["t"], 200)                                  # not the job's whole hour
        self.assertEqual(self.store.dashboard()["jobs"][0]["error"], "Non prise")

    def test_owner_marks_a_worker_trusted_then_volunteer_again(self):
        self.store.control("flag", "community", True)
        token = self.store.enroll("cpu")["token"]
        worker = token.split(".")[0]
        caps = {"slots": 1, "memory_mb": 8192, "kernels": {"learned-fit-v1": KERNEL_V}}
        job = self.private()
        self.assertIsNone(self.store.claim(token, caps))
        self.store.control("trust", worker, None)
        claimed = self.store.claim(token, caps)
        self.assertEqual(claimed["id"], job)
        self.store.control("distrust", worker, None)
        self.assertEqual(self.store.private_state(job)["status"], "queued")      # its lease is cut
        self.assertIsNone(self.store.claim(token, caps))
        actions = [row["action"] for row in self.store.dashboard()["audit"]]
        self.assertIn("trust", actions)
        self.assertIn("distrust", actions)

    def test_trust_refuses_a_revoked_worker(self):
        worker = self.cpu2.split(".")[0]
        self.store.control("revoke", worker, None)
        with self.assertRaises(QueueError) as caught:
            self.store.control("trust", worker, None)
        self.assertEqual(caught.exception.status, 404)

    def test_offload_deadline_counts_the_upload(self):
        self.store.claim(self.cpu1, {"slots": 1, "memory_mb": 8192, "kernels": {"learned-fit-v1": KERNEL_V}})
        clock = {"t": 0.0}
        artifacts = self.artifacts

        class Slow:
            def put(self, key, body):            # a 360 MB walk on a slow uplink
                clock["t"] += 4000
                artifacts.put(key, body)

            def __getattr__(self, name):
                return getattr(artifacts, name)

        from meshinsight.compute import offload
        with patch("sys.stderr"):
            got = offload.run("learned-fit-v1", b"payload", resource="any", needs=None, priority=10, runtime=3600,
                              store=self.store, spaces=Slow(), clock=lambda: clock["t"], sleep=lambda _: None)
        self.assertIsNone(got)
        self.assertEqual(clock["t"], 4000)                                # gave up at once, not an hour later

    def test_offload_refuses_a_payload_above_the_limit(self):
        from meshinsight.compute import offload
        self.store.claim(self.cpu1, {"slots": 1, "memory_mb": 8192, "kernels": {"learned-fit-v1": KERNEL_V}})
        with patch.object(offload, "MAX_PRIVATE", 4), patch("sys.stderr"):
            self.assertIsNone(self.offload())                     # b"payload": 7 bytes
        self.assertEqual(self.store.dashboard()["jobs"], [])
        self.assertFalse([k for k in self.artifacts.objects if k.startswith("compute/v1/private/")])

    def test_site_status_is_private_and_reports_disabled_sources(self):
        with http_servers(self.service, self.artifacts) as port:
            self.assertEqual(call(port, "/admin/site")[0], 401)
            self.assertEqual(call(port, "/admin/site", token=self.cpu1)[0], 401)
            self.assertEqual(call(port, "/admin/site", basic=self.admin, host="127.0.0.1")[0], 404)
            status, headers, body = call(port, "/admin/site", basic=self.admin)
            self.assertEqual(status, 200)
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertEqual(json.loads(body), dict.fromkeys(
                ("report", "reception", "wardrive", "assistant"), {"status": "disabled"}))

    def test_owner_hides_a_node_and_queues_an_erasure(self):
        from meshinsight import privacy
        from meshinsight.config import load_config
        from meshinsight.mynode import MyNode
        from meshinsight.store import Store as PacketStore
        db, key = self.root / "mesh.db", "ab" * 32
        PacketStore(db).close()
        mynode = MyNode(db, privacy.Blocklist(db), load_config(None))
        write = {"X-BeMesh-Admin": "1", "Origin": "https://bemeshlink.test"}
        with http_servers(self.service, self.artifacts, mynode=mynode) as port:
            self.assertEqual(call(port, "/admin/privacy")[0], 401)
            self.assertEqual(call(port, "/admin/privacy", body={"action": "block", "key": key}, headers=write)[0], 401)
            self.assertEqual(call(port, "/admin/privacy", basic=self.admin, body={"action": "block", "key": key})[0], 403)
            for bad in ({"action": "block", "key": key[:8]}, {"action": "wipe", "key": key}, {}):
                self.assertEqual(call(port, "/admin/privacy", basic=self.admin, body=bad, headers=write)[0], 400)
            self.assertEqual(json.loads(call(port, "/admin/privacy", basic=self.admin)[2])["blocked"], [])
            status, _, body = call(port, "/admin/privacy", basic=self.admin, body={"action": "erase", "key": key}, headers=write)
            state = json.loads(body)
            self.assertEqual((status, [b["key"] for b in state["blocked"]], state["erase_queue"]), (200, [key], False))
            self.assertEqual([(r["action"], r["state"]) for r in state["requests"]], [("erase", "queued")])
            self.assertEqual(mynode.blocklist.keys(), {key})
            state = json.loads(call(port, "/admin/privacy", basic=self.admin, body={"action": "unblock", "key": key}, headers=write)[2])
            self.assertEqual((state["blocked"], state["requests"][0]["state"]), ([], "cancelled"))
        with http_servers(self.service, self.artifacts) as port:
            self.assertEqual(call(port, "/admin/privacy", basic=self.admin)[2], b"{}")

    def test_http_owner_authentication_and_two_real_worker_clients(self):
        first, _ = self.enqueue("first")
        second, _ = self.enqueue("second")
        with http_servers(self.service, self.artifacts, downloads=Barrier(2)) as port:
            self.assertEqual(call(port, "/admin")[0], 401)
            self.assertEqual(call(port, "/admin/style.css")[0], 401)
            page = call(port, "/admin", basic=self.admin)[2].decode()
            for asset in re.findall(r'(?:src|href)="(/admin/[^"]+)"', page):       # everything the page loads is served
                status, _, body = call(port, asset, basic=self.admin)
                self.assertEqual(status, 200, asset)
                self.assertNotIn(b"__ARCHIVO__", body)
            self.assertEqual(call(port, "/admin/state", token=self.cpu1)[0], 401)
            self.store.control("flag", "community", False)
            self.assertEqual(call(port, "/api/compute/v1/enroll", host="127.0.0.1", body={})[0], 403)
            self.store.control("flag", "community", True)
            ok, _, body = call(port, "/api/compute/v1/enroll", host="127.0.0.1", body={})
            self.assertEqual(ok, 200)
            joined = json.loads(body)["token"]
            self.assertEqual(call(port, "/api/compute/v1/claim", host="127.0.0.1", token=joined, body={})[0], 200)
            self.assertEqual(call(port, "/api/compute/v1/enroll", host="127.0.0.1", body={"x": 1})[0], 400)
            self.assertEqual(call(port, "/api/compute/v1/enroll", host="127.0.0.1", body={"resource": "tpu"})[0], 400)
            ok, _, body = call(port, "/api/compute/v1/enroll", host="127.0.0.1", body={"resource": "gpu"})
            self.assertEqual(ok, 200)
            with self.store.connect() as conn:
                row = conn.execute("SELECT trust,resource,visible FROM workers WHERE id=?",
                                   (json.loads(body)["worker"],)).fetchone()
            self.assertEqual(tuple(row), ("volunteer", "gpu", 1))
            status, headers, script = call(port, "/worker-install")
            self.assertEqual((status, headers["Content-Type"]), (200, "text/plain; charset=utf-8"))
            self.assertTrue(script.startswith(b"#!/bin/sh"))
            self.assertIn(b"/api/compute/v1/enroll", script)
            self.assertEqual(call(port, "/worker-install", host="127.0.0.1")[0], 200)
            self.assertEqual(call(port, "/worker-install", body={})[0], 405)
            # No invitation route: enrollment is the only way in.
            self.assertEqual(call(port, "/admin/invite", basic=self.admin, body={"trust": "trusted", "resource": "cpu"},
                                  headers={"X-BeMesh-Admin": "1"})[0], 404)
            self.store.control("flag", "community", False)
            ok, _, body = call(port, "/api/compute/v1/bootstrap", host="127.0.0.1")
            self.assertEqual(ok, 200)
            self.assertEqual(json.loads(body)["space_host"], "bucket.fra1.example.test")
            self.assertEqual(call(port, "/api/compute/v1/bootstrap")[0], 404)
            self.assertEqual(call(port, "/admin/control", body={})[0], 401)
            self.assertEqual(call(port, "/admin/control", basic=self.admin, body={})[0], 403)
            self.assertEqual(call(port, "/admin/control", basic=self.admin, body={},
                                  headers={"X-BeMesh-Admin": "1", "Origin": "https://wrong.test"})[0], 403)
            self.assertEqual(call(port, "/admin", basic=self.admin, host="127.0.0.1")[0], 404)
            self.assertEqual(call(port, "/api/compute/v1/claim", token=self.cpu1, body={})[0], 404)
            ok, headers, body = call(port, "/admin/state", basic=self.admin)
            self.assertEqual(ok, 200)
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertIn(first, [j["id"] for j in json.loads(body)["jobs"]])
            start = perf_counter()
            def run(token):
                return Worker(f"http://127.0.0.1:{port}", token, "cpu", loopback=True).run_once(Event())
            with ThreadPoolExecutor(2) as pool:
                self.assertEqual(list(pool.map(run, (self.cpu1, self.cpu2))), [True, True])
            self.assertLess(perf_counter() - start, 10)
            jobs = self.store.dashboard()["jobs"]
            self.assertEqual({j["id"] for j in jobs if j["status"] == "validated"}, {first, second})
            self.store.control("revoke", self.cpu1.split(".")[0], None)
            self.assertEqual(call(port, "/api/compute/v1/claim", host="127.0.0.1", token=self.cpu1, body={})[0], 401)

    def test_worker_process_killed_during_calculation_is_replaced(self):
        for name in ("first", "second"):
            self.enqueue(name)
        with http_servers(self.service, self.artifacts) as port:
            origin = f"http://127.0.0.1:{port}"
            command = (
                "from threading import Event\n"
                "from meshinsight.compute import tasks\n"
                "from meshinsight.compute.worker import Worker\n"
                "import sys\n"
                "def slow_compute(*args):\n"
                "    print('computing', flush=True)\n"
                "    Event().wait(30)\n"
                "tasks.execute = slow_compute\n"
                "Worker(sys.argv[1], sys.stdin.readline().strip(), 'cpu', loopback=True).run_once(Event())\n"
            )
            with subprocess.Popen([sys.executable, "-c", command, origin],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
                try:
                    process.stdin.write(self.cpu1 + "\n")
                    process.stdin.close()
                    self.assertTrue(select.select([process.stdout], [], [], 5)[0])
                    self.assertEqual(process.stdout.readline().strip(), "computing")
                    second = Worker(origin, self.cpu2, "cpu", loopback=True)
                    self.assertTrue(second.run_once(Event()))
                    process.kill()
                    self.assertLess(process.wait(timeout=5), 0)
                    self.now += LEASE + 1
                    self.assertTrue(second.run_once(Event()))
                    rows = self.store.dashboard()["jobs"]
                    self.assertEqual({row["status"] for row in rows}, {"validated"})
                    self.assertEqual(sorted(row["attempts"] for row in rows), [1, 2])
                finally:
                    if process.poll() is None:
                        process.kill()

    def test_assembly_requires_all_units_and_revalidates_spaces(self):
        raw = bytes([0, 100, 250, 255] * 100)
        report = self.root / "report.json"
        report.write_text(json.dumps({"meta": {"region": {"code": "be"}},
                                      "coverage": {"ok": True, "grid": {"size": 20, **coverage.encode_grid(raw, 20)}}}))
        units = list(work_units(report))
        ids = [self.store.enqueue(unit, task, "cpu", True, self.artifacts.put) for unit, task in units]
        hist = [raw.count(i) for i in range(tasks.BIN_COUNT)]
        expected = {"version": 1, "histogram": hist, "nodata": raw.count(255)}
        with self.assertRaisesRegex(ValueError, "incomplet"):
            assemble(self.store, self.artifacts, ids, expected)
        while job := self.store.claim(self.cpu1):
            task = json.loads(self.artifacts.objects[job["input_key"]])
            self.store.submit(self.cpu1, job["id"], job["lease"], tasks.execute(task), self.artifacts.put)
        result = assemble(self.store, self.artifacts, ids, expected)
        self.assertEqual(result["histogram"], hist)
        key = next(key for key in self.artifacts.objects if "results" in key)
        self.artifacts.objects[key] += b" "
        with self.assertRaisesRegex(ValueError, "altéré"):
            assemble(self.store, self.artifacts, ids, expected)


    def national_report(self, raw):
        report = self.root / "report.json"
        report.write_text(json.dumps({"meta": {"region": {"code": "be"}},
                                      "coverage": {"ok": True, "grid": {"size": 20, **coverage.encode_grid(raw, 20)}}}))
        return report

    def drain(self, token):
        while job := self.store.claim(token):
            task = json.loads(self.artifacts.objects[job["input_key"]])
            self.store.submit(token, job["id"], job["lease"], tasks.execute(task), self.artifacts.put)

    def test_production_cycle_feeds_waits_verifies_and_retires_old_grids(self):
        old = self.national_report(bytes([1, 100, 250, 255] * 100))
        ticks = iter(range(0, 10_000, 10))
        idle = cycle(self.store, self.artifacts, old, wait=30, sleeper=lambda _: None, clock=lambda: next(ticks))
        self.assertEqual((idle["status"], idle["pending"], idle["blocked"]), ("incomplete", 4, []))
        self.now += 7200
        report = self.national_report(bytes([0, 100, 250, 255] * 100))
        ticks = iter(range(0, 10_000, 10))
        done = cycle(self.store, self.artifacts, report, wait=600,
                     sleeper=lambda _: self.drain(self.cpu1), clock=lambda: next(ticks))
        self.assertEqual((done["status"], done["jobs"], done["retired"]), ("verified", 4, 4))
        with self.store.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM jobs WHERE status='queued'").fetchone()[0], 0)
        # The same grid again: units are deduplicated and already verified.
        again = cycle(self.store, self.artifacts, report, wait=0, sleeper=lambda _: None)
        self.assertEqual((again["status"], again["retired"]), ("verified", 0))

    def test_worker_backoff_and_liveness(self):
        for failures in range(1, 12):
            self.assertLessEqual(Worker.backoff(failures), worker_module.BACKOFF_MAX + 1)
        self.assertGreaterEqual(Worker.backoff(1), 6)

        class Refused:
            headers = {"Retry-After": "42"}
        self.assertEqual(worker_module.retry_after(Refused(), 7), 42)
        Refused.headers = {"Retry-After": "soon"}
        self.assertEqual(worker_module.retry_after(Refused(), 7), 7)
        with patch.object(worker_module, "ALIVE", self.root / "alive"):
            self.assertFalse(worker_module.healthy())
            worker_module.alive()
            self.assertTrue(worker_module.healthy())
            self.assertFalse(worker_module.healthy(max_age=-1))

    def test_dashboard_exposes_worker_reliability(self):
        worker = self.store.dashboard()["workers"][0]
        self.assertEqual((worker["reliability"], worker["maxdev"]), ("nouveau", None))


class TilingTests(unittest.TestCase):
    def test_tiles_share_terrain_clutter_and_centered_model(self):
        from tests import test_fastgrid as fast
        original, _ = fast.scene(field=True)
        nodes = {node[0]: [node[3], node[4], node[5], node[6]] for node in original.nodes}
        # Use the same learned payload as the existing CPU/GPU parity scene.
        model = {**fast.MODEL}
        frozen = original.learned.payload
        field = original.field.to_json()
        plan = {"model": model, "nodes": nodes}
        reach = coverage.Reach(model, nodes, nodes, original.center, sigma_db=original.sigma,
                               terrain=original.terrain, clutter=original.clutter,
                               clutter_ref=original.clutter_ref, learned=frozen, field=field)
        grid = reach.grid(16.0, 4.0, quad=3, backend=None, workers=1)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "coverage.json"
            save(path, plan, reach, list(nodes), frozen, field, None, 16.0, 4.0, 3, grid)
            result = compare(path, rows=2, processes=2)
        self.assertEqual(result["different_cells"], 0)
        self.assertEqual(result["different_edge_cells"], 0)
        self.assertEqual(result["different_metrics"], [])

    def test_tiles_match_national_boundaries_and_field(self):
        radius, step, quad = 152.0, 5.0, 3
        nodes = cov_fixtures.TestReach.nodes
        field = {"step_km": 10, "bandwidth_km": 10, "columns": 3, "cells": [[0, 0, 0.4]]}
        reach = coverage.Reach(cov_fixtures.MODEL, nodes, nodes, cov_fixtures.CENTER, sigma_db=4, field=field)
        grid = reach.grid(radius, step, quad=quad, backend=None, workers=1)
        plan = {"model": cov_fixtures.MODEL, "nodes": nodes}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "coverage.json"
            save(path, plan, reach, list(nodes), None, field, None, radius, step, quad, grid)
            result = compare(path, rows=7, processes=2)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertGreater(result["tiles"], 2)
        self.assertEqual(result["different_cells"], 0)
        self.assertEqual(result["different_edge_cells"], 0)
        self.assertEqual(result["different_metrics"], [])


if __name__ == "__main__":
    unittest.main()


class SelfHostedStorageTest(unittest.TestCase):
    def test_path_addressing_for_a_self_hosted_bucket(self):
        from meshinsight.compute.service import spaces_from_env
        env = {"BEMESH_COMPUTE_S3_ENDPOINT": "https://s3.example.org", "BEMESH_COMPUTE_S3_BUCKET": "tiles",
               "BEMESH_COMPUTE_S3_KEY": "K", "BEMESH_COMPUTE_S3_SECRET": "S", "BEMESH_COMPUTE_S3_REGION": "us-east-1",
               "BEMESH_COMPUTE_S3_ADDRESSING": "path"}
        with patch.dict("os.environ", env):
            s3 = spaces_from_env()
        self.assertEqual(s3.host(), "s3.example.org")
        self.assertTrue(s3.presign("GET", "a/b", 60, now=0).startswith("https://s3.example.org/tiles/a/b?"))
        with patch.dict("os.environ", {**env, "BEMESH_COMPUTE_S3_ADDRESSING": ""}):
            self.assertEqual(spaces_from_env().host(), "tiles.s3.example.org")
