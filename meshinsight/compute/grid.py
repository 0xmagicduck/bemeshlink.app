"""The national coverage map, computed by the community (Folding@home for MeshCore).

The analysis splits the map into tiles of whole rows (``coverage-tile-v1``) and publishes their
inputs once, as content-addressed gzip blobs: the terrain and clutter grids (they rarely change,
so workers keep them cached) and the run's model (radio model, repeaters, learned forest,
wardriving field). Volunteers take tiles from the north; the coordinator's own engine (the GPU
at home) takes them from the south and, once nothing is queued, recomputes whatever is still out,
so the map is never later than the coordinator alone would make it.

A volunteer's tile is accepted after the coordinator recomputes cells drawn in secret after
the upload (every cell of a worker's first tiles). A wrong tile is quarantined, recomputed
locally and counts a strike; three strikes suspend the worker. Credit is one point per hundred
cells of validated tiles.
"""
from __future__ import annotations

from array import array
import base64
import binascii
import gzip
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import sys

CATEGORY = "coverage-tile-v1"
VERSION = 1
TILE_CELLS = 1500            # ~1-2 min on one Raspberry Pi 5 core with the compiled forest
MAX_TILE_CELLS = 4096
MAX_BLOB = 64 << 20          # compressed bytes a worker accepts for one blob
MAX_BLOB_RAW = 512 << 20     # and once decompressed
MAX_RESULT = 48_000          # MAX_TILE_CELLS float64 in base64, plus the envelope
# The modules whose code decides a tile's numbers: any change gives a new kernel id, workers
# built from older code get no tiles (and ask their host to update) rather than strikes.
KERNEL_FILES = ("accel.py", "clutter.py", "coverage.py", "fastgrid.py", "forestfast.py", "geo.py", "learn.py",
                "ml.py", "parallel.py", "planner.py", "radio.py", "terrain.py", "wardrive.py", "compute/grid.py")
ROOT = Path(__file__).resolve().parents[1]


def kernel() -> str:
    h = sha256(f"{CATEGORY}\0".encode())
    for name in KERNEL_FILES:
        h.update(name.encode() + b"\0" + (ROOT / name).read_bytes() + b"\0")
    return h.hexdigest()[:24]


KERNEL = kernel()


def canonical(value) -> bytes:
    return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


def pack(value) -> tuple[str, bytes]:
    """(sha256 of the gzip bytes, gzip bytes): deterministic (mtime 0), so equal inputs share a blob."""
    raw = gzip.compress(canonical(value), compresslevel=6, mtime=0)
    return sha256(raw).hexdigest(), raw


def unpack(raw: bytes, digest: str):
    if len(raw) > MAX_BLOB or sha256(raw).hexdigest() != digest:
        raise ValueError("Blob incomplet ou modifié")
    with gzip.GzipFile(fileobj=BytesIO(raw)) as stream:
        data = stream.read(MAX_BLOB_RAW + 1)
    if len(data) > MAX_BLOB_RAW:
        raise ValueError("Blob trop volumineux")
    return json.loads(data)


def blob_key(digest: str) -> str:
    return f"compute/v2/blobs/{digest}.json.gz"


# --------------------------------------------------------------------------- snapshot
def snapshot(reach, radius_km: float, step_km: float, device: str, quad: int, terrain, max_samples):
    """(manifest digest, {digest: gzip bytes}) for the inputs of every tile of this map."""
    nodes = [[n[0], n[3], n[4], n[5], n[6]] for n in reach.nodes]       # the Reach's own order
    learned = None
    if reach.learned.applied:
        learned = {**reach.learned.payload, "device_shift": reach.learned.shift}
    model = {
        "model": {k: v for k, v in reach.model.items() if not k.startswith("_")},
        "nodes": nodes, "center": list(reach.center), "sigma": reach.sigma,
        "table": {k: list(v) for k, v in reach.table.items()}, "clutter_ref": reach.clutter_ref,
        "learned": learned, "field": reach.field.to_json() if reach.field is not None else None,
    }
    parts = {"model": model,
             "terrain": reach.terrain.data if reach.terrain is not None else None,
             "terrain_map": terrain.data if terrain is not None else None,
             "clutter": reach.clutter.data if reach.clutter is not None else None}
    blobs, refs = {}, {}
    for name, value in parts.items():
        if value is None:
            refs[name] = None
            continue
        digest, raw = pack(value)
        blobs[digest] = raw
        refs[name] = digest
    manifest = {"version": VERSION, "kernel": KERNEL, "blobs": refs, "radius_km": radius_km, "step_km": step_km,
                "device": device, "quad": quad, "max_samples": max_samples}
    digest, raw = pack(manifest)
    blobs[digest] = raw
    return digest, blobs


