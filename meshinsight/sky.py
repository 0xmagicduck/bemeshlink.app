"""The sky over the 3D map right now (serve, config ``sky``): the weather at 60 points, the one of the place a reader has
zoomed on, and the aircraft in flight.

Weather from Open-Meteo (CC BY 4.0), aircraft from adsb.lol (ODbL 1.0). The browser only talks to this server, which
asks the two services when somebody looks at the map, keeps their last answer in memory and tells them nothing about
who looks. Up close the map names the tenth of a degree it shows (``?near=50.8,4.4``, about 10 km, nothing finer is
accepted): one weather for whoever looks there, never logged.

An aircraft leaves without its registration nor its ICAO address, and with a name only when it flies
under an operator's flight number (an airline's, a charter's).
Military aircraft, and those whose owner asked for discretion, are left out."""
from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
import sys
import time
from threading import Lock
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen

from .api import APIError, RateLimiter, network
from .tropo import ENDPOINT

API = "/api/v1/sky"
HEADERS = {"Cache-Control": "no-store"}
TIMEOUT_S = 8
NEAR_TIMEOUT_S = 3      # the reader waits for it with the rest of the sky already in hand
ASK_S = 60.0            # a service is never asked more often

SOUTH, WEST, STEP_DEG, ROWS, COLS = 49.25, 2.25, 0.5, 6, 10
WEATHER_S = 1800.0      # 60 points, 13 variables (1.3 call each): 3,744 calls a day at most, of 10,000 shared with tropo.py
WEATHER_OLD_S = 3 * 3600.0
NEAR = re.compile(r"near=(\d\d\.\d),(\d\.\d)")
NEAR_OLD_S = 3600.0     # past it the points of the country, renewed first, know better
NEAR_MINUTE = 5         # places asked for in a minute by one network
NEAR_HOUR = 90          # places asked for in an hour at most, all readers together: 2,808 calls a day; the 60 points do for the others
# {published name: (Open-Meteo's variables, added up, decimals)}
FIELDS = {"low": (["cloud_cover_low"], 0), "mid": (["cloud_cover_mid"], 0), "high": (["cloud_cover_high"], 0),
          "rain": (["rain", "showers"], 2), "snow": (["snowfall"], 2), "depth": (["snow_depth"], 2),
          "wind": (["wind_speed_10m"], 0), "from": (["wind_direction_10m"], 0), "gust": (["wind_gusts_10m"], 0),
          "temp": (["temperature_2m"], 1), "code": (["weather_code"], 0), "fog": (["visibility"], 0)}
SUMS = {"rain", "snow"}         # over the interval before the time given, published per hour

AIRCRAFT = "https://api.adsb.lol/v2/point/50.5/4.5/100"
AIRCRAFT_OLD_S = 300.0
POSITION_S = 30.0
BOX = 49.0, 52.0, 2.0, 7.2      # south, north, west, east
HIDDEN = 1 | 4 | 8      # dbFlags: military, privacy ICAO address, on the FAA's list of owners who refuse to be shown
FLIGHT = re.compile(r"(?!OO)[A-Z]{3}\d[0-9A-Z]{0,4}")       # OO-G87, a Belgian microlight, is no flight number
KEY = secrets.token_bytes(16)   # of the published ids: they cannot be turned back into ICAO addresses
KNOT, FOOT = 1852 / 3600, 0.3048
DEGREE_M = 111_320.0


def number(value) -> float:
    if not math.isfinite(value):
        raise ValueError("not a finite number")
    return value


def fetch_weather(points=tuple((SOUTH + i * STEP_DEG, WEST + j * STEP_DEG) for i in range(ROWS) for j in range(COLS))):
    """(Open-Meteo's answer, its headers): a list of places, or the place itself when there is one."""
    query = urlencode({"latitude": ",".join(f"{lat:g}" for lat, _ in points), "longitude": ",".join(f"{lon:g}" for _, lon in points),
                       "current": ",".join(name for names, _ in FIELDS.values() for name in names), "timeformat": "unixtime"}, safe=",")
    with urlopen(f"{ENDPOINT}?{query}", timeout=TIMEOUT_S if len(points) > 1 else NEAR_TIMEOUT_S) as answer:
        return json.load(answer), answer.headers


