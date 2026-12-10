"""Private, versioned training snapshots of attempted MeshCore wardrive pings."""
from __future__ import annotations

from collections import Counter
import gzip
from itertools import groupby
import json
from pathlib import Path
import tempfile
import time

from .planner import Proj
from .wardrive import DEFAULTS, WardriveStore, fold_of, probes

SCHEMA_VERSION = 1
FIELDS = (
    "type", "ts", "lat", "lon", "altitude", "altitude_ref", "power_w",
    "external_antenna", "radio_freq", "noisefloor", "via",
)
HEARING_FIELDS = ("kind", "hop", "pubkey", "snr", "rssi", "remote_snr")


def export(path: Path, output: Path, *, since=None, until=None, cfg=None) -> dict:
    """Export one row per TX or grouped DISC from one consistent database read."""
    if path.resolve() == output.resolve() or (output.exists() and path.exists() and path.samefile(output)):
        raise ValueError("the dataset output must differ from the wardrive database")
    opts = {**DEFAULTS, **(cfg or {})}
    gap = float(opts["probe_gap_s"])
    near = float(opts["probe_near_m"])
    since = float("-inf") if since is None else since
    until = time.time() if until is None else until
    if since >= until:
        raise ValueError("since must be earlier than until")

    store = WardriveStore(path, readonly=True)
    try:
        rows = store.conn.execute(
            "SELECT s.id, s.contributor, s.contact, s.type, s.ts, s.lat, s.lon, s.altitude, s.altitude_ref, "
            "s.power_w, s.external_antenna, s.radio_freq, s.noisefloor, s.via, s.ok, "
            "h.kind, h.hop, h.pubkey, h.snr, h.rssi, h.remote_snr "
            "FROM samples s LEFT JOIN hears h ON h.sample_id=s.id "
            "WHERE s.type IN ('TX', 'DISC') AND s.ok IN (0, 1) AND s.ts <= ? "
            "ORDER BY s.ts, s.id, h.kind, h.hop, h.pubkey, h.snr, h.rssi, h.remote_snr", (until + gap,))
        samples = []
        for _, group in groupby(rows, key=lambda row: row["id"]):
            first = next(group)
            sample = {key: first[key] for key in (*FIELDS, "id", "contributor", "contact", "ok")}
            sample["hears"] = []
            if first["kind"] is not None:
                sample["hears"].append({key: first[key] for key in HEARING_FIELDS})
                sample["hears"].extend({key: row[key] for key in HEARING_FIELDS} for row in group)
            samples.append(sample)
    finally:
        store.close()

    pings = [s for s in samples if s["type"] == "TX"] + probes(samples, gap, near)
    pings.sort(key=lambda s: (s["ts"], s["id"]))
    projection = Proj(50.5, 4.5)
    outcomes, kinds, folds = Counter(), Counter(), Counter()
    first_ts = last_ts = None
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as raw:
            temp = Path(raw.name)
            with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as compressed:
                for ping in pings:
                    ts = ping["ts"]
                    if not since <= ts < until:
                        continue
                    fold = fold_of(projection, ping["lat"], ping["lon"], opts)
                    answered = bool(ping["ok"])
                    record = {key: ping[key] for key in FIELDS}
                    record.update(schema_version=SCHEMA_VERSION, answered=answered,
                                  spatial_fold=fold, hears=ping["hears"])
                    compressed.write((json.dumps(record, separators=(",", ":"), allow_nan=False) + "\n").encode())
                    outcomes[answered] += 1
                    kinds[ping["type"]] += 1
                    folds[fold] += 1
                    first_ts = ts if first_ts is None else first_ts
                    last_ts = ts
        temp.replace(output)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return {"output": str(output), "schema_version": SCHEMA_VERSION, "rows": sum(outcomes.values()),
            "answered": outcomes[True], "unanswered": outcomes[False], "by_type": dict(kinds),
            "spatial_folds": dict(sorted(folds.items())), "first_ts": first_ts, "last_ts": last_ts}
