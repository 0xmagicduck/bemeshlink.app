"""Coordinator commands for the opt-in compute pilot."""
from __future__ import annotations

import argparse
from io import BytesIO
import json
from pathlib import Path
import sys
from time import perf_counter, sleep

from .. import coverage
from ..config import load_config
from . import tasks
from .experiment import compare
from .service import spaces_from_env, store_from_env
from .store import QueueError


def work_units(report_path):
    report = json.loads(Path(report_path).read_bytes())
    if report["meta"]["region"].get("code") != "be" or not report["coverage"]["ok"]:
        raise ValueError("Un rapport national avec grille de couverture est requis")
    grid = report["coverage"]["grid"]
    raw = coverage.grid_bytes(grid)
    if len(raw) != grid["size"] ** 2:
        raise ValueError("Dimensions de grille invalides")
    snapshot = tasks.digest(raw)
    for index, tile in enumerate(tasks.tiles(raw)):
        yield tasks.digest(tasks.encode([snapshot, index])), tile


def expected_for(units):
    hist = [0] * tasks.BIN_COUNT
    nodata = 0
    for _, task in units:
        local = tasks.execute(task)
        hist = [a + b for a, b in zip(hist, local["histogram"])]
        nodata += local["nodata"]
    return {"version": 1, "histogram": hist, "nodata": nodata}


def cycle(store, spaces, report, *, wait=1200, poll=10, resource="cpu", sleeper=sleep, clock=perf_counter):
    """One production round: enqueue the published grid, wait for the workers, verify parity.

    The national report is already live; whatever happens here only adds a QA verdict.
    """
    start = clock()
    units = list(work_units(report))
    ids = [store.enqueue(unit, task, resource, True, spaces.put) for unit, task in units]
    retired = store.retire(ids)
    while True:
        states = store.states(ids)
        if all(state == "validated" for state in states.values()):
            result = assemble(store, spaces, ids, expected_for(units))
            return {"status": "verified", "jobs": len(ids), "retired": retired,
                    "seconds": round(clock() - start, 2), "result_bytes": result["result_bytes"]}
        stuck = sorted({state for state in states.values() if state in ("failed", "quarantined")})
        if stuck or clock() - start >= wait:
            pending = sum(state != "validated" for state in states.values())
            return {"status": "incomplete", "jobs": len(ids), "pending": pending, "blocked": stuck,
                    "retired": retired, "seconds": round(clock() - start, 2)}
        sleeper(poll)


