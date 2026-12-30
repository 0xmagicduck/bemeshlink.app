"""The status page of the services: what counts as an outage, what is never counted, and a page that never claims more than it measured."""
import json
import re
import socket
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from status import page, probes
from status.__main__ import Pages, serve
from status.probes import DEGRADED, DOWN, OK, SERVICES, Refused, Result, measure
from status.store import DAYS, STEPS, Store

ROOT = Path(__file__).resolve().parent.parent
NOW = 1_798_632_000          # 2026-12-30 13:00 in Brussels


def every(result=None, **other):
    return {service: other.get(service, result or Result(OK, 120.0)) for service in SERVICES}


def keys(words, path=""):
    if isinstance(words, dict):
        return {k for name, value in words.items() for k in keys(value, f"{path}/{name}")}
    return {f"{path}[{len(words)}]"} if isinstance(words, list) else {path}


class Rounds(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.db.close)

    def rounds(self, *states, service="api", start=NOW, reason="http:502"):
        for n, state in enumerate(states):
            self.store.record(start + 60 * n, every(**{service: Result(state, None if state else 90.0, reason if state else None)}))
        return self.store.snapshot(start + 60 * (len(states) - 1) + 5)

    def test_one_missed_round_is_shown_but_is_no_incident(self):
        shot = self.rounds(OK, DOWN)
        self.assertEqual(shot["services"]["api"]["state"], OK)
        self.assertEqual(shot["services"]["api"]["strip"][-1][DOWN], 1)
        self.assertEqual(self.rounds(OK, start=NOW + 120)["incidents"], [])

    def test_an_incident_starts_at_the_first_missed_round_and_ends_at_the_first_good_one(self):
        shot = self.rounds(OK, DEGRADED, DOWN, DOWN)
        self.assertEqual(shot["services"]["api"]["state"], DOWN)
        self.assertEqual(shot["incidents"], [{"service": "api", "start": NOW + 60, "end": None, "state": DOWN, "reason": "http:502"}])
        self.assertEqual(self.rounds(OK, start=NOW + 240)["incidents"][0]["end"], NOW + 240)

    def test_a_gap_in_the_measurements_does_not_lengthen_an_outage(self):
        self.rounds(DOWN, DOWN)
        self.assertEqual(self.rounds(OK, start=NOW + 3 * 86400)["incidents"][0]["end"], NOW + 120)

    def test_one_worse_round_does_not_make_an_incident_worse(self):
        shot = self.rounds(DEGRADED, DEGRADED, DOWN)
        self.assertEqual((shot["services"]["api"]["state"], shot["incidents"][0]["state"]), (DEGRADED, DEGRADED))
        self.assertEqual(self.rounds(DOWN, start=NOW + 180)["incidents"][0]["state"], DOWN)

    def test_the_headline_gives_the_present_reason(self):
        self.rounds(DOWN, DOWN)
        shot = self.rounds(DEGRADED, DEGRADED, start=NOW + 120, reason="slow")
        self.assertEqual((shot["services"]["api"]["state"], shot["services"]["api"]["incident"]["reason"]), (DEGRADED, "slow"))
        self.assertEqual(shot["incidents"][0]["reason"], "http:502")

    def test_two_failures_far_apart_do_not_follow_each_other(self):
        self.rounds(DOWN)
        self.assertEqual(self.rounds(DOWN, start=NOW + 3600)["incidents"], [])

    def test_what_was_not_measured_is_neither_good_nor_bad(self):
        for n in range(3):
            self.store.record(NOW + 60 * n, {"site": Result(DOWN, None, "timeout")})
        shot = self.store.snapshot(NOW + 130)
        self.assertEqual((shot["services"]["site"]["uptime"], shot["services"]["analysis"]["uptime"]), (0, None))
        self.assertIsNone(shot["services"]["analysis"]["state"])
        self.assertEqual((len(shot["services"]["site"]["strip"]), len(shot["services"]["site"]["days"])), (STEPS, DAYS))
        self.assertEqual(shot["services"]["site"]["days"][:-1], [None] * (DAYS - 1))

    def test_old_rounds_go_and_their_days_stay(self):
        self.rounds(OK)
        self.rounds(OK, start=NOW + 8 * 86400)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM checks").fetchone()[0], len(SERVICES))
        self.assertEqual(sum(d is not None for d in self.store.snapshot(NOW + 8 * 86400)["services"]["api"]["days"]), 2)

    def test_the_days_are_those_of_brussels(self):
        self.rounds(OK, start=NOW + 11 * 3600 - 60)          # 23:59
        shot = self.rounds(OK, start=NOW + 11 * 3600)        # 00:00
        self.assertEqual([d for d in shot["services"]["api"]["days"] if d], [[1, 0, 0], [1, 0, 0]])

    def test_the_page_says_what_is_wrong_and_since_when(self):
        html = page.render(self.rounds(OK, DOWN, DOWN), "fr")
        self.assertIn("<h1>API en panne</h1>", html)
        self.assertIn("Réponse inattendue (code 502), début\u00a0: 13:01", html)
        self.assertIn("<h1>Tout fonctionne</h1>", page.render(self.rounds(OK, start=NOW + 180), "fr"))
        for n in range(2):
            self.store.record(NOW + 300 + 60 * n, every(Result(DOWN, None, "timeout")))
        self.assertIn("<h1>Le site est en panne</h1>", page.render(self.store.snapshot(NOW + 365), "fr"))

    def test_the_page_never_claims_more_than_was_measured(self):
        self.assertIn("Première mesure en cours", page.render(self.store.snapshot(NOW), "fr"))
        self.rounds(OK)
        self.assertIn("<h1>Les mesures sont arrêtées</h1>", page.render(self.store.snapshot(NOW + 600), "fr"))
        self.store.record(NOW + 660, {s: Result(OK, 90.0) for s in SERVICES if s != "analysis"})
        html = page.render(self.store.snapshot(NOW + 665), "fr")
        self.assertIn("<h1>Tout ce qui est mesuré fonctionne</h1>", html)
        self.assertIn("Pas de mesure pour : Analyse du réseau.", html)

    def test_services_that_fall_together_are_one_incident_to_the_reader(self):
        gone = {s: Result(DOWN, None, "connection") for s in ("site", "api")}
        for n in range(2):
            self.store.record(NOW + 60 * n, every(**gone))
        self.store.record(NOW + 120, every())
        html = page.render(self.store.snapshot(NOW + 125), "en")
        self.assertEqual(html.count('<span class="what">'), 1)
        self.assertIn("<b>Website, API</b>", html)

    def test_every_reason_and_state_reads_in_the_three_languages(self):
        reasons = {"timeout": DOWN, "connection": DOWN, "http:530": DOWN, "content": DOWN, "slow": DEGRADED, "late": DEGRADED}
        for n, (reason, state) in enumerate(reasons.items()):
            self.rounds(state, state, OK, service="analysis" if reason == "late" else "api", start=NOW + 600 * n, reason=reason)
        shot = self.store.snapshot(NOW + 3200)
        self.assertEqual(len(shot["incidents"]), len(reasons))
        for lang in page.WORDS:
            html = page.render(shot, lang)
            self.assertEqual(re.findall(r"\{[a-z]+\}|None", re.sub(r'data-(?:measured|stale)="[^"]*"|<script type.*?</script>', "", html)), [])
            for data in re.findall(r'<script type="application/json">(.*?)</script>', html):
                data = json.loads(data)
                self.assertEqual({len(row) for row in data["cells"]}, {len(data["labels"])})


