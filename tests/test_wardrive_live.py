"""The browser wardriving client (frontend/src/lib/logic/wardrive-live.js) against a simulated companion radio,
then its uploads through the server's public door. Needs Node.js; skipped without it."""

import json
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from meshinsight import wardrive as WD

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "Node.js is not installed")
class TestWardriveLive(unittest.TestCase):
    def test_session_reaches_the_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            items_path = Path(tmp) / "items.json"
            run = subprocess.run([NODE, str(ROOT / "tests/js/wardrive_live.mjs"), str(ROOT / "frontend/src/lib/logic/wardrive-live.js"), str(items_path)],
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            items = json.loads(items_path.read_text())
            store = WD.WardriveStore(Path(tmp) / "w.db")
            self.addCleanup(store.close)
            w = WD.Wardrive(store, {}, {"code": "BRU", "lat": 50.85, "lon": 4.35, "radius_km": 200}, public_keys=["brumesh"])
            status, body, _ = w.custom("brumesh", {"data": items}, time.time())
            self.assertEqual((status, body["accepted"], body["rejected"]), (200, 3, 0))
            rows = store.conn.execute("SELECT type, ok, contributor, power_w, radio_freq FROM samples ORDER BY type DESC").fetchall()
            self.assertEqual([tuple(r) for r in rows][0], ("TX", 1, "brumesh", 0.158, "869.618"))
            hears = sorted(tuple(r) for r in store.conn.execute("SELECT kind, hop, snr FROM hears WHERE kind = 'echo'"))
            self.assertEqual(hears, [("echo", "4e", 10.5), ("echo", "77", -7.25)])


if __name__ == "__main__":
    unittest.main()
