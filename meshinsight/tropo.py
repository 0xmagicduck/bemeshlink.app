"""Tropospheric propagation forecast: where the air may carry radio waves further than usual, for three days.

Some days a layer of warm, dry air lies over cooler, moist air and bends the waves back to the ground: nodes hear
each other far beyond their normal range. The index is the steepest fall of the radio refractivity N (ITU-R P.453)
with height in the first 1,600 m, in N units per km: about 40 in a normal atmosphere, 157 when the wave follows the
curve of the Earth. Temperature, humidity and heights come from Open-Meteo (CC BY 4.0), one request for the whole
grid, at the surface and on six pressure levels.

The levels 80 and 100 come from 27 days of receptions (20 November to 18 December 2026): 0.4 unusual link beyond
60 km per hour below 80, 2.6 from 100. A tendency carried by a few episodes: the forecast is shown and kept, no model
reads it. Within 60 km, where coverage is decided, the index left the SNR unchanged and the share of packets heard
nearly so; beyond, it helped to predict two held-out weeks out of four (docs/etude-modele-radio.md, section 11).

``update`` runs at the end of an analysis (config ``tropo``, off by default), keeps the forecast in model_state and
its archive in hourly, and returns what tropo.json publishes."""
from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from http.client import HTTPException
from urllib.parse import urlencode
from urllib.request import urlopen

from .belgium import province

ENDPOINT = "https://api.open-meteo.com/v1/forecast"
VERSION = 1
SOUTH, WEST, STEP_DEG, ROWS, COLS = 49.0, 1.0, 0.5, 8, 15
PRESSURES = (1000, 975, 950, 925, 900, 850)
TOP_M = 1600.0          # a layer that starts higher carries nothing between nodes on the ground
CLEAR_M = 50.0          # a pressure level closer to the ground than this repeats the surface, or lies under it
LEVELS = (80, 100, 157)
STEP_H = 3
DAYS = 4                # calendar days asked for: three full days whatever the hour
PAST_DAYS = 2           # days before asked for again: they fill what a failure left out of the archive
PAST_H = 7 * 24         # hours of the archive published in tropo.json, for whoever asks what the air did (the assistant)
SCOPE = "tropo"         # of its rows in the store's hourly
REFRESH_S = 6 * 3600
FAR_KM, ABSURD_KM = 60.0, 400.0     # beyond the second, a wrong position rather than a reception
FAR_SHARE = 1 / 3       # a pair heard on more of the days than this is a usual link
MIN_DAYS = 9


def grid() -> list[tuple[float, float]]:
    """(lat, lon) of every point, west to east then south to north."""
    return [(SOUTH + i * STEP_DEG, WEST + j * STEP_DEG) for i in range(ROWS) for j in range(COLS)]


def refractivity(temp_c: float, humidity: float, hpa: float) -> float:
    """N of the air (ITU-R P.453), the vapour pressure by the Magnus formula."""
    vapour = humidity / 100 * 6.1121 * math.exp(17.502 * temp_c / (240.97 + temp_c))
    kelvin = temp_c + 273.15
    return 77.6 * hpa / kelvin + 3.73e5 * vapour / kelvin ** 2


def index(ground_m: float, surface: tuple, levels: list[tuple]) -> int | None:
    """The steepest fall of N per km. ``surface``: (temperature, humidity, pressure); ``levels``: (height, temperature,
    humidity, pressure), lowest first. None when too little of the profile is known."""
    known = [(ground_m + 2, *surface)] + [x for x in levels if x[0] is None or x[0] >= ground_m + CLEAR_M]
    profile = [(x[0], refractivity(*x[1:])) for x in known if None not in x]
    falls = [(n1 - n2) / (z2 - z1) * 1000 for (z1, n1), (z2, n2) in zip(profile, profile[1:])
             if z1 <= ground_m + TOP_M and z2 > z1]
    return round(max(falls)) if falls else None


def fetch(past_days: int = PAST_DAYS, timeout: float = 30) -> list[dict]:
    points = grid()
    names = [f"{v}_{p}hPa" for v in ("temperature", "relative_humidity", "geopotential_height") for p in PRESSURES]
    query = urlencode({"latitude": ",".join(f"{lat:g}" for lat, _ in points), "longitude": ",".join(f"{lon:g}" for _, lon in points),
                       "hourly": ",".join([*names, "temperature_2m", "relative_humidity_2m", "surface_pressure"]),
                       "past_days": past_days, "forecast_days": DAYS, "timeformat": "unixtime", "timezone": "UTC"}, safe=",")
    with urlopen(f"{ENDPOINT}?{query}", timeout=timeout) as answer:
        return json.load(answer)


def indices(places: list[dict]) -> list[tuple]:
    """(time, index at every grid point, mean over Belgium) of each hour of Open-Meteo's answer. ValueError when it is
    not the grid asked for."""
    points = grid()
    if not isinstance(places, list) or len(places) != len(points):
        raise ValueError("Open-Meteo returned an incomplete grid")
    hours = places[0]["hourly"]["time"]
    columns = []
    for place in places:
        h = place["hourly"]
        if h["time"] != hours:
            raise ValueError("Open-Meteo returned hours that differ between places")
        columns.append([index(place["elevation"], (h["temperature_2m"][i], h["relative_humidity_2m"][i], h["surface_pressure"][i]),
                              [(h[f"geopotential_height_{p}hPa"][i], h[f"temperature_{p}hPa"][i], h[f"relative_humidity_{p}hPa"][i], p)
                               for p in PRESSURES]) for i in range(len(hours))])
    inside = [k for k, point in enumerate(points) if province(*point)]
    out = []
    for t, row in zip(hours, zip(*columns)):
        known = [row[k] for k in inside if row[k] is not None]
        out.append((t, list(row), round(sum(known) / len(known)) if known else None))
    if not any(belgium is not None for _, _, belgium in out):
        raise ValueError("Open-Meteo returned no usable profile")
    return out


