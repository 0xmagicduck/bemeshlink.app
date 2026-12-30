"""Command line: collect raw packets from any source, analyse, render the dashboard."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import sys
import tempfile
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

from . import database, privacy
from .analysis import Analyzer, backfill_sure_hours, persist, rebuild_link_memory, without_gone
from .archive import restore, snapshot
from .belgium import REGIONS, configure as configure_region, origin as region_origin
from .config import enabled_sources, load_config, on_terms
from .geo import haversine_km
from .render import (API_PAGES, ESPTOOL, FLASH_PAGES, MAP_ASSETS, OFFICE, PHONE, PRIVACY_PAGES, SOLAR_PAGES, TROPO_PAGES, WEB, dashboard_view, pack, publish_vendor, render, render_404, render_api,
                     render_flash, render_privacy, render_solar, render_tropo)
from .store import Store


def _store(args, cfg=None) -> Store:
    """The packet store; a command that ingests passes ``cfg``, whose ``ciphertext_days`` the store applies."""
    days = (cfg or {}).get("ciphertext_days")
    if days is not None and not 0 <= days < float("inf"):
        sys.exit("ciphertext_days must be null or a number of days, 0 or more")
    Path(args.db).parent.mkdir(parents=True, exist_ok=True)
    st = Store(args.db, verify_signatures=not getattr(args, "no_verify", False))
    st.ciphertext_days = days
    return st


def cmd_memory_rebuild(args, cfg):
    if code := getattr(args, "region_code", None):
        cfg = configure_region(cfg, code)
    st = _store(args)
    if observations_db := getattr(args, "observations_db", None):
        st.attach_observations(observations_db)
    try:
        print(json.dumps(rebuild_link_memory(st, cfg, args.days)))
    finally:
        st.close()


def cmd_learn_history(args, cfg):
    from .analysis import backfill_link_history
    if code := getattr(args, "region_code", None):
        cfg = configure_region(cfg, code)
    st = _store(args)
    if observations_db := getattr(args, "observations_db", None):
        st.attach_observations(observations_db)
    try:
        days = backfill_link_history(st, cfg, args.days, log=None if args.quiet else lambda line: print(json.dumps(line), file=sys.stderr))
        print(json.dumps({"added": len(days), "days_kept": len(st.link_day_ends())}))
    finally:
        st.close()


def _corescopes(cfg, quiet, live=False):
    """[(source, its config entry)] of the enabled CoreScope feeds. While live, one attempt per
    request, and a short one after the first source: they are polled in turn, the next round is the new attempt.
    Someone else pays for these servers: a minute of rest between two requests unless ``gap_s`` says less."""
    from .sources.corescope import CoreScopeSource
    feeds = []
    for src in enabled_sources(cfg, "corescope"):
        patient = not live or not feeds
        limits = {key: float(src[key]) for key in ("interval_s", "timeout_s", "gap_s") if src.get(key) is not None}
        if not all(0 < v < 86400 for v in limits.values()):
            sys.exit(f"{src['url']}: interval_s, timeout_s and gap_s must be positive numbers of seconds")
        feeds.append((CoreScopeSource(
            src["url"], name=src.get("name"), page_size=src.get("page_size", 1000), verbose=not quiet,
            timeout=limits.get("timeout_s", 90 if patient else 15), attempts=1 if live else 3,
            interval_s=limits.get("interval_s"), polite_delay=limits.get("gap_s", 60.0), api_key=_api_key(src)), src))
    return feeds


def _api_key(src):
    """The key of a CoreScope source from the environment; "" when the entry needs one and it is not set."""
    return os.environ.get(src["api_key_env"], "").strip() if src.get("api_key_env") else None


def _source_order(cfg):
    """The names of the enabled packet feeds as the store knows them, most trusted first."""
    from .sources.corescope import CoreScopeSource
    from .sources.mqtt import source_name
    return [source_name(src) if src["type"] == "mqtt" else CoreScopeSource(src["url"], name=src.get("name")).name
            for src in enabled_sources(cfg, "corescope", "mqtt") if src.get("host" if src["type"] == "mqtt" else "url")]


def cmd_collect(args, cfg):
    st = _store(args, cfg)
    st.source_order = _source_order(cfg)
    total = {}
    for cs, src in _corescopes(cfg, args.quiet):
        tasks = [("observers", lambda: cs.sync_observers(st))] if src.get("observers", True) else []
        if src.get("seed_nodes", True) and not args.no_seed:
            tasks.append(("nodes", lambda: cs.seed_nodes(st)))
        if args.advert_backfill_hours > 0:
            tasks.append(("adverts", lambda: cs.backfill_adverts(st, args.advert_backfill_hours)))
        tasks.append(("packets", lambda: cs.collect(st, backfill_hours=args.backfill_hours)))
        total[cs.name] = results = {}
        for label, fn in tasks:
            try:
                results[label] = fn()
            except Exception as exc:      # one source's trouble is not the others'
                st.rollback()
                print(f"[collect] {cs.name} {label}: {exc}", file=sys.stderr)
                results[label] = {"error": str(exc)}
    retention = cfg.get("retention_days", 7)
    if retention is not None:
        st.prune(float(retention))
    st.age_ciphertext(time.time())
    st.close()
    print(json.dumps(total))
    return not total or any("error" not in results["packets"] for results in total.values())


def _wardrive_db(args, cfg) -> str | None:
    """Wardriving uploads (wardrive.py): beside the packet store, or beside the shared collector database."""
    path = getattr(args, "wardrive_db", None) or cfg.get("wardrive_db")
    if path is None:
        for base in (args.db, getattr(args, "observations_db", None)):
            if base and database.exists(Path(base).with_name("wardrive.db")):
                path = Path(base).with_name("wardrive.db")
                break
    return str(path) if path else None


def cmd_locate(args, cfg):
    """Where the repeaters seem to be, for the operator's eyes: the one place that shows estimated
    coordinates. A repeater that declares no position is listed without any."""
    if args.region_code:
        cfg = configure_region(cfg, args.region_code)
    cfg["wardrive_db"] = _wardrive_db(args, cfg)
    with closing(_store(args)) as st:
        if args.observations_db:
            st.attach_observations(args.observations_db)
        an = Analyzer(st, cfg)
        an.load()
        an.localize()
    asked = [a.lower() for a in args.node]
    rows = [(an.nodes[pk].name or "", pk, loc) for pk, loc in an.locations.items()]
    print("key\tname\tstatus\tapplied\tmethod\tsources\tanchors\tradius50_km\tradius80_km\tshift_km\testimate")
    for name, pk, loc in sorted(rows, key=lambda r: (r[0].lower(), r[1])):
        if asked and not any(pk.startswith(a) or a in name.lower() for a in asked):
            continue
        places = [p for p in loc.get("places", ()) if p["share"] >= 0.1]
        at = [f"{loc['lat']:.4f},{loc['lon']:.4f}"] if "lat" in loc else []
        if len(places) > 1 or not at:
            at += [f"{p['lat']:.4f},{p['lon']:.4f} ({p['share']:.0%})" for p in places]
        print(pk[:12], " ".join(name.split()), loc["status"], "yes" if loc["applied"] else "no", loc.get("method", "-"),
              "+".join(loc.get("sources", ())) or "-", *(loc.get(k, "-") for k in ("anchors", "radius50_km", "radius80_km", "shift_km")),
              " ".join(at) or "-", sep="\t")
    print(" · ".join(f"{n} {status}" for status, n in Counter(loc["status"] for *_, loc in rows).most_common()), file=sys.stderr)


def cmd_analyze(args, cfg):
    code = getattr(args, "region_code", None)
    if code:
        cfg = configure_region(cfg, code)
    if getattr(args, "workers", None) is not None:
        cfg["workers"] = args.workers
    from .parallel import worker_count
    worker_count(cfg.get("workers"))  # validate before opening the store
    st = _store(args)
    if observations_db := getattr(args, "observations_db", None):
        st.attach_observations(observations_db)
    if args.window_hours:
        cfg["window_hours"] = args.window_hours
    # terrain and clutter: a regional grid beside the database or given, else the Belgian
    # landscape grid (landscape.py) wherever it covers the region, else the Brussels grids
    from .landscape import DEFAULT_PATH as LANDSCAPE
    landscape = cfg.get("landscape_file")
    if landscape is None and "landscape_file" not in cfg:
        # beside the database, beside the collector database (regional instances), or shipped
        for base in (Path(args.db), observations_db, LANDSCAPE):
            if base and (cand := Path(base).with_name(LANDSCAPE.name)).exists():
                landscape = str(cand)
                break
    cfg["landscape_file"] = landscape
    region = cfg["region"]
    local_grid = Path(args.db).with_name("terrain.json")
    default_grid = local_grid if local_grid.exists() else None
    if (default_grid is None and not landscape and (region["lat"], region["lon"]) == (50.8503, 4.3517)
            and region["radius_km"] <= 18):
        default_grid = Path(__file__).with_name("brussels-eudem.json")
    cfg["terrain_file"] = args.terrain or cfg.get("terrain_file") or default_grid
    local_clutter = Path(args.db).with_name("clutter.json")
    default_clutter = local_clutter if local_clutter.exists() else None
    if (default_clutter is None and not landscape and region["radius_km"] <= 20
            and haversine_km(region["lat"], region["lon"], 50.8503, 4.3517) <= 5):
        default_clutter = Path(__file__).with_name("brussels-clutter.json")    # Brussels and its regional instance
    cfg["clutter_file"] = getattr(args, "clutter", None) or cfg.get("clutter_file") or default_clutter
    cfg["wardrive_db"] = _wardrive_db(args, cfg)
    if experiment := getattr(args, "coverage_experiment", None):
        cfg["coverage_experiment"] = experiment
    if hours := backfill_sure_hours(st, cfg["radio"]):
        print(f"[liveness] {hours} stored hours recounted from two-byte hops", file=sys.stderr)
    an = Analyzer(st, cfg)
    report = an.run()
    hidden = {*an.hidden, *privacy.blocked(st.conn)}    # also the keys blocked while this ran
    report = privacy.scrub_analysis(an, report, hidden)
    persist(st, an, report)
    from . import assistant, repeaters, support, tropo
    air = tropo.update(st, an) if cfg["tropo"]["enabled"] is True else None
    st.close()
    report = without_gone(an, report)
    report["meta"]["region"]["node_page"] = cfg["privacy"]["self_service"] is True    # the menu links to it
    report["meta"]["region"]["tropo"] = cfg["tropo"]["enabled"] is True               # and to this one
    report["meta"]["region"]["channels"] = cfg["channels"]["enabled"] is True
    report["meta"]["region"]["sky"] = cfg["sky"]["enabled"] is True                   # the 3D map then asks for it
    report["meta"]["region"]["repeater_page"] = repeaters.active(cfg)                 # the menu and each repeater link to it
    report["meta"]["region"]["scans"] = repeaters.scanning(cfg)                       # the 3D map asks for the owners' models
    ask, human = assistant.active(cfg), support.active(cfg)
    report["meta"]["region"]["support_page"] = human                                  # the menu links to /support
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    from .alerts import alert_snapshot
    from .api import PUBLIC_ORIGIN, openapi
    origin = region_origin(code) if code else PUBLIC_ORIGIN
    published = origin if code == "be" else ""      # the national site: only its address answers with these pages
    brand = report["meta"]["region"].get("brand", "BeMeshLink")
    with tempfile.TemporaryDirectory(dir=out) as temp:
        stage = Path(temp)
        (stage / "report.json").write_text(
            json.dumps(report, default=list, separators=(",", ":"), allow_nan=False), encoding="utf-8")
        view = dashboard_view(report)
        for name, slim in (("dashboard.v2.json", pack(view)), ("dashboard.json", view)):
            (stage / name).write_text(json.dumps(slim, default=list, separators=(",", ":"), allow_nan=False), encoding="utf-8")
        render(report, stage / "index.html", ask=ask, support=human)
        render(report, stage / "index.nl.html", lang="nl", ask=ask, support=human)
        render(report, stage / "index.en.html", lang="en", ask=ask, support=human)
        for lang, page in API_PAGES.items():
            (stage / page).write_text(render_api(lang, origin, brand), encoding="utf-8")
        (stage / "404.html").write_text(render_404(brand), encoding="utf-8")
        for lang, page in FLASH_PAGES.items():
            (stage / page).write_text(render_flash(lang, brand, published), encoding="utf-8")
        for lang, page in SOLAR_PAGES.items():
            (stage / page).write_text(render_solar(lang, brand, published), encoding="utf-8")
        if cfg["tropo"]["enabled"] is True:
            for lang, page in TROPO_PAGES.items():
                (stage / page).write_text(render_tropo(lang, brand, published), encoding="utf-8")
        if air:
            (stage / "tropo.json").write_text(json.dumps(air, separators=(",", ":"), allow_nan=False), encoding="utf-8")
        for lang, page in PRIVACY_PAGES.items():
            (stage / page).write_text(render_privacy(lang, cfg, brand, published), encoding="utf-8")
        (stage / "openapi.json").write_text(json.dumps(openapi(origin, brand), indent=2) + "\n", encoding="utf-8")
        (stage / "alerts.json").write_text(json.dumps(alert_snapshot(report), ensure_ascii=False), encoding="utf-8")
        (stage / "history.json").write_text(
            json.dumps(getattr(an, "history_file", None) or {"nodes": {}}, separators=(",", ":"), allow_nan=False), encoding="utf-8")
        (stage / "packets.json").write_text(
            json.dumps(getattr(an, "packets_file", None) or {"nodes": [], "observers": [], "packets": []},
                       separators=(",", ":"), ensure_ascii=False, allow_nan=False), encoding="utf-8")
        for page in ("report.json", "dashboard.json", "dashboard.v2.json", "alerts.json", "history.json", "packets.json",
                     "index.html", "index.nl.html", "index.en.html"):
            if hidden and (found := privacy.leaks((stage / page).read_text(encoding="utf-8"), hidden, page.endswith(".html"))):
                sys.exit(f"{page} still names the hidden node {found[:8]}: nothing published, the previous report stays")
        pwa = ("manifest.webmanifest", "manifest.nl.webmanifest", "manifest.en.webmanifest", "app-192.png", "app-512.png", "sw.js")
        for name in pwa:
            if code and name.endswith(".webmanifest"):
                manifest = json.loads((WEB / name).read_text(encoding="utf-8"))
                region_name = cfg["region"].get(f"name_{manifest['lang']}", cfg["region"]["name"])
                manifest.update(name=f"{brand}", short_name=brand, description=f"MeshCore · {region_name}")
                if code == "be" and manifest["lang"] == "fr":
                    manifest["start_url"] = "index.html"
                (stage / name).write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            else:
                shutil.copyfile(WEB / name, stage / name)
        for name in (*MAP_ASSETS.values(), *OFFICE.values(), ESPTOOL, *PHONE):
            shutil.copyfile(WEB / name, stage / name)
        publish_vendor(stage, out)
        for name in (*pwa, *FLASH_PAGES.values(), *SOLAR_PAGES.values(), *PRIVACY_PAGES.values(), "alerts.json", "history.json", "packets.json", "report.json", "dashboard.json", "dashboard.v2.json", "openapi.json", *API_PAGES.values(), "404.html",
                     "index.nl.html", "index.en.html", "index.html"):
            (stage / name).replace(out / name)
        for name in (*TROPO_PAGES.values(), "tropo.json"):      # none of them when the forecast is off
            if (stage / name).exists():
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
    url = args.url.rstrip("/")
    src = next((s for s in enabled_sources(cfg, "corescope") if (s.get("url") or "").rstrip("/") == url), None) or on_terms({"type": "corescope", "url": url})
    cs = CoreScopeSource(args.url, page_size=args.page_size, verbose=not args.quiet,
                         polite_delay=float(src.get("gap_s") or 60.0), api_key=_api_key(src))
    key = f"{cs.name}:backfill:{start}:{end}"
    st = _store(args, cfg)
    try:
        cur = float(st.get_cursor(key) or start)
        while cur < end:
            stop = min(cur + 6 * 3600, end)
            print(json.dumps(cs.fetch_window(st, cur - 1, stop, cursor_key=key)), flush=True)
            cur = stop
    finally:
        st.close()


def cmd_mqtt(args, cfg):
    from .sources.mqtt import DEFAULT_HOST, run_mqtt
    host = args.host or DEFAULT_HOST
    websocket_path = args.websocket_path or ("/mqtt" if args.host is None else None)
    tls = args.tls or args.host is None
    port = args.port if args.port is not None else (443 if websocket_path and tls else 1883)
    if args.retention_days is not None and not 0 < args.retention_days < float("inf"):
        sys.exit("MQTT retention must be positive and finite")
    st = _store(args, cfg)
    if args.blocklist_db:
        st.blocklist = privacy.Blocklist(args.blocklist_db)
    try:
        n = run_mqtt(st, host, port, args.topic, args.user, args.password, tls, args.duration,
                     websocket_path=websocket_path, retention_days=args.retention_days)
    finally:
        st.close()
    print(f"ingested {n} packets")


def live_collect(st, sources, interval=300.0, duration=None, log=None, overlap_min=2.0,
                 retention_days=None, prune_interval=3600.0, directories=(), pending=None, streams=()):
    """Poll every source's incremental cursor until stopped: the continuous counterpart
    of cmd_collect, without advert backfill (``collect`` does that once).
    Retention pruning runs here hourly, so no second collector needs to share the cursor.

    Each source is polled every ``interval_s`` of its own (``interval`` otherwise) and waits twice as long
    after each failure, up to 15 min (2 min for the first source, whose return matters most). ``directories``:
    (label, task(store), every seconds), run at the start and then on their own clock, again a minute after a
    failure. ``pending`` is the queue the MQTT ``streams`` fill, drained between the polls.

    A failure is the source's: rolled back, logged, tried again. Only a lost database connection ends the
    loop (Store.rollback), so that whoever supervises it starts a process with a fresh one."""
    if interval <= 0:
        raise ValueError("live interval must be positive")
    deadline = time.monotonic() + duration if duration is not None else None
    last_prune = time.monotonic()
    cycles = 0
    every = [getattr(cs, "interval_s", None) or interval for cs in sources]
    # a source at rest is left for later, not waited for: the brokers' receptions are drained meanwhile
    wait, due = list(every), [max(last_prune, getattr(cs, "free_at", 0.0)) for cs in sources]
    directory_due = [last_prune] * len(directories)

    def failed(label, exc):
        if rollback := getattr(st, "rollback", None):
            rollback()
        if log:
            log(f"{label}: {type(exc).__name__}: {exc}" if not isinstance(exc, RuntimeError) else f"{label}: {exc}")

    while deadline is None or time.monotonic() < deadline:
        for i, (label, task, period) in enumerate(directories):
            if time.monotonic() >= directory_due[i]:
                try:
                    task(st)
                    directory_due[i] = time.monotonic() + period
                except Exception as exc:
                    failed(label, exc)
                    directory_due[i] = time.monotonic() + min(60.0, period)
        for i, cs in enumerate(sources):
            if time.monotonic() < due[i]:
                continue
            try:
                stats = cs.collect(st, backfill_hours=1.0, overlap_min=overlap_min)
            except Exception as exc:
                failed(cs.name, exc)
                wait[i] = min(2 * wait[i], max(every[i], 900.0 if i else 120.0))
                due[i] = time.monotonic() + wait[i]
                continue
            wait[i] = every[i]
            due[i] = time.monotonic() + wait[i]
            cycles += 1
            if log and (stats.get("new_packets") or stats.get("observations")):
                log(f"{cs.name}: {stats['observations']} observations")
        if time.monotonic() - last_prune >= prune_interval:
            try:
                if retention_days is not None:
                    st.prune(float(retention_days))
                st.age_ciphertext(time.time())
            except Exception as exc:
                failed("prune", exc)
            last_prune = time.monotonic()
        if deadline is not None and time.monotonic() >= deadline:
            break
        until = min([*due, *directory_due, time.monotonic() + min(interval, 60.0), *([deadline] if deadline is not None else [])])
        if pending is None:
            time.sleep(max(0.0, until - time.monotonic()))
            continue
        from .sources.mqtt import drain
        try:
            drain(st, pending, until)
            for stream in streams:
                stream.log_stats(st)
        except Exception as exc:
            failed("mqtt", exc)
    return cycles


OBSERVERS_EVERY_S, NODES_EVERY_S = 600.0, 3600.0      # how often the live collector re-reads a source's directories


def cmd_live(args, cfg):
    from queue import Queue
    from .sources.mqtt import streams_from_config
    if args.interval <= 0 or (args.duration is not None and args.duration <= 0):
        sys.exit("Live collection requires a positive --interval and --duration")
    feeds = _corescopes(cfg, args.quiet, live=True)
    directories = []
    for cs, src in feeds:
        if src.get("observers", True):
            directories.append((f"{cs.name} observers", cs.sync_observers, OBSERVERS_EVERY_S))
        if src.get("seed_nodes", True):
            directories.append((f"{cs.name} nodes", cs.seed_nodes, NODES_EVERY_S))
    brokers = enabled_sources(cfg, "mqtt")
    pending = Queue(maxsize=20000) if brokers else None      # rides out a slow poll of another source
    # the private observers pilot stays apart: its radios never enter the shared store, whatever they publish to
    private = {str(o["pubkey"]).lower() for o in (cfg.get("private_observers") or {}).get("observers") or ()
               if isinstance(o, dict) and o.get("pubkey")}
    streams = streams_from_config(brokers, pending, private)
    if not feeds and not streams:
        sys.exit("No enabled packet feed for the live collector")
    st = _store(args, cfg)
    st.source_order = _source_order(cfg)
    try:
        for stream in streams:
            stream.start()
        log = None if args.quiet else lambda line: print(f"[live] {line}", file=sys.stderr)
        live_collect(st, [cs for cs, _ in feeds], interval=args.interval, duration=args.duration, log=log,
                     retention_days=cfg.get("retention_days", 7), directories=directories, pending=pending, streams=streams)
    finally:
        for stream in streams:
            stream.stop()
        st.close()


def cmd_map_sync(args, cfg):
    """Daily job: the repeaters announced on the public MeshCore map (sources/meshcore_map.py)."""
    from .sources import meshcore_map
    source = next(iter(enabled_sources(cfg, "meshcore_map")), None)
    st = _store(args)
    try:
        if source is None:      # switched off: what an earlier run kept goes too
            st.put_state(meshcore_map.STATE, None)
            print("No enabled meshcore_map source; any earlier list was deleted")
            return
        print(json.dumps(meshcore_map.sync(st, source, time.time())))
    except RuntimeError as exc:
        sys.exit(str(exc))
    finally:
        st.close()


def _private(cfg):
    """The private observers pilot's settings; every command of the pilot refuses to run while it is off."""
    from .privobs import settings
    try:
        conf = settings(cfg)
    except ValueError as exc:
        sys.exit(str(exc))
    if conf["enabled"] is not True:
        sys.exit("private_observers.enabled is false in the configuration")
    return conf


