"""Provision and publish the Belgian dashboards on the origin server (Droplet or home)."""
from __future__ import annotations

import argparse
import fcntl
import grp
import os
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from meshinsight.belgium import DOMAIN, REGIONS, origin
from meshinsight.config import load_config
from meshinsight.directory import publish

ROOT = Path("/srv/brumesh")
CONFIG = Path("/etc/brumesh")
CADDY = Path("/etc/caddy/brumesh-regions")
INSTANCES = tuple(code for code in REGIONS if code != "be-bru")


def paths(code):
    base = ROOT / "regions" / code
    return base / "data", base / "site"


def setup(scheme=""):
    import pwd

    uid = pwd.getpwnam("brumesh").pw_uid
    gid = grp.getgrnam("caddy").gr_gid
    CADDY.mkdir(parents=True, exist_ok=True)
    env = CONFIG / "regions"
    env.mkdir(exist_ok=True)
    sites = []
    for port, code in enumerate(INSTANCES, start=8090):
        data, site = paths(code)
        for directory, mode in ((data, 0o700), (site, 0o2750)):
            directory.mkdir(parents=True, exist_ok=True)
            os.chown(directory, uid, gid)
            directory.chmod(mode)
        host = REGIONS[code]["host"]
        portal = "\timport mesh-national\n" if code == "be" else ""
        home = "belgium.html" if code == "be" else "index.html"
        sites.append(f"{scheme}{host}.{DOMAIN} {{\n\timport mesh-dashboard {site} {port}\n"
                     f"\timport mesh-regional-health {port}\n\timport mesh-home {home}\n{portal}}}\n")
        brand = shlex.quote(REGIONS[code]["brand"])
        (env / f"{code}.env").write_text(
            f"MESH_PORT={port}\nMESH_ORIGIN={origin(code)}\nMESH_BRAND={brand}\n", encoding="utf-8"
        )
    (CADDY / "sites.caddy").write_text("\n".join(sites), encoding="utf-8")
    print(" ".join(f"brumesh-region-api@{code}.service" for code in INSTANCES))


def render_region(code):
    data, site = paths(code)
    args = [
        sys.executable, "-m", "meshinsight", "--config", str(CONFIG / "config.json"),
        "--db", str(data / "state.db"), "analyze", "--region-code", code,
        "--observations-db", str(ROOT / "data" / "mesh.db"), "--out", str(site),
    ]
    if code == "be" and (workers := os.environ.get("BRUMESH_NATIONAL_WORKERS")):
        args += ["--workers", workers]
    return subprocess.run(args, check=False).returncode


def render_regions(codes):
    # Kubernetes accepts manually created Jobs even while a scheduled Job owns the volume.
    lock_path = ROOT / "regions/.render.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("A regional analysis is already running", file=sys.stderr)
            return
        ordered = sorted(codes, key=lambda code: (paths(code)[1] / "report.json").is_file())
        # One analysis per core: the server is dedicated, and the unit's Nice keeps collection first.
        capacity = int(os.environ.get("BRUMESH_REGION_WORKERS", os.cpu_count() or 1))
        workers = max(1, min(len(ordered), capacity))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            failures = [code for code, result in zip(ordered, pool.map(render_region, ordered)) if result]
        if failures:
            sys.exit("Regional analyses failed: " + ", ".join(failures))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    setup_cmd = sub.add_parser("setup")
    setup_cmd.add_argument("--plain-http", action="store_true",
                           help="serve plain HTTP behind the relay instead of HTTPS")
    sub.add_parser("directory")
    batch = sub.add_parser("render")
    batch.add_argument("codes", nargs="*", metavar="REGION")
    args = parser.parse_args()
    if args.action == "setup":
        setup("http://" if args.plain_http else "")
    elif args.action == "directory":
        publish(paths("be")[1], load_config(str(CONFIG / "config.json")))
    else:
        if unknown := set(args.codes) - set(INSTANCES):
            parser.error("Unknown regional instance: " + ", ".join(sorted(unknown)))
        render_regions(args.codes or INSTANCES)
