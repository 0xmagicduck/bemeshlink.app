"""Per-repeater availability history, from the status every analysis run stores.

Each run (every 15 minutes in production) writes every regional repeater's status to
node_history. A status holds from its run until the next one, for at most MAX_GAP_S: a longer
silence of the collector is a hole in the record, not an outage, and counts neither way.

    available    up, uncertain (alive, maybe quieter than usual)
    unavailable  likely-down, down
    unknown      idle (advert only: relaying is not measured), retired (gone, not failing), no row,
                 collector holes

Availability over a period = available / (available + unavailable) time, once at least
MIN_KNOWN_S is known. An incident is a stretch of unavailable runs (unknown runs in between do
not break it, an available run does), of at least MIN_RUNS runs and MIN_INCIDENT_S; incidents
less than MERGE_S apart are merged, so a repeater flapping around the threshold makes one
incident, not ten. An incident still open at the last run has end = None.

A status is a probability: it can come back above the threshold with nothing heard. An outage
therefore ends only on evidence, an hour of the stored history (hourly 'events') in which the
repeater was heard; an available run without any counts as unknown.

An incident has two times: ``start``, when it was declared, and ``last``, the last sign of life
before that. Availability counts from the last sign of life, at most the repeater's own detection
delay (``detect``, analysis.liveness) before the declaration. A repeater so rarely heard that an
outage takes more than MEASURABLE_H to show keeps its own figures, but stays out of the network's:
its gaps are missed observations, not measured outages.

Days and the weekday x hour heatmap use local time (Europe/Brussels by default), so a solar
repeater that drops every night shows up as a band, whatever the season's UTC offset.
"""
from __future__ import annotations

import datetime as dt
import json
from bisect import bisect_right
from collections import defaultdict

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

AVAILABLE = {"up", "uncertain"}
UNAVAILABLE = {"likely-down", "down"}
CODES = {"up": "U", "uncertain": "Q", "likely-down": "L", "down": "D", "idle": "I", "retired": "R"}
RULES = 4      # version of the rules that set a status, stored with each run: bump it when they change
# Runs stored before the version was: rule 2 (the whole stored history judges a silence, instead of
# "retired" after one empty window) went live in production between two runs, on 18 December 2026.
RULE_2_SINCE = 1_797_631_200.0
MEASURABLE_H = 24.0
EVIDENCE = 0.6       # expected packets that make an hour a sign of life (analysis.CONF_CERTAIN)
EVIDENCE_DAYS = 30   # how far before the period an outage's last sign of life is looked for
MAX_GAP_S = 3600.0
MIN_KNOWN_S = 3600.0
MIN_RUNS = 2
MIN_INCIDENT_S = 1800.0
MERGE_S = 1800.0
DAYS = 30
HOURS = 168
MAX_INCIDENTS = 20
WEEK_KNOWN_S = 48 * 3600.0   # known time a repeater needs in each week to be compared
WEEK_COVERED = 0.8           # share of each week the collector must have covered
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
    """(run times, {pk: [status per run]}, [rule version per run]) from the store since ``since``.
    ``current`` adds the run being analysed ({pk: status} at ``now``), which the store only gets
    after the report."""
    runs = conn.execute("SELECT id, ts, summary_json FROM runs WHERE ts >= ? ORDER BY ts, id", (since,)).fetchall()
    index, times, rules = {}, [], []
    for rid, ts, summary in runs:
        rule = json.loads(summary or "{}").get("liveness") or (2 if ts >= RULE_2_SINCE else 1)
        if times and ts <= times[-1]:                 # same timestamp: the later run wins
            index[rid] = len(times) - 1
            rules[-1] = rule
            continue
        index[rid] = len(times)
        times.append(float(ts))
        rules.append(rule)
    status = defaultdict(lambda: [None] * len(times))
    if runs:
        rows = conn.execute("SELECT h.run_id, h.pubkey, h.status FROM node_history h JOIN runs r ON r.id = h.run_id "
                            "WHERE r.ts >= ?", (since,))
        for rid, pk, s in rows:
            status[pk][index[rid]] = s
    status = dict(status)
    if current is not None and now is not None and (not times or now > times[-1]):
        times.append(float(now))
        rules.append(RULES)
        for pk in status:
            status[pk].append(None)
        for pk, s in current.items():
            if pk not in status:
                status[pk] = [None] * len(times)
            status[pk][-1] = s
    return times, status, rules


