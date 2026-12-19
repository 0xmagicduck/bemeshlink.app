"""Plain-language summary and Simple mode: status rules, a suggested action for every finding, and a
page that opens in Simple mode unless the reader chose Expert."""
import html
import os
import re
import tempfile
import unittest
from pathlib import Path

from meshinsight import summary as SUM
from meshinsight.analysis import Analyzer
from meshinsight.render import render
from tests.test_scenarios import T_END, cfg, make_store

ANALYSIS = Path(__file__).resolve().parent.parent / "meshinsight" / "analysis.py"


class TestLevel(unittest.TestCase):
    def test_healthy_network_is_ok(self):
        self.assertEqual(SUM.level(0.95, 60, 1.0, 80, 0.2, False), ("ok", []))

    def test_warning_rules(self):
        for args, reason in [((0.8, 60, 1.0, 80, 0.2, False), "some_down"),
                             ((0.95, 60, 1.0, 80, 0.2, True), "important_down"),
                             ((0.95, 60, 0.5, 80, 0.2, False), "traffic_low"),
                             ((0.95, 60, 1.0, 50, 0.2, False), "low_score"),
                             ((0.95, 60, 1.0, 80, 3.0, False), "stale")]:
            lvl, reasons = SUM.level(*args)
            self.assertEqual(lvl, "warn", args)
            self.assertIn(reason, reasons)

    def test_bad_rules_win_over_warnings(self):
        for args, reason in [((0.5, 60, 1.0, 80, 0.2, True), "few_up"),
                             ((0.0, 0, None, None, None, False), "no_repeaters"),
                             ((0.95, 60, 0.2, 80, 0.2, False), "traffic_low"),
                             ((0.95, 60, 1.0, 30, 0.2, False), "low_score"),
                             ((0.95, 60, 1.0, 80, 8.0, True), "stale")]:
            lvl, reasons = SUM.level(*args)
            self.assertEqual(lvl, "bad", args)
            self.assertIn(reason, reasons)

    def test_unknown_inputs_do_not_raise_the_level(self):
        self.assertEqual(SUM.level(0.9, 10, None, None, None, False)[0], "ok")

    def test_plural_titles(self):
        one = SUM.annotate([{"kind": "repeaters_down", "n": 1, "title": "t", "severity": "critical"}])[0]
        many = SUM.annotate([{"kind": "repeaters_down", "n": 3, "title": "t", "severity": "critical"}])[0]
        self.assertEqual(one["simple_title"], "1 important repeater seems to be down")
        self.assertEqual(many["simple_title_fr"], "3 répéteurs importants semblent en panne")
        self.assertEqual(one["simple_title_nl"], "1 belangrijke repeater lijkt uitgevallen")


class TestFirstPaintFigures(unittest.TestCase):
    def test_percent_matches_the_browser_intl_spacing(self):
        # Intl fr-BE writes "68\u00a0%" (no-break space), the React home redraws it: no jump on hydration
        from meshinsight.render import _percent
        self.assertEqual(_percent(0.684, "fr"), "68\u00a0%")
        self.assertEqual(_percent(0.684, "nl"), "68%")


class TestGuide(unittest.TestCase):
    def test_every_kind_emitted_by_the_analysis_has_guidance(self):
        kinds = set(re.findall(r'"kind": "(\w+)"', ANALYSIS.read_text(encoding="utf-8")))
        self.assertEqual(len(kinds), 20)
        self.assertEqual(kinds, set(SUM.GUIDE))

    def test_every_guide_entry_is_complete(self):
        for kind, (audience, en, fr, nl, action, action_fr, action_nl) in SUM.GUIDE.items():
            self.assertIn(audience, ("simple", "expert"), kind)
            self.assertTrue(action and action_fr and action_nl, kind)
            self.assertEqual(en is None, fr is None, kind)
            self.assertEqual(en is None, nl is None, kind)
            for pair in filter(None, (en, fr, nl)):
                self.assertEqual(len(pair), 2, kind)


