"""Node rights: the block list, what it hides, and the export and erasure of everything kept about one key.

``blocked`` (schema mesh, beside the raw packets) lists the public keys that must stay hidden. A hidden key
is stored no more (store.ingest), leaves the analysis as an anonymous relay known by its first three bytes
only, because other people's paths still name those (analysis.load), and is filtered out of every document
already published (redact, scrub_site). ``privacy_requests`` holds the self-service requests: the owner of
a key proves it by sending, once, an advert signed by that key whose name is a one-time code. ``owners`` keeps
who proved last that a repeater is theirs: the hash of the token given with the code (repeaters.py).

Erasing is never automatic: the ``node`` commands do it, or the queue job when privacy.erase_queue is true.
"""
from __future__ import annotations

import gzip
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path

from . import database
from .s3 import S3Error

SCHEMA = """
CREATE TABLE IF NOT EXISTS blocked (
    pubkey TEXT PRIMARY KEY, since REAL NOT NULL, origin TEXT NOT NULL, adv_type INTEGER
);
CREATE TABLE IF NOT EXISTS privacy_requests (
    id TEXT PRIMARY KEY, pubkey TEXT NOT NULL, action TEXT NOT NULL, state TEXT NOT NULL,
    code TEXT NOT NULL, token_hash TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
    updated REAL NOT NULL, delay_s REAL NOT NULL DEFAULT 0, erase_after REAL
);
CREATE TABLE IF NOT EXISTS owners (
    pubkey TEXT PRIMARY KEY, token_hash TEXT NOT NULL, since REAL NOT NULL
);
"""
KEY = re.compile(r"[0-9a-f]{64}")
CODE = re.compile(r"(?<![A-Z0-9])BML-(?=[A-Z]{0,7}[2-9])[A-HJ-NP-Z2-9]{8}(?![A-Z0-9])")      # with a digit: BML-REPEATER is a name
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
ACTIONS = ("hide", "show", "export", "erase", "claim")
CLAIMED_TYPES = (2, 3)            # repeater, room: the others sit at somebody's home
CODE_TTL_S = 48 * 3600.0          # an unused code
EXPORT_TTL_S = 7 * 86400.0        # an export, once the key is proven
KEEP_DONE_S = 30 * 86400.0        # a finished request
OPEN_ALL = 5000                   # open requests of everybody; mynode.py keeps each network to a few of them
LIST_TTL_S = 30.0                 # how long a process may work with the list it last read
ALIAS_HEX = 6                     # what stays of a hidden key: the longest path hash, 3 bytes


def key_of(text) -> str:
    key = str(text).strip().lower()
    if not KEY.fullmatch(key):
        raise ValueError("a node is named by its full public key: 64 hexadecimal characters")
    return key


def ensure(conn, schema: str = "mesh"):
    """Create the tables a PostgreSQL database predates (SQLite stores run store.SCHEMA)."""
    if not isinstance(conn, database.Postgres):
        return
    if conn.execute("SELECT to_regclass(?) IS NOT NULL AND to_regclass(?) IS NOT NULL AND to_regclass(?) IS NOT NULL",
                    (f"{schema}.blocked", f"{schema}.privacy_requests", f"{schema}.owners")).fetchone()[0]:
        return
    conn.execute("BEGIN IMMEDIATE")
    for statement in filter(str.strip, database.ddl(SCHEMA).split(";")):
        conn.execute(statement.replace("IF NOT EXISTS ", f"IF NOT EXISTS {schema}."))
    conn.commit()


def connect(path, readonly=False):
    """The packet store that carries the list, on its own connection."""
    schema = database.schema_for(path)
    if schema:
        conn = database.Postgres(schema)
        try:
            ensure(conn, schema)
        except BaseException:
            conn.close()
            raise
        return conn
    conn = sqlite3.connect(Path(path).resolve().as_uri() + ("?mode=ro" if readonly else "?mode=rw"), uri=True, timeout=30)
    if not readonly:
        conn.executescript(SCHEMA)
    return conn


def has_table(conn, name: str) -> bool:
    if isinstance(conn, database.Postgres):
        return conn.execute("SELECT to_regclass(?)", (f"{conn.schema}.{name}",)).fetchone()[0] is not None
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


# ------------------------------------------------------------------ the list
def blocked(conn) -> dict[str, int | None]:
    """{hidden key: its advert type}."""
    return {row[0]: row[1] for row in conn.execute("SELECT pubkey, adv_type FROM blocked")}


def block(conn, key: str, origin: str, now: float):
    known = conn.execute("SELECT adv_type FROM nodes WHERE pubkey=?", (key,)).fetchone()
    conn.execute("INSERT INTO blocked(pubkey, since, origin, adv_type) VALUES (?,?,?,?) ON CONFLICT(pubkey) DO NOTHING",
                 (key, now, origin, known[0] if known else None))


def unblock(conn, key: str, now: float) -> bool:
    """Show the key again, and give up its queued erasure."""
    conn.execute("UPDATE privacy_requests SET state='cancelled', updated=? WHERE pubkey=? AND state='queued'", (now, key))
    return conn.execute("DELETE FROM blocked WHERE pubkey=?", (key,)).rowcount > 0


