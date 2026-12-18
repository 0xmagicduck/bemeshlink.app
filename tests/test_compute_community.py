from datetime import datetime, timezone
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from meshinsight.compute.community import API, Community, backfill, enabled, migrate, period_range
from meshinsight.compute.store import BUCKET, QueueError
from meshinsight.wardrive import Wardrive, WardriveStore
from tests.test_compute import QueueFixture, call, http_servers



class CommunityTests(QueueFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.now = datetime(2026, 1, 7, tzinfo=timezone.utc).timestamp()
        ward_store = WardriveStore(Path(self.root) / "wardrive.db")
        self.addCleanup(ward_store.close)
        self.key = "individual-credential-long"
        self.other = "other-credential-long"
        self.wardrive = Wardrive(ward_store, {self.key: "solo", self.other: "other"},
                                 {"name": "Belgique", "code": "BEL", "lat": 50.85, "lon": 4.35, "radius_km": 200},
                                 public_keys=["public-demo"])
        migrate(self.store, ward_store)
        self.boards = Community(self.store, {"workers", "compute", "wardrive"}, self.wardrive, b"w" * 43,
                                self.service.worker_host)

    def test_worker_public_projection_is_delayed_and_does_not_expose_private_fields(self):
        token = self.store.invite("trusted", "cpu", visible=True)["token"]
        self.store.invite("trusted", "cpu", visible=False)
        self.enqueue("do not expose", public=False)
        self.store.claim(token)
        self.assertEqual(self.boards.workers()["workers"], [])
        self.now += BUCKET * 2
        public = self.boards.workers()
        self.assertEqual(set(public), {"workers", "tasks", "updated_at"})
        # All non-revoked workers are listed, hidden-at-invitation ones included.
        self.assertEqual(len(public["workers"]), 2)
        self.assertEqual({tuple(sorted(w)) for w in public["workers"]}, {("alias", "state")})
        mine = next(w for w in public["workers"] if w["alias"] == self.alias(token))
        self.assertEqual(mine["state"], "occupied")
        self.assertEqual(set(public["tasks"][0]), {"category", "status", "count"})
        self.assertNotIn(token.split(".")[0], json.dumps(public))
        self.now += BUCKET * 3
        self.assertEqual({w["state"] for w in self.boards.workers()["workers"]}, {"offline"})

    def alias(self, token):
        with self.store.connect() as conn:
            return conn.execute("SELECT alias FROM workers WHERE id=?", (token.split(".")[0],)).fetchone()["alias"]

    def test_compute_points_are_mandatory_and_count_retry_once(self):
        worker, put = self.cpu1, self.artifacts.put
        reserve = self.cpu2
        job_id, result = self.enqueue("validated")
        attempt = self.store.claim(reserve)
        self.store.fail(reserve, attempt["id"], attempt["lease"])
        job = self.store.claim(worker)
        self.store.submit(worker, job_id, job["lease"], result, put)
        self.store.submit(worker, job_id, job["lease"], result, put)
        self.enqueue("validated")
        refused, _ = self.enqueue("refused")
        claim = self.store.claim(worker)
        with self.assertRaises(QueueError):
            self.store.submit(worker, refused, claim["lease"], {}, put)
        # No sign-up: the worker is ranked under its random alias from its first validated unit.
        for period in ("week", "month"):
            self.assertEqual(self.boards.standings("compute", period)["scores"],
                             [{"nickname": self.alias(worker), "points": 1, "resource": "cpu"}])
        self.boards.set_profile("compute", worker, "Orbite locale", False)
        self.assertEqual(self.boards.standings("compute", "week")["scores"],
                         [{"nickname": "Orbite locale", "points": 1, "resource": "cpu"}])
        with self.assertRaises(QueueError) as refused_withdrawal:
            self.boards.set_profile("compute", worker, None, True)
        self.assertEqual(refused_withdrawal.exception.status, 409)
        with self.assertRaises(QueueError):
            self.boards.set_profile("compute", reserve, "Worker-imposteur", False)
        self.assertEqual(len(self.boards.standings("compute", "week")["scores"]), 1)
        self.store.control("revoke", worker.split(".")[0], None)
        self.assertEqual(self.boards.standings("compute", "week")["scores"], [])

    def test_postgres_point_sums_stay_json_integers(self):
        # PostgreSQL returns SUM(cost) as NUMERIC: the board must still serialise it.
        from contextlib import contextmanager
        from decimal import Decimal

        class Conn:
            def execute(self, *args):
                return [{"nickname": "worker-x", "resource": "cpu", "points": Decimal(15)}]

        @contextmanager
        def connect(*args, **kwargs):
            yield Conn()

        with patch.object(self.store, "connect", connect):
            scores = self.boards.standings("compute", "week")["scores"]
        self.assertEqual(json.loads(json.dumps(scores)), [{"nickname": "worker-x", "resource": "cpu", "points": 15}])

    def test_compute_board_follows_the_pilot(self):
        with patch.dict("os.environ", {"BEMESH_COMPUTE_ENABLED": "1", "BEMESH_COMPUTE_RANKING": "0"}, clear=False):
            self.assertIn("compute", enabled())
        with patch.dict("os.environ", {"BEMESH_COMPUTE_ENABLED": "0", "BEMESH_COMPUTE_RANKING": "1"}, clear=False):
            self.assertNotIn("compute", enabled())

    def sample(self, ts, lon, rid=None, kind="DISC"):
        return {"timestamp": ts, "lat": 50.85, "lon": lon, "type": kind, "repeater_id": rid}

    def test_wardriving_is_mandatory_weights_direct_attempts_and_caps_privacy(self):
        start, _ = period_range("week", self.now)
        for n in (1, 2):
            ts = start - n * 86400
            self.wardrive.custom("public-demo", {"data": [self.sample(ts, 4.32)]}, now=ts)
        ts = start - 86400
        self.wardrive.custom("public-demo", {"data": [self.sample(ts, 4.36)]}, now=ts)
        with self.assertRaises(QueueError):
            self.boards.set_profile("wardrive", "public-demo", "Partagé", False)
        self.now += 90
        now = self.now
        baseline = [self.sample(now, 4.32), self.sample(now + 1, 4.36, "ab")]
        self.assertEqual(self.wardrive.custom(self.key, {"data": baseline}, now=now)[1]["accepted"], 2)
        self.assertEqual(self.boards.wardrive_scores(start, now + 86400), [])
        observations = [self.sample(now + 2, 4.40), self.sample(now + 3, 4.40, "aa"),
                        self.sample(now + 2, 4.44, kind="TX"), self.sample(now + 3, 7.0)]
        self.wardrive.custom(self.key, {"data": observations}, now=now)
        self.wardrive.custom(self.key, {"data": observations}, now=now)
        self.wardrive.custom("public-demo", {"data": [self.sample(now, 4.48)]}, now=now)
        self.wardrive.store.add([self.sample(now, 4.55)], contributor="solo", via="import", now=now)
        # No sign-up: the individual key is ranked under a pseudonymous alias, never its key name.
        data = self.boards.standings("wardrive", "week")
        self.assertEqual(len(data["scores"]), 1)
        alias = data["scores"][0]["nickname"]
        self.assertRegex(alias, r"^wardriver-[0-9a-f]{8}$")
        self.assertEqual(data["scores"][0]["points"], 6)
        self.assertEqual(self.boards.standings("wardrive", "month")["scores"],
                         [{"nickname": alias, "points": 9}])
        self.boards.set_profile("wardrive", self.key, "Tournesol", False)
        self.assertEqual(self.boards.standings("wardrive", "week")["scores"],
                         [{"nickname": "Tournesol", "points": 6}])
        with self.assertRaises(QueueError) as refused:
            self.boards.set_profile("wardrive", self.key, None, True)
        self.assertEqual(refused.exception.status, 409)
        with self.assertRaises(QueueError):
            self.boards.set_profile("wardrive", self.key, "wardriver-12345678", False)
        self.assertTrue(self.wardrive.store.stats()["samples"])

    def test_past_discoveries_of_individual_keys_are_credited_once(self):
        now = self.now + 60
        # Ingested before the mandatory standings: no provenance recorded at the time.
        self.wardrive.score_identity = None
        self.wardrive.custom(self.key, {"data": [self.sample(now, lon) for lon in (4.32, 4.36, 4.40)]}, now=now)
        self.wardrive.custom("public-demo", {"data": [self.sample(now, lon) for lon in (4.50, 4.54, 4.58)]}, now=now)
        self.assertEqual(self.boards.wardrive_scores(now - 3600, now + 86400), [])
        self.assertEqual(backfill(self.wardrive, b"w" * 43), 3)
        self.assertEqual(backfill(self.wardrive, b"w" * 43), 0)
        scores = self.boards.wardrive_scores(now - 3600, now + 86400)
        self.assertEqual([score["points"] for score in scores], [9])
        self.assertRegex(scores[0]["nickname"], r"^wardriver-")

    def test_shared_key_discoveries_are_ranked_by_device_contact(self):
        now = self.now + 60
        alice = [dict(self.sample(now, lon), contact="a1b2c3d4") for lon in (4.32, 4.36, 4.40)]
        bob = [dict(self.sample(now, lon), contact="b0b0b0b0") for lon in (4.32, 4.36)]
        self.wardrive.custom("public-demo", {"data": alice + bob}, now=now)
        # An individual key's samples carry a contact too, but are credited to the key only.
        self.wardrive.custom(self.key, {"data": [dict(self.sample(now + 1, lon), contact="a1b2c3d4")
                                                  for lon in (4.44, 4.48, 4.52)]}, now=now)
        scores = self.boards.wardrive_scores(now - 3600, now + 86400)
        self.assertEqual(sorted(score["points"] for score in scores), [9, 9])
        self.assertTrue(all(score["nickname"].startswith("wardriver-") for score in scores))
        self.assertNotIn("A1B2C3D4", json.dumps(scores).upper())

    def test_native_attribution_requires_the_named_key_to_match_the_session(self):
        self.boards.set_profile("wardrive", self.key, "Sortie directe", False)
        self.boards.set_profile("wardrive", self.other, "Autre clé", False)
        now = self.now + 60
        _, auth, _ = self.wardrive.native(
            "auth", {"key": self.key, "reason": "connect", "public_key": "ab" * 32}, now=now)
        samples = [self.sample(now, lon) for lon in (4.32, 4.36, 4.40)]
        self.wardrive.native("wardrive", {"key": self.other, "session_id": auth["session_id"], "data": samples}, now=now)
        self.assertEqual(self.boards.wardrive_scores(now - 3600, now + 86400), [])
        self.wardrive.native("wardrive", {"key": self.key, "session_id": auth["session_id"],
                                        "data": [dict(row, timestamp=now + 5) for row in samples]}, now=now)
        self.assertEqual(self.boards.wardrive_scores(now - 3600, now + 86400),
                         [{"nickname": "Sortie directe", "points": 9}])

    def test_public_http_surfaces_and_withdrawal(self):
        worker = self.cpu1
        with http_servers(self.service, self.artifacts, self.boards) as port:
            for page in ("/workers", "/classement-calcul", "/classement-wardriving"):
                self.assertEqual(call(port, page)[0], 200)
            status, headers, raw = call(port, "/community-theme.css")
            self.assertEqual((status, headers["Content-Type"]), (200, "text/css; charset=utf-8"))
            self.assertIn(b"font/woff2;base64,", raw)
            self.assertIn("font-src 'self' data:;", headers["Content-Security-Policy"])
            status, headers, raw = call(port, API + "/workers")
            self.assertEqual((status, headers["Cache-Control"]), (200, "no-store"))
            self.assertEqual(set(json.loads(raw)), {"updated_at", "workers", "tasks"})
            self.assertEqual(call(port, API + "/compute/profile", body={"withdraw": False})[0], 401)
            self.assertEqual(call(port, API + "/compute/profile", token=worker,
                                  body={"withdraw": False, "nickname": "Luciole"})[0], 200)
            self.assertEqual(call(port, API + "/compute/profile", token=worker, body={"withdraw": True})[0], 409)
            self.assertEqual(call(port, API + "/wardrive/profile", token=self.key,
                                  body={"withdraw": False, "nickname": "Tournesol"})[0], 200)
            self.assertEqual(call(port, API + "/wardrive/profile", token=self.key, body={"withdraw": True})[0], 409)
            self.assertEqual(call(port, API + "/workers", host="127.0.0.1")[0], 404)
