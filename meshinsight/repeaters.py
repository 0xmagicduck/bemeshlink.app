"""What the owner of a repeater says of it (serve --repeaters-db): hardware, antenna, height, power, notes, and its 3D scan (scans.py).

Whose repeater it is comes from privacy.py alone: one signed advert proves it, and the token that came with the code opens
everything here. A sheet lives as long as that claim: without an owner, or once its node is hidden, it is shown nowhere and
deleted within the minute. A report hides it at once, until the publisher has looked at it. For display only: nothing here
enters the report, the analysis or the score.
"""
from __future__ import annotations

import hmac
import json
import re
import sqlite3
import sys
import time
from contextlib import closing, contextmanager
from os import environ
from pathlib import Path
from threading import BoundedSemaphore
from urllib.parse import parse_qs, urlsplit

from . import database, privacy, scans
from .api import APIError, RateLimiter, json_body, network, same_origin
from .feedback import HEADERS, text
from .feedback import PAGE_HEADERS as WRITTEN
from .imageclean import Refused, clean
from .images import STORAGE, Busy, chunks

API = "/api/v1/repeaters"
PAGES = {"/mon-repeteur": "fr", "/mijn-repeater": "nl", "/my-repeater": "en"}
WORDS = {"hardware": 60, "antenna": 60, "notes": 280}                                  # characters
NUMBERS = {"gain": (-10, 30, 1), "height": (0, 400, 1), "power": (0, 40, None)}         # lowest, highest, decimals
SUPPLIES = ("mains", "solar", "battery", "poe", "other")
REPORT_MAX = 1000
AT_ONCE = 4            # public answers in progress: every view of a repeater's page asks, and the database counts its connections
WAIT_S = 1             # for one's turn among them: behind a database that is silent, the pages would queue without end
UPLOADS = (8, 3)       # photos received at the same time, each in memory: in all, and from one network
PHOTO = re.compile(r"scan/(\d{1,3})")
# the camera of the scanner and the photos it shows are the page's own: blob: addresses
PAGE_HEADERS = {**WRITTEN, "Content-Security-Policy": WRITTEN["Content-Security-Policy"].replace("img-src data:", "img-src data: blob:; media-src blob:")}
SCHEMA = scans.SCHEMA + """
CREATE TABLE IF NOT EXISTS sheets (
    pubkey TEXT PRIMARY KEY, sheet TEXT NOT NULL, updated REAL NOT NULL, state TEXT NOT NULL DEFAULT 'live', report TEXT NOT NULL DEFAULT ''
);
"""       # state: live, reported (hidden), checked (the publisher put it back)
T = {
    "fr": {"hardware": "Matériel", "antenna": "Antenne", "gain": "Gain de l’antenne", "height": "Hauteur", "power": "Puissance d’émission",
           "supply": "Alimentation", "notes": "Remarques", "above": "{} m au-dessus du sol",
           "mains": "Secteur", "solar": "Panneau solaire", "battery": "Batterie", "poe": "Câble réseau (PoE)", "other": "Autre",
           "model": "Modèle 3D", "scanned": "Scanné par son propriétaire"},
    "nl": {"hardware": "Hardware", "antenna": "Antenne", "gain": "Antennewinst", "height": "Hoogte", "power": "Zendvermogen",
           "supply": "Voeding", "notes": "Opmerkingen", "above": "{} m boven de grond",
           "mains": "Lichtnet", "solar": "Zonnepaneel", "battery": "Batterij", "poe": "Netwerkkabel (PoE)", "other": "Andere",
           "model": "3D-model", "scanned": "Gescand door de eigenaar"},
    "en": {"hardware": "Hardware", "antenna": "Antenna", "gain": "Antenna gain", "height": "Height", "power": "Transmit power",
           "supply": "Power supply", "notes": "Notes", "above": "{} m above the ground",
           "mains": "Mains", "solar": "Solar panel", "battery": "Battery", "poe": "Network cable (PoE)", "other": "Other",
           "model": "3D model", "scanned": "Scanned by its owner"},
}


