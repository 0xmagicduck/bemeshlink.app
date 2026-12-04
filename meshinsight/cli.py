"""Command line: collect raw packets from any source, analyse, render the dashboard."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from .analysis import Analyzer, persist
from .config import load_config
from .render import render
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
        cs = CoreScopeSource(src["url"], verbose=not args.quiet)
        try:
            cs.sync_observers(st)
            if src.get("seed_nodes", True) and not args.no_seed:
                cs.seed_nodes(st)
            cs.backfill_adverts(st, args.advert_backfill_hours)
            total[cs.name] = cs.collect(st, backfill_hours=args.backfill_hours)
        except RuntimeError as exc:   # one feed down must not stop the others
            print(f"[collect] {cs.name} failed: {exc}", file=sys.stderr)
            total[cs.name] = {"error": str(exc)}
    st.prune(float(cfg.get("retention_days", 7)))
    st.close()
    print(json.dumps(total))


def cmd_analyze(args, cfg):
    st = _store(args)
    if args.window_hours:
        cfg["window_hours"] = args.window_hours
    an = Analyzer(st, cfg)
    report = an.run()
    persist(st, an, report)
    st.close()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, default=list, separators=(",", ":")), encoding="utf-8")
    render(report, out / "index.html")
    s = report["score"]
    print(f"Health {s['value']}/100 (90% CI {s['ci'][0]}–{s['ci'][1]}) · "
          f"{report['meta']['counts']['packets']} packets / {report['meta']['counts']['observations']} observations · "
          f"{report['meta']['compute_s']} s → {out / 'index.html'}")


def cmd_run(args, cfg):
    cmd_collect(args, cfg)
    cmd_analyze(args, cfg)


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
        p.add_argument("--out", default="site", help="output folder (index.html + report.json)")
        p.add_argument("--window-hours", type=float, default=None)

    p = sub.add_parser("collect", help="fetch raw packets from the configured CoreScope feeds")
    coll(p)
    p.set_defaults(fn=cmd_collect)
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
    p = sub.add_parser("status", help="store statistics")
    p.set_defaults(fn=cmd_status)
    args = ap.parse_args(argv)
    cfg = load_config(args.config)
    args.fn(args, cfg)


if __name__ == "__main__":
    main()
