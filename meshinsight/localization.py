"""Estimate repeater positions from independently identified, geolocated receptions."""
from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict

from . import radio, signal, wardrive
from .decoder import PT_ADVERT, PT_TRACE
from .geo import haversine_km
from .planner import Proj

DEFAULTS = {"enabled": True, "apply": True, "max_radius_km": 3.0, "wardrive": True, "links": True, "links_days": 7.0,
            "links_apply": False}
PRIVATE = ("lat", "lon", "reported", "places")      # of an estimate: where the repeater would be, never published
MIN_PACKETS = 3
MIN_STATIONS = 5
STATION_SEPARATION_KM = 0.5
MAX_HELD_OUT_ERROR_DB = 8.0
MIN_GAIN_DB = 2.0
STREET_CELL_KM = 0.5
STREET_BLOCK_KM = 1.5
STREET_BETA = -30.0
MAX_STREET_CELLS = 32
MAX_STREET_RECEIVERS = 4


def valid_location(loc):
    return (loc is not None and all(isinstance(v, (int, float)) and math.isfinite(v) for v in loc)
            and abs(loc[0]) <= 90 and abs(loc[1]) <= 180 and loc != (0, 0))


def _unique_prefixes(nodes, widths):
    prefixes = defaultdict(list)
    for pk in nodes:
        for width in widths:
            if len(pk) >= width:
                prefixes[pk[:width]].append(pk)
    return {prefix: keys[0] for prefix, keys in prefixes.items() if len(keys) == 1}


def direct_links(packets, nodes, stations, calibration, saturation):
    """Keep 1 reading per packet and pair, independently of the hop resolver.

    An empty flood path attributes a verified advert to its signer. A nonempty
    flood path identifies the transmitter only when its final 2- or 3-byte
    prefix names a single known node. A direct route shrinks and cannot do this.
    """
    unique = _unique_prefixes(nodes, (4, 6))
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


def _search(loss_at, grid, dx, dy):
    def scan(points):
        return [(loss_at(x, y), x, y) for x, y in points]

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
    (loss, x, y), surface = _search(lambda x, y: _loss(_residuals(x, y, readings, beta)), grid, dx, dy)
    if not _surrounded(x, y, readings):
        return {"status": "poor-geometry"}
    # Include other solutions that fit almost as well, even in a different part of the grid.
    radius = max(0.25, max(math.hypot(px - x, py - y) for score, px, py in surface if score <= loss + 1.0))
    held_out, reference = [], []
    ref = project.xy(*reported) if valid_location(reported) else None
    ref_residuals = _residuals(*ref, readings, beta) if ref is not None else []
    for i in range(len(readings)):
        train = readings[:i] + readings[i + 1:]
        (_, px, py), _ = _search(lambda x, y: _loss(_residuals(x, y, train, beta)), grid, dx, dy)
        radius = max(radius, math.hypot(px - x, py - y))
        residuals = _residuals(px, py, readings, beta)
        held_out.append(abs(residuals[i] - statistics.median(residuals[:i] + residuals[i + 1:])))
        if ref is not None:
            reference.append(abs(ref_residuals[i] - statistics.median(ref_residuals[:i] + ref_residuals[i + 1:])))
    return _result(project, x, y, radius, max_radius_km, [statistics.fmean(held_out)], reference, reported)


def _result(project, x, y, radius, max_radius_km, held_out, reference, reported):
    mae = statistics.fmean(held_out)
    out = {"radius_km": round(radius, 2), "held_out_mae_db": round(mae, 2)}
    if radius > max_radius_km or max(held_out) > MAX_HELD_OUT_ERROR_DB:
        return {**out, "status": "uncertain"}
    lat, lon = project.ll(x, y)
    out.update(lat=round(lat, 4), lon=round(lon, 4))
    if reference:
        shift = haversine_km(*reported, lat, lon)
        gain = statistics.fmean(reference) - mae
        out.update(shift_km=round(shift, 2), held_out_gain_db=round(gain, 2))
        if shift <= radius or gain < MIN_GAIN_DB:
            return {**out, "status": "retain-reported"}
    return {**out, "status": "accepted"}


def street_block(project, lat: float, lon: float) -> tuple[int, int]:
    x, y = project.xy(lat, lon)
    return math.floor(x / STREET_BLOCK_KM), math.floor(y / STREET_BLOCK_KM)


def trained_on(project, blocks: set, sample: dict) -> bool:
    """Whether the sample lies in one of the blocks that placed a repeater. A function of this module, so
    that wardrive.check can take it to another machine (remote.py)."""
    return street_block(project, sample["lat"], sample["lon"]) in blocks


