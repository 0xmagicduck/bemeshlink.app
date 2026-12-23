"""Chance that each repeater is heard again within a day.

``p_alive`` answers "is it still in service?", which nobody can check. This module answers a
question that the next day settles: will a relay or a transmission of this repeater be seen in the
24 hours after the current one? The two differ for a healthy repeater that is seldom heard, so the
forecast words and orders problems; it decides no status and enters no score.

A logistic model on eight inputs known at the time of the run (``features``), fitted once a day on
the last weeks of stored runs (``node_history``) and hours (``hourly`` 'events'). Only runs made
with the current liveness rules train it, so it stays silent for a few days after they change. One
forecast a day is frozen and scored a day later: ``validation`` publishes how it did, next to
``p_alive`` read as the same forecast.
"""
from __future__ import annotations

import json
import math
from bisect import bisect_left
from collections import defaultdict

from . import history as HI
from .assurance import metrics

LOOKBACK_H = 336        # hours of history behind the inputs
RECENT_H = 23           # complete hours always inside the analysis window
HORIZON_H = 24
TRAIN_DAYS = 14
TRAIN_STEP_H = 12       # one stored run in twelve hours: closer ones repeat the same silences
MIN_ROWS = 2000
SCORED_DAYS = 14
RIDGE = 1.0
MIN_HOURS = 18          # of 24 hours that must have a reception for that day to count
N_INPUTS = 8


def features(p_alive, silence_h, active, tracked, events, blocks):
    """``active`` of the ``tracked`` hours of the lookback had an event; ``events``: over RECENT_H;
    ``blocks``: (tracked, active) hours of each 24 h before the run. The share of those days with an
    event is the outcome's own past: ten active hours in one day or over ten days differ."""
    p = min(max(p_alive, 1e-4), 1 - 1e-4)
    gap = tracked / max(active, 1)
    days = [a > 0 for t, a in blocks if t >= MIN_HOURS]
    return (1.0, math.log(p / (1 - p)), math.log(silence_h + 0.1), math.log((active + 0.5) / (tracked + 12)),
            math.log(events + 1), max(0.0, math.log((silence_h + 0.1) / (gap + 0.1))), math.log(1 + silence_h / 24),
            math.log((sum(days) + 0.5) / (len(days) - sum(days) + 0.5)))


def predict(w, x) -> float:
    z = sum(a * b for a, b in zip(w, x))
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))


def fit(rows) -> list[float]:
    """Logistic weights of [(x, y)] by Newton steps with a small ridge (the constant excepted)."""
    k = len(rows[0][0])
    w = [0.0] * k
    for _ in range(12):
        g = [-RIDGE * w[i] * (i > 0) for i in range(k)]
        h = [[RIDGE * (i == j) * (i > 0) for j in range(k)] for i in range(k)]
        for x, y in rows:
            p = predict(w, x)
            v = p * (1 - p)
            for i in range(k):
                g[i] += (y - p) * x[i]
                row, vx = h[i], v * x[i]
                for j in range(i + 1):
                    row[j] += vx * x[j]
        for i in range(k):
            h[i][i] += 1e-9
            for j in range(i):
                h[j][i] = h[i][j]
        step = _solve(h, g)
        w = [a + b for a, b in zip(w, step)]
        if max(map(abs, step)) < 1e-6:
            break
    return w


def _solve(a, b):
    n = len(b)
    m = [row[:] + [v] for row, v in zip(a, b)]
    for i in range(n):
        p = max(range(i, n), key=lambda r: abs(m[r][i]))
        m[i], m[p] = m[p], m[i]
        for r in range(i + 1, n):
            f = m[r][i] / m[i][i]
            for c in range(i, n + 1):
                m[r][c] -= f * m[i][c]
    x = [0.0] * n
    for i in reversed(range(n)):
        x[i] = (m[i][n] - sum(m[i][c] * x[c] for c in range(i + 1, n))) / m[i][i]
    return x


class _Hours:
    """The stored hours of each repeater since ``first``, for questions at any past hour."""

    def __init__(self, conn, first, sure=()):
        series = defaultdict(list)
        for pk, hour, v, metric in conn.execute("SELECT scope, hour, value, metric FROM hourly "
                                                "WHERE metric IN ('events', 'sure') AND hour >= ? ORDER BY hour", (first,)):
            if (metric == "sure") == (pk in sure):
                series[pk].append((hour, v))
        self.node = {}
        for pk, rows in series.items():
            total, sums = 0.0, [0.0]
            for _, v in rows:
                total += v
                sums.append(total)
            self.node[pk] = ([h for h, _ in rows], sums, [h for h, v in rows if v >= HI.EVIDENCE])

    def inputs(self, pk, p_alive, hour):
        """``features`` of a run made during ``hour``, from complete hours; None without any."""
        hours, sums, active = self.node.get(pk, ((), (0.0,), ()))
        end, begin = bisect_left(hours, hour), bisect_left(hours, hour - LOOKBACK_H)
        if end <= begin:
            return None
        a, b = bisect_left(active, hour - LOOKBACK_H), bisect_left(active, hour)
        silence = hour - active[b - 1] if b > a else hour - hours[begin]
        days = range(hour - LOOKBACK_H, hour + 1, 24)
        count = lambda xs: [bisect_left(xs, t + 24) - bisect_left(xs, t) for t in days[:-1]]
        return features(p_alive, silence, b - a, end - begin, sums[end] - sums[bisect_left(hours, hour - RECENT_H)],
                        zip(count(hours), count(active)))

    def outcome(self, pk, hour):
        """1 if heard in the HORIZON_H hours after ``hour``, 0 if not, None if hardly anyone was."""
        hours, _, active = self.node.get(pk, ((), (0.0,), ()))
        if bisect_left(hours, hour + HORIZON_H + 1) - bisect_left(hours, hour + 1) < MIN_HOURS:
            return None
        return int(bisect_left(active, hour + HORIZON_H + 1) > bisect_left(active, hour + 1))


