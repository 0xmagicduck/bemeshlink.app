"""Private coverage parity experiment. Files never enter the worker API."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import json
from multiprocessing import get_context
import os
from pathlib import Path
from time import perf_counter

from .. import accel, coverage
from ..clutter import Clutter
from ..terrain import Terrain
from .tasks import digest, encode

VERSION = 1


def save(path, plan, reach, main, learned, field, terrain_map, radius, step, quad, grid):
    selected = set(main)
    inputs = {
        "version": VERSION, "center": reach.center, "radius": radius, "step": step, "quad": quad,
        "model": plan["model"], "nodes": {pk: plan["nodes"][pk] for pk in main}, "main": [pk for pk in plan["nodes"] if pk in selected],
        "sigma": reach.sigma, "table": reach.table, "terrain": reach.terrain.data if reach.terrain else None,
        "terrain_map": terrain_map.data if terrain_map else None,
        "clutter": reach.clutter.data if reach.clutter else None, "clutter_ref": reach.clutter_ref,
        "learned": learned, "field": field,
    }
    # Exclusive creation with private permissions prevents overwriting an unrelated fixture.
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
        file.write(encode({"inputs": inputs, "sha256": digest(encode(inputs)), "reference": grid}))


def load(path):
    snapshot = json.loads(Path(path).read_bytes())
    inputs = snapshot["inputs"]
    if inputs["version"] != VERSION or digest(encode(inputs)) != snapshot["sha256"]:
        raise ValueError("Instantané de couverture invalide")
    return snapshot


def make_reach(inputs):
    return coverage.Reach(
        inputs["model"], {pk: inputs["nodes"][pk] for pk in inputs["main"]}, inputs["main"], inputs["center"], sigma_db=inputs["sigma"],
        table=inputs["table"], terrain=Terrain(inputs["terrain"]) if inputs["terrain"] else None,
        clutter=Clutter(inputs["clutter"]) if inputs["clutter"] else None, clutter_ref=inputs["clutter_ref"],
        learned=inputs["learned"], field=inputs["field"])


def tile(work):
    path, start, end, engine = work
    begin = perf_counter()
    inputs = load(path)["inputs"]
    reach = make_reach(inputs)
    backend = accel.backend() if engine != "python" else None
    if (backend.name if backend else "python") != engine:
        raise ValueError(f"Moteur indisponible : {engine}")
    terrain = Terrain(inputs["terrain_map"]) if inputs["terrain_map"] else None
    cells = reach.grid_cells(inputs["radius"], inputs["step"], range(start, end))
    values = reach.grid_values(cells, "street", inputs["quad"], terrain,
                               terrain.max_samples if terrain else None, backend, 1)
    return cells, values, perf_counter() - begin


def compare(path, *, rows=16, processes=2):
    if rows < 1 or processes < 1:
        raise ValueError("Paramètres de découpage invalides")
    snapshot = load(path)
    inputs, reference = snapshot["inputs"], snapshot["reference"]
    size = reference["size"]
    engine = reference["engine"]
    if engine != "python" and processes > 1 and (backend := accel.backend()) and backend.gpu:
        raise ValueError("Un seul processus par GPU")
    # Keep the original node order: direction maxima and ties follow the monolithic grid.
    work = [(path, start, min(start + rows, size), engine) for start in range(0, size, rows)]
    start = perf_counter()
    if processes == 1:
        parts = list(map(tile, work))
    else:
        with ProcessPoolExecutor(max_workers=processes, mp_context=get_context("spawn")) as pool:
            parts = list(pool.map(tile, work))
    elapsed = perf_counter() - start
    cells = [cell for part, _, _ in parts for cell in part]
    values = [value for _, part, _ in parts for value in part]
    reach = make_reach(inputs)
    indices = [cell[0] for cell in cells]
    expected_indices = [cell[0] for cell in reach.grid_cells(inputs["radius"], inputs["step"])]
    if indices != expected_indices:
        raise ValueError("Tuiles manquantes, décalées, ou en double")
    backend = accel.backend() if engine != "python" else None
    merged = reach.grid_result(inputs["radius"], inputs["step"], cells, values, "street", inputs["quad"], backend)
    assembled, original = coverage.grid_bytes(merged), coverage.grid_bytes(reference)
    metrics = ("share_50", "share_80", "expected_km2", "area_km2", "bounds")
    diff = sum(a != b for a, b in zip(assembled, original))
    edges = [i for i in range(len(original)) if (i // size) % rows in (0, rows - 1)]
    return {"snapshot": snapshot["sha256"], "engine": engine, "tiles": len(work), "cells": len(values),
            "different_cells": diff, "different_edge_cells": sum(assembled[i] != original[i] for i in edges),
            "different_metrics": [key for key in metrics if merged[key] != reference[key]],
            "wall_seconds": round(elapsed, 4), "worker_seconds": round(sum(t for _, _, t in parts), 4),
            "snapshot_bytes": Path(path).stat().st_size,
            "result_bytes": len(encode([[cell[0] for cell in cells], values]))}
