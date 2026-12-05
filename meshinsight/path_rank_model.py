"""Grouped ranking objectives, calibration and scoring for the experimental ranker."""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from statistics import fmean, pstdev

from .path_benchmark import GAP_BINS, MIN_CALIBRATION_OUTCOME_PACKETS, MIN_CALIBRATION_PACKETS
from .path_rank_features import FEATURES, Candidates
from .path_ranking import RankedPath
from .resolve import pava_decreasing

BASELINE = "resolver_2_6"
REGULARIZATION = (0.01, 0.1, 1.0)
TREE_MIN_TRAIN = 500
TREE_MIN_TUNE = 100
MIN_THRESHOLD_PACKETS = 10
COVERAGES = (0.10, 0.25, 0.50, 0.75, 1.0)


@dataclass
class Example:
    packet_hash: str
    prefixes: tuple
    truth: tuple
    candidates: Candidates
    seen_holdout: bool

    @property
    def positive(self):
        return next((i for i, p in enumerate(self.candidates.paths) if p.relays == self.truth), None)


def weighted(groups):
    counts = Counter(g.packet_hash for g in groups)
    return [(g, 1 / counts[g.packet_hash]) for g in groups]


def informative(groups):
    return [g for g in groups if g.candidates.rows and g.candidates.size > 1 and g.positive is not None]


def sample_size(groups):
    return {
        "packets": len({g.packet_hash for g in groups}),
        "paths": len(groups),
        "candidate_rows": sum(len(g.candidates.rows or ()) for g in groups),
        "generation_failures": sum(not g.candidates.contains(g.truth) for g in groups),
        "too_many_candidates": sum(bool(g.candidates.paths and g.candidates.rows is None) for g in groups),
        "informative_packets": len({g.packet_hash for g in informative(groups)}),
    }


def _dot(left, right):
    return sum(a * b for a, b in zip(left, right))


class Logistic:
    def __init__(self, mean, scale, coefficients):
        self.mean = mean
        self.scale = scale
        self.coefficients = coefficients

    def vector(self, row):
        return tuple(0.0 if x is None else (x - mean) / scale
                     for x, mean, scale in zip(row, self.mean, self.scale)) + tuple(x is None for x in row)

    def scores(self, rows):
        return [_dot(self.vector(row), self.coefficients) for row in rows]

    def dump(self):
        return {"mean": self.mean, "scale": self.scale, "coefficients": self.coefficients}


def fit_logistic(groups, penalty):
    # Conditional multinomial logistic loss. The normalizer covers only candidates for the same
    # packet and prefix route. Each packet contributes total weight one.
    rows = [r for g in groups for r in g.candidates.rows]
    columns = [[x for x in col if x is not None] for col in zip(*rows)]
    dim = 2 * len(FEATURES)
    model = Logistic([fmean(c) if c else 0.0 for c in columns],
                     [max(pstdev(c), 1e-6) if c else 1.0 for c in columns], [0.0] * dim)
    queries = [([model.vector(r) for r in g.candidates.rows], g.positive, weight)
               for g, weight in weighted(groups)]
    total = sum(w for _, _, w in queries)

    def loss_gradient(coefs, gradient=False):
        loss = penalty * _dot(coefs, coefs) / 2
        grad = [penalty * c for c in coefs]
        for vectors, target, weight in queries:
            logits = [_dot(coefs, v) for v in vectors]
            maximum = max(logits)
            terms = [math.exp(score - maximum) for score in logits]
            denom = sum(terms)
            factor = weight / total
            loss += factor * (maximum - logits[target] + math.log(denom))
            if gradient:
                for i, (row, term) in enumerate(zip(vectors, terms)):
                    error = (term / denom - (i == target)) * factor
                    for j, value in enumerate(row):
                        grad[j] += error * value
        return loss, grad

    step = 1.0
    for _ in range(250):
        current = model.coefficients
        loss, grad = loss_gradient(current, gradient=True)
        squared = _dot(grad, grad)
        if squared < 1e-10:
            break
        for _ in range(40):
            proposed = [c - step * g for c, g in zip(current, grad)]
            if loss_gradient(proposed)[0] <= loss - 0.25 * step * squared:
                model.coefficients = proposed
                step *= 1.5
                break
            step *= 0.5
        else:
            break
    return model


class BoostedTrees:
    def __init__(self, booster, np):
        self.booster, self.np = booster, np

    def matrix(self, rows):
        return self.np.asarray(rows, dtype=float)

    def scores(self, rows):
        from xgboost.core import XGBoostError

        try:
            return self.booster.inplace_predict(self.matrix(rows)).tolist()
        except XGBoostError as error:
            raise ValueError("the boosted tree model could not score the candidates") from error

    def dump(self):
        return json.loads(self.booster.save_raw(raw_format="json"))


def fit_trees(groups, depth):
    import numpy as np
    import xgboost as xgb

    rows, labels, sizes, weights = [], [], [], []
    for group, weight in weighted(groups):
        n = len(group.candidates.rows)
        rows.extend(group.candidates.rows)
        labels.extend(int(i == group.positive) for i in range(n))
        sizes.append(n)
        weights.append(weight)
    matrix = xgb.DMatrix(np.asarray(rows, dtype=float), label=labels, group=sizes, weight=weights, nthread=1)
    booster = xgb.train({"objective": "rank:pairwise", "tree_method": "hist", "max_depth": depth,
                         "eta": 0.1, "nthread": 1, "seed": 26}, matrix, num_boost_round=80)
    return BoostedTrees(booster, np)


def _numbers(values, count, *, positive=False):
    if (len(values) != count or any(type(x) not in (int, float) or not math.isfinite(x)
                                    or (positive and x <= 0) for x in values)):
        raise ValueError("invalid ranker coefficients")
    return values


