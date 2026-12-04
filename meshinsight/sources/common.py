"""Helpers shared by the stream collectors (MQTT, companion radio, JSONL)."""
from __future__ import annotations

import math
import time
from datetime import datetime

from ..decoder import DecodeError
from ..store import Store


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


def ingest_record(store: Store, rec: dict, source: str, default_observer: str | None = None) -> bool:
    """Normalise one loosely-structured packet record. Accepted keys (case-insensitive):
    raw|raw_hex|hex|payload, snr, rssi, timestamp|ts|time, observer|origin_id|observer_id,
    observer_name|origin, lat, lon, iata, radio."""
    if not isinstance(rec, dict):
        return False
    low = {str(k).lower(): v for k, v in rec.items()}
    raw = low.get("raw") or low.get("raw_hex") or low.get("hex") or low.get("payload")
    if not raw or not isinstance(raw, str):
        return False
    observer = (low.get("observer") or low.get("observer_id") or low.get("origin_id") or default_observer or "unknown")
    observer = str(observer).lower()
    timestamp = next((low[k] for k in ("timestamp", "ts", "time") if low.get(k) not in (None, "")), None)
    ts = parse_ts(timestamp)
    name = low.get("observer_name") or low.get("origin")
    radio = low.get("radio")
    iata = low.get("iata")
    direction = low.get("direction")
    if any(v is not None and not isinstance(v, str) for v in (name, radio, iata, direction)):
        return False
    try:
        store.ingest(raw, observer, ts, _num(low.get("snr")), _num(low.get("rssi")), source,
                     radio=radio, direction=direction.strip().lower() if direction else None)
    except DecodeError:
        return False
    if name or iata or radio or low.get("lat") is not None or low.get("lon") is not None:
        store.upsert_observer({
            "id": observer, "name": name, "iata": iata, "lat": _num(low.get("lat")),
            "lon": _num(low.get("lon")), "last_seen": ts, "radio": radio,
        }, source)
    return True
