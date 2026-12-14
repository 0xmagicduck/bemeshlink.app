"""Outside content for the BBS: RSS/Atom headlines and Open-Meteo weather, refreshed in the background.

Only titles, dates and links are kept, never article text. A source that fails keeps its last items.
"""
import html
import json
import logging
import re
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

FEEDS = [
    ("MeshCore", "https://github.com/meshcore-dev/MeshCore/releases.atom"),
    ("RTBF", "https://rss.rtbf.be/article/rss/highlight_rtbf_info.xml"),
    ("VRT", "https://www.vrt.be/vrtnws/nl.rss.articles.xml"),
]
CITIES = {  # key: (display name, lat, lon)
    "bruxelles": ("Bruxelles", 50.8467, 4.3525), "anvers": ("Anvers", 51.2194, 4.4025),
    "gand": ("Gand", 51.0543, 3.7174), "liege": ("Liège", 50.6326, 5.5797), "namur": ("Namur", 50.4674, 4.8720),
    "charleroi": ("Charleroi", 50.4108, 4.4446), "mons": ("Mons", 50.4542, 3.9567),
    "bruges": ("Bruges", 51.2093, 3.2247), "louvain": ("Louvain", 50.8798, 4.7005),
    "hasselt": ("Hasselt", 50.9307, 5.3325), "arlon": ("Arlon", 49.6833, 5.8167),
    "wavre": ("Wavre", 50.7170, 4.6013), "malines": ("Malines", 51.0259, 4.4776),
}
ALIASES = {"brussel": "bruxelles", "brussels": "bruxelles", "bxl": "bruxelles", "antwerpen": "anvers",
           "gent": "gand", "luik": "liege", "namen": "namur", "bergen": "mons", "brugge": "bruges",
           "leuven": "louvain", "aarlen": "arlon", "waver": "wavre", "mechelen": "malines"}
WMO = [(0, "ciel clair"), (1, "peu nuageux"), (2, "nuageux"), (3, "couvert"), (48, "brouillard"), (57, "bruine"),
       (67, "pluie"), (77, "neige"), (82, "averses"), (86, "averses de neige"), (99, "orage")]
REFRESH_S = 1800
PER_FEED = 15
MAX_BYTES = 2_000_000
UA = "BeMeshLink-BBS (+https://bbs.bemeshlink.app)"
ATOM = "{http://www.w3.org/2005/Atom}"
log = logging.getLogger("bbs")


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=15) as res:
        data = res.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("response too large")
    return data


def key(name):
    flat = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower().strip()
    flat = ALIASES.get(flat, flat)
    return flat if flat in CITIES else None


def _when(text):
    if not text:
        return None
    try:
        return int(datetime.fromisoformat(text.strip().replace("Z", "+00:00")).timestamp())
    except ValueError:
        pass
    try:
        return int(parsedate_to_datetime(text).timestamp())
    except (TypeError, ValueError):
        return None


def _clean(text):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text or "")).split())[:200]


def _link(url):
    url = (url or "").strip()
    return url if urllib.parse.urlsplit(url).scheme in ("http", "https") else None


def parse_feed(source, data):
    root = ET.fromstring(data)  # expat refuses external entities and caps entity expansion
    items = []
    if root.tag == ATOM + "feed":
        for entry in root.findall(ATOM + "entry"):
            link = entry.find(ATOM + "link[@rel='alternate']")
            link = link if link is not None else entry.find(ATOM + "link")
            items.append({"source": source, "title": _clean(entry.findtext(ATOM + "title")),
                          "link": _link(link.get("href") if link is not None else None),
                          "ts": _when(entry.findtext(ATOM + "updated") or entry.findtext(ATOM + "published"))})
    else:
        for item in root.iter("item"):
            items.append({"source": source, "title": _clean(item.findtext("title")), "link": _link(item.findtext("link")),
                          "ts": _when(item.findtext("pubDate"))})
    return [i for i in items if i["title"]][:PER_FEED]


def describe(code):
    for limit, text in WMO:
        if code is not None and code <= limit:
            return text
    return "?"


def weather_line(city, w):
    hour = datetime.fromisoformat(w["time"]).strftime("%Hh")
    return (f"{CITIES[city][0]} {hour} : {round(w['temp'])}°C, {describe(w['code'])}, vent {round(w['wind'])} km/h. "
            f"Auj. {round(w['tmin'])} à {round(w['tmax'])}°C, pluie {w['rain']:.0f} mm. (Open-Meteo)")


class Feeds:
    def __init__(self, fetch=fetch):
        self.fetch = fetch
        self.by_source = {}
        self.weather = {}
        self.updated = {"rss": None, "weather": None}

    @property
    def items(self):
        merged = [i for items in self.by_source.values() for i in items]
        return sorted(merged, key=lambda i: i["ts"] or 0, reverse=True)

    def refresh_rss(self):
        for source, url in FEEDS:
            try:
                self.by_source[source] = parse_feed(source, self.fetch(url))
                self.updated["rss"] = int(time.time())
            except Exception as exc:
                log.warning("feeds: %s failed (%s)", source, type(exc).__name__)

    def refresh_weather(self):
        keys = list(CITIES)
        query = urllib.parse.urlencode({
            "latitude": ",".join(str(CITIES[k][1]) for k in keys), "longitude": ",".join(str(CITIES[k][2]) for k in keys),
            "current": "temperature_2m,weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum",
            "timezone": "Europe/Brussels", "forecast_days": 1})
        try:
            data = json.loads(self.fetch("https://api.open-meteo.com/v1/forecast?" + query))
            data = data if isinstance(data, list) else [data]
            weather = {}
            for city, d in zip(keys, data):
                cur, day = d["current"], d["daily"]
                weather[city] = {"time": cur["time"], "temp": cur["temperature_2m"], "code": cur["weather_code"],
                                 "wind": cur["wind_speed_10m"], "tmin": day["temperature_2m_min"][0],
                                 "tmax": day["temperature_2m_max"][0], "rain": day["precipitation_sum"][0] or 0}
            self.weather = weather
            self.updated["weather"] = int(time.time())
        except Exception as exc:
            log.warning("feeds: weather failed (%s)", type(exc).__name__)

    def run_forever(self):
        while True:
            self.refresh_weather()
            self.refresh_rss()
            time.sleep(REFRESH_S)

    def start(self):
        threading.Thread(target=self.run_forever, name="feeds", daemon=True).start()
