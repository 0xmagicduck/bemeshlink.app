"""Requests to the people who run the site (serve --support-db): a visitor writes from the page /support, the owner
answers in /admin, or the team of AI agents answers alone where it is in service (team/).

No account: the visitor's browser makes a secret, sends it once, and shows it again to read the thread. Only its
SHA-256 is stored, there is no public identifier to guess, and every failed lookup gets the same answer. Without a
team no model writes here: the only way from a thread to Merle is the owner's click on "draft". With one, each
thread has a case (who has it) and steps (what was done with it, which its visitor reads); team/store.py moves them.
The threads live in a database of their own, read by neither the report, the API, MCP nor the exports.
docs/support.md is the owner's guide.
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
from urllib.parse import parse_qs, urlsplit

from . import database
from .alerts import _subscription
from .api import APIError, RateLimiter, json_body, network, same_origin
from .feedback import text

API = "/api/v1/support"
PAGE = "/support"
DEFAULTS = {"enabled": True, "retention_days": 90, "telegram": False,        # telegram: whether the owner's bot is told of the requests (telegram.py)
            "secretary": False}     # and whether the team answers there what the owner asks for themselves (team/secretary.py)
CATEGORIES = {"help": "Utiliser le site ou une radio", "data": "Données erronées", "privacy": "Vie privée ou juridique",
              "account": "Machine bénévole, clé ou accès", "security": "Sécurité", "other": "Autre ou sans sujet"}      # assistant/tools.py has the same keys
LANGS = ("fr", "nl", "en")
STATES = ("waiting", "answered", "closed")
SECRET = re.compile(r"[A-Za-z0-9_-]{43}")       # 32 random bytes in base64url
MAX_BODY = 49152
MESSAGE, CONTACT, REPLY, TURNS, QUESTION, ANSWER = 2000, 120, 4000, 12, 200, 1500       # characters, TURNS excepted
OPEN, DAILY = 3, 5                  # threads of one network: open, and made in 24 h
OPEN_ALL, DAILY_ALL = 200, 100      # and of the whole site
REPORTS = "site-reports"            # the client of the thread that gathers the reports made elsewhere on the site
BY_MAIL = "mail-"                   # begins the client of what came by mail (team/mail.py)
IN_A_ROW, IN_ALL = 10, 100          # visitor messages of a thread: without a reply, and in all
BLOCK_S = 30 * 86400
CLOSED_LISTED = 50
NO_DRAFT = {"budget": "Le budget de Merle est épuisé", "paused": "Merle est en pause", "busy": "Merle répond déjà à trop de questions"}
TYPICAL = 5                         # answered threads below which no typical delay is shown
SAY = 160                           # characters of what an agent says in a step
TITLE, PREVIEW = 60, 140            # characters of the first words of a request, its title when no subject was chosen; of a message in the owner's list
ABOUT = 10                          # seconds the figures that every open page asks for are kept
HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
ANSWERED = {"fr": "Une personne a répondu à votre demande.", "nl": "Iemand heeft je aanvraag beantwoord.", "en": "Someone answered your request."}
ANSWERED_BY_TEAM = {"fr": "L’équipe de support IA a répondu à votre demande.", "nl": "Het AI-supportteam heeft je aanvraag beantwoord.",
                    "en": "The AI support team answered your request."}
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
# the team's part (team/store.py). An image rolled back deletes threads without knowing these tables: hence the cascades.
# cases: stage new, work, waiting (until due), person or done; tries: times taken up since it came; answers: by the team; why: of a case
# that waits or that the person has. Each thread has its own from the start (Store._create); one without, from before the team or from an image
# rolled back, was written to a person and stays the owner's.
# letters: who wrote a request that came by mail; message_id and refs: of the last letter received, which the next one answers.
# mail_in: every message looked at, support or not (then without a thread). key: hash of its sender and Message-ID; at: the "now" given to
# Store._create or _write with it, by which adopt() knows that a message came by mail; filed: moved to the team's folder.
# mail_state: how far INBOX was read, by address of the mailbox; at: when it was last looked at.
# mail_out: state queued, sending, sent, failed or unsure; cause: what it carries, UNIQUE so that it leaves once ("<thread>:ack",
# "<thread>:<message>": alone, a message's number may be given again); client: keyed hash of rcpt, for the limits; copied: in the folder;
# raw: the letter, empty once it is over, and in a queued one that was asked for while there was no mailbox to write it.
# Of a deleted thread there stay its rows of mail_in and mail_out, without text nor address: a thread number that is in threads
# no more means "remove these messages from the mailbox, then this row".
SCHEMA += """
CREATE TABLE IF NOT EXISTS cases (
    thread INTEGER NOT NULL UNIQUE REFERENCES threads(id) ON DELETE CASCADE, stage TEXT NOT NULL, due REAL NOT NULL,
    tries INTEGER NOT NULL DEFAULT 0, answers INTEGER NOT NULL DEFAULT 0, why TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS steps (
    id INTEGER PRIMARY KEY, thread INTEGER NOT NULL REFERENCES threads(id) ON DELETE CASCADE, at REAL NOT NULL,
    agent TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS steps_thread ON steps(thread, id);
CREATE TABLE IF NOT EXISTS letters (
    thread INTEGER NOT NULL UNIQUE REFERENCES threads(id) ON DELETE CASCADE, key TEXT NOT NULL, address TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL DEFAULT '', message_id TEXT NOT NULL DEFAULT '', refs TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS mail_in (
    key TEXT PRIMARY KEY, at REAL NOT NULL, uidvalidity INTEGER NOT NULL, uid INTEGER NOT NULL, thread INTEGER,
    message_id TEXT NOT NULL DEFAULT '', refs TEXT NOT NULL DEFAULT '', verdict TEXT NOT NULL DEFAULT '', filed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS mail_in_thread ON mail_in(thread);
CREATE TABLE IF NOT EXISTS mail_out (
    id INTEGER PRIMARY KEY, thread INTEGER NOT NULL, cause TEXT NOT NULL UNIQUE, message_id TEXT NOT NULL UNIQUE,
    rcpt TEXT NOT NULL, client TEXT NOT NULL DEFAULT '', raw TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
    tries INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL, at REAL NOT NULL, error TEXT NOT NULL DEFAULT '', copied INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS mail_out_thread ON mail_out(thread);
CREATE TABLE IF NOT EXISTS mail_state (address TEXT PRIMARY KEY, uidvalidity INTEGER NOT NULL, uid INTEGER NOT NULL, at REAL NOT NULL);
INSERT INTO cases(thread, stage, due) SELECT id, 'person', 0 FROM threads WHERE id NOT IN (SELECT thread FROM cases) ON CONFLICT(thread) DO NOTHING;
"""
# the telephone's part (team/phone.py), where a case has one more stage, "call": its caller is on the line. No number is in clear: the keys and
# the clients are keyed hashes. calls: state menu, notice, talk or done; what was said (words) is emptied when it is done; recall: of the
# 10-digit number that reads the answer, kept as long as its request, without anything of the call (Store.age). phone_consents: that key 1 was
# pressed, on which notice; nothing in it leads to a person.
SCHEMA += """
CREATE TABLE IF NOT EXISTS phone_codes (code TEXT PRIMARY KEY, secret TEXT NOT NULL, client TEXT NOT NULL, lang TEXT NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS calls (
    call TEXT PRIMARY KEY, at REAL NOT NULL, client TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'menu', lang TEXT NOT NULL DEFAULT '',
    thread INTEGER REFERENCES threads(id) ON DELETE SET NULL, tries INTEGER NOT NULL DEFAULT 0, consent TEXT, talked REAL,
    seconds INTEGER NOT NULL DEFAULT 0, turns INTEGER NOT NULL DEFAULT 0, agent TEXT NOT NULL DEFAULT 'lotte', words TEXT NOT NULL DEFAULT '{}', recall TEXT
);
CREATE INDEX IF NOT EXISTS calls_thread ON calls(thread);
CREATE TABLE IF NOT EXISTS phone_consents (id TEXT PRIMARY KEY, at REAL NOT NULL, lang TEXT NOT NULL, key TEXT NOT NULL, notice TEXT NOT NULL);
"""
# the owner's bot (telegram.py). telegram: one row for each bot, by its number: how far its updates were read (seen, and when), the account linked to it
# (chat) and whether it wants no sound (away), the hash of the code that links another one. telegram_out: what the bot wrote or has to, by kind: ask (a
# request, told up to the message upto and the step), reply (the owner's answer upto, repeated), theirs (the owner's own message, to delete when it is due), say
# and notice (words, only ours; a notice about a thread stays with it). number: of the message at Telegram, none until it is there; filled: 1 once it has its text, 2 once it is written without a
# word of the request, 0 to be written. As in mail_out, a thread that is in threads no more means "erase that message, then this row", also after an
# image that does not know this table: hence no reference.
SCHEMA += """
CREATE TABLE IF NOT EXISTS telegram (
    bot TEXT PRIMARY KEY, seen INTEGER NOT NULL DEFAULT 0, seen_at REAL NOT NULL DEFAULT 0, chat INTEGER, away INTEGER NOT NULL DEFAULT 0, code TEXT, expires REAL
);
CREATE TABLE IF NOT EXISTS telegram_out (
    id INTEGER PRIMARY KEY AUTOINCREMENT, bot TEXT NOT NULL, chat INTEGER NOT NULL, kind TEXT NOT NULL, thread INTEGER, number INTEGER, at REAL NOT NULL,
    since INTEGER NOT NULL DEFAULT 0, upto INTEGER NOT NULL DEFAULT 0, step INTEGER NOT NULL DEFAULT 0, filled INTEGER NOT NULL DEFAULT 0,
    words TEXT NOT NULL DEFAULT '', due REAL NOT NULL DEFAULT 0, tries INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS telegram_out_thread ON telegram_out(thread);
"""
# the publisher's appointments (team/google.py): state held (in the calendar, its answer has still to leave), booked, or gone, to be taken out of the
# calendar. As in mail_out, a thread that is in threads no more means the same as gone: hence no reference.
SCHEMA += """
CREATE TABLE IF NOT EXISTS appointments (
    event TEXT PRIMARY KEY, thread INTEGER NOT NULL, start REAL NOT NULL, stop REAL NOT NULL, at REAL NOT NULL, state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS appointments_thread ON appointments(thread);
"""
# what the owner and the secretariat say to each other in Telegram (team/secretary.py), by kind: ask (the owner's message; state new until it is answered), say
# (the answer), act (what waits for the owner's press: words, its title; payload, exactly what was shown, emptied once it is over; state new, shown until due,
# go once pressed, doing from before the effect, then done, failed, unsure, cancelled, expired or replaced; result, how it ended) and remind (words, to say when
# it is due; then it is a say). number: of the message at Telegram, 0 for one that it refused.
SCHEMA += """
CREATE TABLE IF NOT EXISTS desk (
    id INTEGER PRIMARY KEY AUTOINCREMENT, bot TEXT NOT NULL, chat INTEGER NOT NULL, kind TEXT NOT NULL, at REAL NOT NULL, words TEXT NOT NULL DEFAULT '', number INTEGER,
    state TEXT NOT NULL DEFAULT '', due REAL NOT NULL DEFAULT 0, payload TEXT NOT NULL DEFAULT '', result TEXT NOT NULL DEFAULT ''
);
"""
CALLS_KEPT, CONSENTS_KEPT = 35 * 86400, 5 * 365.25 * 86400
DESK_KEPT = 7 * 86400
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
    for name in ("telegram", "secretary"):
        if type(conf[name]) is not bool:
            raise ValueError(f"support.{name} must be true or false")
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


def _words(body, limit):
    """The first words of a text, on one line. What a blank line sets apart without a full stop, as the subject of a letter, stays apart."""
    words = " ".join(re.sub(r"(?<=\w)[^\S\n]*\n\s*\n\s*", " · ", body).split())
    return words if len(words) <= limit else (words[:limit].rpartition(" ")[0] or words[:limit]).rstrip(" ,;:·") + "…"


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
    book = None         # team/store.py: Book, where a team works
    tell = None         # Support._tell, called by Book once a case is on hold for the person ("hold") or answered ("answer")

    @property
    def settled(self):
        """The two states OPEN and OPEN_ALL do not count. The owner closes what is over; nobody does after a team, whose answered
        threads would soon leave no room for new ones."""
        return ("closed", "answered" if self.book else "closed")

    def __init__(self, path):
        self.path = Path(path)
        self.schema = database.schema_for(path)
        self.pool = self.schema and database.Pool(self.schema)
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
        return self.pool.connect() if self.schema else sqlite3.connect(self.path, timeout=10)

    # --- one thread ---

    @staticmethod
    def _messages(db, thread, notes=False):
        """``from``: visitor, human or note, or agent, with its name in ``agent``; ``ai``: a person's, from an AI draft."""
        rows = db.execute("SELECT id, author, at, body, ai FROM messages WHERE thread=? AND (author<>'note' OR ?=1) ORDER BY id",
                          (thread, int(notes))).fetchall()
        out = []
        for message, author, at, body, ai in rows:
            author, _, agent = author.partition(":")
            out.append({"id": message, "from": author, "at": at, "text": body, **({"agent": agent} if agent else {}), **({"ai": True} if ai else {})})
        return out

    @staticmethod
    def _step(db, thread, agent, action, now, **detail):
        """Add a step to a thread's story, and give it as the visitor reads it; ``say`` is cut to 160 characters."""
        if detail.get("say"):
            say = text(detail["say"], len(detail["say"]), line=True).encode("utf-8", "ignore").decode()
            detail["say"] = say if len(say) <= SAY else say[:SAY - 1] + "…"
        detail = {key: value for key, value in detail.items() if value}
        step = database.inserted_id(db, "INSERT INTO steps(thread, at, agent, action, detail) VALUES (?,?,?,?,?)",
                                    (thread, now, agent, action, json.dumps(detail, ensure_ascii=False)))
        return {"id": step, "at": now, "agent": agent, "action": action, **detail}

    @staticmethod
    def _steps(db, thread, after=0):
        rows = db.execute("SELECT id, at, agent, action, detail FROM steps WHERE thread=? AND id>? ORDER BY id", (thread, after)).fetchall()
        return [{**dict(zip(("id", "at", "agent", "action"), row)), **json.loads(row[4])} for row in rows]

    def _stage(self, state, client, case):
        """Who has a request: the ``team``, a ``person``, or nobody any more (``done``). ``case``: the stage of its case, if any."""
        if state == "closed" or (state, case) == ("answered", "done"):
            return "done"
        return "team" if self.book and client != REPORTS and case not in (None, "person") else "person"

    def _story(self, db, thread):
        """How far a request is, for its visitor and for the owner."""
        case, = db.execute("SELECT stage FROM cases WHERE thread=?", (thread["id"],)).fetchone() or (None,)
        return {"stage": self._stage(thread["state"], thread["client"], case), "steps": self._steps(db, thread["id"])}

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
        messages = self._messages(db, thread["id"])
        return {**out, **self._story(db, thread), "notify": thread["push"] is not None, "title": _words(messages[0]["text"], TITLE), "messages": messages,
                "sent": {"contact": thread["contact"], "context": json.loads(thread["context"]), "transcript": json.loads(thread["transcript"])}}

    @staticmethod
    def _refuse_blocked(db, client, now):
        if db.execute("SELECT 1 FROM blocked WHERE client=? AND until>?", (client, now)).fetchone():
            raise Refused(403, "blocked")

    def read(self, secret):
        with closing(self.connect()) as db, db:
            return self._seen(db, self._by_secret(db, secret))

    def number(self, secret):
        """The number of a thread, for the server's own use: its visitor never sees it."""
        with closing(self.connect()) as db, db:
            return self._by_secret(db, secret)["id"]

    def create(self, secret, client, values, now):
        """(thread, whether it is new). The same secret sent twice, after a lost answer, is the same thread."""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            thread, new = self._create(db, secret, client, values, now)
            return self._seen(db, self._by_id(db, thread)), new

    def _create(self, db, secret, client, values, now):
        """The same in the caller's transaction (team/mail.py): (number of the thread, whether it is new). Its case is written with it: the team's
        when it came by mail or from a page that showed the team (``values["team"]``), else the owner's, whom its visitor wrote to. The letters
        have half of the room, counted apart: one person has as many addresses as they like, and must not close the page with them."""
        digest = hashlib.sha256(secret.encode()).hexdigest()
        if row := db.execute("SELECT id FROM threads WHERE secret=?", (digest,)).fetchone():
            return row[0], False
        self._refuse_blocked(db, client, now)
        day, by_mail = now - 86400, client.startswith(BY_MAIL)
        mine, mine_today, all_today = db.execute(
            "SELECT (SELECT COUNT(*) FROM threads WHERE client=? AND state NOT IN (?,?)), (SELECT COUNT(*) FROM made WHERE client=? AND at>?),"
            f" (SELECT COUNT(*) FROM made WHERE client {'LIKE' if by_mail else 'NOT LIKE'} ? AND at>?)",
            (client, *self.settled, client, day, BY_MAIL + "%", day)).fetchone()
        if mine >= OPEN or mine_today >= DAILY:
            raise Refused(429, "too_many")
        if self._open(db, by_mail) >= OPEN_ALL // (1 + by_mail) or all_today >= DAILY_ALL // (1 + by_mail):
            raise Refused(503, "full")
        thread = database.inserted_id(
            db, "INSERT INTO threads(secret, client, lang, category, contact, context, transcript, created, updated, waiting)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (digest, client, values["lang"], values["category"], values["contact"], json.dumps(values["context"]),
             json.dumps(values["transcript"], ensure_ascii=False), now, now, now))
        db.execute("INSERT INTO messages(thread, at, author, body) VALUES (?,?,'visitor',?)", (thread, now, values["message"]))
        db.execute("INSERT INTO made(client, at) VALUES (?,?)", (client, now))     # counted even once deleted
        db.execute("INSERT INTO cases(thread, stage, due) VALUES (?,?,0)", (thread, "done" if self.book and (by_mail or values.get("team")) else "person"))
        return thread, True

    def _open(self, db, by_mail=False):
        """How many requests wait for the site, or by mail."""
        return db.execute(f"SELECT COUNT(*) FROM threads WHERE client {'LIKE' if by_mail else 'NOT LIKE'} ? AND state NOT IN (?,?)", (BY_MAIL + "%", *self.settled)).fetchone()[0]

    def accepting(self):
        """Whether the site takes a new request."""
        with closing(self.connect()) as db, db:
            return self._open(db) < OPEN_ALL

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
            self._write(db, thread, client, body, now)
            return self._seen(db, self._by_id(db, thread["id"]))

    def _write(self, db, thread, client, body, now):
        """The same in the caller's transaction (team/mail.py). ``thread``: from _by_id or _by_secret."""
        self._refuse_blocked(db, client, now)
        if thread["state"] == "closed":
            raise Refused(409, "closed")
        total, row = db.execute(
            "SELECT COUNT(*), COALESCE(SUM(CASE WHEN id > (SELECT COALESCE(MAX(id), 0) FROM messages WHERE thread=?"
            " AND author NOT IN ('visitor', 'note')) THEN 1 ELSE 0 END), 0) FROM messages WHERE thread=? AND author='visitor'",
            (thread["id"], thread["id"])).fetchone()
        if total >= IN_ALL or row >= IN_A_ROW:
            raise Refused(429, "too_many")
        db.execute("INSERT INTO messages(thread, at, author, body) VALUES (?,?,'visitor',?)", (thread["id"], now, body))
        db.execute("UPDATE threads SET state='waiting', waiting=COALESCE(waiting, ?), updated=? WHERE id=?", (now, now, thread["id"]))
        if not self.book:
            self._take(db, thread["id"])        # its page says that a person answers

    def _close(self, db, thread, by, now, agent="lotte"):
        """``by``: visitor, human, agent or time; ``agent``: who files the letter, unless it is the owner."""
        if db.execute("UPDATE threads SET state='closed', closed=?, closed_by=?, waiting=NULL, updated=? WHERE id=? AND state<>'closed'",
                      (now, by, now, thread)).rowcount:
            db.execute("UPDATE cases SET stage='done' WHERE thread=?", (thread,))
            if self._begun(db, thread):
                self._step(db, thread, "owner" if by == "human" else agent, "close", now)

    @staticmethod
    def _delete(db, thread):
        for table in ("steps", "cases", "letters", "messages"):
            db.execute(f"DELETE FROM {table} WHERE thread=?", (thread,))
        db.execute("DELETE FROM mail_out WHERE thread=? AND state='queued'", (thread,))      # nobody waits for it any more
        db.execute("UPDATE mail_out SET raw='', rcpt='' WHERE thread=?", (thread,))
        db.execute("UPDATE calls SET thread=NULL, recall=NULL, words='{}' WHERE thread=?", (thread,))
        db.execute("DELETE FROM threads WHERE id=?", (thread,))

    @staticmethod
    def _begun(db, thread):
        """Whether the thread has a story: one that the team never saw gets no steps."""
        return db.execute("SELECT 1 FROM steps WHERE thread=? LIMIT 1", (thread,)).fetchone() is not None

    def _carry(self, db, thread, message, kind, now):
        """Queue the letter that carries a message (``kind``: agent or human) to a person who wrote by mail. Whether there is one. While the
        mailbox is off it is a row without a text, which team/mail.py writes and sends once the mailbox is back."""
        letter = db.execute("SELECT address, key FROM letters WHERE thread=?", (thread,)).fetchone()
        if not letter:
            return False
        if postman := self.book and self.book.postman:
            postman.queue(db, thread, message, kind, now)
        else:
            cause = f"{thread}:{message}"
            db.execute("INSERT INTO mail_out(thread, cause, message_id, rcpt, client, raw, due, at) VALUES (?,?,?,?,?,'',?,?) ON CONFLICT(cause) DO NOTHING",
                       (thread, cause, cause, *letter, now, now))
        return True

    def _send(self, db, thread, message, agent, now, say=None):
        """An answer leaves. On the site it is there at once; of a letter, team/mail.py writes ``sent`` once the mail server took it."""
        by = "mail" if self._carry(db, thread, message, "human" if agent == "owner" else "agent", now) else "site"
        if self._begun(db, thread):
            self._step(db, thread, agent, "send", now, by=by, say=say)
            if by == "site":
                self._step(db, thread, agent, "sent", now, by=by)

    @staticmethod
    def _take(db, thread):
        """The thread is the person's, until Book.give."""
        db.execute("INSERT INTO cases(thread, stage, due) VALUES (?, 'person', 0)"
                   " ON CONFLICT(thread) DO UPDATE SET stage='person', why=''", (thread,))

    def close(self, secret, now):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            thread = self._by_secret(db, secret)["id"]
            self._close(db, thread, "visitor", now)
            return self._seen(db, self._by_id(db, thread))

    def delete(self, secret):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            thread = self._by_secret(db, secret)["id"]
            self._delete(db, thread)
            return thread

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
            messages = self._messages(db, thread, True)
            return {**{key: value for key, value in found.items() if key not in ("secret", "client", "push")}, **self._story(db, found),
                    "context": json.loads(found["context"]), "transcript": json.loads(found["transcript"]),
                    "title": _words(messages[0]["text"], TITLE), "messages": messages, "blocked": blocked is not None}

    def reply(self, thread, body, now, ai=False):
        """The visitor's push subscription and language, to tell them; a reply opens a closed thread again. One writer at
        a time, as everywhere a thread is read then written: its visitor may be deleting it. ``ai``: written from a
        draft of the assistant, which the visitor is told. What the team was writing meanwhile is not sent."""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return self._reply(db, thread, body, now, ai)[1:]

    def _reply(self, db, thread, body, now, ai=False):
        """The same in the caller's transaction (telegram.py): (number of the message, push subscription, language)."""
        found = self._by_id(db, thread)
        message = database.inserted_id(db, "INSERT INTO messages(thread, at, author, body, ai) VALUES (?,?,'human',?,?)", (thread, now, body, int(ai)))
        db.execute("UPDATE threads SET state='answered', waiting=NULL, answered=COALESCE(answered, ?), closed=NULL, closed_by=NULL,"
                   " updated=? WHERE id=?", (now, now, thread))
        self._take(db, thread)
        self._send(db, thread, message, "owner", now)
        return message, found["push"], found["lang"]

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
                if action == "block" and client:        # empty: its fingerprint has gone (age)
                    db.execute("INSERT INTO blocked(client, until) VALUES (?,?)", (client, now + BLOCK_S))

    def counts(self):
        with closing(self.connect()) as db, db:
            return dict.fromkeys(STATES, 0) | dict(tuple(r) for r in db.execute("SELECT state, COUNT(*) FROM threads GROUP BY state").fetchall())

    def inbox(self, now):
        """What waits for the person comes first, with ``why`` the team left it."""
        with closing(self.connect()) as db, db:
            rows = []
            for state, order, limit in (("waiting", "waiting, id", OPEN_ALL * 2), ("answered", "updated DESC, id", OPEN_ALL * 2),
                                        ("closed", "closed DESC, id", CLOSED_LISTED)):
                rows += db.execute("SELECT t.id, t.category, t.state, t.lang, t.created, t.updated, t.waiting, t.contact<>'',"
                                   " (SELECT COUNT(*) FROM messages m WHERE m.thread=t.id AND m.author<>'note'),"
                                   " (SELECT substr(body, 1, 200) FROM messages WHERE id=(SELECT MAX(id) FROM messages m WHERE m.thread=t.id AND m.author='visitor')),"
                                   " (SELECT substr(body, 1, 200) FROM messages WHERE id=(SELECT MIN(id) FROM messages m WHERE m.thread=t.id)),"
                                   " t.client, c.stage, c.why"
                                   f" FROM threads t LEFT JOIN cases c ON c.thread=t.id WHERE t.state=? ORDER BY {order} LIMIT ?", (state, limit)).fetchall()
            owners = [r[0] for r in db.execute("SELECT endpoint FROM owners").fetchall()]
        threads = []
        for *row, preview, first, client, case, why in rows:
            thread = {**dict(zip(("id", "category", "state", "lang", "created", "updated", "waiting", "contact", "messages"), row)),
                      "preview": _words(preview, PREVIEW), "title": _words(first, PREVIEW)}
            stage = self._stage(thread["state"], client, case)
            threads.append({**thread, "contact": bool(thread["contact"]), "stage": stage, "why": stage == "person" and why or None})
        threads.sort(key=lambda t: (STATES.index(t["state"]), t["state"] == "waiting" and t["stage"] != "person"))
        return {"threads": threads, "counts": self.counts(), "owners": owners,
                "answers": self.answers(), "typical_h": self.typical_h(now)}

    def typical_h(self, now):
        """The usual wait for a person's first reply, over 90 days; None while too few were answered to speak of one. The team's
        answers are not in it (``answered`` is a person's), nor the requests it had answered before the person did."""
        with closing(self.connect()) as db, db:
            waits = [row[0] for row in db.execute("SELECT t.answered-t.created FROM threads t LEFT JOIN cases c ON c.thread=t.id"
                                                  " WHERE t.answered>? AND COALESCE(c.answers, 0)=0", (now - 90 * 86400,)).fetchall()]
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
            for row in db.execute("SELECT id FROM threads WHERE state<>'closed' AND updated<=?", (since,)).fetchall():
                self._close(db, row[0], "time", now)
            # what was not support left only a hash: kept a week at least, in which the mailbox may be read again from its start
            db.execute("DELETE FROM mail_in WHERE thread IS NULL AND at<=?", (min(since, now - 7 * 86400),))
            db.execute("DELETE FROM blocked WHERE until<=?", (now,))
            db.execute("DELETE FROM made WHERE at<=?", (now - 86400,))
            db.execute("DELETE FROM phone_codes WHERE expires<=?", (now,))
            old = (now - CALLS_KEPT,)       # the fingerprint of a telephone number goes then, wherever its call put it
            db.execute("UPDATE threads SET client='' WHERE EXISTS (SELECT 1 FROM calls WHERE calls.thread=threads.id AND calls.client=threads.client AND calls.at<=?)", old)
            db.execute("DELETE FROM blocked WHERE client IN (SELECT client FROM calls GROUP BY client HAVING MAX(at)<=?)", old)
            db.execute("DELETE FROM calls WHERE at<=? AND (recall IS NULL OR thread IS NULL)", old)
            # the hash of the file number still reads the answer: of the call itself nothing stays, nor what leads to it or to its consent
            db.execute("UPDATE calls SET call=recall, at=0, client='', lang='', tries=0, consent=NULL, talked=NULL, seconds=0, turns=0, agent='' WHERE at<=?", old)
            db.execute("DELETE FROM phone_consents WHERE at<=?", (now - CONSENTS_KEPT,))
            db.execute("DELETE FROM desk WHERE at<=? AND kind<>'remind' OR kind='remind' AND due<=?", (now - DESK_KEPT,) * 2)
            # what the secretariat ends itself in half an hour, unless it was switched off
            db.execute("UPDATE desk SET state='expired', payload='' WHERE kind='act' AND state IN ('new', 'shown') AND at<=?", (now - 86400,))


class Support:
    def __init__(self, store, conf, key, snapshot, push=None, cfg=None, brand="BeMeshLink"):
        """``key``: the owner's secret, from which visitors get a keyed hash; ``push``: alerts.Push of this server; ``cfg`` and
        ``brand``: of the site, for its page."""
        from .render import render_support
        self.store, self.conf, self.snapshot, self.push = store, conf, snapshot, push
        self.key = hashlib.sha256(b"bemesh-support-client-v1\0" + key.encode()).digest()
        self.pages = {lang: render_support(lang, cfg, brand).encode() for lang in LANGS}
        self.assistant = None       # set by cli.cmd_api: known answers and drafts
        self.team = None            # and team/office.py: Team, which answers alone
        self.telegram = None        # and telegram.py: Bot, by which the owner reads and answers from Telegram
        store.tell = self._tell
        self.about = float("-inf"), None        # when it was read, and what _about() gives of it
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

    def tell_owner(self, what, category=None, thread=None):
        subject = f" : {CATEGORIES[category]}" if category else ""
        if self.telegram is not None:
            self.telegram.heard(what, what + (f", demande n° {thread}" if thread else "") + subject, thread)
        if self.push is not None and not self.pushes.allow("owner" if category else what):      # requests in number do not hide a notice
            self._notify(self.store.owners(), {"title": "Support", "body": what + subject, "tag": "support-admin", "view": "admin", "lang": "fr"})

    def _tell_visitor(self, credentials, lang, words):
        self._notify([credentials] if credentials else [], {"title": "BeMeshLink", "body": words[lang], "tag": "support", "view": "support", "lang": lang})

    def _tell(self, what, thread):
        """From the team (team/store.py), once it is written: a request is on hold for the person, or answered."""
        if what == "hold":
            self.tell_owner("Demande pour vous", thread["category"])
        else:
            self._tell_visitor(thread["push"], thread["lang"], ANSWERED_BY_TEAM)

    def _moved(self, thread):
        """Something was written, closed or deleted in this thread outside the team: it looks, and so do the pages that follow it, and the owner's bot."""
        if self.team is not None:
            self.team.arrived(thread)
        if self.telegram is not None:
            self.telegram.bell.set()

    def _arrived(self, secret, thread, what):
        """The team takes what a visitor wrote; the owner is told when it is theirs, or while the team is not open."""
        if self.team is None or thread["stage"] == "person" or not self.team.presence()["open"]:
            self.tell_owner(what, thread["category"])
        if self.team is not None:
            self.team.arrived(self.store.number(secret))

    def file(self, message, lang):
        """A report made elsewhere on the site (images.py)."""
        self.store.report(message, lang, time.time())
        self.tell_owner("Signalement", "security")

    # --- visitors ---

    @staticmethod
    def is_route(path):
        path = path.rstrip("/")
        return path in (API, PAGE) or path.startswith(API + "/")

    def _page(self, handler, head):
        from .images import PAGE_HEADERS
        if handler.command not in ("GET", "HEAD"):
            handler._respond(405, {"error": "Only GET and HEAD are supported"}, allow="GET, HEAD")
            return
        asked = parse_qs(urlsplit(handler.path).query).get("lang", [""])[0]
        spoken = [part.strip()[:2].lower() for part in (asked + "," + handler.headers.get("Accept-Language", "")).split(",")]
        page = self.pages[next((lang for lang in spoken if lang in self.pages), "fr")]
        handler._send(200, page, "text/html; charset=utf-8", head, headers={**PAGE_HEADERS, "X-Robots-Tag": "noindex"})

    def serve(self, handler, path, head=False):
        path, headers = path.rstrip("/"), dict(HEADERS)
        if path == PAGE:
            self._page(handler, head)
            return
        try:
            data = self._serve(handler, path[len(API):])
            if data is not None:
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

    def _about(self, now):
        """What every open page asks for every ten seconds: read once for all of them. Who asks meanwhile gets the figures of before."""
        at, about = self.about
        if about is None or time.monotonic() - at >= ABOUT:
            self.about = time.monotonic(), about
            about = {"typical_h": self.store.typical_h(now), "retention_days": self.conf["retention_days"], "accepting": self.store.accepting()}
            self.about = time.monotonic(), about
        return {**about, "team": self.team and self.team.presence()}

    def _serve(self, handler, part):
        now, address, method = time.time(), network(handler._client()), handler.command
        if part.startswith("/phone/call/"):     # its end is a secret, and the log keeps the paths, of a line that is closed too
            handler.path = f"{API}/phone/call/-?{urlsplit(handler.path).query}"
        phone = getattr(self.team, "phone", None)
        if phone and part.startswith("/phone/"):      # its suppliers: their own secrets, and one address for every caller
            phone.serve(handler, part[6:])
            return None
        if part not in ("", "/thread", "/thread/close", "/thread/push", "/thread/live", *(["/phone"] if phone else [])):
            raise Refused(404, "unknown", "Unknown endpoint")
        if method in ("GET", "HEAD"):
            if part == "":      # not counted: it costs less than the page, and a whole club may be behind one address
                return self._about(now)
            self._allow(self.reads, address)
            if part == "/thread":
                secret = self._secret(handler)
                if phone and phone.waits(secret, now):      # asked first: a code typed meanwhile has made its thread
                    raise Refused(404, "waiting", "The code of this call was not typed yet")
                return self._shown(self.store.read(secret))
            if part == "/thread/live" and method == "GET":
                self._live(handler)
                return None
            raise Refused(405, "invalid", "Only POST is supported")
        if part == "/thread/live" or method != "POST" and (method, part) != ("DELETE", "/thread"):
            raise Refused(405, "invalid", "Method not supported")
        if not same_origin(handler):
            raise Refused(403, "origin")
        self._allow(self.creations if part in ("", "/phone") else self.writes, address)
        if method == "DELETE":
            self._moved(self.store.delete(self._secret(handler)))
            return {"ok": True}
        body = json_body(handler, MAX_BODY)
        client = hmac.digest(self.key, address.encode(), "sha256").hex()[:32]
        if part == "":
            values = self._request(body)
            thread, new = self.store.create(body["secret"], client, values, now)
            if new:
                self._arrived(body["secret"], thread, "Nouvelle demande")
            return self._shown(thread)
        if part == "/phone":
            return phone.code(body, client, now)
        secret = self._secret(handler)
        if part == "/thread":
            self._only(body, {"text"})
            thread = self.store.write(secret, client, _text(body.get("text"), MESSAGE), now)
            self._arrived(secret, thread, "Nouveau message")
        elif part == "/thread/close":
            self._only(body, set())
            thread = self.store.close(secret, now)
            if self.team is not None:
                self._moved(self.store.number(secret))
        elif body == {"off": True}:
            thread = self.store.notify(secret, None)
        elif self.push is None:
            raise Refused(503, "unavailable", "Notifications unavailable")
        else:
            thread = self.store.notify(secret, _subscription(body)[1])
        return self._shown(thread)

    def _live(self, handler):
        """The steps of a thread as they are made. The team writes the whole answer, and once its headers are out also deals with
        whatever goes wrong: nothing here may add to a stream."""
        thread = self.store.number(self._secret(handler))
        after = parse_qs(urlsplit(handler.path).query).get("after", ["0"])[0]
        if not re.fullmatch("[0-9]{1,15}", after):
            raise Refused(400, "invalid")
        if self.team is None:
            raise Refused(503, "unavailable", "No team on this server")
        self.team.live(handler, thread, int(after))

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
        self._only(body, {"secret", "category", "message", "lang", "contact", "context", "transcript", "website", "team"})
        if (body.get("website") or not isinstance(body.get("secret"), str) or not SECRET.fullmatch(body["secret"])     # website: no person sees that field
                or body.get("category") not in tuple(CATEGORIES) or body.get("lang") not in LANGS or type(body.get("team", False)) is not bool):
            raise Refused(400, "invalid")
        values = {"category": body["category"], "lang": body["lang"], "message": _text(body.get("message"), MESSAGE),
                  "contact": _text(body.get("contact", ""), CONTACT, line=True, empty=True), "transcript": _transcript(body.get("transcript", [])),
                  "context": {}, "team": body.get("team", False)}       # whether the page said that the team answers: an old one still open says that a person does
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
                "team": self.team and self.team.admin(), "telegram": self.telegram and self.telegram.status(), "retention_days": self.conf["retention_days"], "categories": CATEGORIES, "now": now}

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
                self._tell_visitor(credentials, lang, ANSWERED)
            elif action == "note":
                self.store.note(thread, self._written(body, "text", REPLY), now)
            elif action == "draft":
                return self._draft(thread, now)
            else:
                self.store.manage(thread, action, now)
            if action != "note":
                self._moved(thread)
            return None if action == "delete" else thread
        if action in ("pause", "resume", "give", "take"):
            if self.team is None:
                raise Refused(503, "unavailable", "L’équipe n’est pas en service sur ce serveur")
            thread = self._id(body, "id") if action in ("give", "take") else None
            self.team.act(action, thread, now)
            return thread
        if action in ("telegram_link", "telegram_unlink"):
            if self.telegram is None:
                raise Refused(503, "unavailable", "Telegram n’est pas en service sur ce serveur")
            return self.telegram.link(now) if action == "telegram_link" else self.telegram.unlink()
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
        """What the visitor wrote and what was answered, without the contact detail nor the notes, scrubbed as for the team: the privacy page
        promises it. Only our labels start a line: a visitor cannot write a reply the owner never sent."""
        if self.assistant is None:
            raise Refused(503, "unavailable", "L’assistant n’est pas actif sur ce serveur")
        from .team.guard import scrub
        found = self.store.admin_thread(thread, now)
        said = "\n\n".join(("Visitor: " if m["from"] == "visitor" else "Reply already sent: ") + scrub(m["text"]).replace("\n", "\n  ") for m in found["messages"] if m["from"] != "note")
        before = "\n\n".join(("Visitor: " if t["role"] == "user" else "Assistant: ") + scrub(t["text"]).replace("\n", "\n  ") for t in found["transcript"])
        talk = said[-6000:] + (f"\n\nEarlier conversation with the assistant:\n{before}" if before else "")
        from .assistant.service import Refused as NoAnswer
        try:
            draft = self.assistant.draft(talk, found["category"], found["lang"])
        except NoAnswer as exc:
            raise Refused(503, exc.code, NO_DRAFT.get(exc.code, "Merle n’a pas répondu")) from None
        return {"draft": draft["text"], "model": draft["model"]}


def from_config(snapshot, path, cfg, push=None, brand="BeMeshLink"):
    """The requests behind ``serve --support-db``; None when they are turned off or nobody could answer them."""
    from .compute.service import admin_configured
    conf = settings(cfg)
    if conf["enabled"] is not True:
        return None
    if not admin_configured():
        print("Support disabled: /admin is not configured on this server, nobody could answer", file=sys.stderr, flush=True)
        return None
    return Support(Store(path), conf, environ["BEMESH_COMPUTE_ADMIN_SECRET"], snapshot, push, cfg, brand)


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
