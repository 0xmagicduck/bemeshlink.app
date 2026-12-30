"""The pages to share, the badge and the feed: names off the air stay text, a short key never opens the
wrong repeater, and a hidden node is nowhere."""
import http.client
import json
import re
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from meshinsight import api, privacy
from tests.test_dashboard_view import synthetic_report
from meshinsight.mcp import _call
from meshinsight.render import _home_sentence, followed_out, render
from meshinsight.pages import FEED, FEED_ENTRIES, SHAPES, STATES, Pages, cause_text, lasted

NOW = 1_797_000_000
A, B, C, D = "a1a1a1a1" + "0" * 56, "a1a1a1a1" + "f" * 56, "c3" * 32, "d4" * 32
EVIL = 'Tour <script>alert(1)</script> & "Co"\x07'
ATOM = "{http://www.w3.org/2005/Atom}"
ORIGIN = "https://bemeshlink.app"


def node(pk, name, **kw):
    return {"pk": pk, "name": name, "region": True, "status": "up", "area": "be-vbr", "importance": 0.1, "measurable": True, "up7": 0.998,
            "silent_since": NOW - 60, "outage_start": None, "relays_24h": 1234, **kw}


def incident(pk, end=None, n_cut=0, **kw):
    impact = {"relays_24h_before": 5, **({"cut": [B] * n_cut, "n_cut": n_cut} if end is None else {})}
    return {"pk": pk, "area": "be-vbr", "last": NOW - 30000, "start": NOW - 20000, "end": end, "status": "down", "importance": 0.1,
            "impact": impact, "cause": {"code": "unknown"}, "action": "check_power_antenna", **kw}


def report():
    down = dict(status="down", silent_since=NOW - 30000, outage_start=NOW - 20000)
    return {
        "meta": {"generated": NOW, "computed_at": NOW, "region": {"name": "Belgium", "name_fr": "Belgique", "name_nl": "België"}},
        "summary": {"level": "warn", "repeaters_followed": 4, "repeaters_followed_up": 2}, "score": {"now": {"value": 71.4}, "build": {"value": 42.5}},
        "uptime": {"tz": "Europe/Brussels"}, "areas": {"be-vbr": {"name": "Flemish Brabant", "name_fr": "Brabant flamand", "name_nl": "Vlaams-Brabant", "up": 2, "in_service": 4}},
        "nodes": [node(A, EVIL, **down), node(B, "Nord", importance=0.5), node(C, "Clé", importance=0.9, area="be-wlg", **down), node(D, "Petit", area="be-wlg", **down)],
        "observers": [],
        "incidents": {"from": NOW - 7 * 86400, "counts": {"open": 3, "closed_7d": 1, "listed": 4},
                      "items": [incident(A, n_cut=1), incident(C, importance=0.9, area="be-wlg", cause={"code": "busy", "evidence": {"duty_1h": 0.12}}, action="lower_traffic"),
                                incident(D, area="be-wlg"), incident(C, end=NOW - 400000, start=NOW - 420000, last=NOW - 430000, importance=0.9, area="be-wlg")],
                      "groups": [{"area": "be-vbr", "from": NOW - 30000, "to": NOW - 29000, "nodes": [A, B, C], "n": 3, "chance": 0.01}]},
    }


HISTORY = {"generated": NOW, "nodes": {A: {"up7": 0.95, "up30": None, "hours": "." * 24 + "U" * 100 + "L" * 4 + "D" * 40, "days": [None] * 20 + [1.0] * 8 + [0.4, 0.8],
                                         "incidents": [{"start": NOW - 20000, "last": NOW - 30000, "end": None, "worst": "down"}]}}}


class PagesCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.write(report())
        (self.dir / "history.json").write_text(json.dumps(HISTORY), encoding="utf-8")
        self.snapshot = api.Snapshot(self.dir / "report.json")
        self.pages = Pages(self.snapshot, ORIGIN)

    def write(self, rep):
        path = self.dir / "report.new"
        path.write_text(json.dumps(rep), encoding="utf-8")
        path.replace(self.dir / "report.json")

    def get(self, path, **params):
        return self.pages.respond(path, params)[0].decode("utf-8")


