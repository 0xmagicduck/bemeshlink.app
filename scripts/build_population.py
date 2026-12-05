"""Build meshinsight/belgium-population.json.gz from a Kontur Population GeoPackage.

Kontur Population (CC BY 4.0) counts residents per H3 resolution-8 hexagon (about 0.74 km²),
from GHSL, building footprints and national statistics. Download the Belgian extract, then:

    curl -O https://geodata-eu-central-1-kontur-public.s3.amazonaws.com/kontur_datasets/kontur_population_BE_20231101.gpkg.gz
    gunzip kontur_population_BE_20231101.gpkg.gz
    python3 scripts/build_population.py kontur_population_BE_20231101.gpkg

Each hexagon becomes one point at its centroid: [lat x 1e4, lon x 1e4, residents]. Standard
library only: a GeoPackage is SQLite, and its geometries are little WKB polygons in EPSG:3857.
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
import sqlite3
import struct
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "meshinsight" / "belgium-population.json.gz"
EARTH_R = 6378137.0


def centroid(blob: bytes) -> tuple[float, float]:
    """Area centroid (EPSG:3857 metres) of the outer ring of a GeoPackage (multi)polygon."""
    if blob[:2] != b"GP":
        raise ValueError("not a GeoPackage geometry")
    envelope = (blob[3] >> 1) & 7
    wkb = blob[8 + {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[envelope]:]
    order = "<" if wkb[0] == 1 else ">"
    kind = struct.unpack(order + "I", wkb[1:5])[0] % 1000
    at = 5
    if kind == 6:                       # multipolygon: its first polygon
        at += 4
        order = "<" if wkb[at] == 1 else ">"
        at += 5
    elif kind != 3:
        raise ValueError(f"unexpected geometry type {kind}")
    at += 4                             # number of rings: the outer one comes first
    n = struct.unpack(order + "I", wkb[at:at + 4])[0]
    at += 4
    pts = [struct.unpack(order + "dd", wkb[at + 16 * i:at + 16 * i + 16]) for i in range(n)]
    a = cx = cy = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        f = x1 * y2 - x2 * y1
        a += f
        cx += (x1 + x2) * f
        cy += (y1 + y2) * f
    return cx / (3 * a), cy / (3 * a)


def to_latlon(x: float, y: float) -> tuple[float, float]:
    return math.degrees(2 * math.atan(math.exp(y / EARTH_R)) - math.pi / 2), math.degrees(x / EARTH_R)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("gpkg", type=Path)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--dataset", default="Kontur Population 2023-11-01 (H3 resolution 8)")
    args = ap.parse_args()
    con = sqlite3.connect(f"file:{args.gpkg}?mode=ro", uri=True)
    table = con.execute("SELECT table_name FROM gpkg_contents WHERE data_type = 'features'").fetchone()[0]
    srs = con.execute("SELECT srs_id FROM gpkg_geometry_columns WHERE table_name = ?", (table,)).fetchone()[0]
    if srs != 3857:
        raise SystemExit(f"expected EPSG:3857 geometries, got {srs}")
    points = []
    for blob, people in con.execute(f'SELECT geom, population FROM "{table}" ORDER BY fid'):
        if not people or people <= 0:
            continue
        lat, lon = to_latlon(*centroid(blob))
        points.append([round(lat * 1e4), round(lon * 1e4), round(people)])
    points.sort()
    data = {"source": "https://data.humdata.org/organization/kontur", "dataset": args.dataset,
            "license": "CC BY 4.0", "scale": 1e-4, "points": points}
    args.out.write_bytes(gzip.compress(json.dumps(data, separators=(",", ":")).encode(), mtime=0))
    print(f"{len(points)} hexagons, {sum(p[2] for p in points):,} residents -> {args.out}")


if __name__ == "__main__":
    main()
