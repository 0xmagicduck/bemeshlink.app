"""Path ranking for the offline resolver benchmark."""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from heapq import nsmallest

from . import radio
from .decoder import PT_TRACE
from .geo import haversine_km
from .resolve import TINY, Resolver
from .terrain import OBSERVER_HEIGHT_M, REPEATER_HEIGHT_M


@dataclass(frozen=True)
class RankedPath:
    relays: tuple[str | None, ...]
    score: float


def _best(paths, limit):
    return nsmallest(limit, paths, key=lambda item: (-item[0], item[1]))


def route_indices(parents, target):
    route = []
    while target >= 0:
        route.append(target)
        target = parents[target]
    return route[::-1]


def rank_path(resolver: Resolver, job, target: int, reception=None, *,
              enumerate_up_to=0) -> tuple[list[RankedPath], list[list]]:
    """Rank distinct assignments on the target path, maximizing over the other branches.

    Return all assignments if the complete space fits enumerate_up_to, otherwise the top three.
    The reference uses the factors of Resolver.solve. Keeping three prefixes per current
    state suffices: every continuation of that state adds the same factor to those prefixes.
    """
    kind, parents, prefixes, anchors, root, excluded, _, heard = job
    route = route_indices(parents, target)
    on_path = set(route)
    states, unary, matrices = {}, {}, {}
    origin = excluded if kind == "tree" else None
    log = lambda value: math.log(max(TINY, value))
    for i, (parent, prefix) in enumerate(zip(parents, prefixes)):
        if i != route[0] and parent not in states:
            continue
        ex = excluded if excluded and excluded.startswith(prefix) else None
        keys, priors = resolver._states(prefix, ex)
        states[i] = keys
        unary[i] = [log(value) for value in priors]
        if len(keys) > 1:
            for anchor in anchors.get(i, ()):
                if anchor:
                    unary[i] = [score + log(factor) for score, factor in
                                zip(unary[i], resolver._anchor(prefix, keys, anchor, ex))]
            if parent < 0 and (origin or root):
                factors = ([resolver._pp(origin, pk) for pk in keys] if origin else
                           resolver._anchor(prefix, keys, root, ex))
                unary[i] = [score + log(factor) for score, factor in zip(unary[i], factors)]
        if reception:
            unary[i] = [score + reception.at(i, pk) for score, pk in zip(unary[i], keys)]
            if parent < 0:
                unary[i] = [score + reception.model.edge(origin, pk) for score, pk in zip(unary[i], keys)]
        if parent >= 0:
            pp = prefixes[parent]
            pex = excluded if excluded and excluded.startswith(pp) else None
            matrix = resolver._matrix(pp, states[parent], prefix, keys, (pp, pex, prefix, ex))
            confirmed = heard.get(parent, ())
            matrices[i] = [
                [log(resolver.prior.at0() if v in confirmed and u != v else value)
                 + (reception.model.edge(u, v) if reception else 0.0)
                 for v, value in zip(keys, row)]
                for u, row in zip(states[parent], matrix)
            ]

    for i in reversed(states):
        if i in on_path:
            continue
        parent = parents[i]
        unary[parent] = [score + max(edge + child for edge, child in zip(row, unary[i]))
                         for score, row in zip(unary[parent], matrices[i])]

    route_states = [states[i] for i in route]
    size = math.prod(map(len, route_states))
    limit = size if size <= enumerate_up_to else 3
    partial = [[(value, (j,))] for j, value in enumerate(unary[route[0]])]
    for i in route[1:]:
        partial = [
            _best(((score + matrices[i][k][j] + value, path + (j,))
                   for k, options in enumerate(partial) for score, path in options), limit)
            for j, value in enumerate(unary[i])
        ]
    paths = [RankedPath(tuple(states[i][j] for i, j in zip(route, path)), score)
             for score, path in _best((option for options in partial for option in options), limit)]
    return paths, route_states


def observer_state(heard: bool, interval: str | None) -> str:
    if heard:
        return "heard"
    return {"offline": "offline", "online": "online_silent"}.get(interval, "unknown")


class ReceptionModel:
    """Fixed, experimental additions to 2.6. Its scores require external calibration."""

    def __init__(self, analyzer, profiles, terrain):
        self.analyzer = analyzer
        self.profiles = profiles
        self.terrain = terrain
        self.links = {}

    def loss(self, tx, rx, receiver_height):
        key = tx, rx, receiver_height
        if key not in self.links:
            a, b = self.analyzer.loc_of(tx), self.analyzer.loc_of(rx)
            distance = haversine_km(*a, *b) if a and b else None
            terrain = (self.terrain.loss(a, b, distance, REPEATER_HEIGHT_M, receiver_height)
                       if self.terrain and distance is not None else None)
            self.links[key] = distance, terrain
        return self.links[key]

    def expected_snr(self, tx, rx):
        distance, terrain = self.loss(tx, rx, OBSERVER_HEIGHT_M)
        if distance is None:
            return None
        desense = self.profiles.get(rx, {}).get("desense_db")
        return 12 - 23 * math.log10(max(1, distance)) - (terrain or 0) - (desense or 0)

    def edge(self, tx, rx):
        if tx is None or rx is None or tx == rx:
            return 0.0
        _, terrain = self.loss(tx, rx, REPEATER_HEIGHT_M)
        return -0.04 * (terrain or 0)

    def for_packet(self, packet, job, availability):
        return PacketReception(self, packet, job, availability)


class PacketReception:
    def __init__(self, model, packet, job, availability):
        self.model = model
        self.receptions = defaultdict(dict)
        self.availability = availability if job[0] == "tree" else {}
        for oid, _, snr, rssi, path in packet["obs"]:
            if job[0] == "tree":
                at = job[6].get(tuple(path))
            elif packet["type"] != PT_TRACE:
                k = len(job[2]) - len(path)
                at = k - 1 if k > 0 and job[2][k:] == path else None
            else:
                at = None
            if at is not None:
                # One RF term per receiver and transmission, even when feeds duplicate a copy.
                self.receptions[at].setdefault(oid, (snr, rssi))

    def at(self, transmission, tx):
        if tx is None:
            return 0.0
        heard = self.receptions.get(transmission, {})
        score = 0.0
        for rx in sorted(heard.keys() | self.availability.keys()):
            if tx == rx:
                continue
            state = observer_state(rx in heard, self.availability.get(rx))
            if state == "heard":
                snr, rssi = heard[rx]
                if not radio.valid_snr(snr):
                    continue
                expected = self.model.expected_snr(tx, rx)
                if expected is not None:
                    value, censored = radio.true_snr(snr, rssi, self.model.profiles.get(rx))
                    error = value - expected
                    if censored:
                        error = max(0, error)
                    score += max(-3.0, 1.3 - 0.5 * (error / 8.0) ** 2)
            elif state == "online_silent":
                expected = self.model.expected_snr(tx, rx)
                if expected is not None:
                    margin = (expected - self.model.analyzer.floor) / 5.0
                    score -= 0.35 * math.log1p(math.exp(min(12, margin)))
        return score
