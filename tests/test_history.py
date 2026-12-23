"""Availability history: collector holes are not outages, micro-outages merge, an open incident has
no end, days and the heatmap follow local time across daylight saving, and the API serves it."""
import datetime as dt
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from meshinsight import history as H
from meshinsight.analysis import Analyzer
from meshinsight.api import APIError, Snapshot, history_data, openapi
from meshinsight.mcp import serve_stdio
from meshinsight.store import Store
from tests.test_scenarios import T_END, cfg, make_store

BXL = H.zone("Europe/Brussels")
STEP = 900.0


def local(y, m, d, h=0, minute=0):
    return dt.datetime(y, m, d, h, minute, tzinfo=BXL).timestamp()


class Runs:
    """A throwaway store with runs written the way persist() writes them."""

    def __init__(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.store = Store(self.path)

    def add(self, ts, statuses):
        c = self.store.conn
        rid = c.execute("INSERT INTO runs(ts, score) VALUES (?, 50)", (ts,)).lastrowid
        for pk, s in statuses.items():
            c.execute("INSERT INTO node_history VALUES (?,?,?,?,?,?,?,?)", (rid, pk, 0.9, 1, 10, 0, s, 0))
        c.commit()

    def series(self, start, statuses, step=STEP, pk="a"):
        for i, s in enumerate(statuses):
            self.add(start + i * step, {pk: s} if s else {})
        return start + len(statuses) * step

    def close(self):
        self.store.close()
        for p in (self.path, self.path + "-wal", self.path + "-shm"):
            if os.path.exists(p):
                os.remove(p)


def segs_of(statuses, start=0.0, step=STEP):
    times = [start + i * step for i in range(len(statuses))]
    return H.segments(times, list(statuses))


class TestRules(unittest.TestCase):
    def test_collector_holes_are_not_outages(self):
        times = [i * STEP for i in range(16)] + [i * STEP + 10 * 3600 for i in range(16)]   # 4 h, a 6 h hole, 4 h more
        segs = H.segments(times, ["up"] * 15 + ["down"] + ["up"] * 16)
        share, known = H.availability(segs, 0, times[-1])
        self.assertEqual(known, 2 * 15 * STEP + 3600)            # the hole counts neither way
        self.assertGreater(share, 0.85)                          # the down run before the hole counts 1 h at most
        self.assertAlmostEqual((1 - share) * known, 3600)

    def test_a_single_run_blip_is_not_an_incident(self):
        self.assertEqual(H.incidents(segs_of(["up"] * 5 + ["down"] + ["up"] * 5)), [])

    def test_micro_outages_merge_into_one_incident(self):
        inc = H.incidents(segs_of(["up"] * 4 + ["likely-down"] * 2 + ["up"] + ["down"] * 3 + ["up"] * 4))
        self.assertEqual(len(inc), 1)
        self.assertEqual(inc[0]["runs"], 5)
        self.assertEqual(inc[0]["worst"], "down")
        self.assertEqual(inc[0]["start"], 4 * STEP)
        self.assertEqual(inc[0]["end"], 10 * STEP)               # first run seen back

    def test_outages_far_apart_stay_separate(self):
        inc = H.incidents(segs_of(["down"] * 3 + ["up"] * 4 + ["down"] * 3 + ["up"]))
        self.assertEqual(len(inc), 2)

    def test_unknown_runs_do_not_break_an_incident(self):
        inc = H.incidents(segs_of(["up", "down", "idle", None, "down", "up"]))
        self.assertEqual(len(inc), 1)
        self.assertEqual(inc[0]["runs"], 2)

    def test_an_open_incident_has_no_end(self):
        inc = H.incidents(segs_of(["up"] * 3 + ["down"] * 4), now=7 * STEP)
        self.assertEqual(len(inc), 1)
        self.assertIsNone(inc[0]["end"])

    def test_hours_keep_the_longest_status(self):
        now = 1_800_000_000.0
        start = now - 4 * 3600
        segs = segs_of(["up"] * 8 + ["down"] * 7 + ["idle"], start=start)
        hours = H.hourly(segs, now, 24)
        self.assertEqual(len(hours), 24)
        self.assertEqual(hours[:19], "." * 19)
        self.assertEqual(hours[-3:-1], "DD")
        self.assertIn(hours[-4], "UD")


class TestLocalTime(unittest.TestCase):
    def check_night_outage(self, y, m, d):
        """Down every local night 00:00-06:00 for 21 days: heatmap hours 0-5 are 9, the rest 0."""
        start = local(y, m, d)
        times, status = [], []
        t = start
        while t < start + 21 * 86400:
            times.append(t)
            status.append("down" if dt.datetime.fromtimestamp(t, BXL).hour < 6 else "up")
            t += 1800
        segs = H.segments(times, status)
        heat = H.heatmap(segs, times[-1], 21, BXL)
        for day in range(7):
            row = heat[day * 24:(day + 1) * 24]
            self.assertEqual(row[:6], "999999", (y, m, day, row))
            self.assertEqual(row[6:], "0" * 18, (y, m, day, row))
        days = H.daily(segs, times[-1], 7, BXL)
        self.assertTrue(all(abs(v - 0.75) < 0.03 for v in days[:-1]), days)

    def test_winter(self):
        self.check_night_outage(2026, 1, 5)

    def test_summer(self):
        self.check_night_outage(2026, 7, 6)

    def test_days_cross_daylight_saving(self):
        edges = H.day_starts(local(2026, 3, 30, 12), 3, BXL)
        self.assertEqual([round(b - a) for a, b in zip(edges, edges[1:])], [86400, 82800, 86400])   # 29 March has 23 h


class TestBuild(unittest.TestCase):
    def setUp(self):
        self.runs = Runs()
        self.addCleanup(self.runs.close)

    def test_build_includes_the_run_being_analysed(self):
        now = local(2026, 11, 20, 12)
        start = now - 3 * 86400
        statuses = ["up"] * 200 + ["down"] * 8 + ["up"] * 80
        end = self.runs.series(start, statuses)
        out = H.build(self.runs.store.conn, {"a": "A", "b": "B"}, end, current={"a": "down", "b": "up"})
        a = out["report"]["a"]
        self.assertGreater(a["up7"], 0.9)
        self.assertEqual(a["incidents30"], 1)                   # down in this run only: not an incident yet
        self.assertEqual(len(a["days7"]), 7)
        f = out["file"]["nodes"]["a"]
        self.assertEqual(a["known7_h"], 72)
        self.assertEqual(a["known7_h"], f["known7_h"])
        self.assertEqual(len(f["days"]), H.DAYS)
        self.assertEqual(len(f["hours"]), H.HOURS)
        self.assertEqual(len(f["heatmap"]), 168)
        self.assertIsNotNone(f["incidents"][0]["end"])
        self.assertIsNone(out["report"]["b"]["up7"])            # one run: not enough known time
        gone = H.build(self.runs.store.conn, {"a": "A"}, end, current={"a": "retired"})["uptime"]
        self.assertIsNone(gone["mean_up7"])                      # retired now: left out of the mean
        self.assertEqual(gone["measured"], 0)
        u = out["uptime"]
        self.assertEqual(u["incidents_7d"], 1)
        self.assertAlmostEqual(u["mttr_h"], 2.0, places=1)
        self.assertGreater(u["mtbf_h"], 50)
        self.assertGreater(u["coverage_7d"], 0.4)
        self.assertEqual(u["tz"], "Europe/Brussels")
        json.dumps(out, allow_nan=False)


class TestEvidence(unittest.TestCase):
    """What the packets say wins over what a status claimed: an outage starts at the last sign of
    life, ends at the next one, and only a repeater whose silence shows within a day is measured."""

    def setUp(self):
        self.runs = Runs()
        self.addCleanup(self.runs.close)
        self.now = local(2026, 11, 20, 12)
        self.start = self.now - 4 * 86400

    def heard(self, *spans, pk="a"):
        """Network hours all along, and the repeater heard in the hours of ``spans`` (from, to, in hours)."""
        c, first = self.runs.store.conn, int(self.start // 3600)
        c.executemany("INSERT INTO hourly VALUES (?,'network','packets',9)", [(first + h,) for h in range(96)])
        c.executemany("INSERT INTO hourly VALUES (?,?,'events',?)",
                      [(first + h, pk, float(any(a <= h < b for a, b in spans))) for h in range(96)])

    def build(self, statuses, **kw):
        end = self.runs.series(self.start, statuses)
        return H.build(self.runs.store.conn, {"a": "A"}, end, current={"a": statuses[-1] or "up"}, **kw)

    def test_an_outage_counts_from_the_last_sign_of_life(self):
        self.heard((0, 40), (60, 96))                                     # silent for 20 h, declared after 10
        out = self.build(["up"] * 200 + ["down"] * 40 + ["up"] * 144, detect={"a": 12.0})
        (i,) = out["file"]["nodes"]["a"]["incidents"]
        self.assertEqual((i["start"], i["last"]), (self.start + 50 * 3600, self.start + 40 * 3600))
        self.assertAlmostEqual(out["report"]["a"]["up7"], 1 - 20 / 96, places=2)
        self.assertAlmostEqual(out["uptime"]["mttr_h"], 20.0, places=1)
        self.assertEqual((out["uptime"]["mttr_median_h"], out["uptime"]["open"]), (20.0, 0))

    def test_the_median_repair_counts_the_outages_still_open(self):
        self.assertEqual(H.median_repair([(2, True), (4, True), (9, True)]), 4)
        self.assertEqual(H.median_repair([(2, True), (4, True), (9, True), (50, False), (60, False)]), 9)      # not 4
        self.assertEqual(H.median_repair([(1, False), (2, True), (5, True)]), 2)       # one younger than any repair says little
        self.assertIsNone(H.median_repair([(2, True), (50, False), (60, False)]))
        self.assertIsNone(H.median_repair([]))
        self.heard((0, 40))
        up = self.build(["up"] * 200 + ["down"] * 184, detect={"a": 12.0})["uptime"]
        self.assertEqual((up["incidents_7d"], up["open"], up["mttr_h"], up["mttr_median_h"]), (1, 1, None, None))

    def test_no_backdating_over_hours_nobody_listened(self):
        self.heard((0, 40), (60, 96))
        self.runs.store.conn.execute("DELETE FROM hourly WHERE hour = ?", (int(self.start // 3600) + 45,))
        out = self.build(["up"] * 200 + ["down"] * 40 + ["up"] * 144, detect={"a": 12.0})
        self.assertAlmostEqual(out["report"]["a"]["up7"], 1 - 10 / 96, places=2)

    def test_a_status_back_up_without_a_packet_ends_nothing(self):
        self.heard((0, 40), (80, 96))
        out = self.build(["up"] * 200 + ["down"] * 40 + ["up"] * 40 + ["down"] * 40 + ["up"] * 64, detect={"a": 12.0})
        (i,) = out["file"]["nodes"]["a"]["incidents"]
        self.assertEqual((i["start"], i["end"]), (self.start + 50 * 3600, self.start + 80 * 3600))

    def test_an_advert_ends_an_outage_too(self):
        """Adverts are no hourly event: a repeater back up for hours on its advert alone kept an
        outage open beside its status."""
        self.heard((0, 40))
        statuses = ["up"] * 200 + ["down"] * 80 + ["up"] * 104
        back = self.start + 69.5 * 3600                                   # between the last down run and the first up one
        (i,) = self.build(statuses, last={"a": back})["file"]["nodes"]["a"]["incidents"]
        self.assertEqual((i["start"], i["end"]), (self.start + 50 * 3600, self.start + 70 * 3600))
        (i,) = self.build(statuses, last={"a": self.start + 40 * 3600})["file"]["nodes"]["a"]["incidents"]
        self.assertIsNone(i["end"])                                       # nothing heard since: still open

    def test_a_repeater_heard_too_rarely_is_not_measured(self):
        self.heard((0, 96))
        out = self.build(["up"] * 200 + ["down"] * 40 + ["up"] * 144, detect={"a": 60.0})
        self.assertFalse(out["report"]["a"]["measurable"])
        self.assertEqual([out["uptime"][k] for k in ("measured", "too_rare", "incidents_7d", "mean_up7")], [0, 1, 0, None])

    def test_leaving_service_neither_repairs_nor_prolongs_an_outage(self):
        self.assertIsNone(H.state("retired"))

    def test_changes_of_rule_are_marked(self):
        end = self.runs.series(self.start, ["up"] * 384)
        self.runs.store.conn.execute("UPDATE runs SET summary_json='{\"liveness\":%d}' WHERE ts >= ?" % H.RULES, (self.now - 86400,))
        out = H.build(self.runs.store.conn, {"a": "A"}, end, current={"a": "up"})
        self.assertEqual(out["uptime"]["breaks"], [round(self.now - 86400)])
        self.assertEqual(out["uptime"]["rules"]["version"], H.RULES)


class TestHistoryAccess(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        report = {"meta": {"generated": 10, "computed_at": 11}, "nodes": [{"pk": "a1", "name": "Moris", "status": "up"}]}
        (self.dir / "report.json").write_text(json.dumps(report), encoding="utf-8")
        hist = {"generated": 10, "since": 1, "day0": "2026-11-01", "tz": "Europe/Brussels",
                "nodes": {"a1": {"days": [1.0], "hours": "U", "heatmap": "0", "incidents": [], "up7": 1.0, "up30": 1.0}}}
        (self.dir / "history.json").write_text(json.dumps(hist), encoding="utf-8")
        self.snapshot = Snapshot(self.dir / "report.json")

    def test_api_and_mcp(self):
        self.assertIn("/api/v1/history/{id}", openapi()["paths"])
        data = history_data(self.snapshot, "a1")["data"]
        self.assertEqual((data["name"], data["up7"], data["day0"]), ("Moris", 1.0, "2026-11-01"))
        for pk, params in (("zz", None), ("a1", {"limit": "1"})):
            with self.assertRaises(APIError):
                history_data(self.snapshot, pk, params)
        req = [{"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
               {"id": 2, "method": "tools/call", "params": {"name": "get_node_history", "arguments": {"id": "a1"}}},
               {"id": 3, "method": "tools/call", "params": {"name": "get_node_history", "arguments": {"id": "missing"}}}]
        out = io.StringIO()
        serve_stdio(self.snapshot, io.StringIO("\n".join(json.dumps({"jsonrpc": "2.0", **r}) for r in req) + "\n"), out)
        replies = {r["id"]: r["result"] for r in map(json.loads, out.getvalue().splitlines())}
        self.assertEqual(replies[2]["structuredContent"]["data"]["pk"], "a1")
        self.assertTrue(replies[3]["isError"])
        (self.dir / "history.json").unlink()
        with self.assertRaises(APIError) as caught:
            history_data(self.snapshot, "a1")
        self.assertEqual(caught.exception.status, 404)


class TestReportHistory(unittest.TestCase):
    def test_report_fields(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        store = make_store(path)
        try:
            an = Analyzer(store, cfg(), now=T_END)
            rep = an.run()
        finally:
            store.close()
            for p in (path, path + "-wal", path + "-shm"):
                if os.path.exists(p):
                    os.remove(p)
        region = [n for n in rep["nodes"] if n["region"]]
        self.assertTrue(region and all({"up7", "up30", "incidents30", "days7"} <= n.keys() for n in region))
        self.assertIn("history", rep["meta"]["timings"])
        self.assertEqual(set(an.history_file["nodes"]), {n["pk"] for n in region})
        self.assertEqual(rep["uptime"]["tz"], "Europe/Brussels")
        json.dumps(an.history_file, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