class TestReportSummary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fd, cls.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        cls.store = make_store(cls.path)
        cls.rep = Analyzer(cls.store, cfg(), now=T_END).run()

    @classmethod
    def tearDownClass(cls):
        cls.store.close()
        for p in (cls.path, cls.path + "-wal", cls.path + "-shm"):
            if os.path.exists(p):
                os.remove(p)

    def test_every_insight_says_who_it_is_for_and_what_to_do(self):
        self.assertTrue(self.rep["insights"])
        for i in self.rep["insights"]:
            self.assertIn(i["audience"], ("simple", "expert"), i["kind"])
            for key in ("simple_title", "simple_title_fr", "simple_title_nl", "action", "action_fr", "action_nl"):
                self.assertTrue(i[key], (i["kind"], key))
                self.assertNotIn("{", i[key])

    def test_summary_section(self):
        s = self.rep["summary"]
        self.assertIn(s["level"], SUM.LEVELS)
        self.assertLessEqual(s["repeaters_up"], s["repeaters_in_service"])
        self.assertIn(f"{s['repeaters_up']} of {s['repeaters_in_service']}", s["sentence"])
        self.assertIn(f"{s['repeaters_up']} répéteur", s["sentence_fr"])
        self.assertIn(f" sur {s['repeaters_in_service']} ", s["sentence_fr"])
        self.assertLessEqual(len(s["problems"]), SUM.MAX_PROBLEMS)
        simple = {i["kind"] for i in self.rep["insights"] if i["audience"] == "simple" and i["severity"] in ("critical", "warning")}
        for p in s["problems"]:
            self.assertIn(p["kind"], simple)
            self.assertTrue(p["action"] and p["action_fr"] and p["action_nl"] and p["simple_title_nl"])
        self.assertEqual(s["level"] == "ok", not s["reasons"])

    def test_page_opens_in_simple_mode_by_default(self):
        with tempfile.TemporaryDirectory() as d:
            for lang, home in (("fr", "Accueil"), ("en", "Home")):
                path = Path(d) / f"{lang}.html"
                render(self.rep, path, lang)
                page = path.read_text(encoding="utf-8")
                script = re.search(r"<script data-dashboard[^>]*>(.*?)</script>", page, re.DOTALL)
                self.assertIsNotNone(script)
                self.assertIn('localStorage.getItem("mi-mode")', script.group(1))
                self.assertIn('mode === "expert" ? "expert" : "simple"', script.group(1))
                self.assertIn('data-for="simple" role="tab">', page)
                self.assertIn(f"<span>{home}</span></button>", page)
                self.assertEqual(len(re.findall(r'data-for="simple" role="tab"', page)), 7)   # Regions included; the router drops it without areas
                self.assertIn('id="tab-home"', page)
                self.assertNotIn('id="tab-signal"', page)

    def test_relief_controls_and_runtime_are_embedded_in_both_languages(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.html"
            for lang, pause in (("fr", "Suspendre l’animation"), ("en", "Pause animation")):
                with self.subTest(lang=lang):
                    render(self.rep, path, lang)
                    page = path.read_text(encoding="utf-8")
                    self.assertIn(f'id="motion-toggle" title="{pause}" aria-label="{pause}"', page)
                    for control in ("closer", "farther", "recenter"):
                        self.assertEqual(page.count(f'id="{control}"'), 1)
                    self.assertLess(page.index("var Atlas="), page.index("new Atlas.Matrix4()"))
                    self.assertNotIn('<script src=', page)

    def test_home_map_links_have_localized_labels_and_routes(self):
        labels = {
            "fr": ("Carte du réseau", "Ouvrir la carte", "Puis-je me connecter ici ?"),
            "en": ("Network map", "Open the map", "Can I connect here?"),
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.html"
            for lang, (title, open_map, reach) in labels.items():
                with self.subTest(lang=lang):
                    render(self.rep, path, lang)
                    page = path.read_text(encoding="utf-8")
                    self.assertIn(f'<h2 class="sr" id="atlas-title">{title}</h2>', page)
                    # one "Network map" region: the section, not also the map inside it
                    self.assertIn('id="atlas" aria-labelledby="atlas-title" aria-describedby="atlas-summary"', page)
                    self.assertIn('<div class="atlas-map" id="atlas-map"></div>', page)
                    self.assertIn(f'<a class="btn" href="#map">{open_map}</a>', page)
                    self.assertIn(f'<a class="btn primary" href="#map?reach=1">{reach}</a>', page)

    def test_home_first_paint_carries_the_summary(self):
        """The cartouche is written into the page, so its figures and findings paint before the report is parsed."""
        s = self.rep["summary"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.html"
            for lang in ("fr", "nl", "en"):
                with self.subTest(lang=lang):
                    render(self.rep, path, lang)
                    page = path.read_text(encoding="utf-8")
                    head = page[:page.index('id="report"')]
                    group = {"fr": "\u202f", "nl": "."}.get(lang, ",")
                    figure = lambda v: f"{v:,}".replace(",", group)
                    self.assertIn(f'<dd class="figure">{figure(s["repeaters_up"])}<small>/ {figure(s["repeaters_in_service"])}</small></dd>', head)
                    self.assertIn(f'<dd class="figure">{figure(s["relays_1h"])}</dd>', head)
                    self.assertIn(f'data-level="{s["level"]}"', head)
                    for problem in s["problems"]:
                        title = problem.get("simple_title_" + lang, problem["simple_title"])
                        self.assertIn(html.escape(title), head)
                    self.assertNotIn("__HOME_", page)


if __name__ == "__main__":
    unittest.main()