class Blocklist:
    """The current list, re-read at most every ``ttl`` seconds. A database that stops answering leaves the
    last list in force; without any list yet it raises OSError, so nobody publishes unfiltered."""

    def __init__(self, path, ttl: float = LIST_TTL_S):
        self.path, self.ttl, self._keys, self._due = path, ttl, None, 0.0

    def keys(self) -> frozenset[str]:
        now = time.monotonic()
        if now >= self._due:
            try:
                if not database.exists(self.path):
                    raise OSError(f"{self.path} does not exist")
                with closing(connect(self.path, readonly=True)) as conn:
                    self._keys = frozenset(blocked(conn) if has_table(conn, "blocked") else ())
            except (OSError, *database.errors()) as exc:
                if self._keys is None:
                    raise OSError(f"block list unavailable: {exc}") from exc
            self._due = now + self.ttl
        return self._keys

    def refresh(self):
        self._due = 0.0


def names(fields: dict, hidden) -> bool:
    """True when a decoded packet names a hidden key: its advert, its login requests (sender key) and
    its discovery answers (full key, or the first 8 bytes)."""
    return bool(hidden) and any(isinstance(v, str) and (v in hidden or len(v) == 16 and any(k.startswith(v) for k in hidden))
                                for v in fields.values())


def alias(key: str) -> str:
    """The anonymous stand-in of a hidden key in the analysis: enough to follow a path, not to name it."""
    return key[:ALIAS_HEX].ljust(64, "0")


def shorten(hops: list[str], hidden) -> list[str]:
    """Trace hops can carry 4 or 8 bytes of a key: keep three of a hidden one."""
    return [h[:ALIAS_HEX] if len(h) > ALIAS_HEX and any(k.startswith(h) for k in hidden) else h for h in hops]


# ---------------------------------------------------------- published documents
def pattern(hidden, *, text=False):
    """Matches a hidden key, its alias, or the first 8 characters of either where they stand alone (the
    fallback name of a node without one). ``text``: on serialised JSON, where eight digits may be a number."""
    keys = sorted({*hidden, *(() if text else map(alias, hidden))})
    if not keys:
        return None
    short = [('"' + k[:8] if text and re.fullmatch(r"\d+(e\d+)?", k[:8]) else k[:8]) for k in keys]
    return re.compile("|".join(keys) + r"|(?<![0-9a-z])(?:" + "|".join(short) + r")(?![0-9a-z])", re.I)


_DROP = object()
_KEYLIKE = re.compile(r"[0-9a-fA-F]{8,64}")
_PAIRS = ("bridges", "evidence_edges")     # rows [key, key]: half a link means nothing


def redact(value, hidden):
    """``value`` without anything about the hidden keys, its shapes kept valid. An object naming one leaves
    its list (null when it stands alone in an object, as near), an entry keyed by one goes, a row mixing it
    with other values goes whole, a list of keys loses the element. A copy: ``value`` is left as it was."""
    match = pattern(hidden)
    if match is None:
        return value
    out = _walk(value, match.search, ())
    return type(value)() if out is _DROP else out


def _walk(value, hit, path):
    if isinstance(value, str):
        return _DROP if hit(value) else value
    if isinstance(value, dict):
        out = {}
        for k, child in value.items():
            if isinstance(k, str) and hit(k):
                continue
            new = _walk(child, hit, (*path, k))
            if new is not _DROP:
                out[k] = new
            elif isinstance(child, dict):
                out[k] = None
            elif len(path) >= 2 or path == (None,):
                return _DROP
            # a section of the report never goes for one value: only the value does
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        out, named = [], False
        for child in value:
            new = _walk(child, hit, (*path, None))
            if new is not _DROP:
                out.append(new)
            elif isinstance(child, str):
                named = True
        row = (any(v is not None and not (isinstance(v, str) and _KEYLIKE.fullmatch(v)) for v in out)
               or path[-2:-1] and path[-2] in _PAIRS or path[-1:] == ("nodes",) and "paths" in path)
        return _DROP if named and row else set(out) if isinstance(value, (set, frozenset)) else out
    return value


def redact_report(report: dict, hidden) -> dict:
    """redact, and the findings about a hidden node, whose sentences give its name rather than its key."""
    if not hidden:
        return report
    called = {row.get("name") for section, key in (("nodes", "pk"), ("observers", "id")) for row in report.get(section) or ()
              if row.get(key) in hidden and len(row.get("name") or "") > 3}

    def about(item):
        nodes = item.get("nodes") or ()
        return (nodes and all(pk in hidden for pk in nodes)
                or any(name in v for v in item.values() if isinstance(v, str) for name in called))

    out = redact(report, hidden)
    for holder, key in ((report, "insights"), (report.get("summary") or {}, "problems")):
        if isinstance(holder.get(key), list):
            kept = redact([item for item in holder[key] if not (isinstance(item, dict) and about(item))], hidden)
            (out if holder is report else out["summary"])[key] = kept
    return out


