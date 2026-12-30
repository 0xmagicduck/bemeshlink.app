"""The privacy policy and legal notice: one page per dashboard language, built with the site, linked from every
public page, served at /privacy, and carrying no placeholder beyond the owner's config.legal keys."""
import contextlib
import html
import http.client
import io
import json
import re
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import nokey
from meshinsight import repeaters, scans
from meshinsight.api import Snapshot, serve
from meshinsight.config import DEFAULT_CONFIG, load_config
from meshinsight.pages import T
from meshinsight.render import (DEFAULT_LEGAL, PRIVACY_PAGES, WEB, _shell_links, privacy_values, render_api, render_community,
                                render_feedback, render_flash, render_privacy, render_repeater)
from meshinsight.support import CALLS_KEPT, CONSENTS_KEPT
from meshinsight.team import phone

ROOT = Path(__file__).resolve().parent.parent
ASSISTANT = {"assistant_toc", "assistant", "assistant_recipient", "assistant_storage"}   # empty while the assistant is off
SUPPORT = {"support_toc", "support", "support_storage", "support_recipient", "support_rights"}      # and while nobody can answer a request
IMAGES = {"images_toc", "images", "images_storage"}                                     # and while no image is shared
REPEATERS = {"repeaters_toc", "repeaters", "repeaters_storage"}                         # and while no repeater can be described
SCANS = {"scans_toc", "scans", "scans_storage", "scans_workers"}                        # nor scanned
CHANNELS = {"channels_toc", "channels", "channels_storage", "channels_published", "channels_stored"}   # one wording off, one on
COMPUTED = ASSISTANT | SUPPORT | IMAGES | REPEATERS | SCANS | CHANNELS | {
    "retention_observations", "retention_adverts", "retention_ciphertext", "wardrive_uploads", "feedback_clients", "feedback_votes",
    "compute_inactive", "private_receptions", "node_how", "node_erase",
    "sources", "source_names", "mqtt_journal"}   # set from the deployment's config