def _private_db(args, conf) -> Path:
    return Path(getattr(args, "private_db", None) or conf.get("db") or Path(args.db).with_name("private.db"))


def cmd_companion(args, cfg):
    if args.publish:
        from .sources.companion import run_companion_publisher
        conf = _private(cfg)
        if not args.observer_id:
            sys.exit("--publish needs --observer-id, the observer's stable id in private_observers.observers")
        if conf["observers"] and args.observer_id not in {o["id"] for o in conf["observers"]}:
            sys.exit(f"{args.observer_id} is not listed in private_observers.observers")
        print(json.dumps(run_companion_publisher(conf, args.observer_id, port=args.port, host=args.host,
                                                 ble=args.ble, duration_s=args.duration)))
        return
    from .sources.companion import run_companion
    st = _store(args, cfg)
    n = run_companion(st, port=args.port, host=args.host, ble=args.ble, observer_id=args.observer_id,
                      lat=args.lat, lon=args.lon, duration_s=args.duration)
    st.close()
    print(f"ingested {n} packets")


def cmd_private_ingest(args, cfg):
    from .privobs import PrivateStore, log, run_ingest
    conf = _private(cfg)
    path = _private_db(args, conf)
    path.parent.mkdir(parents=True, exist_ok=True)
    store = PrivateStore(path)
    if database.exists(args.db):
        store.blocklist = privacy.Blocklist(args.db)
    try:
        print(json.dumps(run_ingest(store, conf, args.duration, log=None if args.quiet else log)))
    finally:
        store.close()


