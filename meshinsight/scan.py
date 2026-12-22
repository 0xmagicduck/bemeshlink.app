"""Street scan pilot: phones photograph streets, the pictures go straight to a private Spaces
bucket, and a queue on the home server checks them, one scan at a time.

Off unless ``street_scan.enabled`` is true. Nothing here touches the radio path: MeshMapper
keeps sending its pings to meshmapper.net and its copy to ``/api/v1/wardrive`` exactly as before,
the scan page sends no ping, and scans live in their own SQLite file (``scan.db``), never in
``mesh.db`` or ``wardrive.db``.

Flow, with the states a phone sees (``STATES``):

1. ``POST /api/v1/scan/sessions`` after consent: a random scan id and a secret token (only its
   hash is stored), the server clock for synchronisation, and the limits. State ``received``.
2. ``POST …/presign`` per short batch of pictures: each picture is declared first (index, size,
   SHA-256 and MD5, position, GPS accuracy, time) and gets a PUT URL valid a few minutes, that
   signs its exact size, type, Content-MD5 and private ACL, under ``<prefix>/incoming/<scan id>/``. The bytes
   go from the phone to Spaces; the server never sees them.
3. ``POST …/finalize``: the server checks every declared object with HEAD (present, exact size,
   ETag equal to the declared MD5, so the content itself) and queues the scan only when all are
   there (``queued``). Missing or wrong objects are named
   back to the phone, which uploads them again; a partial upload is never queued. Finalizing
   twice, or from two tabs at once, queues one job.
4. The worker (``scanwork.py``) claims one job at a time (``processing``), downloads it,
   re-checks every checksum, and ends in ``done``, ``rescan`` (not enough usable pictures or
   angles) or ``failed``.

Positions of people stay private: they are kept in ``scan.db`` and in the private bucket only,
the originals are deleted after ``retention_days`` (7 by default) and an abandoned upload as soon
as its session expires. No endpoint serves or exports a picture.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import database
from .geo import haversine_km

RECEIVED, QUEUED, PROCESSING, DONE, RESCAN, FAILED = "received", "queued", "processing", "done", "rescan", "failed"
STATES = (RECEIVED, QUEUED, PROCESSING, DONE, RESCAN, FAILED)
FINAL = (DONE, RESCAN, FAILED)
HEX64 = re.compile(r"^[0-9a-f]{64}$")
HEX32 = re.compile(r"^[0-9a-f]{32}$")
SID = re.compile(r"^[A-Za-z0-9_-]{22}$")
DEFAULTS = {
    "enabled": False,
    "consent_version": "2026-12-pilot-1",
    "spaces": {"endpoint": "https://ams3.digitaloceanspaces.com", "region": "ams3", "bucket": None,
               "addressing": "virtual", "prefix": "street-scan"},
    "content_md5": True,            # sign Content-MD5 (Spaces answers BadDigest to another body) and check the ETag
    "checksum": False,              # also sign x-amz-checksum-sha256 (Spaces accepted a mismatching body, Dec. 2026)
    "presign_ttl_s": 300,
    "session_ttl_s": 2700,          # a scan must be finalized within 45 min of its start
    "max_capture_s": 1200,          # pictures dated more than 20 min after the start are refused
    "min_images": 4,
    "max_images": 90,
    "batch_max": 10,                # pictures per presign request
    "min_image_bytes": 15_000,
    "max_image_bytes": 4_000_000,   # a 2560 px picture is 1 to 2.5 MB at the page's first quality
    "max_session_bytes": 300_000_000,
    "capture_max_side": 2560,       # longest side the page keeps from the camera (it asks for 4K video)
    "sessions_per_client_day": 8,
    "max_open_sessions": 20,        # sessions uploading at once
    "max_queued": 12,               # scans waiting or processing: beyond, new scans wait
    "daily_bytes": 4_000_000_000,   # declared bytes a day, all phones together
    "rate_per_minute": 120,
    "max_finalizing": 4,            # finalizations checking objects at once (HEAD requests)
    "margin_km": 2.0,               # pictures this far beyond the region radius are refused
    "retention_days": 7.0,          # originals in the bucket
    "results_retention_days": 180.0,
    "positions_retention_days": None,   # positions per picture, browser version (None: kept with the scan's record)
    "max_attempts": 3,
    "lease_s": 900,
    "poll_s": 10.0,
    "temp_dir": None,               # default: <scan.db folder>/scan-tmp
    "temp_cap_bytes": 4_000_000_000,   # pictures plus the reconstruction's working files
    "min_free_bytes": 5_000_000_000,
    "max_gps_accuracy_m": 10.0,     # pictures less precise than this do not count; the page waits for such a fix
    "min_usable": 8,
    "min_path_m": 20.0,
    "min_heading_span_deg": 25.0,
    "lidar": True,
    "target": {"name": "BE-BRU-ARB01", "lat": 50.900385, "lon": 4.385071, "height_m": 15.0},
    "target_max_km": 5.0,           # LiDAR path to the target only for scans this close to it
    "match_radius_m": 25.0,
    "pings_clock_synced": False,    # time matching needs the MeshMapper phone's clock to be trusted too
    "match_window_s": 30.0,
    "reconstruct_cmd": None,        # optional external reconstruction, run under the GPU lock
    "reconstruct_timeout_s": 3600,
    # the command takes the GPU lock itself, only around its own GPU work (recon.py --gpu-lock):
    # a remote reconstruction then leaves the home card to the coverage maps while it runs elsewhere
    "reconstruct_locks_gpu": False,
}
SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS scans (
    id TEXT PRIMARY KEY, token_hash TEXT NOT NULL, client_hash TEXT NOT NULL, day TEXT NOT NULL,
    created REAL NOT NULL, expires REAL NOT NULL, state TEXT NOT NULL, consent TEXT NOT NULL,
    lang TEXT, device TEXT, clock_offset_s REAL, clock_rtt_s REAL,
    images INTEGER NOT NULL DEFAULT 0, bytes INTEGER NOT NULL DEFAULT 0, first_ts REAL, last_ts REAL,
    queued REAL, started REAL, finished REAL, attempts INTEGER NOT NULL DEFAULT 0,
    lease_until REAL, worker TEXT, error TEXT, qc_json TEXT, result_key TEXT, purged REAL, results_purged REAL,
    region TEXT
);
CREATE INDEX IF NOT EXISTS ix_scans_state ON scans(state, queued);
CREATE INDEX IF NOT EXISTS ix_scans_day ON scans(day, client_hash);
CREATE TABLE IF NOT EXISTS images (
    scan_id TEXT NOT NULL, idx INTEGER NOT NULL, key TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL, md5 TEXT,
    lat REAL NOT NULL, lon REAL NOT NULL, accuracy_m REAL NOT NULL, ts REAL NOT NULL,
    heading REAL, course REAL, speed REAL, verified INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (scan_id, idx)
);
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, ts REAL NOT NULL, scan_id TEXT, kind TEXT NOT NULL, detail TEXT);
-- what the private viewer may show: blurred copies and the 3D scene, never an original
CREATE TABLE IF NOT EXISTS artifacts (
    scan_id TEXT NOT NULL, key TEXT NOT NULL, kind TEXT NOT NULL, idx INTEGER, size INTEGER NOT NULL,
    created REAL NOT NULL, PRIMARY KEY (scan_id, key)
);
CREATE INDEX IF NOT EXISTS ix_artifacts_created ON artifacts(created);
CREATE INDEX IF NOT EXISTS ix_events_ts ON events(ts);
"""