def redact_packets(doc: dict, hidden) -> dict:
    """packets.json without the hidden keys: their own packets and receptions go, their relays stay as
    unknown ones. Packets refer to nodes and observers by index, so both tables are renumbered."""
    if not hidden or not isinstance(doc.get("packets"), list):
        return doc

    def table(rows):
        at, kept = {}, []
        for i, row in enumerate(rows):
            if row[0] not in hidden and row[0] not in aliases:
                at[i] = len(kept)
                kept.append(row)
        return at, kept

    aliases, hit = {alias(k) for k in hidden}, pattern(hidden).search
    node_at, nodes = table(doc.get("nodes") or [])
    obs_at, observers = table(doc.get("observers") or [])
    packets = []
    for p in doc["packets"]:
        if p["o"] is not None and p["o"] not in node_at:
            continue
        rx = [[r[0], obs_at[r[1]], *r[2:]] for r in p["rx"] if r[1] in obs_at]
        if p["rx"] and not rx:
            continue
        tx = []
        for parent, hop, node, conf, cands, alt, alt_conf in p["tx"]:
            node, alt = node_at.get(node), node_at.get(alt)
            tx.append([parent, shorten([hop], hidden)[0], node, 0 if node is None else conf, cands,
                       alt, 0 if alt is None else alt_conf])
        packets.append({**p, "o": node_at.get(p["o"]), "tx": tx, "rx": rx, "nobs": p["nobs"] - len(p["rx"]) + len(rx)})
    # a neighbour whose name quotes the hidden key keeps its row, under the start of its own key
    nodes, observers = ([[r[0], r[0][:ALIAS_HEX], *r[2:]] if hit(r[1] or "") else r for r in rows] for rows in (nodes, observers))
    out = {**doc, "nodes": nodes, "observers": observers, "packets": packets}
    if "count" in doc:
        out["count"] = len(packets)
    return out


def leaks(text: str, hidden, page: bool = False) -> str | None:
    """The first hidden key (or its first 8 characters) a serialised document still names, or None. ``page``:
    HTML, where only a full key counts: its colours and constants are 8 hex digits too, and anybody can make
    a key that starts like one. The page holds the data of dashboard.json, checked in full."""
    if page:
        return next((k for k in hidden if k in text), None)
    match = pattern(hidden, text=True)
    found = match.search(text) if match else None
    return found[0].strip('"') if found else None


def scrub_analysis(an, report: dict, hidden) -> dict:
    """What an analysis is about to publish and to store, without the hidden keys: also those blocked
    while it ran. Returns the report to publish; the analyzer's learned state is filtered in place."""
    if not hidden:
        return report
    gone = {*hidden, *map(alias, hidden)}
    an.region_relays -= gone
    for name, value in an.persist_out.items():
        an.persist_out[name] = ((value[0], [r for r in value[1] if r[0] not in gone and r[1] not in gone])
                                if name == "link_day" else redact(value, hidden))
    # links with an alias stay: they are what follows an anonymous relay from one run to the next
    if (links := getattr(an, "persist_out_links", None)) is not None:
        links["counts"] = {pair: v for pair, v in links["counts"].items() if not hidden & set(pair)}
    an.history_file = redact(getattr(an, "history_file", None), hidden)
    if getattr(an, "packets_file", None):
        an.packets_file = redact_packets(an.packets_file, hidden)
    return redact_report(report, hidden)


