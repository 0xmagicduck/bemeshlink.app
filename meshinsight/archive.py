"""Consistent SQLite snapshots with a checksum and a tested restore path."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def _read_db(path: Path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=60))


def _inventory(db: sqlite3.Connection) -> dict:
    check = db.execute("PRAGMA quick_check").fetchall()
    if check != [("ok",)]:
        raise ValueError(f"SQLite integrity check failed: {check[0][0]}")
    present = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for tables in (("subscriptions",), ("receptions", "heartbeats", "observers", "counters"),
                   ("meta", "scans", "images", "events", "artifacts")):
        if set(tables).issubset(present) and "observations" not in present:
            return {"counts": {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                               for table in tables}}
    if "samples" in present and "observations" not in present:      # wardriving uploads (wardrive.py)
        counts = {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in ("samples", "hears", "sessions")}
        first, last = db.execute("SELECT min(ts), max(ts) FROM samples").fetchone()
        return {"counts": counts, "first_sample": first, "last_sample": last}
    counts = {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in (
        "packets", "observations", "observers", "nodes", "adverts", "runs", "node_history", "hourly",
        "ingest_stats", "cursors", *(["observer_sources"] if "observer_sources" in present else []),   # 2.72+
    )}
    first, last = db.execute("SELECT min(ts), max(ts) FROM observations").fetchone()
    return {"counts": counts, "first_observation": first, "last_observation": last}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot(source: Path, folder: Path) -> dict:
    """Write archive and manifest. The manifest is the commit marker."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if (folder / "manifest.json").exists():
        raise FileExistsError(folder / "manifest.json")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        stage = Path(tmp)
        db_path = stage / "snapshot.sqlite3"
        with _read_db(source) as src, closing(sqlite3.connect(db_path)) as dst:
            src.backup(dst, pages=4096)
            dst.execute("PRAGMA journal_mode=DELETE")
            inventory = _inventory(dst)
        bundle = stage / "mesh.sqlite3.gz"
        with db_path.open("rb") as raw, gzip.open(bundle, "wb", compresslevel=4) as gz:
            shutil.copyfileobj(raw, gz, length=1024 * 1024)
        info = {
            "format": 1, "created_at": datetime.now(timezone.utc).isoformat(),
            "sha256": _sha256(bundle), "size_bytes": bundle.stat().st_size, **inventory,
        }
        manifest = stage / "manifest.json"
        manifest.write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
        os.replace(bundle, folder / bundle.name)
        os.replace(manifest, folder / manifest.name)
    return info


def restore(folder: Path, dest: Path) -> dict:
    """Verify and restore to a new path, preserving any existing database."""
    bundle = folder / "mesh.sqlite3.gz"
    info = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if info.get("format") != 1 or info["size_bytes"] != bundle.stat().st_size or info["sha256"] != _sha256(bundle):
        raise ValueError("archive manifest or checksum does not match")
    if any(Path(str(dest) + suffix).exists() for suffix in ("", "-wal", "-shm", "-journal")):
        raise FileExistsError(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        staged = Path(tmp) / "mesh.db"
        with gzip.open(bundle, "rb") as gz, staged.open("wb") as raw:
            shutil.copyfileobj(gz, raw, length=1024 * 1024)
            raw.flush()
            os.fsync(raw.fileno())
        with _read_db(staged) as db:
            if any(info.get(k) != v for k, v in _inventory(db).items()):
                raise ValueError("archive database inventory does not match")
        staged.chmod(0o600)
        os.link(staged, dest)
    return info
