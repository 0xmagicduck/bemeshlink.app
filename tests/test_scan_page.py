"""The street scan page: every string translated, the client logic against a simulated server
(Node.js, skipped without it), and nothing in it that pings."""
import html
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from meshinsight.render import render_scan

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "meshinsight" / "web"
NODE = shutil.which("node")


def page_strings():
    template = (WEB / "scan.html").read_text(encoding="utf-8")
    keys = set()
    for m in re.finditer(r">(?P<text>[^<>]+)<", template):
        k = html.unescape(m["text"].strip())
        if k and not re.search(r"__[A-Z_]+__", k) and not re.fullmatch(r"[\d\s–:]+", k):
            keys.add(k)
    js = (WEB / "scan.js").read_text(encoding="utf-8")
    keys |= set(re.findall(r'\bT\("((?:[^"\\]|\\.)*)"\)', js))
    keys |= set(re.findall(r'scFmt\("((?:[^"\\]|\\.)*)"', js))
    for block in ("STATE_TEXT", "REASONS", "ERRORS"):
        body = js[js.index(f"const {block} = {{"):]
        keys |= set(re.findall(r':\s*"((?:[^"\\]|\\.)*)"', body[:body.index("};")]))
    return keys


class TestScanPage(unittest.TestCase):
    def test_every_string_has_a_french_translation_and_no_dead_key(self):
        messages = json.loads((WEB / "scan.fr.json").read_text(encoding="utf-8"))
        keys = page_strings()
        self.assertEqual(sorted(keys - set(messages)), [])
        self.assertEqual(sorted(set(messages) - keys), [])

    def test_rendered_pages(self):
        fr, en = render_scan("fr"), render_scan("en")
        self.assertIn('<html lang="fr">', fr)
        self.assertIn("Autoriser la caméra et la position", fr)
        self.assertIn('href="scan.en.html"', fr)
        self.assertIn("Allow camera and location", en)
        self.assertNotRegex(fr + en, r"__[A-Z_]+__")

    def test_the_page_never_pings(self):
        js = (WEB / "scan.js").read_text(encoding="utf-8")
        for word in ("bluetooth", "/wardrive", "#brumesh-wardrive", "requestDevice"):
            self.assertNotIn(word, js)

    @unittest.skipUnless(NODE, "Node.js is not installed")
    def test_client_against_a_simulated_server(self):
        run = subprocess.run([NODE, str(ROOT / "tests/js/scan_page.mjs"), str(WEB / "scan.js")],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


class TestScanViewer(unittest.TestCase):
    """The private viewer (scan-viewer.html): its camera and splat math under Node, and a page
    that only ever talks to the API, the bucket and the map tiles."""

    @unittest.skipUnless(NODE, "Node.js is not installed")
    def test_viewer_math(self):
        run = subprocess.run([NODE, str(ROOT / "tests/js/scan_viewer.mjs"), str(WEB / "scan-viewer.js")],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_rendered_viewer(self):
        from meshinsight.render import render_scan_viewer
        page = render_scan_viewer()
        self.assertNotRegex(page, r"__[A-Z_]+__")
        self.assertIn('name="robots" content="noindex', page)
        # no remote script or style: Leaflet is inlined, the token stays in sessionStorage
        self.assertNotRegex(page, r"<script[^>]+src=|<link[^>]+stylesheet[^>]+href=\"http")
        self.assertNotIn("localStorage", page)


if __name__ == "__main__":
    unittest.main()
