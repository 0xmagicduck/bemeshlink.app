"""Bounded, ordered CPU work on spawn processes; no inherited SQLite or CUDA state.

Workers receive a read-only model once, then batches of independent inputs. Small jobs and
workers=1 stay in-process. Automatic sizing honours affinity and Linux container CPU quotas
and caps at four processes to bound model/terrain copies in memory.
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from itertools import chain, islice
import math
import multiprocessing
import os
from pathlib import Path


def worker_count(value: int | None = None) -> int:
    """0/None means auto (environment override); 1 disables multiprocessing."""
    if value is None:
        value = int(os.environ.get("MESHINSIGHT_WORKERS", "0"))
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("workers must be a nonnegative integer (0=auto, 1=serial)")
    return value or min(4, cores())


def cores() -> int:
    """The processors this process may use: its affinity, within the container's quota."""
    try:
        count = len(os.sched_getaffinity(0))
    except AttributeError:
        count = os.cpu_count() or 1
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            count = min(count, max(1, math.ceil(int(quota) / int(period))))
    except (OSError, ValueError):
        try:
            root = Path("/sys/fs/cgroup/cpu")
            quota = int((root / "cpu.cfs_quota_us").read_text())
            period = int((root / "cpu.cfs_period_us").read_text())
            if quota > 0:
                count = min(count, max(1, math.ceil(quota / period)))
        except (OSError, ValueError):
            pass
    return max(1, count)


_FUNCTION = _STATE = None


def _init(function, state):
    global _FUNCTION, _STATE
    _FUNCTION, _STATE = function, state


def _batch(items):
    return [_FUNCTION(_STATE, item) for item in items]


def ordered_map(function, state, items, *, workers=None, chunksize=32, minimum=128):
    """Yield results in input order with at most 4 batches per worker in flight.

    ``function(state, item)`` must be importable at module scope and state picklable.
    Exceptions propagate to the caller; a failed stage must not publish a partial report.
    """
    count = worker_count(workers)
    iterator = iter(items)
    first = list(islice(iterator, minimum))
    if count == 1 or len(first) < minimum:
        for item in first:
            yield function(state, item)
        for item in iterator:
            yield function(state, item)
        return
    iterator = chain(first, iterator)
    count = min(count, len(first))
    with ProcessPoolExecutor(max_workers=count, mp_context=multiprocessing.get_context("spawn"),
                             initializer=_init, initargs=(function, state)) as pool:
        while True:
            batches = []
            for _ in range(count * 4):
                batch = list(islice(iterator, chunksize))
                if not batch:
                    break
                batches.append(batch)
            if not batches:
                break
            for results in pool.map(_batch, batches):
                yield from results
