"""The "my repeater" page (web/repeater.*): complete in three languages, the steps of the proof in order, the words and
limits of the service behind it, and nothing off the air ever read as markup."""
import html
import json
import re
import unittest

from meshinsight import repeaters as RP
from meshinsight.config import DEFAULT_CONFIG
from meshinsight.render import WEB, render_node, render_repeater

TEMPLATE, SCRIPT = ((WEB / name).read_text(encoding="utf-8") for name in ("repeater.html", "repeater.js"))
WORDS = {lang: json.loads((WEB / f"repeater.{lang}.json").read_text(encoding="utf-8")) for lang in ("fr", "nl")}


SCANNING = {**DEFAULT_CONFIG, "repeaters": {"enabled": True, "scans": True}, "privacy": {**DEFAULT_CONFIG["privacy"], "self_service": True}}


def body(lang, cfg=DEFAULT_CONFIG):
    return re.sub(r"<(script|style)\b.*?</\1>", "", render_repeater(lang, cfg), flags=re.S)


class PageTests(unittest.TestCase):
    def test_every_string_is_translated_and_no_key_is_dead(self):
        keys = {"advert"}        # the command, the same in every language
        for match in re.finditer(r'\b(?:alt|aria-label|placeholder|content)="([^"]+)"|>([^<>]+)<', TEMPLATE):
            if key := html.unescape(next(filter(None, match.groups()))).strip():
                keys.add(key)
        keys = keys - {"__SCANNER__"} | set(re.findall(r'\bT\("((?:[^"\\]|\\.)*)"\)', SCRIPT))
        self.assertEqual(SCRIPT.count("T(") - SCRIPT.count('T("'), 0)        # each one is seen above
        for lang, words in WORDS.items():
            self.assertEqual((sorted(keys - set(words) - {"advert"}), sorted(set(words) - keys)), ([], []), lang)
            for key, said in words.items():
                self.assertEqual(sorted(re.findall(r"\{\w+\}", key)), sorted(re.findall(r"\{\w+\}", said)), key)

    def test_the_three_languages_render(self):
        for path, lang in RP.PAGES.items():
            page = body(lang)
            self.assertIn(f'<html lang="{lang}"', page)
            self.assertIn(f'href="{path}" hreflang="{lang}" lang="{lang}" aria-current="page"', page)
            self.assertNotRegex(page, r"__[A-Z_]{2,}__")
            if lang != "en":
                for word in ("Your ", "Prove", "Give ", "Send ", "Next", "Save"):
                    self.assertNotIn(word, page)

    def test_the_scanner_is_there_only_where_it_is_on(self):
        for lang, words in {**WORDS, "en": {}}.items():
            off, on = render_repeater(lang, DEFAULT_CONFIG), render_repeater(lang, SCANNING)
            for part in ('id="rp-scan"', "var MODEL=", ".sc-cam"):
                self.assertEqual((part in off, part in on), (False, True), part)
            self.assertNotRegex(body(lang, SCANNING), r"__[A-Z_]{2,}__")
            self.assertEqual(on.count("const REPEATER_MESSAGES"), 1)
            if words:      # one dictionary for both scripts: a sentence they share is said the same way
                scanner = json.loads((WEB / f"scanner.{lang}.json").read_text(encoding="utf-8"))
                self.assertEqual({key: said for key, said in scanner.items() if words.get(key, said) != said}, {})
                self.assertIn(json.dumps(scanner["Scan it in 3D"], ensure_ascii=False), on)

    def test_the_steps_are_there_and_in_order(self):
        at = [TEMPLATE.index(f'id="{part}"') for part in ("rp-mine", "rp-search", "rp-pick", "rp-proof", "rp-steps", "rp-restore", "rp-form", "rp-link")]
        self.assertEqual(at, sorted(at))
        steps = re.search(r'<ol class="pg-steps" id="rp-steps">(.*?)</ol>', TEMPLATE, re.S)[1]
        self.assertEqual(len(re.findall(r"^      <li>", steps, re.M)), 5)
        self.assertEqual(len(re.findall("is-primary", steps)), 5)       # one yellow button each: only the current step is open
        self.assertIn("step(5)", SCRIPT)
        for gesture in ("get name", "set name ", "advert.zerohop", "get public.key", "get tx"):
            self.assertIn(gesture, TEMPLATE + SCRIPT)

    def test_a_name_is_never_markup_and_a_token_never_in_an_address(self):
        for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(word, SCRIPT)
        self.assertNotRegex(SCRIPT, r"\?[^\"`]*token=")
        self.assertIn('Authorization: "Bearer " + token', SCRIPT)

    def test_the_form_and_the_service_agree(self):
        fields = dict(re.findall(r'<(?:input|textarea|select) [^>]*name="(\w+)"([^>]*)>', TEMPLATE))
        self.assertEqual(set(fields), {*RP.WORDS, *RP.NUMBERS, "supply"})
        for name, most in RP.WORDS.items():
            self.assertIn(f'maxlength="{most}"', fields[name])
        for name, (low, high, decimals) in RP.NUMBERS.items():
            self.assertIn(f'min="{low}" max="{high}" step="{"any" if decimals else "1"}"', fields[name])
        self.assertEqual(tuple(re.findall(r'<option value="(\w+)">', TEMPLATE)), RP.SUPPLIES)
        for lang, words in RP.T.items():
            page = html.unescape(body(lang))
            for supply in RP.SUPPLIES:
                self.assertIn(f'<option value="{supply}">{words[supply]}</option>', page)
            for name in (*RP.WORDS, *RP.NUMBERS, "supply"):
                self.assertIn(f'<label for="rp-{name}">{words[name]}', page)

    def test_the_node_page_leads_to_it_only_while_it_is_served(self):
        for path, lang in RP.PAGES.items():
            self.assertNotIn(path, render_node(lang, DEFAULT_CONFIG))
            self.assertIn(f'href="{path}"', render_node(lang, {**DEFAULT_CONFIG, "repeaters": {"enabled": True}}))


if __name__ == "__main__":
    unittest.main()
