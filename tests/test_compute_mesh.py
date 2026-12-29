"""The queue's side of a repeater's 3D model: public blob jobs (compute/mesh.py)."""
from datetime import datetime, timezone
from hashlib import sha256
import sys
import tempfile
from threading import Event, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from tests import nokey  # noqa: F401
from meshinsight.compute import mesh, tasks, worker as worker_module
from meshinsight.compute.community import Community, migrate
from meshinsight.compute.store import BLOB_LEASE, LEASE, PHOTOS, QueueError, private_result_key
from meshinsight.compute.worker import Worker
from tests.test_compute import QueueFixture, call, http_servers

CAPS = {"slots": 4, "memory_mb": 2048, "kernels": {mesh.CATEGORY: mesh.KERNEL}}
# The real kernel needs Numba and SciPy, and its own test: here only its bytes travel.
KERNEL = {"meshinsight.repeatermesh": SimpleNamespace(run_job=lambda payload, cancelled: payload[::-1])}


def client(port, token, resource="cpu", *, memory=2048, slots=4):
    with patch.object(worker_module, "engine_for", return_value=None), \
            patch.object(worker_module, "memory_mb", return_value=memory), \
            patch.object(worker_module, "mesh_ready", return_value=True):
        return Worker(f"http://127.0.0.1:{port}", token, resource, loopback=True, slots=slots)


