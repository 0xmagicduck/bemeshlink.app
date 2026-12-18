"""Public projections and opt-in standings. All source samples stay on the origin."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import hmac
import json
import math
from os import environ
import re
from threading import Lock
import time
import unicodedata

from .. import database
from ..belgium import contains
from ..wardrive import contributor_for
from .service import HEADERS, WEB, Service
from .store import BUCKET, QueueError

PROFILES = """
CREATE TABLE IF NOT EXISTS profiles (
    board TEXT NOT NULL, owner TEXT NOT NULL, nickname TEXT NOT NULL,
    slug TEXT NOT NULL, joined REAL NOT NULL, PRIMARY KEY (board,owner), UNIQUE(board,slug)
);
"""
WARD_DATA = """
CREATE TABLE IF NOT EXISTS wardrive_score_samples (
    sample_id INTEGER PRIMARY KEY REFERENCES samples(id) ON DELETE CASCADE,
    owner TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS wardrive_score_owner ON wardrive_score_samples(owner);
CREATE INDEX IF NOT EXISTS wardrive_score_discoveries ON samples(type,received);
"""
# The compute standings have no flag of their own: they are always on with the pilot.
FLAGS = {"workers": "BEMESH_PUBLIC_WORKERS", "wardrive": "BEMESH_WARDRIVE_RANKING"}
PAGES = {"/workers": "workers", "/classement-calcul": "compute", "/classement-wardriving": "wardrive"}
API = "/api/community/v1"
# /community-theme.css is not a file: render.theme_css() with the Archivo face embedded (the CSP allows data: fonts).
ASSETS = {"/community.js": ("community.js", "text/javascript"), "/community.css": ("community.css", "text/css"),
          "/theme.js": ("theme.js", "text/javascript"), "/community-theme.css": (None, "text/css")}
MIN_CELLS = 3
PERIODS = {"week", "month"}


def enabled():
    boards = {board for board, key in FLAGS.items() if environ.get(key) == "1"}
    if environ.get("BEMESH_COMPUTE_ENABLED") == "1":
        # Every worker is ranked: the compute standings follow the pilot, not a separate opt-in.
        boards.add("compute")
    return boards


def period_range(period, now):
    if period not in PERIODS:
        raise QueueError(400, "Période inconnue")
    day = datetime.fromtimestamp(now, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "week":
        start = day - timedelta(days=day.weekday())
        end = start + timedelta(days=7)
    else:
        start = day.replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1)
    return start.timestamp(), end.timestamp()


def migrate(store, wardrive_store=None):
    with store.connect(write=True) as conn:
        conn.execute(PROFILES)
    if wardrive_store:
        with wardrive_store.lock, wardrive_store.conn as conn:
            conn.execute("BEGIN IMMEDIATE")
            if wardrive_store.schema:
                if wardrive_store.schema != "wardrive":
                    raise ValueError("Le schéma wardrive est requis")
                conn.execute("SET LOCAL search_path TO wardrive, pg_temp")
            for statement in WARD_DATA.strip().split(";"):
                if statement.strip():
                    conn.execute(statement.replace("sample_id INTEGER", "sample_id BIGINT")
                                 if wardrive_store.schema else statement)


def backfill(wardrive, secret):
    """Credit past direct discoveries of every individual key (standings became mandatory in 2.47).

    Samples already carry the key's contributor name; only keys whose name is unique and not a
    shared public key are attributed, exactly as at ingestion. Idempotent."""
    owners = {}
    for key, name in wardrive.keys.items():
        owner = wardrive_identity(wardrive, secret, key)
        if owner:
            owners[name] = owner
    if not owners:
        return 0
    store = wardrive.store
    added = 0
    with store.lock, store.conn as conn:
        conn.execute("BEGIN IMMEDIATE")
        if store.schema:
            conn.execute("SET LOCAL search_path TO wardrive, pg_temp")
        for name, owner in owners.items():
            cursor = conn.execute(
                "INSERT INTO wardrive_score_samples(sample_id,owner) SELECT s.id,? FROM samples s"
                " WHERE s.contributor=? AND s.type='DISC' AND s.via IN ('custom','native')"
                " AND NOT EXISTS (SELECT 1 FROM wardrive_score_samples p WHERE p.sample_id=s.id)",
                (owner, name))
            added += max(0, getattr(cursor, "rowcount", 0) or 0)
    return added


def nickname(value):
    if not isinstance(value, str):
        raise QueueError(400, "Pseudo requis")
    name = unicodedata.normalize("NFKC", value).strip()
    if not re.fullmatch(r"[\w .-]{3,24}", name) or not any(c.isalnum() for c in name):
        raise QueueError(400, "Choisissez un pseudo de 3 à 24 caractères")
    if name.casefold().startswith(("worker-", "wardriver-")):
        # Reserved for the random aliases every worker is ranked under by default.
        raise QueueError(400, "Ce préfixe est réservé aux alias automatiques")
    return name


def wardrive_identity(wardrive, secret, key):
    name = contributor_for(wardrive.keys, key)
    if name is None or name in wardrive.public_keys or list(wardrive.keys.values()).count(name) != 1:
        return None
    return hmac.digest(secret, b"bemesh-wardrive-score-v1\0" + key.encode(), "sha256").hex()


def contact_identity(secret, contact):
    """Wardriver behind a shared key: the device contact the app declares, keyed so it is never published.

    Self-declared, so weaker than an individual key: anyone sending the same contact shares its score."""
    return hmac.digest(secret, b"bemesh-wardrive-contact-v1\0" + contact.encode(), "sha256").hex()


def wardrive_alias(owner):
    # Pseudonymous default name: derived from the keyed provenance hash, never from the key's name.
    return "wardriver-" + owner[:8]


def cell(lat, lon):
    # Fixed national chart, approximately 1 km on both axes at Belgian latitudes.
    return math.floor((lat - 50) * 111.2), math.floor((lon - 4) * 70.5)


class Community:
    def __init__(self, store, boards, wardrive=None, secret=None, worker_host=None):
        from ..api import RateLimiter
        self.store, self.boards, self.wardrive = store, boards, wardrive
        self.secret, self.worker_host = secret, worker_host
        self.limit = RateLimiter(90)
        self.profile_limit = RateLimiter(15)
        self._cache = {}
        self._cache_lock = Lock()
        if "wardrive" in boards:
            if wardrive is None or not isinstance(secret, bytes) or len(secret) < 43:
                raise ValueError("Le classement wardriving requiert l’ingestion et un secret de provenance")
            wardrive.score_identity = self.provenance
            try:
                added = backfill(wardrive, secret)
                if added:
                    print(f"Classement wardriving : {added} découvertes antérieures attribuées", flush=True)
            except Exception as exc:  # noqa: BLE001 - never block the API start on a catch-up
                # The ingestion keeps working; the next start retries.
                print(f"Classement wardriving : rattrapage impossible ({exc})", flush=True)

    def provenance(self, key):
        # Mandatory standings: every individual key is credited, without a sign-up step.
        return wardrive_identity(self.wardrive, self.secret, key)

    def set_profile(self, board, token, value, withdraw):
        with self._cache_lock, self.store.connect(write=True) as conn:
            if board not in ("compute", "wardrive"):
                raise QueueError(404, "Classement inconnu")
            if withdraw:
                # Both standings are mandatory: a profile only renames, it never opts in or out.
                raise QueueError(409, "Le classement est obligatoire : seul le pseudo peut être changé")
            if board == "compute":
                owner = self.store.authenticate(conn, token)["id"]
            else:
                owner = wardrive_identity(self.wardrive, self.secret, token)
                if owner is None:
                    raise QueueError(401, "Clé d’ingestion individuelle requise")
            name = nickname(value)
            slug = name.casefold()
            taken = conn.execute("SELECT owner FROM profiles WHERE board=? AND slug=?", (board, slug)).fetchone()
            if taken and taken["owner"] != owner:
                raise QueueError(409, "Ce pseudo est déjà utilisé")
            conn.execute("INSERT INTO profiles(board,owner,nickname,slug,joined) VALUES (?,?,?,?,?)"
                         " ON CONFLICT(board,owner) DO UPDATE SET nickname=excluded.nickname,slug=excluded.slug",
                         (board, owner, name, slug, self.store.clock()))
            self._cache.clear()

    def workers(self):
        cutoff = int(self.store.clock() // BUCKET) - 2
        with self.store.connect() as conn:
            rows = conn.execute(
                "SELECT w.alias,(SELECT state FROM worker_activity a WHERE a.worker=w.id AND a.bucket<=?"
                " AND a.bucket>=? ORDER BY bucket DESC LIMIT 1) AS state FROM workers w"
                # Every worker is public under its random alias, like the mandatory standings.
                " WHERE w.created<? AND w.status!='revoked'"
                " ORDER BY w.alias LIMIT 1000", (cutoff, cutoff - 1, (cutoff + 1) * BUCKET))
            workers = [{"alias": row["alias"], "state": row["state"] or "offline"} for row in rows]
            row = conn.execute("SELECT counts FROM queue_activity WHERE bucket<=? ORDER BY bucket DESC LIMIT 1",
                               (cutoff,)).fetchone()
        return {"updated_at": (cutoff + 1) * BUCKET, "workers": workers,
                "tasks": json.loads(row["counts"]) if row else []}

    def standings(self, board, period):
        now = self.store.clock()
        start, end = period_range(period, now)
        if board == "compute":
            with self.store.connect() as conn:
                # Mandatory standings: every non-revoked worker is ranked, under its chosen
                # nickname or else its random alias. A validated unit counts once, for its cost
                # (1 for a QA tile, one point per hundred cells of a coverage tile).
                rows = conn.execute(
                    "SELECT COALESCE(p.nickname,w.alias) AS nickname,w.resource,SUM(j.cost) AS points FROM jobs j"
                    " JOIN workers w ON w.id=j.worker AND w.status!='revoked'"
                    " LEFT JOIN profiles p ON p.board='compute' AND p.owner=j.worker"
                    " WHERE j.status='validated' AND j.ended>=? AND j.ended<?"
                    " GROUP BY COALESCE(p.nickname,w.alias),w.resource"
                    " ORDER BY points DESC,nickname,w.resource LIMIT 500",
                    (start, end))
                # PostgreSQL sums integers as NUMERIC (Decimal), which JSON cannot carry.
                scores = [{**row, "points": int(row["points"])} for row in map(dict, rows)]
        else:
            key = (board, start)
            with self._cache_lock:
                cached = self._cache.get(key)
                if cached and time.monotonic() - cached[0] < 60:
                    scores = cached[1]
                else:
                    scores = self.wardrive_scores(start, end)
                    self._cache = {**{k: v for k, v in self._cache.items() if time.monotonic() - v[0] < 60},
                                   key: (time.monotonic(), scores)}
        return {"period": period, "starts": int(start), "ends": int(end), "scores": scores}

    def wardrive_scores(self, start, end):
        with self.store.connect() as conn:
            names = {row["owner"]: row["nickname"] for row in conn.execute(
                "SELECT owner,nickname FROM profiles WHERE board='wardrive'")}
        # Every current individual key is ranked; a rotated or removed key drops out.
        profiles = {owner: names.get(owner, wardrive_alias(owner))
                    for owner in (wardrive_identity(self.wardrive, self.secret, key) for key in self.wardrive.keys)
                    if owner}
        shared = sorted(set(self.wardrive.public_keys.values()))
        locations = defaultdict(set)
        store = self.wardrive.store
        with store.lock:
            for row in store.conn.execute(
                "SELECT p.owner,s.received,s.ts,s.lat,s.lon FROM wardrive_score_samples p JOIN samples s ON s.id=p.sample_id"
                " WHERE s.type='DISC' AND s.via IN ('custom','native') AND s.received>=? AND s.received<?"
                " AND s.ts>=? AND s.ts<? AND s.ok IN (0,1)", (start, end, start, end)):
                if row["owner"] in profiles and contains("be", "", (row["lat"], row["lon"])):
                    locations[row["owner"]].add(cell(row["lat"], row["lon"]))
            if shared:
                # Shared (public) keys identify nobody: rank their discoveries by the device contact.
                marks = ",".join("?" * len(shared))
                for row in store.conn.execute(
                    "SELECT s.contact,s.lat,s.lon FROM samples s WHERE s.type='DISC' AND s.via IN ('custom','native')"
                    f" AND s.contributor IN ({marks}) AND s.contact IS NOT NULL AND s.contact<>''"
                    " AND s.received>=? AND s.received<? AND s.ts>=? AND s.ts<? AND s.ok IN (0,1)",
                    (*shared, start, end, start, end)):
                    if contains("be", "", (row["lat"], row["lon"])):
                        owner = contact_identity(self.secret, row["contact"])
                        profiles.setdefault(owner, wardrive_alias(owner))
                        locations[owner].add(cell(row["lat"], row["lon"]))
            locations = {owner: grids for owner, grids in locations.items() if len(grids) >= MIN_CELLS}
            if not locations:
                return []
            days = {grid: set() for grids in locations.values() for grid in grids}
            for row in store.conn.execute(
                "SELECT ts,lat,lon FROM samples WHERE type='DISC' AND received>=? AND received<?"
                " AND ts>=? AND ts<? AND via IN ('custom','native') AND ok IN (0,1)",
                (start - 90 * 86400, start, start - 90 * 86400, start)):
                grid = cell(row["lat"], row["lon"])
                if (grid in days and len(days[grid]) < 2
                        and contains("be", "", (row["lat"], row["lon"]))):
                    days[grid].add(int(row["ts"] // 86400))
        scores = [{"nickname": profiles[owner], "points": sum(3 - min(2, len(days[g])) for g in grids)}
                  for owner, grids in locations.items()]
        return sorted(scores, key=lambda score: (-score["points"], score["nickname"]))[:500]

    @staticmethod
    def is_route(path):
        return path in PAGES or path in ASSETS or path.startswith(API + "/")

    def serve(self, handler, path, head=False):
        try:
            if not self.boards or handler.headers.get("Host", "").partition(":")[0] == self.worker_host:
                raise QueueError(404, "Route inconnue")
            read = handler.command in ("GET", "HEAD")
            if (self.limit if read else self.profile_limit).allow(handler._client()):
                raise QueueError(429, "Trop de requêtes")
            if read and path in ASSETS:
                file, content_type = ASSETS[path]
                if file is None:
                    from ..render import theme_css
                    body = theme_css().encode("utf-8")
                else:
                    body = (WEB / file).read_bytes()
                handler._send(200, body, content_type + "; charset=utf-8", head, headers=HEADERS)
                return
            if read and path in PAGES and PAGES[path] in self.boards:
                handler._send(200, (WEB / "community.html").read_bytes(), "text/html; charset=utf-8", head, headers=HEADERS)
                return
            parts = path.removeprefix(API + "/").split("/")
            if read and parts == ["features"]:
                data = {"features": sorted(self.boards)}
            elif read and parts == ["workers"] and "workers" in self.boards:
                data = self.workers()
            elif len(parts) == 2 and parts[0] in self.boards & {"compute", "wardrive"}:
                board, action = parts
                if read:
                    data = self.standings(board, action)
                elif handler.command == "POST" and action == "profile":
                    authorization = handler.headers.get("Authorization", "")
                    if not authorization.startswith("Bearer ") or len(authorization) > 1024:
                        raise QueueError(401, "Identifiant de contribution requis")
                    body = Service.body(handler)
                    withdraw = body.get("withdraw")
                    if type(withdraw) is not bool:
                        raise QueueError(400, "Choix de participation requis")
                    self.set_profile(board, authorization[7:], body.get("nickname"), withdraw)
                    data = {"ok": True}
                else:
                    raise QueueError(404, "Route inconnue")
            else:
                raise QueueError(404, "Route inconnue")
            handler._respond(200, data, head, headers=HEADERS)
        except QueueError as exc:
            handler._respond(exc.status, {"error": str(exc)}, head, headers=HEADERS)
        except (BrokenPipeError, ConnectionResetError):
            return  # the client left: nothing to answer
        except (OSError,) + database.errors():
            handler._respond(503, {"error": "Service communautaire indisponible"}, head, headers=HEADERS)
