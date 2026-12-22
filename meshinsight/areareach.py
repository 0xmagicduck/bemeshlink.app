"""From which province to which does a flood get heard: report.area_reach.

For every flood of the window that starts in a known province (the signed sender's, else that of the
relays that repeated it first, each identified with SOURCE_MIN_P and all in the same one), and every observer on the air that hour:
did it hear the flood? A pair of provinces counts a flood as heard when at least one of the usable
observers of the second heard it. An observer is usable when it hears MIN_HEARD floods in the window
and some from its own province: the others are deaf, and a province with none is "not measured", never
zero. "Heard by an observer in X" is all this says: people in X may have heard it, or not.

An observer counts for the floods with a scope, or without, only if it hears some: the one of Flemish
Brabant sits behind a repeater that drops every unscoped flood (0 of 1,815, 907 of the scoped), which
says nothing of the province.

Texts (private and channel messages) come apart from the rest, and floods with a region scope apart
from those without: a scope may stop a flood on purpose, and the community asks repeaters to drop the
unscoped ones after four relays.

The trend compares the last day with the days before, observer by observer, on those that listened in
both: a province must not seem cut off because one observer was switched off.
"""
from __future__ import annotations

from collections import Counter, defaultdict

from .assurance import wilson
from .belgium import province

MIN_FLOODS = 20          # under this a share says nothing
MIN_HEARD = 100          # floods an observer hears in a window when it works
SCOPES = ("unscoped", "scoped")
SOURCE_MIN_P = 0.8
TEXT = (2, 5)            # TXT_MSG, GRP_TXT
STATE = "area_reach_days"
STATE_DAYS = 14
TREND_DAYS = 7
SETTLE_S = 1800.0        # receptions keep arriving: an hour is counted once it is this old


