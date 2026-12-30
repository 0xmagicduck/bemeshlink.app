"""Plain-language summary and Simple mode: status rules, a suggested action for every finding, and a
page that opens in Simple mode unless the reader chose Expert."""
import html
import os
import re
import tempfile
import unittest
from pathlib import Path

from tests import nokey  # noqa: F401
from meshinsight import summary as SUM
from meshinsight.analysis import Analyzer
from meshinsight.render import render
from tests.test_scenarios import T_END, cfg, make_store

ANALYSIS = Path(__file__).resolve().parent.parent / "meshinsight" / "analysis.py"


class TestLevel(unittest.TestCase):
    def test_healthy_network_is_ok(self):
        self.assertEqual(SUM.level(0.95, 60, 1.0, 80, 0.2, False), ("ok", []))

    def test_an_important_outage_is_said_before_anything_good(self):
        node = {"pk": "a", "region": True, "status": "down", "measurable": True, "outage_start": 1.0}
        report = {"summary": {"level": "ok", "problems": [{"kind": "repeaters_down", "nodes": ["a"]}]}, "nodes": [node]}
        self.assertEqual(SUM.verdict(report), "partly")
        node["outage_start"] = None      # silent, not declared: not an outage yet
        self.assertEqual(SUM.verdict(report), "ok")
        node["outage_start"], report["summary"]["level"] = 1.0, "bad"
        self.assertEqual(SUM.verdict(report), "bad")

    def test_warning_rules(self):
        for args, reason in [((0.8, 60, 1.0, 80, 0.2, False), "some_down"),
                             ((0.95, 60, 1.0, 80, 0.2, True), "important_down"),
                             ((0.95, 60, 0.5, 80, 0.2, False), "traffic_low"),
                             ((0.95, 60, 1.0, 80, 0.2, False, True), "low_score"),
                             ((0.95, 60, 1.0, 80, 3.0, False), "stale")]:
            lvl, reasons = SUM.level(*args)
            self.assertEqual(lvl, "warn", args)
            self.assertIn(reason, reasons)

    def test_a_young_mesh_that_works_today_is_ok(self):
        """The level reads the score of the present state: coverage that takes years to build, or a
        composite that sits at 50, is no warning. A drop below the usual level is."""
        self.assertEqual(SUM.level(0.95, 60, 1.0, 50, 0.2, False), ("ok", []))
        self.assertEqual(SUM.level(0.95, 60, 1.0, 50, 0.2, False, dropped=True), ("warn", ["low_score"]))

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

    def test_first_paint_matches_the_react_home_fixture(self):
        # frontend/src/test holds one report and the strings the server writes for it; Home.test.tsx
        # checks the React home shows the same ones, so the figures do not jump when the app mounts
        import json
        from meshinsight.render import WEB, _home_first_paint
        fixtures = ANALYSIS.parent.parent / "frontend" / "src" / "test"
        report = json.loads((fixtures / "home-report.json").read_text(encoding="utf-8"))
        expected = json.loads((fixtures / "home-first-paint.json").read_text(encoding="utf-8"))
        for lang, strings in expected.items():
            messages = json.loads((WEB / f"{lang}.json").read_text(encoding="utf-8")) if lang != "en" else {}
            painted = _home_first_paint(report, messages, lang)
            self.assertEqual({key: painted[key] for key in strings}, strings, lang)


class TestLocalizeTemplate(unittest.TestCase):
    def test_markup_is_translated_and_scripts_are_left_alone(self):
        """render.py translates the page's markup; the inlined app (675 KB) carries its own tr() and stays as built."""
        from meshinsight.render import _localize_template
        page = ('<p title="Repeaters">Repeaters</p><script type="module">h(">Repeaters<", {title="Repeaters"})</script>'
                '<template id="method-text"><h2>Repeaters</h2></template>')
        out = _localize_template(page, {"Repeaters": "Répéteurs"})
        self.assertEqual(out, '<p title="Répéteurs">Répéteurs</p><script type="module">h(">Repeaters<", {title="Repeaters"})</script>'
                              '<template id="method-text"><h2>Répéteurs</h2></template>')


