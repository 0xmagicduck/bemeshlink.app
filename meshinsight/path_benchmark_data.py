"""Inputs for a causal, offline replay of verified MeshCore paths."""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from pathlib import Path

from .decoder import PT_TRACE, parse_radio
from .resolve import NodeInfo
from .store import text_to_path


@dataclass(frozen=True)
class Label:
    packet_hash: str
    observer: str
    received_at: float
    prefixes: tuple[str, ...]
    relays: tuple[str, ...]
    verified_at: float


def utc_day(value):
    return datetime.combine(date.fromisoformat(value), time.min, timezone.utc).timestamp()


def timestamp(value):
    if type(value) in (float, int):
        if math.isfinite(value) and 0 <= value < 253402300800:
            return float(value)
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            return timestamp(parsed.timestamp())
    raise ValueError("use Unix seconds or an ISO timestamp with an explicit UTC offset")


def _hex(value, pattern):
    if not isinstance(value, str) or not re.fullmatch(pattern, value, re.ASCII | re.IGNORECASE):
        raise ValueError("invalid hexadecimal key, hash or prefix")
    return value.lower()


def _observer(value):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError("observer must be a non-empty ID")
    return value.lower()


def label_from_row(row):
    if row.get("complete", True) is not True:
        raise ValueError("the relay path must be completely verified")
    evidence = row["evidence"]
    if (evidence["method"] not in ("relay_tx_capture", "controlled_relay_capture")
            or not isinstance(evidence["reference"], str) or not evidence["reference"].strip()):
        raise ValueError("independent relay capture and a non-empty evidence reference are required")
    if not isinstance(row["prefixes"], list) or not isinstance(row["relays"], list):
        raise ValueError("prefixes and relays must be arrays")
    prefixes = tuple(_hex(p, "(?:[0-9a-f]{2}){1,3}") for p in row["prefixes"])
    relays = tuple(_hex(pk, "[0-9a-f]{64}") for pk in row["relays"])
    if not prefixes or len(prefixes) != len(relays) or not all(pk.startswith(p) for p, pk in zip(prefixes, relays)):
        raise ValueError("each relay key must match its corresponding non-empty path prefix")
    received, verified = timestamp(row["received_at"]), timestamp(row["verified_at"])
    if verified < received:
        raise ValueError("verified_at precedes reception")
    return Label(_hex(row["packet_hash"], "[0-9a-f]{16}"), _observer(row["observer"]),
                 received, prefixes, relays, verified)


def _jsonl(path, parse):
    with path.open(encoding="utf-8") as capture:
        for line_no, line in enumerate(capture, 1):
            if line.strip():
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise ValueError("expected a JSON object")
                    yield parse(row)
                except (KeyError, TypeError, ValueError, OverflowError) as error:
                    raise ValueError(f"{path}:{line_no}: {error}") from error


def read_labels(path, rejected=None):
    labels = defaultdict(list)
    seen = set()

    def parse(row):
        if rejected is not None and row.get("complete") is False:
            rejected["partial_label"] += 1
            return None
        return label_from_row(row)

    for label in _jsonl(path, parse):
        if label is None:
            continue
        key = label.packet_hash, label.observer, label.received_at, label.prefixes
        if key in seen:
            raise ValueError(f"duplicate label for {label.packet_hash} at {label.received_at:g} ({label.observer})")
        seen.add(key)
        labels[label.packet_hash].append(label)
    return labels


@dataclass(frozen=True)
class ListeningInterval:
    start: float
    end: float
    state: str
    preset: tuple | None
    complete: bool
    available_at: float | None = None


def _interval(row):
    start, end = timestamp(row["start"]), timestamp(row["end"])
    state = row["state"]
    preset = parse_radio(row.get("radio"))
    complete = row.get("complete", False)
    available_at = timestamp(row["available_at"]) if "available_at" in row else None
    if (start >= end or state not in ("online", "offline") or type(complete) is not bool
            or (state == "online" and complete and (not preset or not all(map(math.isfinite, preset))))):
        raise ValueError("invalid listening interval or missing radio preset for an exhaustive capture")
    return _observer(row["observer"]), ListeningInterval(start, end, state, preset, complete, available_at)


def read_listening(path):
    intervals = defaultdict(list)
    if path:
        for oid, interval in _jsonl(path, _interval):
            intervals[oid].append(interval)
    for oid, entries in intervals.items():
        entries.sort(key=lambda i: i.start)
        if any(a.end > b.start for a, b in zip(entries, entries[1:])):
            raise ValueError(f"overlapping listening intervals for {oid}")
    return intervals


def listening_at(intervals, start, end, preset, *, as_of=None):
    status = {}
    for oid, windows in intervals.items():
        for window in windows:
            if window.start > start:
                break
            if window.end >= end and (as_of is None or window.available_at is None or window.available_at <= as_of):
                if window.state == "offline":
                    status[oid] = "offline"
                elif window.complete and preset is not None and window.preset == preset:
                    status[oid] = "online"
                break
    return status


