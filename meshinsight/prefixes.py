"""Free path-hash prefixes for a new repeater.

MeshCore names each hop of a path by the first 1, 2 or 3 bytes of the node's public key. A
direct-routed packet is forwarded by every node in earshot whose key starts with the next hop's
bytes (Mesh::onRecvPacket, self_id.isHashMatch), so two nearby repeaters sharing their first byte
both forward it, and nobody reading a flood's path can tell which of the two relayed. A new
repeater avoids that by choosing the first bytes of its key: a vanity key generator (the one on
config.meshcore.io, for instance) finds a key with a chosen prefix, which the repeater takes with
`set prv.key` and a reboot. Prefixes starting with 00 or FF are reserved by MeshCore.

Occupants: relay-capable nodes (repeaters, rooms, unknown role) located within the region radius
plus OCCUPANT_KM of its centre, and relay-capable nodes without a position seen in the region.
Activity a_v = max(P(alive), exp(-days since the last evidence / ACTIVITY_DAYS)): a repeater off
for three days may come back, one silent for two months is unlikely to.

Risk of prefix p at a site s:

    R(p, s) = 1 - prod_{v in occ(p)} (1 - a_v kappa(d(s, v)))
    kappa(d) = max(K(d), K(d / 2)^2)      direct neighbours, or both in reach of a relay between
    K(d)     = link_p(d) / link_p(0)      the resolver's distance prior, 1 at 0 km

An occupant without a position gets kappa = k_noloc, the mean kappa from the region centre to the
located regional relays. Tiers: free (no located occupant within FREE_KM and none unlocated), low
(R < 0.05), medium (R < 0.3), high.
"""
from __future__ import annotations

import math

from .geo import haversine_km
from .resolve import link_p

OCCUPANT_KM = 80.0
FREE_KM = 60.0
SITE_MARGIN_KM = 20.0          # sites up to region radius + this
NAMED_KM = 25.0                # occupants this far beyond the region radius carry their name
ACTIVITY_DAYS = 14.0
LOW, MEDIUM = 0.05, 0.3
RESERVED = ("00", "ff")
RELAY_TYPES = (2, 3, None)     # repeater, room server, unknown role
TIERS = ("free", "low", "medium", "high")
_K0 = link_p(0.0)


def kernel(d_km: float) -> float:
    return link_p(d_km) / _K0


def kappa(d_km: float) -> float:
    return max(kernel(d_km), kernel(d_km / 2.0) ** 2)


def activity(p_alive, last_ts, now: float) -> float:
    recent = math.exp(-max(0.0, now - last_ts) / 86400.0 / ACTIVITY_DAYS) if last_ts else 0.0
    return max(float(p_alive or 0.0), recent)


def tier(risk: float, nearest_km, unlocated: int) -> str:
    if not unlocated and (nearest_km is None or nearest_km > FREE_KM):
        return "free"
    return "low" if risk < LOW else "medium" if risk < MEDIUM else "high"


def section(occupants: list[dict], center, radius_km: float, region_relays: list[dict]) -> dict:
    """The report's prefixes section. ``occupants``: [{pk, lat, lon, a, name}] (lat/lon None when
    unknown); ``region_relays``: located regional relays [{lat, lon}] for k_noloc. Each occupant is
    [pk8, lat, lon, activity] plus its name when it stands within NAMED_KM of the region."""
    ks = [kappa(haversine_km(center[0], center[1], r["lat"], r["lon"])) for r in region_relays]
    k_noloc = sum(ks) / len(ks) if ks else kappa(radius_km)
    def row(o):
        r = [o["pk"][:8], None if o["lat"] is None else round(o["lat"], 4), None if o["lon"] is None else round(o["lon"], 4), round(o["a"], 2)]
        near = o["lat"] is None or haversine_km(center[0], center[1], o["lat"], o["lon"]) <= radius_km + NAMED_KM
        return r + [o["name"]] if near and o.get("name") else r
    occ = sorted((row(o) for o in occupants if o["a"] >= 0.01), key=lambda r: r[0])
    return {"ok": True, "kernel": "legacy", "center": [center[0], center[1]], "max_site_km": radius_km + SITE_MARGIN_KM,
            "free_km": FREE_KM, "low": LOW, "medium": MEDIUM, "k_noloc": round(k_noloc, 4), "reserved": list(RESERVED),
            "occupants": occ}