class TestPages(PagesCase):
    def test_a_repeater_heard_too_rarely_is_never_said_to_be_down(self):
        rep = report()
        rep["nodes"][3].update(measurable=False, outage_start=None)
        self.write(rep)
        for page in (self.get("/relais/" + D), self.get("/badge/" + D + ".svg")):
            self.assertIn("Silencieux, rarement entendu", page)
            self.assertNotIn("En panne", page)
        self.assertIn("Entendu trop rarement pour mesurer ses pannes.", self.get("/relais/" + D))

    def test_what_is_not_measured_is_not_told(self):
        page = self.get("/relais/" + A)
        self.assertIn("Dernières pannes", page)
        self.assertIn("</i>Pas de mesure</li>", page)                    # a gap in the week, a grey block in the month
        self.assertIn("</i>Pas assez de mesures</li>", page)
        rep = report()
        rep["nodes"][0].update(measurable=False, outage_start=None)
        self.write(rep)
        page = self.get("/relais/" + A)
        self.assertNotIn("Dernières pannes", page)
        self.assertNotIn("Disponible 95", page)
        self.assertEqual(page.count("Entendu trop rarement pour mesurer ses pannes."), 1)

    def test_the_important_ones_come_first_and_are_named_so(self):
        rep = report()
        rep["summary"]["problems"] = [{"kind": "repeaters_down", "nodes": [C]}]
        rep["nodes"] += [node(f"{k:02x}" * 32, f"Autre {k}", status="down", silent_since=NOW - k, outage_start=NOW - k) for k in range(1, 13)]
        self.write(rep)
        page = self.get("/statut")
        important, others = page.split("<h3>Répéteurs importants</h3>")[1].split("<h3>Autres pannes</h3>")
        self.assertEqual((important.count("<li>"), "Clé" in important), (1, True))
        others = others.split("</section>")[0]
        self.assertEqual(others.count("<li>"), 9)
        self.assertNotIn("Clé", others)
        self.assertIn("Et 5 de plus", others)                            # 15 out, 10 listed

    def test_a_repeater_in_three_languages(self):
        for path, lang, words, other in (("/relais/", "fr", "En panne", "/repeater/"), ("/repeater/", "nl", "Uitgevallen", "/relay/"), ("/relay/", "en", "Down", "/relais/")):
            page = self.get(path + A)
            self.assertIn(f'<html lang="{lang}"', page)
            self.assertIn(words, page)
            self.assertIn(f'<link rel="canonical" href="{ORIGIN}{path}{A}">', page)
            self.assertIn(f'href="{other}{A}"', page)
            self.assertIn('content="noindex"', page)                      # hundreds of near-empty pages do not belong in a search engine
            self.assertRegex(page, r'<meta property="og:title" content="Tour &lt;script&gt;')
            self.assertRegex(page, r'<meta property="og:description" content="' + words)
            self.assertNotIn("<script>alert", page)
            self.assertNotIn("\x07", page)
            self.assertNotRegex(page, r"__[A-Z]{3,}")
            self.assertIn(f"#node={A}", page)
            self.assertEqual(page.count("<rect class="), 30)
            self.assertEqual(page.count("<svg viewBox=\"0 0 24 20\""), 7)          # a row a day
        self.assertIn("Sans lui, un répéteur n’a plus de chemin", self.get("/relais/" + A))
        self.assertNotIn("%", self.get("/relais/" + B).split('class="pg-figures"')[1].split("</dl>")[0])       # no history: a dash, not 0 %

    def test_a_short_key_opens_one_repeater_or_none(self):
        self.assertIn("Clé", self.get("/relais/" + C[:8]))
        self.assertIn("Clé", self.get("/relais/" + C[:8].upper()))
        for key in (A[:8], C[:7], "e" * 8, "", "x" * 8, C + "0", "../" + C):
            with self.assertRaises(api.APIError) as caught:
                self.get("/relais/" + key)
            self.assertEqual(caught.exception.status, 404, key)

    def test_what_a_chat_adds_to_the_address_changes_nothing(self):
        self.assertEqual(self.get("/relais/" + C, fbclid="x", lang="nl"), self.get("/relais/" + C))
        self.assertEqual(self.get("/statut", utm_source="x"), self.get("/statut"))
        self.assertEqual(len(self.pages._cache), 2)

    def test_status(self):
        page = self.get("/statut")
        for words in ("Le réseau fonctionne, avec quelques problèmes", "71 / 100", "43 / 100", "2 / 4", "Clé", "Brabant flamand", "au moins 12 % du temps"):
            self.assertIn(words, page)
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("noindex", page)
        self.assertIn("België", self.get("/toestand"))
        self.assertIn("<h1 class=\"page-title\">MeshCore network status</h1>", self.get("/status"))
        self.assertRegex(page, r"content=\"Le réseau fonctionne, avec quelques problèmes\s: 2 répéteurs suivis sur 4 en service, 3 en panne\. ")

    def test_the_status_page_keeps_names_out_of_search_excerpts_and_tells_the_chance_to_reach_the_network(self):
        rep = report()
        rep["areas"].update({"be-wlg": {"pillars": {"coverage": {"value": 15.5}}}, "be-wna": {"pillars": {"coverage": {"value": 0.0}}}})
        rep["nodes"][2].update(lat=50.6, lon=5.5)
        self.write(rep)
        page = self.get("/statut")
        self.assertEqual(page.count("Clé"), 2)                           # on the map and in the list
        shown = re.sub(r"<(div|section) data-nosnippet>.*?</\1>", "", page, flags=re.S)
        self.assertNotIn("Clé", shown)
        rows = {row[0]: row[-1] for row in (re.findall(r"<td[^>]*>(?:<b>)?([^<]*)", line) for line in re.findall(r"<tr>(<td.*?)</tr>", page))}
        self.assertEqual({name: rows.get(name) for name in ("Liège", "Namur", "Brabant flamand", "Hainaut")},
                         {"Liège": "16\u00a0%", "Namur": "0\u00a0%", "Brabant flamand": "—", "Hainaut": None})

    def test_the_guide_to_join_gives_the_settings_the_analysis_measured(self):
        rep = report()
        self.write(rep)
        self.assertNotIn('<dl class="pg-figures', self.get("/rejoindre"))           # nothing measured: no figure
        rep["meta"]["radio"] = {"preset": {"mhz": 869.618, "bw_khz": 62.5, "sf": 8, "cr": 8, "cr_share": 0.982}}
        self.write(rep)
        for path, lang, figures in (("/rejoindre", "fr", ("869,618 <small>MHz</small>", "62,5 <small>kHz</small>", "SF8", "CR8", "98\u00a0%")), ("/meedoen", "nl", ("869,618 <small>MHz</small>", "62,5 <small>kHz</small>", "SF8", "98%")),
                                    ("/join", "en", ("869.618 <small>MHz</small>", "62.5 <small>kHz</small>", "SF8", "98%"))):
            page = self.get(path)
            for words in (f'<html lang="{lang}"', f'<link rel="canonical" href="{ORIGIN}{path}">', "set dutycycle 10", *figures):
                self.assertIn(words, page)
            self.assertNotIn("noindex", page)

    def test_the_followed_repeaters_add_up_everywhere(self):
        rep = report()
        rep["summary"].update(repeaters_followed=7, repeaters_followed_up=2, repeaters_rarely_heard=5)
        rep["nodes"] += [node("e5" * 32, "Calme", status="uncertain", area="be-wlg", lat=50.6, lon=5.5), node("f6" * 32, "Tout juste", status="likely-down", area=None),
                         node("a7" * 32, "Rare", measurable=False, status="down", outage_start=NOW - 9), node("b8" * 32, "Sud", lat=49.7, lon=5.8, area="be-wlx"),
                         node("c9" * 32, "Parti", status="retired")]
        rep["nodes"][0].update(lat=50.9, lon=4.7, silent_since=NOW - 500)
        self.write(rep)
        page = self.get("/statut")
        figures = re.findall(r"<dt>.*?([^>]+)</dt><dd>([^<]+)</dd>", page)
        self.assertEqual([value for _label, value in figures], ["2 / 7", "3", "2", "71 / 100", "43 / 100"])
        rows = re.findall(r'is-number">(\d+) / (\d+)</td><td class="is-number">(?:<b>)?(\d+)(?:</b>)?</td><td class="is-number">(\d+)', page)
        self.assertEqual([sum(int(row[k]) for row in rows) for k in range(4)], [2, 7, 3, 2])      # those without a position have their row
        self.assertIn("Sans position en Belgique", page)
        self.assertIn("5 autres sont entendus trop rarement", page)
        self.assertEqual(page.count('class="rl-pin'), 2)              # what is out or uncertain, and located
        self.assertEqual(re.search('rl-dots" d="([^"]*)', page)[1].count("h0"), 1)                         # a dot for the one in service
        listed = page.split('class="rl-list"')[1].split("</ul>")[0]
        self.assertLess(listed.index("Tour"), listed.index("Clé"))    # the latest first, as on the home page
        self.assertNotIn("Rare", listed)
        self.assertNotIn("Cause inconnue", listed)

    def test_an_outage_not_confirmed_or_not_measured_is_not_denied(self):
        rep = report()
        rep["nodes"][3].update(outage_start=None)
        rep["incidents"]["items"].pop(2)
        self.write(rep)
        self.assertIn("Pas encore compté comme une panne", self.get("/relais/" + D))
        self.assertNotIn("Pas encore compté", self.get("/relais/" + C))
        self.assertNotIn("Aucune panne", self.get("/relais/" + C))    # down, and no history: the page says nothing of the past

    def test_states_look_as_on_the_dashboard(self):
        source = (Path(__file__).parents[1] / "frontend/src/lib/status.ts").read_text(encoding="utf-8")
        dashboard = {state: (colour, shape) for state, colour, shape in
                     re.findall(r'"?([a-z-]+)"?: \{ color: "--([a-z]+)", shape: "([a-z]+)" \}', source)}
        self.assertEqual({state: row[:2] for state, row in STATES.items()}, dashboard)
        self.assertEqual(set(SHAPES), {shape for _colour, shape in dashboard.values()})

    def test_lengths_of_time(self):
        for seconds, lang, words in ((20, "fr", "1 min"), (12_000, "fr", "3 h 20"), (12_000, "nl", "3 u 20"), (10_800, "en", "3 h"), (50_400, "fr", "14 h"),
                                     (4.2 * 86400, "fr", "4,2 j"), (4.2 * 86400, "en", "4.2 d"), (5 * 86400, "nl", "5 d"), (12.4 * 86400, "fr", "12 j")):
            self.assertEqual(lasted(seconds, lang), words)

    def test_badge(self):
        for key, lang, words in ((A, "fr", "En panne"), (B, "nl", "In dienst · 99%"), (B, "en", "In service · 99%")):
            root = ET.fromstring(self.get(f"/badge/{key}.svg", lang=lang))
            self.assertIn(words, root.attrib["aria-label"])               # shape and colour are not all it says
        for path, params in (("/badge/" + A, {}), (f"/badge/{A}.svg", {"lang": "de"}), (f"/badge/{A}.svg", {"q": "1"})):
            with self.assertRaises(api.APIError):
                self.get(path, **params)

    def feed(self, **params):
        root = ET.fromstring(self.get(FEED, **params))
        return root, {e.find(ATOM + "id").text: e.find(ATOM + "title").text for e in root.findall(ATOM + "entry")}

    def test_feed(self):
        root, entries = self.feed()
        key = f"tag:bemeshlink.app,2026:outage:{A}:{NOW - 20000}"
        self.assertIn(key, entries)                                       # it cut somebody off
        self.assertEqual(sum(C in k for k in entries), 2)                 # an important one: its open outage, and one that ended
        self.assertFalse([k for k in entries if D in k])                  # neither: no notice
        self.assertEqual(sum("group:" in k for k in entries), 1)
        updated = [e.find(ATOM + "updated").text for e in root.findall(ATOM + "entry")]
        self.assertEqual(updated, sorted(updated, reverse=True))
        self.assertEqual(root.find(ATOM + "updated").text, updated[0])
        _, liege = self.feed(area="be-wlg", lang="nl")
        self.assertEqual({C in k for k in liege}, {True})
        self.assertIn("stil sinds", " ".join(liege.values()))
        self.assertEqual(len(self.feed(area="be-wal")[1]), 2)             # the region holds its provinces
        self.assertEqual(self.feed(area="be-wna")[1], {})
        for bad in ({"area": "zz"}, {"lang": "de"}, {"limit": "3"}):
            with self.assertRaises(api.APIError) as caught:
                self.feed(**bad)
            self.assertEqual(caught.exception.status, 400)
        # the outage ends: the same entry, updated
        rep = report()
        rep["incidents"]["items"][1]["end"] = NOW - 100
        self.write(rep)
        ended = self.feed()[1]
        self.assertEqual(ended.keys(), entries.keys())
        self.assertIn("de retour", ended[f"tag:bemeshlink.app,2026:outage:{C}:{NOW - 20000}"])
        rep["incidents"]["items"] = [incident(A, end=NOW - k, start=NOW - k - 9, importance=1.0) for k in range(200)]
        self.write(rep)
        self.assertEqual(len(self.feed()[1]), FEED_ENTRIES)

    def test_a_hidden_repeater_is_nowhere(self):
        self.assertIn("Clé", self.get("/statut"))
        rep = privacy.redact(report(), {C})
        self.write(rep)
        for path in ("/statut", "/toestand", "/status", FEED):
            page = self.get(path)
            self.assertNotIn(C[:8], page)
            self.assertNotIn("Clé", page)
        for path in ("/relais/" + C, f"/badge/{C}.svg"):
            with self.assertRaises(api.APIError):
                self.get(path)

    def test_an_older_report_has_a_status_page_too(self):
        rep = report()
        del rep["incidents"], rep["uptime"], rep["areas"]
        rep["summary"] = {"level": "warn", "repeaters_up": 5, "repeaters_in_service": 9}
        self.write(rep)
        history = {"nodes": {C: {"incidents": [{"start": NOW - 900, "end": None}]}}}
        (self.dir / "history.json").write_text(json.dumps(history), encoding="utf-8")
        self.assertIn("5 / 9", self.get("/status"))
        self.assertNotIn("No followed repeater is down", self.get("/status"))       # it does not know
        self.assertIn("MeshCore network status", self.get("/status"))
        self.assertEqual(self.feed()[1], {})
        self.assertIn("Clé", self.get("/relais/" + C))

    def test_before_the_first_analysis_the_old_report_still_says_who_is_down(self):
        rep = report()
        for n in rep["nodes"]:
            for key in ("outage_start", "silent_since", "measurable"):
                n.pop(key, None)
            n["gap_h"] = 9.0
        down = {n["pk"] for n in rep["nodes"] if n["region"] and n["status"] in ("down", "likely-down")}
        self.assertTrue(down)
        self.assertEqual({n["pk"] for n in followed_out(rep)}, down)
        self.assertNotIn("None is down.", _home_sentence(rep, lambda text: text, "en"))
        self.write(rep)
        self.assertEqual(self.get("/status").count("<li>"), len(down))

    def test_mcp_lists_the_outages(self):
        got = _call(self.snapshot, {"name": "list_incidents", "arguments": {"open": True, "area": "be-wlg", "limit": 1}}, "2025-11-25")
        data = got["structuredContent"]["data"]
        self.assertEqual((data["total"], data["next_offset"], data["items"][0]["name"]), (2, 1, "Clé"))


    def test_one_copy_per_repeater_whatever_the_key_asked_for(self):
        for n in range(8, 65):
            for key in (C[:n], C[:n].upper()):
                self.assertEqual(self.get("/relais/" + key), self.get("/relais/" + C))
        self.assertEqual(len(self.pages._cache), 1)
        self.assertNotEqual(self.get("/relais/" + C), self.get("/relay/" + C))
        self.assertNotEqual(self.get(f"/badge/{C}.svg", lang="nl"), self.get(f"/badge/{C}.svg"))

    def test_a_single_neighbour(self):
        said = lambda n, of: cause_text({"code": "neighbours", "evidence": {"nodes": [], "n": n, "of": of}}, "fr")
        self.assertIn("Son seul voisin connu", said(1, 1))
        self.assertIn("2 de ses 3 voisins", said(2, 3))


