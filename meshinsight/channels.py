"""MeshCore channel messages for the "channels" page (serve, config ``channels``): the group text packets of the
last days, still encrypted, read from the packet store. The browser holds the keys and decrypts
(frontend/src/lib/logic/channels.js); this server never does.

Everybody gets the same batch, all channels together: the request never says which channel somebody follows.
A packet leaves with its time of reception and its payload only, without its path nor who heard it. A message is
withdrawn by its reference, the packet hash (``channel withdraw``), and an author by the digest of a name the
publisher lists (``channels.hidden_names``), which the page applies to the public channels.
"""
from __future__ import annotations

import base64
import hashlib
import re
import time
import unicodedata
from contextlib import closing
from pathlib import Path
from threading import Lock
from uuid import uuid4

from . import database, decoder
from .api import APIError, LiveFeed, RateLimiter, network
from .config import check_channels
from .feedback import PAGE_HEADERS

API = "/api/v1/channels"
PAGES = {"fr": "/canaux", "nl": "/kanalen", "en": "/channels"}
HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"}
PT_GRP_TXT = 5
POLL_S = 10.0           # the store is read again at most this often, and only while a page asks
TAIL_S = 900.0          # how far back a usual reading looks
FULL_S = 300.0          # the whole window is compared this often: late arrivals, withdrawn messages
CHUNK = 500
BEHIND = 500             # a cursor older than this many messages costs as much as a whole window
REFERENCE = re.compile(r"[0-9a-f]{16}")


def name_digest(name: str) -> str:
    """The same as nameDigest in lib/logic/channels.js."""
    return hashlib.sha256(unicodedata.normalize("NFKC", name).strip().lower().encode("utf-8")).hexdigest()


def withdraw(path, references, private=None) -> int:
    """Forget the bytes of these messages for good (as Store.age_ciphertext does with age); returns how many were there.
    The row stays, so the same packet heard again is not stored with its bytes. ``private``: the private observers' database,
    whose receptions of these messages are deleted."""
    if any(not REFERENCE.fullmatch(r) for r in references):
        raise ValueError("a reference is 16 hexadecimal characters")
    from . import privacy
    with closing(privacy.connect(path)) as conn, conn:
        done = sum(conn.execute("UPDATE packets SET raw_hex='' WHERE hash=? AND payload_type=? AND raw_hex<>''",
                                (r, PT_GRP_TXT)).rowcount for r in references)
    if (own := privacy._open(private)) is not None:
        with closing(own), own:
            if privacy.has_table(own, "receptions"):
                for r in references:
                    own.execute("DELETE FROM receptions WHERE hash=? AND payload_type=?", (r, PT_GRP_TXT))
    return done


class Window:
    """The messages of the last days, in memory: {hash: (order of arrival here, time of reception, payload)}."""

    def __init__(self, path, days):
        self.path, self.span = Path(path), days * 86400.0
        self.lock, self.stream = Lock(), uuid4().hex[:12]
        self.held, self.top, self.read_at, self.full_at = {}, 0, float("-inf"), float("-inf")

    def _refresh(self, now):
        full = now - self.full_at >= FULL_S
        since = now - (self.span if full else min(TAIL_S, self.span))
        with closing(LiveFeed(self.path)) as feed:
            seen = {r[0]: r[1] for r in feed.conn.execute(
                "SELECT hash, first_seen FROM packets WHERE first_seen >= ? AND payload_type = ? AND raw_hex <> '' AND payload_len BETWEEN 19 AND 184 ORDER BY first_seen",
                (since, PT_GRP_TXT)).fetchall()}
            fresh = [h for h in seen if h not in self.held]
            for k in range(0, len(fresh), CHUNK):
                part = fresh[k:k + CHUNK]
                raw = dict(tuple(r) for r in feed.conn.execute(
                    f"SELECT hash, raw_hex FROM packets WHERE hash IN ({','.join('?' * len(part))})", part).fetchall())
                for h in part:
                    try:
                        payload = decoder.decode(raw.get(h) or "").payload
                    except decoder.DecodeError:
                        continue
                    self.top += 1
                    self.held[h] = self.top, seen[h], base64.b64encode(payload).decode()
        oldest = now - self.span
        self.held = {h: row for h, row in self.held.items() if row[1] >= oldest and (not full or h in seen)}
        self.read_at = now
        if full:
            self.full_at = now

    def order(self, after):
        """Where the cursor ``after`` stands, None if this process did not give it."""
        stream, _, order = after.partition(".")
        return int(order) if stream == self.stream and order.isascii() and order.isdecimal() else None

    def items(self, now, since=0.0, after=""):
        """(cursor, [[time, payload], …]); a cursor of another process, or none, gives everything since ``since``."""
        with self.lock:
            if now - self.read_at >= POLL_S:
                try:
                    self._refresh(now)
                except database.errors():
                    if self.full_at > float("-inf"):       # the next requests get what is held, not a queue on a dead store
                        self.read_at = now
                    raise
            rows, top = list(self.held.values()), self.top
        order = self.order(after)
        if order is not None:
            rows = [row for row in rows if row[0] > order]
        else:
            rows = [row for row in rows if row[1] >= since]
        return f"{self.stream}.{top}", [[round(ts), payload] for _, ts, payload in sorted(rows)]


class Channels:
    def __init__(self, path, cfg, brand="BeMeshLink", origin=""):
        from .render import render_channels
        settings = cfg["channels"]
        check_channels(settings)
        self.days = float(settings["days"])
        self.hidden = sorted(map(name_digest, settings["hidden_names"]))
        self.window = Window(path, self.days)
        self.pages = {address: render_channels(lang, cfg, brand, origin).encode("utf-8") for lang, address in PAGES.items()}
        self.limiter = RateLimiter(60)

    def is_route(self, path):
        path = path.rstrip("/")
        return path == API or path in self.pages

    def serve(self, handler, path, head=False):
        path = path.rstrip("/")
        try:
            if handler.command not in ("GET", "HEAD"):
                raise APIError(405, "Only GET and HEAD are supported")
            if path in self.pages:
                handler._send(200, self.pages[path], "text/html; charset=utf-8", head, headers={**PAGE_HEADERS, "X-Robots-Tag": "noindex"})
                return
            from urllib.parse import parse_qs, urlsplit
            query = {k: v[-1] for k, v in parse_qs(urlsplit(handler.path).query, max_num_fields=4).items()}
            after, since = query.get("after", ""), query.get("since", "0")
            if query.keys() - {"after", "since"} or len(after) > 40 or not (since.isascii() and since.isdecimal() and len(since) <= 12):
                raise APIError(400, "channels takes since (Unix seconds) and after (a cursor)")
            order = self.window.order(after)
            recent = order is not None and self.window.top - order <= BEHIND
            if wait := self.limiter.allow(network(handler._client()), cost=1 if recent else 5):     # a whole window is heavy
                handler._respond(429, {"error": "Too many requests"}, head, headers={**HEADERS, "Retry-After": str(wait)})
                return
            cursor, items = self.window.items(time.time(), int(since), after)
            handler._respond(200, {"days": self.days, "cursor": cursor, "whole": order is None,
                                   "hidden_names": self.hidden, "items": items}, head, headers=HEADERS)
        except APIError as exc:
            handler._respond(exc.status, {"error": str(exc)}, head, headers=HEADERS)
        except ValueError:
            handler._respond(400, {"error": "Invalid request"}, head, headers=HEADERS)
        except (OSError, *database.errors()):
            handler._respond(503, {"error": "Storage unavailable"}, head, headers={**HEADERS, "Retry-After": "30"})
