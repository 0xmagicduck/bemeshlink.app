"""Administrative areas used to group observations from the Belgian MeshCore feed."""
from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path

from .geo import haversine_km

DOMAIN = "arborisis.com"
PORTAL = f"https://mesh.{DOMAIN}/"
HERE = Path(__file__).parent
REGIONS = json.loads((HERE / "belgium-regions.json").read_text(encoding="utf-8"))
BOUNDARIES = HERE / "belgium-boundaries.json"
BE_NAME = re.compile(r"^BE[-_ ]([A-Z0-9]+)(?![A-Z0-9])")


def origin(code: str) -> str:
    return f"https://{REGIONS[code]['host']}.{DOMAIN}"


def leaves(code: str) -> list[str]:
    if code == "be":
        return ["be-bru", *leaves("be-vlg"), *leaves("be-wal")]
    return REGIONS[code].get("children", [code])


@lru_cache(maxsize=1)
def _geometry():
    features = json.loads(BOUNDARIES.read_text(encoding="utf-8"))["features"]
    regions = {}
    for feature in features:
        polygons = []
        for rings in feature["geometry"]["coordinates"]:
            xs, ys = zip(*rings[0])
            polygons.append((min(xs), min(ys), max(xs), max(ys), rings))
        regions[feature["id"]] = polygons
    return regions


def _inside_ring(x, y, ring):
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


@lru_cache(maxsize=4096)
def province(lat: float, lon: float) -> str | None:
    for code, polygons in _geometry().items():
        for west, south, east, north, (outer, *holes) in polygons:
            if west <= lon <= east and south <= lat <= north and _inside_ring(lon, lat, outer):
                if not any(_inside_ring(lon, lat, hole) for hole in holes):
                    return code
    return None


@lru_cache(maxsize=None)
def _labels(code: str) -> frozenset[str]:
    accepted = {code, *leaves(code)}
    if code == "be":
        accepted = set(REGIONS)
    return frozenset(
        label for region in accepted
        for label in (region.removeprefix("be-").upper(), *REGIONS[region].get("aliases", []))
    )


def contains(code: str, name: str, loc) -> bool:
    if loc and None not in loc and loc != (0, 0) and all(math.isfinite(v) for v in loc):
        return province(*loc) in leaves(code)
    match = BE_NAME.match(name)
    return bool(match and match[1] in _labels(code))


def configure(cfg: dict, code: str) -> dict:
    item = REGIONS[code]
    points = [point for leaf in leaves(code) for *_, rings in _geometry()[leaf] for point in rings[0]]
    xs, ys = zip(*points)
    lat, lon = (min(ys) + max(ys)) / 2, (min(xs) + max(xs)) / 2
    radius = math.ceil(max(haversine_km(lat, lon, y, x) for x, y in points))
    step = max(1.0, math.ceil(radius / 35))
    return {
        **cfg,
        "region": {"code": code, "name": item["en"], "name_fr": item["fr"], "brand": item["brand"],
                   "lat": lat, "lon": lon, "radius_km": radius},
        "planner": {**cfg["planner"], "grid_km": max(step, cfg["planner"]["grid_km"])},
        "coverage": {**cfg.get("coverage", {}), "grid_km": step},
    }
