"""Outages with their causes, the hours and provinces of the week, delivery between provinces: a cause is
told only when something was seen, and what nobody could observe is null, never zero."""
import json
import os
import random
import tempfile
import unittest
from collections import Counter
from types import SimpleNamespace as NS
from unittest import mock

from meshinsight import areareach as AR
from meshinsight import clock
from meshinsight import history as H
from meshinsight import incidents as IN
from meshinsight.analysis import Analyzer, persist
from meshinsight.api import SECTIONS, APIError, incidents_data
from tests import test_scenarios as SC
from tests.test_history import Runs, local

HOUR = 3600.0
NOW = 500_000 * HOUR + 600
CUR = 500_000
VBR, BRU, ANT = (50.88, 4.70), (50.85, 4.35), (51.22, 4.40)


def node(pk, **kw):
    return {"pk": pk, "area": "be-vbr", "status": "up", "region": True, "importance": 0.5, "detect_h": 3.0, "outage_start": None,
            "duty_1h": 0.0, "duty_24h": 0.0, "relays_24h": 10, **kw}


def outage(last_h, end_h=None, start_h=None, worst="down"):
    """Hours before now of the last sign of life, of the return, of the declaration."""
    at = lambda h: None if h is None else NOW - h * HOUR
    return {"start": at(last_h - 1 if start_h is None else start_h), "end": at(end_h), "last": at(last_h), "worst": worst}


class FakeStore:
    def __init__(self, rows=(), state=None):
        self.rows, self.state = rows, state

    def execute(self, sql, args):
        return []

    conn = property(lambda self: self)

    def get_state(self, _name):
        return self.state


def analyzer(**kw):
    topo = {"week_adj": {}, "main": set(), "region_alive": set(), **kw.pop("topo", {})}
    base = {"now": NOW, "data_now": NOW, "t0": NOW - 24 * HOUR, "W": 24.0, "cfg": {}, "store": FakeStore(), "_topo": topo,
            "link_memory": {}, "link_seen": {}, "relay_events": {}, "airtime": {}, "obs_clock": {}, "off_band": {}, "observers": {},
            "clock_state": {}, "CLOCK_DAYS": 30.0, "channel": {}, "channel_at": {}, "persist_out": {},
            "too_far": lambda u, v: False, "observer_memory": lambda: {}, "window_hours": lambda: {}}
    return NS(**{**base, **kw})


def outages(an, nodes, incidents, breaks=(), measurable=lambda pk: True):
    kept = {pk: {"incidents": v, "measurable": measurable(pk), "hours": "U" * 168} for pk, v in incidents.items()}
    for pk, v in incidents.items():
        if v and v[-1]["end"] is None and nodes[pk]["status"] != "retired":
            nodes[pk]["outage_start"] = v[-1]["start"]
    return IN.outages(an, {"uptime": {"breaks": list(breaks)}}, nodes, kept, {}, set(), NOW)


def linked(*pairs):
    return {"link_memory": {p: 5.0 for p in pairs}, "link_seen": {p: NOW - HOUR for p in pairs}}


