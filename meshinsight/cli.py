"""Command line: collect raw packets from any source, analyse, render the dashboard."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from .analysis import Analyzer, persist, rebuild_link_memory
from .archive import restore, snapshot
from .config import load_config
from .render import WEB, render, render_api
from .store import Store


def _store(args) -> Store:
    Path(args.db).parent.mkdir(parents=True, exist_ok=True)
    return Store(args.db, verify_signatures=not getattr(args, "no_verify", False))


def cmd_collect(args, cfg):
    from .sources.corescope import CoreScopeSource
    st = _store(args)
    total = {}
    for src in cfg["sources"]:
        if src.get("type") != "corescope" or src.get("enabled", True) is False:
            continue
        cs = CoreScopeSource(src["url"], name=src.get("name"), page_size=src.get("page_size", 1000),
                             verbose=not args.quiet)
        tasks = [("observers", lambda: cs.sync_observers(st))]
        if src.get("seed_nodes", True) and not args.no_seed:
            tasks.append(("nodes", lambda: cs.seed_nodes(st)))
        if args.advert_backfill_hours > 0:
            tasks.append(("adverts", lambda: cs.backfill_adverts(st, args.advert_backfill_hours)))
        tasks.append(("packets", lambda: cs.collect(st, backfill_hours=args.backfill_hours)))
        total[cs.name] = results = {}
        for label, fn in tasks:
            try:
                results[label] = fn()
            except RuntimeError as exc:
                print(f"[collect] {cs.name} {label}: {exc}", file=sys.stderr)
                results[label] = {"error": str(exc)}
    retention = cfg.get("retention_days", 7)
    if retention is not None:
        st.prune(float(retention))
    st.close()
    print(json.dumps(total))
    return not total or any("error" not in results["packets"] for results in total.values())


def cmd_analyze(args, cfg):
    st = _store(args)
    if args.window_hours:
        cfg["window_hours"] = args.window_hours
    local_grid = Path(args.db).with_name("terrain.json")
    default_grid = local_grid if local_grid.exists() else None
    region = cfg["region"]
    if default_grid is None and (region["lat"], region["lon"]) == (50.8503, 4.3517) and region["radius_km"] <= 18:
        default_grid = Path(__file__).with_name("brussels-eudem.json")
    cfg["terrain_file"] = args.terrain or cfg.get("terrain_file") or default_grid
    an = Analyzer(st, cfg)
    report = an.run()
    persist(st, an, report)
    st.close()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    from .alerts import alert_snapshot
    from .api import PUBLIC_ORIGIN, openapi
    with tempfile.TemporaryDirectory(dir=out) as temp:
        stage = Path(temp)
        (stage / "report.json").write_text(
            json.dumps(report, default=list, separators=(",", ":"), allow_nan=False), encoding="utf-8")
        render(report, stage / "index.html")
        render(report, stage / "index.en.html", lang="en")
        (stage / "api.html").write_text(render_api("fr", PUBLIC_ORIGIN), encoding="utf-8")
        (stage / "api.en.html").write_text(render_api("en", PUBLIC_ORIGIN), encoding="utf-8")
        (stage / "openapi.json").write_text(json.dumps(openapi(PUBLIC_ORIGIN), indent=2) + "\n", encoding="utf-8")
        (stage / "alerts.json").write_text(json.dumps(alert_snapshot(report), ensure_ascii=False), encoding="utf-8")
        (stage / "history.json").write_text(
            json.dumps(getattr(an, "history_file", None) or {"nodes": {}}, separators=(",", ":"), allow_nan=False), encoding="utf-8")
        (stage / "packets.json").write_text(
            json.dumps(getattr(an, "packets_file", None) or {"nodes": [], "observers": [], "packets": []},
                       separators=(",", ":"), ensure_ascii=False, allow_nan=False), encoding="utf-8")
        pwa = ("manifest.webmanifest", "manifest.en.webmanifest", "app-192.png", "app-512.png", "sw.js")
        for name in pwa:
            shutil.copyfile(WEB / name, stage / name)
        for name in (*pwa, "alerts.json", "history.json", "packets.json", "report.json", "openapi.json", "api.en.html", "api.html",
                     "index.en.html", "index.html"):
            (stage / name).replace(out / name)
    s = report["score"]
    print(f"Health {s['value']}/100 (90% CI {s['ci'][0]}–{s['ci'][1]}) · "
          f"{report['meta']['counts']['packets']} packets / {report['meta']['counts']['observations']} observations · "
          f"{report['meta']['compute_s']} s → {out / 'index.html'}")


def cmd_run(args, cfg):
    if not cmd_collect(args, cfg):
        sys.exit("All enabled packet feeds failed")
    cmd_analyze(args, cfg)


def cmd_backfill(args, cfg):
    from .sources.corescope import CoreScopeSource, iso_to_epoch
    start, end = iso_to_epoch(args.since), iso_to_epoch(args.until)
    if start is None or end is None or start >= end:
        sys.exit("Backfill requires ordered ISO timestamps (--since and --until)")
    cs = CoreScopeSource(args.url, page_size=args.page_size, verbose=not args.quiet)
    key = f"{cs.name}:backfill:{start}:{end}"
    st = _store(args)
    try:
        cur = float(st.get_cursor(key) or start)
        while cur < end:
            stop = min(cur + 6 * 3600, end)
            print(json.dumps(cs.fetch_window(st, cur - 1, stop, cursor_key=key)), flush=True)
            cur = stop
    finally:
        st.close()


def cmd_mqtt(args, cfg):
    from .sources.mqtt import run_mqtt
    st = _store(args)
    n = run_mqtt(st, args.host, args.port, args.topic or None, args.user, args.password, args.tls, args.duration)
    st.close()
    print(f"ingested {n} packets")


def cmd_companion(args, cfg):
    from .sources.companion import run_companion
    st = _store(args)
    n = run_companion(st, port=args.port, host=args.host, ble=args.ble, observer_id=args.observer_id,
                      lat=args.lat, lon=args.lon, duration_s=args.duration)
    st.close()
    print(f"ingested {n} packets")


def cmd_import(args, cfg):
    from .sources.jsonl import import_jsonl
    st = _store(args)
    ok, bad = import_jsonl(st, args.file, source=args.source, observer=args.observer)
    st.close()
    print(f"imported {ok} records ({bad} rejected)")


def cmd_status(args, cfg):
    st = _store(args)
    c = st.conn
    q = lambda sql, *a: c.execute(sql, a).fetchall()
    now = time.time()
    print("packets      ", q("SELECT COUNT(*) FROM packets")[0][0])
    print("observations ", q("SELECT COUNT(*) FROM observations")[0][0])
    print("  last 24 h  ", q("SELECT COUNT(*) FROM observations WHERE ts > ?", now - 86400)[0][0])
    for src, n, last in q("SELECT source, COUNT(*), MAX(ts) FROM observations GROUP BY source"):
        print(f"  {src:40s} {n:9d}  last {(now - last) / 60:6.1f} min ago")
    print("observers    ", q("SELECT COUNT(*) FROM observers")[0][0])
    for src, n in q("SELECT source, COUNT(*) FROM nodes GROUP BY source"):
        print(f"nodes {src:34s} {n}")
    print("adverts (sig ok/bad)", tuple(q("SELECT SUM(sig_ok=1), SUM(sig_ok=0) FROM adverts")[0]))
    print("runs         ", q("SELECT COUNT(*) FROM runs")[0][0])
    st.close()


def cmd_terrain(args, cfg):
    from urllib.error import URLError
    from .terrain import fetch
    region = cfg["region"]
    path = args.out or Path(args.db).with_name("terrain.json")
    radius = args.radius_km if args.radius_km is not None else float(region["radius_km"]) + 6
    try:
        data = fetch(path, (region["lat"], region["lon"]), radius, args.step_km, args.provider)
    except (OSError, ValueError, URLError) as exc:
        sys.exit(f"Elevation grid unavailable: {exc}")
    print(f"{data['size'][0]} × {data['size'][1]} elevation points → {path}")


def cmd_push_keys(args, cfg):
    from .alerts import generate_vapid
    try:
        public = generate_vapid(args.private_key)
    except (ImportError, OSError) as exc:
        sys.exit(f"Could not generate VAPID keys: {exc}")
    print(f"MESHINSIGHT_VAPID_PUBLIC={public}")


def cmd_api(args, cfg):
    from .api import Snapshot, serve
    snapshot = Snapshot(args.report)
    push = None
    if args.push_origin:
        from .alerts import Push, web_push_sender
        public_key = os.environ.get("MESHINSIGHT_VAPID_PUBLIC")
        private_key = os.environ.get("MESHINSIGHT_VAPID_PRIVATE")
        subject = os.environ.get("MESHINSIGHT_VAPID_SUBJECT")
        if not public_key or not private_key or not subject:
            sys.exit("Set MESHINSIGHT_VAPID_PUBLIC, MESHINSIGHT_VAPID_PRIVATE and MESHINSIGHT_VAPID_SUBJECT")
        try:
            push = Push(args.push_db, args.push_origin, public_key, web_push_sender(private_key, subject))
        except (ImportError, ValueError) as exc:
            sys.exit(f"Web Push setup failed: {exc}")
    try:
        serve(snapshot, args.host, args.port, push, args.mcp_origin, os.environ.get("MESHINSIGHT_MCP_TOKEN"))
    except KeyboardInterrupt:
        pass


def cmd_mcp(args, cfg):
    from .api import Snapshot
    from .mcp import serve_stdio
    serve_stdio(Snapshot(args.report))


def cmd_path_benchmark(args, cfg):
    from .path_benchmark import run_command

    run_command(args, cfg)


def cmd_path_ranker(args, cfg):
    from .path_rank_experiment import run_command

    run_command(args, cfg)


def cmd_path_evidence(args, cfg):
    from .path_evidence import run_command

    run_command(args)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="meshinsight", description="Packet-level MeshCore mesh health analytics")
    ap.add_argument("--config", default=None, help="JSON config overriding the defaults (region, sources, weights…)")
    ap.add_argument("--db", default="data/mesh.db", help="SQLite packet store")
    ap.add_argument("--quiet", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def coll(p):
        p.add_argument("--backfill-hours", type=float, default=24.0, help="first run: how far back to fetch everything")
        p.add_argument("--advert-backfill-hours", type=float, default=72.0, help="first run: adverts to learn node identities")
        p.add_argument("--no-seed", action="store_true", help="do not import the analyzer's node directory (fully independent)")
        p.add_argument("--no-verify", action="store_true", help="skip Ed25519 advert signature checks")

    def ana(p):
        p.add_argument("--out", default="site", help="output folder (French and English dashboard + report.json)")
        p.add_argument("--window-hours", type=float, default=None)
        p.add_argument("--terrain", type=Path, help="cached elevation grid (default: terrain.json beside the database)")

    p = sub.add_parser("collect", help="fetch raw packets from the configured CoreScope feeds")
    coll(p)
    p.set_defaults(fn=lambda args, cfg: cmd_collect(args, cfg) or sys.exit("All enabled packet feeds failed"))
    p = sub.add_parser("backfill", help="fetch historical CoreScope data in resumable six-hour slices")
    p.add_argument("--url", default="https://analyzer.on8ar.eu")
    p.add_argument("--since", required=True)
    p.add_argument("--until", required=True)
    p.add_argument("--page-size", type=int, default=1000)
    p.set_defaults(fn=cmd_backfill)
    p = sub.add_parser("analyze", help="analyse the local store and render the dashboard")
    ana(p)
    p.set_defaults(fn=cmd_analyze)
    p = sub.add_parser("run", help="collect + analyze (cron / CI entry point)")
    coll(p)
    ana(p)
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("mqtt", help="ingest a meshcoretomqtt broker stream (needs paho-mqtt)")
    p.add_argument("--host", required=True)
    p.add_argument("--port", type=int, default=1883)
    p.add_argument("--topic", action="append", help="default meshcore/+/+/packets (repeatable)")
    p.add_argument("--user")
    p.add_argument("--password", default=os.environ.get("MESHINSIGHT_MQTT_PASSWORD"),
                   help="or set MESHINSIGHT_MQTT_PASSWORD (keeps it out of the process list)")
    p.add_argument("--tls", action="store_true")
    p.add_argument("--duration", type=float, default=None, help="seconds (default: forever)")
    p.set_defaults(fn=cmd_mqtt)
    p = sub.add_parser("companion", help="use your own companion radio as an observer (needs meshcore)")
    p.add_argument("--port", help="serial port, e.g. /dev/ttyUSB0")
    p.add_argument("--host", help="TCP companion host")
    p.add_argument("--ble", help="BLE address")
    p.add_argument("--observer-id", help="override observer id (default: radio public key)")
    p.add_argument("--lat", type=float)
    p.add_argument("--lon", type=float)
    p.add_argument("--duration", type=float, default=None)
    p.set_defaults(fn=cmd_companion)
    p = sub.add_parser("import", help="import a JSONL packet log (raw hex + snr/rssi/ts/observer)")
    p.add_argument("file")
    p.add_argument("--source", default="jsonl")
    p.add_argument("--observer", default=None)
    p.set_defaults(fn=cmd_import)
    p = sub.add_parser("memory-rebuild", help="recount the resolver's link memory from the stored packets")
    p.add_argument("--days", type=int, default=7, choices=range(1, 31), metavar="1-30")
    p.set_defaults(fn=lambda args, cfg: print(json.dumps(rebuild_link_memory(_store(args), cfg, args.days))))
    p = sub.add_parser("path-benchmark", help="replay independently verified paths against resolver 2.6")
    p.add_argument("--synthetic", action="store_true", help="run a separate seeded simulation")
    p.add_argument("--seed", type=int, default=26, help="simulation seed")
    p.add_argument("--labels", type=Path, help="JSONL of independently verified paths in --db")
    p.add_argument("--history-db", type=Path, help="standalone SQLite snapshot from before calibration")
    p.add_argument("--history-as-of", help="time the history snapshot was frozen, with UTC offset")
    p.add_argument("--history-days", type=float, default=7, help="days of packet history to replay")
    p.add_argument("--calibration-from", help="first calibration day (YYYY-MM-DD, UTC)")
    p.add_argument("--test-from", help="first held-back test day (YYYY-MM-DD, UTC)")
    p.add_argument("--holdout", action="append", help="observer ID to hide in a separate replay (repeatable)")
    p.add_argument("--listening", type=Path, help="JSONL of verified observer listening intervals")
    terrain = p.add_mutually_exclusive_group()
    terrain.add_argument("--terrain", type=Path, help="elevation grid (default: bundled Brussels grid)")
    terrain.add_argument("--no-terrain", action="store_true", help="skip terrain features")
    p.add_argument("--threshold", type=float, default=0.8, help="minimum calibrated confidence to resolve a path")
    p.add_argument("--predictions", action="store_true", help="include ranked paths for each test label")
    p.set_defaults(fn=cmd_path_benchmark)
    p = sub.add_parser("path-evidence", help="find flood RX/TX chains in the public ON8AR observations")
    p.add_argument("--since", help="start of the ON8AR query (default: one hour before --until)")
    p.add_argument("--until", help="end of the ON8AR query (default: now)")
    p.add_argument("--capture", type=Path, action="append", help="replay a saved ON8AR /api/packets page (repeatable)")
    p.add_argument("--max-gap", type=float, default=5.0, help="maximum seconds between adjacent RX/TX events")
    p.set_defaults(fn=cmd_path_evidence)
    p = sub.add_parser("path-ranker", help="train, evaluate or run the experimental path ranker")
    ranker = p.add_subparsers(dest="action", required=True)
    for action, help_text in (("train", "fit and freeze models using development labels"),
                              ("evaluate", "score the frozen models on test labels"),
                              ("resolve", "display up to three routes per observed path for one packet")):
        p = ranker.add_parser(action, help=help_text)
        p.set_defaults(fn=cmd_path_ranker, labels=None, holdout=None, calibration_from=None,
                       validation_from=None, confidence_from=None, test_from=None)
        p.add_argument("--synthetic", action="store_true", help="reuse the seeded path benchmark")
        p.add_argument("--seed", type=int, default=26)
        p.add_argument("--history-db", type=Path, help="frozen pre-resolution SQLite snapshot")
        p.add_argument("--history-as-of", help="pre-resolution snapshot cutoff (ISO timestamp with offset)")
        p.add_argument("--history-days", type=float, default=7)
        p.add_argument("--listening", type=Path, help="verified listening intervals in benchmark JSONL format")
        terrain = p.add_mutually_exclusive_group()
        terrain.add_argument("--terrain", type=Path, help="elevation grid (default: bundled Brussels grid)")
        terrain.add_argument("--no-terrain", action="store_true")
        p.add_argument("--model", type=Path, required=action != "resolve", help="frozen JSON artifact")
        if action == "resolve":
            p.add_argument("--packet", type=str.lower, required=True, help="packet hash")
            p.add_argument("--at", help="replay clock (ISO timestamp with offset)")
            p.add_argument("--experimental", action="store_true", help="opt in to the learned ranking")
        else:
            p.add_argument("--labels", type=Path, help="development JSONL for train, frozen test JSONL for evaluate")
            p.add_argument("--holdout", action="append", help="observer unseen in the held-out fit (repeatable)")
            p.add_argument("--calibration-from", help="start of previously reserved development periods")
            p.add_argument("--validation-from", help="start of tuning (ISO timestamp with offset)")
            p.add_argument("--confidence-from", help="start of confidence validation (ISO timestamp with offset)")
            p.add_argument("--test-from", help="start of the frozen test (ISO timestamp with offset)")
            if action == "train":
                p.add_argument("--max-error", type=float, default=0.2, help="target selective error on validation")
                p.add_argument("--test-labels-sha256", help="commit to the test JSONL before training")
    p = sub.add_parser("status", help="store statistics")
    p.set_defaults(fn=cmd_status)
    p = sub.add_parser("snapshot", help="verify and archive the complete SQLite store")
    p.add_argument("folder", type=Path)
    p.set_defaults(fn=lambda args, cfg: print(json.dumps(snapshot(Path(args.db), args.folder))))
    p = sub.add_parser("restore", help="verify an archive and restore it to a new database path")
    p.add_argument("folder", type=Path)
    p.set_defaults(fn=lambda args, cfg: print(json.dumps(restore(args.folder, Path(args.db)))))
    p = sub.add_parser("terrain", help="cache regional elevations from a public API")
    p.add_argument("--out", type=Path)
    p.add_argument("--step-km", type=float, default=1.0)
    p.add_argument("--provider", choices=("open-meteo", "opentopodata"), default="open-meteo")
    p.add_argument("--radius-km", type=float)
    p.set_defaults(fn=cmd_terrain)
    p = sub.add_parser("serve", help="serve the JSON API for a published analysis snapshot")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8081)
    p.add_argument("--report", type=Path, default=Path("site/report.json"))
    p.add_argument("--mcp-origin", help="allow this Origin header on the MCP HTTP endpoint")
    p.add_argument("--push-origin", help="enable Web Push for this public HTTPS origin")
    p.add_argument("--push-db", type=Path, default=Path("data/push.db"))
    p.set_defaults(fn=cmd_api)
    p = sub.add_parser("push-keys", help="generate a new VAPID pair for optional Web Push")
    p.add_argument("private_key", type=Path, help="new path for the private PEM key")
    p.set_defaults(fn=cmd_push_keys)
    p = sub.add_parser("mcp", help="expose a published analysis snapshot over MCP stdio")
    p.add_argument("--report", type=Path, default=Path("site/report.json"))
    p.set_defaults(fn=cmd_mcp)
    args = ap.parse_args(argv)
    cfg = load_config(args.config)
    args.fn(args, cfg)


if __name__ == "__main__":
    main()
