"""Public projections, and standings everyone may leave. All source samples stay on the origin."""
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
from urllib.parse import parse_qs, urlsplit

from .. import database
from ..belgium import contains
from .service import HEADERS, WEB, Service
from .store import BUCKET, QueueError

PROFILES = """
CREATE TABLE IF NOT EXISTS profiles (
    board TEXT NOT NULL, owner TEXT NOT NULL, nickname TEXT NOT NULL,
    slug TEXT NOT NULL, joined REAL NOT NULL, hidden INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (board,owner), UNIQUE(board,slug)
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
# /community-theme.css is not a file: render.theme_css() with the Archivo face embedded (the CSP allows data: fonts), then page.css.
ASSETS = {"/community.js": ("community.js", "text/javascript"), "/community.css": ("community.css", "text/css"),
          "/theme.js": ("theme.js", "text/javascript"), "/community-theme.css": (None, "text/css")}
MIN_CELLS = 3
WORKER_DAYS = 30        # /workers lists the machines seen this recently, not every one that ever joined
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


def ensure_profiles(store):
    with store.connect(write=True) as conn:
        conn.execute(PROFILES)
        if store.path is None:
            conn.execute("ALTER TABLE profiles ADD COLUMN IF NOT EXISTS hidden INTEGER NOT NULL DEFAULT 0")
        elif "hidden" not in {row[1] for row in conn.execute("PRAGMA table_info(profiles)")}:
            conn.execute("ALTER TABLE profiles ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0")


def migrate(store, wardrive_store=None):
    ensure_profiles(store)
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
    """Credit past direct discoveries of every individual key (everyone is ranked by default since 2.47).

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
    if wardrive.personal(key) is None:
        return None
    return hmac.digest(secret, b"bemesh-wardrive-score-v1\0" + key.encode(), "sha256").hex()


def contact_identity(secret, contact):
    """Wardriver behind a shared key: the device contact the app declares, keyed so it is never published.

    Self-declared, so weaker than an individual key: anyone sending the same contact shares its score."""
    return hmac.digest(secret, b"bemesh-wardrive-contact-v1\0" + contact.encode(), "sha256").hex()


def wardrive_alias(owner):
    # Pseudonymous default name: derived from the keyed provenance hash, never from the key's name.
    return "wardriver-" + owner[:8]


def withdraw_owner(conn, board, owner, alias, now):
    """Out of the standings: the row stays, so that the automatic ranking does not bring them back."""
    conn.execute("INSERT INTO profiles(board,owner,nickname,slug,joined,hidden) VALUES (?,?,?,?,?,1)"
                 " ON CONFLICT(board,owner) DO UPDATE SET hidden=1", (board, owner, alias, alias, now))


def wardrivers(path, cfg):
    """Every ranked wardriver's keyed identity, to find the one behind an alias (owner's command)."""
    from ..wardrive import from_environment
    secret = environ.get("BEMESH_WARDRIVE_SCORE_SECRET", "").encode()
    wardrive = from_environment(path, cfg)
    try:
        contacts = wardrive.store.conn.execute("SELECT DISTINCT contact FROM samples WHERE contact<>''").fetchall()
    finally:
        wardrive.store.close()
    return [owner for owner in (wardrive_identity(wardrive, secret, key) for key in wardrive.keys) if owner] \
        + [contact_identity(secret, row["contact"]) for row in contacts]


def set_hidden(store, name, hidden, owners=()):
    """The owner's hand, for who holds no key to withdraw with: hide or show a name of the standings."""
    ensure_profiles(store)
    slug = name.strip().casefold()
    with store.connect(write=True) as conn:
        found = [(row["board"], row["owner"], row["nickname"]) for row in conn.execute(
            "SELECT board,owner,nickname FROM profiles WHERE slug=?", (slug,))]
        found = found or [("compute", row["id"], slug) for row in conn.execute("SELECT id FROM workers WHERE alias=?", (slug,))]
        found = found or [("wardrive", owner, slug) for owner in owners if wardrive_alias(owner) == slug]
        if not found:
            raise QueueError(404, "Personne n’est classé sous ce nom")
        for board, owner, alias in found:
            if hidden:
                withdraw_owner(conn, board, owner, alias, store.clock())
            else:
                conn.execute("UPDATE profiles SET hidden=0 WHERE board=? AND owner=?", (board, owner))
    return [board for board, _, _ in found]


def cell(lat, lon):
    # Fixed national chart, approximately 1 km on both axes at Belgian latitudes.
    return math.floor((lat - 50) * 111.2), math.floor((lon - 4) * 70.5)


