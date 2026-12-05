"""Replay labelled packet groups without writing to the production store."""
from __future__ import annotations

import json
import math
import random
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import radio
from .analysis import MEMORY_HALF_LIFE_S, Analyzer
from .decoder import PT_ADVERT, PT_TRACE, parse_radio
from .geo import SNR_FLOOR
from .path_benchmark_data import (
    Label, ListeningInterval, fingerprint, history_overlap, inventory, label_lot, listening_at,
    open_snapshot, read_directory, read_history, read_label_groups, read_labels, read_listening,
    timestamp, utc_day,
)
from .path_ranking import RankedPath, ReceptionModel, rank_path
from .resolve import NodeInfo, Resolver, pava_decreasing
from .store import text_to_path
from .terrain import Terrain

REFERENCE = "9313a8af39f93268bb78a1f3d5c710f17fb7ae35"
MODELS = ("resolver_2_6", "reception_ranker")
GAP_BINS = (0.25, 0.75, 1.5, 3.0)
RISK_THRESHOLDS = (0.0, 0.5, 0.7, 0.8, 0.9, 0.95, 1.0)
MIN_CALIBRATION_PACKETS = 30
MIN_CALIBRATION_OUTCOME_PACKETS = 5


class ColdModelState:
    """Only the training snapshot's raw evidence is available to the 2.6 learner."""

    def get_state(self, name):
        return None


def _rx_rows(packets, holdouts):
    return [r for p in packets.values() for r in p["rows"] if r["observer"] not in holdouts]


def _packet_for_model(analyzer, packet, holdouts):
    return {**packet, "obs": [
        (r["observer"], r["ts"], r["snr"], r["rssi"], text_to_path(r["path"]))
        for r in packet["rows"] if r["observer"] not in holdouts and not analyzer._excluded_radio(r)
    ]}


def _fit(history, directory, cfg, as_of, holdouts, terrain_path):
    nodes, observers = directory
    an = Analyzer(ColdModelState(), cfg, now=as_of)
    an.nodes = dict(nodes)
    an.observers = {oid: {**ob, "lat": nodes[oid].lat, "lon": nodes[oid].lon}
                    if oid in nodes and nodes[oid].loc else ob
                    for oid, ob in observers.items() if oid not in holdouts}
    for oid, ob in an.observers.items():
        if ob.get("lat") is None or ob.get("lon") is None:
            ob = an.observers[oid] = {**ob, "lat": None, "lon": None}
        if oid not in nodes and len(oid) == 64:
            an.nodes[oid] = NodeInfo(oid, ob.get("name"), None, ob.get("lat"), ob.get("lon"))
    region = cfg["region"]
    an.region_center = region["lat"], region["lon"]
    an.region_radius = region["radius_km"]
    an.region_relays = {pk for pk, n in an.nodes.items() if n.adv_type in (2, 3, None)
                        and an._in_region(n.name, n.loc)}
    rows = _rx_rows(history, holdouts)
    band, _ = an._filter_radio(rows)
    an.band = band
    exact = an._exact_preset(rows)
    preset = tuple(exact[k] for k in ("mhz", "bw_khz", "sf", "cr")) if exact else None
    if band:
        an.floor = SNR_FLOOR.get(band["sf"], an.floor)
    packets = {h: _packet_for_model(an, p, holdouts) for h, p in history.items()}
    packets = {h: p for h, p in packets.items() if p["obs"]}
    jobs = {h: an._tree_jobs(p) for h, p in packets.items()}
    an.resolver_base = Resolver(an.nodes)
    prior, p_unknown, roles = an._resolver_learn(jobs)
    free = Resolver(an.nodes, prior, p_unknown, roles)
    memory = defaultdict(float)
    samples = defaultdict(list)
    for h, p in packets.items():
        decay = 0.5 ** ((as_of - p["obs"][-1][1]) / MEMORY_HALF_LIFE_S)
        for pair, (count, _) in an._count_links(free, jobs, [h]).items():
            memory[pair] += count * decay
        for oid, ts, snr, rssi, _ in p["obs"]:
            samples[oid].append((ts, snr, rssi))
    thermal = radio.thermal_floor_dbm(band["bw_khz"] if band else an.bw,
                                     cfg["radio_model"]["noise_figure_db"])
    profiles = {oid: radio.calibrate_receiver(samples[oid], thermal, an.observers.get(oid, {}).get("noise_floor"))
                for oid in sorted(samples.keys() | an.observers.keys())}
    terrain = Terrain.load(terrain_path, an.region_center) if terrain_path else None
    if terrain and preset:
        terrain.mhz = preset[0]
    return (Resolver(an.nodes, prior, p_unknown, roles, memory=dict(memory)),
            ReceptionModel(an, profiles, terrain), preset,
            {"packets": len(packets), "link_pairs": len(memory), "distance_prior": prior.source,
             "observer_profiles": len(profiles),
             "profiles_with_noise": sum(p["noise_dbm"] is not None for p in profiles.values()), "radio_preset": preset})