def cmd_private_compare(args, cfg):
    """Stage A on the held-out blocks (what the private observers add), optional training arms, and stage B
    only from held-out predictions given with --points."""
    import sqlite3
    from . import privobs as P
    from .sources.corescope import iso_to_epoch
    conf = _private(cfg)
    path = _private_db(args, conf)
    if not database.exists(path):
        sys.exit(f"{path} does not exist: run private-ingest first")
    store = P.PrivateStore(path)
    schema = database.schema_for(args.db)
    mesh = (database.Postgres(schema, readonly=True) if schema else
            sqlite3.connect(Path(args.db).resolve(strict=True).as_uri() + "?mode=ro", uri=True))
    try:
        if args.split:
            manifest = json.loads(Path(args.split).read_text(encoding="utf-8"))
        else:
            bounds = store.bounds()
            start = iso_to_epoch(args.since) if args.since else (bounds[0] if bounds else None)
            end = iso_to_epoch(args.until) if args.until else (bounds[1] + 1 if bounds else None)
            if start is None or end is None or start >= end:
                sys.exit("No private receptions to compare: give --since and --until")
            sp = conf["split"]
            manifest = P.make_split(start, end, sp["salt"], float(sp["test_fraction"]), float(sp["block_hours"]))
        if args.split_out:
            Path(args.split_out).write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
        report = P.compare(mesh, store, manifest, conf)
        if args.arms:
            report["arms"] = P.build_arms(args.db, store, args.arms, manifest, conf, P.train_offsets(report))
        if args.points:
            points = json.loads(Path(args.points).read_text(encoding="utf-8"))
            report["model"] = P.model_gain(points, manifest, {o["id"] for o in conf["observers"]} | set(
                report["held_out"].get("observers", {})), **conf["gate"])
        else:
            report["model"] = {"status": "not-measured", "reasons": ["no-held-out-predictions"]}
    finally:
        mesh.close()
        store.close()
    out = json.dumps(report, indent=1, allow_nan=False)
    if args.out:
        Path(args.out).write_text(out + "\n", encoding="utf-8")
    else:
        print(out)


