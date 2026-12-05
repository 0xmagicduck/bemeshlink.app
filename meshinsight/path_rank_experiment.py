"""Fit, freeze and evaluate the experimental path ranker on the benchmark replay."""
from __future__ import annotations

import json
import math
import sqlite3
from collections import Counter, defaultdict
from copy import copy
from dataclasses import dataclass
from pathlib import Path

from .path_benchmark import REFERENCE, _fit, load_history, synthetic_inputs
from .path_benchmark_data import (
    fingerprint, inventory, label_lot, open_snapshot, read_label_groups, read_labels, read_listening, timestamp, utc_day,
)
from .path_rank_features import FEATURES, MAX_CANDIDATES, WINDOW_S, PacketPaths
from .path_rank_model import (
    BASELINE, COVERAGES, REGULARIZATION, TREE_MIN_TRAIN, TREE_MIN_TUNE, Example, accuracy, calibrate, confidence,
    describe, error_at_coverage, fit_logistic, fit_trees, informative, is_answered, load_model, rank, sample_size, weighted,
)
from .path_ranking import ReceptionModel

VERSION = 1
DEVELOPMENT = ("train", "tune", "confidence")
FOLDS = ("temporal", "held_out")


@dataclass(frozen=True)
class Split:
    start: float
    tune: float
    confidence: float
    test: float

    def phase(self, label, packet):
        # Reuse the benchmark's copy matching, temporal boundaries and verification cutoff.
        status = label_lot(label, packet, self.start, self.test)
        if status != "calibration":
            return status
        first = next(r["ts"] for r in packet["rows"] if r["direction"] != "tx")
        last = max(r["ts"] for r in packet["rows"] if r["direction"] != "tx")
        for phase, end in zip(DEVELOPMENT, (self.tune, self.confidence, self.test)):
            if first < end:
                # Masking can move the first usable copy as late as the last archived copy.
                if last + WINDOW_S >= end:
                    return "crosses_cutoff"
                return phase if label.verified_at < end else f"late_{phase}_label"
        raise AssertionError("calibration packet outside of development")


@dataclass
class Replay:
    history: dict
    directory: tuple
    as_of: float
    packets: dict
    labels: dict
    listening: dict
    holdouts: frozenset
    overlap: set
    split: Split | None
    signature: dict
    cfg: dict
    terrain: Path | None

    def fit_reference(self, hidden=()):
        return _fit(self.history, self.directory, self.cfg, self.as_of, hidden, self.terrain)

    def partition(self, phases, rejected):
        grouped = {phase: defaultdict(list) for phase in phases}
        for h, labels in sorted(self.labels.items()):
            for label in labels:
                phase = "seen_in_history" if h in self.overlap else self.split.phase(label, self.packets.get(h))
                if phase in grouped:
                    grouped[phase][h].append(label)
                elif phase not in (*DEVELOPMENT, "test"):
                    rejected[phase] += 1
        return grouped

    def examples(self, labelled, context, *, hidden=(), fitting=False):
        resolver, model, preset, _ = context
        examples = []
        rejected = Counter()
        for h, labels in sorted(labelled.items()):
            by_prefix = defaultdict(set)
            for label in labels:
                if fitting and label.observer in hidden:
                    rejected["held_out_label"] += 1
                else:
                    by_prefix[label.prefixes].add(label.relays)
            if not by_prefix:
                continue
            view = PacketPaths(self.packets[h], resolver, model, preset, self.listening, hidden)
            for prefixes, truths in sorted(by_prefix.items()):
                if len(truths) != 1:
                    rejected["ambiguous_verified_path"] += 1
                    continue
                truth = next(iter(truths))
                candidates = view.candidates(prefixes)
                examples.append(Example(h, prefixes, truth, candidates, bool(self.holdouts & view.observed_by)))
        return examples, dict(rejected)

    def with_unseen_observers(self, context):
        resolver, model, preset, summary = context
        analyzer = copy(model.analyzer)
        analyzer.observers = dict(analyzer.observers)
        analyzer._observer_presets = dict(analyzer._observer_presets)
        for oid in self.holdouts:
            if oid in self.directory[1]:
                observer = self.directory[1][oid]
                node = analyzer.nodes.get(oid)
                analyzer.observers[oid] = {k: observer.get(k) for k in ("lat", "lon", "radio")}
                if node and node.loc:
                    analyzer.observers[oid].update(lat=node.lat, lon=node.lon)
                elif observer.get("lat") is None or observer.get("lon") is None:
                    analyzer.observers[oid].update(lat=None, lon=None)
                analyzer._observer_presets[oid] = analyzer._preset(observer.get("radio"))
        # RX and frozen physical metadata can enter here. Receiver and link statistics stay frozen.
        return resolver, ReceptionModel(analyzer, model.profiles, model.terrain), preset, summary


