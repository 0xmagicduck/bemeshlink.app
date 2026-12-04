"""Helpers shared by the stream collectors (MQTT, companion radio, JSONL)."""
from __future__ import annotations

import time
from datetime import datetime

from ..decoder import DecodeError
from ..store import Store


def _num(v):
    try:
        return float(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def parse_ts(v) -> float:
    if v is None or v == "":
        return time.time()
    if isinstance(v, (int, float)):
        return v / 1000.0 if v > 1e12 else float(v)
    s = str(v).strip()
    try:
        f = float(s)
        return f / 1000.0 if f > 1e12 else f
    except ValueError:
        pass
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
    low = {str(k).lower(): v for k, v in rec.items()}
    raw = low.get("raw") or low.get("raw_hex") or low.get("hex") or low.get("payload")
    if not raw or not isinstance(raw, str):
        return False
    observer = (low.get("observer") or low.get("observer_id") or low.get("origin_id") or default_observer or "unknown")
    observer = str(observer).lower()
    if low.get("observer_name") or low.get("origin") or low.get("lat") is not None:
        store.upsert_observer({
            "id": observer, "name": low.get("observer_name") or low.get("origin"),
            "iata": low.get("iata"), "lat": _num(low.get("lat")), "lon": _num(low.get("lon")),
            "last_seen": time.time(), "radio": low.get("radio"),
        }, source)
    try:
        store.ingest(raw, observer, parse_ts(low.get("timestamp") or low.get("ts") or low.get("time")),
                     _num(low.get("snr")), _num(low.get("rssi")), source, radio=low.get("radio"))
    except DecodeError:
        return False
    return True
