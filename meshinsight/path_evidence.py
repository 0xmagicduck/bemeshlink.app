"""Find reviewable flood paths in CoreScope RX/TX observations."""
from __future__ import annotations

import json
import math
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .decoder import PT_TRACE, decode, parse_radio
from .path_benchmark_data import fingerprint, timestamp
from .sources.corescope import CoreScopeSource, epoch_to_iso

ON8AR = "https://analyzer.on8ar.eu"
KEY = re.compile(r"[0-9a-f]{64}")
PREFIX = re.compile(r"(?:[0-9a-f]{2}){1,3}")


@dataclass(frozen=True)
class Observation:
    observation_id: str
    transmission_id: str = field(compare=False)
    observer: str
    direction: str
    ts: float
    path: tuple[str, ...]
    radio: tuple | None

    def reference(self):
        return {"observation_id": self.observation_id, "transmission_id": self.transmission_id,
                "observer": self.observer, "ts": epoch_to_iso(self.ts), "prefixes": self.path, "radio": self.radio}


def observation(row, transmission_id):
    path = row["path_json"]
    if isinstance(path, str):
        path = json.loads(path)
    if not isinstance(path, list) or len(path) > 63:
        raise ValueError("unavailable observation path")
    path = tuple(p.lower() for p in path)
    if any(not PREFIX.fullmatch(p) for p in path) or len({len(p) for p in path}) > 1:
        raise ValueError("invalid flood path prefixes")
    oid, row_id = row["observer_id"], row["id"]
    direction = row.get("direction")
    if not isinstance(oid, str) or not oid or row_id is None:
        raise ValueError("missing observation identity")
    preset = parse_radio(row.get("radio"))
    if preset and not all(math.isfinite(v) for v in preset):
        preset = None
    if direction not in ("rx", "tx"):
        direction = ""
    return Observation(str(row_id), transmission_id, oid.lower(), direction, timestamp(row["timestamp"]),
                       path, preset)


def _events(pages, counts):
    observations = {}
    conflicts = set()
    frames = {}
    for page in pages:
        counts["pages"] += 1
        for record in page:
            counts["transmissions"] += 1
            if not isinstance(record, dict):
                counts["invalid_transmissions"] += 1
                continue
            rows = record.get("observations")
            if not isinstance(rows, list) or not rows:
                counts["unexpanded_transmissions"] += 1
                continue
            if type(record.get("observation_count")) is int and record["observation_count"] > len(rows):
                counts["incomplete_transmissions"] += 1
            try:
                frame = decode(record["raw_hex"])
                tx_id = record["id"]
                if frame.hash != record["hash"] or tx_id is None:
                    raise ValueError("packet hash or transmission identity")
            except (KeyError, TypeError, ValueError):
                counts["invalid_transmissions"] += 1
                continue
            # The content hash alone does not distinguish radio transport scopes.
            key = frame.hash, frame.route_type, frame.transport_codes, frame.payload_ver
            frames[key] = frame
            for row in rows:
                try:
                    event = observation(row, str(tx_id))
                except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
                    counts["invalid_observations"] += 1
                    continue
                indexed = key, event
                earlier = observations.setdefault(event.observation_id, indexed)
                if earlier != indexed:
                    conflicts.add(event.observation_id)
    counts["conflicting_observations"] = len(conflicts)
    grouped = defaultdict(list)
    for oid, (key, event) in observations.items():
        if oid not in conflicts:
            counts["observations"] += 1
            counts[{"rx": "rx_observations", "tx": "tx_observations"}.get(event.direction, "unknown_direction")] += 1
            grouped[key].append(event)
    return frames, grouped


def _compatible(a, b):
    return not a.radio or not b.radio or a.radio == b.radio


def _before(target, events, gap, *, same_observer):
    return [event for event in events
            if (event.observer == target.observer) == same_observer
            and 0 <= target.ts - event.ts <= gap and _compatible(target, event)]


def _one(options, kind):
    if not options:
        return None, f"missing_{kind}"
    if len(options) > 1:
        return None, f"ambiguous_{kind}"
    return options[0], None


