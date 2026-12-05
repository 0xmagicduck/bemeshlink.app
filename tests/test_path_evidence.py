import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from meshinsight.decoder import decode
from meshinsight.path_benchmark_data import read_labels
from meshinsight.path_evidence import ON8AR, audit
from meshinsight.sources.corescope import CoreScopeSource
from tests.test_path_benchmark import command

RELAY_1 = "aa01" + "0" * 60
RELAY_2 = "bb02" + "0" * 60
RAW = "010012345678"
RADIO = "869.618,62.5,8,8"
BASE_TS = 1796460000


def observe(i, observer, offset, path, direction, radio=RADIO):
    return {"id": i, "observer_id": observer, "timestamp": BASE_TS + offset,
            "path_json": json.dumps(path), "direction": direction, "radio": radio}


def transmission(i, *events, raw=RAW):
    return {"id": i, "raw_hex": raw, "hash": decode(raw).hash,
            "observations": list(events), "observation_count": len(events)}


def two_hops():
    return [
        transmission(1, observe(10, RELAY_1, 0, [], "rx"), observe(11, RELAY_1, 1, ["aa"], "tx")),
        transmission(2, observe(12, RELAY_2, 1, ["aa"], "rx"), observe(13, RELAY_2, 2, ["aa", "bb"], "tx")),
        transmission(3, observe(14, "listener", 3, ["aa", "bb"], "rx")),
    ]


class TestOn8arPathEvidence(unittest.TestCase):
    def test_links_two_relay_tx_observations_and_exports_review_references(self):
        rows = two_hops()
        report = audit([rows[:1], rows[1:], rows[:1]], 5)
        self.assertEqual(report["counts"]["observations"], 5)
        self.assertEqual(report["counts"]["relay_tx_with_matching_rx"], 2)
        self.assertEqual(report["verified_paths"], 0)
        final = next(p for p in report["matched_for_review"] if p["observer"] == "listener")
        self.assertEqual([(h["relay"], h["rx"]["observation_id"], h["tx"]["observation_id"]) for h in final["hops"]],
                         [(RELAY_1, "10", "11"), (RELAY_2, "12", "13")])
        self.assertEqual(final["final_rx"]["observation_id"], "14")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "suggestion.jsonl"
            path.write_text(json.dumps(final) + "\n", encoding="utf-8")
            rejected = Counter()
            self.assertFalse(read_labels(path, rejected))
            self.assertEqual(rejected, {"partial_label": 1})

    def test_requires_direct_tx_report_even_with_unique_prefix_and_resolved_path(self):
        rows = two_hops()
        tx = rows[0]["observations"][1]
        tx.update(direction=None, resolved_path=[RELAY_1])
        report = audit([rows], 5)
        self.assertEqual(report["matched_for_review"], [])
        self.assertEqual(report["rx_outcomes"]["missing_relay_tx"], 2)
        self.assertEqual(report["counts"]["unknown_direction"], 1)

    def test_requires_relay_local_rx_before_tx_and_receiver_after_tx(self):
        rows = two_hops()
        rows[0]["observations"].pop(0)
        rows[2]["observations"][0]["timestamp"] = BASE_TS + 1
        report = audit([rows], 5)
        self.assertEqual(report["matched_for_review"], [])
        self.assertEqual(report["rx_outcomes"], {"missing_relay_rx": 1, "missing_relay_tx": 1})
        self.assertEqual(report["counts"]["incomplete_transmissions"], 1)

    def test_competing_tx_or_same_radio_unknown_stays_unmatched(self):
        rows = two_hops()
        second_relay = "aa03" + "1" * 60
        rows.append(transmission(4, observe(15, second_relay, 1, ["aa"], "tx")))
        report = audit([rows], 5)
        self.assertEqual(report["matched_for_review"], [])
        self.assertEqual(report["rx_outcomes"]["ambiguous_relay_tx"], 2)
        rows[-1]["observations"][0]["radio"] = "433.65,62.5,8,8"
        rows[0]["observations"][0]["radio"] = None
        report = audit([rows], 5)
        self.assertEqual(report["rx_outcomes"]["missing_radio_profile"], 2)
        self.assertEqual(report["matched_for_review"], [])

    def test_conflicting_observation_id_is_excluded(self):
        rows = two_hops()
        rows.append(transmission(4, observe(11, RELAY_2, 1, ["bb"], "tx")))
        report = audit([rows], 5)
        self.assertEqual(report["counts"]["conflicting_observations"], 1)
        self.assertEqual(report["matched_for_review"], [])

    def test_command_queries_ungrouped_on8ar_pages_or_replays_without_network(self):
        rows = two_hops()
        bounds = ("--since", "2026-12-05T05:30:00Z", "--until", "2026-12-05T06:00:00Z")
        with patch.object(CoreScopeSource, "_get", return_value={"packets": rows, "total": len(rows)}) as get:
            report = command("path-evidence", *bounds)
        self.assertEqual(report["api"], ON8AR)
        self.assertEqual(len(report["matched_for_review"]), 2)
        self.assertEqual(get.call_args.args[0], "/api/packets")
        self.assertEqual(get.call_args.args[1]["groupByHash"], "false")
        self.assertEqual(get.call_args.args[1]["expand"], "observations")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "page.json"
            path.write_text(json.dumps({"packets": rows}), encoding="utf-8")
            with patch.object(CoreScopeSource, "_get", side_effect=AssertionError("network used")):
                self.assertEqual(command("path-evidence", "--capture", path)["matched_for_review"],
                                 report["matched_for_review"])
