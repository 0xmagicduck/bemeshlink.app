import gzip
import json
from pathlib import Path
import tempfile
import unittest

from meshinsight.wardrive import WardriveStore
from meshinsight.wardrive_dataset import export


class WardriveDatasetTests(unittest.TestCase):
    def test_export_preserves_failure_and_groups_direct_discovery_replies_at_window_end(self):
        ts = 1796000000
        with tempfile.TemporaryDirectory() as work:
            db = Path(work) / "wardrive.db"
            out = Path(work) / "dataset.jsonl.gz"
            store = WardriveStore(db)
            point = {"lat": 50.85, "lon": 4.35, "contact": "ABCDEF12"}
            try:
                store.add([
                    {**point, "type": "TX", "timestamp": ts - 10, "heard_repeats": "None"},
                    {**point, "type": "TX", "timestamp": ts - 9, "heard_repeats": "AB(3.0)"},
                    {**point, "type": "RX", "timestamp": ts - 8, "heard_repeats": "AB(2.0)"},
                    {**point, "type": "DISC", "timestamp": ts - 6, "repeater_id": None},
                    {**point, "type": "DISC", "timestamp": ts, "repeater_id": "AB", "local_snr": 7},
                    {**point, "type": "DISC", "timestamp": ts + 1, "repeater_id": "CD", "local_snr": 8},
                    {**point, "type": "TX", "timestamp": ts + 1, "heard_repeats": "None"},
                ], contributor="private-name", via="custom", now=ts + 10)
            finally:
                store.close()

            summary = export(db, out, until=ts + 1)
            with gzip.open(out, "rt") as stream:
                records = [json.loads(line) for line in stream]
            self.assertEqual((summary["rows"], summary["answered"], summary["unanswered"]), (4, 2, 2))
            self.assertEqual([(r["type"], r["answered"]) for r in records],
                             [("TX", False), ("TX", True), ("DISC", False), ("DISC", True)])
            self.assertEqual([h["hop"] for h in records[-1]["hears"]], ["ab", "cd"])
            self.assertEqual(records[0]["hears"], [])
            self.assertEqual(len({r["spatial_fold"] for r in records}), 1)
            self.assertEqual(records[0]["schema_version"], 1)
            for record in records:
                self.assertTrue({"contributor", "contact", "session", "item_json"}.isdisjoint(record))
            self.assertEqual(out.stat().st_mode & 0o777, 0o600)

            compressed = out.read_bytes()
            export(db, out, until=ts + 1)
            self.assertEqual(out.read_bytes(), compressed)
            self.assertEqual(export(db, out, since=ts + 1, until=ts + 2)["rows"], 1)

    def test_refuses_to_replace_the_source_database(self):
        with tempfile.TemporaryDirectory() as work:
            db = Path(work) / "wardrive.db"
            WardriveStore(db).close()
            with self.assertRaisesRegex(ValueError, "must differ"):
                export(db, db)
