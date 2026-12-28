"""The scan of a repeater from its photos to the published model (scans.py), without pictures: scanprep.py has its own tests.
Whatever stops on the way, nothing is published by mistake and nothing stays behind."""
import contextlib
import io
import json
import sys
import tempfile
import time
import unittest
import zipfile
from hashlib import sha256
from pathlib import Path
from unittest import mock

from tests import nokey  # noqa: F401
from meshinsight import scans as SC
from meshinsight.api import APIError
from meshinsight.compute import mesh
from meshinsight.compute.store import PHOTOS, QueueError, Store as Queue, private_kernel, private_result_key
from meshinsight.repeaters import Store
from meshinsight.s3 import S3Error
from tests.test_compute import Artifacts

KEY, OTHER = "ab" * 32, "cd" * 32
CAPS = {"slots": 4, "memory_mb": 4096, "kernels": {mesh.CATEGORY: mesh.KERNEL}}


class Bucket(Artifacts):
    down = False

    def _up(self):
        if self.down:
            raise S3Error(503, "down")

    def put(self, key, body, kind=""):
        self._up()
        super().put(key, body)

    def delete(self, key):
        self._up()
        return super().delete(key)

    def get_to(self, key, stream, limit):
        self._up()
        stream.write(self.objects[key][:limit])


