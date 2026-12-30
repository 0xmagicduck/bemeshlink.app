"""Images shared by link (serve --images-db): anyone drops a picture, chooses how long it stays and gets a link.

No account. The picture is stripped of its metadata here, before it is stored (imageclean.py), and kept in a private
R2 bucket of its own: every view goes through this server, which stops at the second the time is up, and nothing on
the way may keep a copy (no-store). The object itself is deleted within the minute, and again until the bucket says
yes. The link cannot be guessed; the browser that sent the picture holds the token that deletes it. A report hides
the picture at once, until the owner has looked at it.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
import sys
import time
from collections import Counter
from contextlib import closing, contextmanager
from http.client import HTTPException
from os import environ
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from . import database
from .api import APIError, RateLimiter, json_body, network, same_origin
from .feedback import text
from .imageclean import TYPES, Refused, clean
from .s3 import S3, S3Error

API = "/api/v1/images"
VIEW = "/i/"
PAGES = {"/partage": "fr", "/delen": "nl", "/share": "en"}
FLAG = "BEMESH_IMAGES"              # "1": the origin serves the page and the dashboard links to it
KEEP_S = (3600, 86400, 7 * 86400, 30 * 86400)      # the bucket's own rule deletes whatever is older than 31 days
MAX_BYTES = 15 * 1024 * 1024        # images.js says the same
MINE, ALL_BYTES = 40, 5 << 30       # images one visitor may have at a time, and bytes for the whole site
UPLOADS, UPLOAD_S = (16, 2), 120    # pictures received at the same time (each in memory), in all and from one network, and the time one may take
VIEWS, VIEW_S = (64, 16), 300       # and sent: a slow reader holds a thread
REPORT_MAX = 1000
PENDING_S = 600                     # an upload that never ended
ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"      # no 0/O nor 1/l/I: some links are typed again
ID = re.compile(f"[{ALPHABET}]{{22}}")                                       # 128 bits
STORAGE = (S3Error, OSError, HTTPException)
HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
PAGE_HEADERS = {
    **HEADERS,
    # script-src 'self': Cloudflare, when its bot detection is on (off since December 2026), adds a script from the same origin
    "Content-Security-Policy": "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; font-src data:;"
                               " img-src 'self' data: blob:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
}
IMAGE_HEADERS = {
    "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
    "X-Robots-Tag": "noindex", "Cross-Origin-Resource-Policy": "same-origin",
    "Content-Security-Policy": "default-src 'none'; sandbox; frame-ancestors 'none'",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS images (
    id TEXT PRIMARY KEY, token TEXT NOT NULL, client TEXT NOT NULL, type TEXT NOT NULL, size INTEGER NOT NULL,
    created REAL NOT NULL, expires REAL NOT NULL, state TEXT NOT NULL DEFAULT 'pending', report TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS images_expires ON images(expires);
"""       # state: pending (being stored), live, reported (hidden), checked (the owner put it back)
COLUMNS = ("id", "token", "type", "size", "created", "expires", "state", "report")


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    """What is known of each picture; the row goes with the object."""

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

    def reserve(self, image, token, client, kind, size, now, keep):
        """Its row comes before the object, so that no object is ever stored without the row that will delete it."""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            mine, stored = db.execute("SELECT (SELECT COUNT(*) FROM images WHERE client=?), (SELECT COALESCE(SUM(size), 0) FROM images)",
                                      (client,)).fetchone()
            if mine >= MINE:
                raise APIError(429, "Too many images at the same time")
            if stored + size > ALL_BYTES:
                raise APIError(503, "The storage is full for now")
            db.execute("INSERT INTO images(id, token, client, type, size, created, expires) VALUES (?,?,?,?,?,?,?)",
                       (image, digest(token), client, kind, size, now, now + keep))

    def find(self, image, now):
        """The row of a picture that may still exist for somebody, or None: a wrong, ended or deleted link are the same."""
        with closing(self.connect()) as db, db:
            row = db.execute(f"SELECT {', '.join(COLUMNS)} FROM images WHERE id=? AND expires>? AND state<>'pending'", (image, now)).fetchone()
        return row and dict(zip(COLUMNS, row))

    def move(self, image, state, among, report=""):
        with closing(self.connect()) as db, db:
            return db.execute(f"UPDATE images SET state=?, report=? WHERE id=? AND state IN ({','.join('?' * len(among))})",
                              (state, report, image, *among)).rowcount > 0

    def end(self, image):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE images SET expires=0 WHERE id=?", (image,))

    def forget(self, image):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM images WHERE id=?", (image,))

    def over(self, now):
        with closing(self.connect()) as db, db:
            return [row[0] for row in db.execute("SELECT id FROM images WHERE expires<=? OR (state='pending' AND created<=?)",
                                                 (now, now - PENDING_S)).fetchall()]


