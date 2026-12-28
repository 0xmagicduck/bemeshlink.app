"""The 3D scan of a repeater (repeaters.scans): its owner photographs it all around, and its own model takes the place of
the common one on the map.

The photos come one by one through this server, which removes their metadata and keeps them in a private bucket. The job
``scans`` (cli.py) does the rest without anybody: scanprep.py places the photos and cuts the repeater out, here or on a
faster machine that the owner of the site equipped for it (``prepare_job``), never on a volunteer's. compute/mesh.py hands its outlines to a community worker, and the shape that comes back is checked and painted here, then compared with
photos kept aside before it is published. Its owner, and only they, see how far it is and what to photograph again.

An object is written in ``trash`` before it exists, and leaves it in the transaction that makes it part of something:
whatever stops in between, nothing stays in the bucket that nobody would delete.
"""
from __future__ import annotations

import json
import secrets
import subprocess
import sys
import time
from contextlib import closing, contextmanager, suppress
from functools import lru_cache
from io import BytesIO
from os import environ
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from zipfile import ZIP_STORED, ZipFile

from . import database
from .api import APIError
from .compute import mesh, offload
from .compute.store import PHOTOS, PHOTOS_MB, QueueError, private_kernel
from .images import STORAGE
from .parallel import cores
from .s3 import S3

