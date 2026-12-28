"""The 3D scan on the owner's page: the tour and the shutter under Node, every string translated, and what the page may do with
the photos and with the owner's token."""
import json
import re
import subprocess
import unittest

from tests.test_flash_page import NODE, ROOT, WEB


class TestScanner(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html, cls.js, cls.css = ((WEB / f"scanner.{end}").read_text(encoding="utf-8") for end in ("html", "js", "css"))

    @unittest.skipUnless(NODE, "Node.js is not installed")
    def test_script(self):
        run = subprocess.run([NODE, str(ROOT / "tests/js/scanner.mjs"), str(WEB / "scanner.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_every_string_is_translated_and_no_key_is_dead(self):
        keys = {t.strip() for t in re.findall(r">([^<>]+)<", self.html)} | set(re.findall(r'(?:alt|aria-label)="([^"]+)"', self.html))
        said = re.findall(r'\bT\("((?:[^"\\]|\\.)*)"\)', self.js)
        self.assertEqual(len(re.findall(r"\bT\(", self.js)), len(said), "a string built on the way has no translation")
        keys |= set(said)
        for lang in ("fr", "nl"):
            messages = json.loads((WEB / f"scanner.{lang}.json").read_text(encoding="utf-8"))
            self.assertEqual({k for k in keys if re.search(r"\w", k)}, set(messages), lang)
            for key, text in messages.items():
                self.assertEqual(sorted(re.findall(r"\{\w+\}", key)), sorted(re.findall(r"\{\w+\}", text)), key)

    def test_every_element_exists_once(self):
        ids = re.findall(r'\bid="([^"]+)"', self.html)
        self.assertEqual(len(ids), len(set(ids)))
        asked = set(re.findall(r'(?:\$|show|put|say|act)\("([\w-]+)"', self.js)) - {"rp-link", "rp-link-does", "rp-leave-does"}      # what it knows of repeater.html
        self.assertLessEqual(asked, set(ids))
        self.assertLessEqual(set(re.findall(r"#((?:sc|rp)-[\w-]+)", self.css)), set(ids))

    def test_what_the_server_refuses_has_its_words(self):
        prep = (ROOT / "meshinsight" / "scanprep.py").read_text(encoding="utf-8")       # read, not imported: it needs NumPy
        codes, (sectors, least) = set(re.findall(r'Redo\("(\w+)"', prep)), map(int, re.search(r"^SECTORS, ROUND = (\d+), (\d+)", prep, re.M).groups())
        table = self.js[self.js.index("const REDO"):self.js.index("function paint()")]
        self.assertTrue(codes)
        self.assertLessEqual(codes, set(re.findall(r"^    (\w+): \{", table, re.M)))
        self.assertIn(f"turn(az) / {360 // sectors})", self.js)
        self.assertIn(f"const ROUND = {least};", self.js)

    def test_the_photos_and_the_token_go_to_the_site_alone(self):
        self.assertEqual(self.js.count("fetch("), 1)
        self.assertIn('const API = "/api/v1/repeaters";', self.js)
        self.assertNotRegex(self.js, r"XMLHttpRequest|sendBeacon|WebSocket|https?://(?!www\.w3\.org/2000/svg)|geolocation|localStorage|sessionStorage|console\.|innerHTML|insertAdjacentHTML")
        self.assertEqual(re.findall(r".*\bme\.token\b.*", self.js), ['    const headers = { Authorization: "Bearer " + me.token };'])


if __name__ == "__main__":
    unittest.main()
