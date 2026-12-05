"""Buildings and trees around a device: a cached clutter grid and the street-level loss it implies.

The radio model is fitted on links between repeaters, which mostly sit on roofs, above the
buildings around them. A device lower down loses the last hop over the roofs into its street:
the rooftop-to-street diffraction of COST 231 Walfisch-Ikegami (ITU-R P.1411 uses the same term),

    L_rts = -8.2 - 10 log10(w) + 10 log10(f_MHz) + 20 log10(h_roof - h_device)   [dB, >= 0],

with w the street width. The grid gives, per cell, the share of the ground covered by obstacles
at least 3 m tall (buildings and trees, from a LiDAR surface model minus the terrain model) and
their mean height. A cell counts as fully built from COVER_FULL; below that the loss scales with
the cover, so a park or a field keeps little of it.

Coverage does not take L_rts as an absolute: the device offsets (a handheld in the street -20 dB
against an average node, at a window -10 dB) already describe a typical place. The grid only
moves a place around that typical value: offset = base - (L_rts(here) - mean L_rts), the mean
taken over the region's cells weighted by their cover (where people live), at most 15 dB worse
and 6 dB better. Dense, tall blocks get worse than the base, low-rise streets and open ground
better, and a region without data, or a cell without data, keeps the base offset. An antenna on
the roof is above its neighbours by definition, as the repeaters are: the grid leaves it alone.

The grid is built once from a public coverage service (``fetch``) and cached as JSON, like the
terrain grid; heights and cover travel as one byte per cell, base64, so the dashboard's JavaScript
port reads the same numbers.
"""
from __future__ import annotations

import base64
import json
import math
import struct
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .geo import haversine_km

SOURCE = "https://www.vlaanderen.be/datavindplaats/catalogus/wcs-digitaal-hoogtemodel-vlaanderen"
DATASET = "Digitaal Hoogtemodel Vlaanderen II, DSM - DTM, 1 m LiDAR (Flanders and Brussels)"
ENDPOINT = "https://geo.api.vlaanderen.be/dhmv/wcs"
COVERAGES = ("DHMVII_DSM_1m", "DHMVII_DTM_1m")
NODATA = 255                 # cell byte without data
HEIGHT_UNIT_M = 0.25         # height byte unit: 0..254 -> 0..63.5 m
COVER_UNIT = 1 / 250         # cover byte unit: 0..250 -> 0..1
OBSTACLE_M = 3.0             # a sample this far above the terrain is an obstacle
MIN_VALID = 0.5              # a cell needs this share of valid samples
COVER_FULL = 0.35            # cover from which a cell counts as fully built
STREET_W_M = 15.0            # street width in L_rts
MAX_LOSS_DB = 35.0
MAX_LOSS_DB_SHIFT = 15.0     # a place loses at most this much against the base offset,
MAX_GAIN_DB_SHIFT = 6.0      # and gains at most this much: on open ground a low antenna still
                             # lacks the height gain that L_rts does not describe
MHZ = 869.6


def rts_constant(mhz: float = MHZ, street_w_m: float = STREET_W_M) -> float:
    """The part of L_rts that does not depend on heights."""
    return -8.2 - 10 * math.log10(street_w_m) + 10 * math.log10(mhz)


def street_loss(height_m: float, cover: float, device_m: float, k_db: float) -> float:
    """L_rts for a device at ``device_m`` among obstacles ``height_m`` tall covering ``cover``."""
    above = height_m - device_m
    if above <= 0 or cover <= 0:
        return 0.0
    return min(1.0, cover / COVER_FULL) * min(MAX_LOSS_DB, max(0.0, k_db + 20 * math.log10(above)))