def risks(sec: dict, lat: float, lon: float, size: int = 1) -> dict:
    """{prefix: {risk, nearest_km, unlocated, holders}} for every prefix of ``size`` bytes that
    some occupant holds; prefixes nobody holds are free with risk 0."""
    out = {}
    n = 2 * size
    for pk8, olat, olon, a, *name in sec["occupants"]:
        p = pk8[:n]
        r = out.setdefault(p, {"keep": 1.0, "nearest_km": None, "unlocated": 0, "holders": []})
        if olat is None:
            k = sec["k_noloc"]
            r["unlocated"] += 1
            d = None
        else:
            d = haversine_km(lat, lon, olat, olon)
            k = kappa(d)
            if r["nearest_km"] is None or d < r["nearest_km"]:
                r["nearest_km"] = d
        r["keep"] *= 1.0 - a * k
        r["holders"].append((pk8, d, a, name[0] if name else None))
    for r in out.values():
        r["risk"] = 1.0 - r.pop("keep")
        r["holders"].sort(key=lambda h: (h[1] is None, h[1] if h[1] is not None else 0.0))
    return out


def _entry(prefix: str, r: dict | None) -> dict:
    if r is None:
        return {"prefix": prefix, "risk": 0.0, "tier": "free", "nearest_km": None, "holders": 0}
    return {"prefix": prefix, "risk": round(r["risk"], 4), "tier": tier(r["risk"], r["nearest_km"], r["unlocated"]),
            "nearest_km": None if r["nearest_km"] is None else round(r["nearest_km"], 1), "holders": len(r["holders"])}


def site_cell(lat: float, lon: float) -> int:
    """A number for the 2 km cell around a site: it rotates ties between equally free prefixes,
    so that two people setting up repeaters in different places are not handed the same one."""
    return (math.floor(lat * 50) * 7 + math.floor(lon * 50) * 13) % 256


def _order(cell: int):
    """Lowest risk first; among equals, the farthest nearest holder, then a rotation by site."""
    return lambda e: (e["risk"], -(e["nearest_km"] if e["nearest_km"] is not None else 1e9), (int(e["prefix"], 16) * 97 + cell) % 256)


def suggest(sec: dict, lat: float, lon: float, limit: int = 8) -> dict:
    """Best 1-byte prefixes at a site, a free 2-byte prefix under each of the best first bytes,
    and the count of first bytes per tier."""
    one = risks(sec, lat, lon, 1)
    two = risks(sec, lat, lon, 2)
    firsts = [f"{i:02x}" for i in range(256) if f"{i:02x}" not in sec["reserved"]]
    cell = site_cell(lat, lon)
    ranked = sorted((_entry(p, one.get(p)) for p in firsts), key=_order(cell))
    counts = {t: sum(1 for e in ranked if e["tier"] == t) for t in TIERS}
    pairs = []
    for e in ranked[:limit]:
        f = int(e["prefix"], 16)
        # a second byte no known node uses with this first byte, spread so that two people at the
        # same site are not all handed the same key
        for k in range(256):
            s = (f * 73 + cell * 29 + 41 + k * 157) % 256
            p = f"{e['prefix']}{s:02x}"
            if p not in two:
                pairs.append({"prefix": p, "first": e["prefix"], "first_risk": e["risk"], "first_tier": e["tier"]})
                break
    return {"lat": lat, "lon": lon, "distance_from_center_km": round(haversine_km(sec["center"][0], sec["center"][1], lat, lon), 1),
            "one_byte": ranked[:limit], "two_byte": pairs, "counts": counts}


def check(sec: dict, lat: float, lon: float, prefix: str) -> dict:
    """Risk of one prefix (2, 4 or 6 hex digits) at a site, with its nearest holders."""
    size = len(prefix) // 2
    r = risks(sec, lat, lon, size).get(prefix)
    e = _entry(prefix, r)
    e["reserved"] = prefix[:2] in sec["reserved"]
    e["nearest"] = [{"pk": h[0], "name": h[3], "km": None if h[1] is None else round(h[1], 1), "activity": h[2]}
                    for h in (r["holders"][:5] if r else [])]
    return e


def from_report(report: dict) -> dict:
    sec = report.get("prefixes") or {}
    if not sec.get("ok"):
        raise LookupError("this snapshot has no prefix data")
    return sec


def site_ok(sec: dict, lat: float, lon: float) -> None:
    d = haversine_km(sec["center"][0], sec["center"][1], lat, lon)
    if d > sec["max_site_km"]:
        raise ValueError(f"the site is {d:.0f} km from the region centre; prefixes are checked within {sec['max_site_km']:.0f} km")