def tiles(cells, size: int, target: int = TILE_CELLS):
    """[(first row, end row, first cell, end cell)] of whole rows, about ``target`` cells each."""
    out, start, first = [], 0, None
    for k, (q, _, _) in enumerate(cells):
        row = q // size
        if first is None:
            first, start = row, k
        elif row != cells[k - 1][0] // size and k - start >= target:
            out.append((first, cells[k - 1][0] // size + 1, start, k))
            first, start = row, k
    if first is not None:
        out.append((first, cells[-1][0] // size + 1, start, len(cells)))
    return out


def spec(manifest: str, blobs, rows, cells: int) -> dict:
    return {"version": VERSION, "category": CATEGORY, "snapshot": manifest, "blobs": sorted(blobs),
            "rows": list(rows), "cells": cells}


def check_spec(task) -> dict:
    if (not isinstance(task, dict) or set(task) != {"version", "category", "snapshot", "blobs", "rows", "cells"}
            or task["version"] != VERSION or task["category"] != CATEGORY
            or not isinstance(task["snapshot"], str) or len(task["snapshot"]) != 64
            or not isinstance(task["blobs"], list) or not 1 <= len(task["blobs"]) <= 8
            or not all(isinstance(b, str) and len(b) == 64 for b in task["blobs"])
            or not isinstance(task["rows"], list) or len(task["rows"]) != 2
            or not all(type(r) is int and 0 <= r < 100_000 for r in task["rows"]) or task["rows"][0] >= task["rows"][1]
            or type(task["cells"]) is not int or not 0 < task["cells"] <= MAX_TILE_CELLS):
        raise ValueError("Tuile de couverture invalide")
    return task


def points(cells: int) -> int:
    return max(1, round(cells / 100))


# --------------------------------------------------------------------------- results
def encode_values(values) -> dict:
    data = array("d", values)
    if sys.byteorder != "little":
        data.byteswap()
    return {"version": VERSION, "values": base64.b64encode(data.tobytes()).decode("ascii")}


def decode_values(result, cells: int) -> list[float]:
    if not isinstance(result, dict) or set(result) != {"version", "values"} or result["version"] != VERSION:
        raise ValueError("Résultat de tuile invalide")
    try:
        raw = base64.b64decode(result["values"], validate=True)
    except (binascii.Error, TypeError, ValueError):
        raise ValueError("Encodage de tuile invalide") from None
    if len(raw) != 8 * cells:
        raise ValueError("Nombre de cellules différent")
    data = array("d")
    data.frombytes(raw)
    if sys.byteorder != "little":
        data.byteswap()
    values = data.tolist()
    if not all(math.isfinite(v) and 0.0 <= v <= 1.0 for v in values):
        raise ValueError("Probabilités hors limites")
    return values


# --------------------------------------------------------------------------- worker side
def make_reach(model: dict, terrain_data, clutter_data):
    from .. import coverage
    from ..clutter import Clutter
    from ..terrain import Terrain
    nodes = {pk: [lat, lon, tx, rx] for pk, lat, lon, tx, rx in model["nodes"]}
    return coverage.Reach(model["model"], nodes, [n[0] for n in model["nodes"]], model["center"],
                          sigma_db=model["sigma"], table={k: tuple(v) for k, v in model["table"].items()},
                          terrain=Terrain(terrain_data) if terrain_data else None,
                          clutter=Clutter(clutter_data) if clutter_data else None, clutter_ref=model["clutter_ref"],
                          learned=model["learned"], field=model["field"])


class Snapshot:
    """A map's inputs on a worker: one Reach, and one array engine per thread (they are not shared)."""

    def __init__(self, manifest: dict, fetch):
        from ..terrain import Terrain
        if manifest.get("version") != VERSION or manifest.get("kernel") != KERNEL:
            raise ValueError("Instantané d’une autre version du noyau")
        refs = manifest["blobs"]
        load = lambda name: fetch(refs[name]) if refs.get(name) else None
        self.manifest = manifest
        self.reach = make_reach(load("model"), load("terrain"), load("clutter"))
        terrain = load("terrain_map")
        self.terrain = Terrain(terrain) if terrain else None
        self.engines = {}

    def compute(self, rows, backend, thread, threads=None, chunk=None) -> list[float]:
        """The tile's probabilities. ``chunk`` bounds the cells evaluated at once (memory: about
        2 MB a cell on the national map); every cell is independent, so the values do not change."""
        m = self.manifest
        cells = self.reach.grid_cells(m["radius_km"], m["step_km"], range(*rows))
        if backend is None:
            return [self.reach.probability(lat, lon, m["device"], m["quad"])[0] for _, lat, lon in cells]
        from .. import accel
        from ..fastgrid import ArrayReach
        with accel.gpu_lock(backend):
            engine = self.engines.get(thread)
            if engine is None:
                engine = self.engines[thread] = ArrayReach(backend, self.reach, terrain=self.terrain,
                                                           max_samples=m["max_samples"])
                forest = getattr(engine.trees, "compiled", None)
                if forest is not None and threads:
                    forest.threads = max(1, min(threads, forest.threads))
            values = engine.probability([c[1] for c in cells], [c[2] for c in cells], m["device"], m["quad"],
                                        chunk=chunk)
        return values.tolist()
