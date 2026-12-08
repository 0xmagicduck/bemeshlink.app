"""Belgium-wide landscape grid: ground elevation, obstacle height and cover from regional LiDAR.

One cell every 250 m over Belgium and its borders (49.45-51.55 N, 2.50-6.45 E), three numbers per
cell, as clutter.py and terrain.py read them:

* **ground**: mean terrain elevation (m), from the LiDAR terrain models where they exist, from
  Copernicus EU-DEM v1.1 (1 km lattice, Open Topo Data) elsewhere (the sea, France, the
  Netherlands, Germany, Luxembourg) and in the rare cells the LiDAR leaves empty;
* **height** and **cover**: mean height of the obstacles at least 3 m tall (buildings, trees) and
  the share of the ground they cover, from the surface model minus the terrain model, exactly as
  clutter.cell_stats computes them for the Brussels grid.

Two public services, sampled on the same lattice positions inside each cell:

* Flanders and Brussels: Digitaal Hoogtemodel Vlaanderen II (1 m DSM and DTM, WCS), 10 x 10
  samples per cell (every 25 m);
* Wallonia: SPW LiDAR 2021-2022 (0.5 m MNS and MNT). The service publishes no coverage service,
  only an ArcGIS map service whose identify operation returns raw values for a multipoint, the
  list ending at the first point without data, at about 250 points a second whatever the number
  of requests in flight. 3 x 3 samples per cell (every 83 m) keep the build to about six hours at
  four requests. The cover of a cell is then known to about +-0.17 (binomial, 9 samples): enough
  for street losses and path averages, and the learned layer sees the same lattice everywhere
  in Wallonia.

``build`` checkpoints every tile under a work folder and resumes where it stopped; the result is
a gzip JSON (``belgium-landscape.json.gz``, a few MB). ``crop`` cuts a region out of it, coarsened
when needed so that a report stays small, in the formats Terrain and Clutter already read.
"""
from __future__ import annotations

import base64
import gzip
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

from . import clutter as CL

HERE = Path(__file__).parent
DEFAULT_PATH = HERE / "belgium-landscape.json.gz"
STEP_M = 250.0
BBOX = (49.45, 2.50, 51.55, 6.45)          # south, west, north, east
LAT0 = 50.5                                 # latitude of the metric scale of the lattice
M_PER_DEG = 111_195.0
GROUND_UNIT_M = 0.1                         # ground int16 unit
GROUND_NODATA = -32768
TILE = 40                                   # cells per tile side (10 km)
VL_SAMPLES = 10                             # samples per cell side, Flanders and Brussels
WAL_SAMPLES = 3                             # samples per cell side, Wallonia
WAL_BATCH = 500                             # points per identify request
WAL_URL = "https://geoservices.wallonie.be/arcgis/rest/services/RELIEF/{}/MapServer/identify"
WAL_LAYERS = ("WALLONIE_MNS_2021_2022", "WALLONIE_MNT_2021_2022")
BASE_KM = 1.0                               # Copernicus base lattice
# Open Topo Data's public API takes 100 points a call, a call a second and 1,000 calls a day: the
# 66,000 base points fit in 11 minutes. Open-Meteo (GLO-90) answered 429 after the first batch
# (2026-12-07), which had left the first build without a base.
BASE_PROVIDER, BASE_PAUSE_S = "opentopodata", 1.05
BASE_NAME = "Copernicus EU-DEM v1.1"
SOURCES = [CL.SOURCE, "https://geoportail.wallonie.be/catalogue/5a4c28fe-d30c-493e-861e-a80ebc703b64.html",
           "https://www.opentopodata.org/datasets/eudem/"]
DATASET = ("Digitaal Hoogtemodel Vlaanderen II (DSM, DTM 1 m), SPW Relief de la Wallonie LiDAR 2021-2022 "
           "(MNS, MNT 0,5 m), Copernicus EU-DEM v1.1 outside the LiDAR")
FLANDERS = ("be-bru", "be-van", "be-vbr", "be-vov", "be-vwv", "be-vli")
WALLONIA = ("be-wbr", "be-wht", "be-wlg", "be-wlx", "be-wna")
UA = {"User-Agent": "meshinsight-landscape"}


