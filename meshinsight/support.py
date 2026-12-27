"""Requests to a person (serve --support-db): a visitor writes from the dashboard, the owner answers in /admin.

No account: the visitor's browser makes a secret, sends it once, and shows it again to read the thread. Only its
SHA-256 is stored, there is no public identifier to guess, and every failed lookup gets the same answer. The
assistant never writes here: the only way from a thread to the model is the owner's click on "draft". The threads
live in a database of their own, read by neither the report, the API, MCP nor the exports. docs/support.md is the
owner's guide.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import sys
import time
from contextlib import closing
from os import environ
from pathlib import Path
from statistics import median
from threading import Thread

from . import database
from .alerts import _subscription
from .api import APIError, RateLimiter, json_body, network, same_origin
from .feedback import text

API = "/api/v1/support"
DEFAULTS = {"enabled": True, "retention_days": 90}
CATEGORIES = {"help": "Utiliser le site ou une radio", "data": "Données erronées", "privacy": "Vie privée ou juridique",
              "account": "Machine bénévole, clé ou accès", "security": "Sécurité", "other": "Autre chose"}      # assistant/tools.py has the same keys
LANGS = ("fr", "nl", "en")
STATES = ("waiting", "answered", "closed")
SECRET = re.compile(r"[A-Za-z0-9_-]{43}")       # 32 random bytes in base64url
MAX_BODY = 49152
MESSAGE, CONTACT, REPLY, TURNS, QUESTION, ANSWER = 2000, 120, 4000, 12, 200, 1500       # characters, TURNS excepted
OPEN, DAILY = 3, 5                  # threads of one network: open, and made in 24 h
OPEN_ALL, DAILY_ALL = 200, 100      # and of the whole site
REPORTS = "site-reports"            # the client of the thread that gathers the reports made elsewhere on the site
IN_A_ROW, IN_ALL = 10, 100          # visitor messages of a thread: without a reply, and in all
BLOCK_S = 30 * 86400
CLOSED_LISTED = 50
NO_DRAFT = {"budget": "Le budget de Merle est épuisé", "paused": "Merle est en pause", "busy": "Merle répond déjà à trop de questions"}
TYPICAL = 5                         # answered threads below which no typical delay is shown
HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
ANSWERED = {"fr": "Une personne a répondu à votre demande.", "nl": "Iemand heeft je aanvraag beantwoord.", "en": "Someone answered your request."}
# what a known answer must not hold: an e-mail address, a phone number, a full public key
PERSONAL = re.compile(r"[^\s@]+@[^\s@]+\.\w|(?<![\w.,])(?:\+|00|0)\d(?:[\s./()-]{0,2}\d){7,12}(?!\w)|(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", re.I)
SCHEMA = """
CREATE TABLE IF NOT EXISTS threads (
    id INTEGER PRIMARY KEY AUTOINCREMENT, secret TEXT NOT NULL UNIQUE, client TEXT NOT NULL, lang TEXT NOT NULL, category TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'waiting', contact TEXT NOT NULL DEFAULT '', context TEXT NOT NULL DEFAULT '{}',
    transcript TEXT NOT NULL DEFAULT '[]', created REAL NOT NULL, updated REAL NOT NULL, waiting REAL, answered REAL,
    closed REAL, closed_by TEXT, push TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY, thread INTEGER NOT NULL REFERENCES threads(id), at REAL NOT NULL, author TEXT NOT NULL, body TEXT NOT NULL,
    ai INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS messages_thread ON messages(thread, id);
CREATE TABLE IF NOT EXISTS made (client TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS blocked (client TEXT PRIMARY KEY, until REAL NOT NULL);
CREATE TABLE IF NOT EXISTS owners (endpoint TEXT PRIMARY KEY, credentials TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY, lang TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL, updated REAL NOT NULL
);
"""
COLUMNS = ("id", "secret", "client", "lang", "category", "state", "contact", "context", "transcript", "created", "updated",
           "waiting", "answered", "closed", "closed_by", "push")
THREAD = f"SELECT {', '.join(COLUMNS)} FROM threads WHERE "


class Refused(APIError):
    """A refusal the page explains by its ``code``."""

    def __init__(self, status, code, message="Request refused", wait=None):
        super().__init__(status, message)
        self.code, self.wait = code, wait


def settings(cfg):
    conf = {**DEFAULTS, **(cfg.get("support") or {})}
    unknown = set(conf) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"unknown support setting: {', '.join(sorted(unknown))}")
    days = conf["retention_days"]
    if isinstance(days, bool) or not isinstance(days, (int, float)) or not 1 <= days < float("inf"):
        raise ValueError("support.retention_days must be 1 or more")
    return conf


def active(cfg):
    """Whether a visitor of this server can write to a person: only where the owner has a room to answer from."""
    from .compute.service import admin_configured
    try:
        return settings(cfg)["enabled"] is True and admin_configured()
    except ValueError:      # the service refuses it too, and says why
        return False


def _text(value, limit, line=False, empty=False):
    """Plain text of a request, exactly as the visitor saw it but for control characters."""
    if not isinstance(value, str):
        raise Refused(400, "invalid")
    value = text(value, len(value), line=line).encode("utf-8", "ignore").decode()      # lone surrogates: no database takes them
    if len(value) > limit:
        raise Refused(400, "too_long")
    if not value and not empty:
        raise Refused(400, "invalid")
    return value


def _transcript(value):
    if not isinstance(value, list) or len(value) > TURNS:
        raise Refused(400, "invalid")
    turns = []
    for turn in value:
        if not isinstance(turn, dict) or set(turn) != {"role", "text"} or turn["role"] not in ("user", "assistant"):
            raise Refused(400, "invalid")
        turns.append({"role": turn["role"], "text": _text(turn["text"], MESSAGE)})
    return turns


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

    # --- one thread ---

    @staticmethod
    def _messages(db, thread, notes=False):
        rows = db.execute("SELECT id, author, at, body, ai FROM messages WHERE thread=? AND (author<>'note' OR ?=1) ORDER BY id",
                          (thread, int(notes))).fetchall()
        return [{**dict(zip(("id", "from", "at", "text"), row)), **({"ai": True} if row[4] else {})} for row in rows]

    @staticmethod
    def _by_secret(db, secret):
        """The thread of a secret. A missing, wrong or deleted one is the same refusal, after the same work."""
        digest = hashlib.sha256(secret.encode()).hexdigest()
        row = db.execute(THREAD + "secret=?", (digest,)).fetchone()
        if not hmac.compare_digest(row[1] if row else "0" * 64, digest):
            raise Refused(404, "unknown", "Unknown request")
        return dict(zip(COLUMNS, row))

    @staticmethod
    def _by_id(db, thread):
        row = db.execute(THREAD + "id=?", (thread,)).fetchone()
        if row is None:
            raise Refused(404, "unknown", "Cette demande n’existe plus")
        return dict(zip(COLUMNS, row))

    def _seen(self, db, thread):
        """What the visitor may read: never a note, the network, nor the identifier."""
        out = {key: thread[key] for key in ("state", "category", "lang", "created", "updated", "closed_by", "closed")}
        return {**out, "notify": thread["push"] is not None, "messages": self._messages(db, thread["id"]),
                "sent": {"contact": thread["contact"], "context": json.loads(thread["context"]), "transcript": json.loads(thread["transcript"])}}

    @staticmethod
    def _refuse_blocked(db, client, now):
        if db.execute("SELECT 1 FROM blocked WHERE client=? AND until>?", (client, now)).fetchone():
            raise Refused(403, "blocked")

    def read(self, secret):
        with closing(self.connect()) as db, db:
            return self._seen(db, self._by_secret(db, secret))

    def create(self, secret, client, values, now):
        """(thread, whether it is new). The same secret sent twice, after a lost answer, is the same thread."""
        digest = hashlib.sha256(secret.encode()).hexdigest()
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM threads WHERE secret=?", (digest,)).fetchone():
                return self._seen(db, self._by_secret(db, secret)), False
            self._refuse_blocked(db, client, now)
            day = now - 86400
            mine, everyone, mine_today, all_today = db.execute(
                "SELECT (SELECT COUNT(*) FROM threads WHERE client=? AND state<>'closed'), (SELECT COUNT(*) FROM threads WHERE state<>'closed'),"
                " (SELECT COUNT(*) FROM made WHERE client=? AND at>?), (SELECT COUNT(*) FROM made WHERE at>?)", (client, client, day, day)).fetchone()
            if mine >= OPEN or mine_today >= DAILY:
                raise Refused(429, "too_many")
            if everyone >= OPEN_ALL or all_today >= DAILY_ALL:
                raise Refused(503, "full")
            thread = database.inserted_id(
                db, "INSERT INTO threads(secret, client, lang, category, contact, context, transcript, created, updated, waiting)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (digest, client, values["lang"], values["category"], values["contact"], json.dumps(values["context"]),
                 json.dumps(values["transcript"], ensure_ascii=False), now, now, now))
            db.execute("INSERT INTO messages(thread, at, author, body) VALUES (?,?,'visitor',?)", (thread, now, values["message"]))
            db.execute("INSERT INTO made(client, at) VALUES (?,?)", (client, now))     # counted even once deleted
            return self._seen(db, self._by_id(db, thread)), True

    def report(self, body, lang, now):
        """A report made elsewhere on the site joins the open thread of reports, or opens one. Nobody holds its secret: only the owner
        reads it. One thread and no count, so that a flood of reports never takes the place of the visitors' requests."""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT id FROM threads WHERE client=? AND state<>'closed'", (REPORTS,)).fetchone()
            thread = row[0] if row else database.inserted_id(
                db, "INSERT INTO threads(secret, client, lang, category, created, updated, waiting) VALUES (?,?,?,'security',?,?,?)",
                (secrets.token_hex(32), REPORTS, lang, now, now, now))
            db.execute("INSERT INTO messages(thread, at, author, body) VALUES (?,?,'visitor',?)", (thread, now, body))
            db.execute("UPDATE threads SET state='waiting', waiting=COALESCE(waiting, ?), updated=? WHERE id=?", (now, now, thread))

    def write(self, secret, client, body, now):
        """A further message of the visitor: (thread, its category)."""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            thread = self._by_secret(db, secret)
            self._refuse_blocked(db, client, now)
            if thread["state"] == "closed":
                raise Refused(409, "closed")
            total, row = db.execute(
                "SELECT COUNT(*), COALESCE(SUM(CASE WHEN id > (SELECT COALESCE(MAX(id), 0) FROM messages WHERE thread=? AND author='human')"
                " THEN 1 ELSE 0 END), 0) FROM messages WHERE thread=? AND author='visitor'", (thread["id"], thread["id"])).fetchone()
            if total >= IN_ALL or row >= IN_A_ROW:
                raise Refused(429, "too_many")
            db.execute("INSERT INTO messages(thread, at, author, body) VALUES (?,?,'visitor',?)", (thread["id"], now, body))
            db.execute("UPDATE threads SET state='waiting', waiting=COALESCE(waiting, ?), updated=? WHERE id=?", (now, now, thread["id"]))
            return self._seen(db, self._by_id(db, thread["id"]))

    @staticmethod
    def _close(db, thread, by, now):
        db.execute("UPDATE threads SET state='closed', closed=?, closed_by=?, waiting=NULL, updated=? WHERE id=? AND state<>'closed'",
                   (now, by, now, thread))

    @staticmethod
    def _delete(db, thread):
        db.execute("DELETE FROM messages WHERE thread=?", (thread,))
        db.execute("DELETE FROM threads WHERE id=?", (thread,))

    def close(self, secret, now):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            thread = self._by_secret(db, secret)["id"]
            self._close(db, thread, "visitor", now)
            return self._seen(db, self._by_id(db, thread))

    def delete(self, secret):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._delete(db, self._by_secret(db, secret)["id"])

    def notify(self, secret, credentials):
        with closing(self.connect()) as db, db:
            thread = self._by_secret(db, secret)["id"]
            db.execute("UPDATE threads SET push=? WHERE id=?", (credentials and json.dumps(credentials), thread))
            return self._seen(db, self._by_id(db, thread))

    # --- the owner's side ---

    def admin_thread(self, thread, now):
        with closing(self.connect()) as db, db:
            found = self._by_id(db, thread)
            blocked = db.execute("SELECT 1 FROM blocked WHERE client=? AND until>?", (found["client"], now)).fetchone()
            return {**{key: value for key, value in found.items() if key not in ("secret", "client", "push")},
                    "context": json.loads(found["context"]), "transcript": json.loads(found["transcript"]),
                    "messages": self._messages(db, thread, True), "blocked": blocked is not None}

    def reply(self, thread, body, now, ai=False):
        """The visitor's push subscription and language, to tell them; a reply opens a closed thread again. One writer at
        a time, as everywhere a thread is read then written: its visitor may be deleting it. ``ai``: written from a
        draft of the assistant, which the visitor is told."""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            found = self._by_id(db, thread)
            db.execute("INSERT INTO messages(thread, at, author, body, ai) VALUES (?,?,'human',?,?)", (thread, now, body, int(ai)))
            db.execute("UPDATE threads SET state='answered', waiting=NULL, answered=COALESCE(answered, ?), closed=NULL, closed_by=NULL,"
                       " updated=? WHERE id=?", (now, now, thread))
            return found["push"], found["lang"]

    def note(self, thread, body, now):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._by_id(db, thread)
            db.execute("INSERT INTO messages(thread, at, author, body) VALUES (?,?,'note',?)", (thread, now, body))

    def manage(self, thread, action, now):
        """close, delete, block (which closes too) or unblock."""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            client = self._by_id(db, thread)["client"]
            if action in ("close", "block"):
                self._close(db, thread, "human", now)
            if action == "delete":
                self._delete(db, thread)
            elif action in ("block", "unblock"):
                db.execute("DELETE FROM blocked WHERE client=?", (client,))
                if action == "block":
                    db.execute("INSERT INTO blocked(client, until) VALUES (?,?)", (client, now + BLOCK_S))

    def counts(self):
        with closing(self.connect()) as db, db:
            return dict.fromkeys(STATES, 0) | dict(tuple(r) for r in db.execute("SELECT state, COUNT(*) FROM threads GROUP BY state").fetchall())

    def inbox(self, now):
        with closing(self.connect()) as db, db:
            rows = []
            for state, order, limit in (("waiting", "waiting, id", OPEN_ALL * 2), ("answered", "updated DESC, id", OPEN_ALL * 2),
                                        ("closed", "closed DESC, id", CLOSED_LISTED)):
                rows += db.execute("SELECT t.id, t.category, t.state, t.lang, t.created, t.updated, t.waiting, t.contact<>'',"
                                   " (SELECT COUNT(*) FROM messages m WHERE m.thread=t.id AND m.author<>'note'),"
                                   " (SELECT substr(body, 1, 140) FROM messages WHERE id=(SELECT MAX(id) FROM messages m WHERE m.thread=t.id AND m.author='visitor'))"
                                   f" FROM threads t WHERE t.state=? ORDER BY {order} LIMIT ?", (state, limit)).fetchall()
            owners = [r[0] for r in db.execute("SELECT endpoint FROM owners").fetchall()]
        threads = [dict(zip(("id", "category", "state", "lang", "created", "updated", "waiting", "contact", "messages", "preview"), row)) for row in rows]
        return {"threads": [{**t, "contact": bool(t["contact"])} for t in threads], "counts": self.counts(), "owners": owners,
                "answers": self.answers(), "typical_h": self.typical_h(now)}

    def typical_h(self, now):
        """The usual wait for a first reply, over 90 days; None while too few were answered to speak of one."""
        with closing(self.connect()) as db, db:
            waits = [row[0] for row in db.execute("SELECT answered-created FROM threads WHERE answered>?", (now - 90 * 86400,)).fetchall()]
        return round(median(waits) / 3600, 1) if len(waits) >= TYPICAL else None

    # --- known answers, notifications, retention ---

    def answers(self):
        with closing(self.connect()) as db, db:
            rows = db.execute("SELECT id, lang, question, answer, updated FROM answers ORDER BY id").fetchall()
        return [dict(zip(("id", "lang", "question", "answer", "updated"), row)) for row in rows]

    def learn(self, answer, lang, question, body, now):
        with closing(self.connect()) as db, db:
            if answer is None:
                db.execute("INSERT INTO answers(lang, question, answer, updated) VALUES (?,?,?,?)", (lang, question, body, now))
            elif not db.execute("UPDATE answers SET lang=?, question=?, answer=?, updated=? WHERE id=?", (lang, question, body, now, answer)).rowcount:
                raise Refused(404, "unknown", "Cette réponse n’existe plus")

    def forget(self, answer):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM answers WHERE id=?", (answer,))

    def owners(self):
        with closing(self.connect()) as db, db:
            return [row[0] for row in db.execute("SELECT credentials FROM owners").fetchall()]

    def owner(self, endpoint, credentials):
        """Keep, or with None drop, the subscription of one of the owner's browsers."""
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM owners WHERE endpoint=?", (endpoint,))
            if credentials:
                db.execute("INSERT INTO owners(endpoint, credentials) VALUES (?,?)", (endpoint, json.dumps(credentials)))

    def expired(self, credentials):
        """The push service no longer knows this subscription."""
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM owners WHERE credentials=?", (credentials,))
            db.execute("UPDATE threads SET push=NULL WHERE push=?", (credentials,))

    def age(self, now, days):
        """Close what has been silent for ``days``, delete what has been closed as long, forget old blocks and counts."""
        since = now - days * 86400
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT id FROM threads WHERE state='closed' AND closed<=?", (since,)).fetchall():
                self._delete(db, row[0])
            db.execute("UPDATE threads SET state='closed', closed=?, closed_by='time', waiting=NULL WHERE state<>'closed' AND updated<=?", (now, since))
            db.execute("DELETE FROM blocked WHERE until<=?", (now,))
            db.execute("DELETE FROM made WHERE at<=?", (now - 86400,))


class Support:
    def __init__(self, store, conf, key, snapshot, push=None):
        """``key``: the owner's secret, from which visitors get a keyed hash; ``push``: alerts.Push of this server."""
        self.store, self.conf, self.snapshot, self.push = store, conf, snapshot, push
        self.key = hashlib.sha256(b"bemesh-support-client-v1\0" + key.encode()).digest()
        self.assistant = None       # set by cli.cmd_api: known answers and drafts
        self.creations, self.writes, self.reads, self.pushes = RateLimiter(3), RateLimiter(10), RateLimiter(60), RateLimiter(6)

    def housekeeping(self):
        now = time.time()
        self.store.age(now, self.conf["retention_days"])
        for limiter in (self.creations, self.writes, self.reads):
            limiter.sweep(now)

    # --- notifications: never a word of the thread ---

    def _notify(self, credentials, payload):
        """In the background, so that no request waits for a push service."""
        def work():
            try:
                for one in credentials:
                    if self.push.send(json.loads(one), payload) == "expired":
                        self.store.expired(one)
            except Exception as exc:        # a notification lost costs less than the request it told of
                print(f"Support: notification failed ({type(exc).__name__})", file=sys.stderr, flush=True)
        if self.push is not None and credentials:
            Thread(target=work, daemon=True).start()

    def _tell_owner(self, what, category):
        if self.push is not None and not self.pushes.allow("owner"):
            self._notify(self.store.owners(), {"title": "Support", "body": f"{what} : {CATEGORIES[category]}", "tag": "support-admin",
                                               "view": "admin", "lang": "fr"})

    def file(self, message, lang):
        """A report made elsewhere on the site (images.py)."""
        self.store.report(message, lang, time.time())
        self._tell_owner("Signalement", "security")

    # --- visitors ---

    @staticmethod
    def is_route(path):
        path = path.rstrip("/")
        return path == API or path.startswith(API + "/")

    def serve(self, handler, path, head=False):
        headers = dict(HEADERS)
        try:
            data = self._serve(handler, path.rstrip("/")[len(API):])
            handler._respond(200, data, head, headers=headers)
            return
        except Refused as exc:
            status, code, message = exc.status, exc.code, str(exc)
            if exc.wait:
                headers["Retry-After"] = str(exc.wait)
        except APIError as exc:
            status, code, message = exc.status, "too_long" if exc.status == 413 else "invalid", str(exc)
        except database.errors():
            status, code, message = 503, "unavailable", "Storage unavailable"
        handler._respond(status, {"error": message, "code": code}, head, headers=headers)

    def _allow(self, limiter, client):
        wait = limiter.allow(client)
        if wait:
            raise Refused(429, "rate", "Too many requests", wait)

    def _shown(self, thread):
        closed = thread.pop("closed")
        return {**thread, "expires": closed and closed + self.conf["retention_days"] * 86400}

    def _serve(self, handler, part):
        now, address, method = time.time(), network(handler._client()), handler.command
        if part not in ("", "/thread", "/thread/close", "/thread/push"):
            raise Refused(404, "unknown", "Unknown endpoint")
        if method in ("GET", "HEAD"):
            self._allow(self.reads, address)
            if part == "":
                counts = self.store.counts()
                return {"typical_h": self.store.typical_h(now), "retention_days": self.conf["retention_days"],
                        "accepting": counts["waiting"] + counts["answered"] < OPEN_ALL}
            if part == "/thread":
                return self._shown(self.store.read(self._secret(handler)))
            raise Refused(405, "invalid", "Only POST is supported")
        if method != "POST" and (method, part) != ("DELETE", "/thread"):
            raise Refused(405, "invalid", "Method not supported")
        if not same_origin(handler):
            raise Refused(403, "origin")
        self._allow(self.creations if part == "" else self.writes, address)
        if method == "DELETE":
            self.store.delete(self._secret(handler))
            return {"ok": True}
        body = json_body(handler, MAX_BODY)
        client = hmac.digest(self.key, address.encode(), "sha256").hex()[:32]
        if part == "":
            values = self._request(body)
            thread, new = self.store.create(body["secret"], client, values, now)
            if new:
                self._tell_owner("Nouvelle demande", values["category"])
            return self._shown(thread)
        secret = self._secret(handler)
        if part == "/thread":
            self._only(body, {"text"})
            thread = self.store.write(secret, client, _text(body.get("text"), MESSAGE), now)
            self._tell_owner("Nouveau message", thread["category"])
        elif part == "/thread/close":
            self._only(body, set())
            thread = self.store.close(secret, now)
        elif body == {"off": True}:
            thread = self.store.notify(secret, None)
        elif self.push is None:
            raise Refused(503, "unavailable", "Notifications unavailable")
        else:
            thread = self.store.notify(secret, _subscription(body)[1])
        return self._shown(thread)

    @staticmethod
    def _only(body, keys):
        if set(body) - keys:
            raise Refused(400, "invalid")

    @staticmethod
    def _secret(handler):
        """In a header, never in an address: the log keeps the paths."""
        auth = handler.headers.get("Authorization", "")
        if not auth.startswith("Bearer ") or not SECRET.fullmatch(auth[7:]):
            raise Refused(404, "unknown", "Unknown request")
        return auth[7:]

    def _request(self, body):
        from .assistant.service import on_screen
        self._only(body, {"secret", "category", "message", "lang", "contact", "context", "transcript", "website"})
        if (body.get("website") or not isinstance(body.get("secret"), str) or not SECRET.fullmatch(body["secret"])     # website: no person sees that field
                or body.get("category") not in tuple(CATEGORIES) or body.get("lang") not in LANGS):
            raise Refused(400, "invalid")
        values = {"category": body["category"], "lang": body["lang"], "message": _text(body.get("message"), MESSAGE),
                  "contact": _text(body.get("contact", ""), CONTACT, line=True, empty=True), "transcript": _transcript(body.get("transcript", [])),
                  "context": {}}
        if body.get("context"):
            try:
                report = self.snapshot.read()
            except APIError:
                report = {}     # no analysis to look the repeater up in: the request matters more
            try:
                values["context"] = on_screen(body["context"], report)
            except ValueError:
                raise Refused(400, "invalid") from None
        return values

    # --- the owner, behind the authentication of /admin (compute/service.py) ---

    def admin(self, thread=None, body=None):
        now = time.time()
        if body is not None:
            thread = self._act(body, now)
            if isinstance(thread, dict):
                return thread
        if thread is not None:
            found = self.store.admin_thread(thread, now)
            relay = found["context"].get("relay")
            if relay:
                found["context"]["relay_name"] = self._name(relay)
            return found
        return {**self.store.inbox(now), "push_key": self.push and self.push.public_key, "draft": self.assistant is not None,
                "retention_days": self.conf["retention_days"], "categories": CATEGORIES, "now": now}

    def _name(self, ref):
        try:
            return next((n.get("name") for n in self.snapshot.read().get("nodes") or () if n["pk"].startswith(ref)), None)
        except APIError:
            return None

    @staticmethod
    def _id(body, key):
        if type(body.get(key)) is not int or not 0 < body[key] < 1 << 53:
            raise Refused(400, "invalid", "Identifiant invalide")
        return body[key]

    @staticmethod
    def _written(body, key, limit, minimum=1, line=False):
        """What the owner typed, refused in the page's words."""
        value = body.get(key)
        value = text(value, len(value), line=line).encode("utf-8", "ignore").decode() if isinstance(value, str) else ""
        if not minimum <= len(value) <= limit:
            raise Refused(400, "invalid", f"Écrivez entre {minimum} et {limit} caractères")
        return value

    def _act(self, body, now):
        """Do one action; returns the thread to show again, None for the list, or the answer itself."""
        action = body.get("action")
        if action in ("reply", "note", "close", "delete", "block", "unblock", "draft"):
            thread = self._id(body, "id")
            if action == "reply":
                if type(body.get("draft")) is not bool:      # never guessed: the visitor reads who wrote the answer
                    raise Refused(400, "invalid", "Rechargez la page : elle doit dire si la réponse part d’un brouillon par IA")
                credentials, lang = self.store.reply(thread, self._written(body, "text", REPLY), now, body["draft"])
                self._notify([credentials] if credentials else [], {"title": "BeMeshLink", "body": ANSWERED[lang], "tag": "support",
                                                                    "view": "support", "lang": lang})
            elif action == "note":
                self.store.note(thread, self._written(body, "text", REPLY), now)
            elif action == "draft":
                return self._draft(thread, now)
            else:
                self.store.manage(thread, action, now)
            return None if action == "delete" else thread
        if action in ("learn", "forget"):
            if action == "forget":
                self.store.forget(self._id(body, "answer"))
            else:
                question, answer = self._written(body, "question", QUESTION, 5, line=True), self._written(body, "text", ANSWER, 25)
                if body.get("lang") not in LANGS:
                    raise Refused(400, "invalid", "Langue inconnue")
                if PERSONAL.search(question) or PERSONAL.search(answer):
                    raise Refused(400, "personal", "Retirez l’adresse, le numéro ou la clé : une réponse connue est publique")
                self.store.learn(self._id(body, "answer") if body.get("answer") is not None else None, body["lang"], question, answer, now)
            if self.assistant is not None:
                self.assistant.learn(self.store.answers())
            return None
        if action in ("subscribe", "unsubscribe"):
            if not isinstance(body.get("subscription"), dict):
                raise Refused(400, "invalid", "Abonnement invalide")
            endpoint, credentials = _subscription(body["subscription"])
            self.store.owner(endpoint, credentials if action == "subscribe" else None)
            return None
        raise Refused(400, "invalid", "Action inconnue")

    def _draft(self, thread, now):
        """What the visitor wrote and what was answered, without the contact detail nor the notes. Only our labels
        start a line: a visitor cannot write a reply the owner never sent."""
        if self.assistant is None:
            raise Refused(503, "unavailable", "L’assistant n’est pas actif sur ce serveur")
        found = self.store.admin_thread(thread, now)
        said = "\n\n".join(("Visitor: " if m["from"] == "visitor" else "Reply already sent: ") + m["text"].replace("\n", "\n  ") for m in found["messages"] if m["from"] != "note")
        before = "\n\n".join(("Visitor: " if t["role"] == "user" else "Assistant: ") + t["text"].replace("\n", "\n  ") for t in found["transcript"])
        talk = said[-6000:] + (f"\n\nEarlier conversation with the assistant:\n{before}" if before else "")
        from .assistant.service import Refused as NoAnswer
        try:
            draft = self.assistant.draft(talk, found["category"], found["lang"])
        except NoAnswer as exc:
            raise Refused(503, exc.code, NO_DRAFT.get(exc.code, "Merle n’a pas répondu")) from None
        return {"draft": draft["text"], "model": draft["model"]}


def from_config(snapshot, path, cfg, push=None):
    """The requests behind ``serve --support-db``; None when they are turned off or nobody could answer them."""
    from .compute.service import admin_configured
    conf = settings(cfg)
    if conf["enabled"] is not True:
        return None
    if not admin_configured():
        print("Support disabled: /admin is not configured on this server, nobody could answer", file=sys.stderr, flush=True)
        return None
    return Support(Store(path), conf, environ["BEMESH_COMPUTE_ADMIN_SECRET"], snapshot, push)


def retention(path, cfg):
    """The hourly clean-up while the service is off or /admin is missing: what was promised to the visitors still
    holds. None when there is nothing to age; a database is never made for it."""
    if not database.exists(path):
        return None
    try:
        days = settings(cfg)["retention_days"]
    except ValueError:
        days = DEFAULTS["retention_days"]
    store = Store(path)
    return lambda: store.age(time.time(), days)
