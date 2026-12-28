"""Where visitors see what an owner says of a repeater: its page to share, the menu and the flag the dashboard reads. The
description is never served from a cache, and nothing shows while the service is off."""
import contextlib
import io
import json
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from meshinsight import privacy
from meshinsight.cli import main
from meshinsight.config import load_config
from meshinsight.pages import CLAIM, FRESH, Pages
from meshinsight.render import WEB, _shell_links
from meshinsight.repeaters import Repeaters
from meshinsight.store import Store
from tests.test_pages import B, C, NOW, ORIGIN, PagesCase, ServedCase, report

NODE = shutil.which("node")
ROUTES = {"fr": "/relais/", "nl": "/repeater/", "en": "/relay/"}


class Owners:
    """What pages.py asks of repeaters.Repeaters: public(). ``said``: {key: rows}, changed under the pages' feet."""
    model = None

    def __init__(self, said):
        self.said, self.asked = said, []

    def public(self, key, lang, seen=""):
        self.asked.append((key, lang, seen) if seen else (key, lang))
        if isinstance(self.said, Exception):
            raise self.said
        rows = self.said.get(key, [])
        return {"key": key, "claimed": bool(rows), "sheet": {"hardware": "x"} if rows else None, "rows": rows, "updated": 1.0 if rows else None, "model": self.model}


def typed():
    value = report()
    for n in value["nodes"]:
        n["type"] = "repeater"
    return value


