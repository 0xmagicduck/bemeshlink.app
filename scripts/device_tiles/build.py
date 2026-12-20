#!/usr/bin/env python3
"""Raster map packs for the BeMeshLink T-Deck firmware, rendered from the Belgian PMTiles basemap.

A renderer (tileserver-gl, see build_device_tiles.sh) draws 256 px PNG tiles in the Chirp dark style;
this script turns them into what the device reads from its SD card:

  <out>/chirp-dark/<z>/<bx>/<by>.bmt   bundle of 4 x 4 tiles (x >> 2 == bx, y >> 2 == by)
  <out>/manifest.json                  regions, zooms, bundle counts, bytes
  <out>/packs/<region>.tar             every bundle of a region, to unpack at the SD card's root
                                       (paths inside: maps/chirp-dark/<z>/<bx>/<by>.bmt)

Bundle (.bmt), little endian:
  0  "BMT1"
  4  u8 z, u8 shift (2), u16 tile size (256)
  8  u32 bx, u32 by
  16 16 x (u32 offset, u32 length), tile i = (y & 3) * 4 + (x & 3); length 0 = no tile
  144 tile data: one standard QOI image per tile (RGB), colours pre-snapped to RGB565
      so the device decodes straight to its panel format without loss.

The device fetches a bundle per request (HTTPS, about 0.3 to 0.8 MB) and stores it as is on the card.
Standard library only. Map data (c) OpenStreetMap contributors (ODbL), tiles by Protomaps.
"""
import argparse
import concurrent.futures
import hashlib
import json
import math
import os
import struct
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
STYLE = "chirp-dark"
SHIFT = 2                       # 4 x 4 tiles per bundle
SIDE = 1 << SHIFT
HEADER = 16 + 8 * SIDE * SIDE
TILE = 256
ATTRIBUTION = "© OpenStreetMap · Protomaps"


# ---------------------------------------------------------------- tile maths
def tile_xy(lon, lat, z):
    """Web Mercator tile holding (lon, lat) at zoom z, clamped to the world."""
    n = 1 << z
    lat = max(-85.0511, min(85.0511, lat))
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n)
    return min(max(x, 0), n - 1), min(max(y, 0), n - 1)


def bundles_in(bbox, z):
    """Bundle coordinates (bx, by) covering bbox = (west, south, east, north) at zoom z."""
    w, s, e, n = bbox
    x0, y0 = tile_xy(w, n, z)
    x1, y1 = tile_xy(e, s, z)
    return [(bx, by) for bx in range(x0 >> SHIFT, (x1 >> SHIFT) + 1) for by in range(y0 >> SHIFT, (y1 >> SHIFT) + 1)]