class Clutter:
    """``data``: origin [lat, lon] of the centre of the south-west cell, step [dlat, dlon], size
    [cols, rows], and the bytes ``height`` and ``cover`` (base64, rows south to north)."""

    def __init__(self, data: dict):
        self.data = data
        self.lat, self.lon = data["origin"]
        self.dlat, self.dlon = data["step"]
        self.cols, self.rows = data["size"]
        self.height = base64.b64decode(data["height"])
        self.cover = base64.b64decode(data["cover"])
        self.k_db = rts_constant(data.get("mhz", MHZ))
        if (min(self.cols, self.rows) < 1 or min(self.dlat, self.dlon) <= 0
                or len(self.height) != self.cols * self.rows or len(self.cover) != self.cols * self.rows):
            raise ValueError("Invalid clutter grid")

    @classmethod
    def load(cls, path, center=None):
        grid = cls(json.loads(Path(path).read_text(encoding="utf-8")))
        if center is not None and grid.at(*center) is None:
            raise ValueError("Cached clutter grid does not cover the configured region centre")
        return grid

    def index(self, lat: float, lon: float) -> int | None:
        i, j = round((lon - self.lon) / self.dlon), round((lat - self.lat) / self.dlat)
        if not (0 <= i < self.cols and 0 <= j < self.rows):
            return None
        return j * self.cols + i

    def at(self, lat: float, lon: float):
        """(mean obstacle height in m, cover share) of the cell, or None without data."""
        k = self.index(lat, lon)
        if k is None or self.height[k] == NODATA or self.cover[k] == NODATA:
            return None
        return self.height[k] * HEIGHT_UNIT_M, self.cover[k] / 250

    def loss(self, lat: float, lon: float, device_m: float) -> float | None:
        cell = self.at(lat, lon)
        return None if cell is None else street_loss(cell[0], cell[1], device_m, self.k_db)

    def reference(self, center, radius_km: float, heights: dict) -> dict:
        """Mean L_rts per device over the cells within ``radius_km``, weighted by cover."""
        sums = {k: 0.0 for k in heights}
        weight = 0.0
        for j in range(self.rows):
            lat = self.lat + j * self.dlat
            for i in range(self.cols):
                lon = self.lon + i * self.dlon
                k = j * self.cols + i
                if self.height[k] == NODATA or self.cover[k] == NODATA or self.cover[k] == 0:
                    continue
                if haversine_km(center[0], center[1], lat, lon) > radius_km:
                    continue
                h, f = self.height[k] * HEIGHT_UNIT_M, self.cover[k] / 250
                weight += f
                for name, hd in heights.items():
                    sums[name] += f * street_loss(h, f, hd, self.k_db)
        return {k: round(v / weight, 3) for k, v in sums.items()} if weight else {k: 0.0 for k in heights}

    def shift(self, lat: float, lon: float, device_m: float, ref_db: float) -> float:
        """dB added to the device's base offset here: the typical street loss minus this one's."""
        loss = self.loss(lat, lon, device_m)
        if loss is None:
            return 0.0
        return max(-MAX_LOSS_DB_SHIFT, min(MAX_GAIN_DB_SHIFT, ref_db - loss))

    def stats(self) -> dict:
        valid = [k for k in range(len(self.height)) if self.height[k] != NODATA and self.cover[k] != NODATA]
        return {"cells": len(self.height), "valid": len(valid)}