class Probes(unittest.TestCase):
    def checks(self, **answers):
        self.asked = []

        def check(name, answer):
            def run():
                self.asked.append(name)
                found = answer.pop(0) if isinstance(answer, list) else answer
                if isinstance(found, Exception):
                    raise found
                return found
            return run
        return {name: check(name, answer) for name, answer in answers.items()}

    def test_a_failure_is_asked_again_before_it_counts(self):
        good = {"api": Result(OK, 80.0)}
        checks = self.checks(api=[TimeoutError(), good], site={"site": Result(OK, 90.0)})
        self.assertEqual(measure(checks, online=lambda: False, sleep=lambda s: None), {"site": Result(OK, 90.0), **good})
        self.assertEqual(self.asked.count("site"), 1)

    def test_each_failure_has_its_word(self):
        for error, reason in ((TimeoutError(), "timeout"), (ConnectionRefusedError(), "connection"), (Refused("http:502"), "http:502"), (ValueError(), "content")):
            self.assertEqual(measure(self.checks(api=error), online=lambda: True, sleep=lambda s: None), {"api": Result(DOWN, None, reason)})

    def test_without_our_own_network_nothing_was_measured(self):
        checks = self.checks(api=OSError(), site={"site": Result(OK, 90.0)})
        self.assertEqual(measure(checks, online=lambda: False, sleep=lambda s: None), {})

    def test_the_control_needs_our_dns_as_the_checks_do(self):
        with mock.patch("socket.getaddrinfo", side_effect=lambda host, *rest, **kw: [
                (2, 1, 6, "", (host, 443))] if host[0].isdigit() else (_ for _ in ()).throw(socket.gaierror())), \
                mock.patch("socket.socket"):
            self.assertFalse(probes.online())

    def test_an_old_analysis_gives_its_age_and_an_unreadable_one_is_unmeasured(self):
        for body, found in ((b'{"analysis_age_seconds": 4000, "max_analysis_age_seconds": 3600}', {"analysis": Result(DEGRADED, 4000, "late")}),
                            (b'{"error": "Analysis snapshot unavailable"}', {})):
            def ask(host, path, expected=200, **rest):
                if expected != 503:
                    raise Refused("http:503")
                return 12.0, body
            with mock.patch.object(probes, "ask", ask):
                self.assertEqual(probes.attempt("analysis", probes.analysis), found)

    def test_an_unreachable_health_page_leaves_the_analysis_unmeasured(self):
        self.assertEqual(measure(self.checks(analysis=OSError()), online=lambda: True, sleep=lambda s: None), {})

    def test_ages(self):
        self.assertEqual([probes.aged(age, probes.QUIET, probes.SILENT).state for age in (-5, 60, 901, 7201)], [OK, OK, DEGRADED, DOWN])
        self.assertEqual([probes.timed(ms).state for ms in (200, 3001)], [OK, DEGRADED])


