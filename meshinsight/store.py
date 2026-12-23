"""Local SQLite packet store: our own copy of the raw radio evidence.

Every collector (CoreScope/ON8AR, MQTT, local companion radio, JSONL import)
normalises to the same three things: a raw packet (decoded locally), an
observation (who heard it, when, with which path/SNR/RSSI) and observer
metadata. Analyzers only ever read this store, never an analyzer's derived
fields, so ON8AR becomes one interchangeable feed among others. A reception that
several sources bring is one observation; ``observer_sources`` keeps who brought it.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path

from . import database, decoder, privacy
from .ed25519 import verify as ed_verify

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS packets (
    hash TEXT PRIMARY KEY,
    first_seen REAL NOT NULL,
    route_type INTEGER, payload_type INTEGER, payload_ver INTEGER,
    hash_size INTEGER, transport INTEGER,
    payload_len INTEGER, raw_hex TEXT NOT NULL,
    origin TEXT, fields_json TEXT
);
CREATE INDEX IF NOT EXISTS ix_packets_seen ON packets(first_seen);
CREATE TABLE IF NOT EXISTS observations (
    id INTEGER PRIMARY KEY,
    hash TEXT NOT NULL,
    observer TEXT NOT NULL,
    ts REAL NOT NULL,
    snr REAL, rssi REAL,
    path TEXT NOT NULL DEFAULT '',
    hops INTEGER NOT NULL DEFAULT 0,
    hash_size INTEGER NOT NULL DEFAULT 1,
    radio TEXT,
    direction TEXT,
    source TEXT NOT NULL,
    ext_id TEXT NOT NULL,
    UNIQUE(source, ext_id)
);
CREATE INDEX IF NOT EXISTS ix_obs_ts ON observations(ts);
CREATE INDEX IF NOT EXISTS ix_obs_hash ON observations(hash);
CREATE TABLE IF NOT EXISTS observers (
    id TEXT PRIMARY KEY, name TEXT, iata TEXT, lat REAL, lon REAL,
    last_seen REAL, noise_floor REAL, model TEXT, firmware TEXT, radio TEXT,
    source TEXT, updated REAL
);
CREATE TABLE IF NOT EXISTS observer_sources (
    observer TEXT NOT NULL, source TEXT NOT NULL, first_seen REAL NOT NULL, last_seen REAL NOT NULL,
    PRIMARY KEY (observer, source)
);
CREATE TABLE IF NOT EXISTS nodes (
    pubkey TEXT PRIMARY KEY, name TEXT, adv_type INTEGER, lat REAL, lon REAL,
    first_seen REAL, last_advert REAL, advert_count INTEGER DEFAULT 0,
    last_claimed_ts INTEGER, clock_skew_s REAL, sig_ok INTEGER, sig_bad INTEGER DEFAULT 0,
    source TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS adverts (
    hash TEXT PRIMARY KEY, pubkey TEXT NOT NULL, first_seen REAL NOT NULL,
    claimed_ts INTEGER, sig_ok INTEGER, zero_hop INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_adverts_pk ON adverts(pubkey, first_seen);
CREATE TABLE IF NOT EXISTS cursors (source TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY, ts REAL NOT NULL, score REAL, pillars_json TEXT, summary_json TEXT
);
CREATE TABLE IF NOT EXISTS node_history (
    run_id INTEGER NOT NULL, pubkey TEXT NOT NULL, p_alive REAL, relays_1h REAL,
    relays_24h REAL, tx_index REAL, status TEXT, importance REAL,
    PRIMARY KEY (run_id, pubkey)
);
CREATE TABLE IF NOT EXISTS hourly (
    hour INTEGER NOT NULL, scope TEXT NOT NULL, metric TEXT NOT NULL, value REAL,
    PRIMARY KEY (hour, scope, metric)
);
CREATE TABLE IF NOT EXISTS ingest_stats (
    source TEXT NOT NULL, ts REAL NOT NULL, packets INTEGER, observations INTEGER,
    new_packets INTEGER, decode_errors INTEGER, hash_mismatch INTEGER
);
CREATE TABLE IF NOT EXISTS model_state (
    name TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS link_memory (
    tx TEXT NOT NULL, rx TEXT NOT NULL, w REAL NOT NULL, uniq REAL NOT NULL, n INTEGER NOT NULL,
    last_ts REAL NOT NULL, PRIMARY KEY (tx, rx)
);
CREATE TABLE IF NOT EXISTS link_days (
    day_end REAL NOT NULL, tx TEXT NOT NULL, rx TEXT NOT NULL, d REAL, kinds TEXT NOT NULL,
    y TEXT NOT NULL, rc TEXT NOT NULL, n_y INTEGER NOT NULL, n_rc INTEGER NOT NULL, att INTEGER, succ INTEGER,
    PRIMARY KEY (day_end, tx, rx)
);
CREATE INDEX IF NOT EXISTS ix_node_history_pk ON node_history(pubkey, run_id);
CREATE INDEX IF NOT EXISTS ix_runs_ts ON runs(ts);
CREATE INDEX IF NOT EXISTS ix_hourly_scope ON hourly(scope, metric, hour);
""" + privacy.SCHEMA.lstrip()


