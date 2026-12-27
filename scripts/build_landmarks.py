#!/usr/bin/env python3
"""The landmarks of the 3D map: web/vendor/landmarks-1.bin from OpenStreetMap, © OpenStreetMap contributors, ODbL 1.0.

    python3 scripts/build_landmarks.py [answer.json]

One polite query to the public Overpass API; its raw answer is written to answer.json, or read from it when it exists.

Zlib of, little endian: "BMLMRK", uint16 version (1), uint16 number of kinds (7), uint16 count of each kind; then for each kind,
sorted by longitude: all its uint16 longitudes ((lon - 2.3) / 4.3 * 65535), all its uint16 latitudes ((lat - 49.3) / 2.6 * 65535),
all its uint8 heights in metres (0 unknown, 255 or more is 255).

Kinds: 0 wind turbines (height of the hub, 100 when nobody wrote it), 1 windmills, 2 churches, 3 lighthouses of the coast,
4 the 33 belfries on the UNESCO list, 5 the Atomium, 6 the Lion's Mound. Belgium and its part of the North Sea."""
from __future__ import annotations

import json
import math
import re
import struct
import sys
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "meshinsight" / "web" / "vendor" / "landmarks-1.bin"
WEST, SOUTH, WIDTH, HEIGHT = 2.3, 49.3, 4.3, 2.6
URL = "https://overpass-api.de/api/interpreter"
# The country's area stops at the territorial sea: the wind farms beyond it come from the box.
QUERY = """[out:json][timeout:240];
area["ISO3166-1"="BE"][admin_level=2]->.be;
(
  nwr(area.be)[power=generator]["generator:source"=wind];
  nwr(51.3,2.3,51.9,3.3)[power=generator]["generator:source"=wind];
  nwr(area.be)[man_made=windmill];
  nwr(area.be)[historic=windmill];
  nwr(area.be)[building=windmill];
  nwr(area.be)[building~"^(church|cathedral|basilica)$"];
  nwr(area.be)[amenity=place_of_worship][religion=christian][building~"^(yes|temple)$"];
  nwr(area.be)[man_made=lighthouse];
  nwr(area.be)["ref:whc"~"^943-"];
  nwr(area.be)[wikidata~"^(Q2893756|Q12013408)$"];
);
out tags bb;"""
# Thuin and Roeselare are on the UNESCO list, their buildings carry no "ref:whc" in OpenStreetMap.
BELFRIES = {"Q2893756", "Q12013408"}
ATOMIUM, LION = (4.3415, 50.8949, 102), (4.4048, 50.6784, 41)
# Belgian-Dutch limit at sea (points 1 to 6 of the two treaties of 18 December 1996), whose north side is full of Dutch turbines.
SHELF = [(51.3736, 3.3646), (51.3794, 3.3539), (51.4500, 3.2964), (51.4847, 3.2122), (51.5517, 3.0814), (51.8761, 2.5393)]
HULL = re.compile(r"\bromp|molenromp|\bruin|zonder wiek|sans aile|amputé|onderste stuk|habitation|woning", re.I)


def number(text) -> float:
    """The metres of a tag ("105m", "139,4"), 0 when there are none."""
    found = re.match(r"\s*(\d+(?:[.,]\d+)?)", text or "")
    return float(found[1].replace(",", ".")) if found else 0


def dutch(lon: float, lat: float) -> bool:
    return any(a <= lat <= b and lon > x + (y - x) * (lat - a) / (b - a) for (a, x), (b, y) in zip(SHELF, SHELF[1:])) and lon < 3.37


def hub(tags: dict) -> float:
    """Height of a turbine's hub: 100 m when unknown, 0 for a machine too small to be drawn."""
    output = re.match(r"\s*(\d+(?:[.,]\d+)?)\s*kW", tags.get("generator:output:electricity", ""), re.I)
    if (tags.get("generator:type") == "vertical_axis" or tags.get("generator:output:electricity") == "small_installation"
            or (output and number(output[1]) < 100)):
        return 0
    known = number(tags.get("height:hub"))
    top, rotor = number(tags.get("height")), number(tags.get("rotor:diameter"))
    if not known and top:
        # "height" should be the tip of a raised blade, but many wrote the hub: the blade must clear the ground.
        tip = top > rotor * 1.1 if rotor else top >= 130
        known = top - (rotor / 2 or top / 3) if tip else top
    known = known or 100
    return known if known >= 40 else 0