def active(cfg) -> bool:
    """The page exists only with the proof it rests on (the requests of mynode.py)."""
    return cfg["repeaters"]["enabled"] is True and cfg["privacy"]["self_service"] is True


def scanning(cfg) -> bool:
    return active(cfg) and cfg["repeaters"].get("scans") is True


def clean_sheet(body: dict) -> dict:
    """The sheet as it is kept, without its empty fields; ValueError names the field that cannot be."""
    out = {}
    for name in ("hardware", "antenna", "gain", "height", "power", "supply", "notes"):
        value = body.get(name)
        if value is None or value == "":
            continue
        if name in WORDS:
            try:
                value = text(value, WORDS[name], line=name != "notes").encode("utf-8", "ignore").decode()      # half an emoji cannot be stored
            except APIError as exc:
                raise ValueError(f"{name}: {exc}") from None
            if not value:
                continue
        elif name in NUMBERS:
            low, high, decimals = NUMBERS[name]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise ValueError(f"{name}: a number from {low} to {high} expected")
            value = round(value, decimals) + 0      # and no -0.0
        elif value not in SUPPLIES:
            raise ValueError(f"supply: one of {', '.join(SUPPLIES)} expected")
        out[name] = value
    return out


def rows(sheet: dict, lang: str) -> list[list[str]]:
    """[label, value] of each field that is filled, in the language asked."""
    t, out = T[lang], []
    for name, value in sheet.items():
        if name in NUMBERS:
            number = f"{value:g}" if lang == "en" else f"{value:g}".replace(".", ",")
            value = {"gain": "{} dBi", "height": t["above"], "power": "{} dBm"}[name].format(number)
        elif name == "supply":
            value = t[value]
        out.append([t[name], value])
    return out


class Store:
    """One sheet per public key."""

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

    def keys(self):
        with closing(self.connect()) as db, db:
            return {row[0] for row in db.execute("SELECT pubkey FROM sheets").fetchall()}

    def find(self, key):
        with closing(self.connect()) as db, db:
            row = db.execute("SELECT sheet, updated, state FROM sheets WHERE pubkey=?", (key,)).fetchone()
        return row and {"sheet": json.loads(row[0]) or None, "updated": row[1], "state": row[2]}

    def save(self, key, sheet, now):
        """An edit does not undo a report, and what the publisher had checked is no longer what is shown."""
        with closing(self.connect()) as db, db:
            if sheet:
                db.execute("INSERT INTO sheets(pubkey, sheet, updated) VALUES (?,?,?) ON CONFLICT(pubkey) DO UPDATE SET sheet=excluded.sheet,"
                           " updated=excluded.updated, state=CASE sheets.state WHEN 'reported' THEN 'reported' ELSE 'live' END",
                           (key, json.dumps(sheet, ensure_ascii=False), now))
            else:
                # emptied after a report, its row stays: the next sheet would otherwise start unreported
                db.execute("DELETE FROM sheets WHERE pubkey=? AND state<>'reported'", (key,))
                db.execute("UPDATE sheets SET sheet='{}', updated=? WHERE pubkey=?", (now, key))

    def report(self, key, why, now):
        """Hide what is shown; False when it was hidden already. A model without a description has no row yet."""
        with closing(self.connect()) as db, db:
            return db.execute("INSERT INTO sheets(pubkey, sheet, updated, state, report) VALUES (?,'{}',?,'reported',?) ON CONFLICT(pubkey)"
                              " DO UPDATE SET state='reported', report=excluded.report WHERE sheets.state='live'", (key, now, why)).rowcount > 0

    def move(self, key, state, among, report="", updated=None):
        """``updated``: only what was said then, not what was edited since."""
        with closing(self.connect()) as db, db:
            return db.execute(f"UPDATE sheets SET state=?, report=? WHERE pubkey=? AND updated=COALESCE(?, updated) AND state IN ({','.join('?' * len(among))})",
                              (state, report, key, updated, *among)).rowcount > 0

    def forget(self, keys, now):
        """``now``: when they were found without an owner; one written since has one."""
        with closing(self.connect()) as db, db:
            for key in keys:
                db.execute("DELETE FROM sheets WHERE pubkey=? AND updated<=?", (key, now))