# --------------------------------------------------------------------------- lattice
class Lattice:
    """Cell (i, j): centre at origin + (j dlat, i dlon), rows south to north."""

    def __init__(self, step_m: float = STEP_M, bbox=BBOX):
        self.step_m = step_m
        self.dlat = step_m / M_PER_DEG
        self.dlon = step_m / (M_PER_DEG * math.cos(math.radians(LAT0)))
        s, w, n, e = bbox
        self.lat0, self.lon0 = s + self.dlat / 2, w + self.dlon / 2
        self.cols = math.ceil((e - w) / self.dlon)
        self.rows = math.ceil((n - s) / self.dlat)

    def centre(self, i, j):
        return self.lat0 + j * self.dlat, self.lon0 + i * self.dlon


def _features():
    data = json.loads((HERE / "belgium-boundaries.json").read_text(encoding="utf-8"))
    return {f["id"]: [ring for poly in f["geometry"]["coordinates"] for ring in poly] for f in data["features"]}


class Scan:
    """Even-odd scanline of the Belgian provinces: ``intervals(lat)`` -> [(lon_in, lon_out, code)]."""

    def __init__(self, bucket_deg: float = 0.01):
        self.bucket = bucket_deg
        self.edges: dict[int, list] = {}
        for code, rings in _features().items():
            for ring in rings:
                for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
                    if y1 == y2:
                        continue
                    lo, hi = min(y1, y2), max(y1, y2)
                    for b in range(int(lo // bucket_deg), int(hi // bucket_deg) + 1):
                        self.edges.setdefault(b, []).append((code, x1, y1, x2, y2))

    def intervals(self, lat: float):
        xs: dict[str, list] = {}
        for code, x1, y1, x2, y2 in self.edges.get(int(lat // self.bucket), ()):
            if (y1 > lat) != (y2 > lat):
                xs.setdefault(code, []).append(x1 + (lat - y1) * (x2 - x1) / (y2 - y1))
        out = []
        for code, v in xs.items():
            v.sort()
            out += [(v[k], v[k + 1], code) for k in range(0, len(v) - 1, 2)]
        return out

    @staticmethod
    def at(intervals, lon):
        for a, b, code in intervals:
            if a <= lon <= b:
                return code
        return None


# --------------------------------------------------------------------------- sources
def _get(url: str, data: bytes | None = None, timeout: float = 120.0) -> bytes:
    for attempt in range(6):
        try:
            with urlopen(Request(url, data=data, headers=UA), timeout=timeout) as r:
                return r.read()
        except HTTPError as exc:
            if attempt == 5 or exc.code not in (429, 500, 502, 503, 504):
                raise
        except (URLError, TimeoutError, ConnectionError):
            if attempt == 5:
                raise
        time.sleep(min(60, 2 ** attempt))
    raise RuntimeError("unreachable")


def wal_identify(layer: str, points: list) -> list:
    """Raw values at ``points`` [(lat, lon)]: None where the raster has no data. The service stops
    its answer at the first point without data; the rest is asked again after it."""
    out: list = []
    rest = list(points)
    while rest:
        g = {"points": [[round(lon, 7), round(lat, 7)] for lat, lon in rest], "spatialReference": {"wkid": 4326}}
        q = {"geometry": json.dumps(g, separators=(",", ":")), "geometryType": "esriGeometryMultipoint", "sr": 4326,
             "layers": "all:0", "tolerance": 0, "mapExtent": f"{BBOX[1]},{BBOX[0]},{BBOX[3]},{BBOX[2]}",
             "imageDisplay": "1000,1000,96", "returnGeometry": "false", "f": "json"}
        d = json.loads(_get(WAL_URL.format(layer), urlencode(q).encode()))
        if "error" in d:
            raise ValueError(f"{layer}: {d['error']}")
        vals = []
        for r in d.get("results", ()):
            v = (r.get("attributes") or {}).get("Stretch.Pixel Value")
            try:
                v = float(v)
            except (TypeError, ValueError):
                v = None
            vals.append(v if v is not None and math.isfinite(v) else None)
        vals = vals[:len(rest)]
        out += vals
        if len(vals) < len(rest):
            out.append(None)
            rest = rest[len(vals) + 1:]
        else:
            rest = []
    return out


def _cell(dsm, dtm):
    hb, cb = CL.cell_stats(dsm, dtm)
    t = [v for s, v in zip(dsm, dtm) if v is not None and -100 < v < 1000]
    g = round(sum(t) / len(t) / GROUND_UNIT_M) if t and len(t) >= CL.MIN_VALID * len(dtm) else GROUND_NODATA
    return g, hb, cb


# --------------------------------------------------------------------------- builder
def build(path=DEFAULT_PATH, work=None, *, step_m: float = STEP_M, workers: int = 4, log=print,
          only=None, wcs=CL._coverage, identify=wal_identify, base_batch=None) -> dict:
    """Build (or resume) the grid. ``work`` keeps one checkpoint file per tile; ``only`` limits the
    build to tiles whose (ti, tj) it contains (tests, partial runs)."""
    L = Lattice(step_m)
    work = Path(work or Path(path).with_suffix(".work"))
    work.mkdir(parents=True, exist_ok=True)
    scan = Scan()
    rows_iv = [scan.intervals(L.centre(0, j)[0]) for j in range(L.rows)]
    region = bytearray(L.cols * L.rows)             # 0 none, 1 Flanders/Brussels, 2 Wallonia
    for j in range(L.rows):
        iv = rows_iv[j]
        if not iv:
            continue
        for i in range(L.cols):
            code = Scan.at(iv, L.centre(i, j)[1])
            if code:
                region[j * L.cols + i] = 1 if code in FLANDERS else 2 if code in WALLONIA else 0
    tiles = []
    for tj in range(0, L.rows, TILE):
        for ti in range(0, L.cols, TILE):
            if only is not None and (ti // TILE, tj // TILE) not in only:
                continue
            nj, ni = min(TILE, L.rows - tj), min(TILE, L.cols - ti)
            # a one-cell margin: border cells take whichever source covers them
            kinds = {region[j * L.cols + i] for j in range(max(0, tj - 1), min(L.rows, tj + nj + 1))
                     for i in range(max(0, ti - 1), min(L.cols, ti + ni + 1))}
            if kinds & {1, 2}:
                tiles.append((ti, tj, ni, nj, 1 in kinds, 2 in kinds))
    log(f"landscape: {L.cols} x {L.rows} cells, {len(tiles)} tiles "
        f"({sum(t[4] for t in tiles)} Flanders/Brussels, {sum(t[5] for t in tiles)} Wallonia)")

    def vl_tile(t):
        ti, tj, ni, nj, _, _ = t
        f = work / f"vl_{ti}_{tj}.json"
        if f.exists():
            return
        per = VL_SAMPLES
        south, west = L.lat0 + (tj - 0.5) * L.dlat, L.lon0 + (ti - 0.5) * L.dlon
        bbox = (west, south, west + ni * L.dlon, south + nj * L.dlat)
        w, h = ni * per, nj * per
        rasters = []
        for name in CL.COVERAGES:
            rw, rh, values, nodata = CL.read_tiff(wcs(name, bbox, w, h))
            if (rw, rh) != (w, h):
                raise ValueError(f"{name}: expected {w}x{h} samples, got {rw}x{rh}")
            rasters.append([None if v == nodata or v != v else v for v in values])
        dsm, dtm = rasters
        cells = []
        for cj in range(nj):
            for ci in range(ni):
                rr = range((nj - 1 - cj) * per, (nj - cj) * per)
                idx = [r * w + c for r in rr for c in range(ci * per, (ci + 1) * per)]
                g, hb, cb = _cell([dsm[k] for k in idx], [dtm[k] for k in idx])
                if g != GROUND_NODATA or hb != CL.NODATA:
                    cells.append([(tj + cj) * L.cols + ti + ci, g, hb, cb])
        f.write_text(json.dumps(cells, separators=(",", ":")))

    def wal_tile(t):
        ti, tj, ni, nj, _, _ = t
        f = work / f"wal_{ti}_{tj}.json"
        if f.exists():
            return
        per = WAL_SAMPLES
        pts, owner = [], []
        for cj in range(nj):
            j = tj + cj
            for a in range(per):
                lat = L.centre(0, j)[0] + ((a + 0.5) / per - 0.5) * L.dlat
                iv = scan.intervals(lat)
                for ci in range(ni):
                    i = ti + ci
                    for b in range(per):
                        lon = L.centre(i, 0)[1] + ((b + 0.5) / per - 0.5) * L.dlon
                        if Scan.at(iv, lon) in WALLONIA:
                            pts.append((lat, lon))
                            owner.append(j * L.cols + i)
        # batches of nearby points (5 x 5 cells) read fewer raster blocks on the server
        order = sorted(range(len(pts)), key=lambda q: ((owner[q] // L.cols - tj) // 5, (owner[q] % L.cols - ti) // 5, q))
        pts, owner = [pts[q] for q in order], [owner[q] for q in order]
        vals = {}
        for layer in WAL_LAYERS:
            got = []
            for s in range(0, len(pts), WAL_BATCH):
                got += identify(layer, pts[s:s + WAL_BATCH])
            vals[layer] = got
        by_cell: dict[int, tuple[list, list]] = {}
        for k, cell in enumerate(owner):
            a, b = by_cell.setdefault(cell, ([], []))
            a.append(vals[WAL_LAYERS[0]][k])
            b.append(vals[WAL_LAYERS[1]][k])
        cells = []
        for cell, (dsm, dtm) in by_cell.items():
            # a cell cut by the border keeps its samples inside Wallonia only, and needs 4 of them
            if len(dsm) < min(4, WAL_SAMPLES * WAL_SAMPLES):
                continue
            g, hb, cb = _cell(dsm, dtm)
            if g != GROUND_NODATA or hb != CL.NODATA:
                cells.append([cell, g, hb, cb])
        f.write_text(json.dumps(cells, separators=(",", ":")))

    jobs = [(vl_tile, t) for t in tiles if t[4]] + [(wal_tile, t) for t in tiles if t[5]]
    done = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for _ in pool.map(lambda job: job[0](job[1]), jobs):
            done += 1
            if done % 10 == 0 or done == len(jobs):
                log(f"landscape: {done}/{len(jobs)} tiles")

    base = _base(work, L, base_batch, log)
    ground = [GROUND_NODATA] * (L.cols * L.rows)
    height = bytearray([CL.NODATA]) * (L.cols * L.rows)
    cover = bytearray([CL.NODATA]) * (L.cols * L.rows)
    vl_valid = set()
    for kind in ("vl", "wal"):                      # Flanders first: a border cell keeps its WCS samples
        for f in sorted(work.glob(f"{kind}_*.json")):
            for k, g, hb, cb in json.loads(f.read_text()):
                if kind == "wal" and k in vl_valid:
                    continue
                if hb != CL.NODATA:
                    height[k], cover[k] = hb, cb
                    if kind == "vl":
                        vl_valid.add(k)
                if g != GROUND_NODATA:
                    ground[k] = g
    lidar = sum(1 for g in ground if g != GROUND_NODATA)
    for j in range(L.rows):
        for i in range(L.cols):
            k = j * L.cols + i
            if ground[k] == GROUND_NODATA:
                ground[k] = round(base(*L.centre(i, j)) / GROUND_UNIT_M)
    data = {"source": SOURCES, "dataset": DATASET, "base": BASE_NAME, "origin": [round(L.lat0, 7), round(L.lon0, 7)],
            "step": [L.dlat, L.dlon], "size": [L.cols, L.rows], "step_m": step_m, "obstacle_m": CL.OBSTACLE_M,
            "mhz": CL.MHZ, "built": int(time.time()), "lidar_cells": lidar,
            "ground_dm": base64.b64encode(struct.pack(f"<{len(ground)}h", *ground)).decode("ascii"),
            "height": base64.b64encode(bytes(height)).decode("ascii"),
            "cover": base64.b64encode(bytes(cover)).decode("ascii")}
    path = Path(path)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        stage = Path(tmp) / path.name
        with gzip.open(stage, "wt", encoding="utf-8", compresslevel=9) as fh:
            json.dump(data, fh, separators=(",", ":"))
        stage.replace(path)
    log(f"landscape: {lidar} LiDAR cells, {sum(1 for h in height if h != CL.NODATA)} with obstacles data → {path}")
    return data


def _base(work: Path, L: Lattice, batch, log):
    """Copernicus EU-DEM on a 1 km lattice over the whole box, bilinear: the ground outside the
    LiDAR. Cached in the work folder."""
    from . import terrain as TR
    f = work / "base.json"
    dy, dx = BASE_KM * 1000 / M_PER_DEG, BASE_KM * 1000 / (M_PER_DEG * math.cos(math.radians(LAT0)))
    s, w, n, e = BBOX
    rows, cols = math.ceil((n - s) / dy) + 1, math.ceil((e - w) / dx) + 1
    if f.exists():
        z = json.loads(f.read_text())
    else:
        pts = [(s + j * dy, w + i * dx) for j in range(rows) for i in range(cols)]
        z = []
        for k in range(0, len(pts), 100):
            z += batch(pts[k:k + 100]) if batch else TR._elevation_batch(pts[k:k + 100], BASE_PROVIDER)
            if not batch:
                time.sleep(BASE_PAUSE_S)
            if log and k % 10_000 == 0:
                log(f"landscape: base {k}/{len(pts)}")
        z = [float(v) if v is not None else 0.0 for v in z]
        f.write_text(json.dumps(z))

    def at(lat, lon):
        x, y = (lon - w) / dx, (lat - s) / dy
        i, j = max(0, min(int(x), cols - 2)), max(0, min(int(y), rows - 2))
        a, b = min(1.0, max(0.0, x - i)), min(1.0, max(0.0, y - j))
        k = j * cols + i
        return (1 - b) * ((1 - a) * z[k] + a * z[k + 1]) + b * ((1 - a) * z[k + cols] + a * z[k + cols + 1])
    return at


# --------------------------------------------------------------------------- reading
class Landscape:
    """The built grid, decoded: ``ground`` (m, list), ``height`` and ``cover`` bytes."""

    def __init__(self, data: dict):
        self.data = data
        # the elevation model outside the LiDAR: named by the build since 2.24.1, before that
        # GLO-90 unless the grid lists Open Topo Data among its sources
        self.base = data.get("base") or ("Copernicus EU-DEM v1.1" if any("opentopodata" in s for s in data.get("source", ()))
                                         else "Copernicus DEM GLO-90")
        self.lat, self.lon = data["origin"]
        self.dlat, self.dlon = data["step"]
        self.cols, self.rows = data["size"]
        raw = base64.b64decode(data["ground_dm"])
        self.ground = struct.unpack(f"<{self.cols * self.rows}h", raw)
        self.height = base64.b64decode(data["height"])
        self.cover = base64.b64decode(data["cover"])

    @classmethod
    def load(cls, path=DEFAULT_PATH) -> "Landscape":
        p = Path(path)
        opener = gzip.open if p.suffix == ".gz" else open
        with opener(p, "rt", encoding="utf-8") as fh:
            return cls(json.load(fh))

    def covers(self, lat: float, lon: float) -> bool:
        i, j = round((lon - self.lon) / self.dlon), round((lat - self.lat) / self.dlat)
        return 0 <= i < self.cols and 0 <= j < self.rows

    def crop(self, center, radius_km: float, *, max_cells: int = 160_000, terrain_step_m: float = 500.0,
             max_points: int = 40_000) -> tuple[dict, dict]:
        """(terrain data, clutter data) over the square around ``center`` (Terrain and Clutter
        formats), coarsened by whole cells so the clutter keeps at most ``max_cells`` cells and the
        terrain at most ``max_points`` points."""
        lat0, lon0 = center
        half_j = math.ceil(radius_km * 1000 / (self.dlat * M_PER_DEG))
        half_i = math.ceil(radius_km * 1000 / (self.dlon * M_PER_DEG * math.cos(math.radians(LAT0))))
        cj, ci = round((lat0 - self.lat) / self.dlat), round((lon0 - self.lon) / self.dlon)
        j0, j1 = max(0, cj - half_j), min(self.rows, cj + half_j + 1)
        i0, i1 = max(0, ci - half_i), min(self.cols, ci + half_i + 1)
        if j1 - j0 < 2 or i1 - i0 < 2:
            raise ValueError("region outside the landscape grid")
        step_m = self.data["step_m"]

        def block(k):
            return [(j, i) for j in range(j0, j1 - (j1 - j0) % k, k) for i in range(i0, i1 - (i1 - i0) % k, k)]

        # clutter: k x k cells, cover averaged over valid cells, height weighted by cover
        k = 1
        while ((j1 - j0) // k) * ((i1 - i0) // k) > max_cells:
            k += 1
        nj, ni = (j1 - j0) // k, (i1 - i0) // k
        hgt, cov = bytearray(nj * ni), bytearray(nj * ni)
        for bj in range(nj):
            for bi in range(ni):
                hs = ws = cs = 0.0
                valid = 0
                for j in range(j0 + bj * k, j0 + (bj + 1) * k):
                    for i in range(i0 + bi * k, i0 + (bi + 1) * k):
                        q = j * self.cols + i
                        if self.height[q] == CL.NODATA or self.cover[q] == CL.NODATA:
                            continue
                        valid += 1
                        c = self.cover[q]
                        cs += c
                        hs += c * self.height[q]
                        ws += c
                o = bj * ni + bi
                if valid * 2 < k * k:
                    hgt[o] = cov[o] = CL.NODATA
                else:
                    cov[o] = round(cs / valid)
                    hgt[o] = round(hs / ws) if ws else 0
        off = (k - 1) / 2
        clutter = {"source": self.data["source"], "dataset": self.data["dataset"],
                   "origin": [round(self.lat + (j0 + off) * self.dlat, 7), round(self.lon + (i0 + off) * self.dlon, 7)],
                   "step": [self.dlat * k, self.dlon * k], "size": [ni, nj], "step_m": step_m * k,
                   "obstacle_m": self.data.get("obstacle_m", CL.OBSTACLE_M), "mhz": self.data.get("mhz", CL.MHZ),
                   "height": base64.b64encode(bytes(hgt)).decode("ascii"),
                   "cover": base64.b64encode(bytes(cov)).decode("ascii")}
        # terrain: mean ground over t x t cells
        t = max(1, round(terrain_step_m / step_m))
        while ((j1 - j0) // t) * ((i1 - i0) // t) > max_points:
            t += 1
        tj, tn = (j1 - j0) // t, (i1 - i0) // t
        elev = []
        for bj in range(tj):
            for bi in range(tn):
                s = 0
                for j in range(j0 + bj * t, j0 + (bj + 1) * t):
                    row = j * self.cols
                    for i in range(i0 + bi * t, i0 + (bi + 1) * t):
                        s += self.ground[row + i]
                elev.append(round(s * GROUND_UNIT_M / (t * t), 1))
        off = (t - 1) / 2
        terrain = {"source": f"LiDAR (DHMV II, SPW 2021-2022) + {self.base}", "dataset": "Belgian landscape grid",
                   "origin": [self.lat + (j0 + off) * self.dlat, self.lon + (i0 + off) * self.dlon],
                   "step": [self.dlat * t, self.dlon * t], "size": [tn, tj], "step_km": step_m * t / 1000,
                   "elevation_m": elev}
        return terrain, clutter


    def full(self, terrain_step_m: float = 500.0) -> tuple[dict, dict]:
        """(terrain, clutter) data over the whole grid: the clutter as built, the ground averaged
        over ``terrain_step_m`` blocks (diffraction samples every half step, as with a regional grid)."""
        lat = self.lat + (self.rows - 1) * self.dlat / 2
        lon = self.lon + (self.cols - 1) * self.dlon / 2
        r = max(self.rows * self.dlat * M_PER_DEG, self.cols * self.dlon * M_PER_DEG * math.cos(math.radians(LAT0))) / 2000
        return self.crop((lat, lon), r + 1, max_cells=self.cols * self.rows, terrain_step_m=terrain_step_m,
                         max_points=self.cols * self.rows)


_CACHE: dict = {}


def grids(path=DEFAULT_PATH, center=None, radius_km: float | None = None, *, terrain_margin_km: float = 10.0,
          clutter_margin_km: float = 2.0, terrain_step_m: float = 500.0, max_samples: int | None = None):
    """(full Terrain, full Clutter, regional Terrain, regional Clutter) from the landscape file, or
    None when it is missing or does not cover ``center``. Loaded once per process and file
    version: the history backfill builds an Analyzer per day. ``terrain_step_m`` and
    ``max_samples`` set the full terrain's resolution and profile length (the radio links,
    the learned layer and, with an array backend, the coverage map read it)."""
    from .terrain import Terrain
    p = Path(path)
    try:
        key = (str(p.resolve()), p.stat().st_mtime, terrain_step_m, max_samples)
    except OSError:
        return None
    hit = _CACHE.get(key)
    if hit is None:
        land = Landscape.load(p)
        t, c = land.full(terrain_step_m)
        if max_samples:
            t["max_samples"] = int(max_samples)
        _CACHE.clear()
        hit = _CACHE[key] = {"land": land, "full": (Terrain(t), CL.Clutter(c)), "crops": {}}
    land = hit["land"]
    if center is None:
        return (*hit["full"], None, None)
    if not land.covers(*center):
        return None
    ck = (round(center[0], 5), round(center[1], 5), radius_km)
    if ck not in hit["crops"]:
        t, _ = land.crop(center, radius_km + terrain_margin_km)
        _, c = land.crop(center, radius_km + clutter_margin_km)
        hit["crops"][ck] = (Terrain(t), CL.Clutter(c))
    return (*hit["full"], *hit["crops"][ck])


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Build the Belgian landscape grid (LiDAR ground, obstacles, cover)")
    ap.add_argument("--out", default=str(DEFAULT_PATH))
    ap.add_argument("--work", default=None)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args(argv)
    build(a.out, a.work, workers=a.workers, log=lambda m: print(time.strftime("%H:%M:%S"), m, flush=True))


if __name__ == "__main__":
    main()