class TestPrivacyPage(unittest.TestCase):
    def test_tokens_are_the_documented_placeholders_and_languages_match(self):
        sections = {}
        for lang in PRIVACY_PAGES:
            body = (WEB / f"privacy.{lang}.html").read_text(encoding="utf-8")
            self.assertLessEqual(set(re.findall(r"\{\{(\w+)\}\}", body)), set(DEFAULT_LEGAL) | COMPUTED, lang)
            sections[lang] = re.findall(r'id="([\w-]+)"', body)
            for anchor in re.findall(r'href="#([\w-]+)"', body):
                self.assertIn(anchor, sections[lang], lang)
        self.assertEqual(sections["fr"], sections["en"])
        self.assertEqual(sections["fr"], sections["nl"])
        self.assertIn("legal", sections["fr"])

    def test_unset_owner_values_show_a_visible_marker(self):
        for lang, page in PRIVACY_PAGES.items():
            out = render_privacy(lang, DEFAULT_CONFIG)
            self.assertIn(f'<html lang="{lang}">', out)
            self.assertNotRegex(out, r"\{\{|__[A-Z_]+__")
            for key in set(DEFAULT_LEGAL) - {"company_number"}:   # optional: shown only when set
                self.assertIn(f"legal.{key}</mark>", out)
            self.assertNotIn("legal.company_number", out)
            self.assertIn(f'<link rel="canonical" href="https://bemeshlink.app/{"privacy" if lang == "fr" else page}">',
                          render_privacy(lang, DEFAULT_CONFIG, origin="https://bemeshlink.app"))
            self.assertIn('hreflang="fr" href="privacy"', out)   # the sitemap's /privacy is in its own set
            self.assertIn('class="legal-foot"', out)
            self.assertIn(f'href="{page}" hreflang="{lang}" lang="{lang}" aria-current="page"', out)
            self.assertIn("autoriteprotectiondonnees.be" if lang != "nl" else "gegevensbeschermingsautoriteit.be", out)
            self.assertNotIn("<script src", out)   # self-contained: nothing fetched from elsewhere

    def test_owner_values_and_retention_come_from_the_config(self):
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        cfg["legal"].update(controller="Jeanne <Test>", company_number="BE 0123.456.789", email="privacy@example.org", address="Rue X 1, 1000 Bruxelles",
                            log_retention="30 jours", transfers="clauses types")
        cfg["retention_days"] = None
        out = render_privacy("fr", cfg)
        self.assertNotIn('class="todo"', out)
        self.assertIn("Jeanne &lt;Test&gt;", out)
        self.assertIn('<a href="mailto:privacy@example.org">privacy@example.org</a>', out)
        self.assertIn("sans limite de durée", out)
        self.assertIn("Annonces (le paquet", out)
        self.assertIn("BE 0123.456.789", out)
        default = render_privacy("fr", DEFAULT_CONFIG)
        self.assertIn("Réceptions et paquets bruts : 7 jours", default)
        self.assertIn("vérification de sa signature et l’heure de l’horloge) : 60 jours", default)
        cfg["retention_days"] = 0
        zero = privacy_values("en", cfg)   # 0 deletes at once (prune)
        self.assertEqual(zero["retention_observations"], "0 days")
        self.assertEqual(zero["retention_adverts"], "60 days")

    def test_no_period_is_promised_before_the_configuration_sets_it(self):
        aged = {"ciphertext_days": 30, "wardrive": {"retention_days": 125}, "feedback": {"client_days": 2, "vote_days": 91},
                "compute": {"retention_days": 365}, "private_observers": {"retention_days": 181}}
        for lang, word in (("fr", "jours"), ("nl", "dagen"), ("en", "days")):
            unset, page = render_privacy(lang, {**DEFAULT_CONFIG, "retention_days": None}), render_privacy(lang, {**DEFAULT_CONFIG, "retention_days": None, **aged})
            for days in (30, 125, 2, 91, 365, 181):
                self.assertIn(f": {days} {word}", page.replace("\u00a0", " "), (lang, days))
                if days != 30:
                    self.assertNotIn(f" {days} {word}", unset.replace("\u00a0", " "), (lang, days))
        self.assertEqual(privacy_values("fr", {**DEFAULT_CONFIG, "retention_days": 7, "ciphertext_days": 30})["retention_ciphertext"], "7 jours")

    def test_owner_placeholders_are_listed_in_the_example_config(self):
        example = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        self.assertEqual(set(example["legal"]), set(DEFAULT_LEGAL))
        self.assertEqual(load_config(None)["legal"], DEFAULT_LEGAL)

    def test_merle_and_the_requests_are_described_only_where_they_are_served(self):
        cfg = {**load_config(None), "legal": {**DEFAULT_LEGAL, "email": "privacy@example.org"}}
        anchors = {}
        for ask, human in ((False, False), (True, False), (False, True), (True, True)):
            with nokey.awake() if ask else contextlib.nullcontext(), mock.patch.dict("os.environ", nokey.ADMIN if human else {}):
                for lang in PRIVACY_PAGES:
                    page = render_privacy(lang, cfg).replace("\u00a0", " ")
                    self.assertNotRegex(page, r"\{\w+\}\}?")
                    self.assertEqual(('<h2 id="assistant">' in page, "mi-merle" in page, "Merle" in page), (ask,) * 3, lang)
                    self.assertEqual(('<h2 id="support">' in page, "mi-support" in page), (human,) * 2, lang)
                    self.assertEqual("Anthropic" in page, ask, lang)
                    if human:
                        self.assertRegex(page, "90 (jours|dagen|days)")
                        self.assertIn("mailto:privacy@example.org", page[page.index('<h2 id="support">'):])
                    ids = re.findall(r'id="([\w-]+)"', page)
                    self.assertEqual(anchors.setdefault((ask, human), ids), ids, lang)
                    self.assertLessEqual(set(re.findall(r'href="#([\w-]+)"', page)), set(ids), lang)
        with mock.patch.dict("os.environ", nokey.ADMIN):
            self.assertIn("12 days", render_privacy("en", {**cfg, "support": {"retention_days": 12}}).replace("\u00a0", " "))

    def test_who_answers_a_request_follows_the_team_and_its_mailbox(self):
        """By web/privacy-team.json: an AI answers alone, and reads the mailbox, only where that is so."""
        alone = {"fr": "Aucune personne ne lit la réponse avant son envoi", "nl": "Niemand leest het antwoord voor het vertrekt", "en": "No person reads the answer before it is sent"}
        legal = {**DEFAULT_LEGAL, "controller": "Jeanne", "email": "privacy@example.org"}
        with tempfile.TemporaryDirectory() as tmp, nokey.awake(), mock.patch.dict("os.environ", nokey.ADMIN):
            password = Path(tmp) / "mail.key"
            password.write_text("nothing")
            for enabled, address, file in ((False, "team@example.org", password), (True, "", password), (True, "team@example.org", Path(tmp) / "none"),
                                           (True, "team@example.org", password), (True, "privacy@example.org", password)):
                on = enabled and address and file == password
                cfg = {**load_config(None), "legal": legal, "team": {"enabled": enabled, "mail": {"address": address}}}
                with mock.patch.dict("os.environ", MESHINSIGHT_MAIL_PASSWORD_FILE=str(file)):
                    for lang in PRIVACY_PAGES:
                        page = render_privacy(lang, cfg).replace("\u00a0", " ")
                        self.assertNotRegex(page, r"\{\w+\}\}?")
                        section, rights = (page[page.index(f'<h2 id="{name}">'):].split("<h2", 2)[1] for name in ("support", "rights"))
                        self.assertEqual((alone[lang] in section, "Jeanne" in section, bool(re.search("une IA|een AI|an AI", rights))), (enabled,) * 3, (lang, enabled))
                        for said in ("les demandes attendent|wachten de aanvragen|the requests wait", "aviez à l’écran\\.|op het scherm had\\.|had on screen\\."):      # stopped is not off; what else the agents get
                            self.assertEqual(bool(re.search(said, section)), enabled, (lang, said))
                        self.assertEqual("Hostinger" in page, bool(on), (lang, address))
                        self.assertEqual(bool(re.search("(?:sur|op|on the) internet", section)) and "https://trust.anthropic.com/subprocessors" in section, enabled, lang)
                        self.assertEqual("mailto:team@example.org" in section, bool(on) and address == "team@example.org", (lang, address))
                        self.assertIn("mailto:privacy@example.org", section)
                        self.assertEqual(page.count("mailto:"), page.count('<!--email_off--><a href="mailto:'), lang)
                        self.assertIn("mi-support-draft", page)

    def test_the_host_of_the_mailbox_is_named(self):
        with tempfile.TemporaryDirectory() as tmp, nokey.awake(), mock.patch.dict("os.environ", nokey.ADMIN):
            password = Path(tmp) / "mail.key"
            password.write_text("nothing")
            with mock.patch.dict("os.environ", MESHINSIGHT_MAIL_PASSWORD_FILE=str(password)):
                for box, google in (({}, False), ({"imap": "imap.gmail.com", "smtp": "smtp.gmail.com"}, True)):
                    for lang in PRIVACY_PAGES:
                        page = render_privacy(lang, {**load_config(None), "team": {"mail": {"address": "team@example.org", **box}}})
                        self.assertEqual(("Hostinger" in page, "Google Cloud EMEA Limited" in page), (not google, google), lang)

    def test_the_telephone_is_described_only_with_a_number(self):
        """By web/privacy-phone.json, which adds to what the team's section says, with the periods that the code keeps."""
        kept = f"{CALLS_KEPT // 86400} (jours|dagen|days).*{CONSENTS_KEPT / 86400 / 365.25:g} (ans|jaar|years).*{phone.CODE_S // 60} minu.* 1 (jour|dag|day)[ :.].*90 (jours|dagen|days)"
        cfg = {**load_config(None), "legal": {**DEFAULT_LEGAL, "controller": "Jeanne", "email": "privacy@example.org"}}
        with nokey.awake(), mock.patch.dict("os.environ", nokey.ADMIN):
            for enabled, number in ((True, ""), (False, "+3220000000"), (True, "+3220000000")):
                on, anchors = enabled and bool(number), {}
                for lang in PRIVACY_PAGES:
                    page = render_privacy(lang, {**cfg, "team": {"enabled": enabled, "phone": {"number": number}}}).replace("\u00a0", " ")
                    self.assertNotRegex(page, r"\{\w+\}\}?")
                    self.assertEqual([word in page for word in ("ElevenLabs", "<strong>OVH SAS</strong>", 'id="support-phone"', "<code>mi-support-code</code>")], [on] * 4, (lang, enabled, number))
                    ids = re.findall(r'id="([\w-]+)"', page)
                    self.assertEqual(anchors.setdefault(on, ids), ids, lang)
                    self.assertLessEqual(set(re.findall(r'href="#([\w-]+)"', page)), set(ids), lang)
                    if on:
                        section = page[page.index('<h2 id="support-phone">'):].split("<h2", 2)[1]
                        self.assertRegex(section, kept)
                        self.assertIn("Jeanne", section)
                        self.assertIn("mailto:privacy@example.org", section)

    def test_telegram_is_described_only_where_the_owner_answers_from_it(self):
        """By web/privacy-telegram.json, with a team or without one: each list of who receives a request names it, or no page has a word of it."""
        cfg = {**load_config(None), "legal": {**DEFAULT_LEGAL, "controller": "Jeanne", "email": "privacy@example.org"}}
        told = {"fr": ("pas chiffrée de bout en bout", "Il peut en manquer", "Votre texte, quand la demande", "remplace alors le texte", "art\\. 6\\.1\\.f",
                       "La réponse de l’éditeur, quand il l’écrit dans Telegram", "un lien que l’éditeur seul peut ouvrir, et la réponse de l’éditeur s’il l’écrit dans Telegram", "le bot retire de ses messages le texte déjà envoyé", "n’a pas pu vous être envoyé est effacé de la conversation après un jour"),
                "nl": ("niet end-to-end versleuteld", "Ze kan er missen", "Je tekst, als de aanvraag", "vervangt de tekst", "art\\. 6\\.1\\.f",
                       "Het antwoord van de uitgever, als hij het in Telegram schrijft", "een link die alleen de uitgever kan openen, en het antwoord van de uitgever als hij het in Telegram schrijft", "haalt de bot de tekst die al verstuurd was uit zijn berichten", "niet naar jou verstuurd kon worden, wordt na een dag uit het gesprek gewist"),
                "en": ("not end-to-end encrypted", "It can miss some", "Your text, when the request", "replaces the text", "Art\\. 6\\(1\\)\\(f\\)",
                       "The publisher's answer, when it is written in Telegram", "a link that the publisher alone can open are then sent, and the publisher's answer if it is written in Telegram", "the bot removes the text already sent from its messages", "could not be sent to you is deleted from the conversation after a day")}
        lists = "<dt>(?:Destinataires|Ontvangers|Recipients)</dt><dd>(.*?)</dd>"
        for on, room, crew, number in ((False, True, True, "+3220000000"), (True, False, True, ""), (True, True, False, ""), (True, True, True, ""), (True, True, True, "+3220000000")):
            anchors = []
            with nokey.awake() if crew else contextlib.nullcontext(), mock.patch.dict("os.environ", nokey.ADMIN if room else {}):
                for lang in PRIVACY_PAGES:
                    page = render_privacy(lang, {**cfg, "support": {"telegram": on}, "team": {"phone": {"number": number}}}).replace("\u00a0", " ")
                    with self.subTest(lang=lang, on=on, room=room, crew=crew, number=number):
                        self.assertNotRegex(page, r"\{\w+\}\}?")
                        anchors.append(re.findall(r'id="([\w-]+)"', page))
                        self.assertLessEqual(set(re.findall(r'href="#([\w-]+)"', page)), set(anchors[-1]))
                        self.assertEqual(("elegram" in page, 'id="support-telegram"' in page, "Telegram Messenger Inc." in page, "(EDPO)" in page), (on and room,) * 4)
                        if not on or not room:
                            continue
                        section = page[page.index('<h2 id="support-telegram">'):].split("<h2", 2)[1]
                        for said in told[lang]:
                            self.assertRegex(section, said)
                        self.assertIn("mailto:privacy@example.org", section)
                        self.assertEqual(bool(re.search("agent IA|AI-agent|AI agent", section)), crew)      # nobody else writes a summary
                        requests = page[page.index('<h2 id="support">'):page.index('<h2 id="recipients">')]
                        self.assertEqual(["#support-telegram" in one for one in re.findall(lists, requests)], [True] * (2 if number else 1))
            self.assertEqual(anchors[1:], anchors[:1] * 2)

    def test_shared_images_are_described_only_where_they_are_served(self):
        cfg, anchors = {**load_config(None), "legal": {**DEFAULT_LEGAL, "email": "privacy@example.org"}}, set()
        for on in (False, True):
            with mock.patch.dict("os.environ", {"BEMESH_IMAGES": "1" if on else ""}):
                for lang in PRIVACY_PAGES:
                    page = render_privacy(lang, cfg)
                    self.assertEqual(('<h2 id="images">' in page, 'href="#images"' in page, "bi-images" in page), (on,) * 3, lang)
                    self.assertNotIn("{{", page)
                    if on:
                        anchors.add(tuple(re.findall(r'id="([\w-]+)"', page)))
                        self.assertIn("mailto:privacy@example.org", page[page.index('<h2 id="images">'):page.index('<h2 id="bbs">')])
        self.assertEqual(len(anchors), 1)
        with mock.patch.dict("os.environ", {"BEMESH_IMAGES": "1"}):          # a report is kept as long as a request
            self.assertIn("12 days after it is closed", render_privacy("en", {**cfg, "support": {"retention_days": 12}}).replace("\u00a0", " "))

    def test_the_claimed_repeaters_are_described_only_where_they_are_served(self):
        cfg, anchors = {**load_config(None), "legal": {**DEFAULT_LEGAL, "email": "privacy@example.org"}}, set()
        for on, proof in ((False, True), (True, False), (True, True)):
            here = {**cfg, "repeaters": {"enabled": on}, "privacy": {**cfg["privacy"], "self_service": proof}, "support": {"retention_days": 12}}
            for path, lang in repeaters.PAGES.items():
                page = render_privacy(lang, here).replace("\u00a0", " ")
                self.assertEqual(('<h2 id="repeaters">' in page, 'href="#repeaters"' in page, "rp-mine" in page, f'href="{path}"' in page), (on and proof,) * 4, lang)
                self.assertNotRegex(page, r"\{\w+\}\}?")
                if on and proof:
                    anchors.add(tuple(re.findall(r'id="([\w-]+)"', page)))
                    section = page[page.index('<h2 id="repeaters">'):page.index('<h2 id="bbs">')]
                    self.assertIn("mailto:privacy@example.org", section)
                    self.assertRegex(section, "12 (jours|dagen|days)")          # a report is kept as long as a request
                    self.assertIn(html.escape(T[lang]["report"]), section)       # the words of the button
                    self.assertIn(PRIVACY_PAGES[lang] + "#repeaters", render_repeater(lang, here))
        self.assertEqual(len(anchors), 1)

    def test_the_scans_are_described_only_where_they_are_made(self):
        cfg = {**load_config(None), "legal": {**DEFAULT_LEGAL, "email": "privacy@example.org"}}
        for enabled, on in ((True, False), (False, True), (True, True)):
            for lang in PRIVACY_PAGES:
                page = render_privacy(lang, {**cfg, "repeaters": {"enabled": enabled, "scans": on}})
                found = ('<h2 id="scans">' in page, "<code>rp-scan</code>" in page, page.count('href="#scans"'))
                self.assertEqual(found, (True, True, 3) if enabled and on else (False, False, 0), lang)       # the list, and each time what the volunteers receive
                if enabled and on:
                    said = page[page.index('<h2 id="scans">'):page.index('<h2 id="bbs">')]
                    for number in (scans.LEAST, scans.MOST, scans.KEEP_S / 3600, scans.NOTE_S / 86400):
                        self.assertIn(f"{number:g}", said)
                    self.assertIn("Cloudflare", said)           # who keeps the photos meanwhile
                promise = {"fr": "ne (?:reçoit|reçoivent) que des données publiques", "nl": "krijg(?:t|en) alleen openbare gegevens", "en": "only receives? public data"}[lang]
                told = re.findall(rf".*{promise}.*", page)
                self.assertEqual((len(told), {'href="#scans"' in line for line in told}), (2, {enabled and on}), lang)

    def test_the_channels_change_what_the_page_promises(self):
        cfg, anchors = {**load_config(None), "legal": {**DEFAULT_LEGAL, "email": "privacy@example.org"}}, {}
        promise = {"fr": "Le contenu des messages n’est jamais publié.", "nl": "De inhoud van berichten wordt nooit gepubliceerd.",
                   "en": "Message contents are never published."}
        for on in (False, True):
            for lang in PRIVACY_PAGES:
                page = render_privacy(lang, {**cfg, "channels": {"enabled": on, "days": 5.0}})
                self.assertNotRegex(page, r"\{\w+\}\}?")
                self.assertEqual((promise[lang] in page, '<h2 id="channels">' in page, "bemeshlink-channels" in page), (not on, on, on), lang)
                ids = re.findall(r'id="([\w-]+)"', page)
                self.assertEqual(anchors.setdefault(on, ids), ids, lang)
                self.assertLessEqual(set(re.findall(r'href="#([\w-]+)"', page)), set(ids), lang)
                if on:
                    section = page[page.index('<h2 id="channels">'):]
                    self.assertIn("mailto:privacy@example.org", section[:section.index("<h2", 5)])
                    self.assertRegex(page, "5.(jours|dagen|days)")

    def test_the_address_is_left_readable(self):          # Cloudflare rewrites one outside these comments
        cfg = {**DEFAULT_CONFIG, "legal": {"email": "privacy@example.org"}}
        for lang in PRIVACY_PAGES:
            page = render_privacy(lang, cfg)
            self.assertEqual(page.count("mailto:"), page.count('<!--email_off--><a href="mailto:'), lang)
            self.assertEqual(page.count("mailto:"), page.count("</a><!--/email_off-->"), lang)

    def test_every_public_page_links_to_it(self):
        for page in (render_flash("fr"), render_api("fr"), render_feedback("fr")):
            self.assertIn('<a href="privacy.html#legal">Mentions légales</a>', page)
        for page in (render_flash("en"), render_api("en"), render_feedback("en")):
            self.assertIn('<a href="privacy.en.html#legal">Legal notice</a>', page)
        for lang, page in PRIVACY_PAGES.items():
            links = _shell_links({"code": "be"}, lang) + _shell_links({}, lang)
            self.assertEqual([link["href"] for link in links].count(page), 2)
        self.assertIn('href="/privacy.html"', render_community("/workers", {"workers": "/workers"}))
        self.assertIn("__LEGAL_LINKS__", (WEB / "belgium.html").read_text(encoding="utf-8"))

    def test_built_by_analyze_and_served(self):
        from meshinsight.cli import main
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            main(["--quiet", "--db", str(Path(tmp) / "mesh.db"), "analyze", "--out", str(Path(tmp) / "site")])
            for page in PRIVACY_PAGES.values():
                self.assertIn("legal.controller", (Path(tmp) / "site" / page).read_text(encoding="utf-8"))
            self.assertEqual(self._get(Path(tmp) / "site" / "report.json", "/privacy"),
                             (Path(tmp) / "site" / "privacy.html").read_bytes())
        caddy = (ROOT / "deploy" / "digitalocean" / "mesh.caddy").read_text(encoding="utf-8")
        public = re.search(r"@public path ([^\n]*)", caddy)[1].split()
        for page in PRIVACY_PAGES.values():
            self.assertIn(f"/{page}", public)
        self.assertRegex(caddy, r"handle /privacy \{\s*rewrite \* /privacy\.html")

    def _get(self, report, path):
        """GET path from `meshinsight serve` over report (the API serves the site's pages without Caddy)."""
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        threading.Thread(target=serve, args=(Snapshot(report), "127.0.0.1", port), daemon=True).start()
        for _ in range(100):
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", path)
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.getheader("Content-Type"), "text/html; charset=utf-8")
                return response.read()
            except OSError:
                time.sleep(0.05)
        self.fail("API did not start")


if __name__ == "__main__":
    unittest.main()


class PrivacyLocalizedValues(unittest.TestCase):
    def test_free_text_values_follow_the_page_language(self):
        cfg = {**DEFAULT_CONFIG, "legal": {**DEFAULT_LEGAL, "log_retention": {"fr": "30 jours", "en": "30 days"}}}
        self.assertEqual(privacy_values("fr", cfg)["log_retention"], "30 jours")
        self.assertEqual(privacy_values("nl", cfg)["log_retention"], "30 days")   # missing language: English