def settings(cfg: dict) -> dict:
    """``street_scan`` of a configuration over the defaults (``spaces`` merged key by key)."""
    own = dict(cfg.get("street_scan") or {})
    out = {**DEFAULTS, **own}
    out["spaces"] = {**DEFAULTS["spaces"], **(own.get("spaces") or {})}
    out["target"] = {**DEFAULTS["target"], **(own.get("target") or {})}
    return out


def _day(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")


def _num(value, lo, hi):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    x = float(value)
    return x if math.isfinite(x) and lo <= x <= hi else None


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# --------------------------------------------------------------------------- store
class ScanStore:
    """``scan.db``: sessions, declared pictures, the job queue and a log. Shared by the API's
    threads (one connection, a lock) and opened separately by the worker process; claims run in
    ``BEGIN IMMEDIATE`` transactions, so two workers never take the same scan."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.schema = database.schema_for(path)
        self.lock = threading.RLock()
        if self.schema:
            self.conn = database.Postgres(self.schema, immediate=True)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30, isolation_level=None)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA busy_timeout=30000")
            self.conn.executescript(SCHEMA)
            with self.tx():
                # columns added after the first deployment
                have = {r["name"] for r in self.conn.execute("PRAGMA table_info(scans)")}
                if "region" not in have:
                    self.conn.execute("ALTER TABLE scans ADD COLUMN region TEXT")
        with self.tx():
            row = self.conn.execute("SELECT v FROM meta WHERE k='secret'").fetchone()
            if row is None:
                self.conn.execute("INSERT INTO meta(k, v) VALUES ('secret', ?)", (secrets.token_hex(32),))
                row = self.conn.execute("SELECT v FROM meta WHERE k='secret'").fetchone()
        self.secret = row["v"]

    def close(self):
        self.conn.close()

    def tx(self):
        store = self

        class _Tx:
            def __enter__(self):
                store.lock.acquire()
                try:
                    store.conn.execute("BEGIN IMMEDIATE")
                except BaseException:
                    store.lock.release()
                    raise
                return store.conn

            def __exit__(self, exc_type, *_):
                try:
                    store.conn.execute("ROLLBACK" if exc_type else "COMMIT")
                finally:
                    store.lock.release()
                return False
        return _Tx()

    def client_hash(self, client: str, day: str) -> str:
        """Quotas per visitor without keeping addresses: a keyed hash, different every day."""
        return hmac.new(self.secret.encode(), f"{day}|{client}".encode(), hashlib.sha256).hexdigest()[:24]

    def log(self, conn, sid, kind, detail=None, now=None):
        conn.execute("INSERT INTO events(ts, scan_id, kind, detail) VALUES (?,?,?,?)",
                     (time.time() if now is None else now, sid, kind,
                      None if detail is None else json.dumps(detail, separators=(",", ":"))[:2000]))

    def scan(self, sid: str) -> dict | None:
        with self.lock:
            row = self.conn.execute("SELECT * FROM scans WHERE id=?", (sid,)).fetchone()
        return dict(row) if row else None

    def images(self, sid: str) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute("SELECT * FROM images WHERE scan_id=? ORDER BY idx", (sid,))]

    def counts(self) -> dict:
        with self.lock:
            return dict(self.conn.execute("SELECT state, count(*) FROM scans GROUP BY state").fetchall())

    # ---------------------------------------------------------------- queue
    def claim(self, worker: str, now: float, lease_s: float, max_attempts: int) -> dict | None:
        """The oldest queued scan, now ``processing`` under this worker's lease. A lease that ran
        out (the worker died or the machine restarted) puts its scan back in the queue, or fails it
        after ``max_attempts``."""
        with self.tx() as c:
            for row in c.execute("SELECT id, attempts FROM scans WHERE state=? AND lease_until<?", (PROCESSING, now)).fetchall():
                if row["attempts"] >= max_attempts:
                    c.execute("UPDATE scans SET state=?, error='too-many-attempts', finished=?, lease_until=NULL, worker=NULL"
                              " WHERE id=?", (FAILED, now, row["id"]))
                    self.log(c, row["id"], "failed", {"error": "too-many-attempts"}, now)
                else:
                    c.execute("UPDATE scans SET state=?, lease_until=NULL, worker=NULL WHERE id=?", (QUEUED, row["id"]))
                    self.log(c, row["id"], "requeued", {"reason": "lease-expired"}, now)
            row = c.execute("SELECT id FROM scans WHERE state=? ORDER BY queued, id LIMIT 1", (QUEUED,)).fetchone()
            if row is None:
                return None
            c.execute("UPDATE scans SET state=?, attempts=attempts+1, lease_until=?, worker=?, started=coalesce(started, ?)"
                      " WHERE id=? AND state=?", (PROCESSING, now + lease_s, worker, now, row["id"], QUEUED))
            self.log(c, row["id"], "claimed", {"worker": worker}, now)
            return dict(c.execute("SELECT * FROM scans WHERE id=?", (row["id"],)).fetchone())

    def renew(self, sid: str, worker: str, now: float, lease_s: float) -> bool:
        with self.tx() as c:
            return c.execute("UPDATE scans SET lease_until=? WHERE id=? AND state=? AND worker=?",
                             (now + lease_s, sid, PROCESSING, worker)).rowcount == 1

    def release(self, sid: str, worker: str, reason: str, now: float) -> bool:
        """Back to the queue without spending an attempt (the worker lacked disk space)."""
        with self.tx() as c:
            ok = c.execute("UPDATE scans SET state=?, attempts=CASE WHEN attempts>0 THEN attempts-1 ELSE 0 END, "
                           "lease_until=NULL, worker=NULL"
                           " WHERE id=? AND state=? AND worker=?", (QUEUED, sid, PROCESSING, worker)).rowcount == 1
            if ok:
                self.log(c, sid, "released", {"reason": reason}, now)
            return ok

    def finish(self, sid: str, worker: str, state: str, qc: dict, result_key: str | None, now: float) -> bool:
        """Record the outcome, only if this worker still holds the scan (a lost lease loses the result)."""
        assert state in (DONE, RESCAN)
        with self.tx() as c:
            ok = c.execute("UPDATE scans SET state=?, qc_json=?, result_key=?, finished=?, lease_until=NULL, error=NULL"
                           " WHERE id=? AND state=? AND worker=?",
                           (state, json.dumps(qc, separators=(",", ":")), result_key, now, sid, PROCESSING, worker)).rowcount == 1
            if ok:
                self.log(c, sid, state, {"verdict": qc.get("verdict"), "reasons": qc.get("reasons")}, now)
            return ok

    def fail(self, sid: str, worker: str, error: str, retry: bool, now: float, max_attempts: int) -> str | None:
        with self.tx() as c:
            row = c.execute("SELECT attempts FROM scans WHERE id=? AND state=? AND worker=?", (sid, PROCESSING, worker)).fetchone()
            if row is None:
                return None
            state = QUEUED if retry and row["attempts"] < max_attempts else FAILED
            c.execute("UPDATE scans SET state=?, error=?, lease_until=NULL, worker=NULL, finished=? WHERE id=?",
                      (state, error[:300], now if state == FAILED else None, sid))
            self.log(c, sid, "retry" if state == QUEUED else "failed", {"error": error[:300]}, now)
            return state

    # ---------------------------------------------------------------- housekeeping
    def expire_abandoned(self, now: float) -> list[str]:
        """Sessions never finalized before they expired: failed, their uploads to delete."""
        with self.tx() as c:
            ids = [r["id"] for r in c.execute("SELECT id FROM scans WHERE state=? AND expires<?", (RECEIVED, now))]
            for sid in ids:
                c.execute("UPDATE scans SET state=?, error='abandoned', finished=? WHERE id=?", (FAILED, now, sid))
                self.log(c, sid, "failed", {"error": "abandoned"}, now)
            return ids

    def expire_stale_queue(self, now: float, retention_s: float) -> list[str]:
        """Queued longer than the originals are kept (the worker was down): failed."""
        with self.tx() as c:
            ids = [r["id"] for r in c.execute("SELECT id FROM scans WHERE state=? AND created<?", (QUEUED, now - retention_s))]
            for sid in ids:
                c.execute("UPDATE scans SET state=?, error='expired-in-queue', finished=? WHERE id=?", (FAILED, now, sid))
                self.log(c, sid, "failed", {"error": "expired-in-queue"}, now)
            return ids

    def to_purge(self, now: float, retention_s: float) -> list[str]:
        """Scans whose originals must go: retention over, or failed before processing."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT id FROM scans WHERE purged IS NULL AND state IN (?,?,?) AND"
                " (created<? OR (state=? AND error IN ('abandoned','cancelled','expired-in-queue')))",
                (DONE, RESCAN, FAILED, now - retention_s, FAILED)).fetchall()
        return [r["id"] for r in rows]

    def mark_purged(self, sid: str, now: float, results: bool = False):
        col = "results_purged" if results else "purged"
        with self.tx() as c:
            c.execute(f"UPDATE scans SET {col}=? WHERE id=?", (now, sid))
            self.log(c, sid, "results-purged" if results else "purged", None, now)

    def results_to_purge(self, now: float, retention_s: float) -> list[tuple[str, str]]:
        with self.lock:
            rows = self.conn.execute("SELECT id, result_key FROM scans WHERE result_key IS NOT NULL AND results_purged IS NULL"
                                     " AND finished<?", (now - retention_s,)).fetchall()
        return [(r["id"], r["result_key"]) for r in rows]

    def forget_positions(self, now: float, retention_s: float) -> int:
        """The walk itself (a row per picture, the browser) of the scans finished that long ago whose
        originals are gone: the rows also hold the bucket keys the purge still needs."""
        old = "purged IS NOT NULL AND COALESCE(finished, created)<?"
        with self.tx() as c:
            c.execute(f"UPDATE scans SET device=NULL, client_hash='' WHERE {old}", (now - retention_s,))
            return max(0, c.execute(f"DELETE FROM images WHERE scan_id IN (SELECT id FROM scans WHERE {old})", (now - retention_s,)).rowcount)

    # ---------------------------------------------------------------- viewer artifacts
    def set_artifacts(self, sid: str, rows: list[dict], now: float) -> list[str]:
        """Replace the scan's artifacts with ``rows`` (key, kind, idx, size); returns the keys
        that are no longer listed, for the caller to delete from the bucket."""
        with self.tx() as c:
            old = {r["key"] for r in c.execute("SELECT key FROM artifacts WHERE scan_id=?", (sid,))}
            c.execute("DELETE FROM artifacts WHERE scan_id=?", (sid,))
            c.executemany("INSERT INTO artifacts(scan_id, key, kind, idx, size, created) VALUES (?,?,?,?,?,?)",
                          [(sid, r["key"], r["kind"], r.get("idx"), r["size"], now) for r in rows])
            self.log(c, sid, "artifacts", {"count": len(rows)}, now)
        return sorted(old - {r["key"] for r in rows})

    def artifacts(self, sid: str) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute("SELECT key, kind, idx, size, created FROM artifacts WHERE scan_id=?"
                                                       " ORDER BY kind, idx", (sid,))]

    def artifacts_to_purge(self, now: float, retention_s: float) -> list[tuple[str, str]]:
        with self.lock:
            return [(r["scan_id"], r["key"]) for r in
                    self.conn.execute("SELECT scan_id, key FROM artifacts WHERE created<?", (now - retention_s,))]

    def drop_artifact(self, sid: str, key: str):
        with self.tx() as c:
            c.execute("DELETE FROM artifacts WHERE scan_id=? AND key=?", (sid, key))

    def requeue(self, sid: str, now: float) -> bool:
        """Process a finished scan again (a better pipeline), only while its originals are kept."""
        with self.tx() as c:
            ok = c.execute("UPDATE scans SET state=?, queued=?, attempts=0, lease_until=NULL, worker=NULL, error=NULL"
                           " WHERE id=? AND state IN (?,?,?) AND purged IS NULL",
                           (QUEUED, now, sid, DONE, RESCAN, FAILED)).rowcount == 1
            if ok:
                self.log(c, sid, "requeued", None, now)
            return ok

    def trim_events(self, now: float, keep_days: float = 90.0):
        with self.tx() as c:
            c.execute("DELETE FROM events WHERE ts<?", (now - keep_days * 86400,))


