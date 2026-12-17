"""SQLite storage of the BBS: posts, moderation, radio dedup, admin sessions, settings, backups."""
import hashlib
import os
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('news', 'board')),
    body TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('web', 'radio')),
    status TEXT NOT NULL CHECK (status IN ('pending', 'published', 'rejected')),
    sender TEXT,
    created INTEGER NOT NULL,
    decided INTEGER
);
CREATE INDEX IF NOT EXISTS posts_public ON posts(status, id);
CREATE TABLE IF NOT EXISTS seen (key TEXT PRIMARY KEY, ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS drafts (sender TEXT PRIMARY KEY, body TEXT NOT NULL, ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
PUBLIC = "id, kind, body, source, created"
BACKUPS_KEPT = 14


def connect(path):
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=10000")
    db.executescript(SCHEMA)
    return db


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


class Store:
    def __init__(self, path):
        self.path = str(path)
        self._local = threading.local()
        self.db.execute("SELECT 1")  # create the schema now

    @property
    def db(self):
        # One connection a thread: the web server and the radio loop run in different threads.
        db = getattr(self._local, "db", None)
        if db is None:
            db = self._local.db = connect(self.path)
        return db

    # Posts -----------------------------------------------------------------
    def add_post(self, kind, body, source, status, sender=None, now=None):
        now = int(now or time.time())
        cur = self.db.execute(
            "INSERT INTO posts(kind, body, source, status, sender, created, decided) VALUES (?,?,?,?,?,?,?)",
            (kind, body, source, status, sender, now, now if status == "published" else None))
        return cur.lastrowid

    def published(self, limit=20, offset=0, kind=None):
        rows = self.db.execute(f"SELECT {PUBLIC} FROM posts WHERE status='published' AND kind=coalesce(?, kind) "
                               "ORDER BY id DESC LIMIT ? OFFSET ?", (kind, limit, offset))
        return [dict(r) for r in rows]

    def post(self, post_id):
        row = self.db.execute(f"SELECT {PUBLIC} FROM posts WHERE id=? AND status='published'", (post_id,)).fetchone()
        return dict(row) if row else None

    def pending(self):
        # Admin only: the sender stays truncated even here.
        rows = self.db.execute("SELECT id, kind, body, source, created, substr(sender,1,8) AS sender "
                               "FROM posts WHERE status='pending' ORDER BY id")
        return [dict(r) for r in rows]

    def decide(self, post_id, status, now=None):
        cur = self.db.execute("UPDATE posts SET status=?, decided=? WHERE id=? AND status!=?",
                              (status, int(now or time.time()), post_id, status))
        return cur.rowcount == 1

    def delete(self, post_id):
        return self.db.execute("DELETE FROM posts WHERE id=?", (post_id,)).rowcount == 1

    def radio_posts_since(self, since, sender=None):
        return self.db.execute("SELECT count(*) FROM posts WHERE source='radio' AND created>=? AND sender=coalesce(?, sender)",
                               (int(since), sender)).fetchone()[0]

    def pending_count(self, sender=None):
        return self.db.execute("SELECT count(*) FROM posts WHERE status='pending' AND sender=coalesce(?, sender)",
                               (sender,)).fetchone()[0]

    # Radio state -----------------------------------------------------------
    def first_seen(self, key, now=None):
        """True once per inbound message key; only its hash is kept."""
        cur = self.db.execute("INSERT OR IGNORE INTO seen(key, ts) VALUES (?, ?)", (digest(key), int(now or time.time())))
        return cur.rowcount == 1

    def set_draft(self, sender, body, now=None):
        self.db.execute("INSERT OR REPLACE INTO drafts(sender, body, ts) VALUES (?,?,?)", (sender, body, int(now or time.time())))

    def take_draft(self, sender, max_age, now=None):
        row = self.db.execute("DELETE FROM drafts WHERE sender=? RETURNING body, ts", (sender,)).fetchone()
        if row and int(now or time.time()) - row["ts"] <= max_age:
            return row["body"]
        return None

    def prune(self, now=None):
        now = int(now or time.time())
        self.db.execute("DELETE FROM seen WHERE ts < ?", (now - 14 * 86400,))
        self.db.execute("DELETE FROM drafts WHERE ts < ?", (now - 3600,))
        self.db.execute("DELETE FROM sessions WHERE expires < ?", (now,))

    # Settings and sessions ---------------------------------------------------
    def setting(self, key, default=None):
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_setting(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (key, value))

    def new_session(self, ttl=12 * 3600):
        token = os.urandom(32).hex()
        self.db.execute("INSERT INTO sessions(token, expires) VALUES (?, ?)", (digest(token), int(time.time()) + ttl))
        return token

    def valid_session(self, token):
        if not token:
            return False
        return self.db.execute("SELECT 1 FROM sessions WHERE token=? AND expires>?",
                               (digest(token), int(time.time()))).fetchone() is not None

    def end_session(self, token):
        self.db.execute("DELETE FROM sessions WHERE token=?", (digest(token or ""),))

    # Backups -----------------------------------------------------------------
    def backup(self, folder, now=None):
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now or time.time()))
        target = folder / f"bbs-{stamp}.sqlite3"
        tmp = target.with_suffix(".part")
        out = sqlite3.connect(tmp)
        try:
            self.db.backup(out)  # online, consistent copy even while the service writes
            if out.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("backup failed its integrity check")
        except BaseException:
            out.close()
            tmp.unlink(missing_ok=True)
            raise
        out.close()
        os.replace(tmp, target)
        for old in sorted(folder.glob("bbs-*.sqlite3"))[:-BACKUPS_KEPT]:
            old.unlink()
        return target


def restore(backup, path):
    """Replace the database with a checked backup; the service must be stopped."""
    src = sqlite3.connect(f"file:{backup}?mode=ro", uri=True)
    try:
        if src.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("backup failed its integrity check")
        src.execute("SELECT count(*) FROM posts").fetchone()
        tmp = f"{path}.restore"
        out = sqlite3.connect(tmp)
        src.backup(out)
        out.close()
    finally:
        src.close()
    for suffix in ("-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)
    os.replace(tmp, path)
