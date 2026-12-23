"""The T-Deck web flasher page: every string translated, the vendored esptool-js unchanged, and the page
wired into the site and the Caddy allow-list."""
import hashlib
import html
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from meshinsight.render import ESPTOOL, FLASH_PAGES, render_flash

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "meshinsight" / "web"
NODE = shutil.which("node")


def page_strings():
    template = (WEB / "flash.html").read_text(encoding="utf-8")
    keys = {html.unescape(m["text"].strip()) for m in re.finditer(r">(?P<text>[^<>]+)<", template)}
    keys |= set(re.findall(r'content="([^"_][^"]*)"', template)) - {"dark light", "#000000"}
    keys = {k for k in keys if k and not re.search(r"__[A-Z_]+__", k)}
    js = (WEB / "flash.js").read_text(encoding="utf-8")
    return keys | set(re.findall(r'\bT\("((?:[^"\\]|\\.)*)"\)', js))


class TestFlashPage(unittest.TestCase):
    def test_every_string_has_a_french_translation_and_no_dead_key(self):
        messages = json.loads((WEB / "flash.fr.json").read_text(encoding="utf-8"))
        keys = page_strings() - {"width=device-width, initial-scale=1, viewport-fit=cover"}
        self.assertEqual(sorted(keys - set(messages)), [])
        self.assertEqual(sorted(set(messages) - keys), [])

    def test_rendered_pages(self):
        fr, en = render_flash("fr"), render_flash("en")
        self.assertIn('<html lang="fr">', fr)
        self.assertIn("Installer BeMeshLink sur un T-Deck", fr)
        self.assertIn('href="flash.en.html"', fr)
        self.assertIn("Install BeMeshLink on a T-Deck", en)
        self.assertIn('href="flash.html"', en)
        self.assertNotRegex(fr + en, r"__[A-Z_]+__")
        self.assertIn(f'"./{ESPTOOL}"', fr)

    def test_notes_in_another_language_say_so(self):
        js = (WEB / "flash.js").read_text(encoding="utf-8")
        self.assertIn("m.notes_i18n?.[lang]", js)
        self.assertIn('$("fl-notes").lang = "fr"', js)
        page = render_flash("nl")
        self.assertLess(page.index('id="fl-unsupported"'), page.index('id="fl-release"'))      # what blocks comes first

    def test_vendored_esptool_is_the_npm_bundle(self):
        # esptool-js 0.7.1, package/bundle.js of the npm tarball
        got = hashlib.sha256((WEB / ESPTOOL).read_bytes()).hexdigest()
        self.assertEqual(got, "d6a4b0b7c9b747a7370cfa976164a962f56332d5faa7c3b45cdb95a2a8b1d456")
        self.assertTrue((WEB / "vendor" / "esptool-js-LICENSE.txt").exists())
        self.assertNotIn("eval(", (WEB / ESPTOOL).read_text(encoding="utf-8"))   # the site's CSP has no unsafe-eval

    def test_settings_survive_an_install_without_erase(self):
        # nvs (partitions.csv of bemeshlink-tdeck) is skipped: the factory image is written around it
        js = (WEB / "flash.js").read_text(encoding="utf-8")
        self.assertIn("const NVS = [0x9000, 0xe000];", js)
        self.assertIn("image.subarray(0, NVS[0]), address: 0 }, { data: image.subarray(NVS[1]), address: NVS[1] }", js)
        self.assertIn("calculateMD5Hash: flashMd5", js)

    @unittest.skipUnless(NODE, "Node.js is not installed")
    def test_md5_matches_node(self):
        run = subprocess.run([NODE, str(ROOT / "tests/js/flash_md5.mjs"), str(WEB / "flash.js")],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_served_by_caddy(self):
        caddy = (ROOT / "deploy" / "digitalocean" / "mesh.caddy").read_text(encoding="utf-8")
        public = re.search(r"@public path ([^\n]*)", caddy)[1].split()
        for page in FLASH_PAGES.values():
            self.assertIn(f"/{page}", public)


if __name__ == "__main__":
    unittest.main()