def cmd_import(args, cfg):
    from .sources.jsonl import import_jsonl
    st = _store(args, cfg)
    ok, bad = import_jsonl(st, args.file, source=args.source, observer=args.observer)
    st.close()
    print(f"imported {ok} records ({bad} rejected)")


def _node_databases(args) -> dict:
    """Every database that can hold something about a node, beside the packet store unless told otherwise."""
    beside = lambda name, given: given or Path(args.db).with_name(name)
    return {"states": args.state_db or [], "assistant": beside("assistant.db", None), "support": beside("support.db", None),
            "repeaters": beside("repeaters.db", None), "push": beside("push.db", args.push_db),
            "wardrive": beside("wardrive.db", args.wardrive_db), "private": beside("private.db", args.private_db)}


def cmd_channel(args, cfg):
    from .channels import withdraw
    try:
        done = withdraw(args.db, [r.lower() for r in args.reference], _private_db(args, cfg.get("private_observers") or {}))
    except ValueError as exc:
        sys.exit(str(exc))
    print(json.dumps({"withdrawn": done, "unknown_or_gone": len(args.reference) - done}))


def cmd_scans(args, cfg):
    """One run of the job that turns the owners' photos into 3D models (scans.py); once a minute, never two at the same time."""
    from . import repeaters, scans
    network = os.environ.get("MESHINSIGHT_SCAN_NETWORK")
    if not repeaters.scanning(cfg) or not network:
        sys.exit("set repeaters.enabled, repeaters.scans, privacy.self_service, and MESHINSIGHT_SCAN_NETWORK, the network that cuts the repeaters out")
    signal.signal(signal.SIGTERM, lambda signum, _: sys.exit(128 + signum))       # a deploy: the scan under way is given back
    scans.Maker(scans.from_environment(repeaters.Store(args.repeaters_db)), network).run()


