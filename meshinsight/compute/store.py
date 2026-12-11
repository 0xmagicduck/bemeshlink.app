"""Persistent queue. Only the coordinator opens this database."""
from __future__ import annotations

from contextlib import contextmanager
import hmac
import json
from pathlib import Path
import re
import secrets
import sqlite3
import time

from .. import database
from . import tasks

SCHEMA = """
CREATE TABLE IF NOT EXISTS queue_flags (name TEXT PRIMARY KEY, value INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS workers (
    id TEXT PRIMARY KEY, secret TEXT NOT NULL, alias TEXT NOT NULL UNIQUE,
    trust TEXT NOT NULL, resource TEXT NOT NULL, status TEXT NOT NULL,
    visible INTEGER NOT NULL, created REAL NOT NULL, seen REAL,
    hour INTEGER NOT NULL DEFAULT 0, claims INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, category TEXT NOT NULL, resource TEXT NOT NULL, public INTEGER NOT NULL,
    input_key TEXT NOT NULL, input_hash TEXT NOT NULL, expected TEXT NOT NULL, status TEXT NOT NULL,
    created REAL NOT NULL, queued REAL NOT NULL, started REAL, ended REAL,
    worker TEXT REFERENCES workers(id), lease TEXT, expires REAL, attempts INTEGER NOT NULL DEFAULT 0,
    round_attempts INTEGER NOT NULL DEFAULT 0, error TEXT, result_key TEXT, result_hash TEXT
);
CREATE INDEX IF NOT EXISTS compute_jobs_claim ON jobs(status, resource, public, queued);
CREATE INDEX IF NOT EXISTS compute_jobs_worker ON jobs(worker, status);
CREATE INDEX IF NOT EXISTS compute_jobs_ended ON jobs(status, ended);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY, at REAL NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS worker_activity (
    worker TEXT NOT NULL REFERENCES workers(id), bucket INTEGER NOT NULL, state TEXT NOT NULL,
    PRIMARY KEY (worker, bucket)
);
CREATE TABLE IF NOT EXISTS queue_activity (
    bucket INTEGER PRIMARY KEY, counts TEXT NOT NULL
);
"""

LEASE = 45
MAX_RUNTIME = 300
MAX_ATTEMPTS = 3
MAX_TOTAL_ATTEMPTS = 9
# Volunteer claims per hour: a national round is ~90 tiles every 30 min, results are recomputed anyway.
QUOTA = {"trusted": 1000, "volunteer": 600}
ENROLL_PER_HOUR = 60
STALE = 3600
# Simultaneous leases per resource across the fleet (one lease per worker at a time).
CAPACITY = {"cpu": 16, "gpu": 4}
BUCKET = 60
CREDENTIAL = re.compile(r"[a-f0-9]{32}\.[A-Za-z0-9_-]{43}")
JOB_ID = re.compile(r"[a-f0-9]{64}")


