"""Private observers pilot: your own fixed MeshCore receivers beside ON8AR/CoreScope, kept apart.

Off by default (``private_observers.enabled``). Nothing here touches the CoreScope collection, ``mesh.db``
or the published dashboard: private receptions go to their own database (``private.db`` beside the packet
store) and meet ON8AR's data only in ``private-compare``.

Collector side, the existing companion collector (sources/companion.py) publishes to a private MQTT broker
instead of writing to a store; the firmware is unchanged and the collector sends nothing over the air. A
companion's RX log frame holds SNR, RSSI and the packet bytes but no radio timestamp, so a reception carries
the collector's clock when the frame was read (``ts_source: "collector"``). Heartbeats say whether the radio
is really listening: link up, radio answering, expected radio profile, receive counter moving.

An observer can also run the MeshCore observer firmware (agessaman's MQTT observer, repeater or companion
build), which publishes over its own WiFi to ``<prefix>/<PUBLIC_KEY>/packets`` and ``/status`` with a custom
broker slot. Its messages carry no session or sequence number and the device clock (NTP) at the moment it
publishes, after its queue (``ts_source: "publish"``): a redelivery is the same message, a republication the
same frame, SNR and RSSI within seconds, and a frame queued during an outage arrives late. Its periodic
status becomes the heartbeat: online, expected radio profile, receive counter moving.

Three things are kept apart:

- packet: the MeshCore hash (payload type and payload), what ``packets`` holds;
- emission: one transmission of a packet's bytes by one radio at one time. A repeater's retransmission is
  another emission (its path differs on air), and so is a later send of the same bytes;
- reception: one observer decoding one emission, with its own time, SNR and RSSI.

ON8AR and a private observer hearing the same emission make one emission and two receptions. An MQTT
redelivery is the same message (observer, session, sequence number) and never a new reception. Matching
never rests on the hash alone: two receptions can share an emission only with the same bytes on air (hash
and path), a compatible radio profile, and times that agree once each private clock's offset to ON8AR is
measured. A reception that could belong to two emissions stays raw and unmatched.

An observer that is offline or not listening provides no failed receptions: its exposure comes from its
heartbeats only, and an emission outside it is neither heard nor missed.
"""
from __future__ import annotations

import bisect
import copy
import hashlib
import json
import math
import re
import sqlite3
import sys
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from . import database
from . import __version__, decoder, privacy
from .store import Store

COLLECTOR = f"meshinsight-companion/{__version__}"
# collector: the companion collector's host clock when the radio handed it the frame; publish: the observer
# firmware's own clock when it sent the MQTT message, after its queue (late when the uplink was down)
TS_SOURCES = ("collector", "radio", "publish")
FIRMWARE = "meshcore-observer-firmware"   # agessaman's MQTT observer firmware (repeater or companion builds)
PUBKEY_RE = re.compile(r"^[0-9A-Fa-f]{64}$")
FW_STATUS_S = 300.0                # the firmware's status interval by default (mqtt.interval, 1 to 60 minutes)
FW_REPEAT_S = 30.0                 # the same frame, SNR and RSSI again this soon: a republished message
# 48 characters at most: the analyzer takes a 64-hex observer id for a repeater's public key (analysis.load),
# and a receive-only companion must never enter the relay candidates.
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,47}$")
PLACEMENTS = ("fixed",)           # rooftop, terrace, window: street receivers belong to wardriving
MAX_FUTURE_S = 86400.0
MAX_AGE_S = 30 * 86400.0

DEFAULTS = {
    "enabled": False,
    "db": None,                    # default: private.db beside the packet store
    "broker": {"host": None, "port": 8883, "tls": True, "ca_certs": None, "username": None,
               "password_env": "MESHINSIGHT_PRIVATE_MQTT_PASSWORD", "keepalive": 60},
    "topic_prefix": "brumesh/private",
    "ingest_client_id": "meshinsight-private-ingest",
    "heartbeat_s": 30.0,
    "stall_s": 900.0,              # receive counter frozen this long: not listening (0 disables)
    "retention_days": None,        # receptions and heartbeats older than this are deleted (None: kept)
    "radio": None,                 # expected profile "MHz,kHz,sf,cr"; another one is not listening to this mesh
    # [{"id", "name", "placement": "fixed", "lat", "lon", "height_m", "antenna", "gain_dbi"}]; an observer on the
    # MeshCore observer firmware adds "pubkey" (its 64-hex public key, the topic's device segment) and
    # "status_interval_s" (its mqtt.interval in seconds)
    "observers": [],
    "match": {
        "k": 4.0,                  # tolerance: k robust spreads of the clock residual, plus a floor
        "floor_s": 0.5,
        "ref_floor_s": 1.0,        # ON8AR stamps whole seconds
        "uncalibrated_s": 1.0,     # spread assumed before min_calibration shared emissions
        "max_s": 10.0,
        "near_factor": 3.0,        # a second emission this close makes a reception ambiguous
        "min_calibration": 20,
        "calibration_span_s": 20.0,
        "late_s": 120.0,           # publish-time stamps: an earlier ON8AR emission this close may be the same one
    },
    "split": {"salt": "brumesh-private-v1", "test_fraction": 0.3, "block_hours": 24},
    "gate": {"min_blocks": 5, "min_points": 200},
}


def _num(v):
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return x if math.isfinite(x) else None


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def settings(cfg: dict) -> dict:
    """The pilot's settings over DEFAULTS, validated (ValueError)."""
    conf = _merge(DEFAULTS, cfg.get("private_observers") or {})
    seen, keys = set(), set()
    for o in conf["observers"]:
        oid = o.get("id") if isinstance(o, dict) else None
        if not isinstance(oid, str) or not ID_RE.match(oid):
            raise ValueError(f"private observer id {oid!r}: lower-case letters, digits, '.', '_', '-', 2 to 48 characters")
        if oid in seen:
            raise ValueError(f"private observer {oid} listed twice")
        seen.add(oid)
        if o.get("placement", "fixed") not in PLACEMENTS:
            raise ValueError(f"private observer {oid}: placement must be 'fixed' (street receivers go through wardriving)")
        for key in ("lat", "lon", "height_m", "gain_dbi"):
            if o.get(key) is not None and _num(o[key]) is None:
                raise ValueError(f"private observer {oid}: {key} must be a number")
        pk = o.get("pubkey")
        if pk is not None:
            if not isinstance(pk, str) or not PUBKEY_RE.match(pk):
                raise ValueError(f"private observer {oid}: pubkey must be the radio's 64-hex public key")
            if pk.upper() in keys:
                raise ValueError(f"private observer {oid}: public key listed twice")
            keys.add(pk.upper())
        if o.get("status_interval_s") is not None:
            v = _num(o["status_interval_s"])
            if v is None or not 60 <= v <= 3600:
                raise ValueError(f"private observer {oid}: status_interval_s must be the firmware's mqtt.interval, 60 to 3600 s")
    if conf["radio"] is not None and decoder.parse_radio(conf["radio"]) is None:
        raise ValueError("private_observers.radio must read 'MHz,kHz,sf,cr'")
    for key, low in (("heartbeat_s", 1.0), ("stall_s", 0.0)):
        v = _num(conf[key])
        if v is None or v < low:
            raise ValueError(f"private_observers.{key} must be a number of at least {low:g}")
        conf[key] = v
    if conf["retention_days"] is not None and ((v := _num(conf["retention_days"])) is None or v < 1):
        raise ValueError("private_observers.retention_days must be null or at least 1")
    return conf


def observer_ids(conf: dict) -> set[str] | None:
    """Observers the ingest accepts: those configured, or any well-formed id when none is."""
    return {o["id"] for o in conf["observers"]} or None


