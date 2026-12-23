"""Wardriving: MeshMapper-compatible uploads, and the coverage model checked against them.

MeshMapper (github.com/MeshMapper, MIT) is the MeshCore wardriving app: a companion radio sends
a ping on the ``#wardriving`` hashtag channel and listens 5 s for the repeaters that repeat it.
Each upload is a batch of up to 50 items, TX (a ping and the repeaters heard repeating it
directly, ``"4E(12.25),77(8.50)"``, or ``"None"``), RX (a repeater heard passively, or a TX echo
that came through several repeaters), DISC (a discovery answer, with the full public key and the
SNR at both ends), TRACE, DEFER and SCOPES. Two doors take them in:

* the app's **Custom API Endpoint** (Settings > API Endpoints): after each upload that
  meshmapper.net accepts, the app POSTs ``{"data": [...]}`` with an ``X-API-Key`` header to the
  URL the user set, here ``/api/v1/wardrive``. The stock app works as it is, as long as the user
  maps inside a live MeshMapper region;
* the app's own API, ``/wardrive-api.php/{status,auth,wardrive}``, for a build of the app (or of
  the older web client) pointed at this server: zone check, sessions ``IATA-YYYYMMDD-NNNN`` with a
  per-session wire-tag key, heartbeats and uploads, with the answers the app reads.

Items go to their own SQLite file (``wardrive.db`` beside the packet store), never into the
packet store: they are positions of people, kept on the server. The report only publishes
aggregates (cells of ``cell_m``, counts capped at ``CELL_PINGS``, residuals per repeater), never a
track, a time or a contributor. A cell may come from one person: the analysis only reads whole
days, from the next morning on (Analyzer._wardrive_samples), so it never says where someone is now.

The analysis then asks, for every TX ping in the region (and every discovery, the DISC items of
one request merged into a ping that succeeded when a repeater answered, see ``probes``): what did "Can I connect here?" predict
for a handheld in the street at that point, and did a repeater answer? A TX ping succeeds when at
least one repeater repeated it and the radio heard that repeat directly, which is the coverage
model's event (a link that works both ways with one repeater of the main mesh). The device's
offset against an average rooftop node (-20 dB in the street, an assumption) is then fitted by
maximum likelihood with a N(0, prior_db^2) prior on the correction, the shared device effect and
the sectors integrated exactly as in coverage.py. Five geographic folds give
log loss and Brier scores for the model as it is and as corrected, and the correction is applied
to the coverage map and the planner only when there are enough pings and it predicts held-out
squares better. SNRs heard (TX echoes, RX, DISC, TRACE) are compared with the model's expected link
SNR per repeater; a hearing is only uploaded when it decoded, so those residuals lean high.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import statistics
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from . import database
from . import accel, decoder, privacy
from .belgium import PORTAL
from .ed25519 import verify as ed_verify
from .geo import haversine_km
from .radio import Phi, mean_snr, p_open
from .terrain import HANDHELD_HEIGHT_M

UPLOAD_URL = PORTAL + "api/v1/wardrive"     # where the dashboards send contributors
PUBLIC_KEY = "brumesh"          # anyone may wardrive: MeshMapper only forwards with a non-empty key
PUBLIC_RATE = 30                # posts a minute per client with a public key (the app posts every 15 s)
ITEM_TYPES = ("TX", "RX", "DISC", "TRACE", "DEFER", "SCOPES")
MAX_ITEMS = 50                  # the app sends 1 to 50 items per batch
MAX_BODY = 256 * 1024
MAX_ITEM_JSON = 4096
SESSION_TTL_S = 300             # the app heartbeats one minute before expires_at
MIN_KEY_LEN = 16
CELL_PINGS = 10                 # a published square never counts higher: forty pings a day is somebody's street
EARLIEST_TS = 1577836800        # 2020-01-01: offline sessions can be uploaded long after
HEARD = re.compile(r"^\s*([0-9A-Fa-f]{2,8})\((-?\d+(?:\.\d+)?|null)\)\s*$")
HEX64 = re.compile(r"^[0-9A-Fa-f]{64}$")
DEFAULTS = {
    "days": 30,                 # pings older than this are left out (repeaters come and go)
    "retention_days": None,     # the uploads themselves are deleted after this many days (None: kept)
    "margin_km": 2.0,           # pings this far beyond the region radius still count
    "min_pings": 50,            # handheld TX pings and DISC probes (effective, after de-duplication) before applying
    "probe_gap_s": 4.0,         # DISC answers this close in time and place are one discovery
    "probe_near_m": 150.0,
    "prior_db": 10.0,           # prior spread of the device offset correction
    "max_shift_db": 15.0,       # the correction is clamped to this
    "apply": True,
    "cell_m": 300.0,            # map cells
    "dedupe_m": 100.0,          # pings of one contributor in one such square on one day share a weight of 1
    "max_pings": 4000,          # pings kept for the fit (evenly thinned beyond)
    "folds": 5,
    "fold_block_m": 1500.0,     # folds are squares of this side: one long drive still gives honest held-out scores
    "max_per_day": 40.0,        # weight one contributor can carry in a day: no single source can steer the fit
    "min_learned_pings": 150,   # effective handheld pings before the learned layer may serve handhelds
    "field": True,              # the spatial correction of what the model still gets wrong where people measured
    "min_field_pings": 100,
    "field_bandwidth_m": 400.0,
    "field_step_m": 200.0,
    "field_prior": 2.0,         # information (sum of p(1-p) kernel weights) a correction must outweigh
    "field_max_logit": 3.0,
    "disc_cell_m": 100.0,       # discoveries of one class in one such square make one device link per repeater
    "disc_min_km": 5.0,         # repeaters that answer discoveries count as silent within this distance at least,
    "disc_reach": 1.5,          # or this many times the farthest answer ever heard,
    "disc_max_km": 20.0,        # never beyond this
    "disc_max_att": 30,         # attempts kept per device link (a parked phone must not weigh like a drive)
    "prospective_days": 30,     # pings kept for the prospective comparison of the physics and the layer
    "prospective_min_pings": 100,  # effective pings before it may decide
    "prospective_z": 2.0,       # paired log loss difference, in standard errors, that decides
    "street_tx": True,          # TX pings join the discoveries as street links (device_links)
    "tx_ambiguity": 0.25,       # a TX echo's prefix goes to its likeliest repeater only when the next scores under this share
    "street_days": 90,          # days of uploads the street links are built from (the evaluation keeps ``days``)
    "street_half_life_days": 30.0,  # recency weight of a street attempt: halves every this many days (None: flat)
    # candidate street segments for the street scan pilot (on with street_scan.enabled): squares
    # where repeated handheld pings contradict the model, published only with enough people and days
    "candidates": False,
    "candidate_cell_m": 150.0,
    "candidate_min_attempts": 8,
    "candidate_min_contributors": 2,
    "candidate_min_days": 2,
    "candidate_min_gap": 0.3,   # |answered share - predicted share|
    "candidate_min_z": 2.5,     # and that far from the prediction in binomial standard deviations
}
PROVINCE_TARGETS = 2             # survey targets each province gets before the national ranking
SNR_BINS_KM = (0.5, 1.0, 2.0, 5.0)
SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS samples (
    id INTEGER PRIMARY KEY, uid TEXT NOT NULL UNIQUE, received REAL NOT NULL, via TEXT NOT NULL,
    contributor TEXT NOT NULL, contact TEXT, session TEXT, type TEXT NOT NULL, ts INTEGER NOT NULL,
    lat REAL NOT NULL, lon REAL NOT NULL, altitude REAL, altitude_ref TEXT, noisefloor REAL,
    power_w REAL, external_antenna INTEGER, radio_freq TEXT, iata TEXT, ok INTEGER, item_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_samples_ts ON samples(ts);
CREATE INDEX IF NOT EXISTS ix_samples_received ON samples(received);
CREATE TABLE IF NOT EXISTS hears (
    sample_id INTEGER NOT NULL, kind TEXT NOT NULL, hop TEXT, pubkey TEXT,
    snr REAL, rssi REAL, remote_snr REAL
);
CREATE INDEX IF NOT EXISTS ix_hears_sample ON hears(sample_id);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, public_key TEXT NOT NULL, contributor TEXT NOT NULL, who TEXT,
    created REAL NOT NULL, expires REAL NOT NULL, closed REAL, wire_key TEXT NOT NULL,
    counter INTEGER NOT NULL DEFAULT 0, meta_json TEXT
);
CREATE INDEX IF NOT EXISTS ix_sessions_pk ON sessions(public_key, expires);
"""


class Rejected(ValueError):
    """An item that cannot be stored; the batch goes on without it."""


# --------------------------------------------------------------------------- parsing
def parse_keys(text: str | None) -> dict[str, str]:
    """``name=key,name2=key2`` (or one bare key) -> {key: contributor name}."""
    out = {}
    for i, part in enumerate(p.strip() for p in (text or "").replace("\n", ",").split(",")):
        if not part:
            continue
        name, sep, key = part.partition("=")
        if not sep:
            name, key = f"key{i + 1}", name
        name, key = name.strip(), key.strip()
        if len(key) < MIN_KEY_LEN:
            raise ValueError(f"wardrive key for {name!r} is shorter than {MIN_KEY_LEN} characters")
        out[key] = name or f"key{i + 1}"
    return out


def contributor_for(keys: dict[str, str], key) -> str | None:
    """The contributor a key belongs to, compared in constant time; None when unknown."""
    if not isinstance(key, str) or not key:
        return None
    found = None
    for known, name in keys.items():
        if hmac.compare_digest(known.encode(), key.encode("utf-8", "surrogatepass")):
            found = name
    return found


def parse_heard(text) -> list[tuple[str, float | None]]:
    """``"4E(12.25),77(null)"`` -> [("4e", 12.25), ("77", None)]; ``"None"`` -> []."""
    if text is None or (isinstance(text, str) and text.strip() in ("", "None")):
        return []
    if not isinstance(text, str):
        raise Rejected("heard_repeats is not a string")
    out = []
    for part in text.split(","):
        m = HEARD.match(part)
        if not m:
            raise Rejected("bad heard_repeats")
        hop, snr = m.group(1).lower(), m.group(2)
        if len(hop) % 2:
            raise Rejected("odd hop id")
        out.append((hop, None if snr == "null" else float(snr)))
    return out


