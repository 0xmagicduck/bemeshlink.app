"""Geography and LoRa airtime helpers."""
from __future__ import annotations

import math


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def dist(a, b) -> float | None:
    if not a or not b or a[0] is None or b[0] is None:
        return None
    return haversine_km(a[0], a[1], b[0], b[1])


# LoRa demodulation SNR floor per spreading factor (Semtech datasheets)
SNR_FLOOR = {6: -5.0, 7: -7.5, 8: -10.0, 9: -12.5, 10: -15.0, 11: -17.5, 12: -20.0}


def lora_airtime_ms(nbytes: int, sf: int = 8, bw_khz: float = 62.5, cr: int = 8, preamble: int | None = None,
                    crc: bool = True, explicit_header: bool = True) -> float:
    """Semtech AN1200.13 time-on-air. ``cr`` is the 4/x denominator (5..8).
    MeshCore uses a 32-symbol preamble for SF<=8, 16 otherwise."""
    if preamble is None:
        preamble = 32 if sf <= 8 else 16
    tsym = (2 ** sf) / (bw_khz * 1000.0) * 1000.0
    de = 1 if tsym > 16.0 else 0
    ih = 0 if explicit_header else 1
    num = 8 * nbytes - 4 * sf + 28 + 16 * int(crc) - 20 * ih
    den = 4 * (sf - 2 * de)
    n_payload = 8 + max(math.ceil(num / den) * (max(5, min(8, cr))), 0)
    return (preamble + 4.25) * tsym + n_payload * tsym
