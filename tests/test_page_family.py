"""The pages beside the dashboard: one shell, every language complete, links that name themselves, and a social preview
drawn with the standard library that never breaks on a name off the air."""
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from deploy.doks import runtime
from meshinsight import preview
from meshinsight.assistant.docs import corpus
from meshinsight.pages import T, Pages, percent
from meshinsight.channels import PAGES as CHANNEL_PAGES
from meshinsight.render import (REPEATER_COMMANDS, API_PAGES, FLASH_PAGES, PRIVACY_PAGES, SOLAR_PAGES, SUPPORT_PAGES, TROPO_PAGES, WEB, render_404, render_api, render_channels, render_community, render_feedback, render_flash, render_guide, render_images,
                                render_node, render_privacy, render_repeater, render_solar, render_support, render_tropo)
from meshinsight.config import DEFAULT_CONFIG
from tests import nokey

ORIGIN = "https://bemeshlink.app"
BOARDS = {"workers", "compute", "wardrive"}


def family(lang):
    return {
        "api": render_api(lang, ORIGIN), "flash": render_flash(lang, origin=ORIGIN), "ideas": render_feedback(lang), "images": render_images(lang), "tropo": render_tropo(lang, origin=ORIGIN),
        "solar": render_solar(lang, origin=ORIGIN), "guide": render_guide(lang, origin=ORIGIN),
        "node": render_node(lang, DEFAULT_CONFIG, origin=ORIGIN), "repeater": render_repeater(lang, DEFAULT_CONFIG, origin=ORIGIN), "privacy": render_privacy(lang, DEFAULT_CONFIG, origin=ORIGIN),
        "workers": render_community("/workers", BOARDS, lang), "channels": render_channels(lang, origin=ORIGIN),
        "support": render_support(lang),
    }


