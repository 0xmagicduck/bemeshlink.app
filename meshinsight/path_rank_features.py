"""Reconstruct the 2.6 candidate set and its point-in-time ranking inputs."""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass

from . import radio
from .decoder import parse_radio
from .path_benchmark_data import listening_at
from .path_ranking import RankedPath, observer_state, rank_path, route_indices
from .store import text_to_path
from .terrain import OBSERVER_HEIGHT_M, REPEATER_HEIGHT_M

WINDOW_S = 30
LISTENING_MARGIN_S = 5
MAX_CANDIDATES = 1024
STATES = ("heard", "offline", "online_silent", "unknown")
MEASURES = (
    "hop_distance_km", "hop_terrain_db", "hop_link_history",
    "rx_distance_km", "rx_terrain_db", "rx_link_history", "snr_db", "rssi_dbm",
    "snr_residual_db", "rssi_residual_db", "silent_expected_margin_db",
)
FEATURES = (
    "score_2_6", "hops", "unknown_relays", "self_receptions", "snr_missing", "rssi_missing",
    *STATES,
    *(f"{measure}_{stat}" for measure in MEASURES for stat in ("mean", "max", "count")),
)


@dataclass
class Candidates:
    paths: list[RankedPath]
    states: list[list]
    rows: list[tuple] | None

    @property
    def size(self):
        return math.prod(map(len, self.states)) if self.states else 0

    def contains(self, relays):
        return len(relays) == len(self.states) and all(pk in keys for pk, keys in zip(relays, self.states))


class PacketPaths:
    def __init__(self, packet, resolver, model, preset, listening, hidden=(), *, as_of=None):
        self.resolver = resolver
        self.model = model
        an = model.analyzer
        # The decision window starts on the first usable received copy in this view.
        usable = [r for r in packet["rows"] if r["observer"] not in hidden
                  and (as_of is None or r["ts"] <= as_of) and not an._excluded_radio(r)]
        self.decision_at = usable[0]["ts"] + WINDOW_S if usable else None
        rows = [r for r in usable if r["ts"] <= self.decision_at]
        p = {**packet, "obs": [(r["observer"], r["ts"], r["snr"], r["rssi"], text_to_path(r["path"])) for r in rows]}
        self.job = an._tree_jobs(p)
        kind, _, prefixes, _, _, _, index, _ = self.job
        self.targets = (index if kind == "tree" else {tuple(prefixes): len(prefixes) - 1}) if rows and prefixes else {}
        self.observed_by = {r["observer"] for r in rows}
        available = {}
        if rows and kind == "tree":
            explicit = {parse_radio(r["radio"] or an.observers.get(r["observer"], {}).get("radio")) for r in rows}
            end = rows[-1]["ts"] + LISTENING_MARGIN_S
            cutoff = min(self.decision_at, as_of) if as_of is not None else self.decision_at
            if end <= cutoff:
                matching = preset if explicit == {preset} else None
                available = listening_at({oid: windows for oid, windows in listening.items() if oid not in hidden},
                                         rows[0]["ts"] - LISTENING_MARGIN_S, end, matching, as_of=cutoff)
        self.observers = (an.observers.keys() | self.observed_by | available.keys()) - set(hidden)
        self.reception = model.for_packet(p, self.job, available)
        self.radio_inputs = {}

    def candidates(self, prefixes, *, features=True):
        target = self.targets.get(prefixes)
        if target is None:
            return Candidates([], [], None)
        paths, states = rank_path(self.resolver, self.job, target,
                                  enumerate_up_to=MAX_CANDIDATES if features else 0)
        candidates = Candidates(paths, states, None)
        if features and len(paths) == candidates.size:
            route = route_indices(self.job[1], target)
            candidates.rows = [self._row(route, p) for p in paths]
        return candidates

    def _row(self, route, path):
        relays = path.relays
        counts = Counter()
        measures = {name: [] for name in MEASURES}

        def record(name, value):
            if value is not None and math.isfinite(value):
                measures[name].append(value)

        upstream = self.job[5]
        for i, pk in zip(route, relays):
            if upstream is not None and pk is not None:
                distance, terrain = self.model.loss(upstream, pk, REPEATER_HEIGHT_M)
                record("hop_distance_km", distance)
                record("hop_terrain_db", terrain)
                record("hop_link_history", self._history(upstream, pk))
            upstream = pk
            counts_at, values_at = self._reception_features(i, pk)
            counts.update(counts_at)
            for name, value in values_at:
                record(name, value)
        return (
            path.score, len(route), relays.count(None), counts["self"], counts["snr_missing"], counts["rssi_missing"],
            *(counts[state] for state in STATES),
            *(stat for values in measures.values()
              for stat in (sum(values) / len(values) if values else None,
                           max(values, default=None), len(values))),
        )

    def _history(self, tx, rx):
        if tx is None or rx is None or tx not in self.resolver.nodes or rx not in self.resolver.nodes:
            return None
        edges = self.resolver.edges
        return math.log1p(edges.get((tx, rx), 0.0) + edges.get((rx, tx), 0.0))

    def _reception_features(self, i, pk):
        key = i, pk
        if key in self.radio_inputs:
            return self.radio_inputs[key]
        heard = self.reception.receptions.get(i, {})
        counts, values = Counter(), []
        for oid in sorted(self.observers):
            state = observer_state(oid in heard, self.reception.availability.get(oid))
            counts[state] += 1
            if state == "heard":
                snr, rssi = heard[oid]
                snr = snr if radio.valid_snr(snr) else None
                rssi = rssi if radio.valid_rssi(rssi) else None
                counts["snr_missing"] += snr is None
                counts["rssi_missing"] += rssi is None
                values.extend((("snr_db", snr), ("rssi_dbm", rssi)))
                if pk == oid:
                    counts["self"] += 1
                if pk is None or pk == oid:
                    continue
                distance, terrain = self.model.loss(pk, oid, OBSERVER_HEIGHT_M)
                values.extend((("rx_distance_km", distance), ("rx_terrain_db", terrain),
                               ("rx_link_history", self._history(pk, oid))))
                expected = self.model.expected_snr(pk, oid)
                profile = self.model.profiles.get(oid, {})
                if expected is not None and snr is not None:
                    measured, censored = radio.true_snr(snr, rssi, profile)
                    residual = measured - expected
                    values.append(("snr_residual_db", abs(residual) if not censored else max(0, residual)))
                if expected is not None and rssi is not None and (noise := profile.get("noise_dbm")) is not None:
                    modeled = expected if profile.get("semantics") == "signal" else 10 * math.log10(1 + 10 ** (expected / 10))
                    values.append(("rssi_residual_db", abs(rssi - noise - modeled)))
            elif state == "online_silent" and pk is not None and pk != oid:
                expected = self.model.expected_snr(pk, oid)
                if expected is not None:
                    values.append(("silent_expected_margin_db", expected - self.model.analyzer.floor))
        self.radio_inputs[key] = counts, values
        return counts, values