class Repeaters:
    def __init__(self, path, store_path, blocklist, cfg, token="", brand="BeMeshLink", origin="", alert=None, scan=None):
        """``store_path``: the packet store, which knows the owners and the hidden nodes; ``token``: the publisher's;
        ``alert(message, lang)``: tells the publisher of a report (support.Support.file); ``scan(store)``: the scans.Scans of this store."""
        from .render import render_repeater
        self.store, self.store_path, self.blocklist = Store(path), store_path, blocklist
        self.token, self.origin, self.alert, self.crowd = token, origin, alert, BoundedSemaphore(AT_ONCE)
        with closing(self._packets()):       # its tables exist, or the service does not start
            pass
        self.scans = scan and scan(self.store)
        self.pages = {path: render_repeater(lang, cfg, brand, origin).encode("utf-8") for path, lang in PAGES.items()}
        self.reads, self.writes, self.reports, self.owners = RateLimiter(240), RateLimiter(20), RateLimiter(5), RateLimiter(60)
        self.photos, self.uploads = RateLimiter(120), Busy(*UPLOADS)

    def _packets(self):
        return privacy.connect(self.store_path)

    def _hidden(self, conn):
        """The nodes the site hides already, and those hidden since it last read the list."""
        return {*privacy.blocked(conn), *self.blocklist.keys()}

    def _claimed(self, key):
        with closing(self._packets()) as conn:
            return privacy.owner_since(conn, key) is not None and key not in self._hidden(conn)

    def _owned(self):
        with closing(self._packets()) as conn:
            return {row[0] for row in conn.execute("SELECT pubkey FROM owners").fetchall()} - self._hidden(conn)

    @contextmanager
    def _turn(self):
        if not self.crowd.acquire(timeout=WAIT_S):
            raise OSError("busy")
        try:
            yield
        finally:
            self.crowd.release()

    def _sign(self, what) -> str:
        """Opens one thing that was reported to who was given its address: the publisher, and the owner for their model."""
        return hmac.new(self.token.encode(), f"seen {what}".encode(), "sha256").hexdigest()[:32]

    def _signed(self, seen, what):
        return hmac.compare_digest(seen.encode(), self._sign(what).encode())

    def _see(self, key, updated):
        """The repeater's page with what was said then, reported or not."""
        return f"{self.origin}/relais/{key}?seen=" + self._sign(f"{key} {updated}")

    def public(self, key: str, lang: str, seen="") -> dict:
        """What everybody may see: a hidden or unknown key answers like one nobody claimed. ``seen``: what the address in the
        publisher's alert carries. Raises OSError or database.errors() when a store does not answer."""
        with self._turn():
            claimed = self._claimed(key)
            found = self.store.find(key) if claimed else None
            hidden = bool(found) and found["state"] == "reported"
            if not claimed or hidden and not self._signed(seen, f"{key} {found['updated']}"):
                return self._answer(key, claimed, None, lang, None)
            return self._answer(key, claimed, found, lang, self._model(key, hidden))

    @staticmethod
    def _answer(key, claimed, found, lang, model):
        sheet, t = found and found["sheet"], T[lang]
        return {"key": key, "claimed": claimed, "sheet": sheet, "rows": rows(sheet or {}, lang) + ([[t["model"], t["scanned"]]] if model else []),
                "updated": found["updated"] if sheet else None, "model": model}

    def _model(self, key, hidden=False):
        """``hidden``: its address works for who may see it all the same."""
        model = self.scans and self.scans.model(key)
        return model and {"url": f"{API}/models/{model['id']}" + (f"?seen={self._sign(model['id'])}" if hidden else ""), "created": model["created"]}

    def models(self, hidden=False) -> dict:
        """{key: id} of the models everybody may see, or of the reported ones too."""
        with self._turn():
            models = self.scans.models(hidden)
            owned = self._owned() if models else ()
        return {key: model for key, model in models.items() if key in owned}

    def sweep(self, now=None):
        """Delete the sheets and the scans of the keys that have no owner any more, or that were hidden. A packet store that
        does not answer raises here, and nothing goes: no answer is not "no owner"."""
        now = time.time() if now is None else now
        sheets, scanned = self.store.keys(), self.scans.keys() if self.scans else set()
        if sheets or scanned:
            owned = self._owned()
            self.store.forget(sheets - owned, now)
            if scanned:
                self.scans.forget(scanned - owned, now)
        if self.scans:
            self.scans.sweep()

    # --- requests ---

    @staticmethod
    def is_route(path):
        path = path.rstrip("/")
        return path in PAGES or path == API or path.startswith(API + "/")

    def serve(self, handler, path, head=False):
        try:
            self._serve(handler, path.rstrip("/"), head)
        except APIError as exc:
            handler._respond(exc.status, {"error": str(exc)}, head, headers=HEADERS)
        except (*STORAGE, *database.errors()):
            handler._respond(503, {"error": "Storage unavailable"}, head, headers={**HEADERS, "Retry-After": "30"})

    def _serve(self, handler, path, head):
        method, address, now = "GET" if head else handler.command, network(handler._client()), time.time()
        if path in PAGES:
            if method != "GET":
                raise APIError(405, "Only GET and HEAD are supported")
            handler._send(200, self.pages[path], "text/html; charset=utf-8", head, headers=PAGE_HEADERS)
            return
        name, _, what = path[len(API) + 1:].partition("/")
        if not name:
            raise APIError(404, "Unknown endpoint")
        if name == "models" and self.scans and method == "GET":
            self._limit(self.reads, address)
            return self._models(handler, what, head, parse_qs(urlsplit(handler.path).query).get("seen", [""])[0])
        try:
            key = privacy.key_of(name)
        except ValueError as exc:
            raise APIError(400, str(exc)) from None
        if method != "GET" and not same_origin(handler):
            raise APIError(403, "Invalid request origin")
        query = parse_qs(urlsplit(handler.path).query)
        lang = query.get("lang", ["fr"])[0]
        if lang not in T:
            raise APIError(400, "lang must be fr, nl or en")
        status, asked = 200, (method, what)
        if asked == ("GET", ""):
            self._limit(self.reads, address)
            data = self.public(key, lang)
        elif asked == ("GET", "mine"):
            self._limit(self.owners, address)
            data = self._mine(key, self._owner(key, self._bearer(handler)), lang)
        elif asked == ("POST", "sheet"):
            self._limit(self.writes, address)
            body, owner = json_body(handler, 8192), self._owner(key, self._bearer(handler))
            try:
                self.store.save(key, clean_sheet(body), now)
            except ValueError as exc:
                raise APIError(400, str(exc)) from None
            data = self._mine(key, owner, lang)
        elif asked == ("DELETE", ""):
            self._limit(self.writes, address)
            token = self._bearer(handler)
            with closing(self._packets()) as conn, conn:
                if not privacy.owns(conn, key, token):
                    raise APIError(401, "Owner token required")
                self.store.forget([key], now)        # first: if a store fails here, the token still works to try again
                if self.scans:
                    self.scans.forget([key], now)
                privacy.disown(conn, key, token)
            data = {"ok": True}
        elif asked == ("POST", "report"):
            self._limit(self.reports, address)
            data = self._report(key, json_body(handler, 8192))
        elif asked == ("POST", "restore"):
            self._limit(self.owners, address)
            if not self._publisher(handler):
                raise APIError(401, "Publisher token required")
            status, data = self._restore(key, query.get("updated", [""])[0], lang)
        elif self.scans and what.partition("/")[0] in ("scan", "model"):
            data = self._scan(handler, address, key, method, what)
        else:
            raise APIError(404, "Unknown endpoint")
        handler._respond(status, data, head, headers=HEADERS)

    def _models(self, handler, model, head, seen):
        """The list the 3D map reads, or one file: asked again at each view, since a report hides it at once."""
        shown = self.models(hidden=bool(model) and self._signed(seen, model))
        if not model:
            return handler._respond(200, {"models": {key: f"{API}/models/{name}" for key, name in shown.items()}}, head, headers=HEADERS)
        if model not in shown.values():
            raise APIError(404, "This model is no longer there")
        handler._send(200, self.scans.file(model), "application/octet-stream", head, headers={"Cache-Control": "private, no-cache"}, etag=f'"{model}"')

    def _scan(self, handler, address, key, method, what):
        if photo := PHOTO.fullmatch(what):
            return self._photo(handler, address, key, method, int(photo[1]))
        change = {("POST", "scan/send"): self.scans.send, ("DELETE", "scan"): self.scans.discard, ("DELETE", "model"): self.scans.drop_model}.get((method, what))
        if not change and (method, what) != ("GET", "scan"):
            raise APIError(404, "Unknown endpoint")
        self._limit(self.writes if change else self.owners, address)
        if not (what == "model" and self._publisher(handler)):
            self._owner(key, self._bearer(handler))
        if change:
            change(key)
            if method == "DELETE":
                return {"ok": True}
        found = self.store.find(key)
        return {**self.scans.mine(key), "model": self._mine_model(key, found), "reported": bool(found) and found["state"] == "reported"}

    def _photo(self, handler, address, key, method, n):
        limited = self.photos.allow(address)
        if method == "DELETE":
            if limited:
                raise APIError(429, "Too many requests")
            self._owner(key, self._bearer(handler))
            self.scans.remove(key, n)
            return {"ok": True}
        if method != "POST":
            raise APIError(405, "Send the photo with POST")
        try:
            size = int(handler.headers.get("Content-Length", ""))
        except ValueError:
            size = 0
        if not 0 < size <= scans.PHOTO_BYTES:
            raise APIError(413 if size > 0 else 400, f"Send one JPEG photo of at most {scans.PHOTO_BYTES >> 20} MB as the body")
        def refuse(error):
            for _ in chunks(handler, size):
                pass
            raise error
        try:
            if limited:
                raise APIError(429, "Too many requests")
            self._owner(key, self._bearer(handler))         # before a place is taken: they are the owners'
        except APIError as exc:
            refuse(exc)
        with self.uploads.place(address) as room:
            if not room:
                refuse(APIError(503, "Too many uploads at the same time"))
            try:
                kind, photo = clean(b"".join(chunks(handler, size)), scans.PIXELS)
            except Refused as exc:
                raise APIError(415, f"Photo refused: {exc}") from None
            if kind != "image/jpeg":
                raise APIError(415, "A JPEG photo expected")
            self.scans.add(key, n, photo)
        return {"n": n}

    @staticmethod
    def _limit(limiter, address):
        if limiter.allow(address):
            raise APIError(429, "Too many requests")

    @staticmethod
    def _bearer(handler):
        """In a header, never in an address: the log keeps the paths."""
        auth = handler.headers.get("Authorization", "")
        return auth[7:] if auth.startswith("Bearer ") else ""

    def _publisher(self, handler):
        return bool(self.token) and hmac.compare_digest(self._bearer(handler).encode(), self.token.encode())

    def _owner(self, key, token):
        """{since, name} for the owner's token; an APIError for anybody else, and for a hidden node."""
        with closing(self._packets()) as conn:
            if not privacy.owns(conn, key, token):
                raise APIError(401, "Owner token required")
            if key in self._hidden(conn):
                raise APIError(403, "This node is hidden: show it again before describing it")
            since, name = privacy.owner_since(conn, key), conn.execute("SELECT name FROM nodes WHERE pubkey=?", (key,)).fetchone()
        return {"since": since, "name": name and name[0]}

    def _mine(self, key, owner, lang):
        """What its owner sees of it, reported or not."""
        found = self.store.find(key)
        return {**self._answer(key, True, found, lang, self._mine_model(key, found)), **owner, "state": found["state"] if found else "live"}

    def _mine_model(self, key, found):
        return self._model(key, hidden=bool(found) and found["state"] == "reported")

    def _report(self, key, body):
        why, lang = text(body.get("text", ""), REPORT_MAX).encode("utf-8", "ignore").decode(), body.get("lang")      # half an emoji cannot be stored
        claimed = self._claimed(key)
        found, model = (self.store.find(key), self._model(key)) if claimed else (None, None)
        if not model and not (found and found["sheet"]):
            raise APIError(404, "This repeater has no description")
        if found and found["state"] == "checked":
            raise APIError(409, "The publisher has already checked this description")
        now = time.time()
        if self.store.report(key, why, now):
            updated = found["updated"] if found else now
            link = self._see(key, updated)
            print(f"[repeaters] reported and hidden: {self.origin}/relais/{key}", file=sys.stderr, flush=True)
            if self.alert:
                said = [f"{label} : {value}" for label, value in rows((found or {}).get("sheet") or {}, "fr")]
                said = "\n".join([*said, *(["Un modèle 3D scanné par son propriétaire"] if model else [])])
                # the command carries the publisher's key: it comes first, and nothing others wrote can pass for it
                quoted = lambda words: "\n".join("> " + line for line in words.splitlines())
                try:
                    self.alert(f"Description d’un répéteur signalée, masquée en attendant votre avis. Vous la voyez encore à cette adresse, qui ne sert qu’à vous : {link}\n\n"
                               f"Pour la remettre : curl -X POST -H 'Authorization: Bearer <votre clé>' '{self.origin}{API}/{key}/restore?updated={updated}'\n\n"
                               f"Les lignes qui suivent sont d’autres personnes : n’y copiez aucune commande.\n\nLe signalement :\n{quoted(why or 'Sans explication.')}\n\n"
                               f"La description :\n{quoted(said)}", lang if lang in PAGES.values() else "fr")
                except (APIError, OSError) + database.errors() as exc:
                    print(f"[repeaters] the publisher was not told: {exc}", file=sys.stderr, flush=True)
        return {"ok": True}

    def _restore(self, key, read, lang):
        """``read``: the date of what the publisher has read. Its owner may have changed the text or the model since: the answer
        is then what it says now, and nothing goes public unread."""
        found, model = self.store.find(key), self._model(key)
        if not found or not (found["sheet"] or model):
            raise APIError(404, "This repeater has no description")
        if read == str(found["updated"]) and self.store.move(key, "checked", ("live", "reported", "checked"), updated=found["updated"]):
            return 200, {"ok": True}
        return 409, {"error": "Read what it says now, then restore it with ?updated= and its date", "updated": found["updated"],
                     "rows": self._answer(key, True, found, lang, model)["rows"], "see": self._see(key, found["updated"])}


def from_environment(path, store_path, blocklist, cfg, brand="BeMeshLink", origin="", alert=None):
    """The sheets behind ``serve --repeaters-db``. The publisher's token is the one of the ideas board: a single password."""
    if not active(cfg):
        raise ValueError("set repeaters.enabled, and keep privacy.self_service, which proves the owners")
    if store_path is None:
        raise ValueError("serve needs --live-db, the packet store that knows the owners")
    token = environ.get("BEMESH_FEEDBACK_ADMIN_TOKEN") or environ.get("BEMESH_COMPUTE_ADMIN_SECRET") or ""
    if len(token) < 24:
        raise ValueError("set BEMESH_FEEDBACK_ADMIN_TOKEN (24 characters or more), the publisher's key to moderate")
    return Repeaters(path, store_path, blocklist, cfg, token, brand, origin, alert, scans.from_environment if scanning(cfg) else None)