def cmd_node(args, cfg):
    """Hide, show, export or erase nodes by public key; everything but list and export is a dry run without --yes."""
    now, action = time.time(), args.action
    places = _node_databases(args)
    keys = [privacy.key_of(k) for k in args.key]
    if args.file:
        keys += [privacy.key_of(line.split()[0]) for line in args.file.read_text(encoding="utf-8").splitlines()
                 if line.strip() and not line.startswith("#")]
    if keys and action in ("list", "run-queue") or not keys and action not in ("list", "run-queue"):
        sys.exit(f"node {action} takes " + ("no key" if keys else "at least one key, or --from"))
    if action == "run-queue":
        with closing(privacy.connect(args.db)) as conn, conn:
            privacy.purge(conn, now)
    if action == "run-queue" and cfg["privacy"]["erase_queue"] is not True:
        print(json.dumps({"erase_queue": "off (privacy.erase_queue)"}))
        return
    with closing(privacy.connect(args.db)) as conn, conn:
        if action == "list":
            print(json.dumps({"blocked": [dict(zip(("key", "since", "origin"), row)) for row in
                                          conn.execute("SELECT pubkey, since, origin FROM blocked ORDER BY since")],
                              "requests": privacy.requests(conn)}, indent=1))
            return
        if action == "run-queue":
            keys = privacy.due(conn, now)
        for key in keys if args.yes and action in ("block", "erase", "unblock") else ():
            if action == "unblock":
                privacy.unblock(conn, key, now)
            else:
                privacy.block(conn, key, "owner", now)
        listed = privacy.blocked(conn)
        since = max([row[0] for row in conn.execute("SELECT since FROM blocked") if keys], default=0.0)
    if action == "export":
        for key in keys:
            print(json.dumps(privacy.export(key, args.db, places["states"], places["wardrive"], repeaters=places["repeaters"]), indent=1))
        return
    erasing = action in ("erase", "run-queue") or action == "block" and args.erase
    apply = args.yes or action == "run-queue"
    if erasing and apply and keys:
        # the collectors re-read the list every LIST_TTL_S: before that they could store the key again
        time.sleep(max(0.0, min(privacy.LIST_TTL_S, since + privacy.LIST_TTL_S - time.time())))
    for key in keys:
        out = {"key": key, "action": action, "applied": apply, "hidden": key in listed}
        if erasing:
            out["rows"] = privacy.erase(key, args.db, places["states"], places["push"], places["wardrive"],
                                        places["private"], places["assistant"], places["support"], places["repeaters"], apply=apply)
            if apply:
                with closing(privacy.connect(args.db)) as conn, conn:
                    privacy.finish(conn, key, time.time())
        print(json.dumps(out))
    if not apply:
        print("Dry run: nothing written. Add --yes to do it.", file=sys.stderr)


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
    print("adverts (sig ok/bad)", tuple(q("SELECT COUNT(CASE WHEN sig_ok=1 THEN 1 END), "
                                              "COUNT(CASE WHEN sig_ok=0 THEN 1 END) FROM adverts")[0]))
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


def cmd_clutter(args, cfg):
    from urllib.error import URLError
    from .clutter import fetch
    region = cfg["region"]
    path = args.out or Path(args.db).with_name("clutter.json")
    radius = args.radius_km if args.radius_km is not None else float(region["radius_km"]) + 2
    try:
        data = fetch(path, (region["lat"], region["lon"]), radius, args.step_m, args.sample_m,
                     log=lambda m: print(m, file=sys.stderr))
    except (OSError, ValueError, URLError) as exc:
        sys.exit(f"Clutter grid unavailable: {exc}")
    print(f"{data['size'][0]} × {data['size'][1]} clutter cells → {path}")


def cmd_push_keys(args, cfg):
    from .alerts import generate_vapid
    try:
        public = generate_vapid(args.private_key)
    except (ImportError, OSError) as exc:
        sys.exit(f"Could not generate VAPID keys: {exc}")
    print(f"MESHINSIGHT_VAPID_PUBLIC={public}")


def _support_team(args, cfg, support, assistant):
    """Give the requests to the agents who answer them alone (team/). Without them, whatever the reason, the requests wait for the owner in /admin."""
    try:
        from . import team
        from .team.mail import Postman
        from .team.office import Team
        from .team.store import Book
        conf, postman = team.settings(cfg), None
        if conf["enabled"] is not True:
            raise ValueError("team.enabled is not true")
        if support is None or assistant is None:
            raise ValueError("it needs the requests (--support-db, /admin) and Merle (--assistant-db, a key)")
        book = Book(support.store)
        if args.support_mail:
            try:
                if not conf["mail"]["address"]:
                    raise ValueError("team.mail.address is empty")
                if not (password := team.mail_password()):
                    raise ValueError(f"no password in {os.environ.get('MESHINSIGHT_MAIL_PASSWORD_FILE') or team.PASSWORD_FILE}")
                postman = Postman(book, conf, password, os.environ["BEMESH_COMPUTE_ADMIN_SECRET"], notify=support.tell_owner)
            except ValueError as exc:
                print(f"Support mailbox disabled: {exc}", file=sys.stderr)
        support.team = Team(support, assistant, conf, postman)
        if args.support_phone:
            try:
                from .team.phone import Phone
                support.team.phone = Phone(support.team, team.phone_key())
            except Exception as exc:        # any: the team works without it
                print(f"Support telephone disabled: {exc if isinstance(exc, ValueError) else repr(exc)}", file=sys.stderr)
        if args.support_google and conf["google"]["enabled"]:
            try:
                from .team import google
                support.team.lend(google.Suite(support.store, conf["google"], google.key()))
            except Exception as exc:        # any: the team works without it. Never its words when they are not ours
                print(f"Support Google disabled: {exc if type(exc) is ValueError else type(exc).__name__}", file=sys.stderr)
    except Exception as exc:        # any: the site matters more
        if support is not None:
            support.team = support.store.book = None        # else its requests would say that a team has them
        print(f"Support team disabled: {exc if isinstance(exc, ValueError) else repr(exc)}", file=sys.stderr)
        return
    if postman:
        _last_letter(support.team)


def _support_telegram(support):
    """Let the owner read and answer from Telegram what waits for them (telegram.py), with the team or without."""
    from .telegram import Bot, bot_key
    try:
        support.telegram = Bot(support, bot_key())
    except Exception as exc:        # any: /admin has it all. Never its words when they are not ours: the key could be in them
        print(f"Support Telegram disabled: {exc if type(exc) is ValueError else type(exc).__name__}", file=sys.stderr)
        return
    if support.conf["secretary"]:
        try:
            from .team.secretary import Secretary
            if support.team is None:
                raise ValueError("it needs the team (--support-team, a key of Anthropic)")
            support.telegram.secretary = Secretary(support.telegram, support.team)
        except Exception as exc:        # any: the bot works without it
            print(f"Support secretariat disabled: {exc if type(exc) is ValueError else type(exc).__name__}", file=sys.stderr)


def _last_letter(team):
    """At SIGTERM, let the letter under way leave: cut in the middle of the dialogue, nobody could tell whether it arrived (team/mail.py)."""
    import signal

    def stop(signum, _frame):
        signal.signal(signum, signal.SIG_IGN)       # the launcher sends a second one
        team.stopped.set()
        team.postman.delivering.acquire(timeout=10)
        signal.signal(signum, signal.SIG_DFL)
        signal.raise_signal(signum)
    signal.signal(signal.SIGTERM, stop)