def apart(places: list, metres: float) -> list:
    """Drop every place closer than this to a better one: places are (rank, lon, lat, height), the highest rank wins."""
    kept: list = []
    for place in sorted(places, reverse=True):
        if all(distance(place[1:], other[1:]) >= metres for other in kept):
            kept.append(place)
    return kept


def distance(a, b) -> float:
    """Metres between two (lon, lat, ...) of Belgium."""
    return math.hypot((a[0] - b[0]) * 70300, (a[1] - b[1]) * 111320)


def landmarks(elements: list) -> list:
    """The places (lon, lat, height) of each kind among Overpass elements."""
    turbines, mills, churches, lights, belfries = [], [], [], [], []
    for element in elements:
        tags, box = element.get("tags", {}), element.get("bounds")
        lat = (box["minlat"] + box["maxlat"]) / 2 if box else element["lat"]
        lon = (box["minlon"] + box["maxlon"]) / 2 if box else element["lon"]
        if not (0 <= lon - WEST <= WIDTH and 0 <= lat - SOUTH <= HEIGHT):
            continue
        height, named = number(tags.get("height")), "name" in tags
        building, text = tags.get("building"), " ".join(tags.get(k, "") for k in ("name", "description", "note"))
        if tags.get("power") == "generator":
            if hub(tags) and not dutch(lon, lat):
                turbines.append(((), lon, lat, hub(tags)))
        elif "windmill" in (tags.get("man_made"), tags.get("historic"), building):
            if (tags.get("windmill:vanes") != "no" and tags.get("ruins", "no") == "no" and tags.get("ruined", "no") == "no"
                    and "ruins" not in (building, tags.get("historic")) and not HULL.search(text)):
                mills.append(((tags.get("windmill:vanes") == "yes", named), lon, lat, height))
        elif tags.get("man_made") == "lighthouse":
            # Harbour lights and garden follies wear the same tag; the towers of the coast all have a Wikidata entry.
            if "wikidata" in tags and lat > 51.1 and lon < 3.4:
                lights.append(((), lon, lat, height))
        elif building in ("church", "cathedral", "basilica", "yes", "temple"):
            size = distance((box["minlon"], box["minlat"]), (box["maxlon"], box["minlat"])) * (box["maxlat"] - box["minlat"]) * 111320 if box else 0
            church = building != "yes" or tags.get("amenity") == "place_of_worship"
            # Under 200 m² it is a chapel by the road.
            if church and tags.get("denomination") != "jehovahs_witness" and "ruins" not in tags and size >= 200:
                churches.append(((named, size), lon, lat, height))
        if tags.get("ref:whc", "").startswith("943-") or tags.get("wikidata") in BELFRIES:
            # The height of a town hall is not that of its belfry.
            belfries.append(((), lon, lat, height if tags.get("man_made") == "tower" else 0))
    churches = [c for c in apart(churches, 150) if all(distance(c[1:], b[1:]) >= 40 for b in belfries)]
    return [sorted(p[1:] for p in kind) for kind in (apart(turbines, 100), apart(mills, 60), churches, lights, belfries)] + [[ATOMIUM], [LION]]


def pack(kinds: list) -> bytes:
    raw = b"BMLMRK" + struct.pack(f"<{2 + len(kinds)}H", 1, len(kinds), *map(len, kinds))
    for places in kinds:
        raw += struct.pack(f"<{len(places)}H", *(round((lon - WEST) / WIDTH * 65535) for lon, _, _ in places))
        raw += struct.pack(f"<{len(places)}H", *(round((lat - SOUTH) / HEIGHT * 65535) for _, lat, _ in places))
        raw += bytes(min(255, round(height)) for _, _, height in places)
    return zlib.compress(raw, 9)


def main(argv: list) -> None:
    cache = Path(argv[0]) if argv else None
    if cache and cache.exists():
        answer = cache.read_bytes()
    else:
        request = urllib.request.Request(URL, urllib.parse.urlencode({"data": QUERY}).encode(), {"User-Agent": "landmark-map-builder/1.0"})
        with urllib.request.urlopen(request, timeout=300) as reply:
            answer = reply.read()
    data = json.loads(answer)
    if "remark" in data:        # Overpass answers 200 with half the country when it runs out of time
        sys.exit(f"Overpass: {data['remark']}")
    if cache:
        cache.write_bytes(answer)
    kinds = landmarks(data["elements"])
    OUT.write_bytes(pack(kinds))
    print(f"{OUT}: {OUT.stat().st_size} bytes, {[len(k) for k in kinds]} places, OpenStreetMap of {data['osm3s']['timestamp_osm_base']}")


if __name__ == "__main__":
    main(sys.argv[1:])