def _signature(cfg, terrain, synthetic):
    return {"version": VERSION, "reference_commit": REFERENCE, "features": list(FEATURES),
            "resolution_window_s": WINDOW_S, "max_candidates": MAX_CANDIDATES,
            "terrain_sha256": fingerprint(terrain) if terrain else None,
            "config": {"region": cfg["region"], "radio": cfg["radio"],
                       "noise_figure_db": cfg["radio_model"]["noise_figure_db"]},
            "dataset": "synthetic" if synthetic else "real"}


def _replay(args, cfg, terrain, rejected):
    signature = _signature(cfg, terrain, args.synthetic)
    dates = (args.calibration_from, args.validation_from, args.confidence_from, args.test_from)
    if args.synthetic:
        if any((args.history_db, args.history_as_of, args.listening, args.labels, args.holdout, *dates)):
            raise ValueError("--synthetic has fixed input data and partition dates")
        history, directory, as_of, packets, labels, listening, start, test = synthetic_inputs(cfg, args.seed)
        if args.action == "train":
            labels = {h: rows for h, rows in labels.items() if packets[h]["rows"][0]["ts"] < test}
        elif args.action == "evaluate":
            labels = {h: rows for h, rows in labels.items() if packets[h]["rows"][0]["ts"] >= test}
        split = Split(start, start + 30 * 60, start + 52 * 60, test)
        return Replay(history, directory, as_of, packets, labels, listening, frozenset({"north"}), set(),
                      split, {**signature, "seed": args.seed}, cfg, terrain)

    if not args.history_db or not args.history_as_of:
        raise ValueError("a replay requires --history-db and --history-as-of")
    archive_path = Path(args.db)
    if args.history_db.resolve() == archive_path.resolve():
        raise ValueError("--history-db must be a separate, earlier snapshot")
    as_of = timestamp(args.history_as_of)
    holdouts = frozenset(oid.strip().lower() for oid in (args.holdout or ()))
    if "" in holdouts:
        raise ValueError("empty --holdout observer ID")
    split = None
    if args.action != "resolve":
        if not all(dates) or not holdouts:
            raise ValueError("a labelled replay requires --calibration-from, --validation-from, "
                             "--confidence-from, --test-from and --holdout")
        split = Split(*(utc_day(date) if len(date) == 10 else timestamp(date) for date in dates))
        if not as_of < split.start < split.tune < split.confidence < split.test:
            raise ValueError("history, development, validation, confidence and test cutoffs must be ordered")
    h = getattr(args, "packet", None)
    if h is not None and (len(h) != 16 or any(c not in "0123456789abcdef" for c in h)):
        raise ValueError("--packet must be a 16-character hexadecimal packet hash")
    labels = read_labels(args.labels, rejected) if args.labels else {}
    hashes = [h] if h else labels
    history, directory, overlap = load_history(args.history_db, args.history_days, as_of, hashes)
    with open_snapshot(archive_path) as archive:
        packets = read_label_groups(archive, hashes)
    signature.update(history_sha256=fingerprint(args.history_db), history_days=args.history_days,
                     archive_sha256=fingerprint(archive_path) if split else None,
                     listening_sha256=fingerprint(args.listening) if args.listening else None,
                     history_as_of=as_of, holdouts=sorted(holdouts))
    return Replay(history, directory, as_of, packets, labels, read_listening(args.listening), holdouts, overlap,
                  split, signature, cfg, terrain)


