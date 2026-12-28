"""The 3D office of the support page: its story played under Node (who walks where, never through a desk or somebody), where its
camera goes (only with the packages of the page installed), and the built script (its weight, what the site's policy refuses, the licence it owes)."""
import gzip
import json
import re
import subprocess
import unittest

from tests.test_flash_page import NODE, ROOT, WEB

OFFICE = WEB / "app" / "office.js"
SOURCES = ROOT / "frontend/src/pages"


class TestOfficeScene(unittest.TestCase):
    @unittest.skipUnless(NODE, "Node.js is not installed")
    def test_story(self):
        run = subprocess.run([NODE, str(ROOT / "tests/js/office.mjs"), str(SOURCES / "office/story.js"), str(ROOT / "scripts/blender/office/layout.json"), str(SOURCES / "office/camera.js")],
                             cwd=ROOT, capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_the_script_fits_and_carries_its_licence(self):
        script = OFFICE.read_bytes()
        self.assertLess(len(gzip.compress(script, 9)), 230 * 1024)
        self.assertIn(b"three.js authors, MIT", script[:200])
        self.assertIn("three.js authors", (WEB / "vendor" / "three-LICENSE.txt").read_text(encoding="utf-8"))
        self.assertEqual(json.loads((ROOT / "frontend/package.json").read_text(encoding="utf-8"))["dependencies"]["three"], "0.188.0")

    def test_nothing_the_policy_refuses_and_no_word_in_the_picture(self):
        script = OFFICE.read_text(encoding="utf-8")
        self.assertTrue(script.isascii() or "\ufffd" not in script)
        self.assertNotRegex(script, r"\bWebAssembly\.(?:instantiate|compile)|\beval\(|new Function\(|</script")
        own = "".join(path.read_text(encoding="utf-8") for path in [SOURCES / "office.js", *(SOURCES / "office").glob("*.js")])
        self.assertNotRegex(own, r"https?://|fillText|strokeText|localStorage|sessionStorage|sendBeacon|XMLHttpRequest|createObjectURL")
        self.assertEqual(re.findall(r"\bfetch\(", own), ["fetch("])                      # one door for the files, and only for the ones the page names


if __name__ == "__main__":
    unittest.main()