def load_model(name, data):
    if name == "logistic":
        n = len(FEATURES)
        return Logistic(_numbers(data["mean"], n), _numbers(data["scale"], n, positive=True),
                        _numbers(data["coefficients"], 2 * n))
    if name == "boosted_trees":
        import numpy as np
        import xgboost as xgb

        booster = xgb.Booster(params={"nthread": 1})
        try:
            booster.load_model(bytearray(json.dumps(data), "utf-8"))
        except xgb.core.XGBoostError as error:
            raise ValueError("incompatible boosted tree model") from error
        if booster.num_features() != len(FEATURES):
            raise ValueError("incompatible boosted tree features")
        return BoostedTrees(booster, np)
    raise ValueError(f"unknown model: {name}")


def rank(candidates, model=None):
    if model is None or candidates.rows is None:
        return candidates.paths[:3]
    scores = model.scores(candidates.rows)
    if len(scores) != len(candidates.paths) or not all(math.isfinite(s) for s in scores):
        raise ValueError("ranker produced invalid scores")
    return sorted((RankedPath(p.relays, s) for p, s in zip(candidates.paths, scores)),
                  key=lambda p: -p.score)[:3]


def accuracy(groups, model=None):
    rows = [(g.truth, rank(g.candidates, model), w) for g, w in weighted(groups)]
    total = sum(w for _, _, w in rows)
    return {f"top_{k}": sum(w for truth, paths, w in rows if any(p.relays == truth for p in paths[:k])) / total
            if total else None for k in (1, 3)}


def gap_bin(paths):
    if len(paths) < 2 or None in paths[0].relays:
        return None
    gap = paths[0].score - paths[1].score
    return str(sum(gap >= edge for edge in GAP_BINS))


def calibrate(groups, model, max_error):
    if model is not None:
        groups = [g for g in groups if g.candidates.rows is not None]
    rows = []
    outcomes = defaultdict(set)
    cells = defaultdict(lambda: [0.0, 0.0])
    for g, w in weighted(groups):
        paths = rank(g.candidates, model)
        bucket = gap_bin(paths)
        if bucket is not None:
            hit = paths[0].relays == g.truth
            outcomes[hit].add(g.packet_hash)
            cells[bucket][0] += w
            cells[bucket][1] += w * hit
            rows.append((w, hit, bucket))
    packets = len(outcomes[True] | outcomes[False])
    fitted = packets >= MIN_CALIBRATION_PACKETS and min(map(len, outcomes.values())) >= MIN_CALIBRATION_OUTCOME_PACKETS
    bins, threshold = {}, None
    if fitted:
        order = sorted(cells)
        probs = pava_decreasing([-cells[b][1] / cells[b][0] for b in order], [cells[b][0] for b in order])
        bins = {b: max(0.0, min(1.0, -p)) for b, p in zip(order, probs)}
        for cutoff in sorted(set(bins.values())):
            answered = [(w, hit) for w, hit, b in rows if bins[b] >= cutoff]
            total = sum(w for w, _ in answered)
            if total >= MIN_THRESHOLD_PACKETS and sum(w for w, hit in answered if not hit) / total <= max_error:
                threshold = cutoff
                break
    return {"packets": packets, "correct_packets": len(outcomes[True]), "incorrect_packets": len(outcomes[False]),
            "status": "fitted" if fitted else "insufficient_labels", "bins": bins, "threshold": threshold}


def confidence(paths, calibration):
    return calibration["bins"].get(gap_bin(paths))


def is_answered(p, calibration):
    cutoff = calibration["threshold"]
    return p is not None and cutoff is not None and p >= cutoff


def describe(rows):
    # Each row has packet weight, top-1/top-3 hits, calibrated probability and decision.
    total = sum(w for w, *_ in rows)
    known = [(w, hit, p) for w, hit, _, p, _ in rows if p is not None]
    answered = [(w, hit) for w, hit, _, _, answer in rows if answer]
    confidence_weight = sum(w for w, _, _ in known)
    coverage_weight = sum(w for w, _ in answered)
    reliability = []
    for i in range(5):
        cell = [(w, hit, p) for w, hit, p in known if min(4, int(p * 5)) == i]
        weight = sum(w for w, _, _ in cell)
        if weight:
            reliability.append({"lo": i / 5, "hi": (i + 1) / 5, "paths": len(cell),
                                "weight": weight,
                                "accuracy": sum(w * hit for w, hit, _ in cell) / weight,
                                "confidence": sum(w * p for w, _, p in cell) / weight})
    return {
        "top_1": sum(w * hit for w, hit, _, _, _ in rows) / total if total else None,
        "top_3": sum(w * hit for w, _, hit, _, _ in rows) / total if total else None,
        "coverage": min(1.0, coverage_weight / total) if total else None,
        "answered_paths": len(answered),
        "selective_error": sum(w for w, hit in answered if not hit) / coverage_weight if coverage_weight else None,
        "calibrated_paths": len(known),
        "brier": sum(w * (p - hit) ** 2 for w, hit, p in known) / confidence_weight if confidence_weight else None,
        "reliability": reliability,
    }


def error_at_coverage(rows, coverage):
    target = coverage * sum(w for w, *_ in rows)
    bins = defaultdict(lambda: [0.0, 0.0])
    for w, hit, _, p, _ in rows:
        if p is not None:
            bins[p][0] += w
            bins[p][1] += w * (not hit)
    if target <= 0 or sum(w for w, _ in bins.values()) + 1e-9 < target:
        return None
    remaining, errors = target, 0.0
    for p in sorted(bins, reverse=True):
        w, e = bins[p]
        used = min(remaining, w)
        errors += used * e / w
        remaining -= used
        if remaining <= 0:
            break
    return errors / target