def _num(value, lo=None, hi=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    x = float(value)
    if not math.isfinite(x) or (lo is not None and x < lo) or (hi is not None and x > hi):
        return None
    return x


def _power_w(value) -> float | None:
    if isinstance(value, str) and value.lower().endswith("w"):
        try:
            x = float(value[:-1])
        except ValueError:
            return None
        return x if 0 < x <= 10 else None
    return None


def _measure(value, lo, hi):
    """A stored SNR / RSSI; the app writes 0 when it could not read the value."""
    x = _num(value, lo, hi)
    return None if x is None or x == 0 else x


def normalise(item, *, contributor: str, now: float, contact: str | None = None):
    """One uploaded item -> (row dict, [hearing dicts]). Raises Rejected."""
    if not isinstance(item, dict):
        raise Rejected("item is not an object")
    kind = item.get("type")
    if kind not in ITEM_TYPES:
        raise Rejected("unknown type")
    lat, lon = _num(item.get("lat"), -90, 90), _num(item.get("lon", item.get("lng")), -180, 180)
    if lat is None or lon is None or (lat == 0 and lon == 0):
        raise Rejected("bad position")
    ts = _num(item.get("timestamp"), EARLIEST_TS, now + 600)
    if ts is None:
        raise Rejected("bad timestamp")
    hears, ok, key = [], None, ""
    if kind in ("TX", "RX"):
        heard = parse_heard(item.get("heard_repeats"))
        if kind == "RX" and len(heard) != 1:
            raise Rejected("RX needs one repeater")
        hears = [{"kind": "echo" if kind == "TX" else "rx", "hop": h, "snr": s} for h, s in heard]
        ok = int(bool(heard))
        key = item.get("heard_repeats") or ""
    elif kind in ("DISC", "TRACE"):
        rid = item.get("repeater_id")
        pk = item.get("public_key")
        pk = pk.lower() if isinstance(pk, str) and HEX64.match(pk) else None
        if rid in (None, "None", ""):
            if kind == "TRACE":
                raise Rejected("TRACE without repeater")
            ok = 0
        else:
            if not isinstance(rid, str) or not re.fullmatch(r"[0-9A-Fa-f]{2,64}", rid) or len(rid) % 2:
                raise Rejected("bad repeater_id")
            hop = rid.lower()
            if pk and not pk.startswith(hop):
                raise Rejected("repeater_id does not match public_key")
            hears = [{"kind": kind.lower(), "hop": hop, "pubkey": pk, "snr": _measure(item.get("local_snr"), -40, 40),
                      "rssi": _measure(item.get("local_rssi"), -160, -1), "remote_snr": _measure(item.get("remote_snr"), -40, 40)}]
            ok = 1
        key = f"{rid}|{pk or ''}"
    elif kind == "DEFER":
        key = str(item.get("held"))
    elif kind == "SCOPES":
        key = str(item.get("public_key"))
    alt = _num(item.get("altitude"), -500, 9000)
    alt_ref = item.get("altitude_ref") if item.get("altitude_ref") in ("msl", "ellipsoid") else None
    contact = item.get("contact") if isinstance(item.get("contact"), str) and re.fullmatch(r"[0-9A-Fa-f]{2,64}", item["contact"]) else contact
    contact = contact.upper()[:8] if contact else None
    identity = contact or contributor
    uid = hashlib.sha256(json.dumps([identity, kind, int(ts), round(lat, 5), round(lon, 5), key]).encode()).hexdigest()
    clean = {k: v for k, v in item.items() if k not in ("key", "session_id")}
    blob = json.dumps(clean, separators=(",", ":"))   # ASCII: PostgreSQL refuses the whole batch over one lone surrogate
    if len(blob) > MAX_ITEM_JSON:
        blob = json.dumps({k: clean[k] for k in ("type", "lat", "lon", "timestamp") if k in clean})
    short = lambda key, size: (v if isinstance(v := item.get(key), str) and re.fullmatch(r"[ -~]{1,%d}" % size, v)
                               else None)
    row = {
        "uid": uid, "type": kind, "ts": int(ts), "lat": lat, "lon": lon, "contributor": contributor, "contact": contact,
        "altitude": alt if alt_ref else None, "altitude_ref": alt_ref if alt is not None else None,
        "noisefloor": _num(item.get("noisefloor"), -160, -20), "power_w": _power_w(item.get("power")),
        "external_antenna": None if not isinstance(item.get("external_antenna"), bool) else int(item["external_antenna"]),
        "radio_freq": short("radio_freq", 40), "iata": short("iata", 8), "ok": ok, "item_json": blob,
    }
    return row, hears


# --------------------------------------------------------------------------- store
class WardriveStore:
    """The uploads, the native API's sessions. Safe to share between the server's threads."""

    def __init__(self, path: str | Path, readonly: bool = False):
        self.path = Path(path)
        self.schema = database.schema_for(path)
        if self.schema:
            self.conn = database.Postgres(self.schema, readonly=readonly, reconnect=True)
        elif readonly:
            self.conn = sqlite3.connect(self.path.resolve(strict=True).as_uri() + "?mode=ro", uri=True,
                                        check_same_thread=False, timeout=30)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30)
            self.conn.executescript(SCHEMA)
        if not self.schema:
            self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        self.blocklist = None       # privacy.Blocklist of the packet store: a hidden repeater is not named here either

    def close(self):
        self.conn.close()

    def add(self, items, *, contributor: str, via: str, session: str | None = None, contact: str | None = None,
            now: float | None = None, score_owner: str | None = None) -> dict:
        now = time.time() if now is None else now
        out = {"accepted": 0, "duplicates": 0, "rejected": 0, "reasons": {}}
        rows = []
        for item in items:
            try:
                rows.append(normalise(item, contributor=contributor, now=now, contact=contact))
            except Rejected as exc:
                out["rejected"] += 1
                out["reasons"][str(exc)] = out["reasons"].get(str(exc), 0) + 1
        hidden = self.blocklist.keys() if self.blocklist else ()
        with self.lock, self.conn:
            for row, hears in rows:
                privacy.mask_upload(row, hears, hidden)
                sample_id = database.inserted_id(self.conn,
                    "INSERT INTO samples(uid, received, via, contributor, contact, session, type, ts, lat, lon, altitude,"
                    " altitude_ref, noisefloor, power_w, external_antenna, radio_freq, iata, ok, item_json)"
                    " VALUES (:uid, :received, :via, :contributor, :contact, :session, :type, :ts, :lat, :lon, :altitude,"
                    " :altitude_ref, :noisefloor, :power_w, :external_antenna, :radio_freq, :iata, :ok, :item_json) ON CONFLICT(uid) DO NOTHING",
                    {**row, "received": now, "via": via, "session": session})
                if sample_id is None:
                    out["duplicates"] += 1
                    continue
                out["accepted"] += 1
                if score_owner and row["type"] == "DISC":
                    self.conn.execute("INSERT INTO wardrive_score_samples(sample_id,owner) VALUES (?,?)",
                                      (sample_id, score_owner))
                for h in hears:
                    self.conn.execute("INSERT INTO hears(sample_id, kind, hop, pubkey, snr, rssi, remote_snr) VALUES (?,?,?,?,?,?,?)",
                                      (sample_id, h["kind"], h.get("hop"), h.get("pubkey"), h.get("snr"), h.get("rssi"),
                                       h.get("remote_snr")))
        return out

    # sessions of the native API
    def open_session(self, public_key: str, contributor: str, who: str | None, iata: str, now: float, meta: dict) -> dict:
        with self.lock, self.conn:
            if self.schema:
                self.conn.execute("BEGIN IMMEDIATE")
            row = self.conn.execute("SELECT * FROM sessions WHERE public_key=? AND closed IS NULL AND expires>? ORDER BY created DESC LIMIT 1",
                                    (public_key, now)).fetchone()
            if row:
                self.conn.execute("UPDATE sessions SET expires=? WHERE id=?", (now + SESSION_TTL_S, row["id"]))
                return {**dict(row), "expires": now + SESSION_TTL_S}
            day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%d")
            prefix = f"{iata}-{day}-"
            n = self.conn.execute("SELECT count(*) FROM sessions WHERE id LIKE ?", (prefix + "%",)).fetchone()[0]
            if n >= 16383:
                raise OverflowError("no session number left today")
            sid = f"{prefix}{n + 1:04d}"
            row = {"id": sid, "public_key": public_key, "contributor": contributor, "who": who, "created": now,
                   "expires": now + SESSION_TTL_S, "closed": None, "wire_key": secrets.token_hex(16), "counter": 0,
                   "meta_json": json.dumps(meta, separators=(",", ":"))[:MAX_ITEM_JSON]}
            self.conn.execute("INSERT INTO sessions(id, public_key, contributor, who, created, expires, closed, wire_key, counter, meta_json)"
                              " VALUES (:id, :public_key, :contributor, :who, :created, :expires, :closed, :wire_key, :counter, :meta_json)", row)
            return row

    def session(self, sid) -> dict | None:
        if not isinstance(sid, str) or len(sid) > 40 or not sid.isprintable():
            return None
        with self.lock:
            row = self.conn.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        return dict(row) if row else None

    def touch(self, sid: str, now: float, counter: int | None = None) -> float:
        expires = now + SESSION_TTL_S
        with self.lock, self.conn:
            greatest = "GREATEST" if self.schema else "MAX"
            self.conn.execute(f"UPDATE sessions SET expires=?, counter={greatest}(counter, ?) WHERE id=?", (expires, counter or 0, sid))
        return expires

    def close_session(self, sid: str, now: float):
        with self.lock, self.conn:
            self.conn.execute("UPDATE sessions SET closed=? WHERE id=? AND closed IS NULL", (now, sid))

    # what one person sent: theirs to take away and to erase
    @staticmethod
    def _of(contributor: str | None, contact: str | None, radio: str | None = None):
        """(samples filter, sessions filter) of one key's name, of one radio (the contact it declares, 8 digits), or of
        one ``radio`` by its full key: the sessions it opened and what they sent, nothing eight digits only point to."""
        if (contributor, contact, radio).count(None) != 2:
            raise ValueError("give a contributor, a contact or a radio")
        if radio is not None:
            if not re.fullmatch(r"[0-9A-Fa-f]{64}", radio):
                raise ValueError("a radio is its full public key")
            return (("session IN (SELECT id FROM sessions WHERE LOWER(public_key)=?)", (radio.lower(),)),
                    ("LOWER(public_key)=?", (radio.lower(),)))
        if contributor is not None:
            return ("contributor=?", (contributor,)), ("contributor=?", (contributor,))
        if not re.fullmatch(r"[0-9A-Fa-f]{8,64}", contact):
            raise ValueError("a contact is at least the first 8 hex digits of the radio's public key")
        return ("contact=?", (contact[:8].upper(),)), ("public_key LIKE ?", (contact[:8].lower() + "%",))

    def export_own(self, *, contributor: str | None = None, contact: str | None = None, radio: str | None = None) -> dict:
        """Everything stored about them; ``data`` holds the items as uploaded, ready for ``wardrive-import``."""
        (where, args), (swhere, sargs) = self._of(contributor, contact, radio)
        with self.lock:
            rows = self.conn.execute(f"SELECT received, via, session, contact, item_json FROM samples WHERE {where} ORDER BY ts, id", args).fetchall()
            sessions = self.conn.execute(f"SELECT id, public_key, who, created, expires, closed, meta_json FROM sessions WHERE {swhere}"
                                         " ORDER BY created", sargs).fetchall()
        return {"data": [{**json.loads(r["item_json"]), **({"contact": r["contact"]} if r["contact"] else {}),
                          "received": r["received"], "via": r["via"], "session": r["session"]} for r in rows],
                "sessions": [dict(s) for s in sessions]}

    def erase(self, *, contributor: str | None = None, contact: str | None = None, radio: str | None = None) -> dict:
        """Delete everything stored about them. The next report is computed without it."""
        (where, args), (swhere, sargs) = self._of(contributor, contact, radio)
        with self.lock, self.conn:
            return {"samples": self._forget(where, args),
                    "sessions": max(0, self.conn.execute(f"DELETE FROM sessions WHERE {swhere}", sargs).rowcount)}

    def prune(self, now: float, days: float) -> int:
        """Forget the uploads received more than ``days`` ago, and the sessions a week after they ended."""
        with self.lock, self.conn:
            self.conn.execute("DELETE FROM sessions WHERE expires<?", (now - 7 * 86400,))
            return self._forget("received<?", (now - days * 86400,))

    def _forget(self, where: str, args) -> int:
        self.conn.execute(f"DELETE FROM hears WHERE sample_id IN (SELECT id FROM samples WHERE {where})", args)
        # PostgreSQL cascades; SQLite only would with a pragma nobody sets, and may not have the table
        if not self.schema and self.conn.execute("SELECT 1 FROM sqlite_master WHERE name='wardrive_score_samples'").fetchone():
            self.conn.execute(f"DELETE FROM wardrive_score_samples WHERE sample_id IN (SELECT id FROM samples WHERE {where})", args)
        return max(0, self.conn.execute(f"DELETE FROM samples WHERE {where}", args).rowcount)

    # reading for the analysis
    def samples(self, center, radius_km: float, since: float, until: float) -> list[dict]:
        """Samples within radius_km of center between since and until, each with its hearings."""
        dlat = radius_km / 110.574
        dlon = radius_km / (111.32 * max(0.1, math.cos(math.radians(center[0]))))
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, contributor, contact, type, ts, lat, lon, external_antenna, power_w, radio_freq, noisefloor, ok FROM samples"
                " WHERE ts BETWEEN ? AND ? AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? ORDER BY ts, id",
                (since, until, center[0] - dlat, center[0] + dlat, center[1] - dlon, center[1] + dlon)).fetchall()
            out = {r["id"]: {**dict(r), "hears": []} for r in rows
                   if haversine_km(center[0], center[1], r["lat"], r["lon"]) <= radius_km}
            if out:
                lo, hi = min(out), max(out)
                for h in self.conn.execute("SELECT * FROM hears WHERE sample_id BETWEEN ? AND ?", (lo, hi)):
                    if h["sample_id"] in out:
                        out[h["sample_id"]]["hears"].append(dict(h))
        return list(out.values())

    def stats(self) -> dict:
        with self.lock:
            by_type = dict(self.conn.execute("SELECT type, count(*) FROM samples GROUP BY type").fetchall())
            first, last = self.conn.execute("SELECT min(ts), max(ts) FROM samples").fetchone()
            contributors = self.conn.execute("SELECT count(DISTINCT coalesce(contact, contributor)) FROM samples").fetchone()[0]
        return {"samples": by_type, "first_ts": first, "last_ts": last, "contributors": contributors}