# ------------------------------------------------------------------- GeoTIFF reader
def read_tiff(raw: bytes):
    """(width, height, values, nodata) of a little-endian, uncompressed, float32 GeoTIFF, as the
    WCS returns it; strips or tiles."""
    if raw[:4] != b"II*\x00":
        raise ValueError("not a little-endian TIFF: " + raw[:120].decode("latin-1", "replace"))
    ifd = struct.unpack_from("<I", raw, 4)[0]
    tags = {}
    for k in range(struct.unpack_from("<H", raw, ifd)[0]):
        tag, typ, cnt, val = struct.unpack_from("<HHII", raw, ifd + 2 + 12 * k)
        tags[tag] = (typ, cnt, val)

    def ints(tag):
        typ, cnt, val = tags[tag]
        size = 2 if typ == 3 else 4
        if cnt * size <= 4:
            return list(struct.unpack_from("<%d%s" % (cnt, "H" if typ == 3 else "I"), struct.pack("<I", val)))
        return list(struct.unpack_from("<%d%s" % (cnt, "H" if typ == 3 else "I"), raw, val))

    w, h = ints(256)[0], ints(257)[0]
    if ints(259)[0] != 1 or ints(258)[0] != 32 or tags.get(339, (3, 1, 3))[2] != 3:
        raise ValueError("only uncompressed float32 GeoTIFF is supported")
    nodata = None
    if 42113 in tags:
        typ, cnt, val = tags[42113]
        text = (struct.pack("<I", val)[:cnt] if cnt <= 4 else raw[val:val + cnt]).rstrip(b"\x00")
        nodata = float(text) if text else None
    if 324 in tags:
        tw, th, offs = ints(322)[0], ints(323)[0], ints(324)
    else:
        tw, th, offs = w, ints(278)[0] if 278 in tags else h, ints(273)
    across = -(-w // tw)
    out = [0.0] * (w * h)
    for n, off in enumerate(offs):
        r0, c0 = (n // across) * th, (n % across) * tw
        block = struct.unpack_from("<%df" % (tw * th), raw, off) if 324 in tags else \
            struct.unpack_from("<%df" % (tw * min(th, h - r0)), raw, off)
        for r in range(min(th, h - r0)):
            row = block[r * tw:r * tw + min(tw, w - c0)]
            out[(r0 + r) * w + c0:(r0 + r) * w + c0 + len(row)] = row
    return w, h, out, nodata


# ---------------------------------------------------------------------- builder
def _coverage(coverage: str, bbox, width: int, height: int) -> bytes:
    """One GetCoverage (WCS 1.0: the only version this service reprojects to WGS84)."""
    url = ENDPOINT + "?" + urlencode({
        "service": "WCS", "version": "1.0.0", "request": "GetCoverage", "COVERAGE": coverage,
        "CRS": "EPSG:4326", "RESPONSE_CRS": "EPSG:4326", "BBOX": ",".join(f"{v:.7f}" for v in bbox),
        "WIDTH": width, "HEIGHT": height, "FORMAT": "GeoTIFF", "INTERPOLATION": "nearest neighbor"})
    for attempt in range(4):
        try:
            with urlopen(Request(url, headers={"User-Agent": "meshinsight-clutter"}), timeout=90) as r:
                return r.read()
        except HTTPError as exc:
            if attempt == 3 or exc.code not in (429, 500, 502, 503, 504):
                raise
        except (URLError, TimeoutError):
            if attempt == 3:
                raise
        time.sleep(2 ** attempt)
    raise RuntimeError("unreachable")


def cell_stats(dsm, dtm, nodata=None):
    """(height byte, cover byte) of one cell from its paired surface and terrain samples."""
    tall, total, valid = 0.0, 0, 0
    n = 0
    for s, t in zip(dsm, dtm):
        n += 1
        if s is None or t is None or s == nodata or t == nodata or not (-100 < s < 1000 and -100 < t < 1000):
            continue
        valid += 1
        above = s - t
        if above >= OBSTACLE_M:
            total += 1
            tall += above
    if not n or valid < MIN_VALID * n:
        return NODATA, NODATA
    cover = total / valid
    height = tall / total if total else 0.0
    return min(254, round(height / HEIGHT_UNIT_M)), min(250, round(cover / COVER_UNIT))


def fetch(path, center, radius_km: float, step_m: float = 200.0, sample_m: float = 5.0, tile_cells: int = 10,
          workers: int = 4, log=None, coverage=_coverage) -> dict:
    """Build and cache the clutter grid over a disc: one cell every ``step_m``, from surface and
    terrain samples every ``sample_m`` (nearest neighbour on the 1 m LiDAR rasters)."""
    if not (step_m > 0 and sample_m > 0 and radius_km > 0) or step_m % sample_m:
        raise ValueError("clutter grid needs positive sizes, the step a multiple of the sample")
    lat0, lon0 = center
    ky, kx = 111_195.0, 111_195.0 * math.cos(math.radians(lat0))
    dlat, dlon = step_m / ky, step_m / kx
    rings = math.ceil(radius_km * 1000 / step_m)
    size = 2 * rings + 1
    if size * size > 400_000:
        raise ValueError("clutter grid exceeds 400,000 cells: increase its step or reduce its radius")
    origin = (lat0 - rings * dlat, lon0 - rings * dlon)
    per = int(step_m // sample_m)
    height = bytearray([NODATA]) * (size * size)
    cover = bytearray([NODATA]) * (size * size)
    tiles = []
    for tj in range(0, size, tile_cells):
        for ti in range(0, size, tile_cells):
            nj, ni = min(tile_cells, size - tj), min(tile_cells, size - ti)
            # skip tiles whose nearest cell lies outside the disc
            dy = max(tj - rings, 0, rings - (tj + nj - 1))
            dx = max(ti - rings, 0, rings - (ti + ni - 1))
            if math.hypot(dx, dy) * step_m > radius_km * 1000 + step_m:
                continue
            tiles.append((tj, ti, nj, ni))

    def work(tile):
        tj, ti, nj, ni = tile
        south, west = origin[0] + (tj - 0.5) * dlat, origin[1] + (ti - 0.5) * dlon
        bbox = (west, south, west + ni * dlon, south + nj * dlat)
        w, h = ni * per, nj * per
        rasters = []
        for name in COVERAGES:
            rw, rh, values, nodata = read_tiff(coverage(name, bbox, w, h))
            if (rw, rh) != (w, h):
                raise ValueError(f"{name}: expected {w}x{h} samples, got {rw}x{rh}")
            rasters.append((values, nodata))
        (dsm, nd_s), (dtm, nd_t) = rasters
        out = []
        for cj in range(nj):
            for ci in range(ni):
                rows = range((nj - 1 - cj) * per, (nj - cj) * per)          # raster rows run north to south
                idx = [r * w + c for r in rows for c in range(ci * per, (ci + 1) * per)]
                s = [None if dsm[k] == nd_s else dsm[k] for k in idx]
                t = [None if dtm[k] == nd_t else dtm[k] for k in idx]
                out.append(((tj + cj) * size + ti + ci, *cell_stats(s, t)))
        return out

    done = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for cells in pool.map(work, tiles):
            for k, hb, cb in cells:
                height[k], cover[k] = hb, cb
            done += 1
            if log and (done % 20 == 0 or done == len(tiles)):
                log(f"clutter: {done}/{len(tiles)} tiles")
    data = {"source": SOURCE, "dataset": DATASET, "origin": [round(origin[0], 7), round(origin[1], 7)],
            "step": [dlat, dlon], "size": [size, size], "step_m": step_m, "sample_m": sample_m,
            "obstacle_m": OBSTACLE_M, "mhz": MHZ,
            "height": base64.b64encode(bytes(height)).decode("ascii"),
            "cover": base64.b64encode(bytes(cover)).decode("ascii")}
    Clutter(data)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        stage = Path(temp) / path.name
        stage.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        stage.replace(path)
    return data
