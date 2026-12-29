"""The support page (meshinsight/web/support.*): its words in three languages, what it sends and where, its story of a
request (under Node), and the whole page in headless Chromium against an invented server (opt-in:
MESHINSIGHT_BROWSER_TESTS=1; MESHINSIGHT_SCREENSHOTS keeps the pictures). It says nothing about Safari or a real phone.
`python3 tests/test_support_page.py 8123` serves the page with that server, to work on it by hand."""
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests import nokey                       # noqa: E402
from meshinsight import render as R          # noqa: E402
from meshinsight.assistant.service import VIEWS  # noqa: E402
from meshinsight.assistant.tools import AREAS, CATEGORIES  # noqa: E402
from meshinsight.compute import service  # noqa: E402
from meshinsight.images import PAGE_HEADERS  # noqa: E402
from meshinsight.support import TITLE, Store, Support, _words  # noqa: E402
from meshinsight.team import phone  # noqa: E402

NODE = shutil.which("node")
CHROMIUM = next((path for path in ("/usr/lib/chromium/chromium", shutil.which("chromium"), shutil.which("google-chrome")) if path and Path(path).exists()), None)
SECRET = "S" * 43
ANSWER = {"fr": "Le répéteur Colline est en panne depuis 14 h.\n\nSon dernier signe de vie date de 14:02 ; quatre voisins l’entendaient encore à midi. Sa fiche : https://bemeshlink.app/statut\n\nVérifiez d’abord son alimentation.",
          "nl": "De repeater Colline ligt sinds 14 uur uit.\n\nHij gaf om 14:02 voor het laatst een teken van leven. Zijn fiche: https://bemeshlink.app/toestand\n\nKijk eerst zijn voeding na."}
SAY = {"fr": ("Une question de panne : c’est pour toi, Bram.", "Tout est vérifié, je le poste."), "nl": ("Een vraag over een storing: voor jou, Bram.", "Alles klopt, ik doe het op de bus.")}


def rendered(number="", enabled=True):
    """The page in each language, on a server that has a team."""
    with nokey.awake(), patch.dict("os.environ", nokey.ADMIN):
        return {lang: R.render_support(lang, {"team": {"enabled": enabled, "phone": {"number": number}}}) for lang in ("fr", "nl", "en")}


def journey(start, lang="fr", pace=9.0, by="site"):
    """What the team would do with a question about an outage: the steps of docs/superpowers/specs/2026-12-28-support-team-design.md."""
    pick, done = SAY.get(lang, SAY["fr"])
    acts = [("lotte", "arrive", {"by": by}), ("lotte", "collect", {}), ("lotte", "read", {}), ("lotte", "pass", {"to": "bram", "say": pick}), ("bram", "read", {}),
            ("bram", "search", {"what": "search_site"}), ("bram", "ask", {"what": "incidents"}), ("bram", "ask", {"what": "relay"}), ("bram", "write", {}),
            ("bram", "pass", {"to": "nora"}), ("nora", "check", {}), ("nora", "send", {"by": by, "say": done}), ("nora", "sent", {"by": by})]
    return [{"id": i + 1, "at": start + i * pace, "agent": agent, "action": action, **more} for i, (agent, action, more) in enumerate(acts)]