def enrich(an, report: dict) -> None:
    where = {}

    def area(pk):
        if pk not in where:
            loc = an.model_loc_of(pk)
            where[pk] = province(*loc) if loc else None
        return where[pk]

    sites = {o: a for o in an.obs_clock if (a := area(o))}
    online = {o: {int(ts // 3600) for ts in an.obs_clock[o]} for o in sites}
    floods = []
    for p in an.packets.values():
        if p["route"] not in (0, 1) or "res_tree" not in p:
            continue
        origin = an._origin(p)
        source = area(origin) if origin else None
        if source is None:
            first = {area(r[0]) if r[0] and r[1] >= SOURCE_MIN_P else None for path, r in p["res_tree"].items() if len(path) == 1}
            source = first.pop() if len(first) == 1 else None
        if source:
            floods.append((min(o[1] for o in p["obs"]), source, {o[0] for o in p["obs"]}, bool(p["transport"]), p["type"] in TEXT))
    heard, own, kinds = Counter(), Counter(), Counter()
    for _t, source, obs, scoped, _text in floods:
        for o in obs:
            heard[o] += 1
            kinds[o, SCOPES[scoped]] += 1
            own[o] += sites.get(o) == source
    used = {o for o in sites if heard[o] >= MIN_HEARD and own[o]}
    scopes = {o: [k for k in SCOPES if kinds[o, k] >= MIN_FLOODS] for o in used}
    at = {k: defaultdict(list) for k in SCOPES}
    for o in sorted(used):
        for k in scopes[o]:
            at[k][sites[o]].append(o)
    listening = Counter(sites[o] for o in used)

    sent, got = Counter(), Counter()
    for t, source, obs, scoped, text in floods:
        h = int(t // 3600)
        for a, listeners in at[SCOPES[scoped]].items():
            on = [o for o in listeners if h in online[o]]
            if not on:
                continue
            ok = any(o in obs for o in on)
            for kind in ("all", "text") if text else ("all",):
                key = source, a, kind, SCOPES[scoped]
                sent[key] += 1
                got[key] += ok
    trend = _trend(an, floods, {o: sites[o] for o in sorted(used) if "unscoped" in scopes[o]}, online, report["meta"]["generated"])

    def cell(key):
        n, k = sent[key], got[key]
        enough = n >= MIN_FLOODS
        return {"sent": n, "heard": k, "share": round(k / n, 3) if enough else None,
                "ci95": [round(v, 3) for v in wilson(k, n)] if enough else None}
    pairs = []
    for source, a in sorted({key[:2] for key in sent}):
        row = {"from": source, "to": a}
        for kind in ("text", "all"):
            row[kind] = {scope: cell((source, a, kind, scope)) for scope in SCOPES if sent[source, a, kind, scope]}
        pairs.append({**row, "trend": trend.get((source, a))})
    # every province of the site, those nobody listens in included
    known = sorted(a for a in {n["area"] for n in report["nodes"] if n["region"] and n["area"]} | set(sites.values()))
    report["area_reach"] = {
        "source": "measured", "window_h": an.W, "min_floods": MIN_FLOODS, "floods": len(floods),
        "areas": {a: {"observers": listening[a], "measured": a in listening, "scopes": [k for k in SCOPES if a in at[k]],
                      "reason": None if a in listening else "deaf" if a in sites.values() else "no_observer",
                      "sent": sum(f[1] == a for f in floods)} for a in known},
        "pairs": pairs,
        "observers": [{"id": o, "area": sites[o], "heard": heard[o], "heard_own_area": own[o], "used": o in used, "scopes": scopes.get(o, [])}
                      for o in sorted(sites, key=lambda o: (-heard[o], o))]}


def _trend(an, floods, used, online, now) -> dict[tuple, dict]:
    """{(from, to): {"now", "before", "observers", "days"}} of the unscoped floods, and the day counts
    each run adds its new hours to (persist): {UTC day: {observer: {from: [sent, heard]}}}."""
    state = (an.store.get_state(STATE) if an.store is not None else None) or {}
    days, done = state.get("days", {}), state.get("cursor", 0)
    upto = int((now - SETTLE_S) // 3600)
    today = Counter()
    for t, source, obs, scoped, _text in floods:
        h = int(t // 3600)
        if scoped:
            continue
        for o in used:
            if h not in online[o]:
                continue
            ok = o in obs
            today[o, source, 0] += 1
            today[o, source, 1] += ok
            if done < h < upto and t >= an.t0:
                row = days.setdefault(str(h // 24), {}).setdefault(o, {}).setdefault(source, [0, 0])
                row[0] += 1
                row[1] += ok
    last = int(now // 86400)
    days = {d: v for d, v in days.items() if last - STATE_DAYS < int(d) <= last}
    an.persist_out[STATE] = {"cursor": max(done, upto - 1), "days": days}
    # the days before the window, which may overlap its first hours by less than one
    start = int((now - an.W * 3600) // 86400)
    past = {d: v for d, v in days.items() if start - TREND_DAYS <= int(d) < start}
    before, since = Counter(), defaultdict(set)
    for d, rows in past.items():
        for o, row in rows.items():
            for source, (n, k) in row.items():
                before[o, source, 0] += n
                before[o, source, 1] += k
                since[source, used.get(o)].add(d)
    out = {}
    for source, a in {(s, used[o]) for o, s, k in today if not k}:
        both = [o for o in used if used[o] == a and today[o, source, 0] and before[o, source, 0]]
        # the same weights on both sides: an observer's own floods today
        n, m = (sum(c[o, source, 0] for o in both) for c in (today, before))
        if n < MIN_FLOODS or m < MIN_FLOODS:
            continue
        w = {o: today[o, source, 0] / n for o in both}
        rate = lambda c: sum(w[o] * c[o, source, 1] / c[o, source, 0] for o in both)
        out[source, a] = {"now": round(rate(today), 3), "before": round(rate(before), 3), "observers": len(both),
                          "days": len(since[source, a])}
    return out