@contextmanager
def open_snapshot(path):
    """Use a standalone, checkpointed SQLite snapshot without creating sidecars."""
    wal = Path(f"{path}-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError(f"{path} has a live WAL. Make a standalone SQLite backup first.")
    if not path.is_file():
        raise ValueError(f"SQLite snapshot not found: {path}")
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _has_direction(conn):
    return any(r["name"] == "direction" for r in conn.execute("PRAGMA table_info(observations)"))


def inventory(conn):
    obs = conn.execute("""SELECT count(*) AS receptions, count(DISTINCT observer) AS receiving_observers,
                                 min(ts) AS first_rx, max(ts) AS last_rx, count(snr) AS with_snr,
                                 count(rssi) AS with_rssi, count(radio) AS with_radio
                          FROM observations""").fetchone()
    observers = conn.execute("""SELECT count(*) AS observer_profiles, count(noise_floor) AS profiles_with_noise,
                                        count(CASE WHEN lat IS NOT NULL AND lon IS NOT NULL THEN 1 END) AS located_profiles
                                 FROM observers""").fetchone()
    return {
        **dict(obs), **dict(observers),
        "packets": conn.execute("SELECT count(*) FROM packets").fetchone()[0],
        "sources": dict(conn.execute("SELECT source, count(*) FROM observations GROUP BY source")),
        "catalog_nodes": conn.execute("SELECT count(*) FROM nodes").fetchone()[0],
        "with_direction": (conn.execute("SELECT count(direction) FROM observations").fetchone()[0]
                           if _has_direction(conn) else None),
    }


def fingerprint(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_directory(conn):
    nodes = {r["pubkey"]: NodeInfo(r["pubkey"], r["name"], r["adv_type"], r["lat"], r["lon"])
             for r in conn.execute("SELECT pubkey, name, adv_type, lat, lon FROM nodes ORDER BY pubkey")}
    observers = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM observers ORDER BY id")}
    return nodes, observers


def _read_groups(conn, where, params):
    direction = "o.direction" if _has_direction(conn) else "NULL"
    rows = conn.execute(f"""
        SELECT p.hash, p.route_type, p.payload_type,
               CASE WHEN a.sig_ok = 0 THEN NULL ELSE p.origin END AS origin, p.fields_json,
               o.observer, o.ts, o.snr, o.rssi, o.path, o.radio, {direction} AS direction
        FROM packets p JOIN observations o ON o.hash = p.hash LEFT JOIN adverts a ON a.hash = p.hash
        WHERE {where} ORDER BY p.hash, o.ts, o.id
    """, params)
    packets = {}
    for row in rows:
        h = row["hash"]
        if h not in packets:
            packets[h] = {"hash": h, "route": row["route_type"], "type": row["payload_type"],
                          "origin": row["origin"], "fields": json.loads(row["fields_json"] or "{}"), "rows": []}
        packets[h]["rows"].append(dict(row))
    return packets


def read_history(conn, start, end):
    packets = _read_groups(conn, "p.first_seen >= ? AND p.first_seen < ?", (start, end))
    return {h: p for h, p in packets.items() if p["rows"][-1]["ts"] < end}


def read_label_groups(conn, labels):
    # Keep one group per content hash and fetch every archived copy, across day boundaries.
    packets = {}
    hashes = sorted(labels)
    for i in range(0, len(hashes), 500):
        chunk = hashes[i:i + 500]
        placeholders = ",".join("?" for _ in chunk)
        packets.update(_read_groups(conn, f"p.hash IN ({placeholders})", chunk))
    return packets


def history_overlap(conn, labels):
    return {h for h in labels if conn.execute("SELECT 1 FROM packets WHERE hash = ?", (h,)).fetchone()}


def label_lot(label, packet, calibration_from, test_from):
    if packet is None:
        return "missing_packet"
    rows = [r for r in packet["rows"] if r["direction"] != "tx"]
    path = label.prefixes
    if packet["type"] == PT_TRACE:
        if tuple(packet["fields"].get("trace_hops") or ()) != path:
            return "trace_path_mismatch"
        path = ()
    if not any(r["observer"] == label.observer and r["ts"] == label.received_at
               and tuple(text_to_path(r["path"])) == path for r in rows):
        return "missing_copy"
    first, last = rows[0]["ts"], rows[-1]["ts"]
    if first < calibration_from:
        return "crosses_cutoff" if last >= calibration_from else "before_calibration"
    if first < test_from <= last:
        return "crosses_cutoff"
    if first < test_from:
        return "calibration" if label.verified_at < test_from else "late_calibration_label"
    return "test"
