"""Watched repeaters: the dashboard decides locally which watched repeater just went
down (tests/js/watch.mjs runs watchTransitions of frontend/src/lib/logic/pwa.js against stub states)."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "Node.js is not installed")
class TestWatchJs(unittest.TestCase):
    def test_watch_transitions(self):
        with tempfile.TemporaryDirectory() as directory:
            errors = Path(directory) / "failures.txt"
            run = subprocess.run([NODE, str(ROOT / "tests/js/watch.mjs"),
                                  str(ROOT / "frontend/src/lib/logic/pwa.js"), str(errors)],
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertFalse(errors.exists(), errors.read_text() if errors.exists() else "")


if __name__ == "__main__":
    unittest.main()
