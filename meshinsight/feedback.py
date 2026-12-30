"""Public board of ideas and bugs (serve --feedback-db): anyone posts, votes and comments without an
account; the owner answers, moves each post along and hides abuse with one token."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from contextlib import closing
from os import environ
from pathlib import Path

from . import database
from .api import APIError, RateLimiter

API = "/api/v1/feedback"
PAGES = {"/idees": "fr", "/ideeen": "nl", "/ideas": "en"}
FLAG = "BEMESH_FEEDBACK"            # "1": the home origin serves the board and the dashboard links to it
KINDS = ("idea", "bug")
STATUSES = ("new", "planned", "doing", "done", "declined")
MAX_BODY = 16384
TITLE_MIN, TITLE_MAX, TEXT_MAX, NAME_MAX = 4, 120, 4000, 40
DAILY = 30          # posts and comments one visitor may send in a day
DAILY_ALL = 400     # posts and comments the whole board takes in a day: a flood stops there
LISTED = 2000       # shortcut: the page loads the whole board at once, paginate once it nears this many posts
HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
PAGE_HEADERS = {
    # script-src 'self': Cloudflare, when its bot detection is on (off since December 2026), adds a script from the same origin
    "Content-Security-Policy": "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; font-src data:;"
                               " img-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, author TEXT NOT NULL,
    client TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'new', hidden INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, item INTEGER NOT NULL REFERENCES items(id), ts REAL NOT NULL, kind TEXT NOT NULL,
    author TEXT NOT NULL, owner INTEGER NOT NULL DEFAULT 0, client TEXT NOT NULL, body TEXT NOT NULL,
    status TEXT, hidden INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS events_item ON events(item, id);
CREATE TABLE IF NOT EXISTS votes (
    item INTEGER NOT NULL REFERENCES items(id), client TEXT NOT NULL, ts REAL NOT NULL, PRIMARY KEY (item, client)
);
"""
ITEMS = ("SELECT i.id, i.kind, i.title, i.body, i.author, i.created, i.updated, i.status, i.hidden,"
         " (SELECT COUNT(*) FROM votes v WHERE v.item=i.id),"
         " (SELECT COUNT(*) FROM events e WHERE e.item=i.id AND e.kind='comment' AND e.hidden=0),"
         " (SELECT COUNT(*) FROM votes v WHERE v.item=i.id AND v.client=?)"
         " FROM items i WHERE (i.hidden=0 OR ?=1)")
# control characters and the bidirectional overrides that let a text pass for another
UNSAFE = re.compile("[\x00-\x08\x0b-\x1f\x7f  ‪-‮⁦-⁩]")


def text(value, limit, minimum=0, line=False):
    if not isinstance(value, str):
        raise APIError(400, "Text expected")
    value = UNSAFE.sub("", value.replace("\r\n", "\n")).strip()
    if line:
        value = " ".join(value.split())
    if not minimum <= len(value) <= limit:
        raise APIError(400, f"Between {minimum} and {limit} characters expected")
    return value