class Web(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = Store(":memory:")
        cls.store.record(NOW, every())
        cls.now = NOW + 5
        cls.server = serve(cls.store, "127.0.0.1", 0, lambda: cls.now)
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as answer:
                return answer.status, dict(answer.headers), answer.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, dict(error.headers), error.read()

    def test_the_three_pages_and_their_files(self):
        for path, lang in (("/", "fr"), ("/nl", "nl"), ("/en", "en")):
            status, headers, body = self.get(path)
            self.assertEqual((status, headers["Cache-Control"]), (200, "no-cache"))
            self.assertIn(f'<html lang="{lang}">', body.decode())
            self.assertNotIn("unsafe", headers["Content-Security-Policy"])
            self.assertNotRegex(body.decode(), r'\sstyle="|<script>')        # the policy would refuse them
        for asset in set(re.findall(r'(?:href|src)="(/static/[^"]+)"', body.decode())) | {f"/static/{page.VERSION}/archivo-text.woff2"}:
            status, headers, _ = self.get(asset)
            self.assertEqual((status, "immutable" in headers["Cache-Control"]), (200, True), asset)

    def test_nothing_else_is_served(self):
        for path in ("/status.sqlite3", "/static/old/page.css", "/../status/store.py", "/static/", "/admin"):
            self.assertEqual(self.get(path)[0], 404, path)

    def test_health_fails_when_the_rounds_stop(self):
        self.assertEqual(self.get("/healthz")[0], 200)
        type(self).now = NOW + 600
        self.addCleanup(setattr, type(self), "now", NOW + 5)
        self.assertEqual(self.get("/healthz")[0], 503)

    def test_many_readers_share_one_drawing(self):
        pages, drawn = Pages(self.store, lambda: NOW + 5), []
        snapshot = self.store.snapshot
        self.addCleanup(setattr, self.store, "snapshot", snapshot)
        self.store.snapshot = lambda now: drawn.append(now) or snapshot(now)
        threads = [threading.Thread(target=pages.get, args=("fr",)) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(drawn), 1)


class Words(unittest.TestCase):
    def test_the_three_languages_say_the_same_things(self):
        self.assertEqual(keys(page.WORDS["fr"]), keys(page.WORDS["nl"]))
        self.assertEqual(keys(page.WORDS["fr"]), keys(page.WORDS["en"]))
        for words in page.WORDS.values():
            self.assertEqual((set(words["names"]), set(words["abouts"])), (set(SERVICES), set(SERVICES)))

    def test_a_day_with_a_failure_never_reads_as_perfect(self):
        words = page.WORDS["fr"]
        self.assertEqual([page.percent(words, v) for v in (100, 99.9999, 97.5)], ["100 %", "99,99 %", "97,50 %"])
        self.assertEqual([page.duration(words, s) for s in (12, 59.7, 2700, 12000, 360000)], ["12 s", "59 s", "45 min", "3 h 20", "4,2 j"])

    def test_the_colours_are_those_of_the_site(self):
        tokens = ("page", "surface-2", "ink", "ink-2", "grid", "good", "warning", "critical")
        def colours(css):
            return {name: re.search(rf"--{name}: (#[0-9a-f]+)", css)[1] for name in tokens}
        theme, mine = ((ROOT / name).read_text(encoding="utf-8") for name in ("meshinsight/web/theme.css", "status/static/page.css"))
        light, dark = theme.split(':root[data-theme="dark"]', 1)
        self.assertEqual(colours(mine), colours(light))
        self.assertEqual(colours(mine.split("prefers-color-scheme: dark", 1)[1]), colours(dark))


if __name__ == "__main__":
    unittest.main()