def topics(prefix: str, observer: str) -> tuple[str, str]:
    return f"{prefix}/{observer}/rx", f"{prefix}/{observer}/status"


def firmware_observers(conf: dict) -> dict[str, dict]:
    """Observers on the MeshCore observer firmware, by upper-case public key (their topic's device segment),
    with what judging their status needs."""
    return {o["pubkey"].upper(): {"id": o["id"], "interval_s": _num(o.get("status_interval_s")) or FW_STATUS_S,
                                  "radio": conf["radio"], "stall_s": conf["stall_s"]}
            for o in conf["observers"] if o.get("pubkey")}


def _iso_ts(v) -> float | None:
    """Epoch seconds from the firmware's ISO 8601 stamps, which always carry their UTC offset."""
    if not isinstance(v, str):
        return None
    try:
        d = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.timestamp() if d.tzinfo is not None else None


def radio_string(self_info: dict | None) -> str | None:
    """'MHz,kHz,sf,cr' from a companion's SELF_INFO, the format of observers.radio."""
    s = self_info or {}
    f, bw, sf, cr = (_num(s.get(k)) for k in ("radio_freq", "radio_bw", "radio_sf", "radio_cr"))
    if None in (f, bw, sf, cr) or f <= 0:
        return None
    return f"{f:g},{bw:g},{int(sf)},{int(cr)}"


def same_profile(a: str | None, b: str | None) -> bool | None:
    """Same radio profile (frequency within 100 kHz), or None when either is unknown."""
    pa, pb = decoder.parse_radio(a), decoder.parse_radio(b)
    if pa is None or pb is None:
        return None
    return abs(pa[0] - pb[0]) <= 0.1 and pa[1:] == pb[1:]


# ---------------------------------------------------------------------------------------------- collector
class Publisher:
    """Turns companion radio events into MQTT messages through ``publish(topic, payload, qos, retain)``.

    Every message carries the observer's stable id, the collector session and a sequence number: together
    they name it, so a broker redelivery is recognised downstream. Receptions use QoS 1 without retain;
    heartbeats are retained so a late subscriber sees the last state at once."""

    def __init__(self, observer: str, publish, *, prefix: str = DEFAULTS["topic_prefix"],
                 heartbeat_s: float = DEFAULTS["heartbeat_s"], stall_s: float = DEFAULTS["stall_s"],
                 expected_radio: str | None = None, clock=time.time, session: str | None = None):
        if not ID_RE.match(observer or ""):
            raise ValueError(f"private observer id {observer!r} is not valid")
        self.observer, self.publish, self.clock = observer, publish, clock
        self.heartbeat_s, self.stall_s, self.expected = float(heartbeat_s), float(stall_s), expected_radio
        self.session = session or uuid.uuid4().hex[:16]
        self.rx_topic, self.status_topic = topics(prefix, observer)
        self.seq = 0
        self.started = clock()
        self.counts = {"rx": 0, "rejected": 0}
        self.radio, self.radio_pubkey = None, None
        self._counter, self._counter_moved, self._uptime = None, self.started, None

    def _send(self, topic: str, msg: dict, retain: bool):
        self.publish(topic, json.dumps(msg, separators=(",", ":"), allow_nan=False), 1, retain)

    def _next(self) -> int:
        self.seq += 1
        return self.seq

    def set_radio(self, self_info: dict | None):
        info = self_info or {}
        self.radio = radio_string(info) or self.radio
        key = info.get("public_key")
        self.radio_pubkey = key.lower() if isinstance(key, str) else self.radio_pubkey

    def on_rx(self, payload: dict | None) -> bool:
        """One RX_LOG_DATA event. ``payload`` holds the packet bytes; the library's ``raw_hex`` also
        carries the SNR and RSSI bytes in front and is never used."""
        ts = self.clock()
        p = payload if isinstance(payload, dict) else {}
        raw = p.get("payload")
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.hex()
        try:
            if not isinstance(raw, str):
                raise decoder.DecodeError("no packet bytes")
            decoder.decode(raw)
        except decoder.DecodeError:
            self.counts["rejected"] += 1
            return False
        self._send(self.rx_topic, {
            "v": 1, "kind": "rx", "observer": self.observer, "session": self.session, "seq": self._next(),
            "ts": round(ts, 3), "ts_source": "collector", "raw": raw.lower(),
            "snr": _num(p.get("snr")), "rssi": _num(p.get("rssi")),
            "radio": self.radio, "radio_pubkey": self.radio_pubkey, "collector": COLLECTOR,
        }, retain=False)
        self.counts["rx"] += 1
        return True

    def heartbeat(self, probe: dict) -> dict:
        """``probe``: {"connected", "self_info", and what the radio answered: "core", "radio", "packets"
        (GET_STATS) or "battery"}. Listening needs the link, an answer, the expected profile and a receive
        counter that moved within ``stall_s``."""
        now = self.clock()
        self.set_radio(probe.get("self_info"))
        core, radio_stats, packets = (probe.get(k) if isinstance(probe.get(k), dict) else {}
                                      for k in ("core", "radio", "packets"))
        reasons = []
        if not probe.get("connected"):
            reasons.append("disconnected")
        if not (core or radio_stats or packets or isinstance(probe.get("battery"), dict)):
            reasons.append("no_reply")
        if self.expected:
            same = same_profile(self.radio, self.expected)
            if same is None:
                reasons.append("radio_profile_unknown")
            elif not same:
                reasons.append("radio_profile")
        uptime = _num(core.get("uptime_secs"))
        rebooted = uptime is not None and self._uptime is not None and uptime < self._uptime
        self._uptime = uptime if uptime is not None else self._uptime
        # the radio's own receive counter when it gives one, else the frames this collector forwarded
        counter = _num(packets.get("recv"))
        counter = self.counts["rx"] + self.counts["rejected"] if counter is None else counter
        if counter != self._counter:
            self._counter, self._counter_moved = counter, now
        if self.stall_s and now - self._counter_moved > self.stall_s:
            reasons.append("rx_stalled")
        listening = not reasons
        msg = {
            "v": 1, "kind": "status", "observer": self.observer, "session": self.session, "seq": self._next(),
            "ts": round(now, 3), "ts_source": "collector", "state": "listening" if listening else "not_listening",
            "listening": listening, "reasons": reasons, "interval_s": self.heartbeat_s, "stall_s": self.stall_s,
            "uptime_s": uptime, "rebooted": rebooted, "radio": self.radio, "radio_pubkey": self.radio_pubkey,
            "rx_forwarded": self.counts["rx"], "rx_rejected": self.counts["rejected"], "rx_counter": counter,
            "noise_floor": _num(radio_stats.get("noise_floor")), "rx_air_s": _num(radio_stats.get("rx_air_secs")),
            "battery_mv": _num(core.get("battery_mv")), "started": round(self.started, 3), "collector": COLLECTOR,
        }
        self._send(self.status_topic, msg, retain=True)
        return msg

    def offline(self, reason: str = "stopped") -> dict:
        msg = {"v": 1, "kind": "status", "observer": self.observer, "session": self.session, "seq": self._next(),
               "ts": round(self.clock(), 3), "ts_source": "collector", "state": "offline", "listening": False,
               "reasons": [reason], "interval_s": self.heartbeat_s, "collector": COLLECTOR}
        self._send(self.status_topic, msg, retain=True)
        return msg

    def will(self) -> tuple[str, str]:
        """The broker's last will for this session: offline, stamped when the ingest receives it."""
        return self.status_topic, json.dumps({
            "v": 1, "kind": "status", "observer": self.observer, "session": self.session, "lwt": True,
            "ts": None, "ts_source": "ingest", "state": "offline", "listening": False,
            "reasons": ["connection_lost"], "collector": COLLECTOR}, separators=(",", ":"))