class TestOutages(unittest.TestCase):
    def test_order_and_who_is_left_out(self):
        nodes = {pk: node(pk, importance=v) for pk, v in (("a", 0.1), ("b", 0.9), ("c", 0.3), ("d", 0.8), ("e", 0.7), ("f", 0.6), ("g", 0.99))}
        nodes["f"]["status"] = "retired"
        an = analyzer(topo={"week_adj": {"x": {"y"}, "y": {"x"}}, "main": {"m"}, "region_alive": {"m", "x", "y"}},
                      **linked(("a", "m"), ("a", "x")))
        rule = round(NOW - 30 * HOUR)
        out = outages(an, nodes, {
            "a": [outage(20)], "b": [outage(10)],                     # a cut x and y off: first in spite of its importance
            "c": [outage(100, 90)], "d": [outage(100, 90)],
            "e": [outage(100, end_h=None) | {"end": rule}],           # closed by a change of rule: nobody repaired it
            "f": [outage(900)],                                       # retired: gone, not failing
            "g": [outage(400, 300)]}, breaks=[rule])                  # over for more than a week
        self.assertEqual([x["pk"] for x in out["items"]], ["a", "b", "d", "c"])
        self.assertEqual((out["items"][0]["impact"]["cut"], out["items"][0]["impact"]["n_cut"]), (["x", "y"], 2))
        self.assertNotIn("cut", out["items"][2]["impact"])            # nobody can say who a past outage cut off
        self.assertEqual(out["counts"], {"open": 2, "open_followed": 2, "closed_7d": 2, "started_24h": 2, "ended_24h": 0, "listed": 4})
        self.assertEqual(out["areas_closed"], {out["items"][2]["area"]: 2})
        self.assertTrue(all(x["impact"]["relays_24h_before"] is None for x in out["items"]))      # those hours were not collected

    def test_closed_outages_of_a_repeater_heard_too_rarely_are_left_out(self):
        nodes = {pk: node(pk) for pk in "ab"}
        out = outages(analyzer(), nodes, {"a": [outage(100, 90)], "b": [outage(50)]}, measurable=lambda pk: False)
        self.assertEqual([x["pk"] for x in out["items"]], ["b"])

    def test_the_list_is_bounded(self):
        nodes = {f"{k:064x}": node(f"{k:064x}") for k in range(400)}
        out = outages(analyzer(), nodes, {pk: [outage(2 + k / 5)] for k, pk in enumerate(nodes)})
        self.assertEqual(out["counts"]["open"], 400)
        self.assertEqual(out["counts"]["listed"], len(out["items"]))
        self.assertLessEqual(len(out["items"]), IN.MAX_ITEMS)
        self.assertLessEqual(len(json.dumps(out["items"], separators=(",", ":"))), IN.MAX_BYTES)

    def test_a_link_to_nobody_on_the_main_mesh_cuts_nobody(self):
        an = analyzer(topo={"main": {"m"}, "region_alive": {"m", "x"}}, **linked(("a", "x")))
        self.assertEqual(IN.cut_off(an, "a", IN.link_neighbours(an)), [])