def _item(row, owner):
    item = dict(zip(("id", "kind", "title", "body", "author", "created", "updated", "status"), row))
    item.update(votes=row[9], comments=row[10], voted=bool(row[11]))
    if owner:
        item["hidden"] = bool(row[8])
    return item


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.schema = database.schema_for(path)
        if self.schema:
            import psycopg
            with psycopg.connect(environ["MESHINSIGHT_POSTGRES_DSN"], connect_timeout=10) as db:
                db.execute(f"CREATE SCHEMA IF NOT EXISTS {self.schema}")
                db.execute(f"SET LOCAL search_path TO {self.schema}")
                db.execute(database.ddl(SCHEMA))
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(self.connect()) as db, db:
                db.executescript(SCHEMA)

    def connect(self):
        return database.Postgres(self.schema) if self.schema else sqlite3.connect(self.path, timeout=10)

    def items(self, client, owner=False):
        with closing(self.connect()) as db, db:
            rows = db.execute(ITEMS + " ORDER BY i.id DESC LIMIT ?", (client, int(owner), LISTED)).fetchall()
        return [_item(row, owner) for row in rows]

    def _one(self, db, item, client, owner):
        row = db.execute(ITEMS + " AND i.id=?", (client, int(owner), item)).fetchone()
        if row is None:
            raise APIError(404, "Unknown post")
        return _item(row, owner)

    def detail(self, item, client, owner=False):
        with closing(self.connect()) as db, db:
            found = self._one(db, item, client, owner)
            rows = db.execute("SELECT id, ts, kind, author, owner, body, status, hidden FROM events"
                              " WHERE item=? AND (hidden=0 OR ?=1) ORDER BY id", (item, int(owner))).fetchall()
        events = []
        for row in rows:
            event = dict(zip(("id", "ts", "kind", "author", "owner", "body", "status"), row))
            event["owner"] = bool(event["owner"])
            if owner:
                event["hidden"] = bool(row[7])
            events.append(event)
        return {"item": found, "events": events}

    @staticmethod
    def _quota(db, client, now):
        day = now - 86400
        mine, everyone = db.execute(
            "SELECT (SELECT COUNT(*) FROM items WHERE client=? AND created>=?)"
            " + (SELECT COUNT(*) FROM events WHERE client=? AND owner=0 AND ts>=?),"
            " (SELECT COUNT(*) FROM items WHERE created>=?) + (SELECT COUNT(*) FROM events WHERE owner=0 AND ts>=?)",
            (client, day, client, day, day, day)).fetchone()
        if mine >= DAILY:
            raise APIError(429, "Daily limit reached")
        if everyone >= DAILY_ALL:
            raise APIError(503, "The board takes no more posts today")

    def create(self, kind, title, body, author, client, now):
        with closing(self.connect()) as db, db:
            self._quota(db, client, now)
            item = database.inserted_id(
                db, "INSERT INTO items(kind, title, body, author, client, created, updated) VALUES (?,?,?,?,?,?,?)",
                (kind, title, body, author, client, now, now))
            # the author's own voice counts: a post starts at one vote
            db.execute("INSERT INTO votes(item, client, ts) VALUES (?,?,?)", (item, client, now))
            return self._one(db, item, client, False)

    def vote(self, item, client, on, now):
        with closing(self.connect()) as db, db:
            self._one(db, item, client, False)
            if on:
                db.execute("INSERT INTO votes(item, client, ts) VALUES (?,?,?) ON CONFLICT DO NOTHING", (item, client, now))
            else:
                db.execute("DELETE FROM votes WHERE item=? AND client=?", (item, client))
            votes = db.execute("SELECT COUNT(*) FROM votes WHERE item=?", (item,)).fetchone()[0]
        return {"votes": votes, "voted": bool(on)}

    @staticmethod
    def _event(db, item, now, kind, author, owner, client, body, status=None):
        db.execute("INSERT INTO events(item, ts, kind, author, owner, client, body, status) VALUES (?,?,?,?,?,?,?,?)",
                   (item, now, kind, author, int(owner), client, body, status))
        db.execute("UPDATE items SET updated=? WHERE id=?", (now, item))

    def comment(self, item, body, author, client, now):
        with closing(self.connect()) as db, db:
            self._one(db, item, client, False)
            self._quota(db, client, now)
            self._event(db, item, now, "comment", author, False, client, body)

    def manage(self, item, author, now, status=None, note="", kind=None, hidden=None):
        """The owner's hand: a new status (the note explains it), a plain answer, the kind, or hiding."""
        with closing(self.connect()) as db, db:
            current = self._one(db, item, "", True)
            if status and status != current["status"]:
                db.execute("UPDATE items SET status=? WHERE id=?", (status, item))
                self._event(db, item, now, "status", author, True, "owner", note, status)
            elif note:
                self._event(db, item, now, "comment", author, True, "owner", note)
            if kind:
                db.execute("UPDATE items SET kind=? WHERE id=?", (kind, item))
            if hidden is not None:
                db.execute("UPDATE items SET hidden=? WHERE id=?", (int(hidden), item))

    def hide_event(self, item, event, hidden):
        with closing(self.connect()) as db, db:
            if not db.execute("UPDATE events SET hidden=? WHERE id=? AND item=?", (int(hidden), event, item)).rowcount:
                raise APIError(404, "Unknown comment")

    def delete(self, item, event=None):
        """For good, unlike hiding: a post with its votes and comments, or one comment."""
        with closing(self.connect()) as db, db:
            if event is None:
                db.execute("DELETE FROM votes WHERE item=?", (item,))
                db.execute("DELETE FROM events WHERE item=?", (item,))
                gone = db.execute("DELETE FROM items WHERE id=?", (item,)).rowcount
            else:
                gone = db.execute("DELETE FROM events WHERE id=? AND item=?", (event, item)).rowcount
            if not gone:
                raise APIError(404, "Unknown post" if event is None else "Unknown comment")

    def age(self, now, client_days=None, vote_days=None):
        """Forget the visitors' hashed addresses: on posts and comments after ``client_days`` (they only serve
        the daily quota), on votes after ``vote_days``; the vote itself stays."""
        with closing(self.connect()) as db, db:
            if client_days is not None:
                since = now - client_days * 86400
                db.execute("UPDATE items SET client='' WHERE created<? AND client<>''", (since,))
                db.execute("UPDATE events SET client='' WHERE ts<? AND client NOT IN ('','owner')", (since,))
            if vote_days is not None:
                # shortcut: a visitor whose vote was anonymised may vote again, an account would be needed to prevent it
                for item, client in db.execute("SELECT item, client FROM votes WHERE ts<? AND substr(client,1,1)<>'x'",
                                               (now - vote_days * 86400,)).fetchall():
                    db.execute("UPDATE votes SET client=? WHERE item=? AND client=?", ("x" + secrets.token_hex(15), item, client))