def mqtt_client(conf: dict, client_id: str, *, clean_session: bool = True, will: tuple[str, str] | None = None):
    """A paho client for the private broker (password from the environment variable the config names)."""
    import os
    try:
        import paho.mqtt.client as mqtt  # type: ignore
    except ImportError:
        raise SystemExit("paho-mqtt is not installed: pip install paho-mqtt")
    b = conf["broker"]
    if not b.get("host"):
        raise SystemExit("private_observers.broker.host is not set")
    try:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, clean_session=clean_session)
    except AttributeError:                       # paho < 2
        client = mqtt.Client(client_id=client_id, clean_session=clean_session)
    if b.get("username"):
        client.username_pw_set(b["username"], os.environ.get(b.get("password_env") or "") or None)
    if b.get("tls", True):
        client.tls_set(ca_certs=b.get("ca_certs"))
    if will:
        client.will_set(will[0], will[1], qos=1, retain=True)
    client.max_queued_messages_set(0)           # keep every reception while the broker is unreachable
    client.reconnect_delay_set(1, 60)
    return client


# ---------------------------------------------------------------------------------------------- store
SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS receptions (
    id INTEGER PRIMARY KEY,
    msg_key TEXT NOT NULL UNIQUE,
    observer TEXT NOT NULL, session TEXT NOT NULL, seq INTEGER NOT NULL,
    hash TEXT NOT NULL, raw_hex TEXT NOT NULL,
    path TEXT NOT NULL, hops INTEGER NOT NULL, hash_size INTEGER NOT NULL,
    route_type INTEGER, payload_type INTEGER,
    ts REAL NOT NULL, ts_source TEXT NOT NULL,
    snr REAL, rssi REAL, radio TEXT, radio_pubkey TEXT, collector TEXT,
    source TEXT NOT NULL, received REAL NOT NULL, deliveries INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_receptions_ts ON receptions(ts);
CREATE INDEX IF NOT EXISTS ix_receptions_hash ON receptions(hash);
CREATE INDEX IF NOT EXISTS ix_receptions_observer_hash ON receptions(observer, hash);
CREATE TABLE IF NOT EXISTS heartbeats (
    id INTEGER PRIMARY KEY,
    msg_key TEXT NOT NULL UNIQUE,
    observer TEXT NOT NULL, session TEXT NOT NULL, seq INTEGER,
    ts REAL NOT NULL, ts_source TEXT NOT NULL,
    listening INTEGER NOT NULL, state TEXT NOT NULL,
    interval_s REAL, uptime_s REAL, detail_json TEXT,
    source TEXT NOT NULL, received REAL NOT NULL, deliveries INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_heartbeats ON heartbeats(observer, ts);
CREATE TABLE IF NOT EXISTS observers (
    id TEXT PRIMARY KEY, name TEXT, placement TEXT NOT NULL, lat REAL, lon REAL, height_m REAL,
    antenna TEXT, gain_dbi REAL, updated REAL
);
CREATE TABLE IF NOT EXISTS counters (name TEXT PRIMARY KEY, n INTEGER NOT NULL);
"""


class PrivateStore:
    """Private receptions and heartbeats, apart from mesh.db. One row per message, whatever the deliveries."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        schema = database.schema_for(path)
        if schema:
            self.conn = database.Postgres(schema)
        else:
            self.conn = sqlite3.connect(str(self.path), timeout=60)
            self.conn.row_factory = sqlite3.Row
            self.conn.executescript(SCHEMA)
        self.blocklist = None       # privacy.Blocklist of the packet store: a hidden node is not kept here either
        self._radios: dict[str, str | None] = {}

    def close(self):
        self.conn.commit()
        self.conn.close()

    def commit(self):
        self.conn.commit()

    def prune(self, now: float, days: float) -> int:
        """Forget what was received more than ``days`` ago; the observers' own records stay."""
        gone = sum(max(0, self.conn.execute(f"DELETE FROM {table} WHERE received<?", (now - days * 86400,)).rowcount)
                   for table in ("receptions", "heartbeats"))
        self.conn.commit()
        return gone

    def _bump(self, name: str, n: int = 1):
        self.conn.execute("INSERT INTO counters(name, n) VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET n = counters.n + ?",
                          (name, n, n))

    def counters(self) -> dict[str, int]:
        return {r[0]: r[1] for r in self.conn.execute("SELECT name, n FROM counters ORDER BY name")}

    def upsert_observers(self, observers: list[dict], now: float | None = None):
        for o in observers:
            self.conn.execute(
                """INSERT INTO observers(id, name, placement, lat, lon, height_m, antenna, gain_dbi, updated)
                   VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,
                   placement=excluded.placement, lat=excluded.lat, lon=excluded.lon, height_m=excluded.height_m,
                   antenna=excluded.antenna, gain_dbi=excluded.gain_dbi, updated=excluded.updated""",
                (o["id"], o.get("name"), o.get("placement", "fixed"), _num(o.get("lat")), _num(o.get("lon")),
                 _num(o.get("height_m")), o.get("antenna"), _num(o.get("gain_dbi")), now if now is not None else time.time()))

    def _hidden(self, pubkey, fields: dict) -> bool:
        keys = self.blocklist.keys() if self.blocklist else ()
        return bool(keys) and ((pubkey or "").lower() in keys or privacy.names(fields, keys))

    def _reject(self, reason: str) -> str:
        self._bump("rejected:" + reason)
        return "rejected:" + reason

    def ingest(self, topic: str, payload: bytes | str, source: str, received: float,
               allowed: set[str] | None = None, firmware: dict[str, dict] | None = None) -> str:
        """Store one broker message: 'new', 'duplicate' (a redelivery), 'conflict' (same key, other
        content: kept as first received), 'ignored' (an observer firmware's own transmission) or
        'rejected:<reason>'. ``firmware``: firmware_observers(conf), the only firmware publishers accepted."""
        try:
            msg = json.loads(payload if isinstance(payload, str) else payload.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return self._reject("json")
        if isinstance(msg, dict) and msg.get("v") is None and "origin_id" in msg:
            return self._firmware(topic, msg, source, received, firmware or {})
        if not isinstance(msg, dict) or msg.get("v") != 1:
            return self._reject("version")
        kind, observer, session = msg.get("kind"), msg.get("observer"), msg.get("session")
        if kind not in ("rx", "status"):
            return self._reject("kind")
        if not isinstance(observer, str) or not ID_RE.match(observer):
            return self._reject("observer")
        # a publisher speaks only for the observer its topic names (the broker ACL keeps each to its own)
        parts = topic.split("/")
        if len(parts) < 3 or parts[-1] != kind or parts[-2] != observer:
            return self._reject("topic")
        if allowed is not None and observer not in allowed:
            return self._reject("unknown_observer")
        if not isinstance(session, str) or not session or len(session) > 64:
            return self._reject("session")
        seq = msg.get("seq")
        if kind == "status" and msg.get("lwt") is True:
            key, seq = f"{observer}:{session}:lwt", None
        elif isinstance(seq, int) and not isinstance(seq, bool) and seq >= 0:
            key = f"{observer}:{session}:{seq}"
        else:
            return self._reject("seq")
        if isinstance(msg.get("radio_pubkey"), str) and self._hidden(msg["radio_pubkey"], {}):
            self._bump("ignored:hidden")
            return "ignored"
        if kind == "rx":
            return self._rx(msg, key, seq, source, received)
        return self._status(msg, key, seq, source, received)

    def _rx(self, msg, key, seq, source, received) -> str:
        ts, raw = _num(msg.get("ts")), msg.get("raw")
        if msg.get("ts_source") not in TS_SOURCES:
            return self._reject("ts_source")
        if ts is None or ts > received + MAX_FUTURE_S or ts < received - MAX_AGE_S:
            return self._reject("ts")
        if not isinstance(raw, str):
            return self._reject("raw")
        try:
            pkt = decoder.decode(raw)
        except decoder.DecodeError:
            return self._reject("decode")
        if self._hidden(None, pkt.fields):
            self._bump("ignored:hidden")
            return "ignored"
        snr, rssi = _num(msg.get("snr")), _num(msg.get("rssi"))
        row = self.conn.execute("SELECT hash, ts, snr, rssi FROM receptions WHERE msg_key=?", (key,)).fetchone()
        if row is not None:
            if (row["hash"], row["ts"], row["snr"], row["rssi"]) == (pkt.hash, round(ts, 3), snr, rssi):
                self.conn.execute("UPDATE receptions SET deliveries = deliveries + 1 WHERE msg_key=?", (key,))
                self._bump("duplicate:rx")
                return "duplicate"
            self._bump("conflict:rx")
            return "conflict"
        radio, pubkey, collector = (msg.get(k) if isinstance(msg.get(k), str) else None
                                    for k in ("radio", "radio_pubkey", "collector"))
        self.conn.execute(
            """INSERT INTO receptions(msg_key, observer, session, seq, hash, raw_hex, path, hops, hash_size,
                   route_type, payload_type, ts, ts_source, snr, rssi, radio, radio_pubkey, collector, source, received)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (key, msg["observer"], msg["session"], seq, pkt.hash, pkt.raw.hex(), ",".join(pkt.path), len(pkt.path),
             pkt.hash_size, pkt.route_type, pkt.payload_type, round(ts, 3), msg["ts_source"], snr, rssi,
             radio, pubkey, collector, source, received))
        self._bump("new:rx")
        return "new"

    def _status(self, msg, key, seq, source, received) -> str:
        ts, ts_source = _num(msg.get("ts")), msg.get("ts_source")
        if msg.get("lwt") is True or ts is None:
            ts, ts_source = received, "ingest"   # the will has no time of its own: when it reached us
        elif ts_source not in TS_SOURCES or ts > received + MAX_FUTURE_S or ts < received - MAX_AGE_S:
            return self._reject("ts")
        if self.conn.execute("SELECT 1 FROM heartbeats WHERE msg_key=?", (key,)).fetchone():
            self.conn.execute("UPDATE heartbeats SET deliveries = deliveries + 1 WHERE msg_key=?", (key,))
            self._bump("duplicate:status")
            return "duplicate"
        listening = msg.get("listening") is True
        state = msg.get("state") if isinstance(msg.get("state"), str) else ("listening" if listening else "not_listening")
        detail = {k: msg[k] for k in ("reasons", "stall_s", "rebooted", "radio", "radio_pubkey", "rx_forwarded",
                                      "rx_rejected", "rx_counter", "noise_floor", "rx_air_s", "battery_mv",
                                      "started", "collector") if k in msg}
        self.conn.execute(
            """INSERT INTO heartbeats(msg_key, observer, session, seq, ts, ts_source, listening, state, interval_s,
                   uptime_s, detail_json, source, received) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (key, msg["observer"], msg["session"], seq, ts, ts_source, int(listening), state[:32],
             _num(msg.get("interval_s")), _num(msg.get("uptime_s")),
             json.dumps(detail, separators=(",", ":"), default=str), source, received))
        self._bump("new:status")
        return "new"

    # ---------------------------------------------------------------------------------- observer firmware
    def _firmware(self, topic, msg, source, received, firmware) -> str:
        """A message of the MeshCore observer firmware: ``<prefix>/<PUBLIC_KEY>/packets`` or ``/status``.
        It has no session or sequence number and stamps the moment it publishes, so a redelivery is the same
        message and a republication the same frame, SNR and RSSI a few seconds later."""
        parts, pk = topic.split("/"), msg.get("origin_id")
        if (len(parts) < 3 or parts[-1] not in ("packets", "status") or not isinstance(pk, str)
                or not PUBKEY_RE.match(pk) or parts[-2].upper() != pk.upper()):
            return self._reject("topic")
        obs = firmware.get(pk.upper())
        if obs is None:
            return self._reject("unknown_observer")
        if self._hidden(pk, {}):
            self._bump("ignored:hidden")
            return "ignored"
        ts = _iso_ts(msg.get("timestamp"))
        if ts is None or ts > received + MAX_FUTURE_S or ts < received - MAX_AGE_S:
            return self._reject("ts")
        if parts[-1] == "packets":
            return self._fw_packet(msg, obs, pk.upper(), round(ts, 3), source, received)
        return self._fw_status(msg, obs, pk.upper(), ts, source, received)

    def _fw_radio(self, observer: str) -> str | None:
        if observer not in self._radios:
            r = self.conn.execute("SELECT detail_json FROM heartbeats WHERE observer=? ORDER BY ts DESC LIMIT 1",
                                  (observer,)).fetchone()
            self._radios[observer] = json.loads(r[0] or "{}").get("radio") if r else None
        return self._radios[observer]

    def _fw_packet(self, msg, obs, pk, ts, source, received) -> str:
        if msg.get("direction") != "rx":
            self._bump("ignored:tx")        # its own transmissions (adverts) are not receptions
            return "ignored"
        raw = msg.get("raw")
        if not isinstance(raw, str):
            return self._reject("raw")
        try:
            pkt = decoder.decode(raw)
        except decoder.DecodeError:
            return self._reject("decode")
        if self._hidden(None, pkt.fields):
            self._bump("ignored:hidden")
            return "ignored"
        snr, rssi, raw_hex = _num(msg.get("SNR")), _num(msg.get("RSSI")), pkt.raw.hex()
        digest = hashlib.sha256(f"{msg.get('timestamp')}|{raw_hex}|{snr}|{rssi}".encode()).hexdigest()[:24]
        key = f"{obs['id']}:fw:{digest}"
        row = self.conn.execute(
            """SELECT msg_key FROM receptions WHERE msg_key=? OR (observer=? AND hash=? AND raw_hex=?
                   AND snr IS ? AND rssi IS ? AND ts BETWEEN ? AND ?) LIMIT 1""",
            (key, obs["id"], pkt.hash, raw_hex, snr, rssi, ts - FW_REPEAT_S, ts + FW_REPEAT_S)).fetchone()
        if row is not None:
            self.conn.execute("UPDATE receptions SET deliveries = deliveries + 1 WHERE msg_key=?", (row["msg_key"],))
            self._bump("duplicate:rx")
            return "duplicate"
        self.conn.execute(
            """INSERT INTO receptions(msg_key, observer, session, seq, hash, raw_hex, path, hops, hash_size,
                   route_type, payload_type, ts, ts_source, snr, rssi, radio, radio_pubkey, collector, source, received)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (key, obs["id"], "fw", 0, pkt.hash, raw_hex, ",".join(pkt.path), len(pkt.path), pkt.hash_size,
             pkt.route_type, pkt.payload_type, ts, "publish", snr, rssi, self._fw_radio(obs["id"]), pk, FIRMWARE,
             source, received))
        self._bump("new:rx")
        return "new"

    def _fw_status(self, msg, obs, pk, ts, source, received) -> str:
        """The firmware's status becomes a heartbeat. Listening needs 'online', the expected radio profile and
        a receive counter that moved within stall_s; without stats nothing shows the radio hears."""
        oid, key = obs["id"], f"{obs['id']}:fw:status:{msg.get('timestamp')}"
        if self.conn.execute("SELECT 1 FROM heartbeats WHERE msg_key=?", (key,)).fetchone():
            self.conn.execute("UPDATE heartbeats SET deliveries = deliveries + 1 WHERE msg_key=?", (key,))
            self._bump("duplicate:status")      # the retained status, sent again on every subscription
            return "duplicate"
        stats = msg.get("stats") if isinstance(msg.get("stats"), dict) else {}
        radio = msg.get("radio") if isinstance(msg.get("radio"), str) else None
        uptime, counter = _num(stats.get("uptime_secs")), _num(stats.get("packets_received"))
        prev = self.conn.execute("SELECT ts, uptime_s, detail_json FROM heartbeats WHERE observer=? AND ts < ? "
                                 "ORDER BY ts DESC LIMIT 1", (oid, ts)).fetchone()
        pd = json.loads(prev["detail_json"] or "{}") if prev else {}
        rebooted = bool(prev) and uptime is not None and prev["uptime_s"] is not None and uptime < prev["uptime_s"]
        moved = ts
        if prev and not rebooted and counter is not None and counter == _num(pd.get("rx_counter")):
            moved = _num(pd.get("rx_moved")) or prev["ts"]
        online = msg.get("status") == "online"
        reasons = [] if online else ["offline"]
        if obs["radio"]:
            same = same_profile(radio, obs["radio"])
            if same is None:
                reasons.append("radio_profile_unknown")
            elif not same:
                reasons.append("radio_profile")
        if counter is None:
            reasons.append("no_stats")
        elif obs["stall_s"] and ts - moved > obs["stall_s"]:
            reasons.append("rx_stalled")
        listening = not reasons
        detail = {"reasons": reasons, "stall_s": obs["stall_s"], "rebooted": rebooted, "radio": radio,
                  "radio_pubkey": pk, "rx_counter": counter, "rx_moved": moved,
                  "noise_floor": _num(stats.get("noise_floor")), "rx_air_s": _num(stats.get("rx_air_secs")),
                  "battery_mv": _num(stats.get("battery_mv")), "queue_len": _num(stats.get("queue_len")),
                  "repeat": msg.get("repeat"), "model": msg.get("model"),
                  "firmware_version": msg.get("firmware_version"), "collector": FIRMWARE}
        self.conn.execute(
            """INSERT INTO heartbeats(msg_key, observer, session, seq, ts, ts_source, listening, state, interval_s,
                   uptime_s, detail_json, source, received) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (key, oid, "fw", None, ts, "publish", int(listening),
             "listening" if listening else "not_listening" if online else "offline", obs["interval_s"], uptime,
             json.dumps(detail, separators=(",", ":"), default=str), source, received))
        self._radios[oid] = radio
        self._bump("new:status")
        return "new"

    # ------------------------------------------------------------------------------------------ reads
    def statuses(self) -> dict[str, list[dict]]:
        out = defaultdict(list)
        for r in self.conn.execute("SELECT observer, session, ts, listening, interval_s, uptime_s, detail_json "
                                   "FROM heartbeats ORDER BY ts"):
            d = json.loads(r["detail_json"] or "{}")
            out[r["observer"]].append({"session": r["session"], "ts": r["ts"], "listening": bool(r["listening"]),
                                       "interval_s": r["interval_s"], "uptime_s": r["uptime_s"],
                                       "reasons": d.get("reasons") or [], "stall_s": _num(d.get("stall_s"))})
        return dict(out)

    def receptions(self, since: float, until: float) -> list[dict]:
        return [{"key": f"private:{r['id']}", "id": r["id"], "msg_key": r["msg_key"], "observer": r["observer"],
                 "hash": r["hash"], "path": r["path"], "ts": r["ts"], "ptype": r["payload_type"],
                 "route": r["route_type"], "snr": r["snr"], "rssi": r["rssi"], "radio": r["radio"],
                 "raw_hex": r["raw_hex"], "ts_source": r["ts_source"]}
                for r in self.conn.execute("SELECT * FROM receptions WHERE ts >= ? AND ts < ? ORDER BY ts", (since, until))]

    def bounds(self) -> tuple[float, float] | None:
        lo, hi = self.conn.execute("SELECT MIN(ts), MAX(ts) FROM receptions").fetchone()
        return (lo, hi) if lo is not None else None


def run_ingest(store: PrivateStore, conf: dict, duration_s: float | None = None, log=None) -> dict:
    """Subscribe to every private observer's topics (QoS 1, persistent session, so the broker keeps
    messages while the ingest is down) and store them. Redeliveries are counted, never stored twice."""
    from queue import Empty, SimpleQueue
    prefix, allowed, firmware = conf["topic_prefix"], observer_ids(conf), firmware_observers(conf)
    b = conf["broker"]
    source = f"mqtt:{b['host']}:{b['port']}"
    pending, outcome = SimpleQueue(), Counter()
    client = mqtt_client(conf, conf["ingest_client_id"], clean_session=False)

    def on_connect(client, userdata, flags, rc, *args):
        for t in (f"{prefix}/+/rx", f"{prefix}/+/status", f"{prefix}/+/packets"):
            client.subscribe(t, qos=1)
        if log:
            log(f"[private] connected rc={rc}, subscribed {prefix}/+/rx|status|packets")

    def on_message(client, userdata, msg):
        pending.put((msg.topic, bytes(msg.payload), time.time()))

    def consume(item):
        outcome[store.ingest(item[0], item[1], source, item[2], allowed, firmware).split(":")[0]] += 1

    client.on_connect, client.on_message = on_connect, on_message
    store.upsert_observers(conf["observers"])
    client.connect(b["host"], int(b["port"]), keepalive=int(b.get("keepalive") or 60))
    deadline = None if duration_s is None else time.monotonic() + duration_s
    next_commit = next_prune = time.monotonic() + 5
    client.loop_start()
    try:
        while deadline is None or time.monotonic() < deadline:
            wake = next_commit if deadline is None else min(next_commit, deadline)
            try:
                consume(pending.get(timeout=max(0, wake - time.monotonic())))
            except Empty:
                pass
            if time.monotonic() >= next_commit:
                store.commit()
                next_commit = time.monotonic() + 5
            if conf["retention_days"] is not None and time.monotonic() >= next_prune:
                store.prune(time.time(), conf["retention_days"])
                next_prune = time.monotonic() + 3600
    except KeyboardInterrupt:
        pass
    finally:
        client.disconnect()
        client.loop_stop()
        while not pending.empty():
            consume(pending.get_nowait())
        store.commit()
    return dict(outcome)


# ---------------------------------------------------------------------------------------------- exposure
def exposure(statuses: list[dict], grace: float = 2.5) -> list[tuple[float, float]]:
    """Time spans an observer was demonstrably listening, on its own clock: between two consecutive
    heartbeats of one collector session that both say listening, at most ``grace`` intervals apart, with
    no radio reboot in between. A stalled receive counter also removes the ``stall_s`` before it."""
    rows = sorted(statuses, key=lambda s: s["ts"])
    spans = []
    for a, b in zip(rows, rows[1:]):
        if not (a["listening"] and b["listening"]) or not a.get("session") or a.get("session") != b.get("session"):
            continue
        gap = b["ts"] - a["ts"]
        if gap <= 0 or gap > grace * (a.get("interval_s") or DEFAULTS["heartbeat_s"]):
            continue
        ua, ub = a.get("uptime_s"), b.get("uptime_s")
        if ua is not None and ub is not None and ub + 5 + 0.01 * gap < ua + gap:
            continue        # the radio restarted between the two heartbeats
        spans.append((a["ts"], b["ts"]))
    cuts = [(s["ts"] - s["stall_s"], s["ts"]) for s in rows if "rx_stalled" in (s.get("reasons") or ()) and s.get("stall_s")]
    for c0, c1 in cuts:
        spans = [piece for a, b in spans for piece in ((a, min(b, c0)), (max(a, c1), b)) if piece[1] > piece[0]]
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def exposed(spans: list[tuple[float, float]], t: float) -> bool:
    i = bisect.bisect_right(spans, (t, math.inf)) - 1
    return i >= 0 and spans[i][0] <= t <= spans[i][1]


def overlap(spans: list[tuple[float, float]], a: float, b: float) -> float:
    return sum(max(0.0, min(b, y) - max(a, x)) for x, y in spans)


# ---------------------------------------------------------------------------------------------- matching
def _median(xs):
    s = sorted(xs)
    n = len(s)
    if not n:
        return None
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def _spread(xs) -> float:
    m = _median(xs)
    return 1.4826 * _median([abs(x - m) for x in xs])


def _group_key(r) -> tuple:
    # TRACE paths hold SNR bytes and mesh.db keeps them empty: such a group is the hash alone
    trace = r.get("ptype") == decoder.PT_TRACE
    return r["hash"], "" if trace else (r.get("path") or ""), trace


def match(ref: list[dict], private: list[dict], opts: dict | None = None) -> dict:
    """Emissions behind ``ref`` (ON8AR receptions) and the class of every ``private`` reception.

    Rows: {key, observer, hash, path, ts, ptype}. The ON8AR emissions are built from ON8AR alone, so they are
    the same with or without private observers; a private reception then joins one of them, starts an
    emission ON8AR did not hear, or stays ambiguous. Clock offsets of each private observer to ON8AR come
    from emissions both heard once each; until ``min_calibration`` of them, no offset and a wider tolerance."""
    o = {**DEFAULTS["match"], **(opts or {})}
    k, cap = float(o["k"]), float(o["max_s"])
    groups: dict[tuple, tuple[list, list]] = defaultdict(lambda: ([], []))
    for r in ref:
        groups[_group_key(r)][0].append(r)
    for r in private:
        groups[_group_key(r)][1].append(r)
    # clock calibration on groups that look like one emission: everyone once, a short span
    dev, ref_dev = defaultdict(list), []
    for (_, _, trace), (R, P) in groups.items():
        everyone = [x["observer"] for x in R + P]
        if trace or not R or len(everyone) < 2 or len(set(everyone)) != len(everyone):
            continue
        ts = [x["ts"] for x in R + P]
        if max(ts) - min(ts) > o["calibration_span_s"]:
            continue
        c = _median([x["ts"] for x in R])
        if len(R) >= 2:
            ref_dev.extend(x["ts"] - c for x in R)
        for x in P:
            dev[x["observer"]].append(x["ts"] - c)
    s_ref = _spread(ref_dev) if len(ref_dev) >= o["min_calibration"] else o["uncalibrated_s"]
    tau_ref = min(cap, k * s_ref + o["ref_floor_s"])
    offsets = {}
    for p in sorted({x["observer"] for x in private}):
        d = dev.get(p, [])
        cal = len(d) >= o["min_calibration"]
        off, s = (_median(d), _spread(d)) if cal else (0.0, float(o["uncalibrated_s"]))
        # compared with ON8AR's whole seconds: their quantization adds to the floor
        offsets[p] = {"offset_s": round(off, 3), "spread_s": round(s, 3), "n": len(d), "calibrated": cal,
                      "tolerance_s": round(min(cap, k * s + max(o["floor_s"], o["ref_floor_s"])), 3)}
    ref_hashes = {r["hash"] for r in ref}
    emissions, classes = [], {}

    def tol_pair(a, b):
        sa, sb = offsets[a]["spread_s"], offsets[b]["spread_s"]
        return min(cap, k * math.hypot(sa, sb) + o["floor_s"])

    for (h, path, trace), (R, P) in groups.items():
        R.sort(key=lambda x: x["ts"])
        clusters = []
        for x in R:
            if clusters and x["ts"] - clusters[-1]["t1"] <= tau_ref:
                c = clusters[-1]
                c["rx"].append(x)
                c["t1"] = x["ts"]
            else:
                clusters.append({"rx": [x], "t0": x["ts"], "t1": x["ts"], "private": []})
        for c in clusters:
            per = Counter(x["observer"] for x in c["rx"])
            # one observer decodes one emission once: a repeated observer means several emissions in there
            c["n"] = max(per.values())
        tentative, alone = {}, []
        for x in P:
            t = x["ts"] - offsets[x["observer"]]["offset_s"]
            tol = offsets[x["observer"]]["tolerance_s"]
            if trace and R:
                classes[x["key"]] = {"class": "ambiguous", "reason": "trace"}
                continue
            if R and not offsets[x["observer"]]["calibrated"]:
                # without a measured offset a clock error would turn every shared emission into a new one
                classes[x["key"]] = {"class": "ambiguous", "reason": "uncalibrated_clock"}
                continue
            dist = [max(0.0, c["t0"] - t, t - c["t1"]) for c in clusters]
            cands = [i for i, d in enumerate(dist) if d <= tol]
            near = [i for i, d in enumerate(dist) if d <= o["near_factor"] * tol]
            if not near:
                if x.get("ts_source") == "publish" and any(0 < t - c["t1"] <= o["late_s"] for c in clusters):
                    # stamped when published: a frame queued while the uplink was down comes late
                    classes[x["key"]] = {"class": "ambiguous", "reason": "late_publish"}
                else:
                    alone.append((t, x))
            elif len(cands) == 1 and len(near) == 1 and clusters[cands[0]]["n"] == 1:
                tentative[x["key"]] = (cands[0], x)
            else:
                reason = ("several_emissions" if any(clusters[i]["n"] > 1 for i in cands) else
                          "two_emissions" if len(cands) > 1 else "timing")
                classes[x["key"]] = {"class": "ambiguous", "reason": reason}
        twice = Counter((x["observer"], i) for i, x in tentative.values())
        for key, (i, x) in tentative.items():
            if twice[(x["observer"], i)] > 1:
                classes[key] = {"class": "ambiguous", "reason": "observer_twice"}
            else:
                clusters[i]["private"].append(x)
        for c in clusters:
            e = {"hash": h, "path": path, "t": _median([x["ts"] for x in c["rx"]]), "n": c["n"],
                 "ref": [x["key"] for x in c["rx"]], "private": [x["key"] for x in c["private"]],
                 "ref_observers": len({x["observer"] for x in c["rx"]}),
                 "kind": "shared" if c["private"] else "ref_only", "ptype": c["rx"][0].get("ptype"),
                 "route": c["rx"][0].get("route")}
            for x in c["private"]:
                classes[x["key"]] = {"class": "shared", "emission": len(emissions)}
            emissions.append(e)
        # emissions ON8AR did not hear: private receptions of different observers may share one
        alone.sort(key=lambda tx: tx[0])
        groups_alone = []
        for t, x in alone:
            g = groups_alone[-1] if groups_alone else None
            if (g and x["observer"] not in g["obs"] and
                    all(t - tt <= tol_pair(x["observer"], y["observer"]) for tt, y in g["rx"])):
                g["rx"].append((t, x))
                g["obs"].add(x["observer"])
            else:
                groups_alone.append({"rx": [(t, x)], "obs": {x["observer"]}})
        cls = "new_emission" if h in ref_hashes else "new_packet"
        for g in groups_alone:
            for _, x in g["rx"]:
                classes[x["key"]] = {"class": cls, "emission": len(emissions)}
            emissions.append({"hash": h, "path": path, "t": _median([t for t, _ in g["rx"]]), "n": 1, "ref": [],
                              "private": [x["key"] for _, x in g["rx"]], "ref_observers": 0,
                              "kind": "private_only", "ptype": g["rx"][0][1].get("ptype"),
                              "route": g["rx"][0][1].get("route")})
    return {"offsets": offsets, "ref": {"spread_s": round(s_ref, 3), "tolerance_s": round(tau_ref, 3),
                                        "n": len(ref_dev)},
            "emissions": emissions, "classes": classes}


def summarize(result: dict, ref: list[dict], private: list[dict], start: float, end: float,
              spans: dict[str, list[tuple[float, float]]]) -> dict:
    """What the private observers add in [start, end) on ON8AR's timeline. Emissions count once whatever
    the number of receptions; ambiguous receptions give the range between "none new" and "all new"."""
    inside = lambda t: start <= t < end
    em = [e for e in result["emissions"] if inside(e["t"])]
    ref_in = [r for r in ref if inside(r["ts"])]
    by_key = {r["key"]: r for r in private}
    cls = result["classes"]
    ref_emissions = sum(e["n"] for e in em if e["ref"])
    private_only = [e for e in em if e["kind"] == "private_only"]
    priv_in = [r for r in private if inside(r["ts"] - result["offsets"][r["observer"]]["offset_s"])]
    ambiguous_in = [r for r in priv_in if cls.get(r["key"], {}).get("class") == "ambiguous"]
    ref_packets = {r["hash"] for r in ref_in}
    union = {
        # a packet is its hash: distinct hashes heard, whatever the matching says about emissions
        "ref": {"packets": len(ref_packets), "emissions": ref_emissions, "receptions": len(ref_in)},
        "with_private": {
            "packets": len(ref_packets | {r["hash"] for r in priv_in}),
            "emissions": [ref_emissions + len(private_only), ref_emissions + len(private_only) + len(ambiguous_in)],
            "receptions": len(ref_in) + len(priv_in),
        },
    }
    observers = {}
    # an observer listening without a single reception still has emissions it could have heard
    silent = {p: {"offset_s": 0.0, "spread_s": None, "n": 0, "calibrated": False, "tolerance_s": None}
              for p, sp in spans.items() if p not in result["offsets"] and overlap(sp, start, end) > 0}
    for p, off in {**result["offsets"], **silent}.items():
        sp = [(a - off["offset_s"], b - off["offset_s"]) for a, b in spans.get(p, [])]   # to ON8AR's timeline
        mine = [r for r in priv_in if r["observer"] == p]
        classes = Counter(cls.get(r["key"], {}).get("class", "unmatched") for r in mine)
        reasons = Counter(cls[r["key"]].get("reason") for r in mine if cls.get(r["key"], {}).get("class") == "ambiguous")
        # the ON8AR emissions this observer could have heard: only while it was listening
        due = [e for e in em if e["ref"] and exposed(sp, e["t"])]
        heard = [e for e in due if any(by_key[k]["observer"] == p for k in e["private"] if k in by_key)]
        alone = [e for e in private_only if any(by_key[k]["observer"] == p for k in e["private"] if k in by_key)]
        # a flood's last hop names the transmitter; a direct packet's path is the route still ahead
        tx = Counter(("0-hop" if not e["path"] else e["path"].split(",")[-1] if e.get("route") in (0, 1) else "direct")
                     for e in alone)
        sig = lambda c, f: _median([r[f] for r in mine if r[f] is not None and cls.get(r["key"], {}).get("class") in c])
        observers[p] = {
            "clock": off, "exposed_s": round(overlap(sp, start, end), 1), "window_s": round(end - start, 1),
            "receptions": len(mine), "outside_exposure": sum(1 for r in mine if not exposed(sp, r["ts"] - off["offset_s"])),
            "classes": dict(classes), "ambiguous_reasons": dict(reasons),
            "ref_emissions_exposed": sum(e["n"] for e in due), "heard_with_ref": len(heard),
            "not_heard_while_exposed": sum(e["n"] for e in due) - len(heard),
            "emissions_without_ref": len(alone),
            "top_transmitters_without_ref": [[k, n] for k, n in tx.most_common(10)],
            "median_snr": {"shared": sig(("shared",), "snr"), "without_ref": sig(("new_emission", "new_packet"), "snr")},
            "median_rssi": {"shared": sig(("shared",), "rssi"), "without_ref": sig(("new_emission", "new_packet"), "rssi")},
        }
    return {"counts": union, "observers": observers, "ref_clock": result["ref"]}


# ---------------------------------------------------------------------------------------------- comparison
def block_of(ts: float, block_hours: float) -> int:
    return int(ts // (block_hours * 3600))


def held_out(block: int, salt: str, fraction: float) -> bool:
    h = int(hashlib.sha256(f"{salt}:{block}".encode()).hexdigest()[:8], 16)
    return h / 0x100000000 < fraction


def make_split(start: float, end: float, salt: str, test_fraction: float, block_hours: float) -> dict:
    """Blocks of ``block_hours`` drawn into train or test from a salted hash: the same salt gives the same
    held-out sessions for both arms, now and on any later replay."""
    blocks = list(range(block_of(start, block_hours), block_of(max(start, end - 1e-6), block_hours) + 1))
    test = [b for b in blocks if held_out(b, salt, test_fraction)]
    return {"version": 1, "salt": salt, "test_fraction": test_fraction, "block_hours": block_hours,
            "start": start, "end": end, "train": [b for b in blocks if b not in test], "test": test}


def load_ref(mesh: sqlite3.Connection, since: float, until: float, radio: str | None = None) -> list[dict]:
    """ON8AR (every mesh.db source) receptions; the observer's own transmissions are not receptions, and an
    observer known to sit on another radio profile cannot hear the same emission as ours."""
    radios = {r[0]: r[1] for r in mesh.execute("SELECT id, radio FROM observers")}
    # read-only, so not migrated: a store older than the direction column has no transmissions logged
    tx = ("AND COALESCE(o.direction, '') != 'tx'"
          if isinstance(mesh, database.Postgres) or "direction" in {r[1] for r in mesh.execute("PRAGMA table_info(observations)")} else "")
    out = []
    for r in mesh.execute(
            f"""SELECT o.id, o.hash, o.observer, o.ts, o.snr, o.rssi, o.path, o.radio, NULL, o.source,
                       p.payload_type, p.route_type FROM observations o JOIN packets p ON p.hash = o.hash
                WHERE o.ts >= ? AND o.ts < ? {tx}""", (since, until)):
        if radio and same_profile(r[7] or radios.get(r[2]), radio) is False:
            continue
        out.append({"key": f"ref:{r[0]}", "observer": r[2], "hash": r[1], "ts": r[3], "snr": r[4], "rssi": r[5],
                    "path": r[6] or "", "source": r[9], "ptype": r[10], "route": r[11]})
    return out


def _add(total: dict, part: dict):
    for k, v in part.items():
        if isinstance(v, dict):
            _add(total.setdefault(k, {}), v)
        elif isinstance(v, list) and v and all(isinstance(x, (int, float)) for x in v):
            cur = total.setdefault(k, [0] * len(v))
            total[k] = [a + b for a, b in zip(cur, v)]
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            total[k] = total.get(k, 0) + v


def compare(mesh: sqlite3.Connection, store: PrivateStore, manifest: dict, conf: dict, margin_s: float = 120.0) -> dict:
    """Stage A, "ON8AR alone" against "ON8AR + private observers", block by block: what the private
    observers hear in addition, on the held-out blocks first. No model is trained here."""
    spans = {p: exposure(rows) for p, rows in store.statuses().items()}
    bh = manifest["block_hours"] * 3600
    blocks, totals = {}, {"test": {}, "train": {}}
    for b in sorted(manifest["train"] + manifest["test"]):
        a, z = max(b * bh, manifest["start"]), min((b + 1) * bh, manifest["end"])
        if z <= a:
            continue
        ref = load_ref(mesh, a - margin_s, z + margin_s, conf.get("radio"))
        private = store.receptions(a - margin_s - conf["match"]["max_s"], z + margin_s + conf["match"]["max_s"])
        off_profile = {r["key"] for r in private if conf.get("radio") and same_profile(r["radio"], conf["radio"]) is False}
        private = [r for r in private if r["key"] not in off_profile]
        res = match(ref, private, conf["match"])
        s = summarize(res, ref, private, a, z, spans)
        s["off_profile"] = len(off_profile)
        side = "test" if b in manifest["test"] else "train"
        s["held_out"] = side == "test"
        blocks[str(b)] = s
        _add(totals[side], {"counts": s["counts"], "observers": {p: {k: v for k, v in o.items() if k not in ("clock",)}
                                                                 for p, o in s["observers"].items()}})
    for side in totals.values():
        for o in side.get("observers", {}).values():
            due = o.get("ref_emissions_exposed", 0)
            o["heard_share"] = round(o.get("heard_with_ref", 0) / due, 4) if due else None
            o.pop("median_snr", None)
            o.pop("median_rssi", None)
            o.pop("top_transmitters_without_ref", None)
    return {"split": manifest, "held_out": totals["test"], "training": totals["train"], "blocks": blocks,
            "ingest": store.counters()}


def train_offsets(report: dict) -> dict[str, float]:
    """Each private observer's clock offset to ON8AR: the median of its calibrated training blocks."""
    per = defaultdict(list)
    for b in report["split"]["train"]:
        for p, o in report["blocks"].get(str(b), {}).get("observers", {}).items():
            if o["clock"]["calibrated"]:
                per[p].append(o["clock"]["offset_s"])
    return {p: _median(v) for p, v in per.items()}


def model_gain(points: list[dict], manifest: dict, private_ids: set[str], *, min_blocks: int, min_points: int,
               boot: int = 2000, seed: int = 1) -> dict:
    """Stage B, only with independent test data: both arms' predictions for the same held-out targets.
    Point: {"block", "y" (0/1), "p_ref", "p_private", "rx", "tx"}. No figure unless every point lies in a
    held-out block, no target involves a private observer, and there are enough blocks and points; the
    interval resamples whole blocks, receptions of one session being correlated."""
    test = set(manifest["test"])
    pts = [p for p in points if p.get("y") in (0, 1) and all(isinstance(p.get(k), (int, float)) for k in ("p_ref", "p_private"))]
    reasons = []
    if any(p.get("block") not in test for p in pts):
        reasons.append("points-outside-held-out-blocks")
    if any(p.get("rx") in private_ids or p.get("tx") in private_ids for p in pts):
        reasons.append("target-involves-private-observer")
    blocks = defaultdict(list)
    for p in pts:
        blocks[p.get("block")].append(p)
    if len(blocks) < min_blocks:
        reasons.append("too-few-held-out-blocks")
    if len(pts) < min_points:
        reasons.append("too-few-points")
    out = {"n": len(pts), "blocks": len(blocks), "min_blocks": min_blocks, "min_points": min_points}
    if reasons:
        return {**out, "status": "not-measured", "reasons": reasons}

    def ll(y, p):
        p = min(1 - 1e-6, max(1e-6, p))
        return -math.log(p if y else 1 - p)

    def metrics(key):
        return {"log_loss": round(sum(ll(p["y"], p[key]) for p in pts) / len(pts), 4),
                "brier": round(sum((p[key] - p["y"]) ** 2 for p in pts) / len(pts), 4)}

    per = [(sum(ll(p["y"], p["p_private"]) - ll(p["y"], p["p_ref"]) for p in ps), len(ps)) for ps in blocks.values()]
    import random
    rng = random.Random(seed)
    means = []
    for _ in range(boot):
        draw = [per[rng.randrange(len(per))] for _ in per]
        means.append(sum(d for d, _ in draw) / sum(n for _, n in draw))
    means.sort()
    lo, hi = means[int(0.025 * boot)], means[int(0.975 * boot) - 1]
    return {**out, "status": "measured", "ref": metrics("p_ref"), "with_private": metrics("p_private"),
            "delta_log_loss": round(sum(d for d, _ in per) / len(pts), 4), "ci95": [round(lo, 4), round(hi, 4)],
            "improved": hi < 0}


def _copy(c: sqlite3.Connection, table: str, where: str | None = None):
    cols = [r[1] for r in c.execute(f"PRAGMA main.table_info({table})")]
    have = {r[1] for r in c.execute(f"PRAGMA src.table_info({table})")}
    names = ", ".join(col for col in cols if col in have)
    c.execute(f"INSERT INTO main.{table} ({names}) SELECT {names} FROM src.{table}" + (f" WHERE {where}" if where else ""))


def build_arms(mesh_db: str | Path, store: PrivateStore, out_dir: str | Path, manifest: dict, conf: dict,
               offsets: dict[str, float]) -> dict:
    """Two training stores with the raw tables of the training blocks only: ``ref.db`` (ON8AR) and
    ``with_private.db`` (the same plus private receptions, shifted onto ON8AR's clock, from fixed observers
    at their configured position). Held-out blocks enter neither, so both arms are scored on the same
    unseen sessions; the node directory is copied whole, the same in both. Run learn-history / analyze on
    each as on any store."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    bh = manifest["block_hours"] * 3600
    train = sorted(manifest["train"])
    meta = {o["id"]: o for o in conf["observers"]}
    paths = {}
    for arm in ("ref", "with_private"):
        path = out / f"{arm}.db"
        if path.exists():
            raise FileExistsError(f"{path} exists: arms are built once, in a new folder")
        st = Store(path)
        try:
            c = st.conn
            c.execute("ATTACH DATABASE ? AS src", (Path(mesh_db).resolve(strict=True).as_uri() + "?mode=ro",))
            c.execute("CREATE TEMP TABLE keep_blocks(b INTEGER PRIMARY KEY)")
            c.executemany("INSERT INTO keep_blocks VALUES (?)", [(b,) for b in train])
            in_train = lambda col: f"CAST({col} / {float(bh)!r} AS INTEGER) IN (SELECT b FROM keep_blocks)"
            _copy(c, "nodes")
            _copy(c, "observers")
            _copy(c, "observations", in_train("ts"))
            _copy(c, "packets", "hash IN (SELECT hash FROM main.observations)")
            _copy(c, "adverts", in_train("first_seen"))
            c.commit()
            c.execute("DETACH DATABASE src")
            added = 0
            if arm == "with_private":
                keep = set(train)
                for r in store.receptions(train[0] * bh - 3600, (train[-1] + 1) * bh + 3600) if train else []:
                    ts = r["ts"] - offsets.get(r["observer"], 0.0)
                    if block_of(ts, manifest["block_hours"]) not in keep or (
                            conf.get("radio") and same_profile(r["radio"], conf["radio"]) is False):
                        continue
                    _, new = st.ingest(r["raw_hex"], r["observer"], ts, r["snr"], r["rssi"], f"private:{r['observer']}",
                                       ext_id=r["msg_key"], radio=r["radio"])
                    added += int(new)
                for oid in {r[0] for r in store.conn.execute("SELECT DISTINCT observer FROM receptions")}:
                    o = meta.get(oid, {})
                    st.upsert_observer({"id": oid, "name": o.get("name") or oid, "lat": _num(o.get("lat")),
                                        "lon": _num(o.get("lon")), "radio": conf.get("radio")}, f"private:{oid}")
            st.commit()
            paths[arm] = {"path": str(path), "observations": c.execute("SELECT COUNT(*) FROM observations").fetchone()[0],
                          "private_receptions": added}
        finally:
            st.close()
    return paths


def log(msg: str):
    print(msg, file=sys.stderr, flush=True)
