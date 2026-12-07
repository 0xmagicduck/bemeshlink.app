"""The street scan page in headless Chromium (fake camera, simulated walk, phone viewport) against
the API and a fake bucket, then the worker. Opt-in: MESHINSIGHT_BROWSER_TESTS=1, with Chromium and
Node.js installed. A simulation: it says nothing about Safari on an iPhone or a real Android phone."""
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from meshinsight import scan as SC
from meshinsight import scanwork as SW
from meshinsight.api import Snapshot, serve

try:
    from tests.test_scan import REGION_CFG, FakeSpaces, cfg
except ImportError:                     # run from tests/ by discovery
    from test_scan import REGION_CFG, FakeSpaces, cfg

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
CHROMIUM = next((shutil.which(n) for n in ("chromium", "chromium-browser", "google-chrome") if shutil.which(n)), None)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(os.environ.get("MESHINSIGHT_BROWSER_TESTS") == "1" and NODE and CHROMIUM,
                     "set MESHINSIGHT_BROWSER_TESTS=1 with Chromium and Node.js")
class TestScanBrowser(unittest.TestCase):
    def run_device(self, device):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(d.name)
        shots = Path(os.environ.get("MESHINSIGHT_SCREENSHOTS") or root)
        shots.mkdir(parents=True, exist_ok=True)
        fake = FakeSpaces()
        self.addCleanup(fake.close)
        conf = cfg(temp_dir=str(root / "tmp"), min_usable=6, min_path_m=15.0)
        store = SC.ScanStore(root / "scan.db")
        self.addCleanup(store.close)
        scan = SC.StreetScan(store, fake.client(), conf, REGION_CFG)
        (root / "report.json").write_text(json.dumps({"meta": {"generated": 1, "computed_at": 1, "region": {"name": "B"}}}))
        port = free_port()
        threading.Thread(target=serve, args=(Snapshot(root / "report.json"), "127.0.0.1", port),
                         kwargs={"scan": scan}, daemon=True).start()
        debug = free_port()
        browser = subprocess.Popen([CHROMIUM, "--headless=new", f"--remote-debugging-port={debug}", f"--user-data-dir={root / 'profile'}",
                                    "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--no-first-run",
                                    "--no-default-browser-check", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(browser.wait)
        self.addCleanup(browser.kill)
        for _ in range(100):
            try:
                ws = json.load(urllib.request.urlopen(f"http://127.0.0.1:{debug}/json/version", timeout=1))["webSocketDebuggerUrl"]
                break
            except OSError:
                time.sleep(0.1)
        run = subprocess.run([NODE, str(ROOT / "tests/js/scan_browser.mjs"), ws, f"http://localhost:{port}/scan.html", str(shots), device],
                             capture_output=True, text=True, timeout=180)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        out = json.loads(run.stdout.strip().splitlines()[-1])
        (sid, state, images), = store.conn.execute("SELECT id, state, images FROM scans").fetchall()
        self.assertEqual(state, SC.QUEUED)
        self.assertEqual(images, out["taken"])
        self.assertGreaterEqual(images, 8)
        self.assertEqual(len([k for k in fake.objects if f"/{sid}/" in k]), images)
        puts = [e for e in fake.log if e[0] == "PUT"]
        self.assertTrue(all(why is None for _, _, why in puts), puts)
        self.assertTrue(any(e[0] == "OPTIONS" for e in fake.log))             # the CORS preflight went to the bucket
        w = SW.Worker(store, fake.client(), conf, log=lambda m: None, worker_id="browser")
        self.assertEqual(w.run_once(), sid)
        s = store.scan(sid)
        qc = json.loads(s["qc_json"])
        return out, s, qc

    def test_iphone_viewport(self):
        out, s, qc = self.run_device("iphone")
        self.assertIn(s["state"], (SC.DONE, SC.RESCAN))
        self.assertEqual(qc["rejected"].get("not-jpeg", 0), 0)

    def test_android_viewport(self):
        out, s, qc = self.run_device("android")
        self.assertIn(s["state"], (SC.DONE, SC.RESCAN))


if __name__ == "__main__":
    unittest.main()