def fetch_aircraft():
    with urlopen(AIRCRAFT, timeout=TIMEOUT_S) as answer:
        return json.load(answer), answer.headers


def fields(places) -> dict:
    now = [place["current"] for place in places]
    return {name: [round(number(sum(p[v] for v in variables) * (3600 / p["interval"] if name in SUMS else 1)), decimals or None) for p in now]
            for name, (variables, decimals) in FIELDS.items()}


def weather(places) -> dict:
    """What ``/api/v1/sky`` publishes of Open-Meteo's answer. An exception when a value of the grid is missing."""
    if not isinstance(places, list) or len(places) != ROWS * COLS:
        raise ValueError("Open-Meteo returned an incomplete grid")
    return {"source": "Open-Meteo.com, CC BY 4.0", "time": min(p["current"]["time"] for p in places), "south": SOUTH, "west": WEST, "step": STEP_DEG,
            "rows": ROWS, "cols": COLS, **fields(places)}


def place(answer) -> dict:
    """The same at one place."""
    return {"time": answer["current"]["time"], **{name: value for name, (value,) in fields([answer]).items()}}


def plane(a: dict, late: float) -> list | None:
    """The published row of an aircraft, ``late`` seconds after the service's answer; None when it is not to be shown."""
    category = a.get("category") or ""
    if int(a.get("dbFlags") or 0) & HIDDEN or a.get("alt_baro") == "ground" or category[:1] == "C":    # C: airport vehicles
        return None
    seen, speed, track = a["seen_pos"], number(a["gs"]) * KNOT, number(a["track"])
    if not 0 <= seen <= POSITION_S:
        return None
    far, way = speed * (seen + late) / DEGREE_M, math.radians(track)
    lat = a["lat"] + far * math.cos(way)
    lon = a["lon"] + far * math.sin(way) / math.cos(math.radians(lat))
    if not (BOX[0] <= lat <= BOX[1] and BOX[2] <= lon <= BOX[3]):
        return None
    flight = (a.get("flight") or "").strip()
    airline = FLIGHT.fullmatch(flight) is not None and flight != (a.get("r") or "").replace("-", "")
    # without a category: an old transponder, on a light aeroplane unless it says a flight number
    kind = 2 if category == "A7" else 1 if category[:1] == "B" or category == "A1" or not (category or airline) else 0
    return [hashlib.blake2b(a["hex"].encode(), key=KEY, digest_size=4).hexdigest(), round(lat, 4), round(lon, 4),
            max(0, round(a.get("alt_geom", a.get("alt_baro")) * FOOT)), round(track) % 360, round(speed),
            round(number(a.get("geom_rate", a.get("baro_rate", 0))) * FOOT / 60, 1), kind, flight if kind == 0 and airline else ""]


def aircraft(doc) -> dict:
    """What ``/api/v1/sky`` publishes of adsb.lol's answer, every position brought to the same second."""
    answered = number(doc["now"]) / 1000
    at, planes = math.ceil(answered), []
    for a in doc["ac"]:
        try:
            row = plane(a, at - answered)
        except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError):      # no speed, no track, no position
            continue
        if row:
            planes.append(row)
    return {"source": "adsb.lol, ODbL 1.0 (https://opendatacommons.org/licenses/odbl/1-0/)", "time": at, "planes": planes}


def pace(headers) -> float:
    """Seconds to wait before asking again, so that the calls left last until the quota starts again."""
    try:
        left, reset = float(headers["x-ratelimit-remaining"]), float(headers["x-ratelimit-reset"])
    except (KeyError, TypeError, ValueError):       # a failure often comes without them
        return ASK_S
    if not reset <= 86400:          # Open-Meteo gives a date there, for a quota of one minute
        return ASK_S
    return max(ASK_S, reset / max(left, 1.0))