def _select(tuned, groups):
    def quality(item):
        score = accuracy(groups, item[1])
        return score["top_1"] or 0, score["top_3"] or 0

    return max(tuned, key=quality)


def train(replay, max_error, rejected):
    lots = replay.partition(DEVELOPMENT, rejected)
    fits = {}
    dataset = replay.signature["dataset"]
    for fold in FOLDS:
        hidden = replay.holdouts if fold == "held_out" else frozenset()
        context = replay.fit_reference(hidden)
        groups, exclusions = {}, {}
        for phase, labelled in lots.items():
            groups[phase], exclusions[phase] = replay.examples(labelled, context, hidden=hidden, fitting=True)
        counts = {p: sample_size(rows) for p, rows in groups.items()}
        training = informative(groups["train"])
        tuning = informative(groups["tune"])
        models = {BASELINE: {"tuning": accuracy(groups["tune"]),
                             "calibration": calibrate(groups["confidence"], None, max_error)}}
        estimators = {}
        # Without a tuning set the provisional logistic model uses the predeclared default.
        if training:
            penalties = REGULARIZATION if tuning else (0.1,)
            penalty, logistic = _select([(p, fit_logistic(training, p)) for p in penalties], groups["tune"])
            estimators["logistic"] = logistic, {"l2": penalty}
        tree_status = "insufficient_verified_labels"
        if dataset == "real" and counts["train"]["informative_packets"] >= TREE_MIN_TRAIN and counts["tune"]["informative_packets"] >= TREE_MIN_TUNE:
            try:
                depth, trees = _select([(d, fit_trees(training, d)) for d in (2, 4)], groups["tune"])
                estimators["boosted_trees"] = trees, {"depth": depth}
                tree_status = "fitted"
            except ImportError:
                tree_status = "optional_dependency_missing"
        for name, (model, settings) in estimators.items():
            models[name] = {"parameters": model.dump(), "settings": settings, "tuning": accuracy(groups["tune"], model),
                            "calibration": calibrate(groups["confidence"], model, max_error)}
        selected = _select([(name, model) for name, (model, _) in estimators.items()], groups["tune"])[0] if estimators else BASELINE
        fits[fold] = {"reference_fit": context[3], "counts": counts, "excluded": exclusions, "models": models,
                      "selected": selected, "boosted_trees_status": tree_status}
    return {"signature": replay.signature, "split": vars(replay.split), "folds": fits, "rejected": dict(rejected),
            "validation_max_error": max_error}


def _predict(candidates, model, calibration, fallback):
    paths = rank(candidates, model)
    applied = model is not None and candidates.rows is not None
    calibration = calibration if applied else fallback
    p = confidence(paths, calibration)
    return paths, p, is_answered(p, calibration)


def _valid_probability(value):
    return type(value) in (float, int) and 0 <= value <= 1


def _load_fold(artifact, fold, selected_only=False):
    data = artifact["folds"][fold]
    if data["selected"] not in data["models"]:
        raise ValueError("incompatible selected model")
    names = {BASELINE, data["selected"]} if selected_only else data["models"]
    models, calibrations = {}, {}
    for name in sorted(names):
        record = data["models"][name]
        cal = record["calibration"]
        cutoff = cal["threshold"]
        if (cutoff is not None and not _valid_probability(cutoff)
                or not isinstance(cal["bins"], dict)
                or any(k not in {"0", "1", "2", "3", "4"} or not _valid_probability(p) for k, p in cal["bins"].items())):
            raise ValueError("incompatible calibration")
        calibrations[name] = cal
        models[name] = None if name == BASELINE else load_model(name, record["parameters"])
    return models, calibrations