class TestCauses(unittest.TestCase):
    def cause(self, incidents, an=None, nodes=None):
        nodes = nodes or {pk: node(pk) for pk in incidents}
        out = outages(an or analyzer(), nodes, incidents)
        x = max((x for x in out["items"] if x["pk"] == "a"), key=lambda x: x["start"])
        self.assertEqual(x["action"], IN.ACTIONS[x["cause"]["code"]])
        return x["cause"]

    def test_unknown_unless_something_was_seen(self):
        self.assertEqual(self.cause({"a": [outage(10)]}), {"code": "unknown"})

    def test_the_observer_that_heard_it_stopped_too(self):
        memory = lambda: {"o": {"last": NOW - 10 * HOUR, "areas": {"be-vbr": 1.0}}, "p": {"last": NOW, "areas": {"be-vbr": 0.5}}}
        self.assertEqual(self.cause({"a": [outage(10)]}, analyzer(observer_memory=memory)),
                         {"code": "observer", "evidence": {"observers": ["o"], "share": 0.67}})
        # packets of the window tell better than the province who heard it
        heard = {"a": {1: (NOW - 11 * HOUR, 1.0, ["p"])}}
        self.assertEqual(self.cause({"a": [outage(10)]}, analyzer(observer_memory=memory, relay_events=heard))["code"], "unknown")
        self.assertEqual(self.cause({"a": [outage(20)]}, analyzer(observer_memory=memory))["code"], "unknown")

    def test_radio_settings(self):
        an = analyzer(off_band={"a": 1}, observers={"a": {"radio": "869.5/250/11"}})
        self.assertEqual(self.cause({"a": [outage(10)]}, an), {"code": "radio_settings", "evidence": {"radio": "869.5/250/11"}})
        self.assertEqual(self.cause({"a": [outage(10, 5)]}, an)["code"], "unknown")       # today's setting says nothing of the past

    def test_reboots(self):
        at = lambda *h: {"a": {"reboot_times": [NOW - x * HOUR for x in h]}}
        self.assertEqual(self.cause({"a": [outage(10, 4)]}, analyzer(clock_state=at(4.5))), {"code": "restart", "evidence": {"at": round(NOW - 4.5 * HOUR)}})
        self.assertEqual(self.cause({"a": [outage(10)]}, analyzer(clock_state=at(200)))["code"], "unknown")
        self.assertEqual(self.cause({"a": [outage(10)]}, analyzer(clock_state=at(300, 200))), {"code": "reboots", "evidence": {"n": 2, "days": 30}})

    def test_the_clock_says_when_it_rebooted(self):
        good = [(NOW - k * HOUR, NOW - k * HOUR) for k in range(200, 100, -5)]
        lost = [(NOW - k * HOUR, 1_715_770_351.0 + (100 - k) * HOUR) for k in range(100, 0, -5)]
        found = clock.assess(sorted(good + lost), NOW)
        self.assertEqual(len(found["reboot_times"]), found["reboots"])
        self.assertEqual(found["reboots"], 1)

    def test_neighbours_out_at_that_moment(self):
        an = analyzer(**linked(("a", "b"), ("a", "c"), ("a", "d")))
        fell = {"a": [outage(10)], "b": [outage(12)], "c": [outage(30, 2)], "d": []}
        self.assertEqual(self.cause(fell, an), {"code": "neighbours", "evidence": {"nodes": ["b", "c"], "n": 2, "of": 3}})
        self.assertEqual(self.cause({**fell, "c": [outage(30, 15)]}, an)["code"], "unknown")      # one of three, the other was back

    def test_nights(self):
        midnight = local(2026, 11, 20)
        night = lambda d, back=8: {"last": midnight - (24 * d + 2) * HOUR, "start": midnight - 24 * d * HOUR, "end": midnight + (back - 24 * d) * HOUR, "worst": "down"}
        with mock.patch.object(IN, "FLAPPING", 99):
            with mock.patch(f"{__name__}.NOW", midnight + 14 * HOUR):
                self.assertEqual(self.cause({"a": [night(3), night(2), night(1)]}), {"code": "night", "evidence": {"nights": 3}})
                self.assertEqual(self.cause({"a": [night(3), night(1)]})["code"], "unknown")
                slow = {"a": node("a", detect_h=9.0)}                 # its silences take a night to show
                self.assertEqual(self.cause({"a": [night(3), night(2), night(1)]}, nodes=slow)["code"], "unknown")
                self.assertEqual(self.cause({"a": [night(3), night(2), night(1, back=18)]})["code"], "unknown")

    def test_busy_and_flapping(self):
        air = lambda s: {"a": [(NOW - 10.5 * HOUR, s)]}
        self.assertEqual(self.cause({"a": [outage(10)]}, analyzer(airtime=air(360.0))), {"code": "busy", "evidence": {"duty_1h": 0.1}})
        self.assertEqual(self.cause({"a": [outage(10)]}, analyzer(airtime=air(30.0)))["code"], "unknown")
        self.assertEqual(self.cause({"a": [outage(h, h - 4) for h in (90, 70, 50, 30)]}), {"code": "flapping", "evidence": {"n": 4, "days": 7}})


class TestGroups(unittest.TestCase):
    def test_a_group_is_told_when_chance_hardly_makes_one(self):
        fell = [(f"p{k}", "be-vbr", NOW - 50 * HOUR + 300 * k) for k in range(5)]
        (g,) = IN.together(fell + [("z", "be-van", NOW - 9 * HOUR)])
        self.assertEqual((g["area"], g["n"], g["nodes"]), ("be-vbr", 5, ["p0", "p1", "p2", "p3", "p4"]))
        self.assertLessEqual(g["chance"], IN.GROUP_CHANCE)
        self.assertEqual(IN.together(fell[:2]), [])

    def test_shuffled_outages_make_hardly_any_group(self):
        rng, found = random.Random(42), 0
        for _ in range(60):
            found += len(IN.together([(f"p{k}", ("be-vbr", "be-van", "be-bru")[k % 3], NOW - rng.random() * 168 * HOUR) for k in range(150)]))
        self.assertLessEqual(found, 60 * 3 * 3 * IN.GROUP_CHANCE)

    def test_a_national_hole_is_no_group_of_a_province(self):
        everywhere = [(f"{a}{k}", a, NOW - 50 * HOUR + 60 * k) for a in ("be-vbr", "be-van", "be-bru", "be-wlg") for k in range(4)]
        self.assertEqual(IN.together(everywhere), [])


