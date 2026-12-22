"""Helpers shared by the stream collectors (MQTT, companion radio, JSONL)."""
from __future__ import annotations

import hashlib
import math
import time
from collections import Counter
from datetime import datetime, timezone

from ..database import text
from ..decoder import DecodeError
from ..store import Store

NAIVE_SLACK_S = 900.0        # a time without a zone, read as UTC, is believed this close to its arrival
MAX_AGE_S = 30 * 86400.0     # an older date comes from a reset clock, not from a delayed upload


def _num(v):
    try:
        number = float(v)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def parse_ts(v) -> float:
    if v is None or v == "":
        return time.time()
    number = _num(v)
    if number is not None:
        return number / 1000.0 if number > 1e12 else number
    s = str(v).strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.astimezone()  # naive timestamps from local loggers: assume local time
        return dt.timestamp()
    except ValueError:
        return time.time()


def received_ts(v, received: float) -> tuple[float, bool]:
    """When a networked observer heard a packet, given when its message arrived: (time, clock refused).
    Its clock may be in another zone, ahead or reset, and liveness would read that as silence or as an
    ancient reception; the arrival time then stands (CoreScope's ingestor does the same). A zone-aware
    past time is kept: observers upload what they buffered while offline."""
    if v is None or v == "":
        return received, False
    ts, naive = _num(v), False
    if ts is not None:
        ts = ts / 1000.0 if ts > 1e12 else ts
    else:
        try:
            dt = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
            naive = dt.tzinfo is None
            ts = (dt.replace(tzinfo=timezone.utc) if naive else dt).timestamp()
        except (ValueError, OverflowError):
            return received, True
    if ts > received or ts < received - MAX_AGE_S or (naive and received - ts > NAIVE_SLACK_S):
        return received, True
    return ts, False


def ingest_record(store: Store, rec: dict, source: str, default_observer: str | None = None,
                  received: float | None = None, stats=None) -> bool:
    """Normalise one loosely-structured packet record. Accepted keys (case-insensitive):
    raw|raw_hex|hex|payload, snr, rssi, timestamp|ts|time, observer|origin_id|observer_id,
    observer_name|origin, lat, lon, iata, radio. ``received``, when a networked observer's message
    arrived, checks its clock (received_ts); without it the record's time is taken as it is.
    ``stats`` (a Counter) counts what became of it, as a CoreScope page does."""
    stats = Counter() if stats is None else stats
    if not isinstance(rec, dict):
        return False
    low = {str(k).lower(): v for k, v in rec.items()}
    raw = low.get("raw") or low.get("raw_hex") or low.get("hex") or low.get("payload")
    if not raw or not isinstance(raw, str):
        return False
    observer = (low.get("observer") or low.get("observer_id") or low.get("origin_id") or default_observer or "unknown")
    observer = text(str(observer).lower()) or "unknown"
    timestamp = next((low[k] for k in ("timestamp", "ts", "time") if low.get(k) not in (None, "")), None)
    ext_id = None
    if received is None:
        ts = parse_ts(timestamp)
    else:
        ts, refused = received_ts(timestamp, received)
        stats["refused_clock"] += refused
        if refused:     # a message delivered twice (MQTT QoS 1) arrives at two times: what it says identifies it
            ext_id = hashlib.sha256(f"{observer}|{timestamp}|{raw.lower()}".encode("utf-8", "replace")).hexdigest()[:32]
    name = low.get("observer_name") or low.get("origin")
    radio = low.get("radio")
    iata = low.get("iata")
    direction = low.get("direction")
    if any(v is not None and not isinstance(v, str) for v in (name, radio, iata, direction)):
        return False
    name, radio, iata, direction = text(name), text(radio), text(iata), text(direction)
    lat, lon = _num(low.get("lat")), _num(low.get("lon"))
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        lat = lon = None
    stats["packets"] += 1
    try:
        new_packet, new_observation = store.ingest(raw, observer, ts, _num(low.get("snr")), _num(low.get("rssi")), source,
                                                   ext_id=ext_id, radio=radio, direction=direction.strip().lower() if direction else None)
    except DecodeError:
        stats["errors"] += 1
        return False
    stats["new_packets"] += new_packet
    stats["observations"] += new_observation
    if name or iata or radio or lat is not None:
        store.upsert_observer({"id": observer, "name": name, "iata": iata, "lat": lat, "lon": lon,
                               "last_seen": ts, "radio": radio}, source)
    return True