class Busy:
    """How many requests are under way, in all and for one network."""

    def __init__(self, everyone, each):
        self.everyone, self.each, self.now, self.lock = everyone, each, Counter(), Lock()

    @contextmanager
    def place(self, address):
        """Yields whether there is room; the place, if any, is given back at the end."""
        with self.lock:
            room = self.now.total() < self.everyone and self.now[address] < self.each
            self.now[address] += room
        try:
            yield room
        finally:
            with self.lock:
                self.now[address] -= room
                self.now += Counter()       # forget the networks at zero


class _Out:
    """Where the bucket's answer goes: the headers leave with its first bytes, so a refusal can still be told."""

    def __init__(self, handler, headers):
        self.handler, self.headers, self.started, self.until = handler, headers, False, time.monotonic() + VIEW_S

    def start(self):
        self.started = True
        self.handler.send_response(200)
        for name, value in self.headers.items():
            self.handler.send_header(name, value)
        self.handler.end_headers()

    def write(self, chunk):
        if not self.started:
            self.start()
        if time.monotonic() > self.until:
            raise TimeoutError("the reader is too slow")
        self.handler.wfile.write(chunk)


def chunks(handler, size):
    """The body of an upload. Read it to the end even to refuse it: an answer sent before that never reaches a browser."""
    until = time.monotonic() + UPLOAD_S
    while size > 0:
        chunk = handler.rfile.read1(min(size, 1 << 16))
        if not chunk or time.monotonic() > until:
            raise APIError(408, "The image did not arrive whole")
        size -= len(chunk)
        yield chunk


