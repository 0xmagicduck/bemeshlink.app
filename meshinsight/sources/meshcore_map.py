"""The public MeshCore map (map.meshcore.io) as a list of repeaters nobody may hear.

People upload their node's signed advert to the map: a ``meshcore://<raw advert>`` link. Read once a day by
its own job (``map-sync``), never by the live collector: the file weighs 20 MB. Only the repeaters and rooms
inside Belgium are kept, and only when the link's own signature, key and position back the entry, so
neither the map nor the uploader has to be trusted. The result is one ``model_state`` value of the collector
store: it never enters ``nodes`` or ``adverts``, so it moves no score, no resolver candidate and no liveness.
The analysis publishes what our observers never identified (``report["unheard"]``).
"""
from __future__ import annotations

import hashlib
import json

from .. import belgium, decoder, privacy
from ..database import text
from ..ed25519 import verify
from .common import _num
from .corescope import CoreScopeSource

STATE = "meshcore_map"
URL = "https://map.meshcore.io/api/v1/nodes"
LINK = "meshcore://"
MAX_POSITION_GAP = 0.001     # degrees between the entry's position and the signed one


def _entry(item: dict, link: str) -> dict | None:
    """The entry as its own signed advert states it, or None when they disagree or the signature is wrong."""
    try:
        pkt = decoder.decode(link[len(LINK):])
    except decoder.DecodeError:
        return None
    f = pkt.fields
    if pkt.payload_type != decoder.PT_ADVERT or f.get("adv_type") not in (2, 3) or f.get("lat") is None or privacy.code_in(f.get("name")):
        return None
    if f["pubkey"] != item["public_key"].lower() or any(
            abs(f[key] - (_num(item.get("adv_" + key)) or 0.0)) > MAX_POSITION_GAP for key in ("lat", "lon")):
        return None
    if belgium.province(f["lat"], f["lon"]) is None or not verify(
            bytes.fromhex(f["pubkey"]), decoder.advert_signed_message(f), bytes.fromhex(f["signature"])):
        return None
    params = item.get("params") if isinstance(item.get("params"), dict) else {}
    return {"name": text(f.get("name"), 64), "type": f["adv_type"], "lat": f["lat"], "lon": f["lon"],
            "claimed": f["timestamp"], "sf": _num(params.get("sf")), "freq": _num(params.get("freq"))}


def select(items: list, previous: dict | None = None) -> dict:
    """{public key: entry} of the Belgian repeaters and rooms of the map. ``previous`` (an earlier result)
    spares checking again the links that have not changed."""
    south_west, north_east = (49.4, 2.4), (51.6, 6.5)      # Belgium's box, before any decoding
    out = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("public_key"), str) or not isinstance(item.get("link"), str):
            continue
        lat, lon, link = _num(item.get("adv_lat")), _num(item.get("adv_lon")), item["link"]
        if item.get("type") not in (2, 3) or lat is None or lon is None or not link.startswith(LINK) or not (
                south_west[0] <= lat <= north_east[0] and south_west[1] <= lon <= north_east[1]):
            continue
        pk = item["public_key"].lower()
        digest = hashlib.sha256(json.dumps([link, lat, lon, item.get("params")], sort_keys=True).encode()).hexdigest()[:16]
        known = (previous or {}).get(pk)
        entry = known if known and known.get("digest") == digest else _entry(item, link)
        if entry:
            out[pk] = {**entry, "digest": digest}
    return out


def sync(store, source: dict, now: float) -> dict:
    """Read the map and save what it says today: an entry that left the map leaves the store."""
    url = source.get("url") or URL
    items = CoreScopeSource(url, name=STATE, timeout=float(source.get("timeout_s") or 60))._get("")
    if not isinstance(items, list) or not items:
        raise RuntimeError(f"{url}: expected a list of nodes")
    previous = store.get_state(STATE) or {}
    hidden = store.hidden()
    nodes = {pk: e for pk, e in select(items, previous.get("nodes")).items() if pk not in hidden}
    store.put_state(STATE, {"fetched": now, "url": url, "nodes": nodes})
    store.commit()
    return {"map_nodes": len(items), "belgian_repeaters": len(nodes)}