class PageTests(PagesCase):
    def setUp(self):
        super().setUp()
        self.write(typed())
        self.owners = Owners({C: [["Matériel", "Heltec <b>V3</b>"], ["Remarques", "Sur le mât\nde la grange"]]})
        self.pages = Pages(self.snapshot, ORIGIN, repeaters=self.owners)

    def test_the_owners_words_stay_words_and_can_be_reported(self):
        for lang, route in ROUTES.items():
            page = self.get(route + C)
            self.assertIn("<dt>Matériel</dt><dd>Heltec &lt;b&gt;V3&lt;/b&gt;</dd>", page)
            self.assertIn("<dd>Sur le mât\nde la grange</dd>", page)
            self.assertIn(f'data-to="/api/v1/repeaters/{C}/report"', page)
            self.assertIn((WEB / "relay.js").read_text(encoding="utf-8"), page)
            self.assertIn(f'<a href="{CLAIM[lang]}#key={C}">', page)
            self.assertNotIn("<!--", page)
            self.assertEqual(self.owners.asked[-1], (C, lang))

    def test_its_scan_is_shown_with_the_words(self):
        self.assertNotIn('<canvas', self.get("/relais/" + C))
        self.assertNotIn("MODEL=", self.get("/relais/" + C))
        self.owners.model = {"url": "/api/v1/repeaters/models/" + "a" * 32, "created": 1.0}
        for lang, words in (("fr", "Modèle 3D du répéteur"), ("nl", "3D-model van de repeater"), ("en", "3D model of the repeater")):
            page = self.get(ROUTES[lang] + C)
            self.assertIn(f'data-model="{self.owners.model["url"]}"><canvas tabindex="0" role="img" aria-label="{words}">', page)
            self.assertLess(page.index("var MODEL="), page.index("MODEL.viewer("))

    def test_a_repeater_nobody_described_only_offers_to(self):
        page = self.get("/relais/" + B)
        self.assertIn(f'<a href="/mon-repeteur#key={B}">Il est à vous ? Décrivez-le</a>', page)
        for absent in ('id="rl-described"', 'id="rl-reported"', "Signaler", "<!--"):
            self.assertNotIn(absent, page)

    def test_a_description_reported_or_hidden_is_gone_from_the_next_answer(self):
        cached = self.pages.respond("/relais/" + C, {})
        self.assertIn("Heltec", cached[0].decode())
        self.assertEqual(cached[2], "no-store")                 # nor kept by a browser, or by the site's proxy
        self.owners.said = {}
        body, _kind, fresh = self.pages.respond("/relais/" + C, {})       # same report: the page itself comes from the cache
        self.assertNotIn("Heltec", body.decode())
        self.assertEqual(fresh, FRESH)
        self.owners.said = {C: [["Matériel", "RAK4631"]]}
        self.assertIn("RAK4631", self.get("/relais/" + C))
        self.assertEqual(len(self.pages._cache), 1)

    def test_only_repeaters_and_rooms(self):
        for kind, shown in (("repeater", True), ("room", True), ("sensor", False), ("?", False)):
            value = typed()
            value["nodes"][2]["type"] = kind
            self.write(value)
            page = self.get("/relais/" + C)
            self.assertEqual(("Heltec" in page, "/mon-repeteur" in page), (shown, shown), kind)

    def test_the_publishers_address_reaches_the_service(self):
        self.get("/relais/" + C, seen="abc", utm_source="chat")
        self.assertEqual(self.owners.asked[-1], (C, "fr", "abc"))

    def test_the_page_does_not_depend_on_the_service(self):
        self.owners.said = sqlite3.OperationalError("down")
        page = self.get("/relais/" + C)
        self.assertIn("Ouvrir la fiche complète", page)
        self.assertNotIn("<!--", page)
        self.pages = Pages(self.snapshot, ORIGIN)               # off: as before
        page = self.get("/relais/" + C)
        for absent in ("/mon-repeteur", "Décrit par", "<!--"):
            self.assertNotIn(absent, page)

    def test_a_badge_and_the_network_page_never_ask(self):
        for path in (f"/badge/{C}.svg", f"/badge/{C}.png", "/statut"):
            self.assertEqual(self.pages.respond(path, {})[2], FRESH)
        self.assertEqual(self.owners.asked, [])

    @unittest.skipUnless(NODE, "needs Node.js")
    def test_the_report_button(self):
        run = subprocess.run([NODE, str(Path(__file__).parent / "js/relay.mjs"), str(WEB / "relay.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)


class ServedTests(ServedCase):
    """The service itself behind the page, over HTTP, with the headers a browser and the proxy obey."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.packets = Path(folder.name) / "mesh.db"
        Store(self.packets).close()
        self.service = Repeaters(Path(folder.name) / "repeaters.db", self.packets, privacy.Blocklist(self.packets, 0.0), load_config(None))
        self.options = {"repeaters": self.service}
        super().setUp()
        self.write(typed())
        self.packets_say(lambda conn, key: privacy.prove(conn, key, privacy.create_request(conn, key, "claim", NOW)["code"], NOW, 2))
        self.service.store.save(C, {"hardware": "Heltec V3"}, NOW)

    def packets_say(self, work, *args):
        with closing(privacy.connect(self.packets)) as conn, conn:
            work(conn, C, *args)

    def shown(self):
        status, head, body = self.ask("/relais/" + C)
        self.assertEqual((status, head["Cache-Control"], "ETag" in head), (200, "no-store", False) if "Heltec V3" in body else (200, FRESH, True))
        return "Heltec V3" in body

    def test_a_description_goes_the_moment_it_is_reported_hidden_or_without_an_owner(self):
        self.assertTrue(self.shown())
        self.service.store.move(C, "reported", ("live",))
        self.assertFalse(self.shown())
        self.service.store.move(C, "checked", ("reported",))
        self.assertTrue(self.shown())
        self.packets_say(privacy.block, "self", NOW)
        self.assertFalse(self.shown())          # the report still names the node: the owner's words do not wait for it
        self.packets_say(privacy.unblock, NOW)
        self.assertTrue(self.shown())
        self.packets_say(privacy.disown)
        self.assertFalse(self.shown())


class LinkTests(unittest.TestCase):
    def test_the_menu_links_to_the_page_only_when_it_is_served(self):
        for lang, page in CLAIM.items():
            for on in (False, True):
                links = [link["href"] for link in _shell_links({"code": "be", "repeater_page": on}, lang)]
                self.assertEqual(page in links, on)

    def test_the_configuration_tells_the_dashboard(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            folder = Path(tmp)
            for name, on in (("off", False), ("on", True)):
                (folder / "config.json").write_text(json.dumps({"repeaters": {"enabled": on}}))
                main(["--config", str(folder / "config.json"), "--quiet", "--db", str(folder / "mesh.db"), "analyze", "--out", str(folder / name)])
                self.assertIs(json.loads((folder / name / "report.json").read_text())["meta"]["region"]["repeater_page"], on)


if __name__ == "__main__":
    unittest.main()