class Images:
    def __init__(self, store, bucket, token, brand="BeMeshLink", origin="", alert=None):
        """``token``: the owner's; ``alert(message, lang)``: tells the owner of a report (support.Support.file)."""
        from .render import render_image, render_images
        self.store, self.bucket, self.token, self.origin, self.alert = store, bucket, token, origin, alert
        # visitors are known by a keyed hash of their address, never the address, as long as their images last
        self.key = hashlib.sha256(b"bemesh-images-client-v1\0" + token.encode()).digest()
        self.pages = {path: render_images(lang, brand).encode() for path, lang in PAGES.items()}
        self.views = {lang: render_image(lang, brand) for lang in PAGES.values()}
        self.uploads, self.views_now = Busy(*UPLOADS), Busy(*VIEWS)
        self.reads, self.writes, self.reports, self.owners = RateLimiter(240), RateLimiter(6), RateLimiter(5), RateLimiter(60)

    def sweep(self, now=None):
        """Delete what has ended. An object the bucket did not delete keeps its row, and is tried again."""
        for image in self.store.over(time.time() if now is None else now):
            try:
                self._delete(image)
            except STORAGE as exc:
                print(f"[images] not deleted yet: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)

    def _delete(self, image):
        self.store.end(image)           # the link stops first, whatever the bucket answers
        self.bucket.delete(image)
        self.store.forget(image)

    # --- requests ---

    @staticmethod
    def is_route(path):
        path = path.rstrip("/")
        return path in PAGES or path == API or path.startswith((API + "/", VIEW))

    def serve(self, handler, path, head=False):
        try:
            self._serve(handler, path.rstrip("/"), head)
        except APIError as exc:
            handler._respond(exc.status, {"error": str(exc)}, head, headers=HEADERS)
        except database.errors():
            handler._respond(503, {"error": "Storage unavailable"}, head, headers={**HEADERS, "Retry-After": "30"})

    def _serve(self, handler, path, head):
        method, address, now = "GET" if head else handler.command, network(handler._client()), time.time()
        parts = path.strip("/").split("/")
        if path in PAGES or parts[0] == VIEW.strip("/"):
            if method != "GET":
                raise APIError(405, "Only GET and HEAD are supported")
            self._limit(self.reads, address)
            if path in PAGES:
                handler._send(200, self.pages[path], "text/html; charset=utf-8", head, headers=PAGE_HEADERS)
            elif len(parts) == 2:
                self._view(handler, parts[1], now, head)
            elif len(parts) == 3 and parts[2] == "image":
                self._image(handler, parts[1], now, head, address)
            else:
                raise APIError(404, "Unknown address")
            return
        parts = path[len(API):].strip("/").split("/") if path != API else []
        if method != "GET" and not same_origin(handler):
            raise APIError(403, "Invalid request origin")
        if not parts and method == "POST":
            data = self._upload(handler, address)
        elif len(parts) == 1 and method == "GET":
            if not self._owner(handler, address):
                raise APIError(401, "Owner token required")
            image = self._found(parts[0], now)
            data = {key: image[key] for key in ("state", "report", "created", "expires", "type", "size")}
        elif len(parts) == 1 and method == "DELETE":
            self._limit(self.owners, address)
            image, token = self._found(parts[0], now), self._bearer(handler)
            if not hmac.compare_digest(digest(token), image["token"]) and not self._is_owner(token):
                raise APIError(401, "Token refused")
            try:
                self._delete(image["id"])
            except STORAGE:
                pass                    # the link is dead already, and sweep() deletes the object
            data = {"ok": True}
        elif len(parts) == 2 and parts[1] == "report" and method == "POST":
            self._limit(self.reports, address)
            data = self._report(self._found(parts[0], now), json_body(handler, 8192))
        elif len(parts) == 2 and parts[1] == "restore" and method == "POST":
            if not self._owner(handler, address):
                raise APIError(401, "Owner token required")
            self.store.move(self._found(parts[0], now)["id"], "checked", ("live", "reported"))
            data = {"ok": True}
        else:
            raise APIError(404, "Unknown endpoint")
        handler._respond(200, data, head, headers=HEADERS)

    @staticmethod
    def _limit(limiter, address):
        if limiter.allow(address):
            raise APIError(429, "Too many requests")

    @staticmethod
    def _bearer(handler):
        """In a header, never in an address: the log keeps the paths."""
        auth = handler.headers.get("Authorization", "")
        return auth[7:] if auth.startswith("Bearer ") else ""

    def _is_owner(self, token):
        return hmac.compare_digest(token.encode(), self.token.encode())

    def _owner(self, handler, address):
        token = self._bearer(handler)
        if not token:
            return False
        self._limit(self.owners, address)
        if not self._is_owner(token):
            raise APIError(401, "Token refused")
        return True

    def _found(self, image, now):
        found = self.store.find(image, now) if ID.fullmatch(image) else None
        if found is None:
            raise APIError(404, "This image is no longer there")
        return found

    def _view(self, handler, image, now, head):
        found = self.store.find(image, now) if ID.fullmatch(image) else None
        state = "gone" if found is None else "reported" if found["state"] == "reported" else "live"
        asked = parse_qs(urlsplit(handler.path).query).get("lang", [""])[0]
        spoken = [part.strip()[:2].lower() for part in (asked + "," + handler.headers.get("Accept-Language", "")).split(",")]
        page = self.views[next((lang for lang in spoken if lang in self.views), "fr")]
        for key, value in (("__STATE__", state), ("__ID__", image if found else ""), ("__NOW__", f"{now:.0f}"),
                           ("__EXPIRES__", f"{found['expires']:.0f}" if found else "0")):
            page = page.replace(key, value)
        handler._send(404 if state == "gone" else 200, page.encode(), "text/html; charset=utf-8", head,
                      headers={**PAGE_HEADERS, "X-Robots-Tag": "noindex"})

    def _image(self, handler, image, now, head, address):
        found = self._found(image, now)
        if found["state"] == "reported" and not self._owner(handler, address):
            raise APIError(404, "This image is no longer there")
        out = _Out(handler, {**IMAGE_HEADERS, "Content-Type": found["type"], "Content-Length": str(found["size"]),
                             "Content-Disposition": f'inline; filename="image-{image[:6]}.{TYPES[found["type"]]}"'})
        if head:
            out.start()
            return
        try:
            with self.views_now.place(address) as room:
                if not room:
                    raise APIError(503, "Too many images at the same time")
                status, _, _ = self.bucket.request("GET", image, sink=out, max_bytes=found["size"])
        except STORAGE:
            if not out.started:
                raise APIError(503, "Storage unavailable") from None
            handler.close_connection = True      # cut short: the length announced says so
            return
        if status != 200:
            print(f"[images] the bucket answered {status} for a stored image", file=sys.stderr, flush=True)
            raise APIError(503, "Storage unavailable")

    def _upload(self, handler, address):
        try:
            size = int(handler.headers.get("Content-Length", ""))
            keep = int(parse_qs(urlsplit(handler.path).query)["keep"][0])
        except (KeyError, ValueError):
            raise APIError(400, "Send the image as the body, and keep=<seconds>") from None
        if size > MAX_BYTES:
            raise APIError(413, "The image is too large")
        if size <= 0 or keep not in KEEP_S:
            raise APIError(400, f"keep is one of {', '.join(map(str, KEEP_S))}")
        limited = self.writes.allow(address)
        with self.uploads.place(address) as room:
            if limited or not room:
                for _ in chunks(handler, size):
                    pass
                raise APIError(429, "Too many requests") if limited else APIError(503, "Too many uploads at the same time")
            data = b"".join(chunks(handler, size))
            try:
                kind, data = clean(data)
            except Refused as exc:
                raise APIError(415, f"Image refused: {exc}") from None
            now, image, token = time.time(), "".join(secrets.choice(ALPHABET) for _ in range(22)), secrets.token_urlsafe(32)
            client = hmac.digest(self.key, address.encode(), "sha256").hex()[:32]
            self.store.reserve(image, token, client, kind, len(data), now, keep)
            try:
                self.bucket.put(image, data, kind)
            except STORAGE as exc:
                print(f"[images] not stored: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
                # the row stays pending: the object may still land, and sweep() deletes it after PENDING_S
                raise APIError(503, "Storage unavailable") from None
            self.store.move(image, "live", ("pending",))
        return {"id": image, "path": VIEW + image, "token": token, "expires": now + keep, "type": kind, "size": len(data)}

    def _report(self, image, body):
        why, lang = text(body.get("text", ""), REPORT_MAX).encode("utf-8", "ignore").decode(), body.get("lang")      # half an emoji cannot be stored
        if image["state"] == "checked":
            raise APIError(409, "The publisher has already checked this image")
        if self.store.move(image["id"], "reported", ("live",), why):
            link = f"{self.origin}{VIEW}{image['id']}"
            print(f"[images] reported and hidden: {link}", file=sys.stderr, flush=True)
            if self.alert:
                try:
                    self.alert(f"Image signalée, masquée en attendant votre avis : {link}\n\n{why or 'Sans explication.'}\n\n"
                               "Ouvrez le lien pour la voir, la remettre ou la supprimer.", lang if lang in PAGES.values() else "fr")
                except (APIError, OSError) + database.errors() as exc:
                    print(f"[images] the owner was not told: {exc}", file=sys.stderr, flush=True)
        return {"ok": True}


def from_environment(path, brand="BeMeshLink", origin="", alert=None):
    """The images behind ``serve --images-db``. The owner's token is the one of the ideas board: a single password."""
    token = environ.get("BEMESH_FEEDBACK_ADMIN_TOKEN") or environ.get("BEMESH_COMPUTE_ADMIN_SECRET") or ""
    if len(token) < 24:
        raise ValueError("set BEMESH_FEEDBACK_ADMIN_TOKEN (24 characters or more), the owner's key to moderate")
    options = [environ.get(f"BEMESH_IMAGES_S3_{key}", "") for key in ("ENDPOINT", "BUCKET", "KEY", "SECRET")]
    if not all(options) or urlsplit(options[0]).scheme != "https":
        raise ValueError("set BEMESH_IMAGES_S3_ENDPOINT (https), _BUCKET, _KEY and _SECRET: a private bucket for these images only")
    return Images(Store(path), S3(*options, "auto", "path"), token, brand, origin, alert)
