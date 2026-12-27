"""The channels page in headless Chromium, with invented messages: following, reloading and forgetting channels, what is
kept, what is sent, and screenshots (MESHINSIGHT_SCREENSHOTS). Opt-in: MESHINSIGHT_BROWSER_TESTS=1, with Chromium and
Node.js installed. It says nothing about Safari on an iPhone."""
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.request
from contextlib import closing
from pathlib import Path

from meshinsight import channels as CH, decoder
from meshinsight.api import Snapshot, serve
from meshinsight.config import load_config
from meshinsight.store import Store

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
CHROMIUM = next((shutil.which(n) for n in ("chromium", "chromium-browser", "google-chrome") if shutil.which(n)), None)
PUBLIC, PRIVATE, WRONG = "8b3387e9c5cdea6ac9e5edbaa115cd72", "00112233445566778899aabbccddeeff", "ffeeddccbbaa99887766554433221100"
SAID = [      # hours ago, channel, text
    (30, PUBLIC, "Station Alpha: Test d’hier, quelqu’un me reçoit ?"),
    (5, PUBLIC, "Station Alpha: Bonjour à tous depuis la colline"),
    (4.6, PUBLIC, "Bravo-2: Goeiemorgen, ik hoor je goed"),
    (4, PUBLIC, "Silent Sam: hidden author"),
    (3, PUBLIC, "Charlie ⛰️: Antenne remontée ce matin, le répéteur du plateau est de nouveau entendu dans toute la vallée, merci pour l’aide !"),
    (1, PUBLIC, "Mallory: <img src=x onerror=alert(1)> & <b>bold</b>"),
    (.2, PUBLIC, "Bravo-2: Tot straks"),
    (2, "#test", "Bravo-2: ping"), (1.9, "#test", "Station Alpha: pong"),
    (50, PRIVATE, "Alpha: rendez-vous samedi à 9 h"), (49, PRIVATE, "Bravo: ça marche"), (3, PRIVATE, "Alpha: parking nord"),
]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(os.environ.get("MESHINSIGHT_BROWSER_TESTS") == "1" and NODE and CHROMIUM, "set MESHINSIGHT_BROWSER_TESTS=1 with Chromium and Node.js")
class TestChannelsBrowser(unittest.TestCase):
    def test_the_whole_page(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        root, now = Path(folder.name), time.time()
        shots = Path(os.environ.get("MESHINSIGHT_SCREENSHOTS") or root)
        shots.mkdir(parents=True, exist_ok=True)
        Store(root / "mesh.db").close()
        asked = [{("name" if channel.startswith("#") else "key"): channel, "sent": int(now - hours * 3600), "text": text} for hours, channel, text in SAID]
        made = subprocess.run([NODE, str(ROOT / "tests/js/channel_packets.mjs")], input=json.dumps(asked), capture_output=True, text=True, check=True)
        with closing(sqlite3.connect(root / "mesh.db")) as db, db:
            db.executemany("INSERT INTO packets(hash, first_seen, payload_type, payload_len, raw_hex) VALUES (?, ?, 5, ?, ?)",
                           [(decoder.decode(raw).hash, now - hours * 3600, len(raw) // 2 - 2, raw) for (hours, _, _), raw in zip(SAID, json.loads(made.stdout))])
        cfg = load_config(None)
        cfg["channels"] = {"enabled": True, "days": 7.0, "hidden_names": ["silent sam"]}
        (root / "report.json").write_text(json.dumps({"meta": {"generated": 1, "computed_at": 1, "region": {"name": "B"}}}))
        port, debug = free_port(), free_port()
        channels = CH.Channels(root / "mesh.db", cfg)
        channels.limiter.rate = 10_000
        threading.Thread(target=serve, args=(Snapshot(root / "report.json"), "127.0.0.1", port), kwargs={"channels": channels}, daemon=True).start()
        browser = subprocess.Popen([CHROMIUM, "--headless=new", f"--remote-debugging-port={debug}", f"--user-data-dir={root / 'profile'}", "--no-first-run",
                                    "--no-default-browser-check", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(browser.wait)
        self.addCleanup(browser.kill)
        for _ in range(100):
            try:
                ws = json.load(urllib.request.urlopen(f"http://127.0.0.1:{debug}/json/version", timeout=1))["webSocketDebuggerUrl"]
                break
            except OSError:
                time.sleep(0.1)
        run = subprocess.run([NODE, str(ROOT / "tests/js/channels_browser.mjs"), ws, f"http://127.0.0.1:{port}", str(shots)],
                             input=json.dumps({"key": PRIVATE, "wrong": WRONG}), capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()