# --------------------------------------------------------------------------- HTTP-facing logic
def _zone_answer(zone: dict) -> dict:
    return {"name": zone["name"], "code": zone["code"], "enabled": True, "at_capacity": False,
            "slots_available": zone["slots"], "slots_max": zone["slots"]}


def contact_uri_key(uri) -> str | None:
    """The public key in a signed contact URI (``meshcore://<advert packet hex>``), signature checked."""
    if not isinstance(uri, str) or len(uri) > 1024:
        return None
    raw = uri.strip()
    for prefix in ("meshcore://contact/add?", "meshcore://"):
        if raw.lower().startswith(prefix):
            raw = raw[len(prefix):]
            break
    raw = raw.split("hex=", 1)[-1].split("&", 1)[0]
    try:
        pkt = decoder.decode(raw)
    except (decoder.DecodeError, ValueError):
        return None
    f = pkt.fields
    if pkt.payload_type != decoder.PT_ADVERT or "signature" not in f:
        return None
    if not ed_verify(bytes.fromhex(f["pubkey"]), decoder.advert_signed_message(f), bytes.fromhex(f["signature"])):
        return None
    return f["pubkey"]


class Wardrive:
    """What the HTTP server calls: ``custom`` for the Custom API Endpoint, ``native`` for the
    MeshMapper app API. Both return (HTTP status, JSON body, extra headers)."""

    def __init__(self, store: WardriveStore, keys: dict[str, str], zone: dict, *, rate: int = 120,
                 public_keys=(), public_rate: int = PUBLIC_RATE):
        if not re.fullmatch(r"[A-Z]{3}", zone.get("code", "")):
            raise ValueError("the wardrive zone code must be three letters A-Z (it goes into session ids)")
        self.store, self.keys, self.zone = store, keys, {"slots": 100, **zone}
        # one public key per dashboard (its host name: brumesh, lggmesh…); all feed the same store,
        # and the key used becomes the contributor, so each dashboard's uploads stay told apart
        self.public_keys = {k: k for k in ([public_keys] if isinstance(public_keys, str) else public_keys) if k}
        self.public_rate = public_rate
        self.score_identity = None
        self.forget_profile = None      # compute/community.py: drop the ranking profile behind a key
        self.retention_days = None      # config wardrive.retention_days: uploads older than this are deleted
        self.rate = rate
        from .api import RateLimiter        # api.py imports this module
        self._limiter = RateLimiter(max(1, rate))

    def who(self, key) -> str | None:
        """The contributor a key stands for: a named key's owner, a public key itself, else None."""
        name = contributor_for(self.keys, key)
        if name is None and self.public_keys:
            name = contributor_for(self.public_keys, key)
        return name

    def personal(self, key) -> str | None:
        """The contributor of a key only one person holds: neither public nor under a name two keys share."""
        name = contributor_for(self.keys, key)
        return None if name in self.public_keys or list(self.keys.values()).count(name) != 1 else name

    def mine(self, key, erase: bool = False):
        """What the holder of an individual key sent: a copy, or its erasure (``/api/v1/wardrive/mine``)."""
        name = self.personal(key)
        if name is None:
            if self.who(key) is None:
                return 401, {"error": "invalid or missing X-API-Key"}, {}
            return 403, {"error": "This key is shared: it does not prove which measurements are yours. "
                                  "Write to the address on the privacy page."}, {}
        if not erase:
            return 200, self.store.export_own(contributor=name), {}
        erased = self.store.erase(contributor=name)
        if self.forget_profile:
            self.forget_profile(key)
        return 200, {"erased": erased}, {}

    def housekeeping(self, now: float | None = None):
        if self.retention_days is not None:
            self.store.prune(time.time() if now is None else now, self.retention_days)

    def allow(self, client: str, now: float | None = None, key=None) -> int:
        """Seconds to wait before this client may post again (0: go ahead): ``rate`` posts a minute,
        ``public_rate`` with the public key (or no known key)."""
        return self._limiter.allow(client, now, rate=self.rate if contributor_for(self.keys, key) else self.public_rate)

    def custom(self, api_key, body, now: float | None = None):
        now = time.time() if now is None else now
        who = self.who(api_key)
        if who is None:
            hint = f" (public keys are the dashboards' names, such as {PUBLIC_KEY!r})" if self.public_keys else ""
            return 401, {"success": False, "error": "invalid or missing X-API-Key" + hint}, {}
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, list) or not data:
            return 400, {"success": False, "error": "expected {\"data\": [items]}"}, {}
        if len(data) > MAX_ITEMS:
            return 413, {"success": False, "error": f"at most {MAX_ITEMS} items per batch"}, {}
        owner = self.score_identity(api_key) if self.score_identity else None
        res = self.store.add(data, contributor=who, via="custom", now=now, score_owner=owner)
        return 200, {"success": True, **res}, {}

    def native(self, leg: str, body, now: float | None = None):
        now = time.time() if now is None else now
        if not isinstance(body, dict):
            return 400, {"success": False, "reason": "invalid_request", "message": "Expected a JSON object"}, {}
        who = self.who(body.get("key"))
        if who is None:
            return 200, {"success": False, "reason": "bad_key", "message": "Unknown app key"}, {}
        if leg == "status":
            return 200, self._status(body, now), {}
        if leg == "auth":
            return 200, self._auth(body, who, now), {}
        if leg == "wardrive":
            owner = self.score_identity(body.get("key")) if self.score_identity else None
            return 200, self._upload(body, now, score_owner=owner, contributor=who), {}
        if leg == "border":
            return 200, {"success": True, "polygons": [], "border_hash": None}, {}
        return 404, {"success": False, "reason": "invalid_request", "message": "Unknown endpoint"}, {}

    def _where(self, lat, lon):
        d = haversine_km(self.zone["lat"], self.zone["lon"], lat, lon)
        return d <= self.zone["radius_km"], d

    def _status(self, body, now):
        lat, lon = _num(body.get("lat"), -90, 90), _num(body.get("lng", body.get("lon")), -180, 180)
        if lat is None or lon is None:
            return {"success": False, "reason": "invalid_request", "message": "lat and lng are required"}
        acc = _num(body.get("accuracy_m"), 0)
        if acc is not None and acc > 50:
            return {"success": False, "reason": "gps_inaccurate", "message": "GPS accuracy must be better than 50 m"}
        ts = _num(body.get("timestamp"))
        if ts is not None and abs(now - ts) > 60:
            return {"success": False, "reason": "gps_stale", "message": "GPS fix older than 60 s"}
        inside, d = self._where(lat, lon)
        if inside:
            return {"success": True, "in_zone": True, "zone": _zone_answer(self.zone)}
        return {"success": True, "in_zone": False,
                "nearest_zone": {"name": self.zone["name"], "code": self.zone["code"], "distance_km": round(d - self.zone["radius_km"], 1)}}

    def _auth(self, body, who, now):
        reason = body.get("reason")
        if reason == "disconnect":
            s = self.store.session(body.get("session_id"))
            if s and s["public_key"] == str(body.get("public_key", "")).lower():
                self.store.close_session(s["id"], now)
            return {"success": True, "disconnected": True}
        if reason not in ("connect", "register"):
            return {"success": False, "reason": "invalid_request", "message": "reason must be connect, register or disconnect"}
        pk = body.get("public_key")
        if isinstance(pk, str) and HEX64.match(pk):
            pk = pk.lower()
        elif reason == "register":
            pk = contact_uri_key(body.get("contact_uri"))
            if pk is None:
                return {"success": False, "reason": "invalid_request", "message": "contact_uri is not a signed MeshCore contact"}
        else:
            return {"success": False, "reason": "unknown_device", "message": "public_key is required"}
        coords = body.get("coords") if isinstance(body.get("coords"), dict) else {}
        lat, lon = _num(coords.get("lat"), -90, 90), _num(coords.get("lng", coords.get("lon")), -180, 180)
        if lat is not None and lon is not None and not self._where(lat, lon)[0]:
            return {"success": False, "reason": "outside_zone", "message": f"Outside the {self.zone['name']} zone"}
        meta = {k: body.get(k) for k in ("ver", "power", "iata", "model", "radio_freq", "offline_mode") if body.get(k) is not None}
        who_name = database.text(body.get("who"), 64)
        try:
            s = self.store.open_session(pk, who, who_name, self.zone["code"], now, meta)
        except OverflowError:
            return {"success": False, "reason": "zone_full", "message": "No session left today"}
        return {"success": True, "session_id": s["id"], "tx_allowed": True, "rx_allowed": True, "expires_at": int(s["expires"]),
                "wire_key": s["wire_key"], "resume_counter": int(s["counter"]), "channels": [], "zone": _zone_answer(self.zone),
                "slots_available": self.zone["slots"], "slots_max": self.zone["slots"], "type": "wardrive"}

    def _upload(self, body, now, *, score_owner=None, contributor=None):
        s = self.store.session(body.get("session_id"))
        if s is None:
            return {"success": False, "reason": "session_invalid", "message": "Unknown session"}
        if s["closed"] is not None:
            return {"success": False, "reason": "session_revoked", "message": "Session closed"}
        if s["expires"] < now:
            return {"success": False, "reason": "session_expired", "message": "Session expired"}
        if body.get("heartbeat"):
            return {"success": True, "expires_at": int(self.store.touch(s["id"], now))}
        data = body.get("data")
        if not isinstance(data, list) or not 0 < len(data) <= MAX_ITEMS:
            return {"success": False, "reason": "invalid_request", "message": f"data must hold 1 to {MAX_ITEMS} items"}
        res = self.store.add(data, contributor=s["contributor"], via="native", session=s["id"],
                             contact=s["public_key"][:8], now=now,
                             score_owner=score_owner if s["contributor"] == contributor else None)
        counters = [int(x["ping_counter"]) for x in data if isinstance(x, dict) and isinstance(x.get("ping_counter"), int)
                    and 0 <= x["ping_counter"] < 2**31]
        return {"success": True, "expires_at": int(self.store.touch(s["id"], now, max(counters, default=0))),
                "accepted": res["accepted"], "duplicates": res["duplicates"], "rejected": res["rejected"]}


def public_key_for(cfg: dict) -> str | None:
    """The public key a dashboard shows: ``"wardrive": {"public_key": …}`` if set (null: none), else the
    host name of its Belgian instance (brumesh, lggmesh…), else "brumesh"."""
    w = cfg.get("wardrive", {})
    if "public_key" in w:
        return w["public_key"] or None
    from .belgium import REGIONS
    item = REGIONS.get(cfg.get("region", {}).get("code") or "")
    return item["host"] if item else PUBLIC_KEY


def public_keys(cfg: dict) -> list[str]:
    """The public keys the upload server accepts: ``"wardrive": {"public_keys": […]}`` if set, else every
    Belgian dashboard's own key plus this configuration's (none when ``public_key`` is null)."""
    w = cfg.get("wardrive", {})
    if "public_keys" in w:
        return [k for k in (w["public_keys"] or []) if k]
    if "public_key" in w and not w["public_key"]:
        return []
    from .belgium import REGIONS
    own = public_key_for(cfg)
    return sorted({item["host"] for item in REGIONS.values()} | ({own} if own else set()))