def street_observations(samples, nodes, project) -> dict:
    """Pool positively identified DISC and RX receptions by receiver and half-kilometre cell."""
    unique = _unique_prefixes(nodes, (4, 6, 8))
    cells = defaultdict(list)
    for sample in samples:
        kind = sample["type"].lower()
        if kind not in ("disc", "rx") or not sample["ok"]:
            continue
        lat, lon = sample["lat"], sample["lon"]
        # Reserve one spatial fold for coverage even if every training block is used.
        if wardrive.fold_of(project, lat, lon) == 0:
            continue
        x, y = project.xy(lat, lon)
        cell = math.floor(x / STREET_CELL_KM), math.floor(y / STREET_CELL_KM)
        device = (sample.get("contact") or sample["contributor"], sample.get("external_antenna"))
        for hearing in sample["hears"]:
            if hearing["kind"] != kind:
                continue
            pk = hearing.get("pubkey") if kind == "disc" else unique.get(hearing.get("hop"))
            snr = hearing.get("snr")
            node = nodes.get(pk)
            if len(pk or "") != 64 or node is None or node.adv_type != 2 or not radio.valid_snr(snr):
                continue
            noise = sample.get("noisefloor")
            cal = {"noise_dbm": noise, "semantics": "signal"} if noise is not None else None
            value, censored = radio.true_snr(snr, hearing.get("rssi"), cal)
            if not censored:
                cells[pk, device, cell].append((x, y, value))
    by_repeater = defaultdict(lambda: defaultdict(list))
    for (pk, device, _), values in cells.items():
        by_repeater[pk][device].append(tuple(statistics.median(col) for col in zip(*values)))
    return by_repeater


def _street_groups(devices):
    groups = []
    for points in devices.values():
        # Retain broad support when a frequently scanned repeater has many cells.
        if len(points) > MAX_STREET_CELLS:
            points = sorted(points)
            points = [points[round(i * (len(points) - 1) / (MAX_STREET_CELLS - 1))]
                      for i in range(MAX_STREET_CELLS)]
        blocks = [(math.floor(x / STREET_BLOCK_KM), math.floor(y / STREET_BLOCK_KM)) for x, y, _ in points]
        if len(points) >= MIN_STATIONS and len(set(blocks)) >= 3 and max(Counter(blocks).values()) <= len(points) - 2:
            groups.append((points, blocks))
    return sorted(groups, key=lambda group: -len(group[0]))[:MAX_STREET_RECEIVERS]


def _estimate_with_street(project, fixed, fixed_beta, street, reported, max_radius_km):
    """Fit receiver-specific levels, balancing the fixed and mobile measurements."""
    points = fixed + [point for readings, _ in street for point in readings]
    xs, ys, _ = zip(*points)
    dx, dy = (max(xs) - min(xs)) / 24, (max(ys) - min(ys)) / 24
    grid = _grid(min(xs), min(ys), dx, dy, 25)

    def search(groups, street_beta=STREET_BETA):
        fixed_train, *street_train = groups

        def loss_at(x, y):
            mobile_loss = statistics.fmean(_loss(_residuals(x, y, train, street_beta)) for train in street_train)
            if not fixed_train:
                return mobile_loss
            return (mobile_loss + _loss(_residuals(x, y, fixed_train, fixed_beta))) / 2

        return _search(loss_at, grid, dx, dy)

    readings = [fixed] + [group for group, _ in street]
    (loss, x, y), surface = search(readings)
    if not _surrounded(x, y, points):
        return {"status": "poor-geometry"}
    radius = max(0.25, max(math.hypot(px - x, py - y) for score, px, py in surface if score <= loss + 1.0))
    # The street distance law is a prior. Require the position to remain stable across slopes.
    for slope in (-20.0, -40.0):
        (_, px, py), _ = search(readings, slope)
        radius = max(radius, math.hypot(px - x, py - y))
    blocks = [[("fixed", i) for i in range(len(fixed))]] + [b for _, b in street]
    held_out, reference = [[] for _ in readings], [[] for _ in readings]
    ref = project.xy(*reported) if valid_location(reported) else None
    for block in dict.fromkeys(b for group in blocks for b in group):
        train = [[p for p, b in zip(group, keys) if b != block] for group, keys in zip(readings, blocks)]
        (_, px, py), _ = search(train)
        radius = max(radius, math.hypot(px - x, py - y))
        for i, (group, keys) in enumerate(zip(readings, blocks)):
            if block not in keys:
                continue
            beta = fixed_beta if i == 0 else STREET_BETA
            test = [p for p, b in zip(group, keys) if b == block]
            level = statistics.median(_residuals(px, py, train[i], beta))
            held_out[i].append(statistics.fmean(abs(v - level) for v in _residuals(px, py, test, beta)))
            if ref is not None:
                level = statistics.median(_residuals(*ref, train[i], beta))
                reference[i].append(statistics.fmean(abs(v - level) for v in _residuals(*ref, test, beta)))
    mobile = [statistics.fmean(errors) for errors in held_out[1:]]
    worst = max(range(len(mobile)), key=mobile.__getitem__)
    errors = [mobile[worst]]
    baseline = [statistics.fmean(reference[worst + 1])] if ref is not None else []
    if fixed:
        errors.append(statistics.fmean(held_out[0]))
        if ref is not None:
            baseline.append(statistics.fmean(reference[0]))
    result = _result(project, x, y, radius, max_radius_km, errors, baseline, reported)
    if fixed:
        result["held_out_fixed_mae_db"] = round(errors[1], 2)
    return result


