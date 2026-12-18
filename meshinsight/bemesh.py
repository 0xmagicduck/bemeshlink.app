"""#BEmesh check: how far a repeater follows the Belgian community settings (#BEmesh, NodeNet.be,
Radio-Actief, 2026), read from its own packets.

Every check is ``ok``, ``warn`` or ``unknown`` with the measured value, as ``key: [state, value]``;
the dashboard words it.
Only what the packets show is checked: the path hash size and region scope of its own flood
adverts, their cadence, the zero-hop adverts its direct neighbours hear, how deep it relays
unscoped floods, its advertised position, its key prefix and its clock. Transmit power, duty
cycle and loop detection leave no trace in the packets and are not checked.
"""
from __future__ import annotations

import hashlib
import hmac
import statistics

from .belgium import REGIONS

ADVERT_MIN_H = 22.5      # set flood.advert.interval >= 23 (hours); receive times jitter by minutes
ZERO_HOP_MAX = 7         # zero-hop adverts in a week that mean advert.interval is still on
FLOOD_MAX = 4            # set flood.max.unscoped 4: no unscoped flood relayed past 4 hops
DEEP_MIN = 3             # deep relays before warning, so one misattributed hop does not
CONFIDENT = 0.9          # resolver posterior for a hop to count as this repeater's
OTHER = "other"          # scoped to a region outside Belgium
# MeshCore derives a hashtag region's transport key like a hashtag channel's: sha256("#name")[:16]
SCOPE_KEYS = {code: hashlib.sha256(f"#{code}".encode()).digest()[:16] for code in REGIONS}


def scope_of(payload_type: int, payload: bytes, code: int) -> str:
    """The Belgian region (be, be-bru, …) whose key gives this transport code, else OTHER."""
    data = bytes([payload_type]) + payload
    for name, key in SCOPE_KEYS.items():
        c = int.from_bytes(hmac.new(key, data, hashlib.sha256).digest()[:2], "little")
        if min(max(c, 1), 0xFFFE) == code:      # 0 and 0xFFFF are reserved
            return name
    return OTHER


def assess(flood, zero_hop: int, direct: bool, relays: int, deep: int, located: bool,
           collision: str | None, clock: str | None) -> dict:
    """flood: [(ts, hash_size, scope)] of its own flood adverts over the week, oldest first
    (scope: a code of REGIONS, OTHER, or None when unscoped); zero_hop: its zero-hop adverts that
    week; direct: an observer hears it without a relay; relays / deep: unscoped floods it relayed
    (window) and how many of them past FLOOD_MAX hops; collision: the 2-byte prefix a nearby
    repeater shares; clock: its clock.py category."""
    last = flood[-1] if flood else None
    gaps = [(b[0] - a[0]) / 3600 for a, b in zip(flood, flood[1:])]
    gap = statistics.median(gaps) if len(gaps) >= 2 else None
    checks = [
        ("path_hash", "unknown" if not last else "ok" if last[1] == 2 else "warn", last and last[1]),
        ("advert_interval", "unknown" if gap is None else "ok" if gap >= ADVERT_MIN_H else "warn",
         None if gap is None else round(gap, 1)),
        ("zero_hop", "warn" if zero_hop >= ZERO_HOP_MAX else "ok" if direct else "unknown", zero_hop),
        ("scope", "unknown" if not last else "ok" if last[2] in REGIONS else "warn", last and last[2]),
        ("flood_max", "warn" if deep >= DEEP_MIN else "ok" if relays else "unknown", [deep, relays]),
        ("location", "ok" if located else "warn", None),
        ("prefix", "warn" if collision else "ok", collision),
        ("clock", "unknown" if clock is None else "ok" if clock == "ok" else "warn", clock),
    ]
    # Shown but kept out of the verdict: clock is not a #BEmesh rule, flood_max is inferred from resolved paths.
    states = {s for k, s, _v in checks if k not in ("clock", "flood_max")}
    return {"state": "warn" if "warn" in states else "ok" if "ok" in states else "unknown",
            "checks": {k: [s, v] for k, s, v in checks}}
