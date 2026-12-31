"""What the assistant keeps: daily usage totals, budget reservations, small states and document vectors.
No question, answer or address is ever written here."""
from __future__ import annotations

import sqlite3
import json
from array import array
from contextlib import closing
from datetime import datetime, timezone
from os import environ
from pathlib import Path
from uuid import uuid4

from .. import database

SCHEMA = """
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS usage (
    day TEXT NOT NULL, route TEXT NOT NULL, model TEXT NOT NULL, calls INTEGER NOT NULL, input INTEGER NOT NULL,
    write_5m INTEGER NOT NULL, write_1h INTEGER NOT NULL, cache_read INTEGER NOT NULL, output INTEGER NOT NULL,
    usd REAL NOT NULL, PRIMARY KEY (day, route, model)
);
CREATE TABLE IF NOT EXISTS counts (day TEXT NOT NULL, name TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY (day, name));
CREATE TABLE IF NOT EXISTS reservations (id TEXT PRIMARY KEY, day TEXT NOT NULL, usd REAL NOT NULL);
CREATE TABLE IF NOT EXISTS vectors (embedder TEXT NOT NULL, hash TEXT NOT NULL, vector BLOB NOT NULL, PRIMARY KEY (embedder, hash));
"""
TOKENS = ("input", "write_5m", "write_1h", "cache_read", "output")


class BudgetReached(Exception):
    pass


class Paused(Exception):
    pass


def day_of(now):
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.schema = database.schema_for(path)
        self.pool = self.schema and database.Pool(self.schema, most=4)       # a call on the telephone asks six times before its answer begins
        if self.schema:
            import psycopg
            with psycopg.connect(environ["MESHINSIGHT_POSTGRES_DSN"], connect_timeout=10) as db:
                db.execute(f"CREATE SCHEMA IF NOT EXISTS {self.schema}")
                db.execute(f"SET LOCAL search_path TO {self.schema}")
                db.execute(database.ddl(SCHEMA).replace(" BLOB ", " BYTEA "))
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(self.connect()) as db, db:
                db.executescript(SCHEMA)

    def connect(self):
        return self.pool.connect() if self.schema else sqlite3.connect(self.path, timeout=10)

    # --- small states: resolved model, kill switch, pending batch, published insights ---

    def get(self, key, default=None):
        with closing(self.connect()) as db, db:
            row = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return default if row is None else json.loads(row[0])

    def put(self, key, value):
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO state(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (key, json.dumps(value)))

    # --- budget ---

    @staticmethod
    def _spent(db, since):
        used = db.execute("SELECT COALESCE(SUM(usd), 0) FROM usage WHERE day>=?", (since,)).fetchone()[0]
        held = db.execute("SELECT COALESCE(SUM(usd), 0) FROM reservations WHERE day>=?", (since,)).fetchone()[0]
        return float(used) + float(held)

    def spent(self, now):
        """USD of the day and of the month (UTC), open reservations included."""
        day = day_of(now)
        with closing(self.connect()) as db, db:
            return self._spent(db, day), self._spent(db, day[:8] + "01")

    def reserve(self, usd, conf, now, share=1.0):
        """Hold the worst cost of a call before making it. The check and the hold are one transaction, so
        parallel questions cannot pass the limit together. A reservation a crash never settled keeps
        counting until its month ends: the budget errs on the safe side. ``share`` of the limits may be used."""
        day, rid = day_of(now), uuid4().hex
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT value FROM state WHERE key='paused'").fetchone()
            if row is not None and json.loads(row[0]):
                raise Paused
            if (self._spent(db, day) + usd > conf["daily_usd"] * share
                    or self._spent(db, day[:8] + "01") + usd > conf["monthly_usd"] * share):
                raise BudgetReached
            db.execute("INSERT INTO reservations(id, day, usd) VALUES (?,?,?)", (rid, day, usd))
        return rid

    def settle(self, rid, route, bills, now):
        """Replace a reservation by what the call really cost: ``bills`` from models.bill, empty when free."""
        day = day_of(now)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM reservations WHERE id=?", (rid,))
            for bill in bills:
                db.execute(
                    "INSERT INTO usage(day, route, model, calls, input, write_5m, write_1h, cache_read, output, usd)"
                    " VALUES (?,?,?,1,?,?,?,?,?,?) ON CONFLICT(day, route, model) DO UPDATE SET calls=usage.calls+1,"
                    " input=usage.input+excluded.input, write_5m=usage.write_5m+excluded.write_5m,"
                    " write_1h=usage.write_1h+excluded.write_1h, cache_read=usage.cache_read+excluded.cache_read,"
                    " output=usage.output+excluded.output, usd=usage.usd+excluded.usd",
                    (day, route, bill["model"], *(bill[key] for key in TOKENS), bill["usd"]))

    def count(self, name, now):
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO counts(day, name, n) VALUES (?,?,1) ON CONFLICT(day, name) DO UPDATE SET n=counts.n+1",
                       (day_of(now), name))

    def totals(self, since):
        with closing(self.connect()) as db, db:
            usage = db.execute("SELECT route, model, SUM(calls), SUM(input), SUM(write_5m), SUM(write_1h), SUM(cache_read),"
                               " SUM(output), SUM(usd) FROM usage WHERE day>=? GROUP BY route, model ORDER BY route, model",
                               (since,)).fetchall()
            counts = db.execute("SELECT name, SUM(n) FROM counts WHERE day>=? GROUP BY name ORDER BY name", (since,)).fetchall()
        return {"usage": [{"route": r[0], "model": r[1], "calls": int(r[2]), "input": int(r[3]), "write_5m": int(r[4]),
                           "write_1h": int(r[5]), "cache_read": int(r[6]), "output": int(r[7]), "usd": round(float(r[8]), 4)}
                          for r in usage],
                "counts": {name: int(n) for name, n in counts}}

    # --- document vectors, keyed by the content they embed ---

    def vectors(self, embedder):
        with closing(self.connect()) as db, db:
            rows = db.execute("SELECT hash, vector FROM vectors WHERE embedder=?", (embedder,)).fetchall()
        return {row[0]: array("f", bytes(row[1])) for row in rows}

    def save_vectors(self, embedder, added, kept):
        """Add new vectors and drop those whose text no longer exists."""
        with closing(self.connect()) as db, db:
            stale = [row[0] for row in db.execute("SELECT hash FROM vectors WHERE embedder=?", (embedder,)).fetchall()
                     if row[0] not in kept]
            if stale:
                db.executemany("DELETE FROM vectors WHERE embedder=? AND hash=?", [(embedder, h) for h in stale])
            if added:
                db.executemany("INSERT INTO vectors(embedder, hash, vector) VALUES (?,?,?) ON CONFLICT DO NOTHING",
                               [(embedder, h, v.tobytes()) for h, v in added.items()])