def locate(links, nodes, stations, max_radius_km, bw_khz, *, street=None, project=None):
    """Cross-fit the distance law and receiver offsets without the target's links or location."""
    by_tx = defaultdict(list)
    for link in links:
        by_tx[link["tx"]].append(link)
    calibration = [link for link in links if link["d"] is not None and 0.3 <= link["d"] <= 150.0
                   and link["median"] <= radio.snr_ceiling(link["d"], bw_khz) + radio.PLAUSIBLE_MARGIN_DB]
    fitted, out = {}, {}
    street = street or {}
    used_blocks = {}
    for tx in dict.fromkeys([*by_tx, *street]):
        group = by_tx[tx]
        mobile = _street_groups(street.get(tx, {}))
        if tx in stations or (len(group) < MIN_STATIONS and not mobile):
            continue
        # Stable folds share one calibration fit. The position being checked is always held out.
        fold = int(tx[-2:], 16) % 4
        if len(group) >= 3 and fold not in fitted:
            train = [link for link in calibration if int(link["tx"][-2:], 16) % 4 != fold]
            counts = Counter(link["tx"] for link in train)
            train = [link for link in train if counts[link["tx"]] >= 2]
            model = signal.fit(train) if sum(n >= 2 for n in counts.values()) >= 8 else {}
            fitted[fold] = model if model.get("ok") and -55 <= model["beta"] <= -10 else None
        model = fitted.get(fold)
        anchors = []
        if model is not None:
            for link in sorted(group, key=lambda l: -l["n"]):
                rx = link["rx"]
                pos = stations[rx]
                if model["rx_n"].get(rx, 0) >= 3 and all(haversine_km(*pos, *p) >= STATION_SEPARATION_KM for p, _ in anchors):
                    anchors.append((pos, link["median"] - model["rx"][rx]))
        if model is not None and len(anchors) >= MIN_STATIONS:
            local = Proj(statistics.median(p[0] for p, _ in anchors), statistics.median(p[1] for p, _ in anchors))
            readings = [(*local.xy(*pos), val) for pos, val in anchors]
            result = estimate(local, readings, model["beta"], nodes[tx].loc, max_radius_km)
            out[tx] = {"stations": len(anchors), "method": "fixed", **result}
        if mobile:
            fixed = [(*project.xy(*pos), val) for pos, val in anchors] if len(anchors) >= 3 else []
            candidate = _estimate_with_street(project, fixed, model["beta"] if fixed else None, mobile,
                                              nodes[tx].loc, max_radius_km)
            fallback = out.get(tx)
            if candidate["status"] == "accepted":
                if (fallback and fallback["status"] in ("accepted", "retain-reported")
                        and candidate["held_out_fixed_mae_db"] > fallback["held_out_mae_db"] + 1.0):
                    continue
                used_blocks[tx] = {b for _, blocks in mobile for b in blocks}
            if candidate["status"] == "accepted" or not fallback or fallback["status"] != "accepted":
                out[tx] = {"stations": len(fixed), "wardrive_cells": sum(len(points) for points, _ in mobile),
                           "method": "hybrid" if fixed else "wardrive", **candidate}
            continue
        if len(group) < MIN_STATIONS:
            continue
        if model is None:
            out[tx] = {"status": "no-calibration"}
        elif len(anchors) < MIN_STATIONS:
            out[tx] = {"status": "insufficient-stations", "stations": len(anchors)}
    return out, used_blocks