def evidence_hours(conn, since: float, sure=()) -> dict[str, set[int]]:
    """{pk: hours in which it was heard} from the stored hourly history since ``since``: for the
    repeaters in ``sure`` (analysis.identified), only under a prefix no other relay has."""
    out = defaultdict(set)
    rows = conn.execute("SELECT scope, hour, metric, value FROM hourly WHERE metric IN ('events', 'sure') AND hour >= ?",
                        (int(since // 3600),)).fetchall()
    # hours older than the first count of sure relays only have 'events'
    counted = {(pk, hour) for pk, hour, metric, _v in rows if metric == "sure" and pk in sure}
    for pk, hour, metric, value in rows:
        if value >= EVIDENCE and (metric == "sure") == ((pk, hour) in counted):
            out[pk].add(hour)
    return dict(out)


def confirm(times, statuses, hours: list[int] | None, last: float | None = None):
    """``statuses`` with the available runs of an outage that nothing backs made unknown: ``hours``
    (sorted) are those in which the repeater was heard, ``last`` its last sign of life when known.
    Unchanged without any hour stored."""
    if not hours:
        return statuses
    out, down = list(statuses), None
    for i, t in enumerate(times):
        k = state(statuses[i])
        if k == "down" and down is None:
            down = t
        elif k == "up" and down is not None:
            j = bisect_right(hours, int(t // 3600)) - 1
            # ``last`` may be an advert, or a relay the stored hours hold with less certainty
            if last is not None and (last < down or last <= t):
                backed = last >= down
            else:
                backed = j >= 0 and hours[j] >= int(down // 3600)
            if backed:
                down = None
            else:
                out[i] = None
    return out


def last_sign(start: float, hours: list[int] | None, last: float | None = None) -> float | None:
    """The last sign of life before an outage declared at ``start``, to the hour, or the exact
    ``last`` one when it is that recent; None when the store knows of none."""
    if last is not None and last <= start:
        return last
    j = bisect_right(hours or (), int(start // 3600)) - 1
    return None if j < 0 else min(start, (hours[j] + 1) * 3600.0)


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
            if s == "down":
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


def median_repair(outages: list[tuple[float, bool]]) -> float | None:
    """Kaplan-Meier median of [(duration, ended)]: the time by which half of the outages are over, those
    not over yet counting for as long as they have lasted. None when fewer than half are over."""
    left, still = len(outages), 1.0
    for duration, ended in sorted(outages, key=lambda x: (x[0], not x[1])):
        if ended:
            still *= 1 - 1 / left
            if still <= 0.5 + 1e-9:
                return duration
        left -= 1
    return None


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


def compare_weeks(weeks: dict, areas: dict, now: float, breaks: list, first: float, covered: float) -> dict:
    """The last 7 days against the 7 before, on the repeaters measured in both: {"reason", "from",
    "repeaters", "up": [now, before], "outages": [now, before], "areas": {code: the same three}}.
    ``reason`` says why there is no comparison: the rules changed in between ("rules"), the record is
    too young ("history") or has holes ("collection"); ``from`` when the first two are over."""
    ready = max([first, *breaks]) + 14 * 86400
    reason = None if ready <= now else "rules" if breaks and breaks[-1] > now - 14 * 86400 else "history"
    if reason is None and covered < WEEK_COVERED * 7 * 86400:
        reason = "collection"

    def figures(pks):
        rows = [weeks[pk] for pk in pks]
        mean = lambda k: round(sum(r[k] for r in rows) / len(rows), 4)
        return {"repeaters": len(rows), "up": [mean(0), mean(1)], "outages": [sum(r[2] for r in rows), sum(r[3] for r in rows)]}
    out = {"reason": reason, "from": round(ready) if reason in ("rules", "history") else None, "areas": {}}
    if reason is None and weeks:
        panel = defaultdict(list)
        for pk in weeks:
            panel[areas.get(pk) or ""].append(pk)
        # "panel" is for incidents.week_relays, which takes it out
        out.update(figures(weeks), areas={a: figures(v) for a, v in sorted(panel.items()) if a}, panel=dict(panel))
    return out


def build_apart(schema: str, *args, **kwargs) -> dict:
    """build() in a process of its own, on its own connection to the PostgreSQL ``schema``."""
    import signal
    from . import database
    signal.alarm(300)       # a connection that went silent would hold the analysis: it then builds this itself
    conn = database.Postgres(schema, readonly=True)
    try:
        return build(conn, *args, **kwargs)
    finally:
        conn.close()


def build(conn, nodes: dict, now: float, *, current: dict | None = None, tz_name: str = TZ, days: int = DAYS,
          hours: dict | None = None, last: dict | None = None, detect: dict | None = None,
          areas: dict | None = None, sure=()) -> dict:
    """``nodes``: {pk: name} of the regional repeaters to report. ``hours``: {pk: hours in which it
    was heard} of the window being analysed, added to the stored ones; ``last``: {pk: last sign of
    life}; ``sure``: see evidence_hours; ``detect``: {pk: hours of silence before an outage shows, or None}, without which every
    repeater counts as measurable; ``areas``: {pk: area}, for the comparison of two weeks. Returns {"report": per-node summary fields, "uptime": network
    figures, "file": the history.json payload}."""
    tz = zone(tz_name)
    since = day_starts(now, days, tz)[0]
    times, status, rules = load(conn, since - MAX_GAP_S, current, now)
    breaks = [t for t, a, b in zip(times[1:], rules, rules[1:]) if a != b]
    heard = evidence_hours(conn, since - EVIDENCE_DAYS * 86400, sure)
    for pk, more in (hours or {}).items():
        heard[pk] = heard.get(pk, set()) | more
    collected = {h for h, in conn.execute("SELECT hour FROM hourly WHERE scope='network' AND metric='packets' AND hour >= ?",
                                          (int((since - 86400) // 3600),))}
    stored_to = max(collected, default=0)     # this run's own hours are only stored after the report
    t7, t30 = now - 7 * 86400, now - 30 * 86400
    per_node, files = {}, {}
    up_s = 0.0
    outages7, open7, too_rare = [], 0, 0      # outages7: (duration, whether it was repaired)
    weeks = {}
    for pk in nodes:
        delay = MEASURABLE_H if detect is None else detect.get(pk)
        measurable = delay is not None and delay <= MEASURABLE_H
        gone = (current or {}).get(pk) == "retired"
        too_rare += not measurable and not gone
        active = sorted(heard.get(pk, ()))
        seen = confirm(times, status.get(pk) or [None] * len(times), active, (last or {}).get(pk))
        inc = incidents(segments(times, seen), now=now)
        for i in inc:
            i["last"] = last_sign(i["start"], active, (last or {}).get(pk))
            i["from"] = i["start"]
            if not measurable or i["last"] is None:
                continue
            begin = max(i["last"], i["start"] - delay * 3600)
            # a silence the collector did not witness from end to end proves nothing
            if all(h in collected or h > stored_to for h in range(int(begin // 3600), int(i["start"] // 3600))) and collected:
                i["from"] = begin
                seen = ["likely-down" if begin <= t < i["start"] and state(s) == "up" else s for t, s in zip(times, seen)]
        segs = segments(times, seen)
        up7, known7 = availability(segs, t7, now)
        up30, _ = availability(segs, t30, now)
        prev7, known_prev = availability(segs, now - 14 * 86400, t7)
        if measurable and not gone and min(known7, known_prev) >= WEEK_KNOWN_S:
            weeks[pk] = (up7, prev7, sum(i["start"] >= t7 for i in inc), sum(now - 14 * 86400 <= i["start"] < t7 for i in inc))
        inc30 = [i for i in inc if (i["end"] is None or i["end"] > t30)]
        if measurable:
            for a, b, s in segs:
                if state(s) == "up":
                    up_s += max(0.0, min(b, now) - max(a, t7))
            for i in inc:
                if i["start"] >= t7:
                    # an outage closed by a change of rule was not repaired
                    outages7.append(((now if i["end"] is None else i["end"]) - i["from"], i["end"] is not None and i["end"] not in breaks))
                    open7 += i["end"] is None and not gone
        days_ = daily(segs, now, days, tz)
        open_ = inc[-1] if inc and inc[-1]["end"] is None and not gone else None
        per_node[pk] = {"up7": None if up7 is None else round(up7, 4), "up30": None if up30 is None else round(up30, 4),
                        "known7_h": round(known7 / 3600, 1), "measurable": measurable,
                        "incidents30": len(inc30), "days7": days_[-7:],
                        "outage_start": None if open_ is None else round(open_["start"])}
        files[pk] = {
            "days": days_, "hours": hourly(segs, now), "heatmap": heatmap(segs, now, 28, tz),
            "incidents": [{"start": round(i["start"]), "last": None if i["last"] is None else round(i["last"]),
                           "end": None if i["end"] is None else round(i["end"]),
                           "runs": i["runs"], "worst": i["worst"]} for i in inc30[-MAX_INCIDENTS:]],
            "up7": per_node[pk]["up7"], "up30": per_node[pk]["up30"], "known7_h": per_node[pk]["known7_h"],
            "measurable": measurable,
        }
    covered = covered_prev = 0.0
    for a, b, _ in segments(times, [None] * len(times)):
        covered += max(0.0, min(b, now) - max(a, t7))
        covered_prev += max(0.0, min(b, t7) - max(a, t7 - 7 * 86400))
    first = times[0] if times else now
    # the mean leaves out repeaters retired now (out of service, not unreliable) and those heard too
    # rarely to measure
    measured = [v["up7"] for pk, v in per_node.items()
                if v["up7"] is not None and v["measurable"] and (current or {}).get(pk) != "retired"]
    repairs7 = [d for d, ended in outages7 if ended]
    median = median_repair(outages7)
    uptime = {
        "since": round(first), "history_h": round((now - first) / 3600, 1), "coverage_7d": round(covered / (7 * 86400), 3),
        "mean_up7": round(sum(measured) / len(measured), 4) if measured else None, "measured": len(measured),
        "too_rare": too_rare,
        "incidents_7d": len(outages7),
        "mtbf_h": round(up_s / len(outages7) / 3600, 1) if outages7 else None,
        "mttr_h": round(sum(repairs7) / len(repairs7) / 3600, 2) if repairs7 else None,
        # the mean only knows the outages that ended; the median and "open" also tell of the others
        "mttr_median_h": None if median is None else round(median / 3600, 1), "open": open7,
        "week": compare_weeks(weeks, areas or {}, now, breaks, first, min(covered, covered_prev)),
        "tz": tz_name if not isinstance(tz, dt.timezone) else "UTC",
        # when the rules behind a status changed: figures before and after do not compare
        "breaks": [round(t) for t in breaks],
        "rules": {"version": RULES, "max_gap_s": MAX_GAP_S, "min_runs": MIN_RUNS, "min_incident_s": MIN_INCIDENT_S,
                  "merge_s": MERGE_S, "measurable_h": MEASURABLE_H},
    }
    day0 = dt.datetime.fromtimestamp(since, tz).date().isoformat()
    return {"report": per_node, "uptime": uptime,
            "file": {"generated": round(now), "since": round(first), "day0": day0, "tz": uptime["tz"],
                     "breaks": uptime["breaks"], "nodes": files}}