@dataclass
class Result:
    label: Label
    candidate: bool
    rankings: dict[str, list[RankedPath]]


def _score_group(packet, labels, resolver, model, preset, listening, holdouts):
    an = model.analyzer
    p = _packet_for_model(an, packet, holdouts)
    if not p["obs"]:
        for label in labels:
            yield Result(label, False, {m: [] for m in MODELS})
        return
    job = an._tree_jobs(p)
    retained = {o[0] for o in p["obs"]}
    explicit = {parse_radio(r["radio"] or an.observers.get(r["observer"], {}).get("radio"))
                for r in packet["rows"] if r["observer"] in retained and not an._excluded_radio(r)}
    explicit.discard(None)
    # A full receiver log on another preset cannot supply negative reception evidence.
    matching_preset = preset if explicit == {preset} else None
    available = listening_at(listening, p["obs"][0][1] - 5, p["obs"][-1][1] + 5, matching_preset)
    reception = model.for_packet(p, job, available)
    by_path = {}
    for label in labels:
        if job[0] == "tree":
            target = job[6].get(label.prefixes)
        else:
            target = len(job[2]) - 1 if tuple(job[2]) == label.prefixes else None
        if label.prefixes not in by_path:
            if target is None:
                by_path[label.prefixes] = [], {m: [] for m in MODELS}
            else:
                baseline, states = rank_path(resolver, job, target)
                experimental, _ = rank_path(resolver, job, target, reception)
                by_path[label.prefixes] = states, dict(zip(MODELS, (baseline, experimental)))
        states, rankings = by_path[label.prefixes]
        candidate = len(states) == len(label.relays) and all(pk in keys for pk, keys in zip(label.relays, states))
        yield Result(label, candidate, rankings)


def _gap(paths):
    if len(paths) < 2 or None in paths[0].relays:
        return None
    return sum(paths[0].score - paths[1].score >= edge for edge in GAP_BINS)


def _weighted(results):
    sizes = Counter(r.label.packet_hash for r in results)
    return [(r, 1 / sizes[r.label.packet_hash]) for r in results]


def _calibrate(results, model):
    cells = defaultdict(lambda: [0.0, 0.0])
    groups = {False: set(), True: set()}
    for result, weight in _weighted(results):
        paths = result.rankings[model]
        gap = _gap(paths)
        if gap is not None:
            hit = paths[0].relays == result.label.relays
            groups[hit].add(result.label.packet_hash)
            cells[gap][0] += weight
            cells[gap][1] += weight * hit
    n = len(groups[False] | groups[True])
    if n < MIN_CALIBRATION_PACKETS or min(map(len, groups.values())) < MIN_CALIBRATION_OUTCOME_PACKETS:
        return {"packets": n, "status": "insufficient_labels", "bins": {}}
    order = sorted(cells)
    weights = [cells[i][0] for i in order]
    probabilities = pava_decreasing([-cells[i][1] / cells[i][0] for i in order], weights)
    return {"packets": n, "status": "fitted", "bins": {i: max(0.0, min(1.0, -p))
                                                       for i, p in zip(order, probabilities)}}


