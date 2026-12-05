import json
import tempfile
import unittest
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from meshinsight.config import load_config
from meshinsight.path_benchmark import _fit, synthetic_inputs
from meshinsight.path_benchmark_data import ListeningInterval, fingerprint, read_labels
from meshinsight.path_rank_experiment import Replay, Split, train
from meshinsight.path_rank_features import FEATURES, PacketPaths
from meshinsight.path_rank_model import BASELINE, Example, calibrate, error_at_coverage, informative, rank, sample_size
from meshinsight.path_ranking import RankedPath
from meshinsight.store import Store
from tests.test_path_benchmark import KEYS, RADIO, command, iso, label_row


class TestExperimentalPathRanker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cfg = load_config(None)
        history, directory, as_of, packets, labels, listening, start, test = synthetic_inputs(cfg, 26)
        split = Split(start, start + 30 * 60, start + 52 * 60, test)
        cls.replay = Replay(history, directory, as_of, packets, labels, listening, frozenset({"north"}), set(),
                            split, {"dataset": "synthetic"}, cfg, None)
        cls.context = _fit(history, directory, cfg, as_of, frozenset(), None)

    def test_candidate_rows_are_shared_and_late_evidence_cannot_change_them(self):
        packet = deepcopy(self.replay.packets["00000000000000a0"])
        resolver, model, preset, _ = self.context
        t = packet["rows"][0]["ts"]
        prefixes = ("aa", "bb")
        intervals = {
            "spare": [ListeningInterval(t - 10, t + 10, "offline", None, False)],
            "silent": [ListeningInterval(t - 10, t + 10, "online", preset, True)],
            "sample_only": [ListeningInterval(t - 10, t + 10, "online", preset, False)],
        }
        packet["rows"][2]["snr"] = None
        first = PacketPaths(packet, resolver, model, preset, intervals)
        candidates = first.candidates(prefixes)
        self.assertEqual(len(candidates.rows), candidates.size)
        self.assertEqual(first.candidates(prefixes, features=False).paths, candidates.paths[:3])
        self.assertIn((None, None), {path.relays for path in candidates.paths})
        data = dict(zip(FEATURES, candidates.rows[0]))
        self.assertEqual((data["offline"], data["online_silent"]), (2, 2))
        self.assertGreater(data["unknown"], 0)
        self.assertEqual(data["snr_missing"], 1)
        self.assertEqual(data["rssi_missing"], 0)
        self.assertEqual(data["hop_terrain_db_count"], 0)
        self.assertIsNone(data["hop_terrain_db_mean"])
        self.assertTrue(all(x is None or type(x) in (float, int) for row in candidates.rows for x in row))
        self.assertEqual(data["score_2_6"], candidates.paths[0].score)

        packet["rows"].append({**packet["rows"][-1], "observer": "seen-later", "path": "aa,bb,cc", "ts": t + 31})
        intervals["reported-later"] = [ListeningInterval(t - 10, t + 10, "online", preset, True, t + 31)]
        intervals["installed-later"] = [ListeningInterval(t + 31, t + 60, "offline", None, False)]
        second = PacketPaths(packet, resolver, model, preset, intervals)
        self.assertEqual(first.targets, second.targets)
        self.assertEqual(candidates, second.candidates(prefixes))

    def test_missing_truth_and_oversized_spaces_never_supply_negative_only_queries(self):
        h = "00000000000000ab"  # the verified second relay is absent in this synthetic packet
        resolver, model, preset, _ = self.context
        label = self.replay.labels[h][0]
        view = PacketPaths(self.replay.packets[h], resolver, model, preset, self.replay.listening)
        missing = Example(h, label.prefixes, label.relays, view.candidates(label.prefixes), False)
        self.assertIsNone(missing.positive)
        self.assertEqual(informative([missing]), [])
        self.assertEqual(sample_size([missing])["generation_failures"], 1)
        with patch("meshinsight.path_rank_features.MAX_CANDIDATES", 3):
            limited = view.candidates(label.prefixes)
        self.assertEqual(limited.paths, missing.candidates.paths[:3])
        self.assertEqual(limited.size, missing.candidates.size)
        self.assertIsNone(limited.rows)
        self.assertEqual(rank(limited, object()), limited.paths)

    def test_future_labels_and_copies_do_not_change_any_fitted_parameter(self):
        replay = self.replay
        original = train(replay, 0.2, Counter())
        test_hash = "00000000000000a0"
        changed = replace(replay, labels={**replay.labels, test_hash: [
            replace(replay.labels[test_hash][0], relays=("aa03" + "0" * 60, "bb03" + "0" * 60))
        ]}, packets={**replay.packets, test_hash: deepcopy(replay.packets[test_hash])})
        changed.packets[test_hash]["rows"][-1]["rssi"] = -10
        self.assertEqual(original, train(changed, 0.2, Counter()))
        for fold in ("temporal", "held_out"):
            self.assertIn("logistic", original["folds"][fold]["models"])
            self.assertEqual(original["folds"][fold]["boosted_trees_status"], "insufficient_verified_labels")

    def test_phase_rejects_late_verification_and_groups_crossing_a_cutoff(self):
        replay = self.replay
        label = replay.labels["000000000000003c"][0]
        packet = deepcopy(replay.packets[label.packet_hash])
        self.assertEqual(replay.split.phase(label, packet), "train")
        self.assertEqual(replay.split.phase(replace(label, verified_at=replay.split.tune), packet), "late_train_label")
        packet["rows"].append({**packet["rows"][-1], "ts": replay.split.tune - 3})
        self.assertEqual(replay.split.phase(label, packet), "crosses_cutoff")

    def test_held_out_receiver_never_contributes_to_reference_fit(self):
        replay = self.replay
        hidden = replay.holdouts
        reference, model, preset, counts = replay.fit_reference(hidden)
        perturbed = deepcopy(replay.history)
        for packet in perturbed.values():
            for copy in packet["rows"]:
                if copy["observer"] in hidden:
                    copy.update(snr=25, rssi=-50, path="cc")
        other_ref, other_model, other_preset, other_counts = replace(replay, history=perturbed).fit_reference(hidden)
        self.assertEqual((reference.edges, reference.prior.to_json(), model.profiles, preset, counts),
                         (other_ref.edges, other_ref.prior.to_json(), other_model.profiles, other_preset, other_counts))
        expanded = replay.with_unseen_observers((reference, model, preset, counts))
        self.assertIs(expanded[0], reference)
        self.assertIn("north", expanded[1].analyzer.observers)
        self.assertNotIn("north", expanded[1].profiles)

    def test_partial_and_conflicting_verifications_do_not_become_supervision(self):
        h = "000000000000003c"
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "labels.jsonl"
            path.write_text(json.dumps({**label_row(h, "centre", 1), "complete": False}) + "\n", encoding="utf-8")
            rejected = Counter()
            self.assertFalse(read_labels(path, rejected))
            self.assertEqual(rejected, {"partial_label": 1})
        original = self.replay.labels[h][0]
        other = replace(original, relays=("aa03" + "0" * 60, original.relays[1]))
        examples, rejected = self.replay.examples({h: [original, other]}, self.context)
        self.assertEqual(examples, [])
        self.assertEqual(rejected, {"ambiguous_verified_path": 1})
        examples, rejected = self.replay.examples({h: [original, original]}, self.context)
        self.assertEqual(len(examples), 1)
        self.assertEqual(rejected, {})

    def test_generation_failure_counts_as_calibration_error_and_ties_average_at_equal_coverage(self):
        h = "00000000000000a0"
        view = PacketPaths(self.replay.packets[h], *self.context[:3], self.replay.listening)
        candidates = view.candidates(("aa", "bb"))
        truth = candidates.paths[0].relays
        candidates.paths = [RankedPath(truth, 2), candidates.paths[1]]
        examples = [Example(str(i), ("aa", "bb"), truth if i < 30 else ("absent",), candidates, False)
                    for i in range(40)]
        cal = calibrate(examples, None, max_error=0.25)
        self.assertEqual(cal["incorrect_packets"], 10)
        self.assertEqual(cal["threshold"], 0.75)
        rows = [(1, True, True, 0.75, True), (1, False, False, 0.75, True)]
        self.assertEqual(error_at_coverage(rows, 0.25), 0.5)

    def test_cli_frozen_evaluation_default_fallback_and_experimental_abstention(self):
        with tempfile.TemporaryDirectory() as temp:
            artifact = Path(temp) / "model.json"
            base = ("path-ranker", "resolve", "--synthetic", "--packet", "00000000000000a0")
            default = command(*base)
            missing = command(*base, "--experimental", "--model", artifact)
            self.assertEqual(default["paths"][-1]["top_3"], missing["paths"][-1]["top_3"])
            self.assertEqual(missing["fallback_reason"], "model_missing")
            self.assertEqual(missing["paths"][-1]["model"], BASELINE)
            fit = command("path-ranker", "train", "--synthetic", "--model", artifact)
            self.assertEqual(fit["status"], "trained")
            digest_before = artifact.read_bytes()
            test = command("path-ranker", "evaluate", "--synthetic", "--model", artifact)
            self.assertEqual(test["test"]["temporal"]["packets"], 160)
            self.assertEqual(test["test"]["held_out_unseen"]["with_unseen_reception"]["packets"], 110)
            self.assertEqual(artifact.read_bytes(), digest_before)
            with self.assertRaisesRegex(SystemExit, "differs from the frozen"):
                command("path-ranker", "evaluate", "--synthetic", "--seed", 25, "--model", artifact)
            learned = command(*base, "--experimental", "--model", artifact)
            path = learned["paths"][-1]
            self.assertEqual(path["model"], "logistic")
            self.assertEqual(path["decision"], "indéterminé")
            self.assertEqual(len(path["top_3"]), 3)
            early = command(*base, "--experimental", "--model", artifact, "--at",
                            iso(learned["decision_at"] - 10))
            self.assertEqual(early["fallback_reason"], "window_incomplete")
            artifact.write_text("{", encoding="utf-8")
            incompatible = command(*base, "--experimental", "--model", artifact)
            self.assertEqual(incompatible["fallback_reason"], "model_incompatible")
            self.assertEqual(incompatible["paths"][-1]["top_3"], default["paths"][-1]["top_3"])

    def test_sqlite_replay_uses_separate_development_and_locked_test_labels(self):
        split = self.replay.split
        with tempfile.TemporaryDirectory() as temp:
            history_path, archive_path, dev_file, test_file, artifact = (
                Path(temp) / name for name in ("history.db", "archive.db", "dev.jsonl", "test.jsonl", "fit.json"))

            def record(store, i, observer, t):
                raw = f"0102a1b2{i:08x}"
                store.ingest(raw, observer, t, 3, -102, "test", radio=RADIO, direction="rx")
                return store.conn.execute("SELECT hash FROM packets WHERE raw_hex = ?", (raw,)).fetchone()[0]

            history = Store(history_path)
            for pk in KEYS:
                history.seed_node(pk, pk[:4], 2, 50.85, 4.35, split.start - 200, "independent-directory")
            record(history, 0, "keep", split.start - 100)
            history.close()
            archive = Store(archive_path)
            dev_rows = [label_row(record(archive, i, "keep", t + 60), "keep", t + 60)
                        for i, t in enumerate((split.start, split.tune, split.confidence), 1)]
            h = record(archive, 4, "hidden", split.test + 60)
            archive.close()
            dev_file.write_text("".join(json.dumps(row) + "\n" for row in dev_rows), encoding="utf-8")
            test_file.write_text(json.dumps(label_row(h, "hidden", split.test + 60)) + "\n", encoding="utf-8")
            flags = ("--history-db", history_path, "--history-as-of", iso(split.start - 60),
                     "--calibration-from", iso(split.start), "--validation-from", iso(split.tune),
                     "--confidence-from", iso(split.confidence), "--test-from", iso(split.test),
                     "--holdout", "hidden", "--model", artifact)
            prefix = ("--db", archive_path, "path-ranker")
            before = fingerprint(archive_path)
            fit = command(*prefix, "train", *flags, "--labels", dev_file, "--test-labels-sha256", fingerprint(test_file))
            self.assertEqual(fit["folds"]["temporal"]["counts"]["train"]["packets"], 1)
            result = command(*prefix, "evaluate", *flags, "--labels", test_file)
            self.assertEqual(result["test"]["held_out_masked"]["generation_failures"], 1)
            self.assertEqual(result["test"]["held_out_unseen"]["with_unseen_reception"]["packets"], 1)
            self.assertEqual(fingerprint(archive_path), before)
            test_file.write_text("", encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "differ from the frozen SHA-256"):
                command(*prefix, "evaluate", *flags, "--labels", test_file)
