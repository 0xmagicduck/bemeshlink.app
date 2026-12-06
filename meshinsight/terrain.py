"""Cached Copernicus elevation grid and single-edge terrain diffraction."""
from __future__ import annotations

import json
import math
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from .geo import haversine_km

SOURCE = "https://open-meteo.com/en/docs/elevation-api"
ENDPOINT = "https://api.open-meteo.com/v1/elevation"
EARTH_M = 6_371_000 * 4 / 3  # standard effective-Earth approximation
MAX_LOSS_DB = 18.0
REPEATER_HEIGHT_M = 15.0
OBSERVER_HEIGHT_M = 5.0
HANDHELD_HEIGHT_M = 1.5
MAX_SAMPLES = 160


class Terrain:
    def __init__(self, data):
        self.data = data
        self.lat, self.lon = data["origin"]
        self.dy, self.dx = data["step"]
        self.cols, self.rows = data["size"]
        self.values = data["elevation_m"]
        self.mhz = data.get("mhz", 868.0)
        # elevation samples along a profile at most (every half grid step until then)
        self.max_samples = int(data.get("max_samples", MAX_SAMPLES))
        if (min(self.rows, self.cols) < 2 or min(self.dx, self.dy) <= 0
                or len(self.values) != self.rows * self.cols
                or not all(isinstance(z, (int, float)) and math.isfinite(z) for z in self.values)):
            raise ValueError("Invalid elevation grid")

    @classmethod
    def load(cls, path, center):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        grid = cls(data)
        if grid.elevation(*center) is None:
            raise ValueError("Cached terrain does not cover the configured region centre")
        return grid

    def elevation(self, lat, lon):
        x, y = (lon - self.lon) / self.dx, (lat - self.lat) / self.dy
        if not (0 <= x <= self.cols - 1 and 0 <= y <= self.rows - 1):
            return None
        i, j = min(int(x), self.cols - 2), min(int(y), self.rows - 2)
        a, b = x - i, y - j
        k = j * self.cols + i
        z = self.values
        return (1 - b) * ((1 - a) * z[k] + a * z[k + 1]) + b * ((1 - a) * z[k + self.cols] + a * z[k + self.cols + 1])

    def loss(self, a, b, d_km=None, ha=REPEATER_HEIGHT_M, hb=REPEATER_HEIGHT_M):
        if a is None or b is None:
            return None
        za, zb = self.elevation(*a), self.elevation(*b)
        if za is None or zb is None:
            return None
        d_m = 1000 * (haversine_km(*a, *b) if d_km is None else d_km)
        if d_m < 100:
            return 0.0
        wavelength = 299.792458 / self.mhz
        n = max(2, min(self.max_samples, math.ceil(d_m / (self.data["step_km"] * 500))))
        worst = -math.inf
        for i in range(1, n):
            t = i / n
            z = self.elevation(a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
            span = d_m * d_m * t * (1 - t)
            fresnel = math.sqrt(wavelength * span / d_m)
            above = z + span / (2 * EARTH_M) - ((1 - t) * (za + ha) + t * (zb + hb))
            worst = max(worst, math.sqrt(2) * above / fresnel)
        if worst <= -0.78:
            return 0.0
        v = worst - 0.1
        return min(MAX_LOSS_DB, max(0.0, 6.9 + 20 * math.log10(math.hypot(v, 1) + v)))


def _elevation_batch(points, provider):
    if provider == "opentopodata":
        locations = "|".join(f"{p[0]:.6f},{p[1]:.6f}" for p in points)
        url = "https://api.opentopodata.org/v1/eudem25m?" + urlencode({"locations": locations})
    else:
        args = urlencode({"latitude": ",".join(f"{p[0]:.6f}" for p in points),
                          "longitude": ",".join(f"{p[1]:.6f}" for p in points)})
        url = f"{ENDPOINT}?{args}"
    for attempt in range(3):
        try:
            with urlopen(url, timeout=15) as result:
                data = json.load(result)
            if provider == "opentopodata":
                data = [r["elevation"] for r in data.get("results", ())]
            else:
                data = data.get("elevation")
            if not isinstance(data, list) or len(data) != len(points):
                raise ValueError("Elevation service returned an incomplete batch")
            return data
        except HTTPError as exc:
            if attempt == 2 or exc.code not in (429, 500, 502, 503, 504):
                raise
            delay = exc.headers.get("Retry-After", "")
            if delay.isdecimal() and int(delay) > 10:
                raise
        except (URLError, TimeoutError):
            if attempt == 2:
                raise
        time.sleep(2**attempt)


def fetch(path, center, radius_km, step_km=1.0, provider="open-meteo", batch=None):
    if not math.isfinite(step_km) or step_km <= 0 or not math.isfinite(radius_km) or radius_km <= 0:
        raise ValueError("Terrain needs a positive grid step and radius")
    lat, lon = center
    ky, kx = 111.195, 111.195 * math.cos(math.radians(lat))
    if kx < 1:
        raise ValueError("Terrain projection is unavailable near the poles")
    rings = math.ceil(radius_km / step_km)
    size = 2 * rings + 1
    if size**2 > 10_000:
        raise ValueError("Terrain grid exceeds 10,000 points. Increase its step or reduce its radius.")
    dy, dx = step_km / ky, step_km / kx
    origin = (lat - rings * dy, lon - rings * dx)
    if abs(lat) + rings * dy > 90 or abs(lon) + rings * dx > 180:
        raise ValueError("Terrain grid crosses a pole or the antimeridian")
    points = [(origin[0] + j * dy, origin[1] + i * dx) for j in range(size) for i in range(size)]
    elevation = []
    for start in range(0, len(points), 100):
        points_batch = points[start:start + 100]
        if batch is not None:
            elevation.extend(batch(points_batch))
        else:
            if start and provider == "opentopodata":
                time.sleep(1.05)
            elevation.extend(_elevation_batch(points_batch, provider))
    source, dataset = ("https://www.opentopodata.org/datasets/eudem/", "Copernicus EU-DEM v1.1")
    if provider != "opentopodata":
        source, dataset = SOURCE, "Copernicus DEM GLO-90 (2021)"
    data = {"source": source, "dataset": dataset,
            "origin": origin, "step": (dy, dx), "size": (size, size), "step_km": step_km,
            "elevation_m": elevation}
    Terrain(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        stage = Path(temp) / path.name
        stage.write_text(json.dumps(data, separators=(",", ":"), allow_nan=False), encoding="utf-8")
        stage.replace(path)
    return data
