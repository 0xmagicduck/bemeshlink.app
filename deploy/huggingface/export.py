"""Publish a content-addressed model snapshot from a public BeMeshLink report."""
import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path


def select(mapping, fields):
    return {key: mapping[key] for key in fields.split() if key in mapping}


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                       separators=(",", ":")) + "\n").encode()


def export(report_path, destination):
    report = json.loads(report_path.read_bytes())
    meta = report["meta"]
    region = select(meta["region"], "code name name_fr lat lon")
    code = region.get("code", "be-bru")
    version = meta["version"]
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", code) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", version):
        raise ValueError("Invalid region or source version")
    computed_at = meta["computed_at"]
    timestamp = datetime.fromtimestamp(computed_at, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    validation = report["validation"]
    if validation["method"] != "prospective-frozen-grid":
        raise ValueError("Unexpected validation method")
    coverage = report.get("coverage") or {}
    grid = coverage.get("grid") or {}
    radio = report.get("radio") or {}
    wardrive = report.get("wardrive") or {}
    snapshot = {
        "schema_version": 1,
        "source": {**select(meta, "computed_at generated version schema_version"), "region": {**region, "code": code}},
        "validation": select(validation, "method ok reason window_days forecasts overall by_device by_distance campaigns limitations"),
        "coverage": {
            **select(coverage, "ok reason sigma_db devices share_50 share_80 expected_km2 area_km2"),
            "grid": select(grid, "device size step_km bounds encoding data"),
            "learned": select(coverage.get("learned") or {}, "ok applied tau max_up features trees device street_cv device_shift"),
        },
        "radio": {**select(radio, "band decode_threshold"), "model": {k: v for k, v in (radio.get("model") or {}).items() if k != "implausible"}},
        "learned": select(report.get("learned") or {}, "ok applied reason trained n_links n_heard cv"),
        "wardrive": {
            "counts": select(wardrive.get("tx") or {}, "n n_effective n_effective_handheld success external_antenna"),
            "scores": wardrive.get("scores", {}),
        },
    }
    data = json_bytes(snapshot)
    # a Space keeps every revision: a node's key published there could never be taken back
    if re.search(rb'"[0-9a-fA-F]{64}"', data):
        raise ValueError("The snapshot holds a node's public key")
    sha = hashlib.sha256(data).hexdigest()
    revision = f"v{version}-{code}-{timestamp}-{sha[:12]}"
    path = destination / "snapshots" / f"{revision}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_bytes() != data:
        raise ValueError(f"Existing snapshot differs: {revision}")
    path.write_bytes(data)
    index = destination / "snapshots" / "index.json"
    entries = json.loads(index.read_bytes()) if index.exists() else []
    if not any(item["revision"] == revision for item in entries):
        entries.append({"revision": revision, "sha256": sha, "computed_at": computed_at,
                        "version": version, "region": code, "label": region.get("name_fr", region.get("name", code))})
        entries.sort(key=lambda item: (item["computed_at"], item["revision"]), reverse=True)
        index.write_bytes(json_bytes(entries))
    return revision


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("space", type=Path)
    args = parser.parse_args()
    print(export(args.report, args.space))
