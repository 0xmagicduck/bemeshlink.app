"""The service worker (meshinsight/web/sw.js): what it answers from its copies and when, run under Node."""
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "Node.js is not installed")
class TestServiceWorker(unittest.TestCase):
    def test_service_worker(self):
        run = subprocess.run([NODE, str(ROOT / "tests/js/sw.mjs"), str(ROOT / "meshinsight/web/sw.js")],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()
