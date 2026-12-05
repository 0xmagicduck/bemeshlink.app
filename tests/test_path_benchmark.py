import contextlib
import io
import json
import math
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from meshinsight.cli import main
from meshinsight.path_benchmark import MODELS, Result, _metrics
from meshinsight.path_benchmark_data import label_from_row, listening_at, read_listening, utc_day
from meshinsight.path_ranking import RankedPath, ReceptionModel, observer_state, rank_path
from meshinsight.resolve import Resolver
from meshinsight.store import Store
from tests.test_resolve import at, brute, node

KEYS = tuple(prefix + "0" * 60 for prefix in ("a101", "a102", "b201", "b202", "c301", "c302"))
RADIO = "869.618,62.5,8,8"
CAL = utc_day("2026-01-03")
TEST = utc_day("2026-01-04")
AS_OF = CAL - 60


def command(*args):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        main([str(a) for a in args])
    return json.loads(out.getvalue())


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


class TestPathRanking(unittest.TestCase):
    def test_reference_top_three_match_exhaustive_max_projection(self):
        parents = [-1, 0, 0, 1, -1]
        prefixes = ["a1", "b2", "c3", "c3", "a1"]
        anchors = {2: [at(24, 2)], 3: [at(-8, 4)]}
        heard = {0: {KEYS[3]}}
        origin = KEYS[1]
        resolver = Resolver({pk: node(pk, x, y) for pk, (x, y) in
                             zip(KEYS, ((5, 6), (-9, 4), (7, 0), (12, 4), (4, 3), (18, 8)))},
                            memory={(KEYS[0], KEYS[2]): 8})
        job = "tree", parents, prefixes, anchors, None, origin, {}, heard
        states, joint = brute(resolver, parents, prefixes, anchors, exclude=origin, origin=origin, heard=heard)
        route = [0, 1, 3]
        projected = {}
        for assignment, probability in joint.items():
            path = tuple(assignment[i] for i in route)
            projected[path] = max(probability, projected.get(path, 0))
        best = sorted(projected, key=lambda p: (-projected[p], p))[:3]
        ranked, shared = rank_path(resolver, job, 3)
        all_ranked, all_states = rank_path(resolver, job, 3, enumerate_up_to=len(projected))
        self.assertEqual(all_states, shared)
        self.assertEqual(all_ranked[:3], ranked)
        self.assertEqual({path.relays for path in all_ranked}, {tuple(states[i][j] for i, j in zip(route, p))
                                                             for p in projected})
        self.assertEqual(shared, [states[i] for i in route])
        self.assertEqual([p.relays for p in ranked], [tuple(states[i][j] for i, j in zip(route, p)) for p in best])
        for rank, assignment in zip(ranked, best):
            self.assertAlmostEqual(rank.score - ranked[0].score, math.log(projected[assignment] / projected[best[0]]))
        production = resolver.solve(parents, prefixes, anchors, exclude=origin, origin=origin, heard=heard)
        self.assertEqual(ranked[0].relays, tuple(production.map[i] for i in route))

    def test_only_confirmed_listening_counts_as_negative_rf_evidence(self):
        class Located:
            floor = -10

            def loc_of(self, key):
                return at(0 if key == KEYS[0] else 1, 0)

        model = ReceptionModel(Located(), {}, None)
        job = "tree", [-1], ["a1"], {}, None, None, {("a1",): 0}, {}
        p = {"obs": []}
        self.assertEqual(observer_state(True, "offline"), "heard")
        for window, expected in ((None, "unknown"), ("offline", "offline"), ("online", "online_silent")):
            self.assertEqual(observer_state(False, window), expected)
        score = lambda availability: model.for_packet(p, job, availability).at(0, KEYS[0])
        self.assertEqual(score({}), 0)
        self.assertEqual(score({"rx": "offline"}), 0)
        self.assertLess(score({"rx": "online"}), 0)

    def test_calibrated_abstention_weights_each_packet_equally(self):
        first = make_label("0" * 16, "keep", TEST)
        other = make_label("1" * 16, "keep", TEST)
        paths = {m: [RankedPath(first.relays, 2), RankedPath((None,), 0)] for m in MODELS}
        results = [Result(first, True, paths), Result(first, False, {m: [] for m in MODELS}),
                   Result(other, True, paths)]
        calibrations = {m: {"bins": {3: 0.75}} for m in MODELS}
        metrics = _metrics(results, calibrations, threshold=0.8)
        self.assertEqual(metrics["candidate_recall"], 0.75)
        for m in MODELS:
            out = metrics["models"][m]
            self.assertEqual(out["top_1"], 0.75)
            self.assertEqual(out["decision"]["coverage"], 0)
            self.assertIsNone(out["decision"]["error_rate"])
            self.assertEqual(out["risk_coverage"][0]["coverage"], 0.75)
            self.assertEqual(out["risk_coverage"][0]["packets_with_answer_share"], 1)


def label_row(h, observer, ts, verified=None):
    return {"packet_hash": h, "observer": observer, "received_at": ts, "prefixes": ["a1", "b2"],
            "relays": [KEYS[0], KEYS[2]], "verified_at": ts + 1 if verified is None else verified,
            "evidence": {"method": "relay_tx_capture", "reference": "controlled test fixture"}}


def make_label(h, observer, ts):
    return label_from_row(label_row(h, observer, ts))