class TestFamily(unittest.TestCase):
    def test_every_page_says_its_language_address_and_way_home(self):
        for lang in ("fr", "nl", "en"):
            for name, page in family(lang).items():
                with self.subTest(page=name, lang=lang):
                    self.assertIn(f'<html lang="{lang}"', page)
                    self.assertEqual(len(re.findall("<h1", page)), 1)
                    self.assertEqual(page.count('<header class="pg-band">'), 1)
                    self.assertIn('href="#content"', page)
                    self.assertIn('id="content"', page)
                    self.assertEqual(len(re.findall('rel="canonical"', page)), 1)
                    self.assertEqual(set(re.findall(r'rel="alternate" hreflang="([\w-]+)"', page)), {"fr", "nl", "en", "x-default"})
                    self.assertRegex(page, r'property="og:image" content="https://bemeshlink\.app/')
                    self.assertRegex(page, r'<meta name="description" content="[^"]{20,}"')
                    self.assertNotRegex(re.sub(r"<script.*?</script>", "", page, flags=re.S), r"__[A-Z_]{2,}__")

    def test_the_way_home_is_the_same_everywhere(self):
        for lang, home in (("fr", "/"), ("nl", "/nl"), ("en", "/en")):
            for name, page in family(lang).items():
                with self.subTest(page=name, lang=lang):
                    self.assertIn(f'<a class="pg-home" href="{home}"', page)
                    self.assertIn(f'<footer class="legal-foot"><a href="{home}">', page)
                    self.assertIn(f'<a href="https://status.bemeshlink.app{home}">', page)
        self.assertIn('<footer class="legal-foot"><a href="index.nl.html">', render_flash("nl"))      # a site without the clean paths
        self.assertNotIn("rejoindre", render_flash("fr"))      # nor the Belgian settings
        self.assertNotIn("status.bemeshlink.app", render_flash("fr"))      # nor the state of the national services

    def test_dutch_holds_every_string_of_the_french_page(self):
        for name in ("api", "flash", "guide", "feedback", "images", "node", "repeater", "solar", "tropo", "channels", "support", "support-phone"):
            french, dutch = (json.loads((WEB / f"{name}.{lang}.json").read_text(encoding="utf-8")) for lang in ("fr", "nl"))
            self.assertEqual(set(french), set(dutch), name)
        english, dutch = (json.loads((WEB / f"community.{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "nl"))
        self.assertEqual(set(english), set(dutch))
        script = (WEB / "community.js").read_text(encoding="utf-8")
        for key in re.findall(r'\bT\("((?:[^"\\]|\\.)*)"\)', script):
            self.assertIn(key, dutch)

    def test_a_title_for_searches_does_not_change_the_page(self):
        for lang, title in (("fr", "Prévision tropo LoRa 868 MHz en Belgique"), ("en", "LoRa 868 MHz tropo forecast for Belgium")):
            page = render_tropo(lang, origin=ORIGIN)
            self.assertIn(f"<title>{title} · BeMeshLink</title>", page)
            self.assertEqual(page.count("<title>"), 1)
            self.assertNotIn(title, re.sub(r"<script.*?</script>", "", page[page.index("<body>"):], flags=re.S))
        self.assertIn("<title>Mon nœud · BeMeshLink</title>", render_node("fr", DEFAULT_CONFIG, origin=ORIGIN))      # none given: its heading

    def test_the_guide_says_what_the_join_view_says(self):
        source = (WEB.parents[1] / "frontend/src/views/join/Join.tsx").read_text(encoding="utf-8")
        self.assertEqual(REPEATER_COMMANDS, tuple(re.findall(r'"(set [^"]+)"', source[source.index("const CLI"):source.index('.join("\\n")')])))
        english = json.loads((WEB / "guide.fr.json").read_text(encoding="utf-8"))
        text = (WEB / "guide.html").read_text(encoding="utf-8")
        said = {one.strip() for one in re.findall(r">([^<>]+)<", text)} - {""}
        self.assertEqual({one for one in said if not re.fullmatch("__[A-Z]+__", one)} - set(english), set())
        for lang in ("nl", "fr"):
            self.assertNotIn("What the law says", render_guide(lang, origin=ORIGIN))

    def test_the_community_pages_hold_no_inline_code(self):          # their CSP refuses it
        page = render_community("/workers", BOARDS, "nl")
        self.assertNotIn("<style", page)
        self.assertNotIn("data:image", page)
        for attributes, body in re.findall(r"<script([^>]*)>(.*?)</script>", page, re.S):
            self.assertTrue("src=" in attributes and not body or "application/json" in attributes)

    def test_the_volunteers_read_of_3d_models_only_where_owners_scan(self):
        for lang, word in (("fr", "modèle 3D"), ("nl", "3D-model"), ("en", "3D model")):
            shown = lambda path, scans: re.sub(r"<script.*?</script>", "", render_community(path, BOARDS, lang, scans=scans), flags=re.S).count(word)
            self.assertEqual([shown(path, False) for path in ("/workers", "/classement-calcul", "/classement-wardriving")], [0, 0, 0], lang)
            self.assertEqual([shown(path, True) for path in ("/workers", "/classement-calcul", "/classement-wardriving")], [2, 2, 0], lang)

    def test_no_page_says_a_word_of_a_telephone_line_without_its_number_nor_of_telegram(self):
        """Nor the files for search engines, nor what Merle searches. Only the script of the Support page has the words of a call, for the requests that one left."""
        with tempfile.TemporaryDirectory() as folder, mock.patch.multiple(runtime, GENERATED=Path(folder), CONFIG=None):
            runtime.caddy(tunnel=True)
            said = {name: (Path(folder) / name).read_text(encoding="utf-8") for name in ("robots.txt", "sitemap.xml")}
        with nokey.awake(), mock.patch.dict("os.environ", nokey.ADMIN):
            for lang in PRIVACY_PAGES:
                for name, page in {**family(lang), "support": render_support(lang, DEFAULT_CONFIG)}.items():
                    said[name, lang] = re.sub("<script.*?</script>", "", page, flags=re.S)
                    self.assertNotIn("telegram", page.lower())
            searched = {on: [one["source"] for one in corpus({**DEFAULT_CONFIG, "support": {"telegram": on}}) if "telegram" in (one["title"] + one["text"] + one["href"]).lower()] for on in (False, True)}
        self.assertEqual((searched[False], {"privacy", "changelog", "readme"} <= set(searched[True])), ([], True))
        self.assertIn("cinq agents IA", said["privacy", "fr"])      # the team is on: only its telephone is not
        for name, text in said.items():
            with self.subTest(name):
                self.assertEqual(re.findall(r"(?i)(?-i:\bOVH\b)|elevenlabs|\bsu(?:pport)?-phone|t[ée]l[ée]phoni|(?:par|per|by) t[ée]l[ée](?:ph|f)o|hulplijn|help line|ligne d.aide", text), [])

    def test_files_of_each_language_are_served(self):
        for pages in (API_PAGES, FLASH_PAGES, PRIVACY_PAGES, SOLAR_PAGES, SUPPORT_PAGES, TROPO_PAGES, CHANNEL_PAGES):
            self.assertEqual(set(pages), {"fr", "nl", "en"})
        self.assertIn("Dit adres", render_404())


class TestWeek(unittest.TestCase):
    NOW = 1_797_000_000

    def test_plain_sentences(self):
        day = 86400
        ended = {"last": self.NOW - 3 * day, "start": self.NOW - 3 * day, "end": self.NOW - 3 * day + 7200}
        opened = {"last": self.NOW - 3600, "start": self.NOW - 1800, "end": None}
        for incidents, node, said in (
                ([], {}, "Disponible 98 % du temps mesuré. Aucune panne de plus de 30 minutes."),
                ([ended], {}, "Disponible 98 % du temps mesuré. Une panne, de 2 h."),
                ([ended, opened], {"outage_start": 1}, "Disponible 98 % du temps mesuré. 2 pannes, la plus longue de 2 h. La dernière dure encore."),
                ([ended], {"measurable": False}, "Entendu trop rarement pour mesurer ses pannes.")):
            self.assertEqual(Pages._week({"up7": .981, "incidents": incidents}, node, self.NOW, "fr").replace(percent(.981, "fr"), "98 %"), said)
        self.assertIn("du temps mesuré (75 h sur 168).", Pages._week({"up7": .75, "known7_h": 75.2}, {}, self.NOW, "fr"))
        self.assertNotIn("%", Pages._week({"incidents": []}, {}, self.NOW, "nl"))      # never measured: no figure


class TestPreview(unittest.TestCase):
    def test_a_png_any_reader_opens(self):
        blank = preview.draw([], "Nord", ("good", "circle"), "En service")
        full = preview.draw([(50.85, 4.35, "critical", "cross", True)], "Tour \U0001f4e1 " + "W" * 200, ("critical", "cross"), "En panne", "Disponible 67 % du temps mesuré sur 7 jours",
                            (50.85, 4.35))
        self.assertNotEqual(blank, full)
        self.assertEqual(full[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual((int.from_bytes(full[16:20], "big"), int.from_bytes(full[20:24], "big")), (1200, 630))
        self.assertLess(len(full), 200_000)

    def test_the_share_of_a_repeater_is_never_cut(self):
        for t in T.values():
            self.assertLessEqual(len(preview.lines(t["avail"].format("100 %").rstrip("."), preview.COLUMN - 56)), 2)

    def test_lines(self):
        self.assertEqual(preview.lines("67 % sur 7 jours"), ["67 % sur 7 jours"])
        self.assertEqual(preview.lines("\U0001f4e1\U0001f50b"), [])
        self.assertEqual(preview.lines("Papa Delta_rp5(RRY36)"), ["Papa Delta_rp5", "(RRY36)"])
        long = preview.lines("x" * 500)
        self.assertEqual(len(long), 3)
        self.assertTrue(long[-1].endswith("…"))


if __name__ == "__main__":
    unittest.main()
