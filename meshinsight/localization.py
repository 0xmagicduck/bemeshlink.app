"""Estimate repeater positions from independently identified, geolocated receptions."""
from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict

from . import radio, signal
from .decoder import PT_ADVERT, PT_TRACE
from .geo import haversine_km
from .planner import Proj

DEFAULTS = {"enabled": True, "apply": True, "max_radius_km": 3.0}
MIN_PACKETS = 3
MIN_STATIONS = 5
STATION_SEPARATION_KM = 0.5
MAX_HELD_OUT_ERROR_DB = 8.0
MIN_GAIN_DB = 2.0


def valid_location(loc):
    return (loc is not None and all(isinstance(v, (int, float)) and math.isfinite(v) for v in loc)
            and abs(loc[0]) <= 90 and abs(loc[1]) <= 180 and loc != (0, 0))


def direct_links(packets, nodes, stations, calibration, saturation):
    """Keep 1 reading per packet and pair, independently of the hop resolver.

    An empty flood path attributes a verified advert to its signer. A nonempty
    flood path identifies the transmitter only when its final 2- or 3-byte
    prefix names a single known node. A direct route shrinks and cannot do this.
    """
    prefixes = defaultdict(list)
    for pk in nodes:
        for width in (4, 6):
            if len(pk) >= width:
                prefixes[pk[:width]].append(pk)
    unique = {prefix: keys[0] for prefix, keys in prefixes.items() if len(keys) == 1}
    repeaters = {pk for pk, n in nodes.items() if n.adv_type == 2}
    by_link = defaultdict(list)
    for p in packets:
        if p["route"] not in (0, 1) or p["type"] == PT_TRACE:
            continue
        origin = p["origin"] if p["type"] == PT_ADVERT and p.get("signed") else None
        seen = set()
        for rx, _, snr, rssi, path in p["obs"]:
            if rx not in stations or not radio.valid_snr(snr):
                continue
            tx = unique.get(path[-1]) if path else origin
            if tx not in repeaters or tx == rx or (path and tx == origin) or (tx, rx) in seen:
                continue
            val, censored = radio.true_snr(snr, rssi, calibration.get(rx), saturation)
            if not censored:
                by_link[tx, rx].append(val)
                seen.add((tx, rx))
    out = []
    for (tx, rx), values in sorted(by_link.items()):
        if len(values) < MIN_PACKETS:
            continue
        loc = nodes[tx].loc
        out.append({"tx": tx, "rx": rx, "n": len(values), "median": statistics.median(values),
                    "d": haversine_km(*loc, *stations[rx]) if valid_location(loc) else None})
    return out


def _residuals(x, y, readings, beta):
    return [value - beta * math.log10(max(0.3, math.hypot(x - ax, y - ay)))
            for ax, ay, value in readings]


def _loss(residuals):
    level = statistics.median(residuals)
    return statistics.fmean(abs(v - level) for v in residuals)


def _grid(x, y, dx, dy, count):
    return [(x + i * dx, y + j * dy) for i in range(count) for j in range(count)]


def _search(readings, beta, grid, dx, dy):
    def scan(points):
        return [(_loss(_residuals(x, y, readings, beta)), x, y) for x, y in points]

    coarse = scan(grid)
    _, x, y = min(coarse)
    fine = scan(_grid(x - dx, y - dy, dx / 4, dy / 4, 9))
    return min(fine), coarse + fine


def _surrounded(x, y, readings):
    angles = sorted(math.atan2(ay - y, ax - x) for ax, ay, _ in readings
                    if math.hypot(ax - x, ay - y) > 0.05)
    if len(angles) < MIN_STATIONS - 1:
        return False
    return max(b - a for a, b in zip(angles, angles[1:] + [angles[0] + 2 * math.pi])) < math.pi