def cmd_api(args, cfg):
    from .api import Snapshot, serve
    # the hidden nodes are listed in the packet store the live feed reads
    blocklist = privacy.Blocklist(args.live_db, ttl=10.0) if args.live_db else None
    snapshot = Snapshot(args.report, blocklist)
    wardrive = None
    if args.wardrive_db:
        from .wardrive import from_environment
        try:
            wardrive = from_environment(args.wardrive_db, cfg)
        except ValueError as exc:
            # the dashboard API matters more than uploads: serve it, refuse uploads with a 404
            print(f"Wardriving uploads disabled: {exc}", file=sys.stderr)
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
    from .compute.service import from_environment as compute_from_environment, store_from_env
    from .compute.community import Community, enabled
    from .repeaters import scanning
    compute = compute_from_environment()
    boards = enabled()
    if boards & {"workers", "compute"} and compute is None:
        sys.exit("Activez le pilote avant la page Workers ou le classement calcul")
    community = None
    if boards:
        community = Community(store_from_env(), boards, wardrive,
                              os.environ.get("BEMESH_WARDRIVE_SCORE_SECRET", "").encode(),
                              compute.worker_host if compute else None, scanning(cfg))
    feedback = None
    if args.feedback_db:
        from .feedback import from_environment as feedback_from_environment
        try:
            feedback = feedback_from_environment(args.feedback_db, args.brand, cfg)
        except (ImportError, OSError, ValueError) + database.errors() as exc:
            # like the pilots: a board that cannot start never takes the dashboard down
            print(f"Ideas and bugs board disabled: {exc}", file=sys.stderr)
    if wardrive is not None:
        wardrive.store.blocklist = blocklist
    mynode = None
    if args.live_db:
        from .mynode import MyNode
        try:
            mynode = MyNode(args.live_db, blocklist, cfg, args.state_db or (), args.wardrive_db, args.brand, (args.public_origin or "").rstrip("/"),
                            args.repeaters_db)
        except (ImportError, OSError, ValueError) + database.errors() as exc:
            print(f"Node self-service disabled: {exc}", file=sys.stderr)
    channels = None
    if cfg["channels"]["enabled"] is True and not args.live_db:
        print("Channels disabled: serve needs --live-db", file=sys.stderr)
    elif cfg["channels"]["enabled"] is True:
        from .channels import Channels
        try:
            channels = Channels(args.live_db, cfg, args.brand, (args.public_origin or "").rstrip("/"))
        except (OSError, TypeError, ValueError) as exc:
            print(f"Channels disabled: {exc}", file=sys.stderr)
    sky = None
    if cfg["sky"]["enabled"] is True:
        from .sky import Sky
        sky = Sky()
    support = None
    if args.support_db:
        from .support import from_config as support_from_config
        try:
            support = support_from_config(snapshot, args.support_db, cfg, push, args.brand)
        except (ImportError, OSError, ValueError) + database.errors() as exc:
            print(f"Support disabled: {exc}", file=sys.stderr)
    jobs = [part.housekeeping for part in (wardrive, feedback, support) if part]
    if args.support_db and support is None:
        from .support import retention
        try:
            jobs += filter(None, [retention(args.support_db, cfg)])
        except (ImportError, OSError, ValueError) + database.errors() as exc:
            print(f"Support retention not running: {exc}", file=sys.stderr)
    assistant = None
    if args.assistant_db:
        from .assistant.service import from_config as assistant_from_config
        try:
            assistant = assistant_from_config(snapshot, args.assistant_db, cfg, support.store.answers() if support else (), human=support is not None)
        except (ImportError, OSError, ValueError) + database.errors() as exc:
            print(f"Assistant disabled: {exc}", file=sys.stderr)
    if support is not None:
        support.assistant = assistant
    if args.support_team:
        _support_team(args, cfg, support, assistant)
    if args.support_telegram and support is not None and support.conf["telegram"]:
        _support_telegram(support)
    images = None
    if args.images_db:
        from .images import from_environment as images_from_environment
        try:
            images = images_from_environment(args.images_db, args.brand, (args.public_origin or "").rstrip("/"), support.file if support else None)
        except (ImportError, OSError, ValueError) + database.errors() as exc:
            print(f"Image sharing disabled: {exc}", file=sys.stderr)
    repeaters = None
    if args.repeaters_db:
        from .repeaters import from_environment as repeaters_from_environment
        try:
            repeaters = repeaters_from_environment(args.repeaters_db, args.live_db, blocklist, cfg, args.brand, (args.public_origin or "").rstrip("/"),
                                                   support.file if support else None)
        except (ImportError, OSError, ValueError) + database.errors() as exc:
            print(f"Repeater descriptions disabled: {exc}", file=sys.stderr)
    if (compute or community) and args.host not in ("127.0.0.1", "::1"):
        sys.exit("L’API de calcul doit écouter sur la boucle locale derrière le proxy HTTPS")
    if support is not None and support.telegram is not None:
        support.telegram.start()
    try:
        serve(snapshot, args.host, args.port, push, args.mcp_origin, os.environ.get("MESHINSIGHT_MCP_TOKEN"),
              public_origin=args.public_origin, brand=args.brand, wardrive=wardrive,
              live_db=args.live_db, live_mqtt_db=args.live_mqtt_db, compute=compute, community=community,
              feedback=feedback, mynode=mynode, assistant=assistant, support=support,
              images=images, channels=channels, sky=sky, repeaters=repeaters, jobs=jobs)
    except KeyboardInterrupt:
        pass


def cmd_wardrive_import(args, cfg):
    from .wardrive import WardriveStore, import_file
    store = WardriveStore(args.wardrive_db or Path(args.db).with_name("wardrive.db"))
    try:
        print(json.dumps(import_file(store, args.file, args.contributor)))
    finally:
        store.close()


def cmd_wardrive_person(args, cfg):
    """The owner's hand, for a request by mail: a copy of what one person sent, or its erasure."""
    from .wardrive import WardriveStore
    path = args.wardrive_db or cfg.get("wardrive_db") or Path(args.db).with_name("wardrive.db")
    if not database.exists(path):
        sys.exit(f"{path} does not exist")      # an empty new store would answer "nothing stored" about anyone
    store = WardriveStore(path)
    who = {"contributor": args.contributor} if args.contributor else {"contact": args.contact}
    try:
        if args.cmd == "wardrive-erase" and args.yes:
            print(json.dumps({"erased": store.erase(**who)}))
            return
        found = store.export_own(**who)
        if args.cmd == "wardrive-mine":
            print(json.dumps(found, ensure_ascii=False))
        else:
            print(json.dumps({"would_erase": {"samples": len(found["data"]), "sessions": len(found["sessions"])}, "confirm": "--yes"}))
    except ValueError as exc:
        sys.exit(str(exc))
    finally:
        store.close()


def cmd_wardrive_export(args, cfg):
    from .sources.corescope import iso_to_epoch
    from .wardrive_dataset import export

    bounds = {}
    for key in ("since", "until"):
        value = getattr(args, key)
        if value is not None:
            bounds[key] = iso_to_epoch(value)
            if bounds[key] is None:
                raise SystemExit(f"invalid --{key}: use an ISO-8601 timestamp")
    path = args.wardrive_db or cfg.get("wardrive_db") or Path(args.db).with_name("wardrive.db")
    try:
        summary = export(Path(path), args.out, cfg=cfg.get("wardrive"), **bounds)
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
    print(json.dumps(summary))


def cmd_assistant(args, cfg):
    from .assistant.cli import main as assistant_main
    try:
        assistant_main(args, cfg)
    except ValueError as exc:
        sys.exit(f"Assistant: {exc}")