# --------------------------------------------------------------------------- HTTP-facing logic
class StreetScan:
    """What the HTTP server calls. Every method returns (HTTP status, JSON body, extra headers)."""

    def __init__(self, store: ScanStore, s3, cfg: dict, region: dict):
        self.store, self.s3, self.o = store, s3, settings(cfg)
        self.region = region
        self.prefix = self.o["spaces"]["prefix"].strip("/")
        self._hits: dict[str, tuple] = {}
        self._hits_lock = threading.Lock()
        self._finalizing = threading.BoundedSemaphore(int(self.o["max_finalizing"]))

    # ---------------------------------------------------------------- helpers
    def allow(self, client: str, now: float | None = None) -> int:
        now = time.time() if now is None else now
        rate = int(self.o["rate_per_minute"])
        with self._hits_lock:
            if len(self._hits) > 10000:
                self._hits.clear()
            start, n = self._hits.get(client, (now, 0))
            if now - start >= 60:
                start, n = now, 0
            if n >= rate:
                return max(1, math.ceil(60 - (now - start)))
            self._hits[client] = (start, n + 1)
            return 0

    def key(self, sid: str, idx: int) -> str:
        return f"{self.prefix}/incoming/{sid}/{idx:04d}.jpg"

    def csp(self) -> str:
        return ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; font-src data:; "
                "img-src 'self' data: blob:; "
                f"media-src 'self' blob: mediastream:; connect-src 'self' {self.s3.origin()}; base-uri 'none'; "
                "form-action 'none'; frame-ancestors 'none'")

    def viewer_csp(self) -> str:
        """The private viewer: blurred pictures and the 3D scene from the bucket (presigned GETs),
        the map tiles, and the splat sorter in a blob worker."""
        b = self.s3.origin()
        return ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; font-src data:; "
                f"img-src 'self' data: blob: https://tile.openstreetmap.org {b}; connect-src 'self' {b}; "
                "worker-src blob:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")

    # ---------------------------------------------------------------- private viewer (admin)
    admin_token: str | None = None
    VIEW_TTL_S = 900

    def admin_ok(self, token) -> bool:
        return bool(self.admin_token) and isinstance(token, str) and hmac.compare_digest(
            token.encode(), self.admin_token.encode())

    def admin_scans(self) -> tuple:
        """Every processed walk: where, when, how good, and what the viewer can show."""
        out = []
        with self.store.lock:
            scans = [dict(r) for r in self.store.conn.execute(
                "SELECT id, region, created, state, images, qc_json, purged FROM scans WHERE state IN (?,?) ORDER BY created DESC",
                (DONE, RESCAN))]
        for s in scans:
            qc = json.loads(s.pop("qc_json") or "{}")
            arts = self.store.artifacts(s["id"])
            pts = [(im["lat"], im["lon"]) for im in self.store.images(s["id"])]
            rec = qc.get("reconstruction") or {}
            kept = s.pop("purged") is None
            out.append({**s, "originals_kept": kept,
                        "verdict": qc.get("verdict"), "reasons": qc.get("reasons"), "usable": qc.get("usable"),
                        "path_m": qc.get("path_m"), "gps_accuracy_median_m": qc.get("gps_accuracy_median_m"),
                        "reconstruction": {k: rec.get(k) for k in ("status", "reliable", "limited_by", "metrics") if k in rec},
                        "photos": sum(a["kind"] == "photo" for a in arts), "splat": any(a["kind"] == "splat" for a in arts),
                        "path": [[round(a, 6), round(b, 6)] for a, b in pts]})
        return 200, {"scans": out}, {}

    def admin_scan(self, sid: str) -> tuple:
        """Short-lived links to the blurred pictures and the 3D scene of one walk (never an original)."""
        s = self.store.scan(sid) if isinstance(sid, str) and SID.match(sid) else None
        if s is None:
            return 404, {"error": "unknown scan"}, {}
        view = f"{self.prefix}/view/{sid}/"
        images = {im["idx"]: im for im in self.store.images(sid)}
        photos, files = [], {}
        for a in self.store.artifacts(sid):
            if not a["key"].startswith(view):
                continue
            url = self.s3.presign("GET", a["key"], self.VIEW_TTL_S)
            if a["kind"] == "photo":
                im = images.get(a["idx"]) or {}
                photos.append({"idx": a["idx"], "url": url, "lat": im.get("lat"), "lon": im.get("lon"),
                               "heading": im.get("heading"), "course": im.get("course"), "ts": im.get("ts")})
            else:
                files[a["kind"]] = url
        qc = json.loads(s["qc_json"] or "{}")
        return 200, {"scan_id": sid, "region": s.get("region"), "created": s["created"], "state": s["state"],
                     "expires_s": self.VIEW_TTL_S, "photos": photos, "splat": files.get("splat"),
                     "cameras": files.get("cameras"), "reconstruction": qc.get("reconstruction"),
                     "lidar_summary": (qc.get("lidar") or {}).get("summary")}, {}

    def admin_requeue(self, sid: str, now: float | None = None) -> tuple:
        now = time.time() if now is None else now
        if not (isinstance(sid, str) and SID.match(sid)) or not self.store.requeue(sid, now):
            return 409, {"error": "not requeueable (unknown, not finished, or originals already deleted)"}, {}
        return 202, {"scan_id": sid, "state": QUEUED}, {}

    def public_config(self) -> dict:
        o = self.o
        return {"enabled": True, "consent_version": o["consent_version"], "min_images": o["min_images"],
                "max_images": o["max_images"], "batch_max": o["batch_max"], "max_image_bytes": o["max_image_bytes"],
                "min_image_bytes": o["min_image_bytes"], "max_capture_s": o["max_capture_s"],
                "capture_max_side": o["capture_max_side"],
                "max_gps_accuracy_m": o["max_gps_accuracy_m"], "retention_days": o["retention_days"], "states": list(STATES)}

    def _auth(self, sid, token, now):
        if not isinstance(sid, str) or not SID.match(sid) or not isinstance(token, str) or len(token) > 200:
            return None, (404, {"error": "unknown scan"}, {})
        s = self.store.scan(sid)
        if s is None or not hmac.compare_digest(s["token_hash"], token_hash(token)):
            return None, (404, {"error": "unknown scan"}, {})
        return s, None

    def _public_state(self, s: dict) -> dict:
        out = {"scan_id": s["id"], "state": s["state"], "images": s["images"], "attempts": s["attempts"]}
        if s["state"] == FAILED:
            out["reason"] = s["error"]
        if s["state"] in (DONE, RESCAN) and s["qc_json"]:
            qc = json.loads(s["qc_json"])
            out["verdict"] = {"verdict": qc.get("verdict"), "reasons": qc.get("reasons"), "usable": qc.get("usable"),
                              "reconstruction": (qc.get("reconstruction") or {}).get("status")}
        if s["state"] == QUEUED:
            with self.store.lock:
                out["ahead"] = self.store.conn.execute("SELECT count(*) FROM scans WHERE state IN (?,?) AND queued<?",
                                                       (QUEUED, PROCESSING, s["queued"])).fetchone()[0]
        return out

    # ---------------------------------------------------------------- endpoints
    def start(self, body, client: str, now: float | None = None):
        now = time.time() if now is None else now
        o = self.o
        if not isinstance(body, dict) or body.get("consent") != o["consent_version"] or body.get("accepted") is not True:
            return 400, {"error": "consent required", "consent_version": o["consent_version"]}, {}
        day = _day(now)
        ch = self.store.client_hash(client, day)
        with self.store.tx() as c:
            busy = c.execute("SELECT count(*) FROM scans WHERE state IN (?,?)", (QUEUED, PROCESSING)).fetchone()[0]
            if busy >= o["max_queued"]:
                return 503, {"error": "queue_full"}, {"Retry-After": "600"}
            open_now = c.execute("SELECT count(*) FROM scans WHERE state=? AND expires>?", (RECEIVED, now)).fetchone()[0]
            if open_now >= o["max_open_sessions"]:
                return 503, {"error": "too_many_open_scans"}, {"Retry-After": "120"}
            mine = c.execute("SELECT count(*) FROM scans WHERE day=? AND client_hash=?", (day, ch)).fetchone()[0]
            if mine >= o["sessions_per_client_day"]:
                return 429, {"error": "daily_quota"}, {"Retry-After": "3600"}
            used = c.execute("SELECT coalesce(sum(bytes), 0) FROM scans WHERE day=?", (day,)).fetchone()[0]
            if used >= o["daily_bytes"]:
                return 503, {"error": "daily_volume"}, {"Retry-After": "3600"}
            sid, token = secrets.token_urlsafe(16), secrets.token_urlsafe(32)
            lang = body.get("lang") if body.get("lang") in ("fr", "en") else None
            device = body.get("device")[:80] if isinstance(body.get("device"), str) else None
            region = self.region.get("code")
            c.execute("INSERT INTO scans(id, token_hash, client_hash, day, created, expires, state, consent, lang, device, region)"
                      " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (sid, token_hash(token), ch, day, now, now + o["session_ttl_s"], RECEIVED, o["consent_version"], lang, device,
                       region))
            self.store.log(c, sid, "received", {"device": device, "region": region}, now)
        return 201, {"scan_id": sid, "token": token, "state": RECEIVED, "server_time_ms": round(now * 1000),
                     "expires_at": round(now + o["session_ttl_s"]), "limits": self.public_config()}, {}

    def clock(self, sid, token, body, now: float | None = None):
        """The phone measured the server clock (offset and round trip, from the start answer)."""
        now = time.time() if now is None else now
        s, err = self._auth(sid, token, now)
        if err:
            return err
        off = _num((body or {}).get("offset_s"), -86400, 86400)
        rtt = _num((body or {}).get("rtt_s"), 0, 120)
        if off is None or rtt is None:
            return 400, {"error": "offset_s and rtt_s required"}, {}
        with self.store.tx() as c:
            c.execute("UPDATE scans SET clock_offset_s=?, clock_rtt_s=? WHERE id=? AND state=?", (off, rtt, sid, RECEIVED))
        return 200, {"ok": True, "synced": rtt <= 2.0}, {}

    def _check_image(self, item, s, now):
        o = self.o
        if not isinstance(item, dict):
            return None, "not an object"
        idx = item.get("idx")
        if isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx < o["max_images"]:
            return None, "bad idx"
        size = item.get("size")
        if isinstance(size, bool) or not isinstance(size, int) or size < o["min_image_bytes"]:
            return None, "bad size"
        if size > o["max_image_bytes"]:
            return None, "too large"
        sha = item.get("sha256")
        if not isinstance(sha, str) or not HEX64.match(sha):
            return None, "bad sha256"
        md5 = item.get("md5")
        if o["content_md5"] and (not isinstance(md5, str) or not HEX32.match(md5)):
            return None, "bad md5"
        if item.get("type", "image/jpeg") != "image/jpeg":
            return None, "only image/jpeg"
        lat, lon = _num(item.get("lat"), -90, 90), _num(item.get("lon"), -180, 180)
        if lat is None or lon is None:
            return None, "bad position"
        r = self.region
        if haversine_km(r["lat"], r["lon"], lat, lon) > float(r["radius_km"]) + float(o["margin_km"]):
            return None, "outside region"
        acc = _num(item.get("accuracy_m"), 0.01, 5000)
        if acc is None:
            return None, "bad accuracy"
        ts_ms = _num(item.get("ts_ms"), 0, 1e14)
        if ts_ms is None:
            return None, "bad time"
        ts = ts_ms / 1000 + (s["clock_offset_s"] or 0.0)
        if not s["created"] - 120 <= ts <= now + 120 or ts - s["created"] > o["max_capture_s"] + 120:
            return None, "time outside the scan"
        opt = lambda k, lo, hi: _num(item.get(k), lo, hi)
        md5 = md5 if isinstance(md5, str) and HEX32.match(md5) else None
        return {"idx": idx, "size": size, "sha256": sha, "md5": md5, "lat": lat, "lon": lon, "accuracy_m": acc, "ts": ts,
                "heading": opt("heading", 0, 360), "course": opt("course", 0, 360), "speed": opt("speed", 0, 80)}, None

    def presign(self, sid, token, body, now: float | None = None):
        now = time.time() if now is None else now
        o = self.o
        s, err = self._auth(sid, token, now)
        if err:
            return err
        if s["state"] != RECEIVED:
            return 409, {"error": "scan already finalized", "state": s["state"]}, {}
        if s["expires"] < now:
            return 410, {"error": "scan expired"}, {}
        items = (body or {}).get("images") if isinstance(body, dict) else None
        if not isinstance(items, list) or not 0 < len(items) <= o["batch_max"]:
            return 400, {"error": f"images: 1 to {o['batch_max']} items"}, {}
        rows = []
        for item in items:
            row, why = self._check_image(item, s, now)
            if why:
                return (413 if why == "too large" else 400), {"error": why, "idx": item.get("idx") if isinstance(item, dict) else None}, {}
            rows.append(row)
        if len({r["idx"] for r in rows}) != len(rows):
            return 400, {"error": "duplicate idx"}, {}
        day = _day(now)
        with self.store.tx() as c:
            known = {r["idx"]: dict(r) for r in c.execute("SELECT idx, size, sha256, md5 FROM images WHERE scan_id=?", (sid,))}
            new = []
            for r in rows:
                k = known.get(r["idx"])
                if k is None:
                    new.append(r)
                elif (k["size"], k["sha256"], k["md5"]) != (r["size"], r["sha256"], r["md5"]):
                    return 409, {"error": "idx already declared with other content", "idx": r["idx"]}, {}
            count = len(known) + len(new)
            added = sum(r["size"] for r in new)
            if count > o["max_images"]:
                return 413, {"error": "too many images"}, {}
            if s["bytes"] + added > o["max_session_bytes"]:
                return 413, {"error": "scan too large"}, {}
            used = c.execute("SELECT coalesce(sum(bytes), 0) FROM scans WHERE day=?", (day,)).fetchone()[0]
            if used + added > o["daily_bytes"]:
                return 503, {"error": "daily_volume"}, {"Retry-After": "3600"}
            for r in new:
                c.execute("INSERT INTO images(scan_id, idx, key, size, sha256, md5, lat, lon, accuracy_m, ts, heading, course, speed)"
                          " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (sid, r["idx"], self.key(sid, r["idx"]), r["size"], r["sha256"], r["md5"], r["lat"], r["lon"], r["accuracy_m"],
                           r["ts"], r["heading"], r["course"], r["speed"]))
            c.execute("UPDATE scans SET images=?, bytes=bytes+?, first_ts=(SELECT min(ts) FROM images WHERE scan_id=?),"
                      " last_ts=(SELECT max(ts) FROM images WHERE scan_id=?) WHERE id=?", (count, added, sid, sid, sid))
        ttl = int(o["presign_ttl_s"])
        uploads = []
        for r in rows:
            headers = {"Content-Type": "image/jpeg", "x-amz-acl": "private"}
            if r["md5"]:
                headers["Content-MD5"] = base64.b64encode(bytes.fromhex(r["md5"])).decode("ascii")
            if o["checksum"]:
                from .s3 import b64_sha256
                headers["x-amz-checksum-sha256"] = b64_sha256(r["sha256"])
            url = self.s3.presign("PUT", self.key(sid, r["idx"]), ttl, {**headers, "Content-Length": r["size"]}, now=now)
            uploads.append({"idx": r["idx"], "method": "PUT", "url": url, "headers": headers})
        return 200, {"uploads": uploads, "expires_in": ttl}, {}

    def finalize(self, sid, token, body, now: float | None = None):
        """Queue the scan once every declared picture is in the bucket with its exact size."""
        now = time.time() if now is None else now
        o = self.o
        s, err = self._auth(sid, token, now)
        if err:
            return err
        if s["state"] != RECEIVED:
            return 200, {**self._public_state(s), "duplicate": True}, {}
        if s["expires"] < now:
            self.store.expire_abandoned(now)
            return 410, {"error": "scan expired"}, {}
        count = (body or {}).get("count") if isinstance(body, dict) else None
        if isinstance(count, bool) or not isinstance(count, int):
            return 400, {"error": "count required"}, {}
        images = self.store.images(sid)
        if count != len(images):
            return 409, {"error": "count_mismatch", "declared": len(images), "state": RECEIVED}, {}
        if len(images) < o["min_images"]:
            return 422, {"error": "too_few_images", "min_images": o["min_images"], "state": RECEIVED}, {}
        if not self._finalizing.acquire(blocking=False):
            return 503, {"error": "busy"}, {"Retry-After": "5"}
        try:
            missing, invalid, good = [], [], []
            for im in images:
                if im["verified"]:
                    continue
                try:
                    h = self.s3.head(im["key"])
                except Exception:       # Spaces unreachable: the phone tries again
                    return 503, {"error": "storage unavailable"}, {"Retry-After": "15"}
                if h is None:
                    missing.append(im["idx"])
                elif (h["size"] != im["size"] or h["size"] > o["max_image_bytes"]
                      or (im["md5"] and (h.get("etag") or "").strip('"') != im["md5"])):
                    invalid.append(im["idx"])
                    try:
                        self.s3.delete(im["key"])       # the phone uploads it again
                    except Exception:
                        pass
                else:
                    good.append(im["idx"])
        finally:
            self._finalizing.release()
        with self.store.tx() as c:
            c.executemany("UPDATE images SET verified=1 WHERE scan_id=? AND idx=?", [(sid, i) for i in good])
            if missing or invalid:
                self.store.log(c, sid, "incomplete", {"missing": len(missing), "invalid": len(invalid)}, now)
                return 409, {"error": "incomplete", "missing": missing, "invalid": invalid, "state": RECEIVED}, {}
            queued = c.execute("UPDATE scans SET state=?, queued=? WHERE id=? AND state=?", (QUEUED, now, sid, RECEIVED)).rowcount
            if queued:
                self.store.log(c, sid, "queued", {"images": len(images)}, now)
        s = self.store.scan(sid)
        return (202 if queued else 200), {**self._public_state(s), **({} if queued else {"duplicate": True})}, {}

    def status(self, sid, token, now: float | None = None):
        s, err = self._auth(sid, token, time.time() if now is None else now)
        return err or (200, self._public_state(s), {})

    def cancel(self, sid, token, now: float | None = None):
        now = time.time() if now is None else now
        s, err = self._auth(sid, token, now)
        if err:
            return err
        with self.store.tx() as c:
            n = c.execute("UPDATE scans SET state=?, error='cancelled', finished=? WHERE id=? AND state IN (?,?)",
                          (FAILED, now, sid, RECEIVED, QUEUED)).rowcount
            if n:
                self.store.log(c, sid, "failed", {"error": "cancelled"}, now)
        if not n:
            return 409, {"error": "cannot cancel", "state": s["state"]}, {}
        return 200, {"scan_id": sid, "state": FAILED, "reason": "cancelled"}, {}