class TestBenchmarkCommand(unittest.TestCase):
    def test_simulation_is_seeded_and_has_separate_heldout_and_later_tests(self):
        report = command("path-benchmark", "--synthetic", "--predictions")
        self.assertEqual(report, command("path-benchmark", "--synthetic", "--predictions"))
        self.assertEqual(report["dataset"], "synthetic")
        self.assertEqual(report["lots"]["test"]["packets"], 160)
        self.assertEqual(len(report["temporal"]["test_by_utc_day"]), 2)
        self.assertEqual(report["held_out"]["excluded_observers"], ["north"])
        self.assertLess(report["held_out"]["test"]["candidate_recall"], report["temporal"]["test"]["candidate_recall"])
        self.assertTrue(all(c["status"] == "fitted" for c in report["held_out"]["calibration"].values()))
        first = report["temporal"]["predictions"][0]["models"]["resolver_2_6"]
        self.assertEqual(len(first["top_3"]), 3)

    def test_real_format_replay_has_no_time_leak_and_keeps_masked_packets_in_denominator(self):
        with tempfile.TemporaryDirectory() as folder:
            history_path, archive_path, labels = (Path(folder) / name for name in ("history.db", "archive.db", "labels.jsonl"))
            history = Store(history_path)
            for pk in KEYS:
                history.seed_node(pk, pk[:4], 2, 50.85, 4.35, AS_OF - 200, "independent-directory")

            def record(store, i, observer, t):
                raw = f"01{2:02x}a1b2{i:08x}"
                store.ingest(raw, observer, t, 3, -102, "test", radio=RADIO, direction="rx")
                return store.conn.execute("SELECT hash FROM packets WHERE raw_hex = ?", (raw,)).fetchone()[0]

            record(history, 1, "keep", AS_OF - 100)
            history.close()
            archive = Store(archive_path)
            old = record(archive, 1, "keep", TEST + 5)
            timely = record(archive, 2, "keep", CAL + 100)
            late = record(archive, 3, "keep", CAL + 101)
            crossing = record(archive, 4, "keep", TEST - 1)
            record(archive, 4, "hidden", TEST + 1)
            disappears = record(archive, 5, "hidden", TEST + 10)
            stays = record(archive, 6, "hidden", TEST + 12)
            record(archive, 6, "keep", TEST + 13)
            archive.close()

            unavailable = command("--db", archive_path, "path-benchmark")
            self.assertEqual(unavailable["status"], "no_verified_labels")
            self.assertNotIn("temporal", unavailable)
            rows = [label_row(old, "keep", TEST + 5), label_row(timely, "keep", CAL + 100),
                    label_row(late, "keep", CAL + 101, TEST + 1), label_row(crossing, "keep", TEST - 1),
                    label_row(crossing, "hidden", TEST + 1), label_row(disappears, "hidden", TEST + 10),
                    label_row(stays, "hidden", TEST + 12), label_row(stays, "keep", TEST + 13)]
            labels.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            args = ("--db", archive_path, "path-benchmark", "--history-db", history_path, "--history-as-of", iso(AS_OF),
                    "--calibration-from", "2026-01-03", "--test-from", "2026-01-04", "--holdout", "hidden",
                    "--labels", labels, "--predictions")
            before = archive_path.read_bytes()
            report = command(*args)
            self.assertEqual(archive_path.read_bytes(), before)
            self.assertEqual(report["rejected_paths"], {"crosses_cutoff": 2, "late_calibration_label": 1, "seen_in_history": 1})
            self.assertEqual(report["lots"]["test"], {"packets": 2, "paths": 3})
            self.assertEqual(report["temporal"]["test"]["candidate_recall"], 1)
            self.assertEqual(report["held_out"]["test"]["candidate_recall"], 0.5)
            masked = next(p for p in report["held_out"]["predictions"] if p["packet_hash"] == disappears)
            self.assertEqual(masked["models"]["resolver_2_6"],
                             {"confidence_top_1": None, "status": "indeterminate", "top_3": []})
            self.assertEqual(report["held_out"]["calibration"]["resolver_2_6"]["status"], "insufficient_labels")
            with self.assertRaisesRegex(SystemExit, "history snapshot contains receptions"):
                command(*args[:6], iso(AS_OF - 100), *args[7:])

    def test_import_rejects_resolver_truth_and_checks_exhaustive_intervals(self):
        bad = label_row("0" * 16, "keep", TEST)
        bad["evidence"]["method"] = "resolver_2_6"
        with self.assertRaisesRegex(ValueError, "independent relay capture"):
            label_from_row(bad)
        bad = label_row("0" * 16, "keep", TEST)
        bad["relays"] = bad["relays"][::-1]
        with self.assertRaisesRegex(ValueError, "corresponding"):
            label_from_row(bad)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "listening.jsonl"
            windows = [{"observer": oid, "state": state, "complete": full, "radio": preset,
                        "start": TEST - 10, "end": TEST + 10}
                       for oid, state, full, preset in (("complete", "online", True, RADIO),
                                                        ("sampled", "online", False, RADIO),
                                                        ("off_band", "online", True, "868,62.5,8,8"),
                                                        ("offline", "offline", False, None))]
            path.write_text("".join(json.dumps(row) + "\n" for row in windows), encoding="utf-8")
            result = listening_at(read_listening(path), TEST - 5, TEST + 5, (869.618, 62.5, 8, 8))
            self.assertEqual(result, {"complete": "online", "offline": "offline"})
