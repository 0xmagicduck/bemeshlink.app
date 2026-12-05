"""Residents per planner cell, so the planner counts people reached rather than square kilometres.

The packaged grid (belgium-population.json.gz, built by scripts/build_population.py) is Kontur
Population (CC BY 4.0): residents per H3 hexagon of about 0.74 km², one point per hexagon at its
centroid. A planner cell receives the hexagons whose centroid is nearest to it. Outside Belgium
the grid is empty: a region it does not cover gets no population, and the planner falls back to
area.
"""
from __future__ import annotations

import gzip
import json
from functools import lru_cache
from pathlib import Path

DEFAULT = Path(__file__).with_name("belgium-population.json.gz")


class Population:
    def __init__(self, data: dict):
        scale = float(data.get("scale", 1e-4))
        self.points = [(lat * scale, lon * scale, float(n)) for lat, lon, n in data["points"] if n > 0]
        self.source, self.dataset, self.license = data.get("source"), data.get("dataset"), data.get("license")
        if not self.points:
            raise ValueError("Population grid holds no residents")

    @classmethod
    def load(cls, path: str | Path = DEFAULT) -> "Population":
        raw = Path(path).read_bytes()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return cls(json.loads(raw))

    def meta(self) -> dict:
        return {"source": self.source, "dataset": self.dataset, "license": self.license}

    def per_cell(self, proj, step_km: float, keys) -> dict:
        """{(i, j): residents} for the grid cells ``keys`` of a Proj-centred grid of this step."""
        keys = set(keys)
        out = dict.fromkeys(keys, 0.0)
        if not keys:
            return out
        imin, imax = min(k[0] for k in keys), max(k[0] for k in keys)
        jmin, jmax = min(k[1] for k in keys), max(k[1] for k in keys)
        for lat, lon, n in self.points:
            x, y = proj.xy(lat, lon)
            i, j = round(x / step_km), round(y / step_km)
            if imin <= i <= imax and jmin <= j <= jmax and (i, j) in out:
                out[(i, j)] += n
        return out


@lru_cache(maxsize=4)
def cached(path: str = str(DEFAULT)) -> Population | None:
    """The grid at ``path``, read once per process; None when it is missing or unreadable."""
    try:
        return Population.load(path)
    except (OSError, ValueError, KeyError, TypeError):
        return None
