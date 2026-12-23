"""What is broken, since when, where, and where the network gets stuck.

Runs at the end of an analysis, on what the others left: the outages of history.py, the topology of the
past week (``Analyzer._topo``), the link memory, the clocks and the stored hours. Adds to the report:

* ``incidents``: every open outage, then the most important closed ones of the last 7 days;
* ``bottlenecks``: repeaters close to the legal airtime, single points of failure, channel load;
* ``hours``: 168 hours of national traffic and outages, aligned with the ``hours`` strings of history.json;
* ``traffic.heat``: relays of each province hour by hour against its usual level at that hour.

A cause is named only when a rule below matches, always with what it rests on; "unknown" is the usual
answer. None of them proves a cause: they say what else was seen at that moment.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import statistics
from bisect import bisect_left
from collections import Counter, defaultdict

from . import history as HI

DAYS = 7
MAX_ITEMS = 250
MAX_BYTES = 60_000       # of the published list, uncompressed
EVENT_DAYS = 14          # stored hours a province's usual hour is read from
USUAL_MIN_DAYS = 3
FEW_REPEATERS = 5        # a province with fewer: its hours are counts, not a level
TOGETHER_S = 3600.0      # two silences that began this close began together
GROUP_MIN = 3
GROUP_CHANCE = 0.05      # groups this big expected a week in the area by chance, above which none is told
FLAPPING = 4             # outages in 7 days
NIGHTS = 3
NIGHT_DETECT_H = 6.0     # a repeater whose silence takes longer to show looks quiet every night
BUSY_CAUSE = 0.08        # share of the last hour on air before it fell
BUSY = 0.03              # share of the window on air that makes a repeater worth a row
BUSY_HIGH = 0.08
LEGAL_DUTY = 0.10
MAX_BUSY = 20
OBSERVER_SHARE = 0.5     # of what was heard of a repeater, when the observer that heard it stopped with it

# cause -> what its owner should look at first
ACTIONS = {"observer": "check_observer", "radio_settings": "check_radio", "restart": "check_power", "reboots": "check_power",
           "neighbours": "check_neighbours", "night": "check_battery", "busy": "lower_traffic",
           "flapping": "check_power_antenna", "unknown": "check_power_antenna"}


def build(an, report: dict) -> None:
    now = report["meta"]["generated"]
    cur = int(now // 3600)
    nodes = {n["pk"]: n for n in report["nodes"] if n["region"]}
    kept = (an.history_file or {}).get("nodes", {})
    events = stored_events(an, cur - EVENT_DAYS * 24)
    collected = collected_hours(an, report, cur - EVENT_DAYS * 24)
    report["incidents"] = outages(an, report, nodes, kept, events, collected, now)
    report["hours"] = hours(an, report, nodes, kept, cur)
    report["traffic"]["heat"] = heat(an, report, nodes, events, collected)
    report["bottlenecks"] = bottlenecks(an, report, nodes)
    week_relays(report, events, collected, cur)


# --------------------------------------------------------------- stored hours
def stored_events(an, since: int) -> dict[str, dict[int, float]]:
    """{repeater: {hour: relays and own packets}} stored since hour ``since``, with those of this window."""
    out = defaultdict(dict)
    for pk, h, v in an.store.conn.execute(
            "SELECT scope, hour, value FROM hourly WHERE metric='events' AND value > 0 AND hour >= ?", (since,)):
        out[pk][h] = v
    first = math.ceil(an.t0 / 3600)      # the first hour of the window is cut: the stored one is whole
    for pk, hrs in an.window_hours().items():
        for h, v in hrs.items():
            if h >= first or h not in out[pk]:
                out[pk][h] = v
    return out


def collected_hours(an, report, since: int) -> set[int]:
    """Complete hours in which the collector received something."""
    cur = int(report["meta"]["generated"] // 3600)
    out = {h for h, in an.store.conn.execute(
        "SELECT hour FROM hourly WHERE scope='network' AND metric='packets' AND value > 0 AND hour >= ?", (since,))}
    t = report["traffic"]
    out |= {h // 3600 for h, v in zip(t["hours"], t["series"]["network_packets"]) if v and h >= an.t0}
    return {h for h in out if h < cur}


def hours(an, report, nodes, kept, cur) -> dict:
    """The last 168 hours, the current one last: null where nothing was collected or the hour is not over."""
    first = cur - HI.HOURS + 1
    out = {"t0": first * 3600, "packets": [None] * HI.HOURS, "relays": [None] * HI.HOURS, "airtime_s": [None] * HI.HOURS}
    names = {"packets": "packets", "region_relays_utc": "relays", "region_airtime_s": "airtime_s"}
    for h, metric, v in an.store.conn.execute(
            "SELECT hour, metric, value FROM hourly WHERE scope IN ('network', 'region') "
            "AND metric IN ('packets', 'region_relays_utc', 'region_airtime_s') AND hour >= ? AND hour < ?", (first, cur)):
        out[names[metric]][h - first] = round(v, 1)
    t = report["traffic"]
    s = t["series"]
    for i, ts in enumerate(t["hours"]):
        h = ts // 3600
        if first <= h < cur and ts >= an.t0 and s["network_packets"][i]:
            for key, name in (("packets", "network_packets"), ("relays", "region_relays"), ("airtime_s", "region_airtime_s")):
                out[key][h - first] = round(s[name][i], 1)
    # outages of the repeaters whose silence shows within a day
    down, known, started = [0] * HI.HOURS, [0] * HI.HOURS, [0] * HI.HOURS
    for pk, f in kept.items():
        if not f["measurable"] or pk not in nodes:
            continue
        for i, c in enumerate(f["hours"]):
            known[i] += c in "UQLD"
            down[i] += c in "LD"
        for i in f["incidents"]:
            h = int((i["last"] or i["start"]) // 3600) - first
            if 0 <= h < HI.HOURS:
                started[h] += 1
    out["out"] = [d if k else None for d, k in zip(down, known)]
    out["known"] = known
    out["started"] = started
    return out


def heat(an, report, nodes, events, collected) -> dict[str, dict]:
    """{province, or "" for repeaters without one: {"relays", "usual", "seen", "repeaters", "few"}}, the
    lists aligned with traffic.hours. ``relays`` counts relays and own packets, null while an hour is
    not whole or was not collected; ``usual`` is the median of that hour of the day over the days
    before; ``seen`` the share of the province's usual listeners on the air that hour: near 0, a zero
    says nothing of the mesh."""
    areas = defaultdict(list)
    for pk, n in nodes.items():
        areas[n["area"] or ""].append(pk)
    listeners = an.observer_memory()
    active = {o: {int(ts // 3600) for ts in clock} for o, clock in an.obs_clock.items()}
    out = {}
    for a, pks in sorted(areas.items()):
        total = Counter()
        for pk in pks:
            total.update(events.get(pk, {}))
        weight = {o: v["areas"].get(a, 0.0) for o, v in listeners.items() if v["areas"].get(a)}
        whole = sum(weight.values())
        relays, usual, seen = [], [], []
        for ts in report["traffic"]["hours"]:
            h = ts // 3600
            relays.append(round(total[h], 1) if h in collected and ts >= an.t0 else None)
            past = [total[h - 24 * d] for d in range(1, EVENT_DAYS + 1) if h - 24 * d in collected]
            usual.append(round(statistics.median(past), 1) if len(past) >= USUAL_MIN_DAYS else None)
            seen.append(round(sum(w for o, w in weight.items() if h in active.get(o, ())) / whole, 2) if whole else 0.0)
        out[a] = {"relays": relays, "usual": usual, "seen": seen, "repeaters": len(pks), "few": len(pks) < FEW_REPEATERS}
    return out


# -------------------------------------------------------------------- outages
def _fell(i) -> float:
    return i["last"] if i["last"] is not None else i["start"]


def outages(an, report, nodes, kept, events, collected, now) -> dict:
    t7 = now - DAYS * 86400
    breaks = set(report["uptime"]["breaks"])
    rows, weekly = [], Counter()
    for pk, f in kept.items():
        if (n := nodes.get(pk)) is None:
            continue
        weekly[pk] = sum(i["start"] >= t7 for i in f["incidents"])
        for i in f["incidents"]:
            if i["end"] is None:
                if n.get("outage_start") is not None:        # else retired: gone, not failing
                    rows.append((pk, i))
            elif i["end"] >= t7 and f["measurable"] and i["end"] not in breaks:
                rows.append((pk, i))                         # one a change of rule closed was not repaired
    cause = Causes(an, nodes, kept, weekly, now)
    before = _day_before(an, rows, events, collected)
    items = []
    for pk, i in rows:
        n = nodes[pk]
        opened = i["end"] is None
        code, evidence = cause.of(pk, i)
        cut = cut_off(an, pk, cause.links) if opened else []
        items.append({
            "pk": pk, "area": n["area"], "last": i["last"], "start": i["start"], "end": i["end"],
            "status": n["status"] if opened and n["status"] in HI.UNAVAILABLE else i["worst"],
            "importance": n["importance"],
            "impact": {**({"cut": cut[:20], "n_cut": len(cut)} if opened else {}), "relays_24h_before": before.get((pk, i["start"]))},
            "cause": {"code": code, **({"evidence": evidence} if evidence else {})}, "action": ACTIONS[code]})
    # open ones first, those that cut somebody off before the others
    items.sort(key=lambda x: (x["end"] is not None, -x["impact"].get("n_cut", 0), -x["importance"], x["pk"], x["start"]))
    day = now - 86400
    # open_followed: those whose silence shows within a day, the ones the home page counts as down
    counts = {"open": sum(x["end"] is None for x in items),
              "open_followed": sum(x["end"] is None and kept[x["pk"]]["measurable"] for x in items), "closed_7d": sum(x["end"] is not None for x in items),
              "started_24h": sum(x["start"] >= day for x in items), "ended_24h": sum((x["end"] or 0) >= day for x in items)}
    size, listed = 0, []
    for x in items[:MAX_ITEMS]:
        size += len(json.dumps(x, separators=(",", ":"))) + 1
        if size > MAX_BYTES:
            break
        listed.append(x)
    return {"from": round(t7), "counts": {**counts, "listed": len(listed)}, "items": listed,
            "areas_closed": dict(Counter(x["area"] for x in items if x["end"] is not None and x["area"])),
            "groups": together([(pk, nodes[pk]["area"], _fell(i)) for pk, i in rows if _fell(i) >= t7 and kept[pk]["measurable"]])}


def _day_before(an, rows, events, collected) -> dict[tuple, int]:
    """{(repeater, start): relays and own packets of the 24 hours up to its last sign of life}, for
    the days the collector received in full (an hour or two may miss)."""
    old = int(an.data_now // 3600) - EVENT_DAYS * 24
    out, late = {}, []
    for pk, i in rows:
        h = int(_fell(i) // 3600)
        if i["last"] is None:
            continue
        if h - 23 < old:
            late.append((pk, i["start"], h))
        elif sum(x in collected or x == h for x in range(h - 23, h + 1)) >= 22:
            out[pk, i["start"]] = round(sum(events.get(pk, {}).get(x, 0.0) for x in range(h - 23, h + 1)))
    if late:      # silent for weeks: one read of the older hours of those few
        first, pks = min(h for _pk, _s, h in late) - 23, sorted({pk for pk, _s, _h in late})
        past = defaultdict(dict)
        marks = ",".join("?" * len(pks))
        for pk, h, v in an.store.conn.execute(
                f"SELECT scope, hour, value FROM hourly WHERE metric='events' AND hour >= ? AND scope IN ({marks})", (first, *pks)):
            past[pk][h] = v
        for pk, start, h in late:
            span = [past[pk][x] for x in range(h - 23, h + 1) if x in past[pk]]
            if len(span) >= 22:
                out[pk, start] = round(sum(span))
    return out


def cut_off(an, pk, links) -> list[str]:
    """Regional repeaters alive now that would be on the main mesh if ``pk`` were: with its links of the
    past week put back, they have a path, without it none."""
    topo = an._topo
    adj, main, alive = topo["week_adj"], topo["main"], topo["region_alive"]
    near = [v for v in links.get(pk, ()) if v in alive or v in adj]
    if not any(v in main for v in near):
        return []
    cut = set()
    for v in near:
        if v in main or v in cut:
            continue
        stack, part = [v], {v}
        while stack:
            for u in adj.get(stack.pop(), ()):
                if u not in part:
                    part.add(u)
                    stack.append(u)
        cut |= part
    return sorted((cut & alive) - {pk})


def link_neighbours(an) -> dict[str, set[str]]:
    """{node: those it has a link with in the link memory, seen within the path memory}."""
    from .analysis import EDGE_MIN_W, PATH_MEMORY_S
    out = defaultdict(set)
    for (u, v), w in an.link_memory.items():
        if w >= EDGE_MIN_W and not an.too_far(u, v) and an.now - an.link_seen.get((u, v), 0.0) <= PATH_MEMORY_S:
            out[u].add(v)
            out[v].add(u)
    return out


class Causes:
    """What else was seen when a repeater fell, first rule that matches."""

    def __init__(self, an, nodes, kept, weekly, now):
        self.an, self.nodes, self.kept, self.weekly, self.now = an, nodes, kept, weekly, now
        self.links = link_neighbours(an)
        self.tz = HI.zone(an.cfg.get("timezone", HI.TZ))
        self.listeners = an.observer_memory()
        # observers silent now and since when: one that came back has a newer last reception
        from .analysis import OBSERVER_SILENT_H
        self.deaf = {o: v["last"] for o, v in self.listeners.items() if now - v["last"] >= OBSERVER_SILENT_H * 3600}
        self.nights = {pk: self._nights(f) for pk, f in kept.items()}

    def of(self, pk, i) -> tuple[str, dict]:
        for code in ("observer", "radio_settings", "restart", "neighbours", "reboots", "night", "busy", "flapping"):
            if evidence := getattr(self, code)(pk, i):
                return code, evidence
        return "unknown", {}

    def observer(self, pk, i):
        """The observers that heard most of it stopped at the same time, and have not come back."""
        fell = _fell(i)
        if i["end"] is not None or not (gone := [o for o, ts in self.deaf.items() if abs(ts - fell) <= 2 * TOGETHER_S]):
            return None
        heard = Counter()
        for _ts, cf, obs in self.an.relay_events.get(pk, {}).values():
            for o in obs:
                heard[o] += cf / len(obs)
        area = self.nodes[pk]["area"]
        share = heard or {o: v["areas"].get(area, 0.0) for o, v in self.listeners.items()}
        total = sum(share.values())
        lost = sum(share.get(o, 0.0) for o in gone)
        if not total or lost / total < OBSERVER_SHARE:
            return None
        return {"observers": sorted((o for o in gone if share.get(o)), key=lambda o: -share[o])[:3], "share": round(lost / total, 2)}

    def radio_settings(self, pk, i):
        """It is an observer too, and reports a radio profile that is not the mesh's."""
        return {"radio": self.an.observers[pk].get("radio")} if i["end"] is None and pk in self.an.off_band else None

    def _reboots(self, pk):
        return (self.an.clock_state.get(pk) or {}).get("reboot_times") or ()

    def restart(self, pk, i):
        """Back with its clock lost: it had no power, or was reset."""
        back = [t for t in self._reboots(pk) if i["end"] is not None and _fell(i) < t <= i["end"] + 2 * TOGETHER_S]
        return {"at": round(back[-1])} if back else None

    def reboots(self, pk, _i):
        n = len(self._reboots(pk))
        return {"n": n, "days": round(self.an.CLOCK_DAYS)} if n >= 2 else None

    def neighbours(self, pk, i):
        """At least half of its neighbours were out at that moment: it may only be out of earshot."""
        fell, near = _fell(i), [v for v in self.links.get(pk, ()) if v in self.kept]
        out = [v for v in near if any(_fell(j) - TOGETHER_S <= fell <= (j["end"] or self.now) for j in self.kept[v]["incidents"])]
        if not out or len(out) < len(near) / 2 or (len(out) < 2 and len(near) > 1):
            return None
        return {"nodes": sorted(out, key=lambda v: (-self.nodes[v]["importance"], v))[:5], "n": len(out), "of": len(near)}

    def _nights(self, f):
        """The nights it fell between 18:00 and 07:00 and came back between 07:00 and 13:00, when
        that is three nights at least and three quarters of its outages; else ()."""
        closed = [i for i in f["incidents"] if i["end"] is not None and i["last"] is not None]
        hit = {i["start"] for i in closed if self._night(i)}
        days = {dt.datetime.fromtimestamp(i["last"], self.tz).date() for i in closed if i["start"] in hit}
        return hit if len(days) >= NIGHTS and len(hit) >= 0.75 * len(closed) else ()

    def _night(self, i):
        at = dt.datetime.fromtimestamp(i["last"], self.tz).hour
        if not (at >= 18 or at < 7):
            return False
        return i["end"] is None or (7 <= dt.datetime.fromtimestamp(i["end"], self.tz).hour < 13 and i["end"] - i["last"] < 20 * 3600)

    def night(self, pk, i):
        """Falls in the evening and returns in the morning: a battery, or an evening without traffic."""
        nights, detect = self.nights.get(pk) or (), self.nodes[pk].get("detect_h")
        if not nights or detect is None or detect > NIGHT_DETECT_H or i["last"] is None:
            return None
        return {"nights": len(nights)} if i["start"] in nights or i["end"] is None and self._night(i) else None

    def busy(self, pk, i):
        fell = _fell(i)
        if fell - TOGETHER_S < self.an.t0:
            return None
        share = sum(s for t, s in self.an.airtime.get(pk, ()) if fell - TOGETHER_S <= t <= fell) / TOGETHER_S
        return {"duty_1h": round(share, 3)} if share >= BUSY_CAUSE else None

    def flapping(self, pk, _i):
        return {"n": self.weekly[pk], "days": DAYS} if self.weekly[pk] >= FLAPPING else None


