"""The measurements, in SQLite: every round for a week, the count of each day for good, and the incidents."""
from __future__ import annotations

import sqlite3
import statistics
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .probes import DOWN, OK, SERVICES

ZONE = ZoneInfo("Europe/Brussels")
PERIOD = 60                # seconds between two rounds
MISSED = 3 * PERIOD        # beyond it, a service is no longer measured, and two failures do not follow each other
STEP, STEPS, DAYS = 600, 144, 90      # the strips: ten-minute steps over 24 hours, then days
KEEP = 7 * 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS checks (service TEXT, ts INTEGER, state INTEGER, value REAL, reason TEXT, PRIMARY KEY (service, ts)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS checks_ts ON checks (ts);
CREATE TABLE IF NOT EXISTS days (service TEXT, day TEXT, ok INTEGER, degraded INTEGER, down INTEGER, PRIMARY KEY (service, day)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS incidents (id INTEGER PRIMARY KEY, service TEXT, start INTEGER, end INTEGER, state INTEGER, reason TEXT);
"""


def day_of(ts):
    return datetime.fromtimestamp(ts, ZONE).date().isoformat()


class Store:
    def __init__(self, path):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def record(self, ts, results):
        ts = int(ts)
        with self.lock, self.db as db:
            for service, (state, value, reason) in results.items():
                before = db.execute("SELECT ts, state, reason FROM checks WHERE service = ? AND ts < ? ORDER BY ts DESC LIMIT 1",
                                    (service, ts)).fetchone()
                db.execute("INSERT INTO checks VALUES (?, ?, ?, ?, ?)", (service, ts, state, value, reason))
                db.execute("INSERT INTO days VALUES (?, ?, ?, ?, ?) ON CONFLICT DO UPDATE SET ok = ok + excluded.ok, "
                           "degraded = degraded + excluded.degraded, down = down + excluded.down",
                           (service, day_of(ts), *(int(state == s) for s in range(3))))
                self._incident(db, service, ts, state, reason, before)
            db.execute("DELETE FROM checks WHERE ts < ?", (ts - KEEP,))

    @staticmethod
    def _incident(db, service, ts, state, reason, before):
        """Opens at the second bad round in a row, dated from the first; closes at the first good one, or where the measurements
        had stopped before it. It takes two worse rounds in a row to become worse."""
        current = db.execute("SELECT id, state FROM incidents WHERE service = ? AND end IS NULL", (service,)).fetchone()
        if current and state == OK:
            db.execute("UPDATE incidents SET end = ? WHERE id = ?", (min(ts, before[0] + PERIOD) if before else ts, current[0]))
        elif current and state > current[1] and before and before[1] >= state:
            db.execute("UPDATE incidents SET state = ?, reason = ? WHERE id = ?", (state, reason, current[0]))
        elif not current and state != OK and before and before[1] != OK and ts - before[0] <= MISSED:
            both = (state, reason) if state <= before[1] else before[1:]
            db.execute("INSERT INTO incidents (service, start, state, reason) VALUES (?, ?, ?, ?)", (service, before[0], *both))

    def snapshot(self, now=None):
        """All the page shows. ``strip``: per step, (ok, degraded, down, median value) or None. ``days``: the same without value."""
        now = int(time.time() if now is None else now)
        first = now // STEP - STEPS + 1
        today = datetime.fromtimestamp(now, ZONE).date()
        dates = [(today - timedelta(days=n)).isoformat() for n in range(DAYS - 1, -1, -1)]
        with self.lock:
            db = self.db
            since, last = db.execute("SELECT (SELECT min(day) FROM days), (SELECT max(ts) FROM checks)").fetchone()
            rounds = db.execute("SELECT service, ts, state, value, reason FROM checks WHERE ts >= ? ORDER BY ts", (first * STEP,)).fetchall()
            counts = {(s, d): c for s, d, *c in db.execute("SELECT * FROM days WHERE day >= ?", (dates[0],))}
            incidents = [dict(zip(("service", "start", "end", "state", "reason"), row)) for row in db.execute(
                "SELECT service, start, end, state, reason FROM incidents WHERE end IS NULL OR end >= ? ORDER BY end IS NULL DESC, start DESC",
                (now - DAYS * 86400,))]
        opened = {i["service"]: i for i in incidents if i["end"] is None}
        services = {}
        for service in SERVICES:
            mine = [r for r in rounds if r[0] == service]
            cells = [[] for _ in range(STEPS)]
            for _, ts, state, value, _ in mine:
                cells[min(ts // STEP - first, STEPS - 1)].append((state, value))
            days = [counts.get((service, date)) for date in dates]
            total = [sum(d[n] for d in days if d) for n in range(3)]
            latest = mine[-1] if mine and now - mine[-1][1] <= MISSED else None
            services[service] = {
                # a single bad round is not an incident yet: the page waits for the second one
                "state": None if latest is None else min(latest[2], opened[service]["state"]) if service in opened else OK,
                "value": latest and latest[3], "incident": {**opened[service], "reason": latest[4]} if latest and service in opened else None,
                "strip": [cell and (*(sum(s == n for s, _ in cell) for n in range(3)),
                                    statistics.median(v) if (v := [v for _, v in cell if v is not None]) else None) or None for cell in cells],
                "days": days, "uptime": 100 * (1 - total[DOWN] / sum(total)) if sum(total) else None,
            }
        return {"now": now, "last": last, "since": since, "first": first * STEP, "dates": dates,
                "services": services, "incidents": incidents}