def forecast(rows: list[tuple], now: float) -> dict:
    """The steps to come, the current one included, of ``indices``."""
    steps = [r for r in rows if r[0] % (STEP_H * 3600) == 0 and r[0] > now - STEP_H * 3600]
    return {"version": VERSION, "generated": int(now), "source": "Open-Meteo.com, CC BY 4.0", "levels": list(LEVELS),
            "grid": {"south": SOUTH, "west": WEST, "step": STEP_DEG, "rows": ROWS, "cols": COLS},
            "step_h": STEP_H, "times": [r[0] for r in steps], "values": [r[1] for r in steps], "belgium": [r[2] for r in steps]}


def _keep(store, rows):
    store.conn.executemany("INSERT INTO hourly VALUES (?,?,?,?) ON CONFLICT(hour, scope, metric) DO UPDATE SET value=excluded.value",
                           [(hour, SCOPE, metric, value) for hour, metric, value in rows if value is not None])


def record(store, rows: list[tuple], now: float):
    """Keep the index of every hour until the next renewal in the store's ``hourly`` (scope ``tropo``): one metric a
    grid point ("lat,lon"), and "belgium". A later answer, closer to what the air did, replaces an earlier one."""
    names = [f"{lat:g},{lon:g}" for lat, lon in grid()]
    _keep(store, [(int(t // 3600), name, value) for t, values, belgium in rows if t <= now + REFRESH_S
                  for name, value in zip([*names, "belgium"], [*values, belgium])])


def heard_pairs(packets, origin, dist) -> dict[int, dict[tuple, float]]:
    """{hour: {(sender, observer): km}} of the receptions whose sender nobody can mistake: the signed origin heard
    directly, or a last hop of two bytes or more that a single node bears. ``origin`` and ``dist``: the analyzer's."""
    out = defaultdict(dict)
    for p in packets:
        if p["route"] not in (0, 1):
            continue
        for observer, ts, _snr, _rssi, path in p["obs"]:
            if path:
                sender, _, candidates = (p.get("res_tree") or {}).get(tuple(path)) or (None, 0, 0)
                if candidates != 1 or len(path[-1]) < 4:
                    continue
            else:
                sender = origin(p)
            if sender and sender != observer and (km := dist(sender, observer)) is not None and km <= ABSURD_KM:
                out[int(ts // 3600)][sender, observer] = km
    return out


def far_links(heard: dict, history: dict, days: int) -> dict[int, set] | None:
    """{hour: pairs of ``heard`` beyond FAR_KM that rarely hear each other}. ``history``: {pair: days it was heard}, of
    ``days`` known. None while they are too few to judge."""
    if days < MIN_DAYS:
        return None
    return {hour: {pair for pair, km in pairs.items() if km > FAR_KM and history.get(pair, 0) <= days * FAR_SHARE}
            for hour, pairs in heard.items()}


def update(store, analyzer, load=fetch) -> dict | None:
    """What tropo.json publishes: the stored forecast, renewed when it is old, the unusual links of the window and the
    last week of the archive, hour by hour.
    A service that fails leaves the last forecast; None when there never was one."""
    now = analyzer.now
    doc = store.get_state("tropo")
    if not isinstance(doc, dict) or doc.get("version") != VERSION:
        doc = None
    if doc is None or not 0 <= now - doc["generated"] < REFRESH_S:
        try:
            rows = indices(load())
            doc = forecast(rows, now)
            store.put_state("tropo", doc)
            record(store, rows, now)
            store.conn.commit()
        except (OSError, HTTPException, ValueError, KeyError, TypeError, IndexError) as exc:
            print(f"[tropo] forecast not renewed: {type(exc).__name__}: {exc}", file=sys.stderr)
    days = store.conn.execute("SELECT COUNT(DISTINCT day_end) FROM link_days").fetchone()[0]
    history = {(r[0], r[1]): r[2] for r in store.conn.execute(
        "SELECT tx, rx, COUNT(*) FROM link_days WHERE d > ? AND n_y + n_rc > 0 GROUP BY tx, rx", (FAR_KM,))}
    heard = heard_pairs(analyzer.packets.values(), analyzer._origin, analyzer.dist)
    far = far_links(heard, history, days)
    # what the air did to the network, hour by hour: the receptions themselves are pruned after a week
    whole = [hour for hour in heard if hour * 3600 >= analyzer.t0 and hour < now // 3600]
    _keep(store, [(hour, "links", len(heard[hour])) for hour in whole]
          + [(hour, "far_links", len(far[hour])) for hour in whole if far is not None])
    store.conn.commit()
    if doc is None:
        return None
    since = int(now // 3600) - PAST_H
    past = {(r[0], r[1]): r[2] for r in store.conn.execute(
        "SELECT hour, metric, value FROM hourly WHERE scope=? AND metric IN ('belgium', 'far_links') AND hour >= ? AND hour <= ?",
        (SCOPE, since, int(now // 3600)))}
    doc = {**doc, "past": {"from": since * 3600, **{name: [past.get((since + i, name)) for i in range(PAST_H + 1)] for name in ("belgium", "far_links")}}}
    return {**doc, "far": None if far is None else len(set().union(*far.values())), "far_km": FAR_KM, "window_h": analyzer.cfg["window_hours"]}