def _metric_rows(groups, models, calibrations):
    outputs = defaultdict(list)
    for group, w in weighted(groups):
        for name, model in models.items():
            paths, p, answered = _predict(group.candidates, model, calibrations[name], calibrations[BASELINE])
            hits = [path.relays == group.truth for path in paths]
            outputs[name].append((w, bool(hits and hits[0]), any(hits), p, answered))
    return {name: outputs[name] for name in models}


def _metrics(groups, models, calibrations):
    rows = _metric_rows(groups, models, calibrations)
    # Calibration is also compared on the subset where both rankers assign a probability.
    common = [i for i in range(len(groups)) if all(values[i][3] is not None for values in rows.values())]
    return {**sample_size(groups), "common_calibration_paths": len(common),
            "models": {name: {**describe(values),
                              "brier_common": describe([values[i] for i in common])["brier"],
                              "error_at_equal_coverage": {str(c): error_at_coverage(values, c) for c in COVERAGES}}
                       for name, values in rows.items()}}


def evaluate(replay, artifact, rejected):
    if artifact["signature"] != replay.signature or artifact["split"] != vars(replay.split):
        raise ValueError("evaluation data or partition differs from the frozen training artifact")
    lots = replay.partition(("test",), rejected)
    reports = {}
    temporal = replay.fit_reference()
    held_out = replay.fit_reference(replay.holdouts)
    for view, fold, context, hidden in (
        ("temporal", "temporal", temporal, frozenset()),
        ("held_out_masked", "held_out", held_out, replay.holdouts),
        ("held_out_unseen", "held_out", replay.with_unseen_observers(held_out), frozenset()),
    ):
        models, calibrations = _load_fold(artifact, fold)
        examples, exclusions = replay.examples(lots["test"], context, hidden=hidden)
        reports[view] = {**_metrics(examples, models, calibrations), "excluded": exclusions,
                         "selected_on_validation": artifact["folds"][fold]["selected"]}
        if view == "held_out_unseen":
            exposed = [e for e in examples if e.seen_holdout]
            reports[view]["with_unseen_reception"] = _metrics(exposed, models, calibrations)
    return {"status": "evaluated" if lots["test"] else "no_test_labels", "dataset": replay.signature["dataset"],
            "rejected": dict(rejected), "test": reports}