def cmd_mcp(args, cfg):
    from .api import Snapshot
    from .mcp import serve_stdio
    serve_stdio(Snapshot(args.report))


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
        p.add_argument("--workers", type=int, default=None,
                       help="CPU processes: 0=auto (up to 4), 1=serial; overrides config/env")
        p.add_argument("--out", default="site", help="output folder (French and English dashboard + report.json)")
        p.add_argument("--window-hours", type=float, default=None)
        p.add_argument("--terrain", type=Path, help="cached elevation grid (default: terrain.json beside the database)")
        p.add_argument("--clutter", type=Path, help="cached building and tree grid (default: clutter.json beside the database)")
        p.add_argument("--wardrive-db", type=Path, help="wardriving uploads (default: wardrive.db beside the database)")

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
    p.add_argument("--coverage-experiment", help="save a private coverage fixture for the tiling benchmark")
    ana(p)
    p.add_argument("--region-code", choices=REGIONS, help="Belgian MeshCore analysis area")
    p.add_argument("--observations-db", type=Path, help="read raw observations from a separate collector database")
    p.set_defaults(fn=cmd_analyze)
    p = sub.add_parser("locate", help="estimate where the repeaters are and print it here, never in the report")
    p.add_argument("node", nargs="*", help="only these repeaters: start of a key, or part of a name")
    p.add_argument("--wardrive-db", type=Path, help="wardriving uploads (default: wardrive.db beside the database)")
    p.add_argument("--region-code", choices=REGIONS, help="Belgian MeshCore analysis area")
    p.add_argument("--observations-db", type=Path, help="read raw observations from a separate collector database")
    p.set_defaults(fn=cmd_locate)
    p = sub.add_parser("run", help="collect + analyze (cron / CI entry point)")
    coll(p)
    ana(p)
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("mqtt", help="ingest a meshcoretomqtt broker stream (needs paho-mqtt)")
    p.add_argument("--host", help="override the default BeMeshLink MQTT host")
    p.add_argument("--port", type=int, help="override the MQTT port")
    p.add_argument("--websocket-path", help="use MQTT over WebSocket at this path")
    p.add_argument("--topic", action="append", help="default meshcore/+/+/packets (repeatable)")
    p.add_argument("--user", default=os.environ.get("MESHINSIGHT_MQTT_USER"))
    p.add_argument("--password", default=os.environ.get("MESHINSIGHT_MQTT_PASSWORD"),
                   help="or set MESHINSIGHT_MQTT_PASSWORD (keeps it out of the process list)")
    p.add_argument("--tls", action="store_true")
    p.add_argument("--duration", type=float, default=None, help="seconds (default: forever)")
    p.add_argument("--retention-days", type=float, help="prune a dedicated live journal hourly")
    p.add_argument("--blocklist-db", type=Path, help="packet store holding the list of hidden nodes, for a dedicated live journal")
    p.set_defaults(fn=cmd_mqtt)
    p = sub.add_parser("live", help="collect packets continuously for the live feed (same sources as collect)")
    p.add_argument("--interval", type=float, default=300.0, help="seconds between polls of each source (default: 300)")
    p.add_argument("--duration", type=float, default=None, help="seconds to run, then stop (default: forever)")
    p.set_defaults(fn=cmd_live)
    p = sub.add_parser("map-sync", help="read the public MeshCore map once (its entry in sources enabled): repeaters "
                       "announced there that no observer identified")
    p.set_defaults(fn=cmd_map_sync)
    p = sub.add_parser("scans", help="build the 3D models of the repeaters from their owners' photos: what is waiting, then stop "
                       "(needs repeaters.scans, the extra [scan], MESHINSIGHT_SCAN_NETWORK and the bucket of BEMESH_SCAN_S3_*)")
    p.add_argument("--repeaters-db", type=Path, required=True, help="the database given to serve")
    p.set_defaults(fn=cmd_scans)
    p = sub.add_parser("companion", help="use your own companion radio as an observer (needs meshcore)")
    p.add_argument("--port", help="serial port, e.g. /dev/ttyUSB0")
    p.add_argument("--host", help="TCP companion host")
    p.add_argument("--ble", help="BLE address")
    p.add_argument("--observer-id", help="override observer id (default: radio public key)")
    p.add_argument("--lat", type=float)
    p.add_argument("--lon", type=float)
    p.add_argument("--duration", type=float, default=None)
    p.add_argument("--publish", action="store_true", help="private observers pilot (private_observers.enabled): "
                   "publish receptions and heartbeats to the private broker instead of the local store")
    p.set_defaults(fn=cmd_companion)
    p = sub.add_parser("private-ingest", help="private observers pilot: store the private broker's messages in private.db")
    p.add_argument("--private-db", type=Path, help="default: private_observers.db, else private.db beside the store")
    p.add_argument("--duration", type=float, default=None, help="seconds (default: forever)")
    p.set_defaults(fn=cmd_private_ingest)
    p = sub.add_parser("private-compare", help="private observers pilot: ON8AR alone against ON8AR + private observers "
                       "on held-out blocks")
    p.add_argument("--private-db", type=Path, help="default: private_observers.db, else private.db beside the store")
    p.add_argument("--since", help="ISO start (default: first private reception)")
    p.add_argument("--until", help="ISO end (default: last private reception)")
    p.add_argument("--split", type=Path, help="reuse a split manifest (same held-out blocks as an earlier run)")
    p.add_argument("--split-out", type=Path, help="write the split manifest here")
    p.add_argument("--arms", type=Path, help="build the two training stores (training blocks only) in this new folder")
    p.add_argument("--points", type=Path, help="held-out predictions of both arms, JSON list of "
                   "{block, y, p_ref, p_private, rx, tx}, for stage B")
    p.add_argument("--out", type=Path, help="write the JSON report here instead of stdout")
    p.set_defaults(fn=cmd_private_compare)
    p = sub.add_parser("import", help="import a JSONL packet log (raw hex + snr/rssi/ts/observer)")
    p.add_argument("file")
    p.add_argument("--source", default="jsonl")
    p.add_argument("--observer", default=None)
    p.set_defaults(fn=cmd_import)
    p = sub.add_parser("memory-rebuild", help="recount the resolver's link memory from the stored packets")
    p.add_argument("--days", type=int, default=7, choices=range(1, 31), metavar="1-30")
    p.add_argument("--region-code", choices=REGIONS, help="Belgian MeshCore analysis area (regional state database)")
    p.add_argument("--observations-db", type=Path, help="read raw observations from a separate collector database")
    p.set_defaults(fn=cmd_memory_rebuild)
    p = sub.add_parser("learn-history", help="replay the stored days before the link history, for the learned layer")
    p.add_argument("--days", type=int, default=None, help="at most this many days (default: every stored day)")
    p.add_argument("--region-code", choices=REGIONS, help="Belgian MeshCore analysis area (regional state database)")
    p.add_argument("--observations-db", type=Path, help="read raw observations from a separate collector database")
    p.set_defaults(fn=cmd_learn_history)
    p = sub.add_parser("node", help="node rights: hide, show, export or erase what is kept about a public key",
                       description="block hides a node everywhere; erase hides it, then deletes everything kept about it; "
                       "run-queue carries out the self-service erasures that are due (privacy.erase_queue).")
    p.add_argument("action", choices=("block", "unblock", "erase", "export", "list", "run-queue"))
    p.add_argument("key", nargs="*", help="full public keys (64 hexadecimal characters)")
    p.add_argument("--from", dest="file", type=Path, help="read the keys from a file, one per line (a saved block list)")
    p.add_argument("--erase", action="store_true", help="block: erase as well (after restoring an older backup)")
    p.add_argument("--yes", action="store_true", help="do it; without it, only say what would happen")
    p.add_argument("--state-db", type=Path, action="append", help="analysis state database apart from the store (repeatable)")
    p.add_argument("--push-db", type=Path, help="default: push.db beside the store")
    p.add_argument("--wardrive-db", type=Path, help="default: wardrive.db beside the store")
    p.add_argument("--private-db", type=Path, help="default: private.db beside the store")
    p.set_defaults(fn=cmd_node)
    p = sub.add_parser("channel", help="channel messages: withdraw some by the reference the channels page shows")
    p.add_argument("action", choices=("withdraw",))
    p.add_argument("reference", nargs="+", help="16 hexadecimal characters each")
    p.set_defaults(fn=cmd_channel)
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
    p = sub.add_parser("clutter", help="cache buildings and trees around the region from LiDAR (Flanders and Brussels)")
    p.add_argument("--out", type=Path)
    p.add_argument("--step-m", type=float, default=200.0)
    p.add_argument("--sample-m", type=float, default=5.0)
    p.add_argument("--radius-km", type=float)
    p.set_defaults(fn=cmd_clutter)
    p = sub.add_parser("serve", help="serve the JSON API for a published analysis snapshot")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8081)
    p.add_argument("--public-origin", help="public URL advertised by OpenAPI")
    p.add_argument("--brand", default="BeMeshLink", help="dashboard name used in API documentation")
    p.add_argument("--report", type=Path, default=Path("site/report.json"))
    p.add_argument("--live-db", type=Path, help="packet store watched by the SSE live feed (/api/v1/live)")
    p.add_argument("--state-db", type=Path, action="append", help="analysis state database apart from the store, for the "
                   "export of a node (repeatable)")
    p.add_argument("--live-mqtt-db", type=Path, help="additional MQTT journal watched by the SSE live feed")
    p.add_argument("--mcp-origin", help="allow this Origin header on the MCP HTTP endpoint")
    p.add_argument("--push-origin", action="append", help="enable Web Push for this public HTTPS origin (repeatable)")
    p.add_argument("--push-db", type=Path, default=Path("data/push.db"))
    p.add_argument("--wardrive-db", type=Path, help="accept MeshMapper wardriving uploads into this database "
                   "(keys in MESHINSIGHT_WARDRIVE_KEYS)")
    p.add_argument("--feedback-db", type=Path, help="public board of ideas and bugs (/idees, /ideas) in this database; "
                   "the owner's token is BEMESH_FEEDBACK_ADMIN_TOKEN, else BEMESH_COMPUTE_ADMIN_SECRET")
    p.add_argument("--images-db", type=Path, help="images shared by link (/partage, /delen, /share), their index in this database and the files in the "
                   "private bucket of BEMESH_IMAGES_S3_ENDPOINT, _BUCKET, _KEY and _SECRET; same owner's token as --feedback-db")
    p.add_argument("--repeaters-db", type=Path, help="what the owners say of their repeaters (/mon-repeteur, /mijn-repeater, /my-repeater), in this "
                   "database; needs repeaters.enabled and --live-db; same publisher's token as --feedback-db")
    p.add_argument("--assistant-db", type=Path, help="answer questions with Claude (key in /etc/brumesh/anthropic.key or the file named by "
                   "MESHINSIGHT_ANTHROPIC_KEY_FILE; silent without one), budget and totals in this database")
    p.add_argument("--support-db", type=Path, help="requests to a person, answered in /admin, in this database; needs the control room "
                   "(BEMESH_COMPUTE_ENABLED, BEMESH_COMPUTE_ADMIN_SECRET)")
    p.add_argument("--support-team", action="store_true", help="let the AI agents (config section \"team\") answer those requests alone; needs --support-db and "
                   "--assistant-db with its key. On one server only: two would answer the same request")
    p.add_argument("--support-mail", action="store_true", help="with --support-team: also the letters of team.mail.address (password in /etc/brumesh/mail.key or the "
                   "file named by MESHINSIGHT_MAIL_PASSWORD_FILE)")
    p.add_argument("--support-phone", action="store_true", help="with --support-team: also the calls to team.phone.number (secret in /etc/brumesh/phone.key or the "
                   "file named by MESHINSIGHT_PHONE_KEY_FILE)")
    p.add_argument("--support-google", action="store_true", help="with --support-team, when team.google.enabled is true: the notes, the calendar and the register of the "
                   "owner in Google Workspace (their key in /etc/brumesh/google.key or the file named by MESHINSIGHT_GOOGLE_KEY_FILE)")
    p.add_argument("--support-telegram", action="store_true", help="with --support-db, when support.telegram is true: a bot tells the owner on Telegram of the requests that "
                   "wait for them, and sends their answers (its key in /etc/brumesh/telegram.key or the file named by MESHINSIGHT_TELEGRAM_KEY_FILE). On one server only")
    p.set_defaults(fn=cmd_api)
    p = sub.add_parser("wardrive-import", help="import MeshMapper wardriving items (offline export, Custom API body, JSON lines)")
    p.add_argument("file")
    p.add_argument("--wardrive-db", type=Path, help="default: wardrive.db beside the packet store")
    p.add_argument("--contributor", default="import", help="name recorded for items without a contact key")
    p.set_defaults(fn=cmd_wardrive_import)
    for name, text in (("wardrive-mine", "print everything one person sent (a request for access)"),
                       ("wardrive-erase", "erase everything one person sent (a request for erasure); counts only, without --yes")):
        p = sub.add_parser(name, help=text)
        who = p.add_mutually_exclusive_group(required=True)
        who.add_argument("--contributor", help="the name of their individual key")
        who.add_argument("--contact", help="their radio's public key, or its first 8 hex digits (uploads with a shared key)")
        p.add_argument("--wardrive-db", type=Path, help="default: wardrive.db beside the packet store")
        if name == "wardrive-erase":
            p.add_argument("--yes", action="store_true", help="erase for good")
        p.set_defaults(fn=cmd_wardrive_person)
    p = sub.add_parser("wardrive-export", help="export a private training snapshot as gzip-compressed JSON Lines")
    p.add_argument("--out", type=Path, required=True, help="destination .jsonl.gz file")
    p.add_argument("--wardrive-db", type=Path, help="default: wardrive.db beside the packet store")
    p.add_argument("--since", help="inclusive observation time (ISO 8601)")
    p.add_argument("--until", help="exclusive observation time (ISO 8601, default: now)")
    p.set_defaults(fn=cmd_wardrive_export)
    p = sub.add_parser("push-keys", help="generate a new VAPID pair for optional Web Push")
    p.add_argument("private_key", type=Path, help="new path for the private PEM key")
    p.set_defaults(fn=cmd_push_keys)
    p = sub.add_parser("assistant", help="questions answered by Claude: state and cost, document index, AI insights, evaluation")
    p.add_argument("action", choices=("status", "index", "insights", "eval", "pause", "resume"))
    p.add_argument("--assistant-db", type=Path, default=Path("data/assistant.db"))
    p.add_argument("--report", type=Path, default=Path("site/report.json"))
    p.add_argument("--download", action="store_true", help="index: allow the one-time download of the embedding model")
    p.add_argument("--out", type=Path, default=Path("data/assistant-eval.jsonl"), help="eval: results file, also the point to resume from")
    p.add_argument("--case", action="append", help="eval: only this case (repeatable)")
    p.add_argument("--reps", type=int, default=1, help="eval: times each question is asked")
    p.add_argument("--yes", action="store_true", help="eval: really send the questions, which costs money")
    p.set_defaults(fn=cmd_assistant)
    p = sub.add_parser("mcp", help="expose a published analysis snapshot over MCP stdio")
    p.add_argument("--report", type=Path, default=Path("site/report.json"))
    p.set_defaults(fn=cmd_mcp)
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config)
    except OSError as exc:
        ap.error(f"--config: {exc}")
    args.fn(args, cfg)


if __name__ == "__main__":
    main()
