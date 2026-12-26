"""The tropospheric forecast: the index against known refractivities, what a bad answer of the weather service leaves,
the links counted as unusual, and the page wired into the site."""
import copy
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import URLError

from meshinsight import tropo
from meshinsight.api import PUBLIC_FILES
from meshinsight.config import DEFAULT_CONFIG
from meshinsight.render import TROPO_PAGES, _shell_links
from meshinsight.store import Store
from tests.test_flash_page import NODE, ROOT, WEB

NOW = 1_797_000_000 - 1_797_000_000 % 86400
HEIGHTS = (100, 320, 540, 770, 1000, 1480)


def weather(hours=96, warm=0.0):
    """A standard day at every point; ``warm``: degrees added from 540 m up, dry: an inversion."""
    hourly = {"time": [NOW + i * 3600 for i in range(hours)], "temperature_2m": [10.0] * hours, "relative_humidity_2m": [80.0] * hours,
              "surface_pressure": [1008.0] * hours}
    for p, z in zip(tropo.PRESSURES, HEIGHTS):
        above = z >= 540 and warm
        hourly[f"geopotential_height_{p}hPa"] = [z] * hours
        hourly[f"temperature_{p}hPa"] = [10 - z * .0065 + (warm if above else 0)] * hours
        hourly[f"relative_humidity_{p}hPa"] = [15.0 if above else 80.0] * hours
    return [{"elevation": 20.0, "hourly": copy.deepcopy(hourly)} for _ in tropo.grid()]


def refuse():
    raise URLError("down")


class TestIndex(unittest.TestCase):
    def test_refractivity(self):
        self.assertAlmostEqual(tropo.refractivity(0, 0, 1000), 284.1, 1)                  # dry air: 77.6 P / T
        self.assertAlmostEqual(tropo.refractivity(0, 100, 1000), 314.65, 2)         # 3.73e5 e / T², e = 6.11 hPa

    def test_an_inversion_raises_the_index(self):
        usual = tropo.forecast(weather(), NOW)["belgium"][0]
        self.assertTrue(20 < usual < 80, usual)
        self.assertGreater(tropo.forecast(weather(warm=8), NOW)["belgium"][0], 100)

    def test_levels_under_the_ground_or_unknown_are_left_out(self):
        surface = (10.0, 80.0, 950.0)
        above = (1000, 4.0, 80.0, 900)
        self.assertEqual(tropo.index(500, surface, [(100, 30.0, 0.0, 1000), (320, None, 80.0, 975), above]), tropo.index(500, surface, [above]))
        self.assertIsNone(tropo.index(500, (None, 80.0, 950.0), [above]))

    def test_the_grid_covers_every_step(self):
        doc = tropo.forecast(weather(), NOW)
        self.assertEqual((len(doc["times"]), len(doc["values"]), {len(row) for row in doc["values"]}), (32, 32, {120}))
        self.assertEqual({t % 10800 for t in doc["times"]}, {0})

    def test_an_incomplete_answer_is_refused(self):
        for bad in ({"error": True}, weather()[:-1]):
            with self.assertRaises(ValueError):
                tropo.forecast(bad, NOW)


class TestUpdate(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / "mesh.db")
        self.addCleanup(self.store.close)

    def analyzer(self, now=NOW, packets=()):
        return SimpleNamespace(now=now, packets=dict(enumerate(packets)), cfg={"window_hours": 24.0}, _origin=lambda p: p.get("origin"),
                               dist=lambda a, b: 100.0)

    def test_renewed_when_old_and_kept_when_the_service_fails(self):
        first = tropo.update(self.store, self.analyzer(), weather)
        self.assertEqual((first["generated"], first["far"]), (NOW, None))         # no history yet: no figure
        self.assertEqual(tropo.update(self.store, self.analyzer(NOW + 3600), refuse)["generated"], NOW)     # fresh: nothing asked
        with redirect_stderr(StringIO()) as said:
            self.assertEqual(tropo.update(self.store, self.analyzer(NOW + 7 * 3600), refuse)["generated"], NOW)
            self.assertEqual(tropo.update(self.store, self.analyzer(NOW + 7 * 3600), lambda: {"error": True})["generated"], NOW)
        self.assertEqual(said.getvalue().count("not renewed"), 2)
        self.assertEqual(tropo.update(self.store, self.analyzer(NOW + 7 * 3600), weather)["generated"], NOW + 7 * 3600)

    def test_a_first_failure_publishes_nothing(self):
        with redirect_stderr(StringIO()):
            self.assertIsNone(tropo.update(self.store, self.analyzer(), refuse))

    def test_history_comes_from_the_stored_days(self):
        for day in range(12):
            self.store.put_link_day(NOW - day * 86400, [("usual", "o", 100.0, "obs", "[1.0]", "[]", 1, 0, None, None),
                                                       ("rare", "o", 100.0, "obs", "[1.0]" if day < 2 else "[]", "[]", int(day < 2), 0, 9, 0)])
        packets = [{"route": 1, "origin": who, "obs": [("o", NOW, 1.0, -120, [])]} for who in ("usual", "rare", "new")]
        self.assertEqual(tropo.update(self.store, self.analyzer(packets=packets), weather)["far"], 2)