class Fake:
    """The API of the plan, in memory. ``pace``: seconds between two steps of a request being handled. The browser's script
    changes it through /fake: what the team is, what is refused, whether streams open."""
    def __init__(self, folder, team=True, pace=1.0):
        self.folder, self.pace, self.threads, self.paths, self.bodies = Path(folder), pace, {}, [], []
        self.about = {"typical_h": 0.1, "retention_days": 90, "accepting": True, "team": {"open": True, "busy": ["ines"], "mail": "support@example.org"} if team else None}
        self.refuse, self.streams, self.changed = {}, True, threading.Condition()
        self.codes, self.waiting, self.slow = [], [], 0       # the secret of each code asked for, in order; of those not typed yet; seconds before a request is read
        self.pages = {line: rendered("+3220000000" if line else "") for line in (False, True)}

    def thread(self, secret, lang="fr", message="Le répéteur Colline ne répond plus depuis ce midi. Est-ce une panne ?", ago=7200.0, stage="team", state="waiting", category="data", steps=(), more=(), **sent):
        start = time.time() - ago
        self.threads[secret] = {"state": state, "category": category, "lang": lang, "created": start, "updated": start, "closed_by": None, "expires": None, "notify": False, "stage": stage, "title": _words(message, TITLE),
                                "steps": [{**step, "at": start + step["at"]} for step in steps], "sent": {"contact": "", "context": {}, "transcript": [], **sent},
                                "messages": [{"id": 1, "from": "visitor", "at": start, "text": message}, *({"id": i + 2, **one, "at": start + one["at"]} for i, one in enumerate(more))]}
        return self.threads[secret]

    def answered(self, secret, lang="fr", **more):
        steps = journey(1, lang)
        return self.thread(secret, lang, steps=steps, stage="done", state="answered", more=[{"from": "agent", "agent": "bram", "at": steps[-1]["at"] - .5, "text": ANSWER[lang]}], **more)

    def tell(self, change):
        with self.changed:
            change()
            self.changed.notify_all()

    def call(self, acts):
        """What the caller who typed the last code does, one word after the other: ring, talk (to Lotte) or an agent's name, letter (a request,
        and the end), nothing (the end), erase."""
        now = time.time()

        def step(agent, action):
            thread["steps"].append({"id": len(thread["steps"]) + 1, "at": now, "agent": agent, "action": action})
            self.about["team"]["busy"] = [agent] if action == "talk" else []
        for act in acts:
            secret = self.codes[-1]
            self.waiting = [one for one in self.waiting if one != secret]
            thread = self.threads.get(secret) or self.thread(secret, message="(Appel téléphonique.)", ago=0, category="help")
            if act == "erase":
                self.tell(lambda: self.threads.pop(secret))
            elif act in ("letter", "nothing"):
                step(thread["steps"][-1]["agent"], "hangup")
                if act == "letter":
                    thread["messages"].append({"id": 2, "from": "visitor", "at": now, "text": "Le répéteur Colline ne répond plus depuis midi."})
                    threading.Thread(target=self.work, args=(secret, 2), daemon=True).start()
                else:
                    step("lotte", "close")
                    thread.update(state="closed", stage="done", closed_by="agent", expires=now + 90 * 86400)
            else:
                step({"ring": "lotte", "talk": "lotte"}.get(act, act), "ring" if act == "ring" else "talk")
        self.tell(lambda: None)

    def work(self, secret, skip=0):
        """Handle the request as the team would. ``skip``: the steps that a call already was."""
        thread = self.threads[secret]
        first = thread["steps"][-1]["id"] - skip if thread["steps"] else 0
        for step in journey(0, thread["lang"])[skip:]:
            time.sleep(self.pace)
            if secret not in self.threads or thread["state"] == "closed":
                return

            def change(step=step):
                step.update(id=first + step["id"], at=time.time())
                thread["steps"].append(step)
                self.about["team"]["busy"] = [step["agent"]]
                if step["action"] == "sent":
                    thread["messages"].append({"id": len(thread["messages"]) + 1, "from": "agent", "agent": "bram", "at": time.time(), "text": ANSWER.get(thread["lang"], ANSWER["fr"])})
                    thread.update(state="answered", stage="done")
            self.tell(change)

    def server(self, port=0):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass

            def send(self, status, body, kind="application/json", headers=()):
                body = json.dumps(body).encode() if kind == "application/json" else body
                self.send_response(status)
                for name, value in (("Content-Type", kind), ("Content-Length", str(len(body))), *dict(headers).items()):
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.answer("GET")

            def do_POST(self):
                self.answer("POST", json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

            def do_DELETE(self):
                self.answer("DELETE")

            def answer(self, method, body=None):
                url = urlsplit(self.path)
                fake.paths.append(self.path)
                fake.bodies.append(body)
                if url.path == "/support":
                    lang = parse_qs(url.query).get("lang", ["fr"])[0]
                    return self.send(200, fake.pages[bool((fake.about["team"] or {}).get("phone"))][lang].encode(), "text/html; charset=utf-8", PAGE_HEADERS)
                if url.path == "/fake":
                    fake.about.update(body.pop("about", {}))
                    fake.call(body.pop("call", []))
                    vars(fake).update(body)
                    return self.send(200, {})
                file = fake.folder / url.path.lstrip("/")
                if url.path.startswith("/vendor/"):
                    kind = {".js": "text/javascript", ".webp": "image/webp"}.get(file.suffix, "application/octet-stream")
                    return self.send(200, file.read_bytes(), kind) if file.is_file() else self.send(404, {})
                if not url.path.startswith("/api/v1/support"):
                    return self.send(404, {})
                part, secret = url.path[len("/api/v1/support"):], (self.headers.get("Authorization") or "")[7:]
                if code := fake.refuse.get(f"{method} {part}"):
                    return self.send(429 if code == "rate" else 503, {"error": code, "code": code})
                if part == "":
                    if method == "GET":
                        return self.send(200, fake.about)
                    if body["secret"] not in fake.threads:
                        fake.thread(body["secret"], body["lang"], body["message"], 0, "team" if fake.about["team"] and body.get("team") is True else "person", category=body["category"],
                                    **{key: body[key] for key in ("contact", "context", "transcript") if key in body})
                        if fake.threads[body["secret"]]["stage"] == "team":
                            threading.Thread(target=fake.work, args=(body["secret"],), daemon=True).start()
                    return self.send(200, fake.threads[body["secret"]])
                if part == "/phone" and fake.about["team"].get("phone"):
                    if body["secret"] in fake.threads:
                        return self.send(409, {"error": "exists", "code": "exists"})
                    fake.codes.append(body["secret"])
                    fake.waiting = [*fake.waiting, body["secret"]]
                    return self.send(200, {"number": fake.about["team"]["phone"]["number"], "code": f"{482912 + len(fake.codes)}", "expires": time.time() + phone.CODE_S})
                time.sleep(fake.slow)
                thread = fake.threads.get(secret)
                if thread is None:
                    return self.send(404, {"error": "Unknown request", "code": "waiting" if secret in fake.waiting else "unknown"})
                if part == "/thread/live":
                    return self.live(secret, thread, int(parse_qs(url.query)["after"][0])) if fake.streams else self.send(503, {"code": "busy"})
                if method == "DELETE":
                    del fake.threads[secret]
                    return self.send(200, {"ok": True})
                if part == "/thread/close":
                    fake.tell(lambda: thread.update(state="closed", closed_by="visitor", expires=time.time() + 90 * 86400))
                elif method == "POST":
                    def write():
                        thread["messages"].append({"id": len(thread["messages"]) + 1, "from": "visitor", "at": time.time(), "text": body["text"]})
                        thread.update(state="waiting", stage="team")

                    def hold():         # after the answer to this call, as the team does it
                        time.sleep(1)
                        fake.tell(lambda: (thread.update(stage="person"),
                                           thread["steps"].append({"id": thread["steps"][-1]["id"] + 1, "at": time.time(), "agent": "lotte", "action": "hold", "why": "person"})))
                    fake.tell(write)
                    if "personne" in body["text"]:
                        threading.Thread(target=hold, daemon=True).start()
                    else:
                        threading.Thread(target=fake.work, args=(secret,), daemon=True).start()
                self.send(200, thread)

            def live(self, secret, thread, after):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.end_headers()

                def event(name, data):
                    self.wfile.write(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode())
                try:
                    event("hello", {"after": after, "busy": fake.about["team"]["busy"]})
                    standing = lambda: (thread["state"], thread["stage"], len(thread["messages"]))
                    state = standing() if thread["stage"] == "team" else None      # as office.py: Team.live
                    while fake.streams and secret in fake.threads:
                        fresh = [step for step in thread["steps"] if step["id"] > after]
                        for step in fresh:
                            event("step", step)
                            event("office", {"busy": fake.about["team"]["busy"]})
                            after = step["id"]
                        if standing() != state:
                            state = standing()
                            event("thread", {})
                        self.wfile.write(b": ping\n\n")
                        with fake.changed:
                            fake.changed.wait(1)
                except OSError:
                    pass
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server


def stub(folder, still=None):
    """The page with a flat drawing in place of the 3D office, its files written to ``folder``: what to patch in render."""
    assets = {name: f"vendor/office-{name.replace('.', '-1.')}" for name in ("room.bin", "still-day.webp", "still-night.webp")}
    (folder / "vendor").mkdir(exist_ok=True)
    for name, path in assets.items():
        shutil.copy(still if still and name.startswith("still") else R.WEB / "vendor/message-journey-1.webp", folder / path)
    script = ROOT / "tests/js/office_stub.js"
    R._vendor(folder, "office", script.read_text(encoding="utf-8"))
    return patch.multiple(R, OFFICE=assets, OFFICE_SCRIPT=script)


# what team.admin() says of a team at rest, without a mailbox or a telephone
CREW = {"paused": True, "shut": "pause", "busy": [], "cases": {}, "errors": [], "model": "m", "mail": None, "mail_off": None, **dict.fromkeys(("usd_today", "usd_month"), 0), **dict.fromkeys(("daily_usd", "monthly_usd", "case_usd"), 1)}


class PageTests(unittest.TestCase):
    def test_every_string_is_translated_and_no_key_is_dead(self):
        template, section, script = ((R.WEB / name).read_text(encoding="utf-8") for name in ("support.html", "support-phone.html", "support.js"))
        template = template.replace("__PHONE__", section)
        keys = {html.unescape(key) for match in re.finditer(r'\b(?:alt|aria-label|title|placeholder|content)="([^"]+)"|>([^<>]+)<', template)
                if (key := next(filter(None, match.groups())).strip())}
        keys |= set(re.findall(r'\bT\("((?:[^"\\]|\\.)*)"\)', script))
        for lang in ("fr", "nl"):
            page, line = (json.loads((R.WEB / f"{name}.{lang}.json").read_text(encoding="utf-8")) for name in ("support", "support-phone"))
            messages = page | line
            self.assertEqual((sorted(keys - set(messages)), sorted(set(messages) - keys), set(page) & set(line)), ([], [], set()), lang)
            for key, said in messages.items():
                self.assertEqual(sorted(re.findall(r"\{\w+\}", key)), sorted(re.findall(r"\{\w+\}", said)), key)
            self.assertNotIn("—", json.dumps([template, script, messages], ensure_ascii=False))

    def test_the_telephone_is_on_the_page_only_with_a_number(self):
        for number, enabled in (("", True), ("+3220000000", False), ("+3220000000", True)):
            for lang, page in rendered(number, enabled).items():
                on = bool(number) and enabled
                self.assertEqual([page.count(mark) for mark in ('id="su-phone"', f'href="/{R.PRIVACY_PAGES[lang]}#support-phone"', ".su-digits b {")], [on] * 3, (lang, number, enabled))
                for key, said in ({} if lang == "en" else json.loads((R.WEB / f"support-phone.{lang}.json").read_text(encoding="utf-8"))).items():
                    self.assertEqual(R._script_json(said) in page or html.escape(said) in page, on, (key, number, enabled))
        self.assertIn(f"const CODE_S = {phone.CODE_S};", (R.WEB / "support.js").read_text(encoding="utf-8"))

    def test_an_erased_call_is_told_as_on_the_line(self):
        script = (R.WEB / "support.js").read_text(encoding="utf-8")
        ended, = re.findall(r'"#ended"\) state\(.+T\("(.+)"\)', script)
        for lang in ("fr", "nl", "en"):
            told = ended if lang == "en" else json.loads((R.WEB / f"support.{lang}.json").read_text(encoding="utf-8"))[ended]
            supplier, delay = phone.ERASED[lang].split(". ")[-2], {"fr": "d’ici un jour", "nl": "binnen een dag", "en": "within a day"}[lang]
            self.assertTrue(supplier.endswith(delay) and told.endswith(f"{delay}."), told)
            # who hung up before key 1 reached no supplier
            self.assertIn({"fr": "Si vous avez parlé,", "nl": "Als je iets zei,", "en": "If you did speak,"}[lang], told)

    def test_the_owner_reads_what_merle_was_asked_in_the_same_words(self):
        page, room = ((R.WEB / name).read_text(encoding="utf-8") for name in ("support.js", "support-admin.js"))
        french = json.loads((R.WEB / "support.fr.json").read_text(encoding="utf-8"))
        public = dict(re.findall(r'(\w+): T\("([^"]+)"\)', re.search(r"const ASKED = \{(.+?)\};", page, re.S)[1]))
        self.assertEqual(dict(re.findall(r'(\w+): "([^"]+)"', re.search(r"const asked = \{(.+?)\};", room, re.S)[1])), {tool: french[words] for tool, words in public.items()})

    def test_no_subject_is_chosen_for_the_visitor(self):
        for lang, first in (("fr", "Choisissez un sujet"), ("nl", "Kies een onderwerp"), ("en", "Choose a subject")):
            subjects = re.findall(r'<option value="(\w*)">([^<]+)</option>', R.render_support(lang))
            self.assertEqual((subjects[0], [value for value, _ in subjects[1:]]), (("", first), list(CATEGORIES)))

    def test_it_says_first_that_it_is_an_ai(self):
        for lang, said in (("fr", ("agents IA", "peuvent se tromper", "demander une personne")), ("nl", ("AI-agents", "zich vergissen", "een mens vragen")), ("en", ("AI agents", "can be wrong", "ask for a person"))):
            page = R.render_support(lang)
            first = re.search(r'<h1 class="page-title">Support</h1>\s*<p[^>]*>([^<]+)</p>', page)[1]
            for words in said:
                self.assertIn(words, html.unescape(first), lang)
            self.assertLess(page.index(first), page.index('id="su-stage"'))        # before the people of the picture are met
            self.assertEqual(json.loads((R.WEB / f"support.{lang}.json").read_text(encoding="utf-8"))["{name} (AI)"] if lang != "en" else "{name} (AI)", "{name} (IA)" if lang == "fr" else "{name} (AI)")

    def test_one_of_the_family(self):
        for lang, home in (("fr", "/"), ("nl", "/nl"), ("en", "/en")):
            page = R.render_support(lang)
            text = re.sub(r"<script.*?</script>", "", page, flags=re.S)
            self.assertIn(f'<html lang="{lang}"', page)
            self.assertEqual((len(re.findall("<h1", page)), page.count('id="content"'), len(re.findall('rel="canonical"', page))), (1, 1, 1))
            self.assertIn(f'<a class="pg-home" href="{home}"', page)
            self.assertIn('<meta name="robots" content="noindex">', page)
            self.assertNotRegex(text, r"__[A-Z_]{2,}__")
            self.assertIn(f'href="/{R.PRIVACY_PAGES[lang]}#support"', page)
            self.assertIn(f'<a href="/support?lang={lang}" hreflang="{lang}" lang="{lang}" aria-current="page"', page)      # /support alone follows the browser
            places = json.loads(html.unescape(re.search(r'data-places="([^"]+)"', page)[1]))         # what was on screen, never by its id
            self.assertLessEqual({*VIEWS, *AREAS}, set(places))
            self.assertEqual((places["repeaters"], places["be-wlg"]), {"fr": ("Répéteurs", "Liège"), "nl": ("Repeaters", "Luik"), "en": ("Repeaters", "Liège")}[lang])
            self.assertNotRegex(page, r'<(?:script|link rel="(?!canonical|alternate)|img|iframe|source)[^>]+(?:src|href)="https?:')
        with patch.dict("os.environ", clear=True):
            self.assertIn("/support?lang=nl", [link["href"] for link in R._shell_links({"code": "be", "support_page": True}, "nl")])
            self.assertNotIn("/support?lang=nl", [link["href"] for link in R._shell_links({"code": "be"}, "nl")])

    def test_nobody_s_text_is_markup_and_no_secret_is_in_an_address(self):
        script = (R.WEB / "support.js").read_text(encoding="utf-8")
        self.assertNotRegex(script, r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|createContextualFragment|\beval\(")
        self.assertNotRegex(script, r"https?://(?!bemeshlink\.app)[\w.-]+")
        addresses = re.findall(r"(?:fetch|call)\(([^,)]*)", script)
        self.assertGreater(len(addresses), 6)
        for address in addresses:
            self.assertNotIn("secret", address)
        self.assertEqual(re.findall(r"[^\n]*\$\{open\.secret\}[^\n]*", script), [line for line in script.splitlines() if "/support#support=${open.secret}" in line])      # the private link: after the #

    def test_the_office_is_published_under_the_name_the_page_gives(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            with stub(folder):
                page = R.render_support("fr")
                files = json.loads(html.unescape(re.search(r'data-office="([^"]+)"', page)[1]))
                self.assertRegex(files["script"], r"^/vendor/office-1\.[0-9a-f]{12}\.js$")
                for path in (files["script"], *files["assets"].values()):
                    self.assertTrue((folder / path[1:]).is_file(), path)
                self.assertIn("--day:url(/vendor/office-still-day-1.webp)", page)
        with patch.multiple(R, OFFICE={}, OFFICE_SCRIPT=Path("/nowhere")):         # not built yet: a page of text
            files = json.loads(html.unescape(re.search(r'data-office="([^"]+)"', R.render_support("fr"))[1]))
            self.assertEqual(files, {"script": None, "assets": {}})

    def test_every_file_of_the_office_can_be_kept_for_good(self):
        files = json.loads((R.WEB / "office.json").read_text(encoding="utf-8"))
        for name, file in files.items():
            self.assertRegex(file, r"^office-[a-z]+(-[a-z]+)*-\d+\.(bin|webp)$")          # mesh.caddy: @vendor, api.py: VENDOR_TYPES
            self.assertEqual(re.sub(r"^office-(.+)-\d+\.", r"\1.", file), name)
        if (R.WEB / "vendor/office-room-1.bin").is_file():
            self.assertEqual([file for file in files.values() if not (R.WEB / "vendor" / file).is_file()], [])

    @unittest.skipUnless(NODE, "Node.js is not installed")
    def test_the_owner_knows_when_a_reply_cannot_leave_by_mail(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "support.db")
            for n, by in ((1, "site"), (2, "mail")):
                store.create(str(n) * 43, by, {"category": "help", "message": "Bonjour", "lang": "fr", "contact": "jean@example.be", "context": {}, "transcript": []}, 5.0)
                with closing(store.connect()) as db, db:
                    store._step(db, n, "lotte", "arrive", 5.0, by=by)
            room, box = Support(store, {"retention_days": 90}, "a" * 43, None), {"address": "mail@example.org", "trouble": {}, "checked": 5.0, "waiting": 0, "unread": 2, "unsure": [], "failed": [], "left": {}}
            for crew, off in ((None, True), ({**CREW, "phone": None}, True), ({**CREW, "mail": box}, False)):
                said = self.owner(room, crew)
                self.assertEqual({n: "Boîte mail" in one["facts"] for n, one in said["threads"].items()}, {"1": False, "2": off})
                self.assertNotRegex(json.dumps(said, ensure_ascii=False), "(?i)téléphone|appel")
            self.assertIn("2 lettres attendent l’équipe", said["facts"][1])

    def owner(self, room, crew):
        """What the owner reads in /admin."""
        page = {"inbox": {**room.admin(), "team": crew}, "threads": {n: room.admin(n) for n in (1, 2)}}
        run = subprocess.run([NODE, str(ROOT / "tests/js/support_admin.mjs"), str(R.WEB)], input=json.dumps(page), capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    @unittest.skipUnless(NODE, "Node.js is not installed")
    def test_the_owner_reads_the_line_and_what_came_by_telephone(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "support.db")
            for n in (1, 2):
                store.create(str(n) * 43, "x", {"category": "help", "message": "Bonjour", "lang": "fr", "contact": "", "context": {}, "transcript": []}, 5.0)
            with closing(store.connect()) as db, db:
                for at, (agent, action, more) in enumerate((("lotte", "ring", {}), ("lotte", "talk", {}), ("lotte", "talk", {}), ("bram", "talk", {}), ("bram", "hangup", {}), ("nora", "sent", {"by": "site"}))):
                    store._step(db, 1, agent, action, 5.0 + at, **more)
                for agent, action, by in (("lotte", "arrive", "phone"), ("nora", "sent", "site")):
                    store._step(db, 2, agent, action, 5.0, by=by)
            room = Support(store, {"retention_days": 90}, "a" * 43, None)
            line = {"number": "+3220000000", "open": True, "shut": None, "minutes": 62.4, "calls_today": 1, "model": None, "monthly_minutes": 600, "max_minutes": 10, "daily_calls": 6}
            said = self.owner(room, {**CREW, "paused": False, "shut": None, "phone": line})
            self.assertEqual(said["facts"][2:], ["|Téléphone +3220000000 : ouvert|62,4 sur 600 minutes ce mois-ci, 1 appel en 24 heures, 10 minutes au plus par appel"])
            self.assertEqual(said["threads"]["1"]["steps"], ["Le téléphone de Lotte sonne", "Lotte est en ligne", "Lotte est en ligne", "Bram prend l’appel", "Bram raccroche", "La réponse est sur le site"])
            self.assertEqual(said["threads"]["2"]["steps"], ["La demande arrive par téléphone", "La réponse s’écoute en rappelant"])
            for n, contact in (("1", "Aucun"), ("2", "Aucun : la réponse s’écoute en rappelant, avec le numéro de dossier")):
                facts = said["threads"][n]["facts"]
                self.assertRegex(facts[facts.index("Reçue") + 1], ", par téléphone$")
                self.assertEqual(facts[facts.index("Contact") + 1], contact)
            for shut, words in (("busy", "en communication"), ("minutes", "fermé, les minutes du mois sont épuisées"), ("budget", "fermé, sa part du budget est dépensée"), ("a reason of tomorrow", "fermé")):
                said = self.owner(room, {**CREW, "shut": None, "phone": {**line, "open": False, "shut": shut, "model": "claude"}})
                self.assertRegex(said["facts"][2], rf"^\|Téléphone \+3220000000 : {words}\|.+ par appel\. Modèle : claude$")
                self.assertEqual("le téléphone est fermé" in said["summary"], shut != "busy")

    @unittest.skipUnless(NODE, "Node.js is not installed")
    def test_the_owner_links_and_unlinks_telegram(self):
        """A word on each state of the bot, a link that is given once, and a question before the account is forgotten."""
        with tempfile.TemporaryDirectory() as directory:
            room = Support(Store(Path(directory) / "support.db"), {"retention_days": 90}, "a" * 43, None)

            def read(telegram, *clicks, crew=None):
                inbox = {**room.admin(), "team": crew, "telegram": telegram}
                run = subprocess.run([NODE, str(ROOT / "tests/js/support_admin.mjs"), str(R.WEB)], input=json.dumps({"inbox": inbox, "threads": {}, "clicks": [(click, {**inbox, **answer} if answer else None) for click, answer in clicks]}),
                                     capture_output=True, text=True, timeout=60)
                self.assertEqual(run.returncode, 0, run.stderr)
                said = json.loads(run.stdout)
                return said["telegram"], said["verdict"]
            now = time.time()
            bot = {"bot": "example_bot", "linked": False, "away": False, "at": now, "error": None, "code_until": None}
            self.assertEqual(read(None), ([None], ""))          # off: nothing at all, with or without a team
            self.assertEqual(read(None, crew={**CREW, "phone": None})[0], [None])
            made = {"link": "https://t.me/example_bot?start=" + "c" * 22, "expires": now + 600}
            states, verdict = read(bot, ("telegram-link", made))
            self.assertEqual((states[0]["level"], states[0]["buttons"], states[0]["link"], verdict), ("off", ["link"], None, ""))
            self.assertEqual((states[1]["buttons"], states[1]["link"]), ([], ["Ouvrir @example_bot dans Telegram", made["link"]]))
            self.assertRegex(states[1]["says"], r"« Démarrer »\. Il sert une fois, jusqu’à \d\d:\d\d \(encore 10 min\)\.$")
            states, _ = read({**bot, "code_until": now + 300})        # made before this page was opened: the server only has its hash
            self.assertEqual((states[0]["buttons"], states[0]["link"]), (["link"], None))
            self.assertRegex(states[0]["says"], r"^Un lien attend d’être ouvert, jusqu’à \d\d:\d\d \(encore 5 min\)\. S’il est perdu")
            self.assertEqual(read({**bot, "code_until": now - 1})[0], read(bot)[0])
            linked = {**bot, "linked": True, "at": now - 30}
            states, _ = read(linked, ("telegram-unlink", None), ("telegram-no", None), ("telegram-unlink", None), ("telegram-yes", {"telegram": bot}))
            self.assertRegex(states[0]["says"], r"^Relié au bot @example_bot, avec le son\. Telegram a répondu il y a 3\d s\.$")
            self.assertEqual([one["buttons"] for one in states], [["unlink"], ["yes", "no"], ["unlink"], ["yes", "no"], ["link"]])
            self.assertRegex(states[1]["says"], "Délier votre compte.*plus de 48 heures.*supprimez la conversation")        # what a bot may not erase any more
            self.assertIn("sans son (/absent)", read({**linked, "away": True})[0][0]["says"])
            for error, word in (("key", "@BotFather, supprimez telegram.key"), ("elsewhere", "reste plus d’une minute, quelqu’un a la clé"), ("network", "ne répond plus"), ("blocked", "Débloquez-le"), ("error", "le journal dit laquelle"), ("a word of tomorrow", "en panne (a word of tomorrow)")):
                for one, buttons in ((bot, []), ({**bot, "bot": None, "at": None}, []), (linked, ["unlink"])):
                    states, verdict = read({**one, "error": error})
                    self.assertEqual((states[0]["level"], states[0]["buttons"], verdict), ("down", buttons, "Telegram est en panne"))
                    self.assertIn(word, states[0]["says"])
                    self.assertEqual("Telegram a répondu" in states[0]["says"], one["at"] is not None)
                    self.assertNotIn("pas encore répondu", states[0]["says"])      # refusing a key is an answer
            self.assertEqual(read({**bot, "bot": None, "at": None})[0][0], {"level": "off", "says": "Le serveur n’a pas encore joint Telegram.", "link": None, "buttons": []})

    @unittest.skipUnless(NODE, "Node.js is not installed")
    def test_the_story_of_a_request(self):
        run = subprocess.run([NODE, str(ROOT / "tests/js/support.mjs"), str(R.WEB / "support.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


def chromium(test, folder):
    """A headless Chromium for one test; the address its script drives it at."""
    browser = subprocess.Popen([CHROMIUM, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={folder / 'profile'}", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                                "--use-angle=gl-egl", "--ignore-gpu-blocklist", "--hide-scrollbars", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    test.addCleanup(browser.wait)
    test.addCleanup(browser.kill)
    ws = next(match[0] for line in browser.stderr if (match := re.search(r"ws://\S+", line)))
    threading.Thread(target=browser.stderr.read, daemon=True).start()
    return ws


@unittest.skipUnless(os.environ.get("MESHINSIGHT_BROWSER_TESTS") == "1" and NODE and CHROMIUM, "set MESHINSIGHT_BROWSER_TESTS=1 with Chromium and Node.js")
class BrowserTests(unittest.TestCase):
    def test_the_whole_page(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        folder = Path(directory.name)
        shots = Path(os.environ.get("MESHINSIGHT_SCREENSHOTS") or folder)
        shots.mkdir(parents=True, exist_ok=True)
        with stub(folder, os.environ.get("MESHINSIGHT_STILL")):
            fake = Fake(folder, pace=.25)
        fake.answered(SECRET)
        fake.answered("N" * 43, "nl", message="<img src=x onerror=alert(1)> <b>Colline</b> antwoordt niet meer.", ago=90000)
        fake.thread("W" * 43, steps=journey(1)[:5], category="other", message="Mon répéteur\n\nBonjour, je suis Jean et il se tait depuis hier soir, que faire ?")
        fake.thread("P" * 43, stage="person", category="privacy", message="Je veux exercer mes droits.", steps=[*journey(1)[:3], {"id": 4, "at": 20, "agent": "lotte", "action": "hold", "why": "legal"}])
        server = fake.server()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        run = subprocess.run([NODE, str(ROOT / "tests/js/support_browser.mjs"), chromium(self, folder), f"http://127.0.0.1:{server.server_port}", str(shots)], capture_output=True, text=True, timeout=300)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        for secret in (SECRET, "N" * 43, "P" * 43, "W" * 43):
            self.assertNotIn(secret, " ".join(fake.paths))
        made = next(body for body in fake.bodies if body and "secret" in body)
        self.assertRegex(made["secret"], r"^[\w-]{43}$")
        self.assertEqual({key: made[key] for key in made if key != "secret"},
                         {"team": True, "category": "data", "message": "Colline est muet depuis midi.", "lang": "fr", "contact": "@alpha", "context": {"view": "repeaters", "area": "be-wlg", "relay": "845452b9"},
                          "transcript": [{"role": "user", "text": "Colline est en panne ?"}, {"role": "assistant", "text": "Oui, 845452b9 est muet."}]})
        sent = {body["message"]: body.get("team") for body in fake.bodies if body and "message" in body}
        self.assertEqual([sent[words] for words in ("Request 6", "Wacht even")], [None, True])      # no team on the page; one that rests
        self.assertEqual([body["lang"] for body in fake.bodies if body and set(body) == {"secret", "lang"}][:5], ["fr", "nl", "nl", "fr", "fr"])      # refused once, not asked again by itself

    def test_telegram_in_the_room_of_the_owner(self):
        """The real page of /admin with its headers, over the inbox of a real store and invented words of the bot."""
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        folder = Path(directory.name)
        shots = Path(os.environ.get("MESHINSIGHT_SCREENSHOTS") or folder)
        shots.mkdir(parents=True, exist_ok=True)
        store = Store(folder / "support.db")
        for n, message in ((1, "Mon répéteur Colline ne répond plus depuis ce midi."), (2, "Je voudrais parler à une personne.")):
            store.create(str(n) * 43, "x", {"category": "data", "message": message, "lang": "fr", "contact": "", "context": {}, "transcript": []}, time.time() - 600 * n)
        room, said = Support(store, {"retention_days": 90}, "a" * 43, None), {"telegram": None}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass

            def send(self, body, kind="application/json"):
                self.send_response(200)
                for name, value in {**service.HEADERS, "Content-Type": kind, "Content-Length": str(len(body))}.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = urlsplit(self.path).path
                if path in service.ADMIN_ASSETS:
                    file, kind = service.ADMIN_ASSETS[path]
                    return self.send(R.theme_css(font=False).encode() if file == "theme.css" else (R.WEB / file).read_bytes(), kind)
                self.send(json.dumps({"/admin/support": self.inbox(), "/admin/state": {"now": time.time(), "flags": {}, "counts": [], "audit": [], "workers": [], "jobs": []},
                                      "/admin/site": {part: {"status": "disabled"} for part in ("report", "reception", "wardrive")}}.get(path, {})).encode())

            def inbox(self):
                return {**room.admin(), "team": {**CREW, "paused": False, "shut": None, "phone": None}, **said}

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/fake":
                    said.update(body)
                elif body["action"] == "telegram_unlink":
                    said["telegram"]["linked"] = False
                self.send(json.dumps({"link": "https://t.me/example_bot?start=" + "c" * 22, "expires": time.time() + 600} if body.get("action") == "telegram_link" else self.inbox()).encode())
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        run = subprocess.run([NODE, str(ROOT / "tests/js/support_telegram.mjs"), chromium(self, folder), f"http://127.0.0.1:{server.server_port}", str(shots)], capture_output=True, text=True, timeout=300)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


if __name__ == "__main__":
    if sys.argv[1:] and sys.argv[1].isdigit():
        work = Path(os.environ.get("SUPPORT_PAGE_DIR") or tempfile.mkdtemp())
        with stub(work, os.environ.get("MESHINSIGHT_STILL")):
            fake = Fake(work, pace=float(os.environ.get("PACE", 3)))
        fake.answered(SECRET)
        fake.server(int(sys.argv[1]))
        urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/support").read()
        print(f"http://127.0.0.1:{sys.argv[1]}/support#support={SECRET}", flush=True)
        threading.Event().wait()
    unittest.main()