def _metrics(results, calibrations, threshold):
    count = len({r.label.packet_hash for r in results})
    weighted = _weighted(results)
    report = {"packets": count, "paths": len(results),
              "candidate_recall": sum(w * r.candidate for r, w in weighted) / count if count else None,
              "models": {}}
    for model in MODELS:
        calibration = calibrations[model]["bins"]
        rows = []
        for r, weight in weighted:
            paths = r.rankings[model]
            hits = [path.relays == r.label.relays for path in paths]
            rows.append((r.label.packet_hash, weight, bool(hits and hits[0]), any(hits), calibration.get(_gap(paths))))

        def selective(cutoff):
            answered = [(h, w, hit) for h, w, hit, _, p in rows if p is not None and p >= cutoff]
            total = sum(w for _, w, _ in answered)
            return {"threshold": cutoff, "coverage": min(1.0, total / count) if count else None,
                    "packets_with_answer_share": len({h for h, _, _ in answered}) / count if count else None,
                    "error_rate": sum(w for _, w, hit in answered if not hit) / total if total else None,
                    "answered_paths": len(answered)}

        reliability = []
        for lo in range(0, 10, 2):
            cell = [(w, hit, p) for _, w, hit, _, p in rows
                    if p is not None and min(9, int(p * 10)) in (lo, lo + 1)]
            total = sum(w for w, _, _ in cell)
            reliability.append({"lo": lo / 10, "hi": (lo + 2) / 10, "paths": len(cell),
                                "mean_confidence": sum(w * p for w, _, p in cell) / total if total else None,
                                "error_rate": sum(w for w, hit, _ in cell if not hit) / total if total else None})
        report["models"][model] = {
            "top_1": sum(w for _, w, hit, _, _ in rows if hit) / count if count else None,
            "top_3": sum(w for _, w, _, hit, _ in rows if hit) / count if count else None,
            "decision": selective(threshold), "error_by_confidence": reliability,
            "risk_coverage": [selective(cutoff) for cutoff in RISK_THRESHOLDS],
        }
    return report


def _predictions(results, calibrations, threshold):
    for r in results:
        models = {}
        for model, paths in r.rankings.items():
            confidence = calibrations[model]["bins"].get(_gap(paths))
            models[model] = {
                "status": "resolved" if confidence is not None and confidence >= threshold else "indeterminate",
                "confidence_top_1": confidence,
                "top_3": [{"relays": p.relays, "log_score_delta": p.score - paths[0].score} for p in paths],
            }
        yield {"packet_hash": r.label.packet_hash, "observer": r.label.observer, "received_at": r.label.received_at,
               "prefixes": r.label.prefixes, "truth": r.label.relays, "candidate": r.candidate, "models": models}


def _run_fold(history, directory, cfg, as_of, packets, lots, listening, holdouts, terrain, threshold, predictions):
    resolver, model, preset, training = _fit(history, directory, cfg, as_of, holdouts, terrain)
    listening = {oid: intervals for oid, intervals in listening.items() if oid not in holdouts}
    results = defaultdict(list)
    heldout_calibration_paths = 0
    for lot, labelled in lots.items():
        for h, labels in sorted(labelled.items()):
            if lot == "calibration":
                kept = [label for label in labels if label.observer not in holdouts]
                heldout_calibration_paths += len(labels) - len(kept)
                labels = kept
            if labels:
                results[lot].extend(_score_group(packets[h], labels, resolver, model, preset, listening, holdouts))
    calibrations = {m: _calibrate(results["calibration"], m) for m in MODELS}
    by_day = defaultdict(list)
    for r in results["test"]:
        first = next(row["ts"] for row in packets[r.label.packet_hash]["rows"] if row["direction"] != "tx")
        day = datetime.fromtimestamp(first, timezone.utc).date().isoformat()
        by_day[day].append(r)
    report = {"excluded_observers": sorted(holdouts), "training": training,
              "calibration_paths_excluded": heldout_calibration_paths, "calibration": calibrations,
              "test": _metrics(results["test"], calibrations, threshold),
              "test_by_utc_day": {day: _metrics(rows, calibrations, threshold) for day, rows in by_day.items()}}
    if predictions:
        report["predictions"] = list(_predictions(results["test"], calibrations, threshold))
    return report


def evaluate(history, directory, cfg, as_of, packets, labels, overlap, listening, calibration_from, test_from,
             holdouts, terrain, threshold, predictions):
    lots = {name: defaultdict(list) for name in ("calibration", "test")}
    rejected = Counter()
    for h, paths in sorted(labels.items()):
        for label in paths:
            lot = "seen_in_history" if h in overlap else label_lot(label, packets.get(h), calibration_from, test_from)
            if lot in lots:
                lots[lot][h].append(label)
            else:
                rejected[lot] += 1
    report = {"status": "evaluated" if lots["test"] else "no_test_labels", "reference_commit": REFERENCE,
              "calibration_from": calibration_from, "test_from": test_from, "history_as_of": as_of,
              "answer_threshold": threshold, "rejected_paths": dict(rejected),
              "lots": {name: {"packets": len(groups), "paths": sum(map(len, groups.values()))}
                       for name, groups in lots.items()}}
    if any(lots.values()):
        for name, mask in (("temporal", frozenset()), ("held_out", holdouts)):
            report[name] = _run_fold(history, directory, cfg, as_of, packets, lots, listening, mask,
                                     terrain, threshold, predictions)
    return report