def _poisson_tail(mean: float, n: int) -> float:
    term = total = math.exp(-mean)
    for k in range(1, n):
        term *= mean / k
        total += term
    return max(0.0, 1.0 - total)


def together(rows: list[tuple[str, str | None, float]]) -> list[dict]:
    """Repeaters of one province that fell within the same hour, told only when chance hardly ever
    makes such a group: ``chance`` is how many as big a week would hold in that province if the outages
    were independent, given how many it had and how many the rest of the country had in that hour.
    (Without that test, 19 groups were found where shuffled times gave 19.8.)"""
    by_area = defaultdict(list)
    for pk, area, t in rows:
        if area:
            by_area[area].append((t, pk))
    out = []
    everything = sorted(t for v in by_area.values() for t, _pk in v)
    for area, left in by_area.items():
        n_area, others = len(left), len(everything) - len(left)
        left.sort()
        while True:
            best = []
            for k, (t, _pk) in enumerate(left):
                window = [x for x in left[k:] if x[0] < t + TOGETHER_S]
                if len({pk for _t, pk in window}) > len({pk for _t, pk in best}):
                    best = window
            pks = sorted({pk for _t, pk in best})
            if len(pks) < GROUP_MIN:
                break
            t0, t1 = best[0][0], best[-1][0]
            nation = bisect_left(everything, t0 + TOGETHER_S) - bisect_left(everything, t0) - len(best)
            mean = max((n_area - len(best)) / (DAYS * 24), nation * n_area / others if others else 0.0)
            chance = DAYS * 24 * _poisson_tail(mean, len(pks))
            if chance <= GROUP_CHANCE:
                out.append({"area": area, "from": round(t0), "to": round(t1), "nodes": pks, "n": len(pks), "chance": round(chance, 4)})
            left = [x for x in left if x not in best]
    return sorted(out, key=lambda g: -g["from"])