class TestFarLinks(unittest.TestCase):
    def count(self, packet, km=100.0, history=None, days=12):
        return tropo.far_links([{"route": 1, **packet}], lambda p: p.get("origin"), lambda a, b: km, history or {}, days)

    def heard(self, path, tree=None, **more):
        return {"obs": [("o", NOW, 1.0, -120, path)] * 2, "res_tree": tree or {}, **more}

    def test_only_a_sender_nobody_can_mistake(self):
        self.assertEqual(self.count(self.heard([], origin="a")), 1)
        self.assertEqual(self.count(self.heard([])), 0)
        self.assertEqual(self.count(self.heard(["abcd"], {("abcd",): ("a", 1.0, 1)})), 1)
        self.assertEqual(self.count(self.heard(["abcd"], {("abcd",): ("a", .95, 2)})), 0)     # two candidates
        self.assertEqual(self.count(self.heard(["ab"], {("ab",): ("a", 1.0, 1)})), 0)         # one byte
        self.assertEqual(self.count(self.heard([], origin="a", route=2)), 0)

    def test_distance_and_habit(self):
        packet = self.heard([], origin="a")
        for km, expected in ((60.0, 0), (61.0, 1), (401.0, 0), (None, 0)):
            self.assertEqual(self.count(packet, km), expected)
        self.assertEqual(self.count(packet, history={("a", "o"): 4}), 1)
        self.assertEqual(self.count(packet, history={("a", "o"): 5}), 0)
        self.assertIsNone(self.count(packet, days=8))


class TestPage(unittest.TestCase):
    def test_every_string_is_translated_and_no_key_is_dead(self):
        template = (WEB / "tropo.html").read_text(encoding="utf-8")
        keys = {t.strip() for t in re.findall(r">([^<>]+)<", template)} | set(re.findall(r'(?:content|aria-label)="([^"]+)"', template))
        keys |= set(re.findall(r'\bT\("((?:[^"\\]|\\.)*)"\)', (WEB / "tropo.js").read_text(encoding="utf-8")))
        self.assertEqual({k for k in keys if re.search(r"\w", k)}, set(json.loads((WEB / "tropo.fr.json").read_text(encoding="utf-8"))))

    def test_the_menu_links_to_it_only_when_it_is_on(self):
        self.assertIs(DEFAULT_CONFIG["tropo"]["enabled"], False)
        for on in (True, False):
            self.assertEqual("tropo.nl.html" in [x["href"] for x in _shell_links({"code": "be", "tropo": on}, "nl")], on)

    def test_analyze_publishes_it_when_on(self):
        from meshinsight.cli import main
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(StringIO()), \
                patch.object(tropo, "urlopen", lambda *a, **k: StringIO(json.dumps(weather()))):
            folder = Path(tmp)
            for name, config, expected in (("off", {}, False), ("on", {"tropo": {"enabled": True}}, True)):
                (folder / "config.json").write_text(json.dumps(config))
                main(["--config", str(folder / "config.json"), "--quiet", "--db", str(folder / "mesh.db"), "analyze", "--out", str(folder / name)])
                for file in (*TROPO_PAGES.values(), "tropo.json"):
                    self.assertEqual((folder / name / file).exists(), expected, file)
            self.assertEqual(len(json.loads((folder / "on" / "tropo.json").read_text())["times"]), 32)

    def test_served_by_the_api_and_caddy(self):
        caddy = (ROOT / "deploy" / "digitalocean" / "mesh.caddy").read_text(encoding="utf-8")
        public = re.search(r"@public path ([^\n]*)", caddy)[1].split()
        for name in (*TROPO_PAGES.values(), "tropo.json"):
            self.assertIn(f"/{name}", public)
            self.assertIn(name, PUBLIC_FILES)

    @unittest.skipUnless(NODE, "Node.js is not installed")
    def test_script(self):
        run = subprocess.run([shutil.which("node"), str(ROOT / "tests/js/tropo.mjs"), str(WEB / "tropo.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()