class Community:
    def __init__(self, store, boards, wardrive=None, secret=None, worker_host=None, scans=False):
        from ..api import RateLimiter
        self.store, self.boards, self.wardrive = store, boards, wardrive
        self.secret, self.worker_host, self.scans = secret, worker_host, scans      # scans: the volunteers build 3D models too
        self.limit = RateLimiter(90)
        self.profile_limit = RateLimiter(15)
        self._cache = {}
        self._cache_lock = Lock()
        try:
            ensure_profiles(store)      # every merge deploys: a new column cannot wait for a command by hand
        except (OSError,) + database.errors() as exc:
            print(f"Classements : schéma des profils non mis à jour ({exc})", flush=True)
        if "wardrive" in boards:
            if wardrive is None or not isinstance(secret, bytes) or len(secret) < 43:
                raise ValueError("Le classement wardriving requiert l’ingestion et un secret de provenance")
            wardrive.score_identity = self.provenance
            wardrive.forget_profile = self.forget_wardriver
            try:
                added = backfill(wardrive, secret)
                if added:
                    print(f"Classement wardriving : {added} découvertes antérieures attribuées", flush=True)
            except Exception as exc:  # noqa: BLE001 - never block the API start on a catch-up
                # The ingestion keeps working; the next start retries.
                print(f"Classement wardriving : rattrapage impossible ({exc})", flush=True)

    def provenance(self, key):
        # Ranked by default: every individual key is credited, without a sign-up step.
        return wardrive_identity(self.wardrive, self.secret, key)

    def forget_wardriver(self, key):
        """Their measurements were erased: the nickname goes too. A withdrawal stays, without the nickname."""
        owner = wardrive_identity(self.wardrive, self.secret, key)
        with self._cache_lock, self.store.connect(write=True) as conn:
            conn.execute("DELETE FROM profiles WHERE board='wardrive' AND owner=? AND hidden=0", (owner,))
            conn.execute("UPDATE profiles SET nickname=?,slug=? WHERE board='wardrive' AND owner=?",
                         (wardrive_alias(owner), wardrive_alias(owner), owner))
            self._cache.clear()

    def set_profile(self, board, token, value, withdraw):
        with self._cache_lock, self.store.connect(write=True) as conn:
            if board not in ("compute", "wardrive"):
                raise QueueError(404, "Classement inconnu")
            if board == "compute":
                worker = self.store.authenticate(conn, token)
                owner, alias = worker["id"], worker["alias"]
            else:
                owner = wardrive_identity(self.wardrive, self.secret, token)
                if owner is None:
                    raise QueueError(401, "Clé d’ingestion individuelle requise")
                alias = wardrive_alias(owner)
            if withdraw:
                withdraw_owner(conn, board, owner, alias, self.store.clock())
                self._cache.clear()
                return
            name = nickname(value)
            slug = name.casefold()
            taken = conn.execute("SELECT owner FROM profiles WHERE board=? AND slug=?", (board, slug)).fetchone()
            if taken and taken["owner"] != owner:
                raise QueueError(409, "Ce pseudo est déjà utilisé")
            conn.execute("INSERT INTO profiles(board,owner,nickname,slug,joined) VALUES (?,?,?,?,?)"
                         " ON CONFLICT(board,owner) DO UPDATE SET nickname=excluded.nickname,slug=excluded.slug,hidden=0",
                         (board, owner, name, slug, self.store.clock()))
            self._cache.clear()

    def workers(self):
        cutoff = int(self.store.clock() // BUCKET) - 2
        with self.store.connect() as conn:
            rows = conn.execute(
                "SELECT w.alias,(SELECT state FROM worker_activity a WHERE a.worker=w.id AND a.bucket<=?"
                " AND a.bucket>=? ORDER BY bucket DESC LIMIT 1) AS state FROM workers w"
                # Every worker is public under its random alias, like the standings, unless it withdrew.
                " LEFT JOIN profiles p ON p.board='compute' AND p.owner=w.id"
                " WHERE w.created<? AND w.status!='revoked' AND COALESCE(p.hidden,0)=0 AND COALESCE(w.seen,w.created)>=?"
                " ORDER BY w.alias LIMIT 1000",
                (cutoff, cutoff - 1, (cutoff + 1) * BUCKET, self.store.clock() - WORKER_DAYS * 86400))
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
                # Every non-revoked worker is ranked unless it withdrew, under its chosen
                # nickname or else its random alias. A validated unit counts once, for its cost
                # (1 for a QA tile, one point per hundred cells of a coverage tile).
                rows = conn.execute(
                    "SELECT COALESCE(p.nickname,w.alias) AS nickname,w.resource,SUM(j.cost) AS points FROM jobs j"
                    " JOIN workers w ON w.id=j.worker AND w.status!='revoked'"
                    " LEFT JOIN profiles p ON p.board='compute' AND p.owner=j.worker"
                    " WHERE j.status='validated' AND j.ended>=? AND j.ended<? AND COALESCE(p.hidden,0)=0"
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
            rows = conn.execute("SELECT owner,nickname,hidden FROM profiles WHERE board='wardrive'").fetchall()
        names = {row["owner"]: row["nickname"] for row in rows}
        hidden = {row["owner"] for row in rows if row["hidden"]}
        # Every current individual key is ranked unless its holder withdrew; a rotated or removed key drops out.
        profiles = {owner: names.get(owner, wardrive_alias(owner))
                    for owner in (wardrive_identity(self.wardrive, self.secret, key) for key in self.wardrive.keys)
                    if owner and owner not in hidden}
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
                        if owner in hidden:
                            continue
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
                    body = (theme_css() + (WEB / "page.css").read_text(encoding="utf-8")).encode("utf-8")
                else:
                    body = (WEB / file).read_bytes()
                handler._send(200, body, content_type + "; charset=utf-8", head, headers=HEADERS)
                return
            if read and path in PAGES and PAGES[path] in self.boards:
                from ..render import render_community
                lang = parse_qs(urlsplit(handler.path).query).get("lang", ["fr"])[0]
                body = render_community(path, self.boards, lang if lang in ("nl", "en") else "fr", scans=self.scans).encode("utf-8")
                handler._send(200, body, "text/html; charset=utf-8", head, headers=HEADERS)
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