def resolve(replay, args):
    packet = replay.packets.get(args.packet)
    if packet is None:
        raise ValueError(f"packet not found: {args.packet}")
    rx_times = [r["ts"] for r in packet["rows"] if r["direction"] != "tx"]
    if rx_times and min(rx_times) <= replay.as_of:
        raise ValueError("the history snapshot must precede the packet")
    reference, evidence, preset, _ = replay.fit_reference()
    view = PacketPaths(packet, reference, evidence, preset, replay.listening,
                       as_of=timestamp(args.at) if args.at else None)
    baseline = {"bins": {}, "threshold": None}
    model, calibration, name = None, baseline, BASELINE
    reason = "disabled" if not args.experimental else "model_missing"
    if args.experimental and args.model and args.model.is_file():
        try:
            artifact = json.loads(args.model.read_text(encoding="utf-8"))
            signature = _signature(replay.cfg, replay.terrain, args.synthetic)
            if any(artifact["signature"].get(k) != v for k, v in signature.items()):
                raise ValueError("incompatible runtime signature")
            if view.decision_at is not None and artifact["split"]["test"] > view.decision_at:
                raise ValueError("model was fitted after the resolution window")
            trained_preset = artifact["folds"]["temporal"]["reference_fit"]["radio_preset"]
            if trained_preset != (list(preset) if preset else None) or args.packet in replay.overlap:
                raise ValueError("incompatible radio profile or packet in reference history")
            models, calibrations = _load_fold(artifact, "temporal", selected_only=True)
            name = artifact["folds"]["temporal"]["selected"]
            model, baseline = models[name], calibrations[BASELINE]
            calibration = calibrations[name]
            reason = None if model else "model_untrained"
        except (ImportError, OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            reason = "model_incompatible"
    if model is not None and args.at and view.decision_at is not None and timestamp(args.at) < view.decision_at:
        name, model, reason = BASELINE, None, "window_incomplete"
    paths = []
    for prefixes in sorted(view.targets):
        candidates = view.candidates(prefixes, features=model is not None)
        applied = name if candidates.rows is not None else BASELINE
        fallback_reason = reason if model is None else "too_many_candidates" if candidates.rows is None else None
        try:
            ranked, p, answer = _predict(candidates, model, calibration, baseline)
        except (ValueError, ArithmeticError):
            ranked, p, answer = _predict(candidates, None, baseline, baseline)
            applied, fallback_reason = BASELINE, "model_incompatible"
        if applied == BASELINE and not baseline["bins"]:
            answer = bool(ranked and None not in ranked[0].relays)
        paths.append({"prefixes": prefixes, "model": applied, "fallback_reason": fallback_reason,
                      "candidate_count": candidates.size, "status": "resolved" if answer else "indeterminate",
                      "confidence_top_1": p, "decision": ranked[0].relays if answer else "indéterminé",
                      "top_3": [{"relays": c.relays, "score_delta": c.score - ranked[0].score} for c in ranked]})
    return {"packet_hash": args.packet, "decision_at": view.decision_at, "paths": paths,
            "status": "ranked" if paths else "indeterminate", "fallback_reason": reason}


def _write_model(path, artifact):
    encoded = json.dumps(artifact, sort_keys=True, indent=2, allow_nan=False)
    with path.open("x", encoding="utf-8") as output:
        output.write(encoded + "\n")


def run_command(args, cfg):
    terrain = None if args.no_terrain else args.terrain or Path(__file__).with_name("brussels-eudem.json")
    rejected = Counter()
    try:
        if not math.isfinite(args.history_days) or args.history_days <= 0:
            raise ValueError("--history-days must be positive and finite")
        if args.action == "train" and not _valid_probability(args.max_error):
            raise ValueError("--max-error must be in [0, 1]")
        if args.action == "train" and args.test_labels_sha256 is not None:
            digest = args.test_labels_sha256
            if args.synthetic or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ValueError("--test-labels-sha256 requires a real dataset and a lowercase SHA-256")
        if not args.synthetic and not args.labels and args.action != "resolve":
            with open_snapshot(Path(args.db)) as archive:
                report = {"dataset": "real", "status": "no_verified_labels", "verified_paths": 0, "inventory": inventory(archive)}
        else:
            replay = _replay(args, cfg, terrain, rejected)
            if args.action == "train":
                artifact = train(replay, args.max_error, rejected)
                artifact["development_labels_sha256"] = fingerprint(args.labels) if args.labels else None
                artifact["test_labels_sha256"] = args.test_labels_sha256
                _write_model(args.model, artifact)
                report = {"dataset": replay.signature["dataset"], "status": "trained" if any(
                    f["selected"] != BASELINE for f in artifact["folds"].values()) else "insufficient_labels",
                    "model": str(args.model), "rejected": artifact["rejected"], "folds": {
                        name: {**fold, "models": {m: {k: v for k, v in data.items() if k != "parameters"}
                                                   for m, data in fold["models"].items()}}
                        for name, fold in artifact["folds"].items()}}
            elif args.action == "evaluate":
                artifact = json.loads(args.model.read_text(encoding="utf-8"))
                test_digest = fingerprint(args.labels) if args.labels else None
                if artifact["test_labels_sha256"] is not None and test_digest != artifact["test_labels_sha256"]:
                    raise ValueError("test labels differ from the frozen SHA-256")
                report = evaluate(replay, artifact, rejected)
                report.update(model_sha256=fingerprint(args.model), test_labels_sha256=test_digest)
            else:
                report = resolve(replay, args)
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error, ImportError) as error:
        raise SystemExit(f"path-ranker: {error}") from error
    print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False))