def from_environment(path: str | Path, cfg: dict) -> Wardrive:
    """The server's Wardrive: the public keys (see ``public_keys``), named keys from
    MESHINSIGHT_WARDRIVE_KEYS, and the configuration's zone."""
    keys = parse_keys(os.environ.get("MESHINSIGHT_WARDRIVE_KEYS"))
    region = cfg["region"]
    w = cfg.get("wardrive", {})
    public = public_keys(cfg)
    if not keys and not public:
        raise ValueError("no public key and no MESHINSIGHT_WARDRIVE_KEYS (name=key, comma separated)")
    zone = {"code": "BRU", "name": region.get("name", "Region"), "lat": region["lat"], "lon": region["lon"], "radius_km": 200.0,
            **w.get("zone", {})}
    keep = w.get("retention_days")
    # the street model reads street_days, and a month's ranking the 90 days before it
    least = max(121.0, *(float(w.get(k) or DEFAULTS[k]) for k in ("days", "street_days")))
    if keep is not None and not least <= keep < math.inf:
        raise ValueError(f"wardrive.retention_days must be null or at least {least:g}: younger uploads are still read")
    out = Wardrive(WardriveStore(path), keys, zone, rate=int(w.get("rate_per_minute", 120)), public_keys=public,
                   public_rate=int(w.get("public_rate_per_minute", PUBLIC_RATE)))
    out.retention_days = keep
    return out


# --------------------------------------------------------------------------- model check
def _profile_ok(freq: str | None, band: tuple | None) -> bool:
    """Same radio profile as the region's (frequency within 0.1 MHz, bandwidth and SF), or unknown."""
    if not freq or not band:
        return True
    p = decoder.parse_radio(freq)
    if p is None:
        return True
    mhz, bw, sf, _ = p
    return (band[0] is None or abs(mhz - band[0]) <= 0.1) and abs(bw - band[1]) < 0.5 and sf == band[2]


def _logloss(y, p):
    p = min(1 - 1e-4, max(1e-4, p))
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


TABLE_STEP_DB = 1.0


class _Ping:
    """One TX ping: its outcome and its chance of reaching the main mesh as a function of the device
    effect e, g(e) = 1 - prod_sectors(1 - max_v P(link to v | e)) (coverage.Reach.probability given
    delta), tabulated every TABLE_STEP_DB over the range the fit can reach."""
    __slots__ = ("lat", "lon", "y", "ok", "w", "fold", "ext", "dev", "e0", "table", "who", "day", "ts", "group", "sigma")

    def tabulate(self, links, tau: float, lo: float, hi: float):
        self.e0 = lo
        # within a sector only the best link counts: drop links another one beats at every e
        pruned = []
        for sector_links in links:
            sector_links = sorted(sector_links, key=lambda t: (-t[1], -t[0]))
            keep, best_po = [], -1.0
            for po, b in sector_links:
                if po > best_po:
                    keep.append((po, b))
                    best_po = po
            pruned.append(keep)
        links = pruned
        n = int(math.ceil((hi - lo) / TABLE_STEP_DB)) + 1
        out = []
        for i in range(n):
            e = lo + i * TABLE_STEP_DB
            miss = 1.0
            for sector_links in links:
                best = 0.0
                for po, b in sector_links:
                    q = po * Phi((b + e) / tau)
                    if q > best:
                        best = q
                miss *= 1.0 - best
            out.append(1.0 - miss)
        self.table = out

    def g(self, e: float) -> float:
        t = self.table
        x = (e - self.e0) / TABLE_STEP_DB
        if x <= 0:
            return t[0]
        k = int(x)
        if k >= len(t) - 1:
            return t[-1]
        f = x - k
        return t[k] + f * (t[k + 1] - t[k])

    def p(self, shift: float, quad) -> float:
        """P(reach) with the device offset moved by ``shift``, the shared device effect integrated out."""
        e = self.dev + shift
        return min(1.0, max(0.0, sum(wz * self.g(e + z * self.sigma) for z, wz in quad)))


def _log_sf(x: float) -> float:
    """log(1 - Phi(x)) without a floor: a floor hides the truncation from a likelihood far in the tail."""
    if x < 30:
        return math.log(0.5 * math.erfc(x / math.sqrt(2)))
    return -0.5 * x * x - math.log(x * math.sqrt(2 * math.pi)) + math.log1p(-1 / (x * x) + 3 / x ** 4)


BIAS_LIMIT_DB = 60.0
BIAS_MIN_INFO = 0.1             # of what the same hearings would tell if weaker ones were uploaded too


def _truncated_bias(pairs, tau: float, prior_db: float = 6.0):
    """Bias b of the SNRs heard against the model's expected SNR, when only decoded hearings are
    uploaded: each pair (r, t) is the residual r = snr - expected and the decode threshold
    t = c - expected; r ~ N(b, tau^2) truncated to r > t. Maximum a posteriori with a N(0, prior^2)
    prior, and its standard error; (None, None) without pairs. The error is None when b is only a
    bound: at the search limit, or so far below the threshold that the truncation alone sets it."""
    if not pairs:
        return None, None

    def nll(b):
        out = b * b / (2 * prior_db * prior_db)
        for r, t in pairs:
            z = (r - b) / tau
            out += 0.5 * z * z + _log_sf((t - b) / tau)
        return out

    b = _golden(nll, -BIAS_LIMIT_DB, BIAS_LIMIT_DB, 0.02)
    h = 0.1
    curv = (nll(b + h) - 2 * nll(b) + nll(b - h)) / (h * h)
    known = abs(b) < BIAS_LIMIT_DB - h and curv - 1 / prior_db ** 2 >= BIAS_MIN_INFO * len(pairs) / tau ** 2
    return round(b, 1), (round(1 / math.sqrt(curv), 1) if known else None)


def _bound(*estimates) -> dict:
    """{"bound": True} when one of these (bias, error) is a bound only, the one without an error."""
    return {"bound": True} if any(b is not None and se is None for b, se in estimates) else {}


def _golden(f, lo, hi, tol=0.05):
    g = (math.sqrt(5) - 1) / 2
    a, b = lo, hi
    c, d = b - g * (b - a), a + g * (b - a)
    fc, fd = f(c), f(d)
    while b - a > tol:
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - g * (b - a)
            fc = f(c)
        else:
            a, c, fc = c, d, fd
            d = a + g * (b - a)
            fd = f(d)
    return (a + b) / 2


def _logit(p: float) -> float:
    p = min(1 - 1e-4, max(1e-4, p))
    return math.log(p / (1 - p))


def _sigmoid(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-z)) if z > -40 else 0.0


class Field:
    """The spatial correction learned from the pings: on a lattice of ``step_km`` in the region's
    projection, delta(cell) = sum K w (y - p) / (sum K w p (1 - p) + prior), one damped Newton
    step of a local logistic offset with a Gaussian kernel of ``bandwidth_km``. A point takes its
    nearest cell's delta, in logits: p' = sigmoid(logit(p) + delta). Cells far from every ping
    hold nothing, so the model is left as it is wherever nobody measured."""

    def __init__(self, P, step_km: float, bandwidth_km: float, prior: float, max_logit: float, cells: dict | None = None):
        self.P, self.step, self.bw, self.prior, self.max = P, step_km, bandwidth_km, prior, max_logit
        self.cells = cells or {}

    def fit(self, points) -> "Field":
        """``points``: (lat, lon, y, p, w)."""
        num, den, mass = defaultdict(float), defaultdict(float), defaultdict(float)
        r = int(math.ceil(3 * self.bw / self.step))
        for lat, lon, y, p, w in points:
            x, yy = self.P.xy(lat, lon)
            ci, cj = round(x / self.step), round(yy / self.step)
            for i in range(ci - r, ci + r + 1):
                for j in range(cj - r, cj + r + 1):
                    d2 = (i * self.step - x) ** 2 + (j * self.step - yy) ** 2
                    if d2 > 9 * self.bw * self.bw:
                        continue
                    k = w * math.exp(-d2 / (2 * self.bw * self.bw))
                    num[i, j] += k * (y - p)
                    den[i, j] += k * p * (1 - p)
                    mass[i, j] += k
        self.cells = {}
        for key, m in mass.items():
            if m < 0.5:
                continue
            v = max(-self.max, min(self.max, num[key] / (den[key] + self.prior)))
            if abs(v) >= 0.01:
                self.cells[key] = round(v, 3)
        return self

    def delta(self, lat: float, lon: float) -> float:
        x, y = self.P.xy(lat, lon)
        return self.cells.get((round(x / self.step), round(y / self.step)), 0.0)

    def apply(self, p: float, lat: float, lon: float) -> float:
        d = self.delta(lat, lon)
        return _sigmoid(_logit(p) + d) if d else p

    def to_json(self) -> dict:
        return {"step_km": self.step, "bandwidth_km": self.bw, "columns": ["i", "j", "logit"],
                "cells": [[i, j, v] for (i, j), v in sorted(self.cells.items())]}

    @classmethod
    def from_json(cls, P, data: dict) -> "Field":
        return cls(P, float(data["step_km"]), float(data.get("bandwidth_km", 0.4)), 0.0, 99.0,
                   {(int(i), int(j)): float(v) for i, j, v in data.get("cells", ())})


HOLE_GAP = 1.6                  # a pause this many times the usual one between discoveries is a missing one
HOLE_SHARE = 0.1                # honest days show up to 7 % of such pauses (traffic lights, tunnels), the others 19-37 %
SESSION_GAP_S = 600.0           # a longer pause is another outing