def _path_to_text(path: list[str]) -> str:
    return ",".join(path)


def text_to_path(text: str) -> list[str]:
    return [h for h in text.split(",") if h] if text else []


class Store:
    def __init__(self, path: str | Path, verify_signatures: bool = True):
        self.path = Path(path)
        self.schema = database.schema_for(path)
        if self.schema:
            self.conn = database.Postgres(self.schema)
            if self.schema == "mesh":
                privacy.ensure(self.conn)
        else:
            self.conn = sqlite3.connect(str(self.path), timeout=60, uri=True)
            self.conn.row_factory = sqlite3.Row
            self.conn.executescript(SCHEMA)
            if "direction" not in {row["name"] for row in self.conn.execute("PRAGMA table_info(observations)")}:
                self.conn.execute("BEGIN IMMEDIATE")
                if "direction" not in {row["name"] for row in self.conn.execute("PRAGMA table_info(observations)")}:
                    self.conn.execute("ALTER TABLE observations ADD COLUMN direction TEXT")
                self.conn.commit()
        self.verify_signatures = verify_signatures
        self.blocklist = None       # a privacy.Blocklist when the list lives in another store (the MQTT journal)
        self._hidden, self._hidden_due = {}, 0.0
        self.ciphertext_days = None     # config ciphertext_days: how long encrypted payloads are kept (None: no limit)
        self._pending = 0
        # source names, most trusted first (the order of the config): where two of them describe the same
        # observer or node, the first one's word stands and the others only fill what it leaves empty
        self.source_order: list[str] = []
        self._offered: dict[tuple[str, str], list[float]] = {}   # (observer, source): first and last reception
        self._state_table = "model_state"      # the collector's own, once its database is attached
        self.provenance = self._open_provenance()

    def _open_provenance(self) -> bool:
        """Create ``observer_sources`` where the store predates it (PostgreSQL runs no DDL on opening) and
        fill it once from the receptions already stored. Knowing who supplies what is worth less than
        collecting: a role that may not create the table loses the first, not the second."""
        try:
            if self.schema and not self._exists(f"{self.schema}.observer_sources"):
                self.conn.execute("BEGIN IMMEDIATE")      # named schema: pg_temp comes first in the search path
                self.conn.execute(database.ddl(f"""CREATE TABLE IF NOT EXISTS {self.schema}.observer_sources (
                    observer TEXT NOT NULL, source TEXT NOT NULL, first_seen REAL NOT NULL, last_seen REAL NOT NULL,
                    PRIMARY KEY (observer, source))"""))
                self.conn.commit()
            if (self.conn.execute("SELECT 1 FROM observer_sources LIMIT 1").fetchone() is None
                    and self.conn.execute("SELECT 1 FROM observations LIMIT 1").fetchone() is not None):
                self.conn.execute("INSERT INTO observer_sources(observer, source, first_seen, last_seen) "
                                  "SELECT observer, source, MIN(ts), MAX(ts) FROM observations GROUP BY observer, source "
                                  "ON CONFLICT DO NOTHING")
                self.conn.commit()
            return True
        except database.errors() as exc:
            self.rollback()
            print(f"[store] sources of each observer are not recorded: {exc}", file=sys.stderr)
            return False

    def sources_since(self, since: float) -> list:
        """[(observer, source, its last reception there)] since ``since``; nothing where the table could not be made."""
        return self.conn.execute("SELECT observer, source, last_seen FROM observer_sources WHERE last_seen >= ?",
                                 (since,)).fetchall() if self.provenance else []

    def _exists(self, table: str) -> bool:
        return self.conn.execute("SELECT to_regclass(?)", (table,)).fetchone()[0] is not None

    def attach_observations(self, path: str | Path):
        """Read the collector's raw data while keeping derived state in this store."""
        schema = database.schema_for(path)
        if isinstance(self.conn, database.Postgres):
            if not schema or schema == self.schema:
                raise ValueError("The collector must use a separate PostgreSQL schema")
            privacy.ensure(self.conn, schema)
        else:
            if schema:
                raise ValueError("The collector and analysis must use the same database backend")
            source = Path(path).resolve(strict=True).as_uri() + "?mode=ro"
            self.conn.execute("ATTACH DATABASE ? AS feed", (source,))
            schema = "feed"
        for table in ("nodes", "observers", "packets", "observations", "adverts", "ingest_stats"):
            self.conn.execute(f"CREATE TEMP VIEW {table} AS SELECT * FROM {schema}.{table}")
        # a collector copied before the block list existed has none: this store's own, empty, answers then
        if self.schema or self.conn.execute("SELECT 1 FROM feed.sqlite_master WHERE name='blocked'").fetchone():
            self.conn.execute(f"CREATE TEMP VIEW blocked AS SELECT * FROM {schema}.blocked")
        self._state_table = f"{schema}.model_state"
        # a collector database no newer version has opened yet has no provenance: this store's own table is empty
        if (self._exists(f"{schema}.observer_sources") if self.schema else self.conn.execute(
                "SELECT 1 FROM feed.sqlite_master WHERE name='observer_sources'").fetchone()):
            self.conn.execute(f"CREATE TEMP VIEW observer_sources AS SELECT * FROM {schema}.observer_sources")
            self.provenance = True

    def hidden(self):
        """The hidden keys (privacy.py), re-read every privacy.LIST_TTL_S seconds."""
        if time.monotonic() >= self._hidden_due:
            self._hidden = self.blocklist.keys() if self.blocklist else privacy.blocked(self.conn)
            self._hidden_due = time.monotonic() + privacy.LIST_TTL_S
        return self._hidden

    def close(self):
        self.commit()
        self.conn.close()

    # ------------------------------------------------------------------ cursors
    def get_cursor(self, source: str) -> str | None:
        row = self.conn.execute("SELECT value FROM cursors WHERE source=?", (source,)).fetchone()
        return row[0] if row else None

    def set_cursor(self, source: str, value: str):
        self.conn.execute("INSERT INTO cursors(source, value) VALUES (?, ?) ON CONFLICT(source) DO UPDATE SET value=excluded.value", (source, value))

    # -------------------------------------------------------------- model state
    def get_collector_state(self, name: str):
        """What a collecting job saved with put_state, read from the attached collector database if any."""
        return self.get_state(name, self._state_table)

    def get_state(self, name: str, table: str = "model_state"):
        """Learned model parameters saved by an earlier run (warm starts), or None."""
        row = self.conn.execute(f"SELECT value_json FROM {table} WHERE name=?", (name,)).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row[0])
        except ValueError:
            return None

    def put_state(self, name: str, value):
        if value is None:
            self.conn.execute("DELETE FROM model_state WHERE name=?", (name,))
            return
        self.conn.execute("INSERT INTO model_state(name, value_json, updated) VALUES (?, ?, ?) "
                          "ON CONFLICT(name) DO UPDATE SET value_json=excluded.value_json, updated=excluded.updated",
                          (name, json.dumps(value, separators=(",", ":"), allow_nan=False), time.time()))

    # -------------------------------------------------------------- link memory
    # Confident links seen by the memory-free resolver pass, decayed with a half-life, so a link
    # heard last week still helps today's 1-byte hops. Pairs are stored with tx < rx.
    def decayed_links(self, now: float, half_life_s: float) -> dict[tuple[str, str], tuple[float, float]]:
        out = {}
        for tx, rx, w, uniq, last in self.conn.execute("SELECT tx, rx, w, uniq, last_ts FROM link_memory"):
            k = 0.5 ** (max(0.0, now - last) / half_life_s)
            out[(tx, rx)] = (w * k, uniq * k)
        return out

    def link_last_seen(self) -> dict[tuple[str, str], float]:
        return {(tx, rx): last for tx, rx, last in self.conn.execute("SELECT tx, rx, last_ts FROM link_memory")}

    def add_link_evidence(self, counts: dict, now: float, half_life_s: float, floor: float = 0.05):
        """Add ``counts`` {(a, b): (w, uniq)} to the stored links, each decayed to ``now`` first, and
        drop the links whose weight fell under ``floor``. A link that gets nothing keeps its row
        as it is: ``last_ts`` is when the link was last seen, and its weight decays from there."""
        rows = {(tx, rx): (w, uniq, n, last) for tx, rx, w, uniq, n, last in
                self.conn.execute("SELECT tx, rx, w, uniq, n, last_ts FROM link_memory")}
        decay = lambda last: 0.5 ** (max(0.0, now - last) / half_life_s)
        added: dict[tuple[str, str], list] = {}
        for (a, b), (w, uniq) in counts.items():
            got = added.setdefault((a, b) if a < b else (b, a), [0.0, 0.0])
            got[0] += w
            got[1] += uniq
        upserts = []
        for key, (w, uniq) in added.items():
            w0, u0, n0, last = rows.get(key, (0.0, 0.0, 0, now))
            k = decay(last)
            upserts.append((*key, w0 * k + w, u0 * k + uniq, n0 + 1, now))
        self.conn.executemany(
            "INSERT INTO link_memory(tx, rx, w, uniq, n, last_ts) VALUES (?,?,?,?,?,?) ON CONFLICT(tx, rx) DO UPDATE SET "
            "w=excluded.w, uniq=excluded.uniq, n=excluded.n, last_ts=excluded.last_ts", [u for u in upserts if u[2] >= floor])
        self.conn.executemany("DELETE FROM link_memory WHERE tx=? AND rx=?",
                              [key for key, (w, _u, _n, last) in rows.items() if key not in added and w * decay(last) < floor])

    def clear_link_memory(self):
        self.conn.execute("DELETE FROM link_memory")

    # ------------------------------------------------------------- link history
    # The radio model's links of non-overlapping 24 h windows (learn.compact_link rows), kept for
    # the learned layer, which trains on every day the store has seen.
    def link_day_ends(self) -> list[float]:
        return [r[0] for r in self.conn.execute("SELECT DISTINCT day_end FROM link_days ORDER BY day_end")]

    def put_link_day(self, day_end: float, rows: list[tuple]):
        """``rows``: (tx, rx, d, kinds, y, rc, n_y, n_rc, att, succ) as learn.compact_link gives them."""
        self.conn.execute("DELETE FROM link_days WHERE day_end=?", (day_end,))
        self.conn.executemany(
            "INSERT INTO link_days(day_end, tx, rx, d, kinds, y, rc, n_y, n_rc, att, succ) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [(day_end, *r) for r in rows])

    def link_days(self, since: float | None = None):
        q = "SELECT day_end, tx, rx, d, kinds, y, rc, n_y, n_rc, att, succ FROM link_days"
        return self.conn.execute(q + (" WHERE day_end > ?" if since is not None else "") + " ORDER BY tx, rx, day_end",
                                 (since,) if since is not None else ()).fetchall()

    # ---------------------------------------------------------------- observers
    def _yields(self, source: str, owner: str | None) -> bool:
        """Whether ``source`` comes after ``owner`` in the config: it then only fills empty fields. A source
        the config does not name comes last, and between two of those the last writer wins, as ever."""
        rank = {name: i for i, name in enumerate(self.source_order)}
        last = len(rank)
        return owner is not None and rank.get(source, last) > rank.get(owner, last)

    def upsert_observer(self, obs: dict, source: str):
        if obs["id"].lower() in self.hidden():
            return
        greatest = "GREATEST" if self.schema else "MAX"
        row = self.conn.execute("SELECT source FROM observers WHERE id=?", (obs["id"].lower(),)).fetchone()
        first, second = ("observers", "excluded") if row and self._yields(source, row[0]) else ("excluded", "observers")
        fields = ", ".join(f"{c}=COALESCE({first}.{c}, {second}.{c})" for c in
                           ("name", "iata", "lat", "lon", "noise_floor", "model", "firmware", "radio", "source"))
        self.conn.execute(
            f"""INSERT INTO observers(id, name, iata, lat, lon, last_seen, noise_floor, model, firmware, radio, source, updated)
               VALUES (:id, :name, :iata, :lat, :lon, :last_seen, :noise_floor, :model, :firmware, :radio, :source, :updated)
               ON CONFLICT(id) DO UPDATE SET
                 {fields},
                 last_seen={greatest}(COALESCE(excluded.last_seen, 0), COALESCE(observers.last_seen, 0)),
                 updated=excluded.updated""",
            {
                "id": obs["id"].lower(), "name": None if privacy.CODE.fullmatch(obs.get("name") or "") else obs.get("name"), "iata": obs.get("iata"),
                "lat": obs.get("lat"), "lon": obs.get("lon"), "last_seen": obs.get("last_seen"),
                "noise_floor": obs.get("noise_floor"), "model": obs.get("model"),
                "firmware": obs.get("firmware"), "radio": obs.get("radio"),
                "source": source, "updated": time.time(),
            },
        )

    # ------------------------------------------------------------------- nodes
    def seed_node(self, pubkey: str, name: str | None, adv_type: int | None, lat, lon, last_seen: float | None, source: str):
        """Insert identity hints from an external directory, never overriding our own advert decodes."""
        pk = pubkey.lower()
        if pk in self.hidden() or privacy.CODE.fullmatch(name or ""):
            return
        row = self.conn.execute("SELECT source FROM nodes WHERE pubkey=?", (pk,)).fetchone()
        if row and row[0] == "advert":
            return
        value = ("COALESCE(nodes.{0}, excluded.{0})" if row and self._yields(source.removeprefix("seed:"),
                                                                             row[0].removeprefix("seed:")) else "excluded.{0}").format
        self.conn.execute(
            f"""INSERT INTO nodes(pubkey, name, adv_type, lat, lon, first_seen, source)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(pubkey) DO UPDATE SET name={value("name")}, adv_type={value("adv_type")},
                  lat={value("lat")}, lon={value("lon")}, source={value("source")}""",
            (pk, name, adv_type, lat, lon, last_seen, source),
        )

    def _record_advert(self, pkt: decoder.Packet, seen: float, zero_hop: bool):
        f = pkt.fields
        if "pubkey" not in f or "error" in f:
            return
        least, greatest = ("LEAST", "GREATEST") if self.schema else ("MIN", "MAX")
        known = self.conn.execute("SELECT sig_ok FROM adverts WHERE hash=?", (pkt.hash,)).fetchone()
        if known is not None:
            # observations arrive in any order: keep the earliest reception (clock offsets use it)
            self.conn.execute(f"UPDATE adverts SET first_seen = {least}(first_seen, ?), zero_hop = {greatest}(zero_hop, ?) WHERE hash=?",
                              (seen, int(zero_hop), pkt.hash))
            return
        sig_ok = None
        if self.verify_signatures:
            sig_ok = int(ed_verify(bytes.fromhex(f["pubkey"]), decoder.advert_signed_message(f), bytes.fromhex(f["signature"])))
        self.conn.execute(
            "INSERT INTO adverts(hash, pubkey, first_seen, claimed_ts, sig_ok, zero_hop) VALUES (?,?,?,?,?,?)",
            (pkt.hash, f["pubkey"], seen, f["timestamp"], sig_ok, int(zero_hop)),
        )
        if sig_ok == 0:
            self.conn.execute(
                "UPDATE nodes SET sig_bad = COALESCE(sig_bad,0) + 1 WHERE pubkey=?", (f["pubkey"],))
            return  # never let a forged/corrupt advert rename or move a node
        lat, lon = f.get("lat"), f.get("lon")
        if lat is not None and abs(lat) < 1e-6 and abs(lon) < 1e-6:
            lat = lon = None
        skew = seen - f["timestamp"]
        row = self.conn.execute("SELECT last_advert, source FROM nodes WHERE pubkey=?", (f["pubkey"],)).fetchone()
        if row is None or row["source"] != "advert":
            self.conn.execute(
                """INSERT INTO nodes(pubkey, name, adv_type, lat, lon, first_seen, last_advert, advert_count,
                       last_claimed_ts, clock_skew_s, sig_ok, sig_bad, source)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, 0, 'advert')
                   ON CONFLICT(pubkey) DO UPDATE SET name=excluded.name, adv_type=excluded.adv_type,
                       lat=excluded.lat, lon=excluded.lon, first_seen=excluded.first_seen,
                       last_advert=excluded.last_advert, advert_count=1, last_claimed_ts=excluded.last_claimed_ts,
                       clock_skew_s=excluded.clock_skew_s, sig_ok=excluded.sig_ok, sig_bad=0, source='advert'""",
                (f["pubkey"], f.get("name"), f.get("adv_type"), lat, lon, seen, seen, f["timestamp"], skew, sig_ok),
            )
        else:
            newer = seen >= (row["last_advert"] or 0)
            self.conn.execute(
                f"""UPDATE nodes SET advert_count = advert_count + 1,
                       first_seen = {least}(first_seen, ?),
                       name = CASE WHEN ? THEN COALESCE(?, name) ELSE name END,
                       adv_type = CASE WHEN ? THEN COALESCE(?, adv_type) ELSE adv_type END,
                       lat = CASE WHEN ? AND ? IS NOT NULL THEN ? ELSE lat END,
                       lon = CASE WHEN ? AND ? IS NOT NULL THEN ? ELSE lon END,
                       last_advert = {greatest}(last_advert, ?),
                       last_claimed_ts = CASE WHEN ? THEN ? ELSE last_claimed_ts END,
                       clock_skew_s = CASE WHEN ? THEN ? ELSE clock_skew_s END,
                       sig_ok = COALESCE(?, sig_ok)
                   WHERE pubkey = ?""",
                (seen, newer, f.get("name"), newer, f.get("adv_type"), newer, lat, lat, newer, lon, lon,
                 seen, newer, f["timestamp"], newer, skew, sig_ok, f["pubkey"]),
            )

    def _prove(self, f: dict):
        """An advert named by a one-time code (privacy.py) carries out the request it proves, if its signature
        holds. A journal fed from another store's list has no requests: the collector sees the advert too."""
        now = time.time()
        if (self.verify_signatures and self.blocklist is None and privacy.awaited(self.conn, f["pubkey"], f["name"], now)
                and ed_verify(bytes.fromhex(f["pubkey"]), decoder.advert_signed_message(f), bytes.fromhex(f["signature"]))):
            privacy.prove(self.conn, f["pubkey"], f["name"], now)
            self.conn.commit()
            self._hidden_due = 0.0

    # ----------------------------------------------------------------- ingest
    def ingest(self, raw_hex: str, observer: str, ts: float, snr, rssi, source: str,
               ext_id: str | None = None, path: list[str] | None = None, radio: str | None = None,
               expected_hash: str | None = None, direction: str | None = None) -> tuple[bool, bool]:
        """Store one observation. ``raw_hex`` may be the transmission as first heard
        (CoreScope) with ``path`` overriding the per-observation path, or the exact
        bytes this observer received (MQTT / local radio). Returns (new_packet, new_obs).

        An observer that feeds two sources sends each reception twice: the same packet, observer, path and
        direction (sent or heard) already stored from another source is the same reception, whatever its
        time says (the servers stamp up to 10 s apart). It is not stored again and only fills what the first
        one lacked. Within one source, equal rows stay separate: some observers log every copy they hear.
        shortcut: the first source to bring a path keeps it, so when two sources disagree on the number of copies
        the order of arrival decides it; give the sources a rank the day a second one is on in production.
        """
        pkt = decoder.decode(raw_hex)
        if expected_hash and expected_hash.lower() != pkt.hash:
            raise decoder.DecodeError(f"hash mismatch {expected_hash} != {pkt.hash}")
        if pkt.payload_type == decoder.PT_ADVERT and privacy.CODE.fullmatch(pkt.fields.get("name") or ""):
            self._prove(pkt.fields)
            return False, False     # a one-time code is nobody's name: the advert carrying it is never stored
        hidden = self.hidden()
        if hidden and (observer.lower() in hidden or privacy.names(pkt.fields, hidden)):
            return False, False
        if self.schema and not self.conn.in_transaction:
            # one ingesting transaction at a time, or two processes (live beside backfill) could each miss
            # the other's uncommitted copy; SQLite's single writer gives this for free. After the decoding:
            # a refused packet must not leave the lock held until the next commit
            self.conn.execute("BEGIN IMMEDIATE")
        obs_path = pkt.path if path is None else [h.lower() for h in path]
        if pkt.payload_type == decoder.PT_TRACE:
            obs_path = []
        hash_size = pkt.hash_size
        if obs_path:
            hash_size = max(1, len(obs_path[0]) // 2)
        least = "LEAST" if self.schema else "MIN"
        stored, fields = pkt.raw, {k: v for k, v in pkt.fields.items() if k not in ("signature", "appdata")}
        if pkt.payload_type == decoder.PT_ANON_REQ:
            # who logs in to which node is nobody's business, and nothing reads it: header, path and destination only
            stored = pkt.raw[:len(pkt.raw) - len(pkt.payload) + 1]
            fields.pop("sender_pubkey", None)
        # age_ciphertext never goes back before its cursor: what arrives older than the limit is stored without its bytes
        aged = (self.ciphertext_days is not None and pkt.payload_type not in self.READABLE
                and ts <= time.time() - self.ciphertext_days * 86400)
        cur = self.conn.execute(
            """INSERT INTO packets(hash, first_seen, route_type, payload_type, payload_ver, hash_size,
                   transport, payload_len, raw_hex, origin, fields_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING""",
            (pkt.hash, ts, pkt.route_type, pkt.payload_type, pkt.payload_ver, pkt.hash_size,
             int(pkt.transport_codes is not None), len(pkt.payload), "" if aged else stored.hex(), pkt.origin_pubkey,
             json.dumps(fields, separators=(",", ":"))),
        )
        new_packet = cur.rowcount > 0
        if not new_packet:
            emptied = ", raw_hex = ''" if aged else ""
            self.conn.execute(f"UPDATE packets SET first_seen = {least}(first_seen, ?){emptied} WHERE hash = ?",
                              (ts, pkt.hash))
        if pkt.payload_type == decoder.PT_ADVERT:
            self._record_advert(pkt, ts, zero_hop=(len(obs_path) == 0 and pkt.is_flood) or pkt.route_type in (2, 3))
        observer, path_text = observer.lower(), _path_to_text(obs_path)
        seen = self._offered.setdefault((observer, source), [ts, ts])
        seen[:] = min(seen[0], ts), max(seen[1], ts)
        eid = ext_id or f"{pkt.hash}|{observer}|{int(ts)}|{path_text}"
        twin = self.conn.execute(
            f"""SELECT id FROM observations WHERE hash=? AND observer=? AND path=? AND source<>?
                AND COALESCE(direction, '') {"=" if direction == "tx" else "<>"} 'tx' ORDER BY id LIMIT 1""",
            (pkt.hash, observer, path_text, source)).fetchone()
        if twin and self.conn.execute("SELECT 1 FROM observations WHERE source=? AND ext_id=?", (source, eid)).fetchone() is None:
            self.conn.execute(
                """UPDATE observations SET snr=COALESCE(snr, ?), rssi=COALESCE(rssi, ?), radio=COALESCE(radio, ?),
                       direction=COALESCE(direction, ?)
                   WHERE id=? AND (snr IS NULL OR rssi IS NULL OR radio IS NULL OR direction IS NULL)""",
                (snr, rssi, radio, direction, twin[0]))
            self._count_pending()
            return new_packet, False
        cur = self.conn.execute(
            """INSERT INTO observations(hash, observer, ts, snr, rssi, path, hops, hash_size, radio, direction, source, ext_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING""",
            (pkt.hash, observer, ts, snr, rssi, path_text, len(obs_path), hash_size,
             radio, direction, source, eid),
        )
        new_observation = cur.rowcount > 0
        if not new_observation and (direction or radio):
            self.conn.execute(
                """UPDATE observations SET direction=COALESCE(direction, ?), radio=COALESCE(radio, ?)
                   WHERE source=? AND ext_id=? AND ((direction IS NULL AND ? IS NOT NULL) OR (radio IS NULL AND ? IS NOT NULL))""",
                (direction, radio, source, eid, direction, radio),
            )
        self._count_pending()
        return new_packet, new_observation

    def _count_pending(self):
        self._pending += 1
        if self._pending >= 5000:
            self.commit()

    def log_ingest(self, source: str, packets: int, observations: int, new_packets: int, errors: int, mismatches: int):
        self.conn.execute(
            "INSERT INTO ingest_stats(source, ts, packets, observations, new_packets, decode_errors, hash_mismatch) VALUES (?,?,?,?,?,?,?)",
            (source, time.time(), packets, observations, new_packets, errors, mismatches),
        )
        self.commit()

    # --------------------------------------------------------------- retention
    ADVERT_KEEP_DAYS = 60    # signed adverts back the clock history and signature checks
    # clear by design, and read again later: signature proof and scopes, traces, discoveries
    READABLE = (decoder.PT_ADVERT, decoder.PT_TRACE, decoder.PT_CONTROL)
    AGE_SLICE_S = 6 * 3600.0
    AGE_SLICES = 40          # at most ten days of history a pass: the live collector must not stall on the first ones

    def age_ciphertext(self, now: float) -> int:
        """Forget the bytes of the encrypted packets older than ``ciphertext_days`` (None: never), and the
        sender keys of logins stored before they were dropped at ingestion. The row stays, with everything
        the analysis reads: hash, length, route, path, times. The cursor remembers how far earlier passes
        went, so an hourly pass touches an hour of packets and not the whole history."""
        if self.ciphertext_days is None:
            return 0
        cutoff, done = now - self.ciphertext_days * 86400, 0
        start = float(self.get_cursor("ciphertext") or "-inf")
        for _ in range(self.AGE_SLICES):
            # the next packet, not the next slice: one bogus early date must not cost months of empty passes
            start = self.conn.execute("SELECT MIN(first_seen) FROM packets WHERE first_seen >= ?", (start,)).fetchone()[0]
            if start is None or start >= cutoff:
                break
            stop = min(start + self.AGE_SLICE_S, cutoff)
            for h, fields in self.conn.execute("SELECT hash, fields_json FROM packets WHERE first_seen >= ? AND first_seen < ?"
                                               " AND payload_type = ?", (start, stop, decoder.PT_ANON_REQ)).fetchall():
                kept = {k: v for k, v in json.loads(fields or "{}").items() if k not in ("ephemeral_pubkey", "sender_pubkey")}
                self.conn.execute("UPDATE packets SET fields_json=? WHERE hash=?", (json.dumps(kept, separators=(",", ":")), h))
            done += self.conn.execute("UPDATE packets SET raw_hex='' WHERE first_seen >= ? AND first_seen < ? AND raw_hex <> ''"
                                      " AND payload_type NOT IN (?,?,?)", (start, stop, *self.READABLE)).rowcount
            self.set_cursor("ciphertext", repr(stop))
            self.conn.commit()
            start = stop
        return done

    def prune(self, keep_days: float, *, preserve_latest=False, journal=False):
        """``journal``: a short-lived live journal (sources/mqtt.py) keeps no clock history and no
        directory: its adverts, nodes and observers go with the receptions."""
        now = time.time()
        cutoff = now - keep_days * 86400
        # Keep the SQLite rowid high-water mark for a pruned live journal.
        keep_id = " AND id < (SELECT MAX(id) FROM observations)" if preserve_latest else ""
        self.conn.execute("DELETE FROM observations WHERE ts < ?" + keep_id, (cutoff,))
        self.conn.execute("DELETE FROM adverts WHERE first_seen < ?", (cutoff if journal else now - self.ADVERT_KEEP_DAYS * 86400,))
        if journal:
            self.conn.execute("DELETE FROM nodes WHERE COALESCE(last_advert, first_seen, 0) < ?", (cutoff,))
            self.conn.execute("DELETE FROM observers WHERE COALESCE(last_seen, updated, 0) < ?", (cutoff,))
        # an advert packet stays as long as its advert row: excluding every advert packet kept
        # them all forever, the one table that grew without bound under a retention limit
        self.conn.execute(
            "DELETE FROM packets WHERE first_seen < ? AND hash NOT IN (SELECT hash FROM observations) "
            "AND hash NOT IN (SELECT hash FROM adverts)", (cutoff,))
        self.conn.commit()

    def commit(self):
        if self._offered and self.provenance:
            least, greatest = ("LEAST", "GREATEST") if self.schema else ("MIN", "MAX")
            self.conn.executemany(
                f"""INSERT INTO observer_sources(observer, source, first_seen, last_seen) VALUES (?,?,?,?)
                    ON CONFLICT(observer, source) DO UPDATE SET
                      first_seen={least}(observer_sources.first_seen, excluded.first_seen),
                      last_seen={greatest}(observer_sources.last_seen, excluded.last_seen)""",
                [(observer, source, *span) for (observer, source), span in sorted(self._offered.items())])
        self._offered.clear()
        self.conn.commit()
        self._pending = 0

    def rollback(self):
        """Drop the open transaction after a failed write. Raises when the database connection itself is gone:
        only a new process gets a fresh one (the analysis store's temporary views die with it)."""
        self._offered.clear()
        if self.schema and self.conn.db.closed:
            raise RuntimeError("The database connection is closed")
        self.conn.rollback()
        self._pending = 0