def estimate(project, readings, beta, reported, max_radius_km):
    """Fit one shared transmit level at every grid point and test each station out of sample."""
    xs, ys, _ = zip(*readings)
    dx, dy = (max(xs) - min(xs)) / 24, (max(ys) - min(ys)) / 24
    grid = _grid(min(xs), min(ys), dx, dy, 25)
    (loss, x, y), surface = _search(readings, beta, grid, dx, dy)
    if not _surrounded(x, y, readings):
        return {"status": "poor-geometry"}
    # Include other solutions that fit almost as well, even in a different part of the grid.
    radius = max(0.25, max(math.hypot(px - x, py - y) for score, px, py in surface if score <= loss + 1.0))
    held_out, reference = [], []
    ref = project.xy(*reported) if valid_location(reported) else None
    ref_residuals = _residuals(*ref, readings, beta) if ref is not None else []
    for i in range(len(readings)):
        train = readings[:i] + readings[i + 1:]
        (_, px, py), _ = _search(train, beta, grid, dx, dy)
        radius = max(radius, math.hypot(px - x, py - y))
        residuals = _residuals(px, py, readings, beta)
        held_out.append(abs(residuals[i] - statistics.median(residuals[:i] + residuals[i + 1:])))
        if ref is not None:
            reference.append(abs(ref_residuals[i] - statistics.median(ref_residuals[:i] + ref_residuals[i + 1:])))
    mae = statistics.fmean(held_out)
    out = {"radius_km": round(radius, 2), "held_out_mae_db": round(mae, 2)}
    if radius > max_radius_km or mae > MAX_HELD_OUT_ERROR_DB:
        return {**out, "status": "uncertain"}
    lat, lon = project.ll(x, y)
    out.update(lat=round(lat, 4), lon=round(lon, 4))
    if ref is not None:
        shift = haversine_km(*reported, lat, lon)
        gain = statistics.fmean(reference) - mae
        out.update(shift_km=round(shift, 2), held_out_gain_db=round(gain, 2))
        if shift <= radius or gain < MIN_GAIN_DB:
            return {**out, "status": "retain-reported"}
    return {**out, "status": "accepted"}


def locate(links, nodes, stations, max_radius_km, bw_khz):
    """Cross-fit the distance law and receiver offsets without the target's links or location."""
    by_tx = defaultdict(list)
    for link in links:
        by_tx[link["tx"]].append(link)
    calibration = [link for link in links if link["d"] is not None and 0.3 <= link["d"] <= 150.0
                   and link["median"] <= radio.snr_ceiling(link["d"], bw_khz) + radio.PLAUSIBLE_MARGIN_DB]
    fitted, out = {}, {}
    for tx, group in by_tx.items():
        if tx in stations or len(group) < MIN_STATIONS:
            continue
        # Stable folds share one calibration fit. The position being checked is always held out.
        fold = int(tx[-2:], 16) % 4
        if fold not in fitted:
            train = [link for link in calibration if int(link["tx"][-2:], 16) % 4 != fold]
            counts = Counter(link["tx"] for link in train)
            train = [link for link in train if counts[link["tx"]] >= 2]
            model = signal.fit(train) if sum(n >= 2 for n in counts.values()) >= 8 else {}
            fitted[fold] = model if model.get("ok") and -55 <= model["beta"] <= -10 else None
        model = fitted[fold]
        if model is None:
            out[tx] = {"status": "no-calibration"}
            continue
        anchors = []
        for link in sorted(group, key=lambda l: -l["n"]):
            rx = link["rx"]
            pos = stations[rx]
            if model["rx_n"].get(rx, 0) >= 3 and all(haversine_km(*pos, *p) >= STATION_SEPARATION_KM for p, _ in anchors):
                anchors.append((pos, link["median"] - model["rx"][rx]))
        if len(anchors) < MIN_STATIONS:
            out[tx] = {"status": "insufficient-stations", "stations": len(anchors)}
            continue
        project = Proj(statistics.median(p[0] for p, _ in anchors), statistics.median(p[1] for p, _ in anchors))
        readings = [(*project.xy(*pos), val) for pos, val in anchors]
        out[tx] = {"stations": len(anchors), **estimate(project, readings, model["beta"], nodes[tx].loc, max_radius_km)}
    return out
