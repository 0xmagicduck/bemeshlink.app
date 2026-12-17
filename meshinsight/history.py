"""Per-repeater availability history, from the status every analysis run stores.

Each run (every 15 minutes in production) writes every regional repeater's status to
node_history. A status holds from its run until the next one, for at most MAX_GAP_S: a longer
silence of the collector is a hole in the record, not an outage, and counts neither way.

    available    up, uncertain (alive, maybe quieter than usual)
    unavailable  likely-down, down, retired
    unknown      idle (advert only: relaying is not measured), no row, collector holes

Availability over a period = available / (available + unavailable) time, once at least
MIN_KNOWN_S is known. An incident is a stretch of unavailable runs (unknown runs in between do
not break it, an available run does), of at least MIN_RUNS runs and MIN_INCIDENT_S; incidents
less than MERGE_S apart are merged, so a repeater flapping around the threshold makes one
incident, not ten. An incident still open at the last run has end = None.

Days and the weekday x hour heatmap use local time (Europe/Brussels by default), so a solar
repeater that drops every night shows up as a band, whatever the season's UTC offset.
"""
from __future__ import annotations

import datetime as dt
from collections import defaultdict

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

AVAILABLE = {"up", "uncertain"}
UNAVAILABLE = {"likely-down", "down", "retired"}
CODES = {"up": "U", "uncertain": "Q", "likely-down": "L", "down": "D", "idle": "I", "retired": "R"}
MAX_GAP_S = 3600.0
MIN_KNOWN_S = 3600.0
MIN_RUNS = 2
MIN_INCIDENT_S = 1800.0
MERGE_S = 1800.0
DAYS = 30
HOURS = 168
MAX_INCIDENTS = 20
TZ = "Europe/Brussels"


def zone(name: str = TZ):
    """The local time zone, or UTC when the system has no zone database."""
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return dt.timezone.utc


def state(status):
    return "up" if status in AVAILABLE else "down" if status in UNAVAILABLE else None


def load(conn, since: float, current: dict | None = None, now: float | None = None):
    """(run times, {pk: [status per run]}) from the store since ``since``. ``current`` adds the
    run being analysed ({pk: status} at ``now``), which the store only gets after the report."""
    runs = conn.execute("SELECT id, ts FROM runs WHERE ts >= ? ORDER BY ts, id", (since,)).fetchall()
    index, times = {}, []
    for rid, ts in runs:
        if times and ts <= times[-1]:                 # same timestamp: the later run wins
            index[rid] = len(times) - 1
            continue
        index[rid] = len(times)
        times.append(float(ts))
    status = defaultdict(lambda: [None] * len(times))
    if runs:
        rows = conn.execute("SELECT h.run_id, h.pubkey, h.status FROM node_history h JOIN runs r ON r.id = h.run_id "
                            "WHERE r.ts >= ?", (since,))
        for rid, pk, s in rows:
            status[pk][index[rid]] = s
    status = dict(status)
    if current is not None and now is not None and (not times or now > times[-1]):
        times.append(float(now))
        for pk in status:
            status[pk].append(None)
        for pk, s in current.items():
            if pk not in status:
                status[pk] = [None] * len(times)
            status[pk][-1] = s
    return times, status


def segments(times, statuses, max_gap: float = MAX_GAP_S):
    """[(start, end, status)]: each run's status until the next run, at most max_gap long."""
    out = []
    for i, t in enumerate(times):
        end = times[i + 1] if i + 1 < len(times) else t
        out.append((t, min(end, t + max_gap), statuses[i]))
    return out


def availability(segs, t0: float, t1: float):
    """(share of known time available or None, known seconds) over [t0, t1)."""
    up = down = 0.0
    for a, b, s in segs:
        lo, hi = max(a, t0), min(b, t1)
        if hi <= lo:
            continue
        k = state(s)
        if k == "up":
            up += hi - lo
        elif k == "down":
            down += hi - lo
    known = up + down
    return (up / known if known >= MIN_KNOWN_S else None), known


def day_starts(now: float, days: int, tz) -> list[float]:
    """Local midnights of the last ``days`` days (oldest first) and the next midnight, as times."""
    today = dt.datetime.fromtimestamp(now, tz).date()
    first = today - dt.timedelta(days=days - 1)
    return [dt.datetime.combine(first + dt.timedelta(days=k), dt.time(), tz).timestamp() for k in range(days + 1)]


def daily(segs, now: float, days: int = DAYS, tz=None):
    """Availability per local day, oldest first (None: not enough known time that day)."""
    edges = day_starts(now, days, tz or zone())
    out = []
    for a, b in zip(edges, edges[1:]):
        share, _ = availability(segs, a, min(b, now))
        out.append(None if share is None else round(share, 3))
    return out