class TestGuide(unittest.TestCase):
    def test_every_kind_emitted_by_the_analysis_has_guidance(self):
        kinds = set(re.findall(r'"kind": "(\w+)"', ANALYSIS.read_text(encoding="utf-8")))
        self.assertEqual(len(kinds), 22)
        self.assertEqual(kinds, set(SUM.GUIDE))

    def test_every_guide_entry_is_complete(self):
        for kind, (audience, en, fr, nl, action, action_fr, action_nl) in SUM.GUIDE.items():
            self.assertIn(audience, ("simple", "expert"), kind)
            self.assertTrue(action and action_fr and action_nl, kind)
            self.assertEqual(en is None, fr is None, kind)
            self.assertEqual(en is None, nl is None, kind)
            for pair in filter(None, (en, fr, nl)):
                self.assertEqual(len(pair), 2, kind)


class TestFollowedRepeaters(unittest.TestCase):
    """The level judges the repeaters whose outage would show within a day; the others are counted
    apart. A mesh in good health with many rarely heard repeaters could never be "ok"."""

    def summary(self, followed_up, followed_down, rare, silent_h=5.0, **score):
        now = 1_800_000_000
        node = lambda i, status, measurable, gap=0.1: {
            "pk": f"{i}{status}{measurable}", "region": True, "status": status, "measurable": measurable, "area": "be-bru",
            "gap_h": gap, "silent_since": now - round(gap * 3600), "importance": 0.3, "relays_24h": 0 if i == 0 else 9, "relays_1h": 1}
        return SUM.build({
            "meta": {"region": {"name": "Belgium", "name_fr": "Belgique"}, "generated": now, "computed_at": now, "last_reception": now},
            "score": {"now": {"value": 88.0}, "alert": None, **score}, "traffic": {"flow_ratio": 1.0},
            "nodes": [node(i, "up", True) for i in range(followed_up)] + [node(i, "down", True, silent_h * (i + 1)) for i in range(followed_down)]
                     + [node(i, "likely-down", False, 90.0) for i in range(rare)]})

    def test_rarely_heard_repeaters_do_not_hold_the_level(self):
        s = self.summary(95, 5, 60)
        self.assertEqual((s["level"], s["reasons"]), ("ok", []))
        self.assertEqual((s["repeaters_followed"], s["repeaters_followed_up"], s["repeaters_rarely_heard"]), (100, 95, 60))
        self.assertEqual((s["repeaters_up"], s["repeaters_in_service"], s["repeaters_down"]), (95, 160, 65))    # unchanged meaning
        self.assertIn("95 of 100 followed repeaters are up", s["sentence"])
        self.assertIn("60 others are heard too rarely to judge", s["sentence"])
        self.assertIn("95 répéteurs suivis sur 100 sont en service", s["sentence_fr"])

    def test_a_silence_not_yet_declared_an_outage_is_not_said_to_be_down(self):
        """The home and /statut count declared outages; the sentence said 24 where they said 22."""
        now = 1_800_000_000
        node = lambda i, **more: {"pk": str(i), "region": True, "status": "likely-down", "measurable": True, "gap_h": 5, **more}
        s = SUM.build({"meta": {"region": {"name": "Belgium"}, "generated": now, "computed_at": now},
                       "nodes": [node(0, status="up", outage_start=None), node(1, outage_start=now - 60), node(2, outage_start=None)]})
        self.assertIn("1 seems to be down", s["sentence"])
        self.assertEqual(s["repeaters_down"], 2)    # unchanged meaning: every failing state

    def test_one_key_repeater_down_among_many_is_told_without_changing_the_level(self):
        self.assertEqual(self.summary(96, 4, 0)["reasons"], [])                       # all weigh the same: all are key
        self.assertEqual(self.summary(94, 6, 0)["reasons"], ["important_down"])

    def test_losing_a_fifth_of_the_followed_ones_warns(self):
        self.assertEqual(self.summary(80, 20, 0)["reasons"], ["some_down", "important_down"])

    def test_outages_newest_first_and_split_by_age(self):
        s = self.summary(95, 9, 3)
        self.assertEqual([o["since"] for o in s["outages"]], [1_800_000_000 - h * 3600 for h in (5, 10, 15, 20)])
        self.assertEqual((s["outages_recent"], s["outages_older"]), (4, 8))
        self.assertEqual(s["outages_recent"] + s["outages_older"], s["repeaters_down"])
        self.assertEqual(set(s["outages"][0]), {"pk", "area", "status", "since"})
        self.assertEqual(s["repeaters_up_no_relay"], 1)


