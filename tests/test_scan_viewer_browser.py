"""The private viewer in headless Chromium (software WebGL2), opt-in like test_scan_browser:
a synthetic street of Gaussian splats (red wall west, green wall east, grey ground) through the
real API, the fake bucket and presigned GETs; the screenshot must show both walls."""
import json
import os
import struct
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.request
import zlib
from pathlib import Path

from meshinsight import scan as SC
from meshinsight.api import Snapshot, serve
from tests.test_scan import REGION_CFG, FakeSpaces, cfg, jpeg, offset, ORIGIN
from tests.test_scan_browser import CHROMIUM, NODE, ROOT, free_port

TOKEN = "v" * 40


def splat_street():
    rows = []
    def add(x, y, z, rgb, s=0.35):
        rows.append(struct.pack("<3f3f4B4B", x, y, z, s, s, s, *rgb, 230, 255, 128, 128, 128))
    for k in range(80):
        y = k * 0.5
        for j in range(16):
            add(-6.0, y, j * 0.5, (220, 30, 30))      # west wall, red
            add(6.0, y, j * 0.5, (30, 200, 60))       # east wall, green
        for i in range(-11, 12):
            add(i * 0.5, y, 0.0, (128, 128, 128))     # ground
    return b"".join(rows)


def png_pixels(data):
    """RGB(A) pixels of a non-interlaced 8-bit PNG (Chromium screenshots)."""
    pos, chunks, w = 8, [], None
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h, depth, color = struct.unpack(">IIBB", body[:10])
            ch = {2: 3, 6: 4}[color]
        elif kind == b"IDAT":
            chunks.append(body)
        pos += 12 + n
    raw, stride, prev, out = zlib.decompress(b"".join(chunks)), w * ch, bytearray(w * ch), []
    for y in range(h):
        f, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for x in range(stride):
            a = line[x - ch] if x >= ch else 0
            b, c = prev[x], prev[x - ch] if x >= ch else 0
            if f == 1: line[x] = (line[x] + a) & 255
            elif f == 2: line[x] = (line[x] + b) & 255
            elif f == 3: line[x] = (line[x] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        out.append(bytes(line))
        prev = line
    return w, h, ch, out


@unittest.skipUnless(os.environ.get("MESHINSIGHT_BROWSER_TESTS") == "1" and NODE and CHROMIUM,
                     "set MESHINSIGHT_BROWSER_TESTS=1 with Chromium and Node.js")
class TestScanViewerBrowser(unittest.TestCase):
    def test_walk_through_a_synthetic_street(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(d.name)
        shots = Path(os.environ.get("MESHINSIGHT_SCREENSHOTS") or root)
        shots.mkdir(parents=True, exist_ok=True)
        fake = FakeSpaces()
        self.addCleanup(fake.close)
        conf = cfg(temp_dir=str(root / "tmp"))
        store = SC.ScanStore(root / "scan.db")
        self.addCleanup(store.close)
        scan = SC.StreetScan(store, fake.client(), conf, REGION_CFG)
        scan.admin_token = TOKEN
        # one processed walk: 11 captures every 4 m up the street, looking north
        sid = "S" * 22
        now = time.time()
        store.conn.execute("INSERT INTO scans(id, token_hash, client_hash, day, created, expires, state, consent, images, qc_json)"
                           " VALUES (?,?,?,?,?,?,?,?,?,?)", (sid, "h", "c", "2026-12-07", now, now, SC.DONE, "v", 11,
                                                            json.dumps({"verdict": "ok", "usable": 11, "path_m": 40,
                                                                        "reconstruction": {"status": "ok", "reliable": True,
                                                                                           "metrics": {"images": 11, "registered": 11}}})))
        view, cams, arts = f"street-scan/view/{sid}/", [], []
        for i in range(11):
            lat, lon = offset(*ORIGIN, 0.0, 4.0 * i)
            store.conn.execute("INSERT INTO images(scan_id, idx, key, size, sha256, lat, lon, accuracy_m, ts, heading)"
                               " VALUES (?,?,?,?,?,?,?,?,?,?)", (sid, i, f"k{i}", 1, "0" * 64, lat, lon, 3.0, now + i, 0.0))
            cams.append({"idx": i, "position": [0.0, 4.0 * i, 1.5], "rotation": [[1, 0, 0], [0, 0, 1], [0, -1, 0]],
                         "fx": 800, "fy": 800, "width": 1280, "height": 960})
            fake.objects[view + f"blurred/{i:04d}.jpg"] = (jpeg(seed=i), "image/jpeg")
            arts.append({"key": view + f"blurred/{i:04d}.jpg", "kind": "photo", "idx": i, "size": 1})
        fake.objects[view + "recon/scene.splat"] = (splat_street(), "application/octet-stream")
        fake.objects[view + "recon/cameras.json"] = (json.dumps({"frame": "ENU", "cameras": cams}).encode(), "application/json")
        arts += [{"key": view + "recon/scene.splat", "kind": "splat", "size": 1}, {"key": view + "recon/cameras.json", "kind": "cameras", "size": 1}]
        store.set_artifacts(sid, arts, now)
        (root / "report.json").write_text(json.dumps({"meta": {"generated": 1, "computed_at": 1, "region": {"name": "B"}}}))
        port = free_port()
        threading.Thread(target=serve, args=(Snapshot(root / "report.json"), "127.0.0.1", port),
                         kwargs={"scan": scan}, daemon=True).start()
        debug = free_port()
        browser = subprocess.Popen([CHROMIUM, "--headless=new", f"--remote-debugging-port={debug}", f"--user-data-dir={root / 'profile'}",
                                    "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--no-first-run",
                                    "--no-default-browser-check", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(browser.wait)
        self.addCleanup(browser.kill)
        for _ in range(100):
            try:
                ws = json.load(urllib.request.urlopen(f"http://127.0.0.1:{debug}/json/version", timeout=1))["webSocketDebuggerUrl"]
                break
            except OSError:
                time.sleep(0.1)
        run = subprocess.run([NODE, str(ROOT / "tests/js/scan_viewer_browser.mjs"), ws, f"http://localhost:{port}/scan-viewer.html",
                              str(shots), TOKEN], capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        out = json.loads(run.stdout.strip().splitlines()[-1])
        self.assertEqual(out["capture"], "Capture 3/11")
        self.assertTrue(out["photo"])
        self.assertFalse([l for l in out["console"] if l.startswith(("exception", "error"))], out["console"])
        w, h, ch, rows = png_pixels((shots / "viewer-2-scene.png").read_bytes())
        red = green = 0
        for y in range(60, h - 60, 2):
            row = rows[y]
            for x in range(0, w, 2):
                r, g, b = row[x * ch], row[x * ch + 1], row[x * ch + 2]
                red += r > 150 and g < 90 and b < 90
                green += g > 140 and r < 90 and b < 110
        # both walls drawn, red on the left half (west) and green on the right (east) when looking north
        self.assertGreater(red, 2000, (red, green))
        self.assertGreater(green, 2000, (red, green))


if __name__ == "__main__":
    unittest.main()