def hourly(segs, now: float, hours: int = HOURS) -> str:
    """One character per UTC hour (oldest first): the status held longest that hour, '.' if none."""
    last = int(now // 3600)
    first = last - hours + 1
    spent = [defaultdict(float) for _ in range(hours)]
    for a, b, s in segs:
        if s is None or b <= a:
            continue
        h = max(int(a // 3600), first)
        while h * 3600 < b and h <= last:
            lo, hi = max(a, h * 3600), min(b, (h + 1) * 3600)
            if hi > lo:
                spent[h - first][s] += hi - lo
            h += 1
    return "".join(CODES.get(max(t, key=t.get), ".") if t else "." for t in spent)


def incidents(segs, min_runs: int = MIN_RUNS, min_s: float = MIN_INCIDENT_S, merge_s: float = MERGE_S, now=None):
    """Unavailable stretches: [{start, end (None while open), runs, worst}], oldest first."""
    raw, cur = [], None
    for a, _b, s in segs:
        k = state(s)
        if k == "down":
            if cur is None:
                cur = {"start": a, "end": None, "runs": 0, "worst": "likely-down"}
            cur["runs"] += 1
            if s in ("down", "retired"):
                cur["worst"] = "down"
        elif k == "up" and cur is not None:
            cur["end"] = a                       # first time it was seen back
            raw.append(cur)
            cur = None
    if cur is not None:
        raw.append(cur)
    merged = []
    for inc in raw:
        prev = merged[-1] if merged else None
        if prev is not None and prev["end"] is not None and inc["start"] - prev["end"] < merge_s:
            prev.update(end=inc["end"], runs=prev["runs"] + inc["runs"],
                        worst="down" if "down" in (prev["worst"], inc["worst"]) else "likely-down")
        else:
            merged.append(dict(inc))
    end_of = now if now is not None else (segs[-1][1] if segs else 0.0)
    return [i for i in merged if i["runs"] >= min_runs and ((i["end"] if i["end"] is not None else end_of) - i["start"]) >= min_s]


def heatmap(segs, now: float, days: int = 28, tz=None) -> str:
    """168 characters, Monday 00h first: share of known time unavailable in that local weekday and
    hour over the last ``days`` days, in tenths (0-9), '.' when under 30 minutes are known."""
    tz = tz or zone()
    t0 = now - days * 86400
    up, down = [0.0] * 168, [0.0] * 168
    for a, b, s in segs:
        k = state(s)
        if k is None or b <= max(a, t0):
            continue
        a = max(a, t0)
        local = dt.datetime.fromtimestamp((a + b) / 2, tz)
        cell = local.weekday() * 24 + local.hour
        (up if k == "up" else down)[cell] += b - a
    return "".join("." if up[i] + down[i] < 1800 else str(min(9, int(10 * down[i] / (up[i] + down[i])))) for i in range(168))


def build(conn, nodes: dict, now: float, *, current: dict | None = None, tz_name: str = TZ, days: int = DAYS) -> dict:
    """``nodes``: {pk: name} of the regional repeaters to report. Returns {"report": per-node
    summary fields, "uptime": network figures, "file": the history.json payload}."""
    tz = zone(tz_name)
    since = day_starts(now, days, tz)[0]
    times, status = load(conn, since - MAX_GAP_S, current, now)
    t7, t30 = now - 7 * 86400, now - 30 * 86400
    per_node, files = {}, {}
    up_s = 0.0
    starts7, repairs7 = 0, []
    for pk in nodes:
        segs = segments(times, status.get(pk) or [None] * len(times))
        up7, known7 = availability(segs, t7, now)
        up30, _ = availability(segs, t30, now)
        inc = incidents(segs, now=now)
        inc30 = [i for i in inc if (i["end"] is None or i["end"] > t30)]
        for a, b, s in segs:
            if state(s) == "up":
                up_s += max(0.0, min(b, now) - max(a, t7))
        for i in inc:
            if i["start"] >= t7:
                starts7 += 1
                if i["end"] is not None:
                    repairs7.append(i["end"] - i["start"])
        days_ = daily(segs, now, days, tz)
        per_node[pk] = {"up7": None if up7 is None else round(up7, 4), "up30": None if up30 is None else round(up30, 4),
                        "known7_h": round(known7 / 3600, 1),
                        "incidents30": len(inc30), "days7": days_[-7:]}
        files[pk] = {
            "days": days_, "hours": hourly(segs, now), "heatmap": heatmap(segs, now, 28, tz),
            "incidents": [{"start": round(i["start"]), "end": None if i["end"] is None else round(i["end"]),
                           "runs": i["runs"], "worst": i["worst"]} for i in inc30[-MAX_INCIDENTS:]],
            "up7": per_node[pk]["up7"], "up30": per_node[pk]["up30"], "known7_h": per_node[pk]["known7_h"],
        }
    covered = 0.0
    for a, b, _ in segments(times, [None] * len(times)):
        covered += max(0.0, min(b, now) - max(a, t7))
    first = times[0] if times else now
    # the mean leaves out repeaters retired now (gone for 72 h): out of service, not unreliable
    measured = [v["up7"] for pk, v in per_node.items() if v["up7"] is not None and (current or {}).get(pk) != "retired"]
    uptime = {
        "since": round(first), "history_h": round((now - first) / 3600, 1), "coverage_7d": round(covered / (7 * 86400), 3),
        "mean_up7": round(sum(measured) / len(measured), 4) if measured else None, "measured": len(measured),
        "incidents_7d": starts7,
        "mtbf_h": round(up_s / starts7 / 3600, 1) if starts7 else None,
        "mttr_h": round(sum(repairs7) / len(repairs7) / 3600, 2) if repairs7 else None,
        "tz": tz_name if not isinstance(tz, dt.timezone) else "UTC",
        "rules": {"max_gap_s": MAX_GAP_S, "min_runs": MIN_RUNS, "min_incident_s": MIN_INCIDENT_S, "merge_s": MERGE_S},
    }
    day0 = dt.datetime.fromtimestamp(since, tz).date().isoformat()
    return {"report": per_node, "uptime": uptime,
            "file": {"generated": round(now), "since": round(first), "day0": day0, "tz": uptime["tz"], "nodes": files}}