class ServedCase(PagesCase):
    options = {}            # what else serve() takes

    def setUp(self):
        super().setUp()
        servers = []
        with mock.patch.object(ThreadingHTTPServer, "serve_forever", lambda server: servers.append(server)), \
                mock.patch.object(ThreadingHTTPServer, "__exit__", lambda *args: None):
            api.serve(self.snapshot, "127.0.0.1", 0, public_origin=ORIGIN, **self.options)
        self.server = servers[0]
        quiet = mock.patch.object(BaseHTTPRequestHandler, "log_message", lambda *args: None)
        quiet.start()
        self.addCleanup(quiet.stop)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, path, method="GET", **headers):
        link = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        self.addCleanup(link.close)
        link.request(method, path, headers={name.replace("_", "-"): value for name, value in headers.items()})
        answer = link.getresponse()
        return answer.status, dict(answer.getheaders()), answer.read().decode("utf-8")


class TestServed(ServedCase):
    def test_the_dashboard_starts_here_too(self):
        """Every script the page names is served beside it, and nothing else of the folder."""
        folder = self.snapshot.path.parent
        render({**synthetic_report(), "meta": {"generated": NOW, "window_h": 24, "region": {"name": "Belgium"}, "sources": []}}, folder / "index.html")
        page = self.ask("/")[2]
        named = re.findall(r'src="(vendor/[^"]+)"', page)
        self.assertTrue(named)
        for name in named:
            status, head, body = self.ask("/" + name)
            self.assertEqual((status, head["Content-Type"]), (200, "text/javascript; charset=utf-8"), name)
            self.assertEqual(body, (folder / name).read_text(encoding="utf-8"))
            self.assertEqual(self.ask("/" + name, "HEAD")[::2], (200, ""))
        (folder / "vendor" / "notes.txt").write_text("x")
        for name in ("vendor/notes.txt", "vendor/../report.db", "vendor/%2e%2e/report.json", "vendor/none.js", "vendor/"):
            self.assertEqual(self.ask("/" + name)[0], 404, name)

    def test_a_film_is_served_in_parts(self):
        """Safari asks for bytes=0-1 first, and plays nothing from a server that answers the whole file."""
        folder = self.snapshot.path.parent / "vendor"
        folder.mkdir()
        for name, kind in (("film-1.mp4", "video/mp4"), ("film-1.webp", "image/webp"), ("ground-1.bin", "application/octet-stream")):
            (folder / name).write_text("0123456789")
            status, head, body = self.ask("/vendor/" + name)
            self.assertEqual((status, head["Content-Type"], head["Accept-Ranges"], body), (200, kind, "bytes", "0123456789"))
        etag = self.ask("/vendor/film-1.mp4")[1]["ETag"]
        for asked, part, body in (("bytes=0-1", "0-1", "01"), ("bytes=8-", "8-9", "89"), ("bytes=-3", "7-9", "789"), ("bytes=-99", "0-9", "0123456789"), ("bytes=5-99", "5-9", "56789")):
            for method, sent in (("GET", body), ("HEAD", "")):
                status, head, got = self.ask("/vendor/film-1.mp4", method, Range=asked)
                self.assertEqual((status, head["Content-Range"], head["Content-Length"], head["ETag"], got), (206, f"bytes {part}/10", str(len(body)), etag, sent), asked)
        for asked in ("bytes=10-", "bytes=-0"):
            status, head, body = self.ask("/vendor/film-1.mp4", Range=asked)
            self.assertEqual((status, head["Content-Range"], body), (416, "bytes */10", ""), asked)
        for asked in ("bytes=0-1,4-5", "bytes=5-2", "bytes=-", "lines=0-1"):
            self.assertEqual(self.ask("/vendor/film-1.mp4", Range=asked)[::2], (200, "0123456789"), asked)
        # a copy already held stays good, and the parts of another film are not joined to it
        self.assertEqual(self.ask("/vendor/film-1.mp4", If_None_Match=etag)[0], 304)
        self.assertEqual(self.ask("/vendor/film-1.mp4", Range="bytes=0-1", If_None_Match=etag)[0], 304)
        self.assertEqual(self.ask("/vendor/film-1.mp4", Range="bytes=0-1", If_Range=etag)[0], 206)
        self.assertEqual(self.ask("/vendor/film-1.mp4", Range="bytes=0-1", If_Range='"old"')[0], 200)

    def test_over_http(self):
        status, head, body = self.ask("/relais/" + A)
        self.assertEqual((status, head["Content-Type"], head["X-Robots-Tag"]), (200, "text/html; charset=utf-8", "noindex"))
        self.assertIn("max-age=60", head["Cache-Control"])
        self.assertEqual(self.ask("/relais/" + A, "HEAD")[2], "")
        status, head, body = self.ask("/relais/" + "e" * 8)
        self.assertEqual((status, head["Content-Type"]), (404, "text/html; charset=utf-8"))      # a page, not JSON: a link in a chat led here
        self.assertEqual(self.ask(f"/badge/{A}.svg")[1]["Content-Type"], "image/svg+xml; charset=utf-8")
        status, head, body = self.ask(FEED + "?area=be-vbr&lang=en")
        self.assertEqual((status, head["Content-Type"]), (200, "application/atom+xml; charset=utf-8"))
        self.assertNotIn("X-Robots-Tag", self.ask("/statut")[1])
        self.assertEqual(self.ask(FEED + "?area=zz")[0], 400)
        self.assertEqual(self.ask("/relais")[0], 404)

    def test_the_list_of_outages_over_http(self):
        ask = lambda query="": json.loads(self.ask("/api/v1/incidents" + query)[2])["data"]
        self.assertEqual((ask()["total"], ask()["items"][0]["name"][:4]), (4, "Tour"))
        got = ask("?area=be-wlg&open=true&limit=1")
        self.assertEqual((got["total"], got["next_offset"], [x["pk"] for x in got["items"]], got["groups"]), (2, 1, [C], []))
        self.assertEqual([x["end"] for x in ask("?open=false")["items"]], [NOW - 400000])
        for bad in ("?open=maybe", "?area=zz", "?q=x", "?limit=0"):
            self.assertEqual(self.ask("/api/v1/incidents" + bad)[0], 400, bad)
        offered = json.loads(self.ask("/openapi.json")[2])["paths"]["/api/v1/incidents"]["get"]["parameters"]
        self.assertEqual({p["name"] for p in offered}, {"area", "open", "limit", "offset"})

    def test_the_proxy_sends_every_route_here(self):
        caddy = (Path(__file__).parents[1] / "deploy/digitalocean/mesh.caddy").read_text(encoding="utf-8")
        routes = re.search(r"@pages path ([^\n]+)", caddy)[1].split()
        self.assertEqual(routes, ["/relais/*", "/repeater/*", "/relay/*", "/badge/*", "/statut", "/toestand", "/status", "/rejoindre", "/meedoen", "/join"])
        for route in routes:
            self.assertTrue(Pages.is_route(route.replace("*", "x")), route)


if __name__ == "__main__":
    unittest.main()