LEAST, MOST = 24, 90                # photos of one scan; the page says the same (repeater.js)
PHOTO_BYTES = 4 << 20               # and sends pictures of 1920 pixels, about 1 MB
PIXELS = 12_000_000                 # a small file can announce a gigantic picture, decoded in full later
ALL_BYTES = 6 << 30                 # photos and models of the whole site
SENDS = 6                           # times one repeater may be sent in a day: each costs this server ten minutes
KEEP_S, NOTE_S = 48 * 3600.0, 30 * 86400.0      # the photos of a scan nobody touches any more, and what was said of it
STUCK_S = 7 * 86400.0               # a scan the job never finished is given back, or its photos would stay for ever
LANDING_S = 600.0                   # an object that nothing claimed after that is a remainder
TRIES, REST_S = 3, 600.0            # attempts at one scan when the fault is ours, and the pause between them
WAIT_S = 2 * 3600.0                 # no worker came: this server builds the model itself
LIMITS = {"prepare": 3000, "accept": 900, "build": 900}      # seconds; deploy/home/run.py stops the job after 6000
AWAY = {"resource": "any", "needs": {"memory_mb": PHOTOS_MB}, "priority": 40, "runtime": 1200, "poll": 5}     # before the map: five minutes, once
AWAY_S = 3600.0                     # when nothing can still be sent for such a job: its wait, its time, then its upload address
SETS = ("cut", "outlines", "held")  # the files that scanprep.py makes of the photos
CUT, HELD = -1, -2                  # parts of a scan that are not photos: the cut-outs that make the model, and those that judge it
MODEL_BYTES = 4 << 20
SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
    pubkey TEXT PRIMARY KEY, state TEXT NOT NULL, updated REAL NOT NULL, sent REAL NOT NULL DEFAULT 0, tries INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '', job TEXT NOT NULL DEFAULT '', day REAL NOT NULL DEFAULT 0, sends INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS parts (
    pubkey TEXT NOT NULL, part INTEGER NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL, PRIMARY KEY (pubkey, part)
);
CREATE TABLE IF NOT EXISTS models (
    pubkey TEXT PRIMARY KEY, id TEXT NOT NULL, created REAL NOT NULL, size INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS trash (name TEXT PRIMARY KEY, after REAL NOT NULL);
"""       # state: open, sent, preparing, building, live, redo (note says why)


def _named(model):
    return f"models/{model}.bml"


def wipe(db, key, now):
    """Nothing stays of a repeater's scan and model but the names of their objects, which sweep() deletes."""
    names = [row[0] for row in db.execute("SELECT name FROM parts WHERE pubkey=?", (key,)).fetchall()]
    names += [_named(row[0]) for row in db.execute("SELECT id FROM models WHERE pubkey=?", (key,)).fetchall()]
    names += ["job:" + row[0] for row in db.execute("SELECT job FROM scans WHERE pubkey=? AND job<>''", (key,)).fetchall()]
    Scans._throw(db, names, now)
    for table in ("parts", "models", "scans"):
        db.execute(f"DELETE FROM {table} WHERE pubkey=?", (key,))


class Scans:
    """What is known of the scans and the models, and their objects."""

    def __init__(self, store, bucket, queue=None, clock=time.time):
        """``store``: the one of repeaters.py, same database; ``queue``: (the compute store, its bucket), or None without workers."""
        self.store, self.bucket, self.queue, self.clock = store, bucket, queue, clock
        self.file = lru_cache(maxsize=32)(lambda model: self.get(_named(model), MODEL_BYTES))      # an id never changes its content

    @contextmanager
    def _write(self):
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _read(self, query, args=()):
        with closing(self.store.connect()) as db, db:
            return db.execute(query, args).fetchall()

    # --- objects ---

    def get(self, name, most):
        sink = BytesIO()
        self.bucket.get_to(name, sink, most)
        return sink.getvalue()

    def _land(self, name, data, kind="application/octet-stream"):
        """Store an object that is nobody's yet."""
        with self._write() as db:
            self._throw(db, [name], self.clock() + LANDING_S)
        self.bucket.put(name, data, kind)

    @staticmethod
    def _throw(db, names, after):
        for name in names:
            db.execute("INSERT INTO trash(name, after) VALUES (?,?) ON CONFLICT(name) DO UPDATE SET after=excluded.after", (name, after))

    def _place(self, db, key, part, name, size, now):
        self._empty(db, key, now, part)
        db.execute("INSERT INTO parts(pubkey, part, name, size) VALUES (?,?,?,?)", (key, part, name, size))
        db.execute("DELETE FROM trash WHERE name=?", (name,))

    def _empty(self, db, key, now, part=None, photos=True):
        """Throw away one part of a scan, all of them, or (``photos`` False) what was made of the photos."""
        where, args = ("part=?", (part,)) if part is not None else ("part<?", (1 << 30 if photos else 0,))
        self._throw(db, [row[0] for row in db.execute(f"SELECT name FROM parts WHERE pubkey=? AND {where}", (key, *args)).fetchall()], now)
        db.execute(f"DELETE FROM parts WHERE pubkey=? AND {where}", (key, *args))

    def _unqueue(self, db, key, after):
        self._throw(db, ["job:" + row[0] for row in db.execute("SELECT job FROM scans WHERE pubkey=? AND job<>''", (key,)).fetchall()], after)
        db.execute("UPDATE scans SET job='' WHERE pubkey=?", (key,))

    # --- its owner ---

    def _editable(self, db, key, now):
        """Its photos can still change; a finished scan makes room for the next one."""
        row = db.execute("SELECT state FROM scans WHERE pubkey=?", (key,)).fetchone()
        if row and row[0] in ("sent", "preparing", "building"):
            raise APIError(409, "This scan is being processed")
        db.execute("INSERT INTO scans(pubkey, state, updated) VALUES (?,'open',?) ON CONFLICT(pubkey) DO UPDATE SET updated=excluded.updated,"
                   " state=CASE scans.state WHEN 'redo' THEN 'redo' ELSE 'open' END", (key, now))

    def add(self, key, n, photo):
        """One photo, its metadata already removed. The same number again replaces it: the page repeats what was not answered."""
        name = f"capture/{secrets.token_hex(16)}.jpg"
        with self._write() as db:
            self._editable(db, key, self.clock())
            others, = db.execute("SELECT COUNT(*) FROM parts WHERE pubkey=? AND part>=0 AND part<>?", (key, n)).fetchone()
            stored, = db.execute("SELECT COALESCE((SELECT SUM(size) FROM parts), 0) + COALESCE((SELECT SUM(size) FROM models), 0)").fetchone()
            if others >= MOST:
                raise APIError(409, f"At most {MOST} photos")
            if stored + len(photo) > ALL_BYTES:
                raise APIError(503, "The storage is full for now")
        self._land(name, photo, "image/jpeg")
        with self._write() as db:
            now = self.clock()
            self._editable(db, key, now)        # it may have been sent meanwhile
            self._place(db, key, n, name, len(photo), now)

    def remove(self, key, n):
        with self._write() as db:
            now = self.clock()
            self._editable(db, key, now)
            self._empty(db, key, now, n)

    def discard(self, key):
        """The owner starts again: nothing stays but the count of the day."""
        with self._write() as db:
            now = self.clock()
            self._empty(db, key, now)
            self._unqueue(db, key, now)
            db.execute("UPDATE scans SET state='open', note='', updated=? WHERE pubkey=?", (now, key))

    def send(self, key):
        with self._write() as db:
            now = self.clock()
            self._editable(db, key, now)
            count, = db.execute("SELECT COUNT(*) FROM parts WHERE pubkey=? AND part>=0", (key,)).fetchone()
            if count < LEAST:
                raise APIError(409, f"At least {LEAST} photos")
            day, sends = db.execute("SELECT day, sends FROM scans WHERE pubkey=?", (key,)).fetchone()
            if now - day > 86400:
                day, sends = now, 0
            if sends >= SENDS:
                raise APIError(429, "Too many scans of this repeater today")
            db.execute("UPDATE scans SET state='sent', sent=?, updated=?, tries=0, note='', day=?, sends=? WHERE pubkey=?",
                       (now, now, day, sends + 1, key))

    def mine(self, key) -> dict:
        row = next(iter(self._read("SELECT state, updated, note, sent, (SELECT COUNT(*) FROM scans o WHERE o.state IN ('sent','preparing') AND o.sent<s.sent)"
                                   " FROM scans s WHERE pubkey=?", (key,))), ("open", None, "", 0, 0))
        return {"state": row[0], "updated": row[1], "note": json.loads(row[2]) if row[2] else None, "sent": row[3], "ahead": row[4] if row[0] == "sent" else 0,
                "photos": [n for n, _, _ in self.photos(key)],
                "limits": {"least": LEAST, "most": MOST, "bytes": PHOTO_BYTES}, "model": self.model(key)}

    def drop_model(self, key):
        with self._write() as db:
            self._drop(db, key, self.clock())

    def _drop(self, db, key, now):
        self._throw(db, [_named(row[0]) for row in db.execute("SELECT id FROM models WHERE pubkey=?", (key,)).fetchall()], now)
        db.execute("DELETE FROM models WHERE pubkey=?", (key,))

    # --- everybody: repeaters.py says of which keys ---

    def models(self, reported=False) -> dict:
        """{key: id} of the models nobody reported, or of all."""
        return dict(self._read("SELECT pubkey, id FROM models" + ("" if reported else " WHERE pubkey NOT IN (SELECT pubkey FROM sheets WHERE state='reported')")))

    def model(self, key) -> dict | None:
        row = next(iter(self._read("SELECT id, created FROM models WHERE pubkey=?", (key,))), None)
        return row and {"id": row[0], "created": row[1]}

    # --- the clock ---

    def forget(self, keys, now):
        """``now``: when they were found without an owner; what was sent since has one."""
        for key in keys:
            with self._write() as db:
                if db.execute("SELECT 1 FROM scans WHERE pubkey=? AND updated>? UNION ALL SELECT 1 FROM models WHERE pubkey=? AND created>?",
                              (key, now, key, now)).fetchone():
                    continue
                wipe(db, key, now)

    def keys(self):
        return {key for key, in self._read("SELECT pubkey FROM scans UNION SELECT pubkey FROM models")}

    def sweep(self):
        """Throw away the photos nobody came back to, and empty the trash: what the bucket did not delete is tried again."""
        now = self.clock()
        idle = self._read("SELECT DISTINCT s.pubkey FROM scans s JOIN parts p ON p.pubkey=s.pubkey WHERE s.state IN ('open','redo','live') AND s.updated<=?",
                          (now - KEEP_S,))
        old = self._read("SELECT pubkey FROM scans WHERE state IN ('open','redo','live') AND updated<=?", (now - NOTE_S,))
        if idle or old:
            with self._write() as db:
                still = "SELECT 1 FROM scans WHERE pubkey=? AND state IN ('open','redo','live') AND updated<=?"
                for key, in idle:
                    if db.execute(still, (key, now - KEEP_S)).fetchone():
                        self._empty(db, key, now)
                for key, in old:
                    db.execute("DELETE FROM scans WHERE pubkey=? AND state IN ('open','redo','live') AND updated<=?", (key, now - NOTE_S))
        for key, sent in self._read("SELECT pubkey, sent FROM scans WHERE state IN ('sent','preparing','building') AND sent<=?", (now - STUCK_S,)):
            self.redo(key, sent, {"code": "trouble"})
        for name, in self._read("SELECT name FROM trash WHERE after<=?", (now,)):
            try:
                if name.startswith("job:"):
                    if not self.queue:          # noted until the workers' bucket is there again
                        continue
                    mesh.drop(*self.queue, name[4:], "Scan retiré")
                else:
                    self.bucket.delete(name)
            except STORAGE as exc:
                print(f"[scans] not deleted yet: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
                continue
            with self._write() as db:
                db.execute("DELETE FROM trash WHERE name=?", (name,))

    # --- the job; ``sent`` tells this scan from the one its owner may have started since ---

    def waiting(self):
        """The scans a worker may have answered: (key, sent, job, since when it waits)."""
        return self._read("SELECT pubkey, sent, job, updated FROM scans WHERE state='building' ORDER BY sent")

    def take(self):
        """(key, sent) of the next scan to prepare, one attempt spent, or None. The job runs alone: a scan still marked as
        being prepared belongs to a run that died without a word."""
        with self._write() as db:
            now = self.clock()
            for key, sent in db.execute("SELECT pubkey, sent FROM scans WHERE state='preparing'").fetchall():
                self._again(db, key, sent, now)
            row = db.execute("SELECT pubkey, sent FROM scans WHERE state='sent' AND (tries=0 OR updated<=?) ORDER BY sent LIMIT 1",
                             (now - REST_S,)).fetchone()
            if row:
                db.execute("UPDATE scans SET state='preparing', tries=tries+1, updated=? WHERE pubkey=?", (now, row[0]))
            return row and (row[0], row[1])

    def preparing(self, key, sent) -> bool:
        """Whether its owner still waits for this one."""
        return bool(self._read("SELECT 1 FROM scans WHERE pubkey=? AND sent=? AND state='preparing'", (key, sent)))

    def release(self, key, sent):
        """A deploy stopped the job: this attempt does not count."""
        with self._write() as db:
            db.execute("UPDATE scans SET state='sent', tries=tries-1, updated=? WHERE pubkey=? AND sent=? AND state='preparing'",
                       (self.clock() - REST_S, key, sent))

    def again(self, key, sent):
        with self._write() as db:
            self._again(db, key, sent, self.clock())

    def _again(self, db, key, sent, now):
        """The fault is ours: from the photos again a little later, and its owner is told after the last attempt."""
        row = db.execute("SELECT tries FROM scans WHERE pubkey=? AND sent=? AND state IN ('preparing','building')", (key, sent)).fetchone()
        if row and row[0] >= TRIES:
            self._redo(db, key, sent, {"code": "trouble"}, now)
        elif row:
            self._empty(db, key, now, photos=False)
            self._unqueue(db, key, now)
            db.execute("UPDATE scans SET state='sent', updated=? WHERE pubkey=?", (now, key))

    def redo(self, key, sent, note):
        with self._write() as db:
            self._redo(db, key, sent, note, self.clock())

    def _redo(self, db, key, sent, note, now):
        """The 48 hours of its photos run from what the owner did last, not from this answer."""
        if db.execute("UPDATE scans SET state='redo', note=?, updated=sent WHERE pubkey=? AND sent=? AND state IN ('sent','preparing','building')",
                      (json.dumps(note), key, sent)).rowcount:
            self._empty(db, key, now, photos=False)
            self._unqueue(db, key, now + LANDING_S)      # settled by the caller first, as in publish(): the worker did its part

    def build(self, key, sent, cut, outlines, held):
        """Hand the outlines to the workers. The cut-outs stay here until the end: they paint the model, and judge it."""
        names = {part: f"capture/{secrets.token_hex(16)}.bin" for part in (CUT, HELD)}
        job = secrets.token_hex(32) if self.queue and len(outlines) <= mesh.MAX_INPUT else ""        # without one, collect() builds it here
        self._land(names[CUT], cut)
        self._land(names[HELD], held)
        if job:
            with self._write() as db:
                self._throw(db, ["job:" + job], self.clock() + LANDING_S)
            mesh.enqueue(*self.queue, job, outlines)
        with self._write() as db:
            now = self.clock()
            if db.execute("UPDATE scans SET state='building', job=?, updated=? WHERE pubkey=? AND sent=? AND state='preparing'",
                          (job, now, key, sent)).rowcount:
                self._place(db, key, CUT, names[CUT], len(cut), now)
                self._place(db, key, HELD, names[HELD], len(held), now)
                db.execute("DELETE FROM trash WHERE name=?", ("job:" + job,))
            else:                   # its owner took it back meanwhile
                self._throw(db, [*names.values(), *(["job:" + job] if job else [])], now)

    def photos(self, key):
        """[(number, name, size)] of its photos."""
        return self._read("SELECT part, name, size FROM parts WHERE pubkey=? AND part>=0 ORDER BY part", (key,))

    def part(self, key, part) -> bytes | None:
        row = next(iter(self._read("SELECT name, size FROM parts WHERE pubkey=? AND part=?", (key, part))), None)
        return self.get(*row) if row else None

    def publish(self, key, sent, file):
        """Its photos and cut-outs are thrown away in the same breath."""
        model = secrets.token_hex(16)
        self._land(_named(model), file)
        with self._write() as db:
            now = self.clock()
            if not db.execute("UPDATE scans SET state='live', note='', updated=? WHERE pubkey=? AND sent=? AND state='building'",
                              (now, key, sent)).rowcount:
                return self._throw(db, [_named(model)], now)
            self._empty(db, key, now)
            self._unqueue(db, key, now + LANDING_S)      # settled by the caller first, so that the worker is credited
            self._drop(db, key, now)
            db.execute("INSERT INTO models(pubkey, id, created, size) VALUES (?,?,?,?)", (key, model, now, len(file)))
            db.execute("DELETE FROM trash WHERE name=?", (_named(model),))
            # what the publisher had checked changed, and what he is reading: his answer names the date (repeaters.py: _restore)
            db.execute("UPDATE sheets SET state='live' WHERE pubkey=? AND state='checked'", (key,))
            db.execute("UPDATE sheets SET updated=? WHERE pubkey=? AND state='reported'", (now, key))


def child(verb, folder: Path, *args, cancelled=lambda: False) -> dict | None:
    """Run scanprep.py beside this process: pictures from strangers, gigabytes of memory and native code stay out of it.
    None when it died, took too long or was ``cancelled()``. What stops this process stops it too."""
    keep = {name: value for name, value in environ.items() if not name.startswith(("MESHINSIGHT_", "BEMESH_", "AWS_", "MODAL_"))}
    keep |= {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}      # as in the site's image: one per core of the host would pass a worker's limit
    until = time.monotonic() + LIMITS[verb]
    with subprocess.Popen([sys.executable, "-m", "meshinsight.scanprep", verb, str(folder), *map(str, args)], env=keep) as ended:
        try:
            while ended.poll() is None:
                if cancelled() or time.monotonic() > until:
                    print(f"[scans] {verb} stopped: cancelled, or past its limit of {LIMITS[verb]} s", file=sys.stderr, flush=True)
                    return None
                with suppress(subprocess.TimeoutExpired):
                    ended.wait(1)
        finally:
            ended.kill()
    answer = folder / "answer.json"
    if ended.returncode or not answer.exists():
        print(f"[scans] {verb} exited with status {ended.returncode}", file=sys.stderr, flush=True)
        return None
    return json.loads(answer.read_text())


def _pack(files) -> bytes:
    box = BytesIO()
    with ZipFile(box, "w", ZIP_STORED) as out:          # photos and cut-outs are compressed already
        for path in files:
            out.write(path, path.name)
    return box.getvalue()


def prepare_job(raw, cancelled=lambda: False) -> bytes:
    """``repeater-photos-v1``, on the machine of compute/worker.py: the photos in, the answer and the files of ``prepare`` out.
    Its /tmp is in memory (web/install-worker.sh), and the folder is gone when this returns."""
    with TemporaryDirectory(prefix="scan-") as folder:
        folder = Path(folder)
        with ZipFile(BytesIO(raw)) as box:
            box.extractall(folder / "photos")
        if child("prepare", folder, environ["MESHINSIGHT_SCAN_NETWORK"], min(8, cores()), cancelled=cancelled) is None:
            raise RuntimeError("the photos were not prepared")
        return _pack(path for name in ("answer.json", *SETS) if (path := folder / name).exists())


class Maker:
    """One run of the job ``scans``: what the workers sent back, then the next scan to prepare."""

    def __init__(self, scans: Scans, network, child=child):
        self.scans, self.network, self.child = scans, network, child

    def run(self):
        for key, sent, job, since in self.scans.waiting():
            self._try(self.collect, key, sent, job, since)
        if taken := self.scans.take():
            self._try(self.prepare, *taken)

    def _try(self, step, key, sent, *rest):
        """One scan in trouble does not stop the others. A bucket or a database that does not answer is asked again at the next run."""
        try:
            step(key, sent, *rest)
        except (QueueError, *STORAGE, *database.errors()) as exc:
            print(f"[scans] {step.__name__}: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            if step == self.prepare:
                self.scans.again(key, sent)

    def prepare(self, key, sent):
        try:
            with TemporaryDirectory(prefix="scan-") as folder:
                folder = Path(folder)
                (folder / "photos").mkdir()
                for n, name, size in self.scans.photos(key):
                    (folder / "photos" / f"{n:04d}.jpg").write_bytes(self.scans.get(name, size))
                wanted = lambda: self.scans.preparing(key, sent)
                answer = self.away(folder, wanted)
                if answer is None:
                    if not wanted():
                        return              # its owner took it back meanwhile
                    answer = self.child("prepare", folder, self.network)
                if answer is None:
                    return self.scans.again(key, sent)
                if "code" in answer:
                    return self.scans.redo(key, sent, answer)
                sets = [(folder / name).read_bytes() for name in SETS]
            self.scans.build(key, sent, *sets)
        except (SystemExit, KeyboardInterrupt):
            self.scans.release(key, sent)
            raise

    def away(self, folder, wanted) -> dict | None:
        """``child("prepare")`` on a faster machine of the site's owner, its files in ``folder``. None when none is on, or it failed:
        this server then does it itself. Not ``wanted()`` any more: the photos leave that machine too."""
        if not self.scans.queue or not self.scans.queue[0].trusted_workers(private_kernel(PHOTOS)):
            return None
        job = secrets.token_hex(32)
        with self.scans._write() as db:         # whatever stops here or there, sweep() deletes the photos and the answer
            self.scans._throw(db, ["job:" + job], self.scans.clock() + AWAY_S)
        raw = offload.run(PHOTOS, _pack(sorted((folder / "photos").iterdir())), **AWAY, job=job, wanted=wanted, store=self.scans.queue[0], spaces=self.scans.queue[1])
        if raw is None:
            return None
        try:
            with ZipFile(BytesIO(raw)) as box:
                files = {entry.filename: box.read(entry) for entry in box.infolist() if entry.compress_type == ZIP_STORED}
            answer = json.loads(files["answer.json"])
            if not isinstance(answer, dict) or "code" not in answer and not all(files[name] for name in SETS):
                raise ValueError("incomplete")
            if "code" not in answer:
                for name in SETS:
                    (folder / name).write_bytes(files[name])
            return answer
        except Exception as exc:            # whatever is wrong with it, the photos are still here
            print(f"[scans] not the answer to these photos: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            return None

    def check(self, cut, held, raw) -> dict | None:
        """{"file"} to publish, {"code"} when the photos make no good model, {"refused"} for a wrong answer; None when the check itself failed."""
        with TemporaryDirectory(prefix="scan-") as folder:
            folder = Path(folder)
            for name, data in (("cut", cut), ("held", held), ("result", raw)):
                (folder / name).write_bytes(data)
            answer = self.child("accept", folder)
            if answer is None or "refused" in answer or "code" in answer:
                print(f"[scans] no model: {answer}", file=sys.stderr, flush=True)
                return answer
            return {"file": (folder / "model").read_bytes()}

    def close(self, key, sent, answer):
        if "file" in answer:
            self.scans.publish(key, sent, answer["file"])
        else:
            self.scans.redo(key, sent, {"code": "poor"})

    def collect(self, key, sent, job, since):
        queue, cut, held = self.scans.queue, self.scans.part(key, CUT), self.scans.part(key, HELD)
        if not cut or not held:
            return                          # its owner took it back since the list was read
        status, raw = mesh.collect(*queue, job) if queue and job else ("failed", None)
        if status == "running" or status == "queued" and self.scans.clock() - since < WAIT_S:
            return
        if status == "submitted":
            answer = self.check(cut, held, raw)
            if answer and "refused" not in answer:
                self.close(key, sent, answer)
                mesh.settle(*queue, job, True)
                return
            if mesh.settle(*queue, job, False, "Ce n’est pas la forme de ces silhouettes" if answer else "Le contrôle du site n’a pas abouti") != "failed":
                return                      # another worker's turn
        if status == "queued":
            mesh.drop(*queue, job, "Aucun worker disponible")
        # nobody came, or two workers failed: this server builds it itself, once
        with TemporaryDirectory(prefix="scan-") as folder:
            folder = Path(folder)
            (folder / "cut").write_bytes(cut)
            if self.child("build", folder) is None:
                return self.scans.again(key, sent)
            raw = (folder / "result").read_bytes()
        if answer := self.check(cut, held, raw):
            self.close(key, sent, answer)
        else:                               # no memory or no time left on this server: not the photos' fault
            self.scans.again(key, sent)


def from_environment(store) -> Scans:
    """The private bucket of BEMESH_SCAN_S3_*, for these photos and models only, and the queue of the workers when there is one."""
    from .compute import service
    options = [environ.get(f"BEMESH_SCAN_S3_{key}", "") for key in ("ENDPOINT", "BUCKET", "KEY", "SECRET")]
    if not all(options) or urlsplit(options[0]).scheme != "https":
        raise ValueError("set BEMESH_SCAN_S3_ENDPOINT (https), _BUCKET, _KEY and _SECRET: a private bucket for the scans only")
    queue = (service.store_from_env(), service.spaces_from_env()) if environ.get("BEMESH_COMPUTE_ENABLED") == "1" else None
    return Scans(store, S3(*options, "auto", "path"), queue)