def _follow(final, relays_by_path, rx_by_path, gap):
    receiver = final
    chain = []
    used = {final.observer}
    for size in range(len(final.path), 0, -1):
        tx, failure = _one(_before(receiver, relays_by_path.get(final.path[:size], ()), gap, same_observer=False),
                           "relay_tx")
        if failure:
            return failure, None
        if tx.observer in used:
            return "repeated_relay", None
        local_rx, failure = _one(_before(tx, rx_by_path.get(final.path[:size - 1], ()), gap, same_observer=True),
                                 "relay_rx")
        if failure:
            return failure, None
        if not receiver.radio or not tx.radio or not local_rx.radio:
            return "missing_radio_profile", None
        chain.append({"relay": tx.observer, "rx": local_rx.reference(), "tx": tx.reference()})
        used.add(tx.observer)
        receiver = local_rx
    return "matched_for_review", chain[::-1]


def audit(pages, gap):
    counts = Counter({k: 0 for k in ("pages", "transmissions", "observations", "rx_observations",
                                    "tx_observations", "relay_tx_observations", "relay_tx_with_matching_rx",
                                    "unexpanded_transmissions", "incomplete_transmissions")})
    frames, grouped = _events(pages, counts)
    outcomes = Counter()
    proposals = []
    for key, events in sorted(grouped.items(), key=lambda item: min(e.ts for e in item[1])):
        frame = frames[key]
        if not frame.is_flood or frame.payload_type == PT_TRACE:
            counts["out_of_scope_packet_groups"] += 1
            continue
        relays_by_path, rx_by_path = defaultdict(list), defaultdict(list)
        for event in events:
            if event.direction == "rx":
                rx_by_path[event.path].append(event)
            elif (event.direction == "tx" and event.path and KEY.fullmatch(event.observer)
                  and event.observer.startswith(event.path[-1]) and event.observer != frame.origin_pubkey):
                relays_by_path[event.path].append(event)
        for path, relays in relays_by_path.items():
            counts["relay_tx_observations"] += len(relays)
            counts["relay_tx_with_matching_rx"] += sum(
                any(rx.observer != tx.observer and 0 <= rx.ts - tx.ts <= gap and tx.radio and tx.radio == rx.radio
                    for rx in rx_by_path.get(path, ()))
                for tx in relays
            )
        for path, copies in rx_by_path.items():
            if not path:
                continue
            for rx in copies:
                outcome, chain = _follow(rx, relays_by_path, rx_by_path, gap)
                outcomes[outcome] += 1
                if chain is not None:
                    proposals.append({"packet_hash": frame.hash, "prefixes": path, "observer": rx.observer,
                                      "received_at": epoch_to_iso(rx.ts), "final_rx": rx.reference(), "hops": chain,
                                      "status": outcome, "complete": False})
    return {"counts": dict(counts), "rx_outcomes": dict(outcomes), "matched_for_review": proposals,
            "verified_paths": 0}


def _captured_page(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("packets"), list):
        raise ValueError(f"{path}: expected an ON8AR /api/packets response")
    return data["packets"]


def run_command(args):
    try:
        if not math.isfinite(args.max_gap) or args.max_gap <= 0:
            raise ValueError("--max-gap must be positive and finite")
        if args.capture:
            if args.since or args.until:
                raise ValueError("--capture replays whole saved pages; omit --since and --until")
            pages = (_captured_page(path) for path in args.capture)
            source = {"capture_sha256": {str(path): fingerprint(path) for path in args.capture}}
        else:
            end = timestamp(args.until) if args.until else time.time()
            start = timestamp(args.since) if args.since else end - 3600
            if start >= end:
                raise ValueError("--since must precede --until")
            core = CoreScopeSource(ON8AR, page_size=1000, verbose=False)
            pages = core.packet_pages(start, end)
            source = {"api": core.base, "since": epoch_to_iso(start), "until": epoch_to_iso(end)}
        report = {**source, "max_gap_s": args.max_gap, **audit(pages, args.max_gap)}
    except (OSError, RuntimeError, TypeError, ValueError) as error:
        raise SystemExit(f"path-evidence: {error}") from error
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False))
