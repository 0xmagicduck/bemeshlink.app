"""One origin at a time: the machine that holds this lease, a row of the database, runs the site.

Two origins on one database would answer people twice, send every alert twice and run two analyses. So a production
origin (run.py) starts nothing before it holds the lease, then renews it every EVERY_S. Another machine stands by, and
takes over once it has itself watched the lease go TTL_S without a renewal: a database that was away proves nothing,
and no clock of the two machines counts. A machine alone gets it at once, and one under a new name after that watch.

The row lives in ``mesh.model_state``, which exists. TUNNEL, the token of the Cloudflare Tunnel, makes this container open
the tunnel itself: visitors, observers and workers then follow the machine that leads (deploy/vps/README.md)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
from threading import Event, Thread
import time

TUNNEL = Path('/etc/brumesh/tunnel.key')
TTL_S, EVERY_S = 90, 10
AFTER_GIVE_S = 3 * EVERY_S      # a machine that gave the lease back waits this long: one that stands by asks first
SESSIONS = 'bemeshlink-origin'  # the application name of the database sessions of whatever the origin starts
TAKE = """INSERT INTO mesh.model_state AS held (name, value_json, updated)
VALUES ('origin:lease', %s, date_part('epoch', clock_timestamp()))
ON CONFLICT (name) DO UPDATE SET value_json = excluded.value_json, updated = excluded.updated
WHERE held.value_json = excluded.value_json OR held.updated = 0 OR held.updated = %s RETURNING 1"""
READ = """SELECT value_json, updated, date_part('epoch', clock_timestamp()) - updated FROM mesh.model_state
WHERE name = 'origin:lease'"""
GIVE = "UPDATE mesh.model_state SET updated = 0 WHERE name = 'origin:lease' AND value_json = %s RETURNING 1"
# A machine that died sends no goodbye: its sessions, and the locks of an open transaction, would stay for two hours.
SEVER = """SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity
WHERE application_name = %s AND usename = current_user AND pid <> pg_backend_pid()"""


def connect():
    import psycopg
    return psycopg.connect(os.environ['MESHINSIGHT_POSTGRES_DSN'], autocommit=True, connect_timeout=10,
                           keepalives_idle=5, keepalives_interval=5, keepalives_count=2, tcp_user_timeout=15000)


class Lease:
    def __init__(self, name=None):
        self.name = json.dumps(name or socket.gethostname())     # the host's own: the container shares its network
        self.db, self.lost, self.done, self.thread = None, False, Event(), None

    def ask(self, query, *params):
        """The first row, or None. One connection is kept: a renewal must not wait for a free one."""
        if self.db is None:
            self.db = connect()
        try:
            return self.db.execute(query, params).fetchone()
        except BaseException:
            db, self.db = self.db, None
            db.close()
            raise

    def wait(self):
        """Returns once this machine leads. True if another one did meanwhile."""
        said = seen = None
        since, stood_by = 0.0, False
        while True:
            try:
                expired = seen if seen is not None and time.monotonic() - since >= TTL_S else None
                if self.ask(TAKE, self.name, expired) is not None:
                    break
                holder, updated, age = self.ask(READ)
                if age < TTL_S and not TUNNEL.is_file():
                    raise SystemExit(f'origin: {holder} runs this site. A second machine needs {TUNNEL.name} (deploy/vps/README.md)')
                if updated != seen:
                    seen, since = updated, time.monotonic()
                stood_by, state = True, f'standing by, {holder} leads'
            except Exception as exc:
                seen, state = None, f'no database ({type(exc).__name__})'
            if state != said:
                print(f'origin: {state}', flush=True)
                said = state
            time.sleep(EVERY_S)
        try:
            self.ask(SEVER, SESSIONS)       # on the connection at hand: that machine may have left no other free
        except Exception as exc:
            print(f'origin: sessions of the last origin left open: {type(exc).__name__}', flush=True)
        self.thread = Thread(target=self.keep, daemon=True)
        self.thread.start()
        os.environ['PGAPPNAME'] = SESSIONS          # what run.py starts from now on inherits it
        print(f'origin: leading on {self.name}', flush=True)
        return stood_by

    def keep(self):
        """Renews until give() or the end of the process. Without a database nobody can take over: the pages stay up."""
        while not self.done.wait(EVERY_S):
            try:
                if self.ask(TAKE, self.name, None) is None:
                    self.lost = True
                    return
            except Exception as exc:
                print(f'origin: lease not renewed: {type(exc).__name__}', flush=True)

    def give(self):
        """Lets another machine take over at once. False if this one no longer led, or could not say it."""
        self.done.set()
        self.thread.join(30)
        try:
            with connect() as db:
                return db.execute(GIVE, (self.name,)).fetchone() is not None
        except Exception as exc:
            print(f'origin: lease not given back: {type(exc).__name__}', flush=True)
            return False


def holder():
    """(the machine that leads, seconds since it said so), or None before the first one."""
    with connect() as db:
        row = db.execute(READ).fetchone()
    return row and (json.loads(row[0]), row[2])


if __name__ == '__main__':
    name, age = holder() or ('nobody', 0)
    print(f'{name}, {age:.0f} s ago')