# ---------------------------------------------------------------- bottlenecks
def bottlenecks(an, report, nodes) -> dict:
    """Where the network gets stuck. Shares of time on air are lower bounds: only what was observed."""
    single = report["resilience"]["impact"]
    relayed = sum(n["relays_24h"] for n in nodes.values())
    busy = sorted((n for n in nodes.values() if n["duty_24h"] >= BUSY), key=lambda n: -n["duty_24h"])[:MAX_BUSY]
    load, sites = an.channel, defaultdict(list)
    for pk, share in an.channel_at.items():
        if (n := nodes.get(pk)) and n["area"]:
            sites[n["area"]].append((share, n["importance"]))
    peaks, air = {}, defaultdict(Counter)
    for pk, n in nodes.items():
        for t, s in an.airtime.get(pk, ()) if n["area"] else ():
            air[n["area"]][int(t // 3600)] += s
    whole = [ts // 3600 for ts in report["traffic"]["hours"] if ts >= an.t0][:-1]
    for a, c in air.items():
        values = [c[h] for h in whole]
        if values and (mean := statistics.fmean(values)):
            top = max(whole, key=lambda h: (c[h], h))
            peaks[a] = {"hour": top * 3600, "airtime_s": round(c[top], 1), "ratio": round(c[top] / mean, 2)}
    tz, week = HI.zone(an.cfg.get("timezone", HI.TZ)), report["hours"]
    known = [(week["t0"] + 3600 * k, v) for k, v in enumerate(week["airtime_s"]) if v is not None]
    middle = statistics.median(v for _t, v in known) if known else None
    by_hour = defaultdict(list)
    for t, v in known:
        by_hour[dt.datetime.fromtimestamp(t, tz).hour].append(v)
    from .health import wmedian
    top = sorted(load.items(), key=lambda kv: (-kv[1], kv[0]))
    return {
        "legal_duty": LEGAL_DUTY,
        "busy": [{"pk": n["pk"], "duty_1h": n["duty_1h"], "duty_24h": n["duty_24h"],
                  "share": round(n["relays_24h"] / relayed, 4) if relayed else None,
                  "single": n["pk"] in single, "high": n["duty_24h"] >= BUSY_HIGH, "action": "lower_traffic"} for n in busy],
        "single": [{"pk": pk, "cut": list(cut)[:20], "n_cut": len(cut), "action": "add_path"} for pk, cut in single.items()],
        "channel": {
            # measured by the observers that log every copy; at the repeaters, the model fitted on them
            "median": round(statistics.median(load.values()), 4) if load else None,
            "observers": [{"id": o, "load": round(v, 4)} for o, v in top[:10]], "measured_at": len(load),
            "areas": {a: {"load": round(wmedian(sites[a]), 4) if a in sites else None, "repeaters": len(sites.get(a, ())),
                          "peak": peaks.get(a)} for a in sorted(sites.keys() | peaks.keys())}},
        "worst_hours": [{"t": t, "airtime_s": v, "ratio": round(v / middle, 2)}
                        for t, v in sorted(known, key=lambda x: (-x[1], x[0]))[:5]] if middle else [],
        # median airtime of each local hour of the day over the week
        "by_hour": [round(statistics.median(by_hour[h]), 1) if by_hour[h] else None for h in range(24)],
    }


def week_relays(report, events, collected, cur) -> None:
    """Relays of uptime.week, on the hours collected in both weeks and the repeaters compared."""
    week = report["uptime"].get("week")
    if not week or not (panel := week.pop("panel", None)):
        return
    both = [h for h in range(cur - 168, cur) if h in collected and h - 168 in collected]
    for row, pks in ((week, [pk for v in panel.values() for pk in v]), *((week["areas"][a], v) for a, v in panel.items() if a)):
        row["relays"] = [round(sum(events.get(pk, {}).get(h - back, 0.0) for pk in pks for h in both)) for back in (0, 168)]