def scrub_site(folder: Path, hidden) -> list[str]:
    """Rewrite the published files of a site that still name a hidden key, between two analyses and after
    a restart restored an older site. Returns the files rewritten."""
    match = pattern(hidden, text=True)
    pages = {"index.html": "fr", "index.nl.html": "nl", "index.en.html": "en"}
    folder, done = Path(folder), []
    if match is None:
        return done
    from .alerts import alert_snapshot
    from .render import dashboard_view, pack, publish_vendor, render

    with tempfile.TemporaryDirectory(dir=folder) as temp:
        stage = Path(temp)

        def swap(name, text, previous):
            (stage / name).write_text(text, encoding="utf-8")
            try:
                current = os.path.samestat(previous, (folder / name).stat())
            except OSError:
                current = False
            if current:           # else a newer analysis has just published this file, itself filtered
                (stage / name).replace(folder / name)
                done.append(name)

        def read(name):
            try:
                with (folder / name).open(encoding="utf-8") as stream:
                    return os.fstat(stream.fileno()), stream.read()
            except OSError:
                return None, ""

        dumps = lambda doc: json.dumps(doc, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        stat, text = read("insights-ai.json")
        named = pattern(hidden).search      # the texts hold keys between brackets, never a bare number that looks like one
        if named(text):                     # a text about a hidden node goes whole: its sentences rest on that node
            doc = json.loads(text)
            swap("insights-ai.json", dumps({**doc, "items": {k: v for k, v in doc["items"].items() if not named(dumps(v))}}), stat)
        report = None
        for name, clean in (("report.json", redact_report), ("history.json", redact), ("packets.json", redact_packets),
                            ("alerts.json", redact)):
            stat, text = read(name)
            if match.search(text):
                doc = clean(json.loads(text), hidden)
                report = doc if name == "report.json" else report
                swap(name, dumps(doc), stat)
        if report is None:
            views = [name for name in ("dashboard.json", "dashboard.v2.json", *pages)
                     if leaks(read(name)[1], hidden, page=name.endswith(".html"))]
            report = json.loads(read("report.json")[1] or "null") if views else None
        if report is not None:
            stat = read("alerts.json")[0]
            if stat:
                swap("alerts.json", dumps(alert_snapshot(report)), stat)
            views = {name: read(name) for name in ("dashboard.json", "dashboard.v2.json", *pages)}
            for name, (stat, text) in views.items():
                if stat is None:
                    continue
                if name in pages:
                    page = stage / ("page-" + name)
                    render(report, page, lang=pages[name], ask='"ask":"Merle"' in text, support='"support":true' in text)   # what it offered stays
                    text = page.read_text(encoding="utf-8")
                    publish_vendor(stage, folder)
                else:
                    view = dashboard_view(report)
                    text = dumps(pack(view) if name == "dashboard.v2.json" else view)
                swap(name, text, stat)
    return done


# ------------------------------------------------------------ self-service requests
def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def code_in(name) -> str | None:
    """The one-time code a radio's name carries, whatever its case and what surrounds it: it was typed on a phone."""
    found = CODE.search((name or "").upper())
    return found[0] if found else None


def new_code() -> str:
    while code_in(code := "BML-" + "".join(secrets.choice(ALPHABET) for _ in range(8))) is None:
        pass
    return code


def purge(conn, now: float):
    """Forget the unused codes that expired and the requests finished KEEP_DONE_S ago, as the pages say."""
    conn.execute("DELETE FROM privacy_requests WHERE state='open' AND expires<? OR state IN ('done','cancelled') AND updated<?",
                 (now, now - KEEP_DONE_S))


def create_request(conn, key: str, action: str, now: float, delay_s: float = 0.0, instead=()) -> dict:
    """A new request, waiting for the key's signed advert. The private token follows it; only its hash is kept.
    ``instead``: earlier requests of the same visitor it replaces, if still unproven. Nobody else's ever go:
    anyone can ask for any key, and the owner's code must survive that."""
    purge(conn, now)
    for old in instead:
        conn.execute("DELETE FROM privacy_requests WHERE id=? AND state='open'", (old,))
    if conn.execute("SELECT COUNT(*) FROM privacy_requests WHERE state='open'").fetchone()[0] >= OPEN_ALL:
        raise OverflowError("too many open requests")
    token, code = secrets.token_urlsafe(32), new_code()
    request = {"id": secrets.token_hex(8), "key": key, "action": action, "state": "open", "code": code,
               "created": now, "expires": now + CODE_TTL_S, "erase_after": None}
    conn.execute("INSERT INTO privacy_requests(id, pubkey, action, state, code, token_hash, created, expires, updated, delay_s)"
                 " VALUES (?,?,?,?,?,?,?,?,?,?)", (request["id"], key, action, "open", code, _digest(token), now,
                                                   request["expires"], now, delay_s))
    return {**request, "token": token}


def awaited(conn, key: str, code: str, now: float) -> bool:
    return conn.execute("SELECT 1 FROM privacy_requests WHERE pubkey=? AND code=? AND state='open' AND expires>=?",
                        (key, code, now)).fetchone() is not None


def prove(conn, key: str, code: str, now: float, adv_type: int | None = None) -> str | None:
    """Carry out the request a signed advert has just proven (the caller checked the signature): hiding and
    showing at once, an export for its token, an erasure hidden at once and queued, a claim for its token until the
    next one: whoever holds the radio today owns the page. Returns the action."""
    row = conn.execute("SELECT id, action, delay_s FROM privacy_requests WHERE pubkey=? AND code=? AND state='open' AND expires>=?",
                       (key, code, now)).fetchone()
    if row is None:
        return None
    request, action, delay = row[0], row[1], row[2]
    if action == "show":
        unblock(conn, key, now)
    elif action in ("hide", "erase"):
        block(conn, key, "self", now)
    refused = action == "claim" and adv_type not in (None, *CLAIMED_TYPES)      # nobody had heard it when it was asked
    if action == "claim" and not refused:
        conn.execute("INSERT INTO owners(pubkey, token_hash, since) SELECT pubkey, token_hash, ? FROM privacy_requests WHERE id=?"
                     " ON CONFLICT(pubkey) DO UPDATE SET token_hash=excluded.token_hash, since=excluded.since", (now, request))
    conn.execute("UPDATE privacy_requests SET state=?, updated=?, expires=?, erase_after=? WHERE id=? AND state='open'",
                 ("queued" if action == "erase" else "cancelled" if refused else "done", now, now + EXPORT_TTL_S,
                  now + delay if action == "erase" else None, request))
    return action


def owns(conn, key: str, token: str) -> bool:
    row = conn.execute("SELECT token_hash FROM owners WHERE pubkey=?", (key,)).fetchone()
    return row is not None and hmac.compare_digest(row[0], _digest(token))


def owner_since(conn, key: str) -> float | None:
    row = conn.execute("SELECT since FROM owners WHERE pubkey=?", (key,)).fetchone()
    return row and row[0]


def disown(conn, key: str, token: str | None = None) -> bool:
    """``token``: only the claim it opens, never one proven since."""
    if token is None:
        return conn.execute("DELETE FROM owners WHERE pubkey=?", (key,)).rowcount > 0
    return conn.execute("DELETE FROM owners WHERE pubkey=? AND token_hash=?", (key, _digest(token))).rowcount > 0


_COLUMNS = ("id", "pubkey", "action", "state", "code", "created", "expires", "updated", "erase_after")


def request_of(conn, request: str, token: str) -> dict | None:
    """The request behind a private token, or None: a wrong token and an unknown request look the same."""
    row = conn.execute(f"SELECT token_hash, {', '.join(_COLUMNS)} FROM privacy_requests WHERE id=?", (request,)).fetchone()
    if row is None or not hmac.compare_digest(row[0], _digest(token)):
        return None
    out = dict(zip(_COLUMNS, tuple(row)[1:]))
    out["key"] = out.pop("pubkey")
    return out


def requests(conn, limit: int = 200) -> list[dict]:
    """What the publisher sees: proven requests, and the open ones without their code."""
    rows = conn.execute("SELECT id, pubkey, action, state, created, updated, erase_after FROM privacy_requests"
                        " ORDER BY CASE state WHEN 'queued' THEN 0 WHEN 'open' THEN 1 ELSE 2 END, updated DESC LIMIT ?",
                        (limit,)).fetchall()
    return [dict(zip(("id", "key", "action", "state", "created", "updated", "erase_after"), row)) for row in rows]


def queue_erase(conn, key: str, now: float):
    """The publisher's own erasure: hidden at once, erased by the next queue job. One already queued keeps its
    date: its owner was told that "show" undoes it until then."""
    block(conn, key, "owner", now)
    if conn.execute("SELECT 1 FROM privacy_requests WHERE pubkey=? AND state='queued'", (key,)).fetchone():
        return
    conn.execute("INSERT INTO privacy_requests(id, pubkey, action, state, code, token_hash, created, expires, updated, erase_after)"
                 " VALUES (?,?,'erase','queued','','',?,?,?,?)", (secrets.token_hex(8), key, now, now, now, now))


def due(conn, now: float) -> list[str]:
    return [r[0] for r in conn.execute("SELECT DISTINCT pubkey FROM privacy_requests WHERE state='queued' AND erase_after<=?", (now,))]


def finish(conn, key: str, now: float):
    conn.execute("UPDATE privacy_requests SET state='done', updated=? WHERE pubkey=? AND state='queued'", (now, key))


# ------------------------------------------------------------------ erasure
BATCH = 500
WINDOW = 200_000


def _open(path):
    """A database of this deployment for writing, or None when it does not exist."""
    if path is None or not database.exists(path):
        return None
    schema = database.schema_for(path)
    return database.Postgres(schema) if schema else sqlite3.connect(str(path), timeout=60)


def _hashes(conn, key: str) -> set[str]:
    """Packets that carry the key itself: its adverts (forged ones too), logins and discovery answers."""
    found = {r[0] for r in conn.execute("SELECT hash FROM adverts WHERE pubkey=?", (key,))}
    found |= {r[0] for r in conn.execute("SELECT hash FROM packets WHERE origin=?", (key,))}
    for h, fields in conn.execute("SELECT hash, fields_json FROM packets WHERE payload_type IN (7, 11) AND fields_json LIKE ?",
                                  (f"%{key[:16]}%",)).fetchall():
        if names(json.loads(fields or "{}"), {key}):
            found.add(h)
    return found


def _batches(items):
    items = sorted(items)
    for i in range(0, len(items), BATCH):
        yield items[i:i + BATCH], ",".join("?" * len(items[i:i + BATCH]))


def _erase_mesh(conn, key, apply, out):
    hashes = _hashes(conn, key)
    out["packets"] = len(hashes)
    out["receptions_of_its_packets"] = sum(
        conn.execute(f"SELECT COUNT(*) FROM observations WHERE hash IN ({marks})", batch).fetchone()[0]
        for batch, marks in _batches(hashes))
    out["receptions_as_observer"] = conn.execute("SELECT COUNT(*) FROM observations WHERE observer=?", (key,)).fetchone()[0]
    out["directory_rows"] = sum(conn.execute(q, (key,)).fetchone()[0] for q in (
        "SELECT COUNT(*) FROM nodes WHERE pubkey=?", "SELECT COUNT(*) FROM observers WHERE id=?"))
    out["owner"] = conn.execute("SELECT COUNT(*) FROM owners WHERE pubkey=?", (key,)).fetchone()[0]
    if not apply:
        return
    for batch, marks in _batches(hashes):
        for table in ("observations", "adverts", "packets"):
            conn.execute(f"DELETE FROM {table} WHERE hash IN ({marks})", batch)
        conn.commit()
    if out["receptions_as_observer"]:
        heard = {r[0] for r in conn.execute("SELECT DISTINCT hash FROM observations WHERE observer=?", (key,))}
        # by slices of ids, each its own transaction: the live collector keeps writing beside this
        low, high = conn.execute("SELECT MIN(id), MAX(id) FROM observations").fetchone()
        for start in range(low, high + 1, WINDOW):
            conn.execute("DELETE FROM observations WHERE id>=? AND id<? AND observer=?", (start, start + WINDOW, key))
            conn.commit()
        for batch, marks in _batches(heard):       # packets nobody else heard
            conn.execute(f"DELETE FROM packets WHERE hash IN ({marks}) AND NOT EXISTS (SELECT 1 FROM observations o WHERE o.hash=packets.hash)"
                         " AND NOT EXISTS (SELECT 1 FROM adverts a WHERE a.hash=packets.hash)", batch)
            conn.commit()
    conn.execute("DELETE FROM nodes WHERE pubkey=?", (key,))
    conn.execute("DELETE FROM observers WHERE id=?", (key,))
    disown(conn, key)
    if has_table(conn, "observer_sources"):
        conn.execute("DELETE FROM observer_sources WHERE observer=?", (key,))
    conn.commit()


def _erase_state(conn, key, apply, out):
    pair = (key, alias(key))
    for table, where, args in (("node_history", "pubkey IN (?,?)", pair), ("hourly", "scope IN (?,?)", pair),
                               ("link_memory", "tx IN (?,?) OR rx IN (?,?)", pair * 2),
                               ("link_days", "tx IN (?,?) OR rx IN (?,?)", pair * 2)):
        if not has_table(conn, table):
            continue
        out[table] = out.get(table, 0) + conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", args).fetchone()[0]
        if apply:
            conn.execute(f"DELETE FROM {table} WHERE {where}", args)
            conn.commit()
    if has_table(conn, "model_state"):
        match = pattern({key})
        for name, value in conn.execute("SELECT name, value_json FROM model_state").fetchall():
            if match.search(value):
                out["model_state"] = out.get("model_state", 0) + 1
                if apply:
                    conn.execute("UPDATE model_state SET value_json=? WHERE name=?",
                                 (json.dumps(redact(json.loads(value), {key}), separators=(",", ":")), name))
                    conn.commit()


def _erase_push(conn, key, apply, out):
    if not has_table(conn, "subscriptions"):
        return
    out["push_follows"] = 0
    for endpoint, seen, watch in conn.execute("SELECT endpoint, seen, watch FROM subscriptions").fetchall():
        if key not in seen and key not in watch:
            continue
        out["push_follows"] += 1
        if apply:
            # a grouped notice "repeaters:a,b" loses the key only: without it the notice would be sent again
            seen = [head + ":" + ",".join(k for k in tail.split(",") if k != key) if sep else head
                    for head, sep, tail in (item.partition(":") for item in json.loads(seen))]
            conn.execute("UPDATE subscriptions SET seen=?, watch=? WHERE endpoint=?",
                         (json.dumps([s for s in seen if not s.endswith(":")]),
                          json.dumps([k for k in json.loads(watch or "[]") if k != key]), endpoint))
    if apply:
        conn.commit()


def _mask(item_json: str, key: str) -> str:
    return re.sub(re.escape(key[:8]) + "[0-9a-f]*", key[:ALIAS_HEX], item_json, flags=re.I)


def mask_upload(row: dict, hears: list[dict], hidden):
    """A wardrive upload before it is stored: a hidden repeater it heard keeps the start of its key only."""
    for h in hears:
        if (key := h.get("pubkey")) in hidden:
            h.update(pubkey=None, hop=h["hop"][:ALIAS_HEX])
            row["item_json"] = _mask(row["item_json"], key)


def _erase_wardrive(conn, key, apply, out):
    """The node as a repeater heard by a wardrive: the measure is the contributor's and stays, with the
    three bytes every path carries."""
    if not has_table(conn, "hears"):
        return
    ids = {r[0] for r in conn.execute("SELECT sample_id FROM hears WHERE pubkey=?", (key,))}
    ids |= {r[0] for r in conn.execute("SELECT id FROM samples WHERE LOWER(item_json) LIKE ?", (f"%{key[:16]}%",))}
    out["wardrive_measures_naming_it"] = len(ids)
    if apply:
        for batch, marks in _batches(ids):
            conn.execute(f"UPDATE hears SET pubkey=NULL, hop=SUBSTR(hop,1,{ALIAS_HEX}) WHERE pubkey=? AND sample_id IN ({marks})",
                         (key, *batch))
            for i, item in conn.execute(f"SELECT id, item_json FROM samples WHERE id IN ({marks})", batch).fetchall():
                conn.execute("UPDATE samples SET item_json=? WHERE id=?", (_mask(item, key), i))
            conn.commit()


def _erase_compute(key, apply, out):
    """Map inputs shared with the volunteer workers: kept by content, they list the repeaters and their places."""
    if os.environ.get("BEMESH_COMPUTE_ENABLED") != "1":
        return
    from .compute import grid, service
    store, files = service.store_from_env(), service.spaces_from_env()
    with store.connect() as conn:
        digests = [row["digest"] for row in conn.execute("SELECT digest FROM blobs").fetchall()]
    out["shared_map_inputs"] = 0
    for digest in digests:
        body = io.BytesIO()
        try:
            files.get_to(grid.blob_key(digest), body, 64 << 20)
        except S3Error as exc:
            if exc.status != 404:
                raise
            continue
        if key.encode() not in gzip.decompress(body.getvalue()):
            continue
        out["shared_map_inputs"] += 1
        if apply:
            files.delete(grid.blob_key(digest))
            with store.connect(write=True) as conn:      # so an equal input is sent again
                conn.execute("DELETE FROM blobs WHERE digest=?", (digest,))


def _wardrive_own(path, key, method):
    """What the node's owner uploaded with it (WardriveStore.erase and export_own): the sessions opened with the full
    key and what they sent. An upload may declare 8 digits of the key only, which anybody can match with a key made
    for it: too little to hand over somebody's movements, or to delete them. The publisher, who can ask for more
    proof, has ``wardrive-erase --contact`` for those."""
    from .wardrive import WardriveStore
    if path is None or not database.exists(path) or not hasattr(WardriveStore, method):
        return None
    store = WardriveStore(path)
    try:
        return getattr(store, method)(radio=key)
    finally:
        store.close()


def _erase_private(conn, key, apply, out):
    if not has_table(conn, "receptions"):
        return
    for table, where, args in (("receptions", "LOWER(radio_pubkey)=? OR raw_hex LIKE ?", (key, f"%{key}%")),
                               ("heartbeats", "LOWER(detail_json) LIKE ?", (f"%{key}%",))):
        out["private_" + table] = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", args).fetchone()[0]
        if apply:
            conn.execute(f"DELETE FROM {table} WHERE {where}", args)
            conn.commit()


def _erase_assistant(conn, key, apply, out):
    """The AI texts that name the node, and the facts sent for the one still being written: without them its
    answer is refused (assistant/insights.py: check)."""
    row = conn.execute("SELECT value FROM state WHERE key='insights'").fetchone() if has_table(conn, "state") else None
    if row is None:
        return
    state, hit = json.loads(row[0]), pattern({key}).search
    items = {kind: item for kind, item in (state.get("items") or {}).items() if not hit(json.dumps(item))}
    batch = state.get("batch")
    facts = [fact for fact in (batch or {}).get("facts") or () if not hit(json.dumps(fact))]
    out["ai_texts"] = len(state.get("items") or ()) - len(items) + len((batch or {}).get("facts") or ()) - len(facts)
    if apply and out["ai_texts"]:
        conn.execute("UPDATE state SET value=? WHERE key='insights'",
                     (json.dumps({**state, "items": items, "batch": batch and {**batch, "facts": facts}}),))
        conn.commit()


def _erase_support(conn, key, apply, out):
    """The requests, on the site, by mail or by telephone (support.py): the message is its writer's and stays, without the key. The
    copies in the mailbox itself are out of reach: they leave with their request."""
    if not has_table(conn, "threads"):
        return
    whole, hidden, n = re.compile(key, re.I), "[…]", 0
    for table, row_id, columns in (("threads", "id", ("contact", "transcript")), ("messages", "id", ("body",)), ("answers", "id", ("question", "answer")),
                                   ("steps", "id", ("detail",)), ("letters", "thread", ("name", "subject")), ("calls", "call", ("words",))):
        if not has_table(conn, table):      # a database older than the support team
            continue
        for column in columns:
            for row, value in conn.execute(f"SELECT {row_id}, {column} FROM {table} WHERE LOWER({column}) LIKE ?", (f"%{key}%",)).fetchall():
                n += 1
                if apply:
                    conn.execute(f"UPDATE {table} SET {column}=? WHERE {row_id}=?", (whole.sub(hidden, value), row))
    # a letter not sent yet is quoted-printable: a line may end in the middle of the key
    folded = re.compile("(?:=\r?\n)?".join(key), re.I)
    for row, raw in conn.execute("SELECT id, raw FROM mail_out WHERE raw<>''").fetchall() if has_table(conn, "mail_out") else ():
        if folded.search(raw):
            n += 1
            if apply:
                conn.execute("UPDATE mail_out SET raw=? WHERE id=?", (folded.sub("[...]", raw), row))
    for row, value in conn.execute("SELECT id, context FROM threads WHERE context LIKE ?", (f'%"{key[:8]}"%',)).fetchall():
        n += 1
        if apply:
            conn.execute("UPDATE threads SET context=? WHERE id=?", (json.dumps({k: v for k, v in json.loads(value).items() if k != "relay"}), row))
    out["support"] = n
    if apply:
        conn.commit()


def _erase_repeaters(conn, key, apply, out):
    """What its owner wrote and photographed (repeaters.py, scans.py): serve deletes it too, within the minute, while it
    runs with that page on. The pictures and the 3D model are in a bucket only it can open: it empties the ``trash``."""
    if has_table(conn, "sheets"):
        out["repeater_sheet"] = conn.execute("SELECT COUNT(*) FROM sheets WHERE pubkey=?", (key,)).fetchone()[0]
        if apply:
            conn.execute("DELETE FROM sheets WHERE pubkey=?", (key,))
            conn.commit()
    if has_table(conn, "scans"):
        from .scans import wipe
        out["repeater_scan"] = sum(conn.execute(f"SELECT COUNT(*) FROM {table} WHERE pubkey=?", (key,)).fetchone()[0] for table in ("scans", "parts", "models"))
        if apply:
            wipe(conn, key, time.time())
            conn.commit()


def erase(key: str, mesh, states=(), push=None, wardrive=None, private=None, assistant=None, support=None, repeaters=None, apply=False) -> dict:
    """Delete everything kept about one key, database by database, in small transactions. Without ``apply``
    only counts it. The key must already be blocked, or the next packet would bring it back; it stays on the
    list, the one thing kept about it."""
    out: dict = {}
    with closing(connect(mesh)) as conn:
        if apply and key not in blocked(conn):
            raise ValueError("block the key first: the next packet it sends would bring it back")
        _erase_mesh(conn, key, apply, out)
        _erase_state(conn, key, apply, out)      # a single-store installation keeps its state here
    for paths, step in ((states, _erase_state), ((push,), _erase_push), ((wardrive,), _erase_wardrive),
                        ((private,), _erase_private), ((assistant,), _erase_assistant), ((support,), _erase_support),
                        ((repeaters,), _erase_repeaters)):
        for path in paths:
            conn = _open(path)
            if conn is not None:
                with closing(conn):
                    step(conn, key, apply, out)
    if apply and (own := _wardrive_own(wardrive, key, "erase")) is not None:
        out["wardrive_uploads"] = own
    _erase_compute(key, apply, out)
    return out


# ------------------------------------------------------------------- export
def export(key: str, mesh, states=(), wardrive=None, now: float | None = None, limit: int | None = None, repeaters=None) -> dict:
    """Everything kept about one key, for the person who proved it is theirs: never a packet somebody else
    sent, except what the key's own station heard. ``limit`` caps each list (named in ``truncated``)."""
    out: dict = {"key": key, "generated": time.time() if now is None else now, "truncated": []}

    def rows(conn, name, query, args):
        got = conn.execute(query + (" LIMIT ?" if limit else ""), (*args, limit + 1) if limit else args)
        columns = [c[0] for c in got.description]
        got = [dict(zip(columns, tuple(r))) for r in got.fetchall()]
        if limit and len(got) > limit:
            out["truncated"].append(name)
            got = got[:limit]
        out[name] = out.get(name, []) + got

    def state(conn):
        if has_table(conn, "node_history"):
            rows(conn, "availability", "SELECT r.ts, h.p_alive, h.relays_1h, h.relays_24h, h.tx_index, h.status, h.importance"
                 " FROM node_history h JOIN runs r ON r.id=h.run_id WHERE h.pubkey=? ORDER BY r.ts DESC", (key,))
            rows(conn, "activity_per_hour", "SELECT hour*3600 AS ts, metric, value FROM hourly WHERE scope=? ORDER BY hour DESC", (key,))
            rows(conn, "links", "SELECT tx, rx, w, uniq, n, last_ts FROM link_memory WHERE tx=? OR rx=? ORDER BY last_ts DESC", (key, key))
            rows(conn, "links_per_day", "SELECT * FROM link_days WHERE tx=? OR rx=? ORDER BY day_end DESC", (key, key))

    with closing(connect(mesh)) as conn:
        rows(conn, "directory", "SELECT * FROM nodes WHERE pubkey=?", (key,))
        rows(conn, "observer", "SELECT * FROM observers WHERE id=?", (key,))
        if has_table(conn, "observer_sources"):
            rows(conn, "observer_sources", "SELECT source, first_seen, last_seen FROM observer_sources WHERE observer=?", (key,))
        rows(conn, "block_list", "SELECT since, origin FROM blocked WHERE pubkey=?", (key,))
        rows(conn, "requests", "SELECT action, state, created, updated, erase_after FROM privacy_requests"
             " WHERE pubkey=? AND state<>'open' ORDER BY created DESC", (key,))
        rows(conn, "owner", "SELECT since FROM owners WHERE pubkey=?", (key,))
        rows(conn, "adverts", "SELECT a.hash, a.first_seen, a.claimed_ts, a.sig_ok, a.zero_hop, p.raw_hex, p.fields_json"
             " FROM adverts a LEFT JOIN packets p ON p.hash=a.hash WHERE a.pubkey=? ORDER BY a.first_seen DESC", (key,))
        rows(conn, "receptions_of_its_adverts", "SELECT o.hash, o.observer, o.ts, o.snr, o.rssi, o.path, o.hops, o.source"
             " FROM adverts a JOIN observations o ON o.hash=a.hash WHERE a.pubkey=? ORDER BY o.ts DESC", (key,))
        rows(conn, "receptions_as_observer", "SELECT hash, ts, snr, rssi, path, hops, radio, source"
             " FROM observations WHERE observer=? ORDER BY ts DESC", (key,))
        state(conn)
    for path in states:
        conn = _open(path)
        if conn is not None:
            with closing(conn):
                state(conn)
    if (conn := _open(repeaters)) is not None:
        with closing(conn):
            if has_table(conn, "sheets"):
                rows(conn, "repeater_sheet", "SELECT sheet, updated, state FROM sheets WHERE pubkey=?", (key,))
            if has_table(conn, "scans"):
                rows(conn, "repeater_scan", "SELECT state, updated, note, (SELECT COUNT(*) FROM parts p WHERE p.pubkey=s.pubkey AND p.part>=0) AS photos"
                     " FROM scans s WHERE pubkey=?", (key,))
                rows(conn, "repeater_model", "SELECT id, created, size FROM models WHERE pubkey=?", (key,))
    if (own := _wardrive_own(wardrive, key, "export_own")) is not None:
        out["wardrive_uploads"] = own
    return out