def success_only(discoveries: list[dict]) -> set[tuple]:
    """{(contributor, UTC day)} whose discoveries cannot count as outcomes: no unanswered discovery
    uploaded that day, and holes in the cadence where they would be.

    MeshMapper probes at a fixed pace (37 s). Some setups never upload a discovery nobody answered:
    their day then reads as 100 % success, with pauses of two or three periods where the failures
    were. On the national instance (2026-12-18) that was 475 of 1,530 discoveries, 9 days of 2
    contributors and 1 of 2 others: the prospective validation scored them 28 successes out of 28
    where the map said 6 to 17 %, and the handheld offset was fitted on them."""
    by = defaultdict(list)
    for g in discoveries:
        by[(g.get("contact") or g["contributor"], int(g["ts"] // 86400))].append(g)
    out = set()
    for key, gs in by.items():
        if any(not g["ok"] for g in gs):
            continue
        ts = sorted(g["ts"] for g in gs)
        gaps = sorted(b - a for a, b in zip(ts, ts[1:]) if b - a < SESSION_GAP_S)
        if not gaps:
            continue
        holes = sum(1 for x in gaps if x > HOLE_GAP * gaps[len(gaps) // 2])
        if holes >= 3 and holes > HOLE_SHARE * len(gaps):
            out.add(key)
    return out


def probes(samples: list[dict], gap_s: float = 4.0, near_m: float = 150.0, counts: dict | None = None) -> list[dict]:
    """DISC items -> one probe per discovery, shaped like a TX ping.

    MeshMapper's discovery mode sends a zero-hop request and uploads one DISC item per repeater
    that answered directly (or one with ``repeater_id: None`` when nobody did), all at the
    request's time and place. An answer is a link that works both ways with a repeater, the
    coverage model's event, so a discovery counts as a ping that succeeded when anyone answered.
    Items of one contributor within ``gap_s`` seconds and ``near_m`` metres of the first are one
    discovery. The days of a contributor who uploads answered discoveries only (success_only) are
    left out, and counted in ``counts["success_only"]``.

    shortcut: their SNRs are dropped with them; keep them as decodes without an attempt count
    (learn.posterior's truncation term) if street links get scarce."""
    out, open_ = [], {}
    for s in sorted((s for s in samples if s["type"] == "DISC" and s.get("ok") is not None),
                    key=lambda s: (s["ts"], s.get("id", 0))):
        who = s.get("contact") or s["contributor"]
        g = open_.get(who)
        if g is None or s["ts"] - g["ts"] > gap_s or haversine_km(g["lat"], g["lon"], s["lat"], s["lon"]) * 1000 > near_m:
            g = open_[who] = {**s, "hears": list(s.get("hears") or ()), "ok": int(s["ok"])}
            out.append(g)
        else:
            g["ok"] = max(g["ok"], int(s["ok"]))
            g["hears"] += s.get("hears") or ()
    biased = success_only(out)
    kept = [g for g in out if (g.get("contact") or g["contributor"], int(g["ts"] // 86400)) not in biased]
    if counts is not None:
        counts["success_only"] = len(out) - len(kept)
    return kept


def kept_samples(samples: list[dict], center, radius_km: float, band: tuple | None, margin_km: float):
    """(samples inside the region and on its radio profile, counts of the others)."""
    counts = defaultdict(int)
    kept = []
    for s in samples:
        counts["samples"] += 1
        if haversine_km(center[0], center[1], s["lat"], s["lon"]) > radius_km + margin_km:
            counts["outside"] += 1
        elif not _profile_ok(s.get("radio_freq"), band):
            counts["other_profile"] += 1
        else:
            kept.append(s)
    return kept, counts


def fold_of(P, lat: float, lon: float, cfg: dict | None = None) -> int:
    """The held-out fold of a place: squares of ``fold_block_m`` in the region's projection ``P``
    (planner.Proj on the region's centre), hashed into ``folds``. Folds by square, not by
    contributor and day: three contributors on two days put nearly every handheld ping in one
    fold, and the offset was then fitted on a handful of others. The pings (evaluate) and the
    street links (device_links, then learn.street_stage) share it, so the pings of a fold can be
    scored by street trees that never saw their own discoveries."""
    o = {**DEFAULTS, **(cfg or {})}
    block = float(o["fold_block_m"]) / 1000
    x, y = P.xy(lat, lon)
    key = f"{math.floor(x / block)}|{math.floor(y / block)}"
    return int(hashlib.sha256(key.encode()).hexdigest(), 16) % int(o["folds"])


def resolve_echo(hop: str, located: dict, locs: dict, lat: float, lon: float, score, ambiguity: float = 0.25):
    """The located repeater a TX echo's hop prefix names, seen from a ping at (lat, lon):
    (pk, set()) when it is clear, (None, {candidates}) when several remain likely, (None, set())
    when no located repeater carries the prefix. ``located``: {prefix: [pk]} (every 2 to 8 hex
    prefix of the keys of ``locs``). ``score(pk, d_km)``: how likely a link that long to that
    repeater works (the radio model in the analysis); the best candidate wins when the next one
    scores under ``ambiguity`` times it, the rule of the hearings check (evaluate)."""
    cands = located.get((hop or "").lower(), ())
    if len(cands) <= 1:
        return (cands[0] if cands else None), set()
    ranked = sorted(((score(pk, haversine_km(lat, lon, *locs[pk])), pk) for pk in cands), reverse=True)
    if ranked[0][0] > 0 and ranked[1][0] < ambiguity * ranked[0][0]:
        return ranked[0][1], set()
    return None, set(cands)


def device_links(samples: list[dict], locs: dict, *, center, radius_km: float, band: tuple | None,
                 cfg: dict | None = None, fold=None, now: float | None = None, score=None) -> list[dict]:
    """MeshMapper discoveries and TX pings -> measured links from a repeater to a device, for the
    learned layer.

    A DISC answer names the repeater by its full public key and gives the SNR the device heard it
    at: a link measured at street level, which the repeater links (rooftop to rooftop) never are.
    Each discovery is one attempt on every repeater that answers discoveries (it answered at least
    once in these samples) within reach: a success with its SNR when it answered, a failure
    otherwise. Discoveries of one device class in one ``disc_cell_m`` square are pooled, so a
    link is (repeater, square, class): {"tx", "rx", "lat", "lon", "ext", "d", "y", "rc", "att",
    "succ", "kinds", "sources", "w_time"}; an answer without an SNR still counts as a success
    (learn.posterior's truncation term then credits P(decode)). SNRs from 10 dB up may be pinned by
    the radio; RSSI minus the noise floor then gives a lower bound, kept as a right-censored value
    as radio.true_snr does.

    With ``street_tx`` (on by default) TX pings join them the same way: the ping went up to the
    repeaters and their repeat came back down, the event a discovery measures too, and most
    contributors map with pings. An echo names its repeater by a hop prefix only: it is resolved
    among the located repeaters by ``score`` (resolve_echo); when several candidates remain, none
    of them gets an attempt from that ping (one of them answered, nobody knows which), the other
    repeaters keep theirs. Only repeaters that echoed at least one ping take TX attempts (some
    never repeat channel traffic), within their own reach (``disc_reach`` times the farthest echo).
    Both kinds share one link per square: they measure the same path and the same shadowing.

    ``locs``: {pk: (lat, lon)} of the located repeaters. ``fold``: optional (lat, lon) -> int, the
    pings' held-out fold (fold_of); each discovery then joins the links of its own fold (a square
    astride two folds gives two links) and every link carries its ``fold``. ``now``: links carry
    ``w_time``, the mean recency weight of their attempts (half-life ``street_half_life_days``),
    and keep their newest ``disc_max_att`` attempts; 1.0 without it."""
    from .radio import SAT_SNR
    o = {**DEFAULTS, **(cfg or {})}
    kept, _ = kept_samples(samples, center, radius_km, band, float(o["margin_km"]))
    disc = probes(kept, o["probe_gap_s"], o["probe_near_m"])
    for g in disc:
        g["_kind"] = "disc"
    pings = []
    if o.get("street_tx", True):
        located = defaultdict(list)
        for pk in locs:
            for k in (2, 4, 6, 8):
                located[pk[:k]].append(pk)
        located = {k: sorted(v) for k, v in located.items()}
        amb = float(o["tx_ambiguity"])
        if score is None:
            score = lambda pk, d: 1.0 / max(d, 0.05) ** 3
        for s in kept:
            if s["type"] != "TX" or s.get("ok") is None:
                continue
            heard, skip = {}, set()
            for h in s.get("hears") or ():
                if h.get("kind") not in (None, "echo"):
                    continue
                pk, cands = resolve_echo(h.get("hop"), located, locs, s["lat"], s["lon"], score, amb)
                skip |= cands
                if pk is None:
                    continue
                if pk not in heard or (heard[pk].get("snr") is None and h.get("snr") is not None):
                    heard[pk] = {"pubkey": pk, "snr": h.get("snr"), "rssi": None}
            pings.append({**s, "hears": list(heard.values()), "_skip": skip - set(heard), "_kind": "tx"})

    def reach_of(events, *, individual):
        # A long TX echo from one high site says nothing about the reach of another.
        # Discoveries retain their common search radius.
        far = defaultdict(float)
        for g in events:
            for h in g["hears"]:
                pk = h.get("pubkey")
                if pk in locs:
                    far[pk] = max(far[pk], haversine_km(g["lat"], g["lon"], *locs[pk]))
        longest = max(far.values(), default=0.0)
        return {pk: min(float(o["disc_max_km"]), max(float(o["disc_min_km"]),
                        float(o["disc_reach"]) * (d if individual else longest))) for pk, d in far.items()}

    kinds = {"disc": reach_of(disc, individual=False), "tx": reach_of(pings, individual=True)}
    if not any(kinds.values()):
        return []
    lat0, lon0 = center
    kx, ky = 111.32 * math.cos(math.radians(lat0)), 110.574
    cell = float(o["disc_cell_m"]) / 1000
    half_life = float(o["street_half_life_days"]) * 86400.0 if now is not None and o.get("street_half_life_days") else None
    cap = int(o["disc_max_att"])
    links: dict[tuple, dict] = {}
    # newest first, so a link keeps its latest attempts once it reaches the cap
    for g in sorted(disc + pings, key=lambda g: (-g["ts"], -(g.get("id") or 0))):
        responders = kinds[g["_kind"]]
        if not responders:
            continue
        ext = bool(g.get("external_antenna"))
        sq = (round((g["lon"] - lon0) * kx / cell), round((g["lat"] - lat0) * ky / cell))
        f = fold(g["lat"], g["lon"]) if fold is not None else None
        w = 0.5 ** (max(0.0, now - g["ts"]) / half_life) if half_life else 1.0
        heard = {}
        for h in g["hears"]:
            pk = h.get("pubkey")
            if pk in responders and h.get("snr") is not None:
                heard[pk] = h
            elif pk in responders:
                heard.setdefault(pk, h)
        nf = g.get("noisefloor")
        skip = g.get("_skip") or ()
        for pk, reach_km in responders.items():
            if pk in skip:
                continue
            d = haversine_km(g["lat"], g["lon"], *locs[pk])
            if pk not in heard and d > reach_km:
                continue
            L = links.get((pk, sq, ext, f))
            if L is None:
                rx = f"wd:{int(ext)}:{sq[0]}:{sq[1]}" + (f":{f}" if f is not None else "")
                L = links[(pk, sq, ext, f)] = {"tx": pk, "rx": rx, "ext": ext, "pos": [], "y": [], "rc": [], "att": 0,
                                               "succ": 0, "kinds": ["wardrive"], "sources": {"disc": 0, "tx": 0}, "_w": 0.0}
                if f is not None:
                    L["fold"] = f
            if L["att"] >= cap:
                continue
            L["pos"].append((g["lat"], g["lon"]))
            L["att"] += 1
            L["_w"] += w
            L["sources"][g["_kind"]] += 1
            h = heard.get(pk)
            if h is None:
                continue
            L["succ"] += 1
            snr = h.get("snr")
            if snr is None:
                continue
            if snr < SAT_SNR:
                L["y"].append(snr)
            else:
                rssi = h.get("rssi")
                L["rc"].append(max(snr, rssi - nf) if rssi is not None and nf is not None else snr)
    out = []
    for L in links.values():
        pos = L.pop("pos")
        L["y"].reverse()                  # back to the order the attempts were made
        L["rc"].reverse()
        L["lat"] = sum(p[0] for p in pos) / len(pos)
        L["lon"] = sum(p[1] for p in pos) / len(pos)
        L["d"] = haversine_km(L["lat"], L["lon"], *locs[L["tx"]])
        L["w_time"] = round(L.pop("_w") / L["att"], 4)
        out.append(L)
    out.sort(key=lambda L: (L["tx"], L["rx"]))
    return out


def answer_gone(s: dict, live: set, prefixes: set) -> bool:
    """Whether every repeater that answered the ping ``s`` has left the mesh (``live``: the keys of
    the live repeaters, located or not; ``prefixes``: their hop prefixes, for the TX echoes)."""
    return bool(s["ok"] and s["hears"]) and not any(
        h["pubkey"] in live if h.get("pubkey") else not h.get("hop") or h["hop"].lower() in prefixes for h in s["hears"])


def evaluate(samples: list[dict], *, model: dict, reach, nodes: dict, base_db: float, spread_db: float,
             center, radius_km: float, band: tuple | None, now: float, cfg: dict | None = None, reach_learned=None,
             reach_folds: dict | None = None, exclude=None, engine="auto", trained: float | None = None,
             prospective: dict | None = None, served: dict | None = None, live: set | None = None) -> dict:
    """The wardrive section of the report: the coverage model against the pings.

    ``reach``: a coverage.Reach on the main mesh (its terrain, clutter and projection are used);
    ``reach_learned``: the same with the learned layer (learn.py) applied to device links, or None:
    the pings decide, out of fold, whether handhelds get it (``learned``); ``reach_folds``:
    {fold: Reach} with the street trees fitted without that fold's discoveries (learn.fit's
    ``street_folds``), which score that fold's pings when the layer trained on discoveries;
    ``nodes``: every located live repeater {pk: (lat, lon, tx_effect, rx_effect, name)}, to
    resolve the hop prefixes heard; ``base_db``: the street device's offset; ``band``: the
    region's (MHz, kHz, SF); ``exclude``: whether a sample's block trained an applied location;
    ``engine``: the array backend that computes the link losses ahead ("auto": accel.backend(),
    None: pure Python, the reference); ``trained``: the time before which the learned layer of
    ``reach_learned`` may have trained on a ping, and ``prospective`` the stored state of the prospective comparison (``prospective_rows``):
    the section then carries ``prospective`` and, under ``_prospective_state``, the state to keep;
    ``served``: the ``served`` section of the last run: what handhelds got then (the fitted offset,
    the learned layer, the field) stays on or off until the held-out pings say otherwise by more
    than their own error (_switch), or the residents covered would jump with nothing changed in the mesh;
    ``live``: every live repeater's key, located or not. The map is drawn from them, so a ping that only
    repeaters gone since answered counts as a failure (answer_gone): today's mesh did not answer it.
    The published cells and ``tx.success`` keep what was measured."""
    from .coverage import GH, sector_of
    o = {**DEFAULTS, **(cfg or {})}
    kept, counts = kept_samples(samples, center, radius_km, band, float(o["margin_km"]))
    if exclude is not None:
        eligible = [s for s in kept if not exclude(s)]
        counts["location_training_excluded"] = len(kept) - len(eligible)
        kept = eligible
    by_type = defaultdict(int)
    for s in kept:
        by_type[s["type"]] += 1
    section = {"ok": False, "days": o["days"], "counts": {**counts, "by_type": dict(by_type)},
               "contributors": len({s.get("contact") or s["contributor"] for s in kept}),
               # to the day: the exact second would date someone's last ping
               "last_ts": max((s["ts"] // 86400 * 86400 for s in kept), default=None), "assumed_db": base_db}
    sigma = math.hypot(reach.sigma, spread_db)
    losses = {}

    def link_loss(rc, lat, lon, node, d):
        """dB off the link from a handheld here (terrain, learned residual), cached per ~100 m
        square: drives repeat streets."""
        key = (id(rc), round(lat, 3), round(lon, 3), node[0])
        v = losses.get(key)
        if v is None:
            v = losses[key] = rc.link_loss(lat, lon, node, d, HANDHELD_HEIGHT_M)
        return v

    m = model
    P = reach.P

    # ---- TX pings and DISC probes: what the coverage model predicted, and what happened
    tx = [s for s in kept if s["type"] == "TX" and s["ok"] is not None]
    disc = probes(kept, o["probe_gap_s"], o["probe_near_m"], counts)
    kinds = {"TX": len(tx), "DISC": len(disc)}
    tx = sorted(tx + disc, key=lambda s: (s["ts"], s.get("id", 0)))
    prefixes = {pk[:k] for pk in live or () for k in (2, 4, 6, 8)}
    gone = {id(s) for s in tx if live is not None and answer_gone(s, live, prefixes)}
    groups = defaultdict(int)
    sq = o["dedupe_m"] / 1000

    def group_key(s):
        x, y = P.xy(s["lat"], s["lon"])
        return (s.get("contact") or s["contributor"], s["ts"] // 86400, round(x / sq), round(y / sq))

    for s in tx:
        groups[group_key(s)] += 1
    # weight per contributor and day, capped: a public door must not let one source steer the fit
    day_weight = defaultdict(float)
    for s in tx:
        day_weight[group_key(s)[:2]] += 1.0 / groups[group_key(s)]
    day_scale = {k: min(1.0, float(o["max_per_day"]) / v) for k, v in day_weight.items()}
    if len(tx) > o["max_pings"]:
        step = len(tx) / o["max_pings"]
        tx = [tx[int(i * step)] for i in range(o["max_pings"])]
    zmax = GH[5][-1][0]
    fold = {id(s): fold_of(P, s["lat"], s["lon"], o) for s in tx}

    def plan(rc, by_fold=None):
        """[(ping, its model, the model's cut)] in build order."""
        out, cuts = [], {}
        for s in tx:
            r = (by_fold or {}).get(fold[id(s)], rc)
            if id(r) not in cuts:
                cuts[id(r)] = r._cut(base_db + o["max_shift_db"] + 6.0, zmax, sigma)
            out.append((s, r, cuts[id(r)]))
        return out

    def build(rc, by_fold=None):
        """Every ping's g(e) table under the coverage model ``rc`` (its tau, its link losses), or
        under ``by_fold[fold]`` for the pings of a fold that has its own model."""
        todo = [(s, r, near(r, s, r.model["tau"], cut)) for s, r, cut in plan(rc, by_fold)]
        prefill(todo)
        return [build_one(r, s, r.model["tau"], nearby) for s, r, nearby in todo]

    def near(rc, s, tau, cut):
        """The device level at ``s`` and the repeaters a handheld there might reach before the
        link loss, [(node index, node, d, dx, dy, b, p_open)]: the hopeless ones over open
        ground are left out."""
        x, y = P.xy(s["lat"], s["lon"])
        dev = rc.offset(s["lat"], s["lon"], "street") - rc.table["street"][0] + base_db
        e_max = dev + o["max_shift_db"] + zmax * sigma
        out = []
        for k, node in enumerate(rc.nodes):
            pk, vx, vy, vlat, vlon, t_eff, r_eff = node
            dx, dy = vx - x, vy - y
            d = math.hypot(dx, dy)
            if d > cut:
                continue
            b = mean_snr(m, d, min(t_eff, r_eff), 0.0) - m["c"]
            po = p_open(m, d)
            if po * Phi((b + e_max + rc.learned.max_up) / tau) < 1e-3:
                continue
            out.append((k, node, d, dx, dy, b, po))
        return dev, e_max, out

    B = accel.backend() if engine == "auto" else engine

    def prefill(todo):
        """The link losses build_one will ask for, all at once on the array engine: one terrain
        profile and one pass of the learned trees per pair took 90 % of the stage in Python
        (140 s for an instance with 1,200 pings and 900 trees). Each cache key gets the losses
        of the first ping that asks for it, as in build_one, the terrain in FP64."""
        if B is None:
            return
        req: dict = {}
        for s, r, (_, _, nearby) in todo:
            for k, node, d, *_ in nearby:
                key = (id(r), round(s["lat"], 3), round(s["lon"], 3), node[0])
                if key not in losses:
                    req.setdefault(id(r), (r, {}))[1].setdefault(key, (s["lat"], s["lon"], k, d))
        if not req:
            return
        from .fastgrid import ArrayReach
        xp, f64 = B.xp, B.np.float64
        with accel.gpu_lock(B):
            for r, pairs in req.values():
                lat, lon, ni, d = zip(*pairs.values())
                loss, _ = ArrayReach(B, r).link_loss(xp.asarray(lat, dtype=f64), xp.asarray(lon, dtype=f64),
                                                    xp.asarray(ni, dtype=B.np.int64), xp.asarray(d, dtype=f64),
                                                    HANDHELD_HEIGHT_M, exact=True)
                losses.update(zip(pairs, (float(v) for v in B.asnumpy(loss))))
            B.free()

    def build_one(rc, s, tau, nearby):
        g = _Ping()
        g.lat, g.lon, g.ok = s["lat"], s["lon"], int(s["ok"])
        g.y = 0 if id(s) in gone else g.ok
        g.who, g.day, g.ts = s.get("contact") or s["contributor"], s["ts"] // 86400, s["ts"]
        g.sigma = sigma
        g.group = group_key(s)
        g.w = day_scale[g.group[:2]] / groups[g.group]
        g.ext = bool(s.get("external_antenna"))
        g.fold = fold[id(s)]
        g.dev, e_max, cand = nearby
        sectors = defaultdict(list)
        for _, node, d, dx, dy, b, po in cand:
            b -= link_loss(rc, s["lat"], s["lon"], node, d)
            if po * Phi((b + e_max) / tau) < 1e-3:
                continue
            sectors[sector_of(dx, dy)].append((po, b))
        g.tabulate(list(sectors.values()), tau, g.dev - o["max_shift_db"] - zmax * sigma - 1.0, e_max + 1.0)
        return g

    pings = build(reach)
    q5 = GH[5]
    prior = float(o["prior_db"])
    lim = float(o["max_shift_db"])

    def nll(shift, subset, quad):
        return sum(g.w * _logloss(g.y, g.p(shift, quad)) for g in subset) + shift * shift / (2 * prior * prior)

    def fit(subset):
        if not subset:
            return 0.0
        return _golden(lambda s: nll(s, subset, q5), -lim, lim)

    def fit_classes(subset):
        """One offset per device class: an external antenna is not a handheld, but once its own
        level is fitted its pings say as much about where the model is wrong."""
        return {ext: fit([g for g in subset if g.ext == ext]) for ext in (False, True)}

    def scores(preds):
        sw = sum(w for _, _, w in preds)
        if not sw:
            return None
        return {"n": len(preds), "log_loss": round(sum(w * _logloss(y, p) for y, p, w in preds) / sw, 4),
                "brier": round(sum(w * (p - y) ** 2 for y, p, w in preds) / sw, 4),
                "predicted": round(sum(w * p for _, p, w in preds) / sw, 3),
                "observed": round(sum(w * y for y, _, w in preds) / sw, 3)}

    def reliability(preds, bins=10):
        acc = [[0.0, 0.0, 0.0, 0] for _ in range(bins)]
        for y, p, w in preds:
            k = min(bins - 1, int(p * bins))
            a = acc[k]
            a[0] += w
            a[1] += w * p
            a[2] += w * y
            a[3] += 1
        return [{"lo": k / bins, "hi": (k + 1) / bins, "n": a[3], "weight": round(a[0], 1),
                 "predicted": round(a[1] / a[0], 3), "observed": round(a[2] / a[0], 3)} for k, a in enumerate(acc) if a[0] > 0]

    def effective(subset):
        # Kish size on the independent units of weighting, not on their repeated readings.
        weights = defaultdict(float)
        for g in subset:
            weights[g.group] += g.w
        sw = math.fsum(weights.values())
        return round(sw * sw / math.fsum(w * w for w in weights.values()), 9) if sw else 0.0

    n_eff = effective(pings)
    hand_eff = effective([g for g in pings if not g.ext])
    enough_hand = hand_eff >= o["min_pings"]

    before = served if isinstance(served, dict) else {}
    was_on = lambda name: (before.get(name) or {}).get("on")
    switches = {}

    def handheld_cv(subset):
        """Compare each candidate at the offset it can actually serve."""
        hand = [g for g in subset if not g.ext]
        folds = sorted({g.fold for g in hand})
        if len(folds) < 2:
            return None, [], False, [], [], None
        preds, plain, groups = [], [], []
        for k in folds:
            shift = fit([g for g in hand if g.fold != k])
            preds.extend((g.y, g.p(shift, q5), g.w) for g in hand if g.fold == k)
            plain.extend((g.y, g.p(0.0, q5), g.w) for g in hand if g.fold == k)
            groups.extend(g.group for g in hand if g.fold == k)
        better, said = _switch(plain, preds, groups, was_on("shift"))
        use_shift = bool(o["apply"] and enough_hand and better)
        return ({"folds": len(folds), "model": scores(plain), "calibrated": scores(preds)}, preds, use_shift,
                preds if use_shift else plain, groups, said)

    def as_served(result):
        return result[0]["calibrated" if result[2] else "model"]

    physical_cv = selected_cv = handheld_cv(pings)
    # ---- the learned layer for handhelds: switched on by the pings, never by the links alone
    learned = {"available": bool(reach_learned is not None), "applied": False,
               "reason": "unavailable" if reach_learned is None else "too-few-pings", "min_pings": o["min_learned_pings"]}
    pings_l = pings_full = learned_cv = None
    if reach_learned is not None and pings:
        street = reach_learned.learned.street_trained
        # trained on these discoveries, the trees would judge their own pings in sample (2.20: a
        # log loss of 0.54 against 0.79 that a day the trees never saw did not confirm). Each fold's
        # pings are scored by the street trees fitted without that fold; the repeater trees never
        # saw a ping, so without street trees every ping is held out already
        complete = set(fold.values()).issubset(reach_folds or {})
        if not street or complete:
            pings_l = build(reach_learned, reach_folds)
            learned_cv = handheld_cv(pings_l)
        # every ping under the whole layer: what it predicts where it never saw the ping (after it was trained)
        pings_full = build(reach_learned) if street else pings_l
        if pings_l is None:
            learned["reason"] = "no-held-out"
        elif physical_cv[0] is not None:
            sp, sl = as_served(physical_cv), as_served(learned_cv)
            better, switches["learned"] = _switch(physical_cv[3], learned_cv[3], physical_cv[4], was_on("learned"))
            if street:
                # the street links held out by square (learn.fit, cv.device) must agree
                held = (reach_learned.learned.payload.get("street_cv") or {}).get("gain_per_link")
                better = better and held is not None and held > 0
                learned["street_gain_per_link"] = held
                learned["learned_in_sample"] = as_served(handheld_cv(pings_full))
            enough = hand_eff >= o["min_learned_pings"]
            learned.update(physical=sp, learned=sl, applied=bool(better and enough), street_trained=street, held_out=True,
                           reason="applied" if better and enough else ("too-few-pings" if not enough else "no-gain"))
        else:
            learned["reason"] = "one-fold" if hand_eff else "too-few-pings"
    if reach_learned is not None and trained is not None and pings and pings_full is not None:
        # champion and challenger on the pings that came after the layer was trained: the physics
        # and the layer each at the handheld offset they fitted on the run before
        shifts = {"physical": fit([g for g in pings if not g.ext]) if physical_cv[2] else 0.0,
                  "learned": fit([g for g in pings_l if not g.ext]) if learned_cv and learned_cv[2] else 0.0}
        section["prospective"], section["_prospective_state"] = prospective_rows(
            pings, pings_full, prospective, trained=trained, now=now, shifts=shifts, quad=q5, cfg=o)
        veto = section["prospective"].get("verdict") == "physical"
        learned["prospective"] = section["prospective"].get("verdict")
        if learned["applied"] and veto:
            learned.update(applied=False, reason="prospective-regression")
    if reach_learned is not None and pings and learned["applied"]:
        # the held-out predictions from here on: the offsets and the field are fitted on what
        # the layer predicts where it never saw the discoveries, as it will on a new street
        pings, reach, selected_cv = pings_l, reach_learned, learned_cv
    if selected_cv[5]:
        switches["shift"] = selected_cv[5]
    section["learned"] = learned
    section["tx"] = {"n": len(pings), "n_effective": round(n_eff, 1), "n_effective_handheld": round(hand_eff, 1),
                     "success": sum(g.ok for g in pings), "answer_gone": sum(g.ok - g.y for g in pings),
                     "external_antenna": sum(g.ext for g in pings), "kinds": kinds}
    calibration = {"applied": False, "shift_db": 0.0, "offset_db": base_db, "reason": "too-few-pings"}
    if pings:
        hand = [g for g in pings if not g.ext]
        shift = fit(hand) if hand else 0.0
        h = 0.25
        curv = (nll(shift + h, hand, q5) - 2 * nll(shift, hand, q5) + nll(shift - h, hand, q5)) / (h * h) if hand else 0
        se = 1 / math.sqrt(curv) if curv > 0 else None
        ext = [g for g in pings if g.ext]
        base_preds = [(g.y, g.p(0.0, q5), g.w) for g in pings]
        cv, cv_preds, applied, *_ = selected_cv
        fitted_preds = [(g.y, g.p(shift, q5), g.w) for g in hand]
        calibration = {
            "applied": applied, "shift_db": round(shift, 2), "se_db": round(se, 2) if se else None,
            "offset_db": round(base_db + (shift if applied else 0.0), 2), "fitted_offset_db": round(base_db + shift, 2),
            "reason": "applied" if applied else ("disabled" if not o["apply"] else "too-few-pings" if not enough_hand
                                                 else "no-gain" if cv else "one-fold"),
            "min_pings": o["min_pings"], "prior_db": prior, "max_shift_db": lim,
            "external_shift_db": round(fit(ext), 2) if len(ext) >= 20 else None, "n_external": len(ext),
        }
        # the same handheld pings as the corrected model: an antenna on a roof is another device
        hand_preds = [q for g, q in zip(pings, base_preds) if not g.ext]
        section["scores"] = {"model": scores(hand_preds), "fitted_in_sample": scores(fitted_preds), "cross_validated": cv}
        section["reliability"] = {"model": reliability(hand_preds),
                                  "calibrated": reliability(cv_preds if cv_preds else fitted_preds)}
        # the map: cells with what happened and what was predicted
        cs = o["cell_m"] / 1000
        cells = defaultdict(lambda: [0, 0, 0.0, 0.0])
        for g, (_, pb, _) in zip(pings, base_preds):
            x, y = P.xy(g.lat, g.lon)
            c = cells[(round(x / cs), round(y / cs))]
            c[0] += 1
            c[1] += g.ok
            c[2] += pb
            c[3] += g.p(shift, q5) if not g.ext else pb
        section["cells"] = {"step_m": o["cell_m"], "columns": ["lat", "lon", "pings", "answered", "p_model", "p_calibrated"],
                            "rows": [[*(round(v, 5) for v in P.ll(i * cs, j * cs)), min(c[0], CELL_PINGS),
                                      c[1] if c[0] <= CELL_PINGS else round(CELL_PINGS * c[1] / c[0]), round(c[2] / c[0], 3), round(c[3] / c[0], 3)]
                                     for (i, j), c in sorted(cells.items())]}
        if o["candidates"]:
            section["candidates"] = candidates(pings, base_preds, P, o)
    section["calibration"] = calibration
    section["field"] = _field(pings, o, P, calibration, hand_eff, scores, q5, fit_classes, was_on("field"), switches)
    section["served"] = {}
    for name, on in (("shift", calibration["applied"]), ("learned", learned["applied"]), ("field", section["field"]["applied"])):
        last = before.get(name) or {}
        section["served"][name] = {"on": bool(on), "since": last["since"] if last.get("on") == bool(on) and last.get("since") else round(now),
                                   **switches.get(name, {"gain": None, "se": None})}

    # ---- hearings: the SNR heard against the model's expected link SNR (the model handhelds get)
    tau = reach.model["tau"]
    offset_now = calibration["fitted_offset_db"] if pings else base_db
    by_prefix = defaultdict(list)
    for pk, n in nodes.items():
        for k in (2, 4, 6, 8):
            by_prefix[pk[:k]].append(pk)
    per = defaultdict(lambda: {"down": [], "up": [], "n": 0, "km": 0.0})
    stats = defaultdict(int)
    by_km = defaultdict(list)       # the bias by distance: a missing short-range term would show here
    for s in kept:
        for h in s["hears"]:
            stats["hearings"] += 1
            if h.get("pubkey"):
                cands = [h["pubkey"]] if h["pubkey"] in nodes else []
            else:
                cands = by_prefix.get(h["hop"] or "", [])
            if not cands:
                stats["unresolved"] += 1
                continue
            dev = reach.offset(s["lat"], s["lon"], "street") - reach.table["street"][0] + offset_now
            scored = []
            for pk in cands:
                lat, lon, t_eff, r_eff, _ = nodes[pk]
                d = max(0.05, haversine_km(s["lat"], s["lon"], lat, lon))
                loss = link_loss(reach, s["lat"], s["lon"], (pk, None, None, lat, lon, t_eff, r_eff), d)
                down = mean_snr(m, d, t_eff, dev) - loss
                p = p_open(m, d) * Phi((down - m["c"]) / tau)
                scored.append((p, pk, d, down, mean_snr(m, d, dev, r_eff) - loss))
            scored.sort(reverse=True)
            p, pk, d, down, up = scored[0]
            if len(scored) > 1 and scored[1][0] >= 0.25 * p:
                stats["ambiguous"] += 1
                continue
            stats["resolved"] += 1
            r = per[pk]
            r["n"] += 1
            r["km"] = max(r["km"], d)
            # what had to decode for the hearing to be uploaded: the repeater's packet only (RX), or the
            # ping up and the answer down (TX echo, DISC, TRACE), over the same shadowing
            floor = m["c"] - (down if h["kind"] == "rx" else min(up, down))
            if h.get("snr") is not None:
                r["down"].append((h["snr"] - down, floor))
                by_km[sum(d >= km for km in SNR_BINS_KM)].append(r["down"][-1])
            if h.get("remote_snr") is not None:
                r["up"].append((h["remote_snr"] - up, floor))
    med = lambda xs: round(statistics.median(x for x, _ in xs), 1) if xs else None
    reps = []
    for pk, r in per.items():
        bd, sd = _truncated_bias(r["down"], tau)
        bu, su = _truncated_bias(r["up"], tau)
        reps.append({"pk": pk, "name": nodes[pk][4], "hearings": r["n"], "max_km": round(r["km"], 1),
                     "down_bias_db": bd, "down_se_db": sd, "up_bias_db": bu, "up_se_db": su, **_bound((bd, sd), (bu, su)),
                     "down_raw_db": med(r["down"]), "up_raw_db": med(r["up"]), "n_down": len(r["down"]), "n_up": len(r["up"])})
    reps.sort(key=lambda r: (-r["hearings"], r["pk"]))
    all_down = [x for r in per.values() for x in r["down"]]
    all_up = [x for r in per.values() for x in r["up"]]
    bd, sd = _truncated_bias(all_down, tau, 10.0)
    bu, su = _truncated_bias(all_up, tau, 10.0)
    section["snr"] = {"hearings": dict(stats), "down_bias_db": bd, "down_se_db": sd, "up_bias_db": bu, "up_se_db": su, **_bound((bd, sd), (bu, su)),
                      "down_raw_db": med(all_down), "up_raw_db": med(all_up),
                      "n_down": len(all_down), "n_up": len(all_up), "offset_db": round(offset_now, 2), "threshold_db": round(m["c"], 1),
                      "by_distance": [{"km": [(0.0, *SNR_BINS_KM)[k], SNR_BINS_KM[k] if k < len(SNR_BINS_KM) else None], "n": len(xs),
                                       "down_bias_db": (e := _truncated_bias(xs, tau, 10.0))[0], "down_se_db": e[1], **_bound(e)}
                                      for k, xs in sorted(by_km.items())],
                      "repeaters": reps}
    section["ok"] = bool(pings) or bool(reps)
    if not section["ok"]:
        section["reason"] = "no-pings"
    return section


PROSPECTIVE_VERSION = 2         # 2: rows recorded from success-only uploads are dropped


def _ping_uid(g) -> str:
    return hashlib.sha256(json.dumps([g.who, int(g.ts), round(g.lat, 5), round(g.lon, 5)]).encode()).hexdigest()[:20]


def prospective_rows(phys, full, state: dict | None, *, trained, now: float, shifts: dict, quad, cfg: dict) -> tuple[dict, dict]:
    """The physics against the learned layer on pings neither had seen: (report section, state).

    Each handheld ping is recorded once, the first run that sees it after the layer was trained
    (an upload whose ping predates the training never counts, even if it arrived later): its
    outcome, what the physics predicted (``phys``) and what the whole layer predicted (``full``),
    each at the handheld offset its pipeline fitted on the run before (``state["shift"]``), so
    nothing in a recorded prediction was fitted on that ping. The physics never sees a ping (it is
    fitted on the repeater links), the layer only the uploads before its training. Rows are kept
    ``prospective_days``; pings of one contributor in one 100 m square on one day share a weight
    of 1, as in assurance.temporal.

    The verdict compares the two on the same pings, paired: the weighted mean of the log loss
    difference (layer minus physics) and its standard error. Past ``prospective_min_pings``
    effective pings, a difference beyond ``prospective_z`` standard errors names the better one
    ("learned" or "physical"); otherwise "undecided". The layer serving handhelds while the physics
    beats it this way is switched off (evaluate): the champion falls back to the challenger
    without anyone touching the configuration, and comes back once the pings say so."""
    o = {**DEFAULTS, **(cfg or {})}
    state = state if isinstance(state, dict) and state.get("version") == PROSPECTIVE_VERSION else {}
    prev = state.get("shift") or {}
    since = now - float(o["prospective_days"]) * 86400
    rows = [r for r in state.get("rows", []) if since <= r["ts"] <= now + 600]
    seen = {r["id"] for r in rows}
    added = 0
    if trained is not None:
        for g, gl in zip(phys, full):
            if g.ext or g.ts <= trained or g.ts < since:
                continue
            uid = _ping_uid(g)
            if uid in seen:
                continue
            seen.add(uid)
            group = hashlib.sha256(json.dumps([g.who, int(g.day), round(g.lat, 3), round(g.lon, 3)]).encode()).hexdigest()[:16]
            rows.append({"id": uid, "ts": int(g.ts), "group": group, "y": int(g.y),
                         "p": round(g.p(float(prev.get("physical", 0.0)), quad), 5),
                         "pl": round(gl.p(float(prev.get("learned", 0.0)), quad), 5), "trained": int(trained)})
            added += 1
    counts = defaultdict(int)
    for r in rows:
        counts[r["group"]] += 1
    w = [1.0 / counts[r["group"]] for r in rows]
    sw = sum(w)
    out = {"source": "measured", "method": "prospective-paired", "days": o["prospective_days"], "n": len(rows),
           "added": added, "min_pings": o["prospective_min_pings"], "verdict": "undecided"}
    if rows and sw > 0:
        n_eff = len(counts)

        def score(key):
            return {"log_loss": round(sum(v * _logloss(r["y"], r[key]) for v, r in zip(w, rows)) / sw, 4),
                    "brier": round(sum(v * (r[key] - r["y"]) ** 2 for v, r in zip(w, rows)) / sw, 4),
                    "predicted": round(sum(v * r[key] for v, r in zip(w, rows)) / sw, 3)}
        d = [_logloss(r["y"], r["pl"]) - _logloss(r["y"], r["p"]) for r in rows]
        # One paired difference per contributor/day/cell. Duplicating observations
        # inside a cell must neither satisfy the minimum nor shrink the error bar.
        differences = defaultdict(float)
        for r, v, x in zip(rows, w, d):
            differences[r["group"]] += v * x
        mean = statistics.fmean(differences.values())
        se = statistics.stdev(differences.values()) / math.sqrt(n_eff) if n_eff > 1 else None
        out.update(n_effective=round(n_eff, 1), observed=round(sum(v * r["y"] for v, r in zip(w, rows)) / sw, 3),
                   physical=score("p"), learned=score("pl"), difference=round(mean, 4),
                   se=round(se, 4) if se is not None else None,
                   first=min(r["ts"] for r in rows) // 86400 * 86400, models=len({r["trained"] for r in rows}))
        z = float(o["prospective_z"])
        if se is not None and n_eff >= float(o["prospective_min_pings"]) and abs(mean) > z * se:
            out["verdict"] = "learned" if mean < 0 else "physical"
    new_state = {"version": PROSPECTIVE_VERSION, "rows": rows,
                 "shift": {k: round(float(v), 3) for k, v in shifts.items()}}
    return out, new_state


def candidates(pings, preds, P, o) -> dict:
    """Squares where handheld pings, answered or not, keep contradicting the model's prediction:
    where a street scan could tell why. A square is published only with at least
    ``candidate_min_contributors`` people and ``candidate_min_days`` days in it (its centre,
    rounded, and counts; never a time, a track or a contributor), so no single route shows.
    Uploads through one shared public key count as one contributor."""
    cs = float(o["candidate_cell_m"]) / 1000
    cells = defaultdict(list)
    for g, (y, p, _) in zip(pings, preds):
        if g.ext:
            continue
        x, yy = P.xy(g.lat, g.lon)
        cells[(round(x / cs), round(yy / cs))].append((g, y, p))
    rows, withheld = [], 0
    for (i, j), items in cells.items():
        n = len(items)
        if n < o["candidate_min_attempts"]:
            continue
        k = sum(y for _, y, _ in items)
        mean = sum(p for _, _, p in items)
        var = sum(p * (1 - p) for _, _, p in items)
        z = (k - mean) / math.sqrt(var) if var > 0 else 0.0
        gap = k / n - mean / n
        if abs(z) < o["candidate_min_z"] or abs(gap) < o["candidate_min_gap"]:
            continue
        if (len({g.who for g, _, _ in items}) < o["candidate_min_contributors"]
                or len({g.day for g, _, _ in items}) < o["candidate_min_days"]):
            withheld += 1
            continue
        lat, lon = P.ll(i * cs, j * cs)
        rows.append({"lat": round(lat, 4), "lon": round(lon, 4), "attempts": n, "answered": k, "unanswered": n - k,
                     "measured_share": round(k / n, 2), "predicted_share": round(mean / n, 2),
                     "direction": "worse" if gap < 0 else "better", "z": round(z, 1)})
    rows.sort(key=lambda r: -abs(r["z"]))
    return {"cell_m": o["candidate_cell_m"], "min_attempts": o["candidate_min_attempts"],
            "min_contributors": o["candidate_min_contributors"], "min_days": o["candidate_min_days"],
            "withheld": withheld, "rows": rows}


def survey(grid: dict, population, measured, P, province=None, *, cell_km: float = 1.0, top: int = 30,
           spacing_km: float = 3.0, mask=None) -> dict | None:
    """Where the campaign stands and where a ping would teach the most. Residents
    (population.Population points) are grouped in squares of ``cell_km`` on the projection ``P``,
    each with the street chance of the coverage ``grid`` where they live; ``measured`` are the
    published wardrive cells ([lat, lon, ...]). A square counts as measured once it holds a ping.
    The others are ranked by residents x p (1 - p): a ping tells most where the model hesitates
    and counts most where people live. Each province first gets its best PROVINCE_TARGETS, or the
    whole campaign would go where the most people live, and the rest is filled nationally.
    ``mask`` (coverage.inside_mask) keeps the residents that coverage.inside counts, for one total.
    ``by_province`` says how far each one is. Targets keep ``spacing_km`` between them so the list is
    not one town. Only model output and census counts: nothing about a contributor."""
    from .coverage import GRID_NODATA, grid_bytes
    raw, n = grid_bytes(grid), grid["size"]
    (south, west), (north, east) = grid["bounds"]
    def key(lat, lon):
        x, y = P.xy(lat, lon)
        return round(x / cell_km), round(y / cell_km)
    squares = defaultdict(lambda: [0.0, 0.0])       # residents, residents x P
    for lat, lon, people in population.points:
        r, c = int((north - lat) / (north - south) * n), int((lon - west) / (east - west) * n)
        if 0 <= r < n and 0 <= c < n and raw[r * n + c] != GRID_NODATA and (mask is None or mask[r * n + c]):
            sq = squares[key(lat, lon)]
            sq[0] += people
            sq[1] += people * raw[r * n + c] / 250
    total = sum(sq[0] for sq in squares.values())
    if total <= 0:
        return None
    done = {key(row[0], row[1]) for row in measured} & squares.keys()
    area = {k: province(*P.ll(k[0] * cell_km, k[1] * cell_km)) if province else None for k in squares}
    ranked = [(gain, k) for gain, k in sorted(((sq[1] * (1 - sq[1] / sq[0]), k) for k, sq in squares.items() if k not in done),
                                              reverse=True) if gain > 0]
    picked, per = {}, defaultdict(int)
    for quota in (PROVINCE_TARGETS, None):
        for gain, k in ranked:
            if len(picked) >= top:
                break
            if k in picked or quota and (area[k] is None or per[area[k]] >= quota):
                continue
            if all(math.dist(k, a) * cell_km >= spacing_km for a in picked):
                picked[k] = gain
                per[area[k]] += 1
    targets = []
    for i, j in sorted(picked, key=lambda k: (picked[k], k), reverse=True):
        people, expected = squares[(i, j)]
        lat, lon = P.ll(i * cell_km, j * cell_km)
        targets.append((i, j, round(lat, 4), round(lon, 4), round(people), round(expected / people, 2), area[(i, j)]))
    provinces = {a: {"residents": 0.0, "measured_squares": 0, "measured": 0.0} for a in sorted({a for a in area.values() if a})}
    for k, (people, _) in squares.items():
        if row := provinces.get(area[k]):
            row["residents"] += people
            row["measured_squares"] += k in done
            row["measured"] += people if k in done else 0.0
    return {"cell_km": cell_km, "residents": round(total), "squares": len(squares), "measured_squares": len(done),
            "measured_share": round(sum(squares[k][0] for k in done) / total, 4),
            "by_province": {a: {"residents": round(r["residents"]), "measured_squares": r["measured_squares"],
                                "measured_share": round(r["measured"] / r["residents"], 4), "targets": per[a]}
                            for a, r in provinces.items() if r["residents"] > 0},
            "columns": ["lat", "lon", "residents", "p_model", "area"], "targets": [list(t[2:]) for t in targets]}


def _switch(plain, other, groups, was_on) -> tuple[bool, dict]:
    """Whether ``other``'s predictions should serve in place of ``plain``'s, [(outcome, p, weight)] of
    the same held-out pings in the same order, ``groups`` their units of weighting (repeated readings
    of one place on one day must not shrink the error). Past one standard error of the paired log loss
    difference the pings decide; inside it the last choice (``was_on``) stands, or the better score
    when there is none. Returns (decision, {"gain": log loss saved, "se"})."""
    d = [(_logloss(y, p) - _logloss(y, q), w) for (y, p, w), (_, q, _) in zip(plain, other)]
    sw = sum(w for _, w in d)
    if not sw:
        return False, {"gain": None, "se": None}
    gain = sum(w * v for v, w in d) / sw
    units = defaultdict(float)
    for (v, w), g in zip(d, groups):
        units[g] += w * (v - gain)
    se = math.sqrt(sum(u * u for u in units.values())) / sw
    decided = abs(gain) > se or was_on is None
    return gain > 0 if decided else bool(was_on), {"gain": round(gain, 4), "se": round(se, 4)}


def _field(pings, o, P, calibration, hand_eff, scores, q5, fit_classes, was_on=None, switches=None) -> dict:
    """The spatial correction (Field): what the pings still say once each device class's offset is
    fitted, checked on held-out squares (the field of the other folds, the offsets of the other
    folds) and applied only with enough pings and a better held-out log loss."""
    out = {"applied": False, "reason": "disabled" if not o["field"] else "too-few-pings", "min_pings": o["min_field_pings"]}
    if not (o["field"] and pings):
        return out
    mk = lambda: Field(P, float(o["field_step_m"]) / 1000, float(o["field_bandwidth_m"]) / 1000, float(o["field_prior"]),
                       float(o["field_max_logit"]))
    folds = sorted({g.fold for g in pings if not g.ext})
    if len(folds) < 2:
        out["reason"] = "one-fold"
        return out
    base, fielded, groups = [], [], []
    for k in folds:
        # Fit both offsets and local residuals on the same training partition.
        # Using every training point's own CV offset would include the test fold.
        train = [g for g in pings if g.fold != k]
        shifts = fit_classes(train)
        if not calibration["applied"]:
            shifts[False] = 0.0
        F = mk().fit((g.lat, g.lon, g.y, g.p(shifts[g.ext], q5), g.w) for g in train)
        for g in pings:
            if g.fold == k and not g.ext:
                p = g.p(shifts[False], q5)
                base.append((g.y, p, g.w))
                groups.append(g.group)
                fielded.append((g.y, F.apply(p, g.lat, g.lon), g.w))
    sb, sf = scores(base), scores(fielded)
    enough = hand_eff >= o["min_field_pings"]
    better, said = _switch(base, fielded, groups, was_on)
    if switches is not None:
        switches["field"] = said
    # the handheld at the offset the map uses, the external antennas at their own level
    shift = {False: calibration["shift_db"] if calibration.get("applied") else 0.0, True: fit_classes(pings)[True]}
    F = mk().fit([(g.lat, g.lon, g.y, g.p(shift[g.ext], q5), g.w) for g in pings])
    out.update(applied=bool(enough and better), reason="applied" if enough and better else ("too-few-pings" if not enough else "no-gain"),
               cross_validated={"model": sb, "corrected": sf}, n_cells=len(F.cells), **F.to_json())
    return out


def load(path, center, radius_km: float, since: float, until: float) -> list[dict]:
    st = WardriveStore(path, readonly=True)
    try:
        return st.samples(center, radius_km, since, until)
    finally:
        st.close()


def import_file(store: WardriveStore, path: str | Path, contributor: str, now: float | None = None) -> dict:
    """A MeshMapper offline export ({"pings": [...]}), a Custom API body ({"data": [...]}) or a
    JSON list of items, or JSON lines of either."""
    text = Path(path).read_text(encoding="utf-8")
    try:
        docs = [json.loads(text)]
    except json.JSONDecodeError:
        docs = [json.loads(line) for line in text.splitlines() if line.strip()]
    items = []
    for doc in docs:
        if isinstance(doc, list):
            items += doc
        elif isinstance(doc, dict):
            items += doc.get("pings") or doc.get("data") or ([doc] if "type" in doc else [])
    total = {"accepted": 0, "duplicates": 0, "rejected": 0, "reasons": {}}
    for i in range(0, len(items), 500):
        r = store.add(items[i:i + 500], contributor=contributor, via="import", now=now)
        for k in ("accepted", "duplicates", "rejected"):
            total[k] += r[k]
        for k, v in r["reasons"].items():
            total["reasons"][k] = total["reasons"].get(k, 0) + v
    return total