def synthetic_inputs(cfg, seed):
    rng = random.Random(seed)
    calibration_from = utc_day("2026-01-03")
    test_from = utc_day("2026-01-04")
    as_of = calibration_from - 60
    lat, lon = (cfg["region"][k] for k in ("lat", "lon"))
    keys_a = ("aa01" + "0" * 60, "aa02" + "0" * 60)
    keys_b = ("bb01" + "0" * 60, "bb02" + "0" * 60)
    origin = "cc01" + "0" * 60
    nodes = {
        origin: NodeInfo(origin, "origin", 2, lat, lon),
        **{pk: NodeInfo(pk, pk[:4], 2, lat + offset, lon)
           for keys, offsets in ((keys_a, (-0.028, 0.028)), (keys_b, (-0.036, 0.036)))
           for pk, offset in zip(keys, offsets)},
    }
    preset_text = "869.618,62.5,8,8"
    observers = {oid: {"lat": lat + offset, "lon": lon + 0.02, "noise_floor": noise, "radio": preset_text}
                 for oid, offset, noise in (("north", 0.048, -112), ("south", -0.048, -116),
                                            ("centre", 0.0, -114), ("spare", 0.065, -115))}
    preset = parse_radio(preset_text)
    listening = {
        "spare": [ListeningInterval(calibration_from, test_from + 86400, "online", preset, True),
                  ListeningInterval(test_from + 86400, test_from + 172800, "offline", None, False)]
    }
    history, packets, labels = {}, {}, {}
    for i in range(320):
        h = f"{i:016x}"
        side_a, side_b = rng.randrange(2), rng.randrange(2)
        final = ("south", "north")[side_b]
        if rng.random() < 0.32:
            final = ("north", "south")[side_b]
        a, b = keys_a[side_a], keys_b[side_b]
        historical = i < 60
        if historical:
            t = as_of - 6000 + i * 60
        elif i < 160:
            t = calibration_from + 600 + (i - 60) * 60
        else:
            t = test_from + (i % 2) * 86400 + 600 + (i - 160) * 60
        if not historical and i % 19 == 0:
            b = "bb03" + "0" * 60      # A real route may contain an unlisted relay.
        path_a, path_b = (a[:4], b[:4]) if historical else (a[:2], b[:2])

        def copy(offset, oid, path, snr):
            return {"observer": oid, "ts": t + offset, "snr": snr, "rssi": observers[oid]["noise_floor"] + snr,
                    "path": ",".join(path), "radio": preset_text, "direction": "rx"}

        rows = [copy(0, "centre", (), rng.gauss(5, 2))]
        if i % 3:
            rows.append(copy(1, ("south", "north")[side_a], (path_a,), rng.gauss(2, 5)))
        rows.append(copy(2, final, (path_a, path_b), rng.gauss(4 if final == ("south", "north")[side_b] else -5, 4)))
        if i % 4:
            rows.append(copy(3, "centre", (path_a, path_b), rng.gauss(-3, 4)))
        p = {"hash": h, "route": 1, "type": PT_ADVERT, "origin": origin, "fields": {}, "rows": rows}
        if historical:
            history[h] = p
        else:
            packets[h] = p
            labels[h] = [Label(h, final, t + 2, (path_a, path_b), (a, b), t + 10)]
    return history, (nodes, observers), as_of, packets, labels, listening, calibration_from, test_from


def _synthetic(cfg, seed, terrain, threshold, predictions):
    history, directory, as_of, packets, labels, listening, calibration_from, test_from = synthetic_inputs(cfg, seed)
    return evaluate(history, directory, cfg, as_of, packets, labels, set(), listening, calibration_from,
                    test_from, frozenset({"north"}), terrain, threshold, predictions)