def training_rows(conn, hours, now_h):
    """[(x, y)] from the stored runs, one per TRAIN_STEP_H, whose next day is over."""
    first = now_h - TRAIN_DAYS * 24
    runs, slots = {}, set()
    for rid, ts, summary in conn.execute("SELECT id, ts, summary_json FROM runs WHERE ts >= ? AND ts < ? ORDER BY ts",
                                         (first * 3600, (now_h - HORIZON_H) * 3600)).fetchall():
        hour = int(ts // 3600)
        if hour // TRAIN_STEP_H not in slots and json.loads(summary or "{}").get("liveness") == HI.RULES:
            slots.add(hour // TRAIN_STEP_H)
            runs[rid] = hour
    out = []
    for rid, hour in runs.items():
        for pk, p in conn.execute("SELECT pubkey, p_alive FROM node_history WHERE run_id = ? AND p_alive IS NOT NULL",
                                  (rid,)).fetchall():
            x, y = hours.inputs(pk, p, hour), hours.outcome(pk, hour)
            if x is not None and y is not None:
                out.append((x, y))
    return out


def current_inputs(conn, p_alive, window, collected, hour, sure=()):
    """{pk: features} of this run. The store lacks the last hours until the run is saved, so they
    come from the ``window`` ({pk: {hour: events}}, over the ``collected`` hours)."""
    recent = sorted(h for h in collected if hour - RECENT_H <= h < hour)
    past = defaultdict(list)
    for pk, metric, *row in conn.execute(
            "SELECT scope, metric, (? - hour) / 24, COUNT(*), SUM(CASE WHEN value >= ? THEN 1 ELSE 0 END), MAX(CASE WHEN value >= ? THEN hour END), MIN(hour) "
            "FROM hourly WHERE metric IN ('events', 'sure') AND hour >= ? AND hour < ? GROUP BY 1, 2, 3",
            (hour - 1, HI.EVIDENCE, HI.EVIDENCE, hour - LOOKBACK_H, hour - RECENT_H)).fetchall():
        if (metric == "sure") == (pk in sure):
            past[pk].append(row)
    out = {}
    for pk, p in p_alive.items():
        blocks, rows = [[0, 0] for _ in range(LOOKBACK_H // 24)], past.get(pk, ())
        for day, n, active, _last, _first in rows:
            blocks[day] = [n, active]
        last, first = max((r[3] for r in rows if r[3] is not None), default=None), min((r[4] for r in rows), default=None)
        mine = window.get(pk, {})
        heard = [h for h in recent if mine.get(h, 0) >= HI.EVIDENCE]
        blocks[0][0] += len(recent)
        blocks[0][1] += len(heard)
        tracked, active = map(sum, zip(*blocks))
        if p is None or not tracked:
            continue
        since = heard[-1] if heard else last if last is not None else first if first is not None else recent[0]
        out[pk] = features(p, hour - since, active, tracked, sum(mine.get(h, 0) for h in recent), blocks)
    return out


def run(conn, state, p_alive, window, collected, now, sure=()):
    """({pk: chance or None}, validation, new state or None when nothing changed)."""
    state, hour = dict(state or {}), int(now // 3600)
    changed = False
    if state.get("rules") != HI.RULES:
        state = {"rules": HI.RULES, "fit_h": None, "w": None, "n": 0, "pending": [], "scored": []}
    if state["w"] and len(state["w"]) != N_INPUTS:      # fitted by an earlier version on other inputs
        state["fit_h"] = state["w"] = None
    if state["fit_h"] is None or hour >= state["fit_h"] + 24:
        hours = _Hours(conn, hour - (TRAIN_DAYS * 24 + LOOKBACK_H), sure)
        rows = training_rows(conn, hours, hour)
        # a day old at most before it is scored, whatever the pace of the runs
        waiting, scored = [], state["scored"]
        for day in state["pending"]:
            if day["hour"] + HORIZON_H >= hour:
                waiting.append(day)
                continue
            done = [[p, q, y] for pk, (p, q) in day["nodes"].items() if (y := hours.outcome(pk, day["hour"])) is not None]
            if done:
                scored = scored + [{"hour": day["hour"], "rows": done}]
        state.update(fit_h=hour, n=len(rows), pending=waiting,
                     scored=[d for d in scored if d["hour"] > hour - SCORED_DAYS * 24])
        if len(rows) >= MIN_ROWS and len({y for _, y in rows}) == 2:
            state["w"] = [round(v, 5) for v in fit(rows)]
        changed = True
    x = current_inputs(conn, p_alive, window, collected, hour, sure) if state["w"] else {}
    out = {pk: round(predict(state["w"], x[pk]), 3) if pk in x else None for pk in p_alive}
    if changed and x:
        state["pending"] = state["pending"] + [
            {"hour": hour, "nodes": {pk: [p, round(p_alive[pk], 3)] for pk, p in out.items() if p is not None}}]
    rows = [r for d in state["scored"] for r in d["rows"]]
    score = lambda i: metrics([{"p": r[i], "y": r[2], "w": 1.0} for r in rows])
    validation = {"source": "measured", "method": "frozen-daily-forecast", "ok": bool(rows),
                  "reason": None if rows else "awaiting-outcomes" if state["w"] else "too-few-runs",
                  "window_days": SCORED_DAYS, "horizon_h": HORIZON_H, "days": len(state["scored"]),
                  "trained_on": state["n"], "min_rows": MIN_ROWS,
                  "forecast": score(0), "p_alive": score(1)}
    return out, validation, state if changed else None
