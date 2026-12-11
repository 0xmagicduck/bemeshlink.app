"""Versioned, allowlisted jobs. The pilot checks published probability-grid tiles."""
from __future__ import annotations

import base64
import binascii
from hashlib import sha256
import json

CATEGORY = "coverage-histogram-v1"
TILE_BYTES = 16_384
MAX_INPUT = 24_000
MAX_RESULT = 4_096
NODATA = 255
BIN_COUNT = 251


def encode(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


def digest(raw):
    return sha256(raw).hexdigest()


def tile_bytes(task):
    if (not isinstance(task, dict) or set(task) != {"version", "category", "cells"}
            or type(task["version"]) is not int or task["version"] != 1
            or task["category"] != CATEGORY or not isinstance(task["cells"], str)
            or len(task["cells"]) > MAX_INPUT):
        raise ValueError("Format de tuile invalide")
    try:
        cells = base64.b64decode(task["cells"], validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("Encodage de tuile invalide") from None
    if not 0 < len(cells) <= TILE_BYTES or any(BIN_COUNT <= cell < NODATA for cell in cells):
        raise ValueError("Valeurs de tuile hors limites")
    if task["cells"] != base64.b64encode(cells).decode("ascii"):
        raise ValueError("Encodage non canonique")
    return cells


def execute(task, resource="cpu"):
    cells = tile_bytes(task)
    if resource == "gpu":
        import cupy
        values = cupy.asarray(list(cells), dtype=cupy.uint8)
        bins = cupy.bincount(values, minlength=256).get().tolist()
    elif resource == "cpu":
        bins = [0] * 256
        for cell in cells:
            bins[cell] += 1
    else:
        raise ValueError("Ressource inconnue")
    return {"version": 1, "histogram": bins[:BIN_COUNT], "nodata": bins[NODATA]}


def validate(result, expected):
    return (isinstance(result, dict) and set(result) == {"version", "histogram", "nodata"}
            and type(result["version"]) is int and result["version"] == 1
            and isinstance(result["histogram"], list) and len(result["histogram"]) == BIN_COUNT
            and all(type(n) is int and 0 <= n <= TILE_BYTES for n in result["histogram"])
            and type(result["nodata"]) is int and 0 <= result["nodata"] <= TILE_BYTES
            and result == expected)


def tiles(raw):
    step = min(TILE_BYTES, max(1, (len(raw) + 3) // 4))
    for offset in range(0, len(raw), step):
        yield {"version": 1, "category": CATEGORY,
               "cells": base64.b64encode(raw[offset:offset + step]).decode("ascii")}


def job_id(unit, input_hash):
    return digest(encode([CATEGORY, unit, input_hash]))