class Copy:
    """The last answer of a service, renewed by the request that finds it due while the others take it as it is."""

    def __init__(self, load, read, every, old, may=lambda now: True):
        self.load, self.read, self.every, self.old, self.may = load, read, every, old, may
        self.lock, self.value, self.due = Lock(), None, float("-inf")

    def get(self, now):
        """The answer, renewed when it is due."""
        if now >= self.due and self.lock.acquire(blocking=self.due < 0):        # the very first readers wait for the first answer
            try:
                if now >= self.due and self.may(now):
                    self._renew(now)
            finally:
                self.lock.release()
        return self.known(now)

    def known(self, now):
        """The answer as it is, None when there is none or it is too old to be called current."""
        value = self.value
        return value if value and now - value["time"] <= self.old else None

    def _renew(self, now):
        wait = ASK_S
        try:
            answer, headers = self.load()
            wait = pace(headers)
            self.value = self.read(answer)
            wait = max(wait, self.every)
        except Exception as exc:        # whatever a service answers, the map keeps what it had
            # a 429 says when the quota starts again; an answer that came late or incomplete has been counted like any other
            wait = max(wait, pace(getattr(exc, "headers", None)), ASK_S if isinstance(exc, URLError) else self.every)
            print(f"[sky] {self.read.__name__} not renewed: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        self.due = now + wait


class Sky:
    def __init__(self, weather_load=fetch_weather, aircraft_load=fetch_aircraft):
        self.weather = Copy(weather_load, weather, WEATHER_S, WEATHER_OLD_S)
        self.aircraft = Copy(aircraft_load, aircraft, ASK_S, AIRCRAFT_OLD_S)
        self.places, self.asked, self.lock, self.readers = {}, [], Lock(), RateLimiter(NEAR_MINUTE)

    def near(self, now, lat, lon, client=""):
        """The weather of a place, None out of the grid or when nothing recent is known of it."""
        if not (SOUTH <= lat <= SOUTH + STEP_DEG * (ROWS - 1) and WEST <= lon <= WEST + STEP_DEG * (COLS - 1)):
            return None
        spot = self.places.setdefault((lat, lon), Copy(lambda: self.weather.load([(lat, lon)]), place, WEATHER_S, NEAR_OLD_S, self.share))
        value = spot.known(now) if now >= spot.due and self.readers.allow(client, now) else spot.get(now)
        return value and {**value, "lat": lat, "lon": lon}

    def share(self, now):
        """Whether one more place may be asked for in this hour."""
        with self.lock:
            self.asked = [t for t in self.asked if t > now - 3600]
            if len(self.asked) >= NEAR_HOUR:
                return False
            self.asked.append(now)
            return True

    def now(self, now, near=None):
        air, planes = self.weather.get(now), self.aircraft.get(now)
        return {"now": round(now), "weather": air, "aircraft": planes and {**planes, "every": max(1, math.ceil(self.aircraft.due - now))},
                **({"near": self.near(now, *near)} if near else {})}

    def is_route(self, path):
        return path.rstrip("/") == API

    def serve(self, handler, path, head=False):
        try:
            if handler.command not in ("GET", "HEAD"):
                raise APIError(405, "Only GET and HEAD are supported")
            query = urlsplit(handler.path).query
            near = NEAR.fullmatch(query)
            if query and not near:
                raise APIError(400, "sky takes near=50.8,4.4 at most, to a tenth of a degree")
            handler._respond(200, self.now(time.time(), near and (*map(float, near.groups()), network(handler._client()))), head, headers=HEADERS)
        except APIError as exc:
            handler._respond(exc.status, {"error": str(exc)}, head, headers=HEADERS)