def spaces_client(cfg: dict):
    """The S3 client of the scan bucket: endpoint and bucket from the configuration, the key pair
    from MESHINSIGHT_SCAN_KEY_ID / MESHINSIGHT_SCAN_SECRET (never in a file the page can see)."""
    from .s3 import S3
    sp = settings(cfg)["spaces"]
    key, secret = os.environ.get("MESHINSIGHT_SCAN_KEY_ID"), os.environ.get("MESHINSIGHT_SCAN_SECRET")
    if not sp.get("bucket"):
        raise ValueError("street_scan.spaces.bucket is not set")
    if not key or not secret:
        raise ValueError("MESHINSIGHT_SCAN_KEY_ID and MESHINSIGHT_SCAN_SECRET are not set")
    return S3(sp["endpoint"], sp["bucket"], key, secret, sp["region"], sp.get("addressing", "virtual"))


def from_config(path: str | Path, cfg: dict, admin: bool = False) -> StreetScan:
    """``admin``: also serve the private viewer, behind MESHINSIGHT_SCAN_ADMIN_TOKEN (32+ characters)."""
    o = settings(cfg)
    if not o["enabled"]:
        raise ValueError("street_scan.enabled is false")
    scan = StreetScan(ScanStore(path), spaces_client(cfg), cfg, cfg["region"])
    if admin:
        token = os.environ.get("MESHINSIGHT_SCAN_ADMIN_TOKEN") or ""
        if len(token) >= 32:
            scan.admin_token = token
        else:   # the viewer stays closed; scanning itself is unaffected
            print("Street scan viewer disabled: MESHINSIGHT_SCAN_ADMIN_TOKEN must hold at least 32 characters", file=sys.stderr)
    return scan
