"""Repeater clock health, read from the timestamps signed in adverts.

Every advert carries the sender's RTC time, signed with its key. The offset
between that time and the moment the advert was received tells how far off the
node's clock is. Reading it from the *last* advert alone is misleading:

* a node without a battery-backed RTC restarts its clock at a firmware epoch on
  every reboot (MeshCore's ``VolatileRTCClock`` starts at 2024-05-15 10:52:31 UTC;
  newer builds start at their build date) and usually sends an advert right at
  boot, before anyone sets the time again. That single advert means "rebooted",
  not "clock never set";
* the receive time is the observer's clock, which can be off as well: observers
  are calibrated against each other on transmissions they heard together;
* a clock that changed (set, reset, corrected) must not be averaged with what it
  was before.

The series is therefore cut into regimes at every jump of more than an hour, and
the current regime is summarised by the median of its last adverts. Thresholds
match CoreScope (the ON8AR analyzer): ≤ 5 min ok, ≤ 1 h drift. A clock more than
24 h behind was never set since the last boot: ``reset`` if it was right before
that reboot, ``unset`` otherwise. Anything else beyond 1 h is ``wrong``.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from typing import Iterable

VOLATILE_EPOCH = 1715770351      # MeshCore VolatileRTCClock base time (2024-05-15 10:52:31 UTC)
OK_S = 300.0                     # CoreScope "ok"
DRIFT_S = 3600.0                 # CoreScope "warning" upper bound
UNSET_S = 86400.0                # more than a day behind: RTC restarted at a firmware epoch
JUMP_S = 3600.0                  # a step larger than this is a clock change, not drift
RECENT_N = 5                     # adverts summarised in the current regime
BOOT_UPTIME_S = 600              # advert claimed within 10 min of the volatile epoch: sent at boot
MAX_UPTIME_S = 365 * 86400       # beyond this a "behind" clock started from a build date, not the epoch
CATEGORIES = ("ok", "drift", "wrong", "reset", "unset")


def observer_offsets(groups: Iterable[list[tuple[str, float]]], min_n: int = 10,
                     max_abs: float = 3600.0) -> dict[str, float]:
    """Clock offset of each observer against the consensus of the others.

    ``groups`` are receptions of one physical transmission (same packet, same path) by
    several observers: they happened at the same instant, so each observer's deviation
    from the group median is its clock error (plus its upload latency). Observers seen
    in fewer than ``min_n`` such groups, or wildly off, are left uncorrected."""
    devs: dict[str, list[float]] = defaultdict(list)
    for g in groups:
        if len(g) < 3:
            continue
        med = statistics.median(t for _, t in g)
        for o, t in g:
            devs[o].append(t - med)
    out = {}
    for o, d in devs.items():
        if len(d) >= min_n:
            m = statistics.median(d)
            if abs(m) <= max_abs:
                out[o] = m
    return out


def receive_time(receptions: list[tuple[str, float, int]], offsets: dict[str, float]) -> float:
    """Best estimate of when an advert went on air: receptions with the fewest hops,
    observer clocks corrected, median."""
    fewest = min(h for _, _, h in receptions)
    return statistics.median(t - offsets.get(o, 0.0) for o, t, h in receptions if h == fewest)


def _regimes(offsets: list[float]) -> list[tuple[int, int]]:
    """Split the series at every jump larger than JUMP_S; [start, end) index pairs."""
    cuts = [0] + [i for i in range(1, len(offsets)) if abs(offsets[i] - offsets[i - 1]) > JUMP_S] + [len(offsets)]
    return [(a, b) for a, b in zip(cuts, cuts[1:]) if b > a]


def _slope_per_day(pts: list[tuple[float, float]]) -> float | None:
    if len(pts) < 3 or pts[-1][0] - pts[0][0] < 12 * 3600:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx * 86400.0


def categorize(offset: float) -> str:
    if abs(offset) <= OK_S:
        return "ok"
    if abs(offset) <= DRIFT_S:
        return "drift"
    if offset < -UNSET_S:
        return "unset"
    return "wrong"


def assess(samples: list[tuple[float, float]], now: float) -> dict | None:
    """``samples``: (received, claimed) epoch seconds per advert. ``offset`` = claimed − received,
    positive when the node's clock is ahead. Returns None without samples."""
    if not samples:
        return None
    samples = sorted(samples)
    offs = [c - s for s, c in samples]
    regimes = _regimes(offs)
    a, b = regimes[-1]
    cur = offs[a:b][-RECENT_N:]
    offset = statistics.median(cur)
    cat = categorize(offset)

    # reboots: the clock fell back to a firmware epoch (> 1 day behind), or an advert signed
    # within minutes of the volatile epoch (sent right at boot) opens a new regime; several boot
    # adverts of the same boot share one regime (their uptime keeps counting) and count once
    reboots = []
    for i, (seen, claimed) in enumerate(samples):
        new_regime = i == 0 or abs(offs[i] - offs[i - 1]) > JUMP_S
        fell_back = i > 0 and offs[i] < -UNSET_S and offs[i - 1] - offs[i] > JUMP_S
        at_boot = 0 <= claimed - VOLATILE_EPOCH < BOOT_UPTIME_S
        if fell_back or (at_boot and new_regime):
            reboots.append(seen)

    last_good = None
    if cat == "unset":
        # the clock was right in an earlier regime and has not been set again since a reboot
        for ra, rb in reversed(regimes[:-1]):
            m = statistics.median(offs[ra:rb][-RECENT_N:])
            if abs(m) <= DRIFT_S:
                last_good = {"offset_s": m, "seen": samples[rb - 1][0]}
                break
        if last_good is not None:
            cat = "reset"

    last_claimed = samples[-1][1]
    uptime = None
    if cat in ("unset", "reset") and 0 <= last_claimed - VOLATILE_EPOCH < MAX_UPTIME_S:
        uptime = last_claimed - VOLATILE_EPOCH          # seconds since boot when the last advert left
    drift = _slope_per_day([(samples[i][0], offs[i]) for i in range(a, b)]) if cat in ("ok", "drift", "wrong") else None
    return {
        "category": cat,
        "offset_s": offset,
        "last_offset_s": offs[-1],
        "last_seen": samples[-1][0],
        "regime_since": samples[a][0],
        "drift_s_per_day": drift,
        "n": len(samples),
        "reboots": len(reboots),
        "reboot_times": reboots,
        "last_reboot": reboots[-1] if reboots else None,
        "last_good": last_good,
        "uptime_s": uptime,
    }


def fmt_offset(s: float) -> str:
    """'28 h ahead', '2.6 y behind', '40 s ahead'."""
    a = abs(s)
    side = "ahead" if s > 0 else "behind"
    if a >= 365 * 86400:
        return f"{a / 86400 / 365:.1f} y {side}"
    if a >= 2 * 86400:
        return f"{a / 86400:.0f} d {side}"
    if a >= 3600:
        return f"{a / 3600:.0f} h {side}"
    if a >= 60:
        return f"{a / 60:.0f} min {side}"
    return f"{a:.0f} s {side}"
