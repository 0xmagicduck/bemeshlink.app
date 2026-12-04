"""Import raw packet logs (one JSON object per line). Works with any capture tool."""
from __future__ import annotations

import json
from pathlib import Path

from ..store import Store
from .common import ingest_record


def import_jsonl(store: Store, path: str | Path, source: str = "jsonl", observer: str | None = None) -> tuple[int, int]:
    ok = bad = 0
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                bad += 1
                continue
            if ingest_record(store, rec, source, observer):
                ok += 1
            else:
                bad += 1
    store.commit()
    return ok, bad