class Site(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.now = 1_800_000_000.0
        clock = lambda: self.now
        self.queue, self.space, self.bucket = Queue(Path(temp.name) / "compute.db", clock=clock), Artifacts(), Bucket()
        self.queue.migrate()
        self.queue.control("flag", "community", True)
        self.workers = [self.queue.enroll("cpu")["token"] for _ in range(2)]
        self.scans = SC.Scans(Store(Path(temp.name) / "repeaters.db"), self.bucket, (self.queue, self.space), clock)
        self.answers, self.asked = {}, []
        self.maker = SC.Maker(self.scans, "network.onnx", self.child)
        self.log = io.StringIO()
        quiet = contextlib.redirect_stderr(self.log)
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def child(self, verb, folder, *args):
        """scanprep.py: a model is good when its bytes say so."""
        self.asked.append(verb)
        if verb in self.answers:
            answer = self.answers[verb]
            if callable(answer):
                answer = answer()
            if answer is None or answer:
                return answer
        if verb == "prepare":
            photos = b"".join(path.read_bytes() for path in sorted((folder / "photos").iterdir()))
            (folder / "cut").write_bytes(b"cut " + photos)
            (folder / "outlines").write_bytes(b"outlines of " + photos)
            (folder / "held").write_bytes(b"held")
        elif verb == "build":
            (folder / "result").write_bytes(b"good, made here")
        elif (raw := (folder / "result").read_bytes()).startswith(b"good") and (folder / "cut").read_bytes().startswith(b"cut photo"):
            (folder / "model").write_bytes(b"BMLOWN " + raw)
        else:
            return {"refused": "something else"}
        return {}

    def send(self, key=KEY, photos=SC.LEAST):
        for n in range(photos):
            self.scans.add(key, n, b"photo %d," % n)
        self.scans.send(key)

    def work(self, token, raw):
        """A volunteer's machine takes the job and answers ``raw``."""
        job = self.queue.claim(token, CAPS)
        self.assertIsNotNone(job)
        self.assertEqual(self.space.objects[job["input_key"]][:19], b"outlines of photo 0")       # never a picture
        self.space.put(private_result_key(job["id"], job["lease"]), raw)
        self.queue.submit(token, job["id"], job["lease"], {"sha256": sha256(raw).hexdigest(), "size": len(raw)}, self.space.put)
        return job["id"]

    def state(self, key=KEY):
        mine = self.scans.mine(key)
        return mine["state"], mine["note"] and mine["note"]["code"]

    def model(self, key=KEY):
        found = self.scans.model(key)
        return found and self.scans.file(found["id"])

    def clean(self, photos=0, models=0):
        """After the trash is emptied, the buckets hold what the tables name and nothing else."""
        self.now += SC.LANDING_S + 1
        self.scans.sweep()
        self.assertEqual(self.scans._read("SELECT name FROM trash"), [])
        named = {name for name, in self.scans._read("SELECT name FROM parts")} | {f"models/{model}.bml" for model in self.scans.models().values()}
        self.assertEqual(self.bucket.objects.keys(), named)
        self.assertEqual((len(named) - len(self.scans.models()), len(self.scans.models())), (photos, models))
        if not photos:
            self.assertEqual(self.space.objects, {})


class ScansTests(Site):
    def test_from_the_photos_to_the_map(self):
        self.send()
        self.assertEqual(self.state(), ("sent", None))
        self.maker.run()
        self.assertEqual(self.state(), ("building", None))
        self.maker.run()                                    # nobody took it yet
        self.assertEqual((self.state(), self.asked), (("building", None), ["prepare"]))
        job = self.work(self.workers[0], b"good")
        self.maker.run()
        self.assertEqual((self.state(), self.model()), (("live", None), b"BMLOWN good"))
        self.assertEqual(self.scans.mine(KEY)["photos"], [])
        self.assertEqual(self.queue.private_state(job)["status"], "validated")       # the volunteer has its points
        self.clean(models=1)
        self.assertEqual(self.queue.private_state(job)["status"], "validated")
        self.assertEqual(self.model(OTHER), None)

    def test_a_new_scan_keeps_the_model_until_it_has_its_own(self):
        self.test_from_the_photos_to_the_map()
        self.send()
        self.assertEqual(self.model(), b"BMLOWN good")
        self.answers["prepare"] = {"code": "few", "photos": 3}
        self.maker.run()
        self.assertEqual((self.state(), self.model()), (("redo", "few"), b"BMLOWN good"))
        del self.answers["prepare"]
        self.scans.add(KEY, 30, b"another")
        self.assertEqual(self.state(), ("redo", "few"))         # still said while the owner adds what was missing
        self.scans.send(KEY)
        self.maker.run()
        self.work(self.workers[1], b"good, better")
        self.maker.run()
        self.assertEqual((self.state(), self.model()), (("live", None), b"BMLOWN good, better"))
        self.clean(models=1)
        self.scans.drop_model(KEY)
        self.clean()

    def test_photos_come_again_change_and_go(self):
        self.scans.add(KEY, 0, b"blurred")
        self.scans.add(KEY, 0, b"sharp")
        self.scans.add(KEY, 1, b"other")
        self.scans.remove(KEY, 1)
        self.assertEqual(self.scans.mine(KEY)["photos"], [0])
        self.clean(photos=1)
        self.assertEqual([*self.bucket.objects.values()], [b"sharp"])
        for n in range(SC.MOST):
            self.scans.add(KEY, n, b"photo")
        for refused, status in ((lambda: self.scans.add(KEY, SC.MOST, b"one more"), 409), (lambda: self.scans.send(OTHER), 409)):
            with self.assertRaises(APIError) as caught:
                refused()
            self.assertEqual(caught.exception.status, status)
        self.scans.add(KEY, 0, b"the same number again")
        self.scans.send(KEY)
        for late in (lambda: self.scans.add(KEY, 0, b"late"), lambda: self.scans.remove(KEY, 0), lambda: self.scans.send(KEY)):
            with self.assertRaises(APIError) as caught:
                late()
            self.assertEqual(caught.exception.status, 409)
        with mock.patch.object(SC, "ALL_BYTES", 10), self.assertRaises(APIError) as caught:
            self.scans.add(OTHER, 0, b"photo")
        self.assertEqual(caught.exception.status, 503)

    def test_a_photo_the_bucket_did_not_take_is_not_counted(self):
        self.scans.add(KEY, 0, b"photo")
        self.bucket.down = True
        with self.assertRaises(S3Error):
            self.scans.add(KEY, 1, b"photo")
        with self.assertRaises(S3Error):
            self.scans.add(KEY, 0, b"again")
        self.assertEqual(self.scans.mine(KEY)["photos"], [0])
        self.now += SC.LANDING_S + 1
        self.scans.sweep()
        self.assertEqual(len(self.scans._read("SELECT name FROM trash")), 2)        # asked again until the bucket answers
        self.bucket.down = False
        self.clean(photos=1)

    def test_a_deploy_in_the_middle_costs_no_attempt(self):
        self.send()

        def stop():
            raise SystemExit(143)
        self.answers["prepare"] = stop
        for _ in range(SC.TRIES + 1):
            with self.assertRaises(SystemExit):
                self.maker.run()
            self.assertEqual(self.state(), ("sent", None))
        del self.answers["prepare"]
        self.maker.run()
        self.assertEqual(self.state(), ("building", None))

    def test_a_job_that_dies_every_time_ends(self):
        self.send()
        for _ in range(SC.TRIES):
            self.assertEqual(self.scans.take()[0], KEY)      # and never came back: killed, or the machine went down
            self.assertIsNone(self.scans.take())
            self.now += SC.REST_S
        self.assertEqual(self.state(), ("redo", "trouble"))
        self.assertEqual(len(self.scans.mine(KEY)["photos"]), SC.LEAST)
        self.scans.send(KEY)
        self.assertEqual(self.state(), ("sent", None))

    def test_after_a_failure_the_others_go_first(self):
        self.send()
        self.send(OTHER)
        self.answers["prepare"] = None
        self.maker.run()
        del self.answers["prepare"]
        self.maker.run()
        self.assertEqual((self.state(), self.state(OTHER)), (("sent", None), ("building", None)))
        self.maker.run()
        self.assertEqual(self.state(), ("sent", None))        # a pause first
        self.now += SC.REST_S
        self.maker.run()
        self.assertEqual(self.state(), ("building", None))

    def test_nobody_comes(self):
        self.send()
        self.maker.run()
        self.now += SC.WAIT_S
        self.maker.run()
        self.assertEqual((self.state(), self.model()), (("live", None), b"BMLOWN good, made here"))
        self.assertIsNone(self.queue.claim(self.workers[0], CAPS))
        self.clean(models=1)

    def test_without_any_queue(self):
        self.scans.queue = None
        self.send()
        self.maker.run()
        self.maker.run()
        self.assertEqual((self.state(), self.model()), (("live", None), b"BMLOWN good, made here"))
        self.clean(models=1)

    def test_a_worker_that_lies_publishes_nothing(self):
        self.send()
        self.maker.run()
        self.work(self.workers[0], b"a rude shape")
        self.maker.run()
        self.assertEqual((self.state(), self.model()), (("building", None), None))
        self.assertIsNone(self.queue.claim(self.workers[0], CAPS))       # another machine's turn
        self.work(self.workers[1], b"another one")
        shapes = iter([{"refused": "not the shape of these outlines"}, {"code": "poor"}])
        self.answers["accept"] = lambda: next(shapes)                    # nor does the one made here look like the photos
        self.maker.run()
        self.assertEqual((self.state(), self.model()), (("redo", "poor"), None))
        self.assertEqual(self.asked[-3:], ["accept", "build", "accept"])
        self.clean(photos=SC.LEAST)
        del self.answers["accept"]
        self.scans.send(KEY)
        self.maker.run()
        self.assertEqual(self.state(), ("building", None))

    def test_poor_photos_are_not_the_fault_of_the_worker(self):
        self.send()
        self.maker.run()
        job = self.work(self.workers[0], b"good")
        self.answers["accept"] = {"code": "poor"}
        settle = mesh.settle
        with mock.patch.object(mesh, "settle", lambda *args: self.scans.sweep() or settle(*args)):       # the site sweeps at any moment
            self.maker.run()
        self.assertEqual((self.state(), self.model()), (("redo", "poor"), None))
        self.assertEqual(self.asked, ["prepare", "accept"])              # nobody is asked twice for the same shape
        self.assertEqual(self.queue.private_state(job)["status"], "validated")
        self.clean(photos=SC.LEAST)

    def test_a_check_that_dies_says_nothing_of_the_photos(self):
        self.send()
        self.maker.run()
        self.now += SC.WAIT_S
        self.answers["accept"] = None                       # no memory left, or no time
        self.maker.run()
        self.assertEqual(self.state(), ("sent", None))
        del self.answers["accept"]
        self.now += SC.REST_S
        self.maker.run()
        self.work(self.workers[0], b"good")
        self.maker.run()
        self.assertEqual((self.state(), self.model()), (("live", None), b"BMLOWN good"))
        self.clean(models=1)

    def test_a_job_is_not_forgotten_while_there_is_no_queue(self):
        self.send()
        self.maker.run()
        self.scans.discard(KEY)
        queue, self.scans.queue = self.scans.queue, None
        self.now += SC.LANDING_S + 1
        self.scans.sweep()
        self.assertEqual([name[:4] for name, in self.scans._read("SELECT name FROM trash")], ["job:"])
        self.scans.queue = queue
        self.clean()
        self.assertIsNone(self.queue.claim(self.workers[0], CAPS))

    def test_taken_back_while_it_is_prepared_or_built(self):
        for back in (self.scans.discard, self.released):
            for moment in ("prepare", "accept", "build"):
                with self.subTest(moment=moment, back=back.__name__):
                    self.send()
                    self.answers = {moment: lambda: back(KEY) or {}}
                    self.maker.run()
                    if moment == "accept":
                        self.work(self.workers[0], b"good")
                    elif moment == "build":
                        self.now += SC.WAIT_S
                    self.maker.run()
                    self.assertEqual((self.state(), self.model()), (("open", None), None))
                    self.scans.sweep()
                    self.assertIsNone(self.queue.claim(self.workers[0], CAPS))
                    self.clean()
                    self.now += 86400

    def released(self, key):
        self.scans.forget([key], self.now)

    def test_another_scan_started_meanwhile_is_not_the_one_that_ends(self):
        self.send()

        def restart():
            self.now += 60
            self.scans.discard(KEY)
            self.send()
            return {"code": "few"}
        self.answers["prepare"] = restart
        self.maker.run()
        self.assertEqual(self.state(), ("sent", None))

    def test_what_nobody_comes_back_to_goes(self):
        self.scans.add(KEY, 0, b"photo")
        self.now += SC.KEEP_S - SC.LANDING_S - 2
        self.clean(photos=1)
        self.now += 1
        self.scans.add(OTHER, 0, b"photo")
        self.scans.sweep()
        self.assertEqual((self.scans.mine(KEY)["photos"], self.scans.mine(OTHER)["photos"]), ([], [0]))
        self.scans.discard(OTHER)
        self.now += SC.NOTE_S
        self.scans.sweep()
        self.assertEqual(self.scans.keys(), set())
        self.send()                     # and one the job never took
        self.now += SC.STUCK_S
        self.scans.sweep()
        self.assertEqual(self.state(), ("redo", "trouble"))
        self.clean()                    # its 48 hours ran from what its owner did last
        self.assertEqual(self.state(), ("redo", "trouble"))        # the photos are gone, not the reason

    def test_a_day_has_an_end(self):
        self.answers["prepare"] = {"code": "round"}
        self.send()
        for _ in range(SC.SENDS - 1):
            self.maker.run()
            self.scans.send(KEY)
        self.maker.run()
        with self.assertRaises(APIError) as caught:
            self.scans.send(KEY)
        self.assertEqual(caught.exception.status, 429)
        self.now += 86401
        self.scans.send(KEY)

    def test_the_place_in_the_queue(self):
        self.send()
        self.now += 1
        self.send(OTHER)
        self.assertEqual((self.scans.mine(KEY)["ahead"], self.scans.mine(OTHER)["ahead"]), (0, 1))


class AwayTests(Site):
    """The photos prepared on another machine of the site's owner, which works while the job waits for it."""
    CAPS = {"slots": 4, "memory_mb": 12288, "kernels": {PHOTOS: private_kernel(PHOTOS)}}

    def setUp(self):
        super().setUp()
        self.home = self.queue.enroll("gpu")["token"]
        self.queue.control("trust", self.home.split(".")[0], None)
        self.queue.claim(self.home, self.CAPS)                      # seen, and equipped
        self.taken = []
        self.step = self.home_works
        for patch in (mock.patch.dict(SC.AWAY, sleep=lambda _: self.step()), mock.patch.object(SC, "child", self.home_child),
                      mock.patch.dict(SC.environ, MESHINSIGHT_SCAN_NETWORK="network of the image")):
            patch.start()
            self.addCleanup(patch.stop)

    def home_child(self, verb, folder, *args, cancelled):
        self.assertEqual((verb, args[0], args[1] in range(1, 9)), ("prepare", "network of the image", True))
        answer = self.child(verb, folder)
        self.asked[-1] = "home"
        if answer is not None:
            (folder / "answer.json").write_text(json.dumps(answer))
        return answer

    def home_works(self, change=lambda out: out):
        for token in self.workers:                                  # a volunteer's machine, even one that claims to be equipped
            self.assertIsNone(self.queue.claim(token, {**self.CAPS, "kernels": {**CAPS["kernels"], **self.CAPS["kernels"]}}))
        job = self.queue.claim(self.home, self.CAPS)
        self.taken.append(job)
        try:
            out = change(SC.prepare_job(self.space.objects[job["input_key"]]))
        except RuntimeError:
            return self.queue.fail(self.home, job["id"], job["lease"])
        self.space.put(private_result_key(job["id"], job["lease"]), out)
        self.queue.submit(self.home, job["id"], job["lease"], {"sha256": sha256(out).hexdigest(), "size": len(out)}, self.space.put)

    def clean(self, photos=0, models=0):
        self.now += SC.AWAY_S
        super().clean(photos, models)

    def prepared(self, *asked):
        """The photos are on their way to a volunteer as outlines, and nothing else of them is left in the workers' bucket."""
        self.assertEqual((self.state(), self.asked), (("building", None), list(asked)))
        self.assertEqual([raw[:8] for raw in self.space.objects.values()], [b"outlines"])
        self.work(self.workers[0], b"good")
        self.maker.run()
        self.assertEqual((self.state(), self.model()), (("live", None), b"BMLOWN good"))
        self.clean(models=1)

    def test_the_machine_at_home_does_it(self):
        self.send()
        self.maker.run()
        self.prepared("home")

    def test_photos_that_do_not_fit_together(self):
        self.answers["prepare"] = {"code": "few", "placed": 3}
        self.send()
        self.maker.run()
        self.assertEqual((self.state(), self.asked), (("redo", "few"), ["home"]))
        self.assertEqual(self.space.objects, {})

    def test_this_server_does_it_when_home_cannot(self):
        def box(**files):
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED if files.pop("squeezed", 0) else zipfile.ZIP_STORED) as made:
                for name, data in files.items():
                    made.writestr(name.replace("_json", ".json"), data)
            return out.getvalue()
        good = dict(answer_json="{}", cut="c", outlines="o", held="h")
        for wrong in (b"not a zip", box(cut="c"), box(**{**good, "answer_json": "[1"}), box(**{**good, "answer_json": "3"}), box(answer_json="{}", cut="c"),
                      box(**good, squeezed=1), box(**{**good, "outlines": ""}), box(**{**good, "answer_json": '"code"'})):
            with self.subTest(wrong=wrong):
                self.step = lambda: self.home_works(lambda out: wrong)
                self.asked.clear()
                self.queue.claim(self.home, self.CAPS)              # still on
                self.send()
                self.maker.run()
                self.prepared("home", "prepare")
                self.now += 86400

    def test_a_machine_that_fails_or_goes_away(self):
        self.answers["prepare"] = lambda: None if len(self.asked) <= 1 else {}
        self.send()
        self.maker.run()
        self.answers.clear()
        self.assertEqual(self.asked, ["home", "prepare"])
        self.assertEqual(self.space.objects.keys() & {job["input_key"] for job in self.taken}, set())
        ticks = iter(range(0, 10_000, 30))
        self.queue.claim(self.home, self.CAPS)
        self.step = lambda: None                                    # seen a minute ago, off since
        self.asked.clear()
        self.send(OTHER)
        with mock.patch.dict(SC.AWAY, clock=lambda: next(ticks)):
            self.maker.run()
        self.assertEqual((self.state(OTHER), self.asked), (("building", None), ["prepare"]))

    def test_an_answer_left_without_a_word_is_deleted_too(self):
        """The machine stored its answer and the message about it was lost: another lease would hide where it is."""
        def works_and_says_nothing():
            job = self.queue.claim(self.home, self.CAPS)
            self.assertIsNotNone(job)
            self.space.put(private_result_key(job["id"], job["lease"]), SC.prepare_job(self.space.objects[job["input_key"]]))
            self.now += 46
            self.step = self.home_works                             # a second time, if they are offered again
        self.step = works_and_says_nothing
        self.send()
        self.maker.run()
        self.assertEqual((self.state(), self.asked), (("building", None), ["home", "prepare"]))
        self.assertEqual(len(self.space.objects), 2)
        self.now += SC.AWAY_S
        self.scans.sweep()
        self.prepared("home", "prepare")

    def test_taken_back_while_home_works(self):
        def still_waiting():
            self.asked.append("waiting")
            raise RuntimeError
        for back in (self.scans.discard, lambda key: self.scans.forget([key], self.now)):
            def works():
                self.taken.append(self.queue.claim(self.home, self.CAPS))
                back(KEY)
                self.step = still_waiting
            self.step = works
            self.asked.clear()
            self.queue.claim(self.home, self.CAPS)
            self.send()
            self.maker.run()
            self.assertEqual((self.space.objects, self.asked, self.state()), ({}, [], ("open", None)))      # and not done here for nobody
            with self.assertRaises(QueueError):
                self.queue.heartbeat(self.home, self.taken[-1]["id"], self.taken[-1]["lease"])              # it stops there as well
            self.clean()
            self.now += 86400

    def test_a_deploy_while_home_works(self):
        def stop():
            self.assertEqual(len(self.space.objects), 1)
            raise SystemExit(143)
        self.step = stop
        self.send()
        for _ in range(SC.TRIES + 1):
            with self.assertRaises(SystemExit):
                self.maker.run()
            self.assertEqual((self.state(), self.space.objects), (("sent", None), {}))
        self.step = self.home_works
        self.maker.run()
        self.prepared("home")

    def test_a_death_without_a_word_leaves_no_photo(self):
        def die():
            job = self.queue.claim(self.home, self.CAPS)
            self.space.put(private_result_key(job["id"], job["lease"]), b"sent, and nobody was told")
            raise KeyboardInterrupt
        self.step = die
        self.send()
        with mock.patch.object(self.space, "delete", side_effect=OSError), mock.patch.object(self.queue, "close_private", side_effect=OSError), \
                self.assertRaises(KeyboardInterrupt):
            self.maker.run()
        self.assertEqual(len(self.space.objects), 2)
        self.now += SC.AWAY_S
        self.scans.sweep()
        self.assertEqual(self.space.objects, {})