class QueueError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Store:
    def __init__(self, path=None, *, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock

    @contextmanager
    def connect(self, write=False):
        if self.path is None:
            conn = database.Postgres("bemesh_compute", immediate=True)
        else:
            conn = sqlite3.connect(self.path, timeout=5)
            conn.row_factory = sqlite3.Row
        try:
            if self.path is None:
                conn.execute("SET search_path TO bemesh_compute, pg_temp")
            with conn:
                if write:
                    conn.execute("BEGIN IMMEDIATE")
                yield conn
        finally:
            conn.close()

    def migrate(self):
        if self.path is None:
            # Bootstrap is an explicit coordinator operation.
            import psycopg
            from os import environ
            with psycopg.connect(environ["MESHINSIGHT_POSTGRES_DSN"], connect_timeout=10) as conn:
                conn.execute("CREATE SCHEMA IF NOT EXISTS bemesh_compute")
                conn.execute("SET LOCAL search_path TO bemesh_compute")
                conn.execute(database.ddl(SCHEMA))
        else:
            with self.connect() as conn:
                conn.executescript("PRAGMA journal_mode=WAL;" + SCHEMA)

    @staticmethod
    def audit(conn, now, action, target):
        conn.execute("INSERT INTO audit(at,action,target) VALUES (?,?,?)", (now, action, target))

    @staticmethod
    def flag(conn, name):
        row = conn.execute("SELECT value FROM queue_flags WHERE name=?", (name,)).fetchone()
        return bool(row and row["value"])

    def invite(self, trust, resource, visible=False):
        """Owner-side credential (tests and manual seeding). There is no HTTP route for it anymore."""
        if trust not in QUOTA or resource not in CAPACITY or type(visible) is not bool:
            raise QueueError(400, "Type de worker invalide")
        worker = secrets.token_hex(16)
        token = f"{worker}.{secrets.token_urlsafe(32)}"
        with self.connect(write=True) as conn:
            now = self.clock()
            conn.execute("INSERT INTO workers(id,secret,alias,trust,resource,status,visible,created)"
                         " VALUES (?,?,?,?,?,'active',?,?)",
                         (worker, tasks.digest(token.encode()), f"worker-{secrets.token_hex(8)}",
                          trust, resource, int(visible), now))
            self.audit(conn, now, "invite", worker)
        return {"worker": worker, "token": token}

    def enroll(self, resource="cpu"):
        """Self-service volunteer worker, the only way to join, while the owner keeps community mode open.

        Enrolled workers are public under their random alias and always ranked."""
        if resource not in CAPACITY:
            raise QueueError(400, "Type de worker invalide")
        worker = secrets.token_hex(16)
        token = f"{worker}.{secrets.token_urlsafe(32)}"
        with self.connect(write=True) as conn:
            now = self.clock()
            if not self.flag(conn, "community"):
                raise QueueError(403, "Pilote communautaire fermé")
            recent = conn.execute("SELECT COUNT(*) FROM audit WHERE action='enroll' AND at>?", (now - 3600,)).fetchone()[0]
            if recent >= ENROLL_PER_HOUR:
                raise QueueError(429, "Trop d’inscriptions, réessayez plus tard")
            conn.execute("INSERT INTO workers(id,secret,alias,trust,resource,status,visible,created)"
                         " VALUES (?,?,?,'volunteer',?,'active',1,?)",
                         (worker, tasks.digest(token.encode()), f"worker-{secrets.token_hex(8)}", resource, now))
            self.audit(conn, now, "enroll", worker)
        return {"worker": worker, "token": token}

    def authenticate(self, conn, token, *, allow_closed=False):
        if not isinstance(token, str) or not CREDENTIAL.fullmatch(token):
            raise QueueError(401, "Jeton invalide")
        row = conn.execute("SELECT * FROM workers WHERE id=?", (token.split(".")[0],)).fetchone()
        if (row is None or row["status"] == "revoked" or (row["status"] != "active" and not allow_closed)
                or not hmac.compare_digest(row["secret"], tasks.digest(token.encode()))):
            raise QueueError(401, "Jeton invalide")
        if not allow_closed and row["trust"] == "volunteer" and not self.flag(conn, "community"):
            raise QueueError(403, "Pilote communautaire fermé")
        return row

    def snapshot_queue(self, conn, now):
        bucket = int(now // BUCKET)
        counts = [dict(row) for row in conn.execute(
            "SELECT category,status,COUNT(*) AS count FROM jobs GROUP BY category,status ORDER BY category,status")]
        conn.execute("INSERT INTO queue_activity(bucket,counts) VALUES (?,?)"
                     " ON CONFLICT(bucket) DO UPDATE SET counts=excluded.counts",
                     (bucket, tasks.encode(counts).decode()))
        conn.execute("DELETE FROM queue_activity WHERE bucket<?", (bucket - 10,))

    @staticmethod
    def activity(conn, worker, now, state):
        bucket = int(now // BUCKET)
        conn.execute("UPDATE workers SET seen=? WHERE id=?", (now, worker))
        conn.execute("INSERT INTO worker_activity(worker,bucket,state) VALUES (?,?,?)"
                     " ON CONFLICT(worker,bucket) DO UPDATE SET state=excluded.state", (worker, bucket, state))
        conn.execute("DELETE FROM worker_activity WHERE worker=? AND bucket<?", (worker, bucket - 10))

    def expire(self, conn, now):
        changed = 0
        for row in conn.execute("SELECT id,round_attempts,attempts FROM jobs WHERE status='running' AND expires<=?", (now,)):
            self.release(conn, row, now, "Bail expiré")
            changed += 1
        if changed:
            self.snapshot_queue(conn, now)

    @staticmethod
    def release(conn, job, now, reason):
        retry = job["round_attempts"] < MAX_ATTEMPTS and job["attempts"] < MAX_TOTAL_ATTEMPTS
        conn.execute("UPDATE jobs SET status=?,ended=?,queued=?,expires=NULL,error=? WHERE id=?",
                     ("queued" if retry else "failed", None if retry else now, now, reason, job["id"]))

    def enqueue(self, unit, task, resource, public, put):
        if resource not in CAPACITY or type(public) is not bool or not JOB_ID.fullmatch(unit):
            raise ValueError("Unité de travail invalide")
        body = tasks.encode(task)
        expected = tasks.execute(task)
        input_hash = tasks.digest(body)
        job = tasks.job_id(unit, input_hash)
        key = f"compute/v1/inputs/{job}.json"
        with self.connect() as conn:
            if conn.execute("SELECT 1 FROM jobs WHERE id=?", (job,)).fetchone():
                return job
        put(key, body)
        with self.connect(write=True) as conn:
            now = self.clock()
            conn.execute("INSERT INTO jobs(id,category,resource,public,input_key,input_hash,expected,status,created,queued)"
                         " VALUES (?,?,?,?,?,?,?,'queued',?,?) ON CONFLICT(id) DO NOTHING",
                         (job, tasks.CATEGORY, resource, int(public), key, input_hash,
                          tasks.encode(expected).decode(), now, now))
            self.snapshot_queue(conn, now)
        return job

    def claim(self, token):
        with self.connect(write=True) as conn:
            worker = self.authenticate(conn, token)
            now = self.clock()
            self.expire(conn, now)
            busy = conn.execute("SELECT 1 FROM jobs WHERE worker=? AND status='running'", (worker["id"],)).fetchone()
            self.activity(conn, worker["id"], now, "occupied" if busy else "online")
            if busy or self.flag(conn, worker["resource"] + "_paused"):
                return None
            active = conn.execute("SELECT COUNT(*) AS n FROM jobs WHERE resource=? AND status='running'",
                                  (worker["resource"],)).fetchone()["n"]
            hour = int(now // 3600)
            claims = worker["claims"] if worker["hour"] == hour else 0
            if active >= CAPACITY[worker["resource"]] or claims >= QUOTA[worker["trust"]]:
                return None
            job = conn.execute("SELECT * FROM jobs WHERE status='queued' AND resource=? AND (public=1 OR ?=1)"
                               " ORDER BY queued,id LIMIT 1", (worker["resource"], int(worker["trust"] == "trusted"))).fetchone()
            if job is None:
                return None
            lease = secrets.token_urlsafe(32)
            conn.execute("UPDATE jobs SET status='running', worker=?, lease=?, expires=?, started=?,"
                         " attempts=attempts+1,round_attempts=round_attempts+1 WHERE id=?",
                         (worker["id"], lease, now + LEASE, now, job["id"]))
            conn.execute("UPDATE workers SET hour=?,claims=? WHERE id=?", (hour, claims + 1, worker["id"]))
            self.activity(conn, worker["id"], now, "occupied")
            self.snapshot_queue(conn, now)
            return {"id": job["id"], "lease": lease, "category": job["category"], "resource": job["resource"],
                    "input_hash": job["input_hash"], "input_key": job["input_key"], "lease_seconds": LEASE,
                    "expires": now + LEASE}

    @staticmethod
    def owned(conn, worker, job_id, lease, now, *, finished=False):
        row = conn.execute("SELECT * FROM jobs WHERE id=? AND worker=? AND lease=?",
                           (job_id, worker["id"], lease)).fetchone()
        if row is not None and row["status"] == "running" and row["expires"] > now:
            return row
        if row is not None and finished and row["status"] == "validated":
            return row
        raise QueueError(409, "Bail périmé ou tâche indisponible")

    def heartbeat(self, token, job_id, lease):
        with self.connect(write=True) as conn:
            worker = self.authenticate(conn, token)
            now = self.clock()
            job = self.owned(conn, worker, job_id, lease, now)
            deadline = min(now + LEASE, job["started"] + MAX_RUNTIME)
            conn.execute("UPDATE jobs SET expires=? WHERE id=?", (deadline, job_id))
            self.activity(conn, worker["id"], now, "occupied")

    def submit(self, token, job_id, lease, result, put):
        with self.connect() as conn:
            worker = self.authenticate(conn, token)
            job = self.owned(conn, worker, job_id, lease, self.clock(), finished=True)
        valid = tasks.validate(result, json.loads(job["expected"]))
        raw = tasks.encode(result) if valid else b""
        digest = tasks.digest(raw)
        if job["status"] == "validated":
            if valid and digest == job["result_hash"]:
                return
            raise QueueError(409, "Résultat déjà validé")
        key = f"compute/v1/results/{job_id}/{tasks.digest(lease.encode())}.json"
        if valid:
            put(key, raw)
        with self.connect(write=True) as conn:
            worker = self.authenticate(conn, token)
            now = self.clock()
            current = self.owned(conn, worker, job_id, lease, now, finished=True)
            if current["status"] == "validated":
                if valid and current["result_hash"] == digest:
                    return
                raise QueueError(409, "Résultat déjà validé")
            conn.execute("UPDATE jobs SET status=?,ended=?,expires=NULL,error=?,result_key=?,result_hash=? WHERE id=?",
                         ("validated" if valid else "quarantined", now,
                          None if valid else "Résultat différent du recalcul", key if valid else None,
                          digest if valid else None, job_id))
            self.activity(conn, worker["id"], now, "online")
            self.snapshot_queue(conn, now)
        if not valid:
            raise QueueError(422, "Résultat en quarantaine")

    def fail(self, token, job_id, lease):
        with self.connect(write=True) as conn:
            worker = self.authenticate(conn, token)
            now = self.clock()
            job = self.owned(conn, worker, job_id, lease, now)
            self.release(conn, job, now, "Échec de calcul signalé par le worker")
            self.activity(conn, worker["id"], now, "online")
            self.snapshot_queue(conn, now)

    def control(self, action, target, enabled):
        with self.connect(write=True) as conn:
            now = self.clock()
            if action in ("revoke", "suspend", "resume"):
                row = conn.execute("SELECT status FROM workers WHERE id=?", (target,)).fetchone()
                if row is None or row["status"] == "revoked":
                    raise QueueError(404, "Worker indisponible")
                state = {"revoke": "revoked", "suspend": "suspended", "resume": "active"}[action]
                conn.execute("UPDATE workers SET status=? WHERE id=?", (state, target))
                if action != "resume":
                    conn.execute("UPDATE jobs SET expires=? WHERE status='running' AND worker=?", (now, target))
                    self.expire(conn, now)
            elif action == "flag" and target in ("cpu_paused", "gpu_paused", "community") and type(enabled) is bool:
                conn.execute("INSERT INTO queue_flags(name,value) VALUES (?,?)"
                             " ON CONFLICT(name) DO UPDATE SET value=excluded.value", (target, int(enabled)))
                if target == "community" and not enabled:
                    conn.execute("UPDATE jobs SET expires=? WHERE status='running' AND worker IN"
                                 " (SELECT id FROM workers WHERE trust='volunteer')", (now,))
                    self.expire(conn, now)
                action = f"{target}:{'on' if enabled else 'off'}"
            elif action == "retry":
                changed = conn.execute("UPDATE jobs SET status='queued',queued=?,ended=NULL,round_attempts=0"
                                       " WHERE id=? AND status IN ('failed','quarantined') AND attempts<?",
                                       (now, target, MAX_TOTAL_ATTEMPTS)).rowcount
                if not changed:
                    raise QueueError(409, "Relance indisponible ou plafond de tentatives atteint")
                self.snapshot_queue(conn, now)
            else:
                raise QueueError(400, "Action inconnue")
            self.audit(conn, now, action, target)

    def states(self, ids):
        with self.connect(write=True) as conn:
            self.expire(conn, self.clock())
            found = {}
            for job in ids:
                row = conn.execute("SELECT status FROM jobs WHERE id=?", (job,)).fetchone()
                found[job] = row["status"] if row else "missing"
            return found

    def retire(self, keep, older=STALE):
        """Fail queued tiles of replaced snapshots, so workers never spend time on an old grid."""
        keep = set(keep)
        with self.connect(write=True) as conn:
            now = self.clock()
            stale = [row["id"] for row in conn.execute(
                "SELECT id FROM jobs WHERE status='queued' AND created<?", (now - older,)) if row["id"] not in keep]
            for job in stale:
                conn.execute("UPDATE jobs SET status='failed',ended=?,error='Instantané remplacé' WHERE id=?", (now, job))
            if stale:
                self.audit(conn, now, "retire", str(len(stale)))
                self.snapshot_queue(conn, now)
            return len(stale)

    def sweep(self):
        with self.connect(write=True) as conn:
            self.expire(conn, self.clock())

    def dashboard(self):
        with self.connect(write=True) as conn:
            now = self.clock()
            self.expire(conn, now)
            return {
                "workers": [dict(row) for row in conn.execute(
                    "SELECT id,alias,trust,resource,status,visible,created,seen FROM workers ORDER BY created DESC LIMIT 200")],
                "jobs": [dict(row) for row in conn.execute(
                    "SELECT id,category,resource,status,attempts,created,queued,started,ended,worker,error"
                    " FROM jobs ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END,"
                    " created DESC LIMIT 200")],
                "counts": [dict(row) for row in conn.execute(
                    "SELECT resource,status,COUNT(*) AS count FROM jobs GROUP BY resource,status")],
                "flags": {name: self.flag(conn, name) for name in ("cpu_paused", "gpu_paused", "community")},
                "audit": [dict(row) for row in conn.execute(
                    "SELECT at,action,target FROM audit ORDER BY id DESC LIMIT 100")],
                "now": now,
            }