def _id(value):
    if not (value.isascii() and value.isdecimal() and len(value) <= 12):
        raise APIError(404, "Unknown post")
    return int(value)


def _choice(body, key, allowed, required=False):
    value = body.get(key)
    if value is None and not required:
        return None
    if value not in allowed:
        raise APIError(400, f"Invalid {key}")
    return value


def _flag(body, key):
    if type(body.get(key)) is not bool:
        raise APIError(400, f"Invalid {key}")
    return body[key]


class Feedback:
    def __init__(self, store, token, brand="BeMeshLink"):
        from .render import render_feedback
        self.store, self.token, self.brand = store, token, brand
        # visitors are known by a keyed hash of their address, never the address: one vote each, daily quota
        self.key = hashlib.sha256(b"bemesh-feedback-client-v1\0" + token.encode()).digest()
        self.pages = {path: render_feedback(lang, brand).encode("utf-8") for path, lang in PAGES.items()}
        self.ages = {}
        self.reads, self.writes, self.votes, self.owners = RateLimiter(240), RateLimiter(6), RateLimiter(40), RateLimiter(120)

    def housekeeping(self):
        if any(days is not None for days in self.ages.values()):
            self.store.age(time.time(), **self.ages)

    @staticmethod
    def is_route(path):
        path = path.rstrip("/")
        return path in PAGES or path == API or path.startswith(API + "/")

    def serve(self, handler, path, head=False):
        try:
            self._serve(handler, path.rstrip("/"), head)
        except APIError as exc:
            handler._respond(exc.status, {"error": str(exc)}, head, headers=HEADERS)
        except database.errors():
            handler._respond(503, {"error": "Storage unavailable"}, head, headers={**HEADERS, "Retry-After": "30"})

    def _owner(self, handler, address):
        auth = handler.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return False
        if self.owners.allow(address):
            raise APIError(429, "Too many requests")
        if not hmac.compare_digest(auth[7:].encode(), self.token.encode()):
            raise APIError(401, "Owner token refused")
        return True

    @staticmethod
    def _body(handler):
        try:
            size = int(handler.headers.get("Content-Length", ""))
        except ValueError:
            size = -1
        if not 0 < size <= MAX_BODY or handler.headers.get_content_type() != "application/json":
            raise APIError(413 if size > MAX_BODY else 400, "Expected a JSON body")
        try:
            body = json.loads(handler.rfile.read(size))
        except (ValueError, RecursionError):
            raise APIError(400, "Invalid JSON") from None
        if not isinstance(body, dict):
            raise APIError(400, "Expected a JSON object")
        return body

    def _serve(self, handler, path, head):
        read = handler.command in ("GET", "HEAD")
        if path in PAGES:
            if not read:
                raise APIError(405, "Only GET and HEAD are supported")
            handler._send(200, self.pages[path], "text/html; charset=utf-8", head, headers=PAGE_HEADERS)
            return
        address = handler._client()
        owner = self._owner(handler, address)
        client = hmac.digest(self.key, address.encode(), "sha256").hex()[:32]
        parts = path[len(API):].strip("/").split("/") if path != API else []
        now = time.time()
        if read:
            if self.reads.allow(address):
                raise APIError(429, "Too many requests")
            if not parts:
                data = {"items": self.store.items(client, owner), "owner": owner}
            elif len(parts) == 1:
                data = self.store.detail(_id(parts[0]), client, owner)
            else:
                raise APIError(404, "Unknown endpoint")
        elif handler.command == "DELETE":
            if not owner:
                raise APIError(401, "Owner token required")
            if len(parts) == 1:
                self.store.delete(_id(parts[0]))
                data = {"ok": True}
            elif len(parts) == 3 and parts[1] == "events":
                item = _id(parts[0])
                self.store.delete(item, _id(parts[2]))
                data = self.store.detail(item, client, True)
            else:
                raise APIError(404, "Unknown endpoint")
        elif handler.command != "POST":
            raise APIError(405, "Only GET, HEAD and POST are supported")
        else:
            body = self._body(handler)
            if (self.votes if parts[1:] == ["vote"] else self.writes).allow(address) and not owner:
                raise APIError(429, "Too many requests")
            if not parts:
                if body.get("website"):     # a field no person sees: only scripts fill it
                    raise APIError(400, "Invalid post")
                data = self.store.create(_choice(body, "kind", KINDS, True), text(body.get("title"), TITLE_MAX, TITLE_MIN, True),
                                         text(body.get("body", ""), TEXT_MAX), text(body.get("author", ""), NAME_MAX, line=True),
                                         client, now)
            elif len(parts) == 2 and parts[1] == "vote":
                data = self.store.vote(_id(parts[0]), client, _flag(body, "on"), now)
            elif len(parts) == 2 and parts[1] == "comments":
                item = _id(parts[0])
                if owner:
                    self.store.manage(item, self.brand, now, note=text(body.get("body"), TEXT_MAX, 1))
                else:
                    self.store.comment(item, text(body.get("body"), TEXT_MAX, 1),
                                       text(body.get("author", ""), NAME_MAX, line=True), client, now)
                data = self.store.detail(item, client, owner)
            elif not owner and parts[1:2] in (["manage"], ["events"]):
                raise APIError(401, "Owner token required")
            elif len(parts) == 2 and parts[1] == "manage":
                item = _id(parts[0])
                self.store.manage(item, self.brand, now, _choice(body, "status", STATUSES), text(body.get("note", ""), TEXT_MAX),
                                  _choice(body, "kind", KINDS), _flag(body, "hidden") if "hidden" in body else None)
                data = self.store.detail(item, client, True)
            elif len(parts) == 4 and parts[1] == "events" and parts[3] == "manage":
                item = _id(parts[0])
                self.store.hide_event(item, _id(parts[2]), _flag(body, "hidden"))
                data = self.store.detail(item, client, True)
            else:
                raise APIError(404, "Unknown endpoint")
        handler._respond(200, data, head, headers=HEADERS)


def from_environment(path, brand="BeMeshLink", cfg=None):
    """The board behind ``serve --feedback-db``. The owner's token doubles as the control room's secret
    when no dedicated one is set, so the owner keeps a single password."""
    token = environ.get("BEMESH_FEEDBACK_ADMIN_TOKEN") or environ.get("BEMESH_COMPUTE_ADMIN_SECRET") or ""
    if len(token) < 24:
        raise ValueError("set BEMESH_FEEDBACK_ADMIN_TOKEN (24 characters or more), the owner's key to answer and moderate")
    ages = {key: (cfg or {}).get("feedback", {}).get(key) for key in ("client_days", "vote_days")}
    if any(days is not None and not 1 <= days < float("inf") for days in ages.values()):
        raise ValueError("feedback.client_days and feedback.vote_days must be null or 1 or more: the daily limit reads a day")
    board = Feedback(Store(path), token, brand)
    board.ages = ages
    return board