class TestWeek(unittest.TestCase):
    """uptime.week: this week against the last, on the same repeaters, or the reason there is none."""

    def setUp(self):
        self.runs = Runs()
        self.addCleanup(self.runs.close)
        self.now = local(2026, 11, 20, 12)

    def build(self, days, statuses_b, step=HOUR):
        n = int(days * 86400 / step)
        for k in range(n):
            self.runs.add(self.now - (n - k) * step, {"a": "up", "b": statuses_b(k * step / HOUR)})
        self.runs.store.conn.execute("UPDATE runs SET summary_json='{\"liveness\":%d}'" % H.RULES)
        return H.build(self.runs.store.conn, {"a": "A", "b": "B", "c": "C"}, self.now, current={"a": "up", "b": "up", "c": "up"},
                       areas={"a": "be-vbr", "b": "be-van"})

    def test_same_repeaters_in_both_weeks(self):
        out = self.build(15, lambda h: "down" if 200 <= h < 220 or 40 <= h < 50 else "up")
        w = out["uptime"]["week"]
        self.assertIsNone(w["reason"])
        self.assertEqual((w["repeaters"], w["outages"]), (2, [1, 1]))            # c was never followed: in neither week
        self.assertEqual(w["areas"]["be-vbr"]["up"], [1.0, 1.0])
        self.assertLess(w["areas"]["be-van"]["up"][0], w["areas"]["be-van"]["up"][1])
        report = {"uptime": out["uptime"]}
        cur = int(self.now // HOUR)
        collected = set(range(cur - 168, cur)) | set(range(cur - 336, cur - 268))
        IN.week_relays(report, {"a": {h: 2.0 for h in range(cur - 336, cur)}, "b": {}}, collected, cur)
        self.assertEqual((w["relays"], w["areas"]["be-van"]["relays"]), ([136, 136], [0, 0]))      # hours of both weeks only
        self.assertNotIn("panel", w)

    def test_no_comparison_over_a_change_of_rule_or_a_young_record(self):
        w = self.build(9, lambda h: "up")["uptime"]["week"]
        self.assertEqual((w["reason"], w["from"]), ("history", round(self.now + 5 * 86400)))
        self.runs.store.conn.execute("UPDATE runs SET summary_json='{\"liveness\":%d}' WHERE ts < ?" % (H.RULES - 1), (self.now - 3 * 86400,))
        w = H.build(self.runs.store.conn, {"a": "A"}, self.now, current={"a": "up"})["uptime"]["week"]
        self.assertEqual((w["reason"], w["from"]), ("rules", round(self.now + 11 * 86400)))
        self.assertNotIn("up", w)
        IN.week_relays({"uptime": {"week": w}}, {}, set(), 0)                    # nothing to complete

    def test_a_collection_with_holes(self):
        out = self.build(15, lambda h: "up")
        self.runs.store.conn.execute("DELETE FROM runs WHERE ts BETWEEN ? AND ?", (self.now - 13 * 86400, self.now - 9 * 86400))
        self.assertIsNone(out["uptime"]["week"]["reason"])
        out = H.build(self.runs.store.conn, {"a": "A"}, self.now, current={"a": "up"})
        self.assertEqual(out["uptime"]["week"]["reason"], "collection")


def reach(floods, sites, state=None, now=NOW, online=None):
    """``floods``: (hours ago, source place, observers that heard it, scoped, packet type)."""
    places = {**sites, **{f"src{k}": f[1] for k, f in enumerate(floods)}}
    hours = online or {}
    packets = {}
    for k, (ago, _place, heard, scoped, kind) in enumerate(floods):
        t = now - ago * HOUR
        packets[k] = {"route": 1, "res_tree": {}, "obs": [(o, t) for o in heard], "transport": scoped, "type": kind, "src": f"src{k}"}
    an = analyzer(now=now, t0=now - 24 * HOUR, packets=packets, store=FakeStore(state=state), model_loc_of=places.get, _origin=lambda p: p["src"],
                  obs_clock={o: [now - h * HOUR for h in hours.get(o, range(25))] for o in sites})
    report = {"nodes": [{"region": True, "area": "be-wlg"}], "meta": {"generated": now}}
    AR.enrich(an, report)
    return report["area_reach"], an.persist_out[AR.STATE]


class TestAreaReach(unittest.TestCase):
    SITES = {"b": BRU, "v": VBR, "deaf": ANT}

    def floods(self, n=200, share=0.25, scoped=False, kind=5, first=2.0):
        """From Flemish Brabant, all heard at home and ``share`` of them in Brussels, which also hears its own."""
        out = [(first + k % 20, VBR, ["v"] + (["b"] if k % 100 < share * 100 else []), scoped, kind) for k in range(n)]
        return out + [(first + k % 20, BRU, ["b"], False, 4) for k in range(100)]

    def test_shares_and_what_nobody_measures(self):
        got, _ = reach(self.floods() + self.floods(40, 0.5, scoped=True), self.SITES)
        pairs = {(p["from"], p["to"]): p for p in got["pairs"]}
        cell = pairs["be-vbr", "be-bru"]["text"]
        self.assertEqual((cell["unscoped"]["sent"], cell["unscoped"]["heard"], cell["unscoped"]["share"]), (200, 50, 0.25))
        self.assertEqual((cell["scoped"]["sent"], cell["scoped"]["share"]), (40, 1.0))       # apart: a scope may stop it on purpose
        self.assertEqual(pairs["be-bru", "be-vbr"]["text"], {})                              # adverts are no texts
        self.assertEqual(pairs["be-bru", "be-vbr"]["all"]["unscoped"]["share"], 0.0)
        self.assertNotIn(("be-vbr", "be-van"), pairs)                                        # a deaf observer is no zero
        self.assertEqual({a: (v["measured"], v["reason"]) for a, v in got["areas"].items()},
                         {"be-bru": (True, None), "be-vbr": (True, None), "be-van": (False, "deaf"), "be-wlg": (False, "no_observer")})
        self.assertEqual({o["id"]: o["used"] for o in got["observers"]}, {"b": True, "v": True, "deaf": False})

    def test_an_observer_behind_a_scope_filter_measures_no_unscoped_flood(self):
        got, _ = reach(self.floods() + self.floods(40, 1.0, scoped=True), self.SITES)
        got2, _ = reach(self.floods()[200:] + [(3.0, VBR, ["b", "v"], True, 5)] * 120, self.SITES)
        self.assertEqual(got["areas"]["be-vbr"]["scopes"], ["unscoped", "scoped"])
        self.assertEqual((got2["areas"]["be-vbr"]["measured"], got2["areas"]["be-vbr"]["scopes"]), (True, ["scoped"]))
        (row,) = [p for p in got2["pairs"] if (p["from"], p["to"]) == ("be-vbr", "be-vbr")]
        self.assertEqual(list(row["all"]), ["scoped"])
        self.assertFalse([p for p in got2["pairs"] if (p["from"], p["to"]) == ("be-bru", "be-vbr")])       # not a zero

    def test_the_province_of_a_text_nobody_signed(self):
        """Every relay heard to repeat it first must be known, and all in one province."""
        relays = {"v1": VBR, "v2": VBR, "x": ANT}
        def source(*hops):
            text = {"route": 1, "obs": [("b", NOW - 3 * HOUR)], "transport": False, "type": 5,
                    "res_tree": {**{(str(k),): hop for k, hop in enumerate(hops)}, ("0", "9"): ("x", 1.0, 1)}}
            an = analyzer(packets={0: text}, model_loc_of={**relays, "b": BRU}.get, _origin=lambda p: None, obs_clock={"b": [NOW - 3 * HOUR]})
            report = {"nodes": [{"region": True, "area": a} for a in ("be-vbr", "be-van")], "meta": {"generated": NOW}}
            AR.enrich(an, report)
            return {a for a, v in report["area_reach"]["areas"].items() if v["sent"]}
        self.assertEqual(source(("v1", 0.9, 1)), {"be-vbr"})
        self.assertEqual(source(("v1", 0.9, 1), ("v2", 0.9, 1)), {"be-vbr"})        # a well placed sender is heard by several
        for hops in ([("v1", 0.5, 2)], [("v1", 0.9, 1), ("x", 0.9, 1)], [("v1", 0.9, 1), (None, 0.0, 0)], []):
            self.assertEqual(source(*hops), set(), hops)

    def test_few_floods_have_no_share(self):
        got, _ = reach(self.floods() + [(3.0, ANT, ["b"], False, 5)] * 19, self.SITES)
        (cell,) = [p["text"]["unscoped"] for p in got["pairs"] if (p["from"], p["to"]) == ("be-van", "be-bru")]
        self.assertEqual(cell, {"sent": 19, "heard": 19, "share": None, "ci95": None})

    def test_the_trend_follows_the_same_observers(self):
        state, day = None, NOW - 3 * 86400
        for k in range(3):                                       # two observers in Brussels, one hears everything
            floods = [(t, p, h + (["b2"] if p == VBR else []), s, x) for t, p, h, s, x in self.floods()]
            floods += [(3.0, BRU, ["b2"], False, 4)] * 5
            _, state = reach(floods, {**self.SITES, "b2": BRU}, state, now=day + k * 86400)
        got, _ = reach(self.floods(), self.SITES, state)         # b2 is off today
        (t,) = [p["trend"] for p in got["pairs"] if (p["from"], p["to"]) == ("be-vbr", "be-bru")]
        self.assertEqual((t["now"], t["observers"]), (0.25, 1))
        self.assertAlmostEqual(t["before"], 0.25, delta=0.03)

    def test_a_flood_counts_once_in_the_stored_days(self):
        total = lambda state: Counter({s: n for rows in state["days"].values() for o, row in rows.items() if o == "v" for s, (n, _k) in row.items()})
        _, first = reach(self.floods(), self.SITES)
        _, again = reach(self.floods(), self.SITES, json.loads(json.dumps(first)))
        self.assertEqual(sum(total(first).values()), sum(total(again).values()))
        self.assertGreater(sum(total(first).values()), 0)
        _, old = reach(self.floods(), self.SITES, json.loads(json.dumps(first)), now=NOW + 20 * 86400)
        self.assertFalse(old["days"].keys() & first["days"].keys())


class TestScenario(unittest.TestCase):
    """The synthetic mesh with repeater D dead for 8 hours, analysed every hour as in production."""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        store = SC.make_store(os.path.join(folder.name, "m.db"), dead_from=SC.T_END - 8 * HOUR, dead_node="D")
        cls.addClassCleanup(store.close)
        for k in range(9, -1, -1):
            cls.an = Analyzer(store, SC.cfg(), now=SC.T_END - k * HOUR)
            cls.report = cls.an.run()
            persist(store, cls.an, cls.report)

    def test_the_outage_and_whom_it_cut_off(self):
        s = self.report["incidents"]
        (x,) = s["items"]
        self.assertEqual((x["pk"], x["end"], x["area"], x["cause"], s["counts"]["open"]), (SC.PK["D"], None, "be-bru", {"code": "unknown"}, 1))
        self.assertAlmostEqual(x["last"], SC.T_END - 8 * HOUR, delta=900)
        self.assertLess(x["last"], x["start"])
        self.assertEqual(x["impact"]["cut"], sorted(SC.PK[k] for k in "ABC"))
        self.assertEqual(s["groups"], [])
        self.assertIn("incidents", self.report["meta"]["timings"])
        self.assertLessEqual({"incidents", "bottlenecks", "hours", "area_reach"}, SECTIONS.keys())
        for key in ("incidents", "bottlenecks", "hours", "area_reach"):
            json.dumps(self.report[key], allow_nan=False)

    def test_hours_line_up_with_the_history(self):
        h, t = self.report["hours"], self.report["traffic"]
        for key in ("packets", "relays", "airtime_s", "out", "known", "started"):
            self.assertEqual(len(h[key]), H.HOURS, key)
        self.assertEqual(h["t0"] // 3600 + 167, int(self.report["meta"]["generated"] // 3600))
        self.assertIsNone(h["packets"][-1])                              # this hour is not over
        self.assertIsNone(h["packets"][0])                               # nothing collected: unknown, not zero
        self.assertIsNone(h["out"][0])
        self.assertGreater(h["packets"][-3], 0)
        self.assertEqual(sum(h["started"]), 1)
        self.assertEqual(h["out"][-2], 1)
        self.assertEqual(self.an.history_file["nodes"][SC.PK["D"]]["hours"][-2] in "LD", True)
        self.assertEqual(t["hours"][-1], h["t0"] + 167 * 3600)

    def test_heat_of_every_province(self):
        t = self.report["traffic"]
        self.assertEqual(sorted(t["heat"]), ["be-bru", "be-vbr"])
        bru, vbr = t["heat"]["be-bru"], t["heat"]["be-vbr"]
        self.assertTrue(all(len(v[k]) == len(t["hours"]) for v in (bru, vbr) for k in ("relays", "usual", "seen")))
        self.assertEqual((bru["repeaters"], bru["few"], vbr["few"]), (7, False, True))
        self.assertIsNone(bru["relays"][-1])
        self.assertLess(bru["relays"][-3], bru["relays"][5])             # D's silence shows
        self.assertIsNone(bru["usual"][-2])                              # one day known: nothing usual yet
        self.assertEqual(bru["seen"][-2], 1.0)

    def test_bottlenecks(self):
        b = self.report["bottlenecks"]
        self.assertEqual({x["pk"]: x["cut"] for x in b["single"]}, {pk: v for pk, v in self.report["resilience"]["impact"].items()})
        self.assertEqual(b["channel"]["measured_at"], len(self.an.channel))
        self.assertEqual(len(b["by_hour"]), 24)
        self.assertEqual(b["worst_hours"][0]["airtime_s"], max(v for v in self.report["hours"]["airtime_s"] if v))
        self.assertTrue(all(0 < a["load"] < 1 and a["peak"]["ratio"] >= 1 for a in b["channel"]["areas"].values()))
        nodes = {"a": node("a", duty_24h=0.09), "b": node("b", duty_24h=0.04, relays_24h=30), "c": node("c", duty_24h=0.01)}
        report = {**self.report, "resilience": {"impact": {"b": ["c"]}}}
        busy = IN.bottlenecks(analyzer(), report, nodes)["busy"]
        self.assertEqual([(x["pk"], x["high"], x["single"], x["share"]) for x in busy], [("a", True, False, 0.2), ("b", False, True, 0.6)])

    def test_api(self):
        class Snap:
            read = staticmethod(lambda: self.report)
        got = incidents_data(Snap, {"open": True, "area": "be-bru"})["data"]
        self.assertEqual((got["total"], got["items"][0]["name"]), (1, "BE-BRU-D"))
        self.assertEqual(incidents_data(Snap, {"open": False})["data"]["total"], 0)
        self.assertEqual(incidents_data(Snap, {"area": "be-wal"})["data"]["total"], 0)
        for bad in ({"area": "zz"}, {"q": "x"}, {"limit": 0}):
            with self.assertRaises(APIError):
                incidents_data(Snap, bad)


if __name__ == "__main__":
    unittest.main()