class TestAreas(unittest.TestCase):
    def test_regions_are_counted_on_the_published_area(self):
        """As report.areas does: a position in Flanders of a node without an area counted it there."""
        node = lambda area: {"status": "up", "area": area, "lat": 51.0, "lon": 3.7}
        rows = SUM._areas("be", [node("be-vov"), node("be-van"), node(None), node("be-bru")])
        self.assertEqual({r["code"]: r["in_service"] for r in rows}, {"be-bru": 1, "be-vlg": 2})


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

    def test_every_text_the_server_writes_exists_in_dutch_too(self):
        """A Dutch page fell back to English for the findings and the pillars' explanations."""
        found = 0
        def walk(x, where):
            nonlocal found
            if isinstance(x, dict):
                for k, v in x.items():
                    if k in ("title_fr", "detail_fr", "simple_title_fr", "action_fr") and v:
                        found += 1
                        dutch = x.get(k[:-2] + "nl")
                        self.assertTrue(dutch, (where, k))
                        self.assertNotIn(dutch, (v, x.get(k[:-3])), (where, k))
                    walk(v, f"{where}.{k}")
            elif isinstance(x, list):
                for i, v in enumerate(x):
                    walk(v, f"{where}[{i}]")
        walk({"insights": self.rep["insights"], "score": self.rep["score"], "summary": self.rep["summary"]}, "")
        self.assertGreater(found, 10)
        source = ANALYSIS.read_text(encoding="utf-8")   # and the findings this scenario does not raise
        for text in ("title", "detail"):
            french = len(re.findall(rf"\b{text}_fr=", source))
            self.assertGreater(french, 10)
            self.assertEqual(len(re.findall(rf"\b{text}_nl=", source)), french)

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
            for lang in ("fr", "en"):
                path = Path(d) / f"{lang}.html"
                render(self.rep, path, lang)
                page = path.read_text(encoding="utf-8")
                script = re.search(r"<script data-dashboard[^>]*>(.*?)</script>", page, re.DOTALL)
                self.assertIsNotNone(script)
                self.assertIn('localStorage.getItem("mi-mode")', script.group(1))
                self.assertIn('mode === "expert" ? "expert" : "simple"', script.group(1))

    def test_app_is_embedded_and_nothing_loads_from_elsewhere(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.html"
            render(self.rep, path, "fr")
            page = path.read_text(encoding="utf-8")
            self.assertNotIn('<script src=', page)
            self.assertNotIn('<link rel="stylesheet"', page)
            # every token of the page template is filled (libraries in the bundle have __NAMES__ of their own)
            template = (Path(__file__).resolve().parent.parent / "frontend" / "index.html").read_text(encoding="utf-8")
            for token in set(re.findall(r"__[A-Z]+(?:_[A-Z]+)*__", template)):
                self.assertNotIn(token, re.sub(r'<script id="\w+" type="application/json">.*?</script>', "", page, flags=re.S))

    def test_home_first_paint_carries_the_summary(self):
        """The cartouche is written into the page, so its figures and outages paint before the report is parsed."""
        from meshinsight.render import HOME_OUTAGES, followed_out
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
                    self.assertIn(f'<dd>{figure(s["repeaters_followed_up"])} / {figure(s["repeaters_followed"])}</dd>', head)
                    self.assertIn(f'data-level="{s["level"]}"', head)
                    for node in followed_out(self.rep)[:HOME_OUTAGES]:
                        self.assertIn(f"<li>{html.escape(node['name'])}</li>", head)
                    self.assertNotIn("__HOME_", page)

    def test_the_home_credits_the_analyzer(self):
        rep = {**self.rep, "meta": {**self.rep["meta"], "sources": [{"source": "corescope:analyzer.on8ar.eu"}, {"source": "mqtt:own"}]}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.html"
            for lang, said in (("fr", "Données : "), ("nl", "Gegevens: "), ("en", "Data: ")):
                render(rep, path, lang)
                page = path.read_text(encoding="utf-8")
                self.assertIn(f'{said}<a href="https://analyzer.on8ar.eu">ON8AR</a></p>', page)
                self.assertIn('"credits":[{"label":"ON8AR","href":"https://analyzer.on8ar.eu"}]', page)


if __name__ == "__main__":
    unittest.main()
