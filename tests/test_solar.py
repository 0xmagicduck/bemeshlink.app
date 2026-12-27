"""The sun page: the position against published ephemerides, the phone's geometry, every string translated, and the page
wired into the site."""
import json
import re
import subprocess
import unittest

from meshinsight.api import PUBLIC_FILES
from meshinsight.render import SOLAR_PAGES, _shell_links, render_solar
from tests.test_flash_page import NODE, ROOT, WEB


class TestSolarPage(unittest.TestCase):
    @unittest.skipUnless(NODE, "Node.js is not installed")
    def test_script(self):
        run = subprocess.run([NODE, str(ROOT / "tests/js/solar.mjs"), str(WEB / "solar.js"), str(ROOT / "tests/fixtures/sun_horizons.json")],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    @unittest.skipUnless(NODE, "Node.js is not installed")
    def test_over_the_camera(self):
        run = subprocess.run([NODE, str(ROOT / "tests/js/solar_view.mjs"), str(WEB / "solar.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_every_string_is_translated_and_no_key_is_dead(self):
        template = (WEB / "solar.html").read_text(encoding="utf-8")
        keys = {t.strip() for t in re.findall(r">([^<>]+)<", template)} | set(re.findall(r'(?:content|aria-label)="([^"]+)"', template))
        keys |= set(re.findall(r'\bT\("((?:[^"\\]|\\.)*)"\)', (WEB / "solar.js").read_text(encoding="utf-8")))
        for lang in ("fr", "nl"):
            messages = json.loads((WEB / f"solar.{lang}.json").read_text(encoding="utf-8"))
            self.assertEqual({k for k in keys if re.search(r"\w", k)}, set(messages), lang)
            for key, text in messages.items():
                self.assertEqual(sorted(re.findall(r"\{\w+\}", key)), sorted(re.findall(r"\{\w+\}", text)), key)

    def test_linked_and_served_by_the_api_and_caddy(self):
        caddy = (ROOT / "deploy" / "digitalocean" / "mesh.caddy").read_text(encoding="utf-8")
        public = re.search(r"@public path ([^\n]*)", caddy)[1].split()
        for lang, page in SOLAR_PAGES.items():
            self.assertIn(page, [link["href"] for link in _shell_links({"code": "be"}, lang)])
            self.assertIn(f"/{page}", public)
            self.assertIn(page, PUBLIC_FILES)
        self.assertNotIn("Permissions-Policy", caddy)        # none is sent: the page may ask for the camera, the position and the sensors

    def test_nothing_leaves_the_phone(self):
        js = (WEB / "solar.js").read_text(encoding="utf-8")
        self.assertNotRegex(js, r"fetch\(|XMLHttpRequest|sendBeacon|WebSocket|localStorage|sessionStorage|toDataURL|toBlob|drawImage|MediaRecorder|\blocation\b(?!\.getCurrent)")
        self.assertNotRegex(render_solar("fr"), r'<(?:script|link|img|iframe)[^>]+(?:src|href)="https?:')


if __name__ == "__main__":
    unittest.main()