class MeshJobs(QueueFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.now = datetime(2026, 12, 23, tzinfo=timezone.utc).timestamp()
        self.store.control("flag", "community", True)
        self.a, self.b = (self.store.enroll(resource)["token"] for resource in ("cpu", "gpu"))
        self.job = mesh.enqueue(self.store, self.artifacts, "a" * 64, b"cut-out pictures")

    def objects(self):
        return [key for key in self.artifacts.objects if key.startswith("compute/v1/private/")]

    def send(self, token, claimed, raw=b"model", announce=None):
        self.artifacts.put(private_result_key(claimed["id"], claimed["lease"]), raw)
        self.store.submit(token, claimed["id"], claimed["lease"],
                          {"sha256": sha256(announce or raw).hexdigest(), "size": len(raw)}, self.artifacts.put)

    def state(self):
        return self.store.private_state(self.job)["status"]

    def test_any_volunteer_with_the_memory_and_the_current_code_takes_it(self):
        for caps in (None, {**CAPS, "memory_mb": mesh.NEEDS["memory_mb"] - 1}, {**CAPS, "kernels": {mesh.CATEGORY: mesh.CATEGORY + "@old"}}):
            self.assertIsNone(self.store.claim(self.a, caps))
        for token, resource in ((self.a, "cpu"), (self.b, "gpu")):       # with a graphics card or not
            claimed = self.store.claim(token, CAPS)
            self.assertEqual((claimed["id"], claimed["public"], claimed["resource"], claimed["lease_seconds"]),
                             (self.job, True, resource, BLOB_LEASE))
            self.assertNotIn("private", claimed)
            self.now += BLOB_LEASE + 1

    def test_one_at_a_time_and_the_map_first(self):
        self.now += 1
        mesh.enqueue(self.store, self.artifacts, "b" * 64, b"another repeater")
        tile = tasks.digest(b"tile")
        with self.store.connect(write=True) as conn:
            conn.execute("INSERT INTO jobs(id,category,resource,public,input_key,input_hash,expected,status,created,queued,priority)"
                         " VALUES (?,'x','any',1,'k','h','{}','queued',?,?,30)", (tile, self.now, self.now))
        first, second = self.store.claim(self.a, CAPS), self.store.claim(self.a, CAPS)
        self.assertEqual((first["id"], second["id"]), (tile, self.job))
        self.assertIsNone(self.store.claim(self.a, CAPS))             # the second model goes to another machine
        self.assertIsNotNone(self.store.claim(self.b, CAPS))

    def test_credited_only_after_the_sites_verdict(self):
        migrate(self.store)
        board = Community(self.store, {"compute"})
        claimed = self.store.claim(self.a, CAPS)
        for _ in range(8):                                           # past the first lease
            self.now += 100
            self.store.heartbeat(self.a, self.job, claimed["lease"])
        self.send(self.a, claimed)
        self.send(self.a, claimed)                                   # an answer lost on the way: sent again
        self.assertEqual(board.standings("compute", "month")["scores"], [])
        self.assertEqual(mesh.collect(self.store, self.artifacts, self.job), ("submitted", b"model"))
        mesh.settle(self.store, self.artifacts, self.job, True)
        self.assertEqual([row["points"] for row in board.standings("compute", "month")["scores"]], [mesh.POINTS])
        self.assertEqual(self.objects(), [])
        with self.store.connect() as conn:                           # a model earns no trust for map tiles
            self.assertEqual(conn.execute("SELECT SUM(verified) AS n FROM workers").fetchone()["n"], 0)

    def test_a_refused_model_goes_to_another_worker_then_ends_without_a_strike(self):
        self.send(self.a, self.store.claim(self.a, CAPS))
        mesh.settle(self.store, self.artifacts, self.job, False, "Trop loin des photos")
        self.assertIsNone(self.store.claim(self.a, CAPS))
        self.send(self.b, self.store.claim(self.b, CAPS), announce=b"something else")
        self.assertEqual(mesh.collect(self.store, self.artifacts, self.job), ("failed", None))
        self.assertEqual(self.objects(), [])
        self.assertEqual({w["strikes"] for w in self.store.dashboard()["workers"]}, {0})

    def test_a_failure_changes_worker_but_a_lost_lease_does_not(self):
        claimed = self.store.claim(self.a, CAPS)
        self.now += BLOB_LEASE + 1
        again = self.store.claim(self.a, CAPS)                       # its machine restarted
        self.assertEqual(again["id"], self.job)
        with self.assertRaises(QueueError):
            self.store.heartbeat(self.a, self.job, claimed["lease"])
        self.store.fail(self.a, self.job, again["lease"])
        self.assertIsNone(self.store.claim(self.a, CAPS))
        self.assertIsNotNone(self.store.claim(self.b, CAPS))

    def test_it_waits_for_days_and_follows_the_code(self):
        self.now += 5 * 86400
        self.store.prune()
        self.store.retire([])
        self.assertEqual(self.state(), "queued")
        with patch.object(mesh, "KERNEL", mesh.CATEGORY + "@new"):
            self.assertEqual(mesh.collect(self.store, self.artifacts, self.job), ("queued", None))
        self.assertIsNone(self.store.claim(self.a, CAPS))
        self.assertIsNotNone(self.store.claim(self.a, {**CAPS, "kernels": {mesh.CATEGORY: mesh.CATEGORY + "@new"}}))

    def test_the_owner_takes_it_back(self):
        self.send(self.a, self.store.claim(self.a, CAPS))
        mesh.drop(self.store, self.artifacts, self.job, "Retiré")
        self.assertEqual((self.state(), self.objects()), ("failed", []))
        self.now += 3 * 86400
        self.store.prune()                                           # and forgotten: a late verdict harms nothing
        self.assertEqual(mesh.settle(self.store, self.artifacts, self.job, True), "failed")
        self.assertEqual(mesh.collect(self.store, self.artifacts, self.job), ("failed", None))

    def test_a_real_client_runs_it_and_uploads_through_a_url_of_its_exact_size(self):
        signed = []
        presign = self.artifacts.presign
        self.artifacts.presign = lambda *a, **k: signed.append((a[0], k.get("headers"))) or presign(*a, **k)
        with http_servers(self.service, self.artifacts) as port, patch.object(mesh, "MAX_RESULT", 1000), \
                patch.dict(sys.modules, KERNEL):
            status, _, _ = call(port, "/api/compute/v1/upload", host="127.0.0.1", token=self.a,
                                body={"id": self.job, "lease": "x" * 43, "size": 5})
            self.assertEqual(status, 409)                            # nobody's lease
            worker = client(port, self.a)
            self.assertEqual(worker.caps["kernels"][mesh.CATEGORY], mesh.KERNEL)
            self.assertTrue(worker.run_once(Event()))
            status, raw = mesh.collect(self.store, self.artifacts, self.job)
            self.assertEqual((status, raw), ("submitted", b"cut-out pictures"[::-1]))
            self.assertEqual(signed, [("GET", None), ("PUT", {"Content-Length": 16})])
            mesh.settle(self.store, self.artifacts, self.job, False, "test")
            claimed = self.store.claim(self.b, CAPS)
            status, _, _ = call(port, "/api/compute/v1/upload", host="127.0.0.1", token=self.b,
                                body={"id": self.job, "lease": claimed["lease"], "size": 1001})
            self.assertEqual(status, 413)

    def test_a_restart_of_the_site_does_not_lose_the_work(self):
        worker = Worker.__new__(Worker)
        answers = [URLError("down"), HTTPError("u", 502, "", {}, None), {"ok": True}]

        def request(operation, value):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        worker.request = request
        with patch.object(worker_module.time, "sleep"):
            self.assertEqual(worker.insist("result", {}, 300), {"ok": True})
            answers[:] = [HTTPError("u", 409, "", {}, None), {"ok": True}]
            with self.assertRaises(HTTPError):
                worker.insist("result", {}, 300)                     # a no is a no
        self.assertGreater(BLOB_LEASE, 6 * LEASE)

    def test_a_private_answer_is_announced_again_after_a_restart(self):
        worker, answers = client(1, "t"), [HTTPError("u", 503, "", {}, None), {"ok": True}]
        job = {"id": "c" * 64, "lease": "l", "category": PHOTOS, "resource": "cpu", "private": True, "lease_seconds": 45}

        def request(operation, value):
            answer = {"job": job} if operation == "claim" else answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        worker.request, worker.execute = request, lambda *_: ({}, 1, 0)
        with patch.object(worker_module.time, "sleep"):
            self.assertTrue(worker.run_once(Event()))
        self.assertEqual(answers, [])

    def test_a_heartbeat_the_site_missed_is_not_a_lost_lease(self):
        job = {"id": "c" * 64, "lease": "l", "category": mesh.CATEGORY, "resource": "cpu", "public": True, "lease_seconds": 0.6}
        for beat, sent, ended in ((HTTPError("u", 502, "", {}, None), ["result"], False), (HTTPError("u", 409, "", {}, None), [], True)):
            worker, beaten, calls, seen = client(1, "t"), Event(), [], []

            def request(operation, value):
                if operation == "claim":
                    return {"job": job}
                if operation == "heartbeat":
                    if not beaten.is_set():
                        beaten.set()
                        raise beat
                    return {"ok": True}
                calls.append(operation)

            def compute(job, slot, cancelled):
                beaten.wait(10)
                worker_module.time.sleep(0.05)
                seen.append(cancelled())
                return {}, 1, 0
            worker.request, worker.execute = request, compute
            self.assertTrue(worker.run_once(Event()))
            self.assertEqual((calls, seen), (sent, [ended]))

    def test_nothing_is_sent_once_the_lease_is_lost(self):
        job = {"id": "c" * 64, "lease": "l", "category": PHOTOS, "private": True, "input_url": "in", "result_url": "out",
               "input_hash": sha256(b"photos").hexdigest()}
        for lost_meanwhile in (False, True):
            worker, lost, sent = client(1, "t"), Event(), []
            worker.fetch, worker.upload = lambda url, limit: b"photos", lambda url, raw: sent.append(raw)

            def prepare(raw, cancelled):
                if lost_meanwhile:
                    lost.set()
                return raw[::-1]
            with patch.dict(sys.modules, {"meshinsight.scans": SimpleNamespace(prepare_job=prepare)}):
                if lost_meanwhile:
                    self.assertRaises(RuntimeError, worker.run_blob, job, lost.is_set)
                else:
                    worker.run_blob(job, lost.is_set)
            self.assertEqual(sent, [] if lost_meanwhile else [b"sotohp"])

    def test_only_an_equipped_machine_announces_the_photos(self):
        with tempfile.NamedTemporaryFile() as network:
            for tools, path, memory, ready in ((True, network.name, 8192, True), (False, network.name, 8192, False),
                                               (True, "", 8192, False), (True, network.name + ".no", 8192, False), (True, network.name, 6000, False)):
                with patch.object(worker_module, "find_spec", lambda name: tools or None), patch.dict("os.environ", MESHINSIGHT_SCAN_NETWORK=path):
                    self.assertEqual(PHOTOS in client(1, "t", memory=memory).caps["kernels"], ready, (tools, path, memory))

    def test_a_machine_without_the_packages_does_not_announce_it(self):
        for missing in ("numba", "scipy"):
            with patch.dict(sys.modules, {missing: None}):
                self.assertFalse(worker_module.mesh_ready())

    def test_a_model_never_outgrows_the_memory_beside_the_tiles(self):
        # (memory, slots) -> slots of tiles a model takes: the installer's sizes, then a GPU worker's
        for memory, slots, taken in ((1536, 3, 3), (1728, 4, 3), (3008, 8, 3), (3072, 4, 1), (16384, 8, 1), (2048, 1, 1)):
            self.assertEqual(client(1, "t", memory=memory, slots=slots).mesh_slots, taken, (memory, slots))
        worker, lost, inside, leave = client(1, "t", memory=1536), Event(), Event(), Event()

        def model():
            with worker.mesh_room(lost.is_set, worker.mesh_slots):
                inside.set()
                leave.wait(10)

        with worker.room:                                            # a tile in progress
            thread = Thread(target=model)
            thread.start()
            self.assertFalse(inside.wait(0.2))
        self.assertTrue(inside.wait(10))
        self.assertFalse(worker.room.acquire(blocking=False))        # the next tile waits
        leave.set()
        thread.join(10)
        lost.set()                                                   # a lost lease gives everything back
        with worker.room, self.assertRaises(RuntimeError), worker.mesh_room(lost.is_set, worker.mesh_slots):
            pass
        self.assertTrue(all(worker.room.acquire(blocking=False) for _ in range(4)))

    def test_a_private_job_holds_its_memory_and_the_claims_say_what_is_left(self):
        from hashlib import sha256
        worker, asked, during = client(1, "t", memory=6144, slots=4), [], []
        worker.request = lambda operation, value: asked.append(value["capabilities"]["memory_mb"]) or {"job": None}
        worker.fetch, worker.upload = lambda url, limit: b"in", lambda url, raw: None

        def run(raw):
            worker.claim()                                       # another slot asks meanwhile
            free = 0
            while worker.room.acquire(blocking=False):
                free += 1
            if free:
                worker.room.release(free)
            during.append(free)
            return b"out"
        job = {"category": "analysis-stage-v1", "private": True, "input_url": "in", "result_url": "out",
               "input_hash": sha256(b"in").hexdigest(), "needs": {"memory_mb": 5376}}
        with patch("meshinsight.remote.run_stage_job", run):
            worker.run_blob(job, lambda: False)
        worker.claim()
        self.assertEqual(asked, [768, 6144])
        self.assertEqual(during, [1])                            # 448 MB left: room for one tile, not three
        # the planner declares no memory: it starts beside a job that holds every slot
        self.assertTrue(all(worker.room.acquire(blocking=False) for _ in range(4)))
        with patch("meshinsight.remote.run_plan_job", run):
            worker.run_blob({**job, "category": "plan-sites-v1", "needs": {}}, lambda: len(during) < 2)
        self.assertEqual(during, [1, 0])


if __name__ == "__main__":
    unittest.main()