# ---------------------------------------------------------------- PNG in, QOI out
def decode_png(data):
    """8-bit RGB or RGBA, non-interlaced PNG (what MapLibre renderers write) -> (w, h, bpp, pixels)."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos, idat, ihdr = 8, [], None
    while pos < len(data):
        n, typ = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        pos += 12 + n
        if typ == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body)
        elif typ == b"IDAT":
            idat.append(body)
        elif typ == b"IEND":
            break
    if not ihdr:
        raise ValueError("PNG without IHDR")
    w, h, depth, ctype, _, _, interlace = ihdr
    if depth != 8 or ctype not in (2, 6) or interlace:
        raise ValueError(f"unsupported PNG (depth {depth}, colour type {ctype}, interlace {interlace})")
    bpp = 3 if ctype == 2 else 4
    raw = zlib.decompress(b"".join(idat))
    stride = w * bpp
    out = bytearray()
    prev = bytearray(stride)
    i = 0
    for _ in range(h):
        f = raw[i]
        line = bytearray(raw[i + 1:i + 1 + stride])
        i += 1 + stride
        if f == 1:
            for x in range(bpp, stride):
                line[x] = (line[x] + line[x - bpp]) & 255
        elif f == 2:
            for x in range(stride):
                line[x] = (line[x] + prev[x]) & 255
        elif f == 3:
            for x in range(stride):
                line[x] = (line[x] + (((line[x - bpp] if x >= bpp else 0) + prev[x]) >> 1)) & 255
        elif f == 4:
            for x in range(stride):
                a = line[x - bpp] if x >= bpp else 0
                b = prev[x]
                c = prev[x - bpp] if x >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        elif f != 0:
            raise ValueError(f"bad PNG filter {f}")
        out += line
        prev = line
    return w, h, bpp, bytes(out)


def snap565(r, g, b):
    """The RGB888 colour the device shows for (r, g, b): round to RGB565, expand back."""
    r5, g6, b5 = (r * 31 + 127) // 255, (g * 63 + 127) // 255, (b * 31 + 127) // 255
    return (r5 << 3) | (r5 >> 2), (g6 << 2) | (g6 >> 4), (b5 << 3) | (b5 >> 2)


def qoi_encode(w, h, bpp, px):
    """Standard QOI (3 channels, sRGB) of the pixels after snapping each colour to RGB565."""
    out = bytearray(b"qoif" + struct.pack(">IIBB", w, h, 3, 0))
    index = [None] * 64
    pr, pg, pb = 0, 0, 0
    run = 0
    cache = {}
    n = w * h
    for i in range(n):
        o = i * bpp
        key = px[o:o + 3]
        c = cache.get(key)
        if c is None:
            c = cache[key] = snap565(key[0], key[1], key[2])
        r, g, b = c
        if r == pr and g == pg and b == pb:
            run += 1
            if run == 62 or i == n - 1:
                out.append(0xC0 | (run - 1))
                run = 0
            continue
        if run:
            out.append(0xC0 | (run - 1))
            run = 0
        h_ = (r * 3 + g * 5 + b * 7 + 255 * 11) % 64
        if index[h_] == c:
            out.append(h_)
        else:
            index[h_] = c
            dr, dg, db = ((r - pr + 128) & 255) - 128, ((g - pg + 128) & 255) - 128, ((b - pb + 128) & 255) - 128
            if -2 <= dr <= 1 and -2 <= dg <= 1 and -2 <= db <= 1:
                out.append(0x40 | (dr + 2) << 4 | (dg + 2) << 2 | (db + 2))
            elif -32 <= dg <= 31 and -8 <= dr - dg <= 7 and -8 <= db - dg <= 7:
                out += bytes((0x80 | (dg + 32), (dr - dg + 8) << 4 | (db - dg + 8)))
            else:
                out += bytes((0xFE, r, g, b))
        pr, pg, pb = r, g, b
    out += b"\x00" * 7 + b"\x01"
    return bytes(out)


def pack_bundle(z, bx, by, tiles):
    """tiles: {(x & 3, y & 3): qoi bytes} -> bundle bytes."""
    index, body = [], bytearray()
    for i in range(SIDE * SIDE):
        data = tiles.get((i % SIDE, i // SIDE))
        if data:
            index.append((HEADER + len(body), len(data)))
            body += data
        else:
            index.append((0, 0))
    head = b"BMT1" + struct.pack("<BBHII", z, SHIFT, TILE, bx, by)
    return head + b"".join(struct.pack("<II", o, n) for o, n in index) + bytes(body)


def read_bundle(data):
    """Bundle bytes -> (z, bx, by, {(dx, dy): qoi bytes}); raises on a damaged bundle."""
    if len(data) < HEADER or data[:4] != b"BMT1":
        raise ValueError("not a bundle")
    z, shift, size, bx, by = struct.unpack("<BBHII", data[4:16])
    if shift != SHIFT or size != TILE:
        raise ValueError("unexpected bundle geometry")
    tiles = {}
    for i in range(SIDE * SIDE):
        o, n = struct.unpack("<II", data[16 + 8 * i:24 + 8 * i])
        if n:
            if o < HEADER or o + n > len(data):
                raise ValueError("tile outside the bundle")
            tiles[(i % SIDE, i // SIDE)] = data[o:o + n]
    return z, bx, by, tiles


# ---------------------------------------------------------------- rendering
def fetch(url, tries=3):
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (204, 404):
                return None
            if attempt == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == tries - 1:
                raise
        time.sleep(1 + attempt)
    return None


def render_tile(job):
    renderer, z, x, y = job
    png = fetch(renderer.format(z=z, x=x, y=y))
    if not png:
        return (x, y, None)
    w, h, bpp, px = decode_png(png)
    return (x, y, qoi_encode(w, h, bpp, px))


def build_bundle(pool, renderer, out, z, bx, by, force=False):
    """Renders one bundle unless it is already on disk; returns its size in bytes."""
    path = os.path.join(out, STYLE, str(z), str(bx), f"{by}.bmt")
    if not force and os.path.exists(path):
        return os.path.getsize(path)
    n = 1 << z
    jobs = [(renderer, z, x, y) for y in range(by * SIDE, min((by + 1) * SIDE, n))
            for x in range(bx * SIDE, min((bx + 1) * SIDE, n))]
    tiles = {}
    for x, y, data in pool.map(render_tile, jobs):
        if data:
            tiles[(x & (SIDE - 1), y & (SIDE - 1))] = data
    blob = pack_bundle(z, bx, by, tiles)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".part", "wb") as f:
        f.write(blob)
    os.replace(path + ".part", path)
    return len(blob)


def write_pack(out, region, keys):
    """Tar of a region's bundles laid out as on the SD card, plus its sha256."""
    os.makedirs(os.path.join(out, "packs"), exist_ok=True)
    path = os.path.join(out, "packs", region + ".tar")
    with tarfile.open(path + ".part", "w", format=tarfile.USTAR_FORMAT) as tar:
        for z, bx, by in keys:
            rel = f"{STYLE}/{z}/{bx}/{by}.bmt"
            tar.add(os.path.join(out, rel), arcname="maps/" + rel)
    os.replace(path + ".part", path)
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return {"file": f"packs/{region}.tar", "bytes": os.path.getsize(path), "sha256": h.hexdigest()}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True, help="output folder, served at /tiles/device/")
    ap.add_argument("--renderer", default="http://127.0.0.1:8099/styles/" + STYLE + "/256/{z}/{x}/{y}.png")
    ap.add_argument("--regions", default=os.path.join(HERE, "regions.json"))
    ap.add_argument("--only", nargs="*", help="region ids to build (default: all)")
    ap.add_argument("--bbox", help="west,south,east,north: build only this box's bundles (no pack, manifest untouched)")
    ap.add_argument("--zooms", default="10-16", help="with --bbox: min-max zoom")
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 4)
    ap.add_argument("--force", action="store_true", help="render bundles that already exist again")
    ap.add_argument("--no-packs", action="store_true", help="skip the tar packs")
    ap.add_argument("--dry-run", action="store_true", help="only count bundles")
    args = ap.parse_args(argv)

    if args.bbox:
        lo, hi = (int(v) for v in args.zooms.split("-"))
        regions = [{"id": "custom", "name": "Custom", "bbox": [float(v) for v in args.bbox.split(",")],
                    "minzoom": lo, "maxzoom": hi}]
    else:
        with open(args.regions, encoding="utf-8") as f:
            regions = json.load(f)["regions"]
        if args.only:
            regions = [r for r in regions if r["id"] in args.only]

    manifest_path = os.path.join(args.out, "manifest.json")
    manifest = {"regions": []}
    if os.path.exists(manifest_path):
        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)
    known = {r["id"]: r for r in manifest.get("regions", [])}

    started = time.time()
    with concurrent.futures.ProcessPoolExecutor(args.workers) as pool:
        for reg in regions:
            entry = {"id": reg["id"], "name": reg["name"], "bbox": reg["bbox"],
                     "minzoom": reg["minzoom"], "maxzoom": reg["maxzoom"], "zooms": {}}
            keys = []
            for z in range(reg["minzoom"], reg["maxzoom"] + 1):
                bundles = bundles_in(reg["bbox"], z)
                size = 0
                for i, (bx, by) in enumerate(bundles):
                    if not args.dry_run:
                        size += build_bundle(pool, args.renderer, args.out, z, bx, by, args.force)
                    keys.append((z, bx, by))
                    if not args.dry_run and (i + 1) % 25 == 0:
                        print(f"{reg['id']} z{z}: {i + 1}/{len(bundles)} bundles, {time.time() - started:.0f} s", file=sys.stderr)
                entry["zooms"][str(z)] = {"bundles": len(bundles), "bytes": size}
                print(f"{reg['id']} z{z}: {len(bundles)} bundles, {size / 1e6:.1f} MB", file=sys.stderr)
            entry["bundles"] = len(keys)
            entry["bytes"] = sum(v["bytes"] for v in entry["zooms"].values())
            if not args.dry_run and not args.no_packs and not args.bbox:
                entry["pack"] = write_pack(args.out, reg["id"], keys)
            known[reg["id"]] = entry

    if args.bbox:   # a test box: bundles only, so devices never list a "Custom" zone
        print(f"done in {time.time() - started:.0f} s (test box, manifest untouched)", file=sys.stderr)
        return 0
    if args.dry_run:
        for r in known.values():
            print(r["id"], r.get("bundles"), file=sys.stderr)
        return 0
    order = [r["id"] for r in regions] + [k for k in known if k not in {r["id"] for r in regions}]
    manifest = {
        "version": 1,
        "style": STYLE,
        "format": "qoi565",
        "tile_size": TILE,
        "bundle_shift": SHIFT,
        "path": STYLE + "/{z}/{bx}/{by}.bmt",
        "attribution": ATTRIBUTION,
        "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "regions": [known[k] for k in order],
    }
    os.makedirs(args.out, exist_ok=True)
    with open(manifest_path + ".part", "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    os.replace(manifest_path + ".part", manifest_path)
    print(f"done in {time.time() - started:.0f} s: {manifest_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