class ChildTests(unittest.TestCase):
    """The process that opens the pictures: it holds no password, and its death is an answer."""

    def run_child(self, code, limit=20, **more_options):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(SC.LIMITS, prepare=limit), contextlib.redirect_stderr(io.StringIO()):
            folder = Path(folder)
            (folder / "stand_in").write_text(f"import json, os, sys\nfrom pathlib import Path\n{code}")
            run = SC.subprocess.Popen
            with mock.patch.object(SC.subprocess, "Popen", lambda command, **more: run([sys.executable, str(folder / "stand_in"), *command[3:]], **more)), \
                    mock.patch.dict(SC.environ, {"BEMESH_SCAN_S3_SECRET": "x", "MESHINSIGHT_POSTGRES_DSN": "x", "AWS_SECRET_ACCESS_KEY": "x"}):
                return SC.child("prepare", folder, "network.onnx", **more_options)

    def test_its_answers(self):
        self.assertEqual(self.run_child("Path(sys.argv[2], 'answer.json').write_text(json.dumps([sys.argv[1], sys.argv[3]]))"), ["prepare", "network.onnx"])
        self.assertEqual(self.run_child("Path(sys.argv[2], 'answer.json').write_text(json.dumps([n for n in os.environ if 'SECRET' in n or 'DSN' in n]))"), [])
        self.assertIsNone(self.run_child("os.kill(os.getpid(), 9)"))
        self.assertIsNone(self.run_child("pass"))
        began = time.monotonic()
        self.assertIsNone(self.run_child("import time; time.sleep(30)", limit=0.5))
        self.assertIsNone(self.run_child("import time; time.sleep(30)", cancelled=lambda: True))

        def deploy():
            raise SystemExit(143)
        with self.assertRaises(SystemExit):
            self.run_child("import time; time.sleep(30)", cancelled=deploy)
        self.assertLess(time.monotonic() - began, 15)               # none of them was left to end by itself


if __name__ == "__main__":
    unittest.main()
