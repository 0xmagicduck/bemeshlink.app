"""Reading of tropo.json (meshinsight/tropo.py): the tropospheric index by steps of three hours, for Belgium and on a
grid. About 40 in a normal atmosphere; unusual links beyond 60 km get frequent from ``levels[1]`` (100)."""
from __future__ import annotations

from typing import Any


def _steps(doc: dict[str, Any] | None, now: float, lat: float | None, lon: float | None) -> list[tuple[float, float]]:
    """(start, index) of the steps not over yet; of the nearest grid point when a position is given."""
    if not doc:
        return []
    values = doc.get("belgium") or []
    if lat is not None and lon is not None:
        grid = doc.get("grid") or {}
        try:
            row, col = round((lat - grid["south"]) / grid["step"]), round((lon - grid["west"]) / grid["step"])
            if not (0 <= row < grid["rows"] and 0 <= col < grid["cols"]):
                return []
            values = [step[row * grid["cols"] + col] for step in doc["values"]]
        except (KeyError, IndexError, TypeError, ZeroDivisionError):
            return []
    width = (doc.get("step_h") or 3) * 3600
    return [(t, v) for t, v in zip(doc.get("times") or [], values) if v is not None and t + width > now]


def current(doc: dict[str, Any] | None, now: float, lat: float | None = None, lon: float | None = None) -> float | None:
    """The index of the step under way."""
    steps = _steps(doc, now, lat, lon)
    return steps[0][1] if steps and steps[0][0] <= now else None


def peak(doc: dict[str, Any] | None, now: float, lat: float | None = None, lon: float | None = None) -> tuple[float, float] | None:
    """(start, index) of the strongest step to come, the first one when several are as strong."""
    return max(_steps(doc, now, lat, lon), key=lambda s: s[1], default=None)


def threshold(doc: dict[str, Any] | None) -> float:
    """The index from which unusual links get frequent."""
    levels = (doc or {}).get("levels") or []
    return levels[1] if len(levels) > 1 else 100