def assemble(store, spaces, ids, expected):
    hist = [0] * tasks.BIN_COUNT
    nodata = 0
    transfers = 0
    with store.connect() as conn:
        for job in dict.fromkeys(ids):
            row = conn.execute("SELECT status,result_key,result_hash,expected FROM jobs WHERE id=?", (job,)).fetchone()
            if row is None or row["status"] != "validated":
                raise ValueError("Ensemble incomplet. Le dernier rapport reste en service.")
            sink = BytesIO()
            transfers += spaces.get_to(row["result_key"], sink, tasks.MAX_RESULT)
            raw = sink.getvalue()
            result = json.loads(raw)
            if tasks.digest(raw) != row["result_hash"] or not tasks.validate(result, json.loads(row["expected"])):
                raise ValueError("Résultat validé introuvable ou altéré")
            hist = [a + b for a, b in zip(hist, result["histogram"])]
            nodata += result["nodata"]
    if {"version": 1, "histogram": hist, "nodata": nodata} != expected:
        raise ValueError("Parité de l’histogramme national non établie")
    return {"version": 1, "histogram": hist, "nodata": nodata, "result_bytes": transfers}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="initialize the independent SQLite or PostgreSQL schema")
    community = commands.add_parser("migrate-community", help="initialize leaderboard consent and provenance")
    community.add_argument("--wardrive-db", help="existing wardriving ingestion database; omit for compute only")
    enqueue = commands.add_parser("enqueue", help="submit QA tiles from a national report")
    enqueue.add_argument("report")
    enqueue.add_argument("--public-input", action="store_true", help="certify that the grid is already public")
    enqueue.add_argument("--resource", choices=("cpu", "gpu"), default="cpu")
    check = commands.add_parser("assemble", help="verify the complete QA result against the same report")
    check.add_argument("report")
    check.add_argument("manifest", help="JSON returned by enqueue")
    upkeep = commands.add_parser("maintain", help="expire leases and forget old map tiles nobody is credited for")
    upkeep.add_argument("--config", help="configuration whose compute.retention_days also forgets volunteers long gone")
    hide = commands.add_parser("ranking-hide", help="take someone out of the public rankings, at their request")
    hide.add_argument("name", help="the alias or nickname shown")
    hide.add_argument("--show", action="store_true", help="put them back")
    hide.add_argument("--config")
    hide.add_argument("--wardrive-db", help="needed for a wardriver-… alias, with the origin's wardriving secrets in the environment")
    rounds = commands.add_parser("cycle", help="QA: enqueue the published national grid, wait and verify")
    rounds.add_argument("report")
    rounds.add_argument("--wait", type=int, default=1200, help="seconds to wait for the workers")
    bench = commands.add_parser("compare-tiles", help="test private coverage snapshot parity")
    bench.add_argument("snapshot")
    bench.add_argument("--rows", type=int, default=16)
    bench.add_argument("--processes", type=int, default=2)
    offload = commands.add_parser("offload", help="run one job on a trusted worker: JOB bytes in, OUT bytes out")
    offload.add_argument("category")
    offload.add_argument("job")
    offload.add_argument("out")
    offload.add_argument("--resource", choices=("cpu", "gpu", "any"), default="gpu")
    offload.add_argument("--runtime", type=int, required=True)
    offload.add_argument("--priority", type=int, default=0)
    offload.add_argument("--gpu-memory-mb", type=int)
    args = parser.parse_args()
    if args.command == "offload":       # for recon.py, whose interpreter has torch but not the queue
        from . import offload as remote_job
        raw = remote_job.run(args.category, Path(args.job).read_bytes(), resource=args.resource,
                             needs={"gpu_memory_mb": args.gpu_memory_mb} if args.gpu_memory_mb else None,
                             priority=args.priority, runtime=args.runtime)
        if raw is None:
            sys.exit(1)
        Path(args.out).write_bytes(raw)
        return
    store = store_from_env()
    if args.command == "migrate":
        store.migrate()
        return
    if args.command == "migrate-community":
        from contextlib import closing, nullcontext
        from ..wardrive import WardriveStore
        from .community import migrate
        with (closing(WardriveStore(args.wardrive_db)) if args.wardrive_db else nullcontext()) as wardrive:
            migrate(store, wardrive)
        return
    if args.command == "maintain":
        store.sweep()
        days = load_config(args.config)["compute"]["retention_days"]
        print(json.dumps({"status": "ok", "pruned": store.prune(), **({"aged": store.age(days)} if days is not None else {})}), flush=True)
        return
    if args.command == "ranking-hide":
        from . import community
        owners = community.wardrivers(args.wardrive_db, load_config(args.config)) if args.wardrive_db else ()
        try:
            print(json.dumps({"hidden": not args.show, "boards": community.set_hidden(store, args.name, not args.show, owners)}))
        except QueueError as exc:
            sys.exit(str(exc))
        return
    if args.command == "compare-tiles":
        result = compare(args.snapshot, rows=args.rows, processes=args.processes)
        print(json.dumps(result, indent=2))
        if result["different_cells"] or result["different_metrics"]:
            raise SystemExit(1)
        return
    spaces = spaces_from_env()
    if args.command == "cycle":
        if not Path(args.report).exists():
            print(json.dumps({"status": "skipped", "reason": "no published report"}), flush=True)
            return
        try:
            outcome = cycle(store, spaces, args.report, wait=args.wait)
        except ValueError as exc:
            # A parity or integrity failure is the one result worth an alert in the runtime log.
            print(json.dumps({"status": "rejected", "reason": str(exc)}), flush=True)
            sys.exit(1)
        print(json.dumps(outcome), flush=True)
        return
    start = perf_counter()
    if args.command == "enqueue":
        ids = []
        input_bytes = 0
        for unit, task in work_units(args.report):
            ids.append(store.enqueue(unit, task, args.resource, args.public_input, spaces.put))
            input_bytes += len(tasks.encode(task))
        print(json.dumps({"jobs": ids, "input_bytes": input_bytes, "enqueue_seconds": perf_counter() - start}))
    else:
        units = list(work_units(args.report))
        ids = json.loads(Path(args.manifest).read_bytes())["jobs"]
        expected = expected_for(units)
        if len(set(ids)) != len(units):
            raise ValueError("Taille du manifeste différente du rapport")
        expected_ids = [tasks.job_id(unit, tasks.digest(tasks.encode(task))) for unit, task in units]
        if ids != expected_ids:
            raise ValueError("Le manifeste appartient à un autre instantané")
        result = assemble(store, spaces, ids, expected)
        print(json.dumps({**result, "assembly_seconds": perf_counter() - start}))


if __name__ == "__main__":
    main()
