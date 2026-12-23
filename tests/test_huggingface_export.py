import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from deploy.huggingface.export import export


class TestHuggingFaceExport(unittest.TestCase):
    def test_public_snapshots_are_content_addressed_and_deduplicated(self):
        report = {
            "meta": {"version": "2.40.0", "computed_at": 1760000000, "region": {
                "code": "be", "name": "Belgium", "lat": 50.5, "lon": 4.5,
            }},
            "validation": {"method": "prospective-frozen-grid", "ok": False, "overall": {"n": 0}},
            "coverage": {"grid": {"data": "yA==", "size": 1, "step_km": 1}},
            "wardrive": {"tx": {"n": 12}, "contributors": ["test-private"], "rows": ["test-private"]},
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "report.json"
            source.write_text(json.dumps(report), encoding="utf-8")
            first = export(source, root)
            self.assertEqual(export(source, root), first)
            report["meta"]["computed_at"] += 1
            source.write_text(json.dumps(report), encoding="utf-8")
            second = export(source, root)
            index = json.loads((root / "snapshots/index.json").read_bytes())
            self.assertEqual([entry["revision"] for entry in index], [second, first])
            data = (root / "snapshots" / f"{first}.json").read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), index[1]["sha256"])
            self.assertNotIn(b"test-private", data)
            self.assertEqual(json.loads(data)["coverage"]["grid"]["data"], "yA==")

    def test_snapshots_never_hold_a_node_key(self):
        key = "ab" * 32
        report = {
            "meta": {"version": "2.72.0", "computed_at": 1760000000, "region": {"code": "be"}},
            "validation": {"method": "prospective-frozen-grid"},
            "coverage": {"grid": {"data": "A" * 400}, "learned": {"ok": True, "te": {key: 1.5}, "trees": []}},
            "radio": {"model": {"tau": 3, "n_implausible": 1, "implausible": [{"tx": key, "rx": key}]}},
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "report.json"
            source.write_text(json.dumps(report), encoding="utf-8")
            data = (root / "snapshots" / f"{export(source, root)}.json").read_text(encoding="utf-8")
            self.assertNotIn(key, data)
            self.assertEqual(json.loads(data)["radio"]["model"], {"tau": 3, "n_implausible": 1})
            report["radio"]["model"]["effects"] = {key: 2}      # a field added one day: refused, not published
            source.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "public key"):
                export(source, root)