def run_command(args, cfg):
    terrain = args.terrain or Path(__file__).with_name("brussels-eudem.json")
    if args.no_terrain:
        terrain = None
    input_options = (args.labels, args.history_db, args.history_as_of, args.calibration_from,
                     args.test_from, args.listening, args.holdout)
    try:
        if not 0 <= args.threshold <= 1 or not math.isfinite(args.history_days) or args.history_days <= 0:
            raise ValueError("threshold must be in [0, 1] and history-days must be positive and finite")
        if args.synthetic:
            if any(input_options):
                raise ValueError("--synthetic uses its own packets, dates, labels and observer holdout")
            report = {"dataset": "synthetic", "seed": args.seed,
                      **_synthetic(cfg, args.seed, terrain, args.threshold, args.predictions)}
        else:
            with open_snapshot(Path(args.db)) as archive:
                report = {"dataset": "real", "reference_commit": REFERENCE, "inventory": inventory(archive)}
                if args.labels:
                    report.update(_real(args, cfg, archive, terrain))
                elif any(input_options):
                    raise ValueError("--labels is required to evaluate a replay")
                else:
                    report.update(status="no_verified_labels", verified_paths=0)
        if terrain and report["status"] in ("evaluated", "no_test_labels") and "temporal" in report:
            report["terrain_sha256"] = fingerprint(terrain)
        if "temporal" in report:
            report["config"] = {"region": cfg["region"], "radio": cfg["radio"],
                                "noise_figure_db": cfg["radio_model"]["noise_figure_db"]}
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as error:
        raise SystemExit(f"path-benchmark: {error}") from error
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))


def _real(args, cfg, archive, terrain):
    labels = read_labels(args.labels)
    inputs = {"archive_sha256": fingerprint(Path(args.db)), "labels_sha256": fingerprint(args.labels)}
    if not labels:
        return {"status": "no_verified_labels", "verified_paths": 0, "inputs": inputs}
    if not all((args.history_db, args.history_as_of, args.calibration_from, args.test_from, args.holdout)):
        raise ValueError("a labelled replay requires --history-db, --history-as-of, --calibration-from, "
                         "--test-from and at least one --holdout")
    if args.history_db.resolve() == Path(args.db).resolve():
        raise ValueError("--history-db must be a separate snapshot taken before calibration")
    holdouts = frozenset(oid.strip().lower() for oid in args.holdout)
    if "" in holdouts:
        raise ValueError("empty --holdout observer ID")
    as_of = timestamp(args.history_as_of)
    calibration_from, test_from = utc_day(args.calibration_from), utc_day(args.test_from)
    if not as_of < calibration_from < test_from:
        raise ValueError("history snapshot must precede the UTC calibration and test days")
    history, directory, overlap = load_history(args.history_db, args.history_days, as_of, labels)
    packets = read_label_groups(archive, labels)
    present = {r["observer"] for p in packets.values() for r in p["rows"]} | directory[1].keys()
    if holdouts - present:
        raise ValueError(f"unknown observer ID for --holdout: {', '.join(sorted(holdouts - present))}")
    inputs["history_sha256"] = fingerprint(args.history_db)
    if args.listening:
        inputs["listening_sha256"] = fingerprint(args.listening)
    report = evaluate(history, directory, cfg, as_of, packets, labels, overlap, read_listening(args.listening),
                      calibration_from, test_from, holdouts, terrain, args.threshold, args.predictions)
    return {**report, "verified_paths": sum(map(len, labels.values())), "inputs": inputs,
            "history_days": args.history_days}


def load_history(path, days, as_of, hashes):
    with open_snapshot(path) as snapshot:
        latest_rx = snapshot.execute("SELECT max(ts) FROM observations").fetchone()[0]
        if latest_rx is not None and latest_rx >= as_of:
            raise ValueError("history snapshot contains receptions at or after --history-as-of")
        if snapshot.execute("SELECT 1 FROM observers WHERE updated >= ? LIMIT 1", (as_of,)).fetchone():
            raise ValueError("history snapshot contains an observer profile updated at or after --history-as-of")
        if snapshot.execute("SELECT 1 FROM nodes WHERE first_seen >= ? OR last_advert >= ? LIMIT 1",
                            (as_of, as_of)).fetchone():
            raise ValueError("history snapshot contains a node record at or after --history-as-of")
        directory = read_directory(snapshot)
        history = read_history(snapshot, as_of - days * 86400, as_of)
        return history, directory, history_overlap(snapshot, hashes)
