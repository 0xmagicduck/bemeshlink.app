"""The telephone of the team over its real routes: a gateway that signs, an ElevenLabs that reads the stream, a scripted Claude, SQLite. No network, no call,
no money."""
import hashlib
import hmac
import http.client
import importlib
import json
import re
import sqlite3
import threading
import time
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from http.server import ThreadingHTTPServer
from io import StringIO
from unittest import mock
from urllib.parse import urlencode
from xml.etree import ElementTree

from deploy.phone import setup
from tests import nokey, test_team_wiring
from tests.test_assistant import APIStatus, text, tool
from tests.test_team import LOOK, Desk, bram, lotte, nora, said, secret
from meshinsight import api, support as S, team
from meshinsight.assistant.store import BudgetReached
from meshinsight.config import load_config
from meshinsight.team import cast, guard, phone

database_error = sqlite3.OperationalError("disk I/O error")
KEY, NUMBER, CALLER = "k" * 43, "+3220000000", "+32470000001"
GATE = f"{S.API}/phone/call"
CHAT = f"{S.API}/phone/v1/chat/completions"
LANGS = ("fr", "nl", "en")


def sign(raw, stamp=None, key=phone.derive(KEY, "sign")):
    """What the gateway sends beside its form (deploy/phone/gateway.py)."""
    stamp = str(int(time.time()) if stamp is None else stamp)
    return {"Content-Type": "application/x-www-form-urlencoded", "X-Line-Time": stamp, "X-Line-Signature": hmac.new(key.encode(), f"{stamp}|".encode() + raw, "sha256").hexdigest()}


def form(say="Le réseau fonctionne.", **more):
    """What an agent on the line answers."""
    return said(**{"lang": "fr", "to": "none", "letter": "", "bye": "no", **more, "say": say})


def told(answer):
    """What a caller gets, in order: a recording, (where the key goes, what comes before it), or the name of the element."""
    name = lambda node: re.fullmatch(rf"phone-(.+)-{phone.NOTICE}", node.text)[1] if node.tag == "Play" else node.tag
    return [(f"at={node.get('action')}", *map(name, node)) if node.tag == "Gather" else name(node) for node in answer]


def read(letter, lang="fr", again=False):
    """A letter as the caller hears it."""
    return " ".join((phone.READ[lang].format(letter), phone.ASK["letter"][lang], *([phone.SIMPLY[lang]] if again else [])))


def ending(*left, lang="fr", goodbye=phone.CLOSED, first=phone.SAFE):
    """How a line says that it ends, with what its caller must know first."""
    return " ".join((first[lang], *left, goodbye[lang].removeprefix(phone.SAFE[lang] + " ")))


MENU = [("at=menu", "menu-all"), ("at=menu", "menu-all"), "nokey-all", "Hangup"]
SHUT = [*MENU[:2], "closed-all", "Hangup"]
DIAL = ["thanks-fr", "Dial"]
END = {"CallStatus": "completed"}


def notice(lang, first="notice"):
    return [("at=notice", f"{first}-{lang}"), ("at=notice", f"notice-{lang}"), f"nokey-{lang}", "Hangup"]


class Slowly(list):
    """The pieces of an answer, with a wait before each but the first."""

    def __iter__(self):
        for i, piece in enumerate(super().__iter__()):
            if i:
                self.wait()
            self.read = i + 1
            yield piece


connect = sqlite3.connect


def unsynced(*args, **more):
    """A database that does not wait for the disk: most of the time of these tests."""
    db = connect(*args, **more)
    db.execute("PRAGMA synchronous=OFF")
    return db


class Line(Desk):
    def setUp(self):
        quick = mock.patch.object(sqlite3, "connect", unsynced)
        quick.start()
        self.addCleanup(quick.stop)
        super().setUp()
        with mock.patch.dict("os.environ", nokey.ADMIN):
            self.support = S.from_config(api.Snapshot(self.dir / "report.json"), self.dir / "support.db", load_config(None))
        self.store, self.told, self.owner = self.support.store, [], []
        self.store.tell = lambda what, thread: self.told.append(what)
        self.support.tell_owner = lambda *what: self.owner.append(what)
        for name in ("creations", "writes", "reads"):
            setattr(self.support, name, api.RateLimiter(1000))
        warm = mock.patch.object(phone.Phone, "warm")
        self.warm = warm.start()
        self.addCleanup(warm.stop)
        servers = []
        with mock.patch.object(ThreadingHTTPServer, "serve_forever", lambda server: servers.append(server)), mock.patch.object(ThreadingHTTPServer, "__exit__", lambda *_: None):
            api.serve(self.support.snapshot, "127.0.0.1", 0, support=self.support)
        self.server, = servers
        threading.Thread(target=ThreadingHTTPServer.serve_forever, args=(self.server, 0.02), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def line(self, *script, listed=(), **conf):
        team_ = self.support.team = self.team(*script, listed=listed, phone={**team.DEFAULTS["phone"], "number": NUMBER, **conf})
        self.phone = team_.phone = phone.Phone(team_, KEY)

    def shut(self, why):
        self.team_.state = time.monotonic(), why
        self.phone.seen = float("-inf"), False

    def rows(self, sql, *values):
        with closing(self.store.connect()) as db, db:
            return db.execute(sql, values).fetchall()

    def set(self, sql, *values):
        with closing(self.store.connect()) as db, db:
            db.execute(sql, values)

    def post(self, path, body, method="POST", **headers):
        """(status, body)."""
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        try:
            connection.request(method, path, body, {"Host": "mesh.test", "Content-Type": "application/json", **headers})
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    # --- the gateway ---

    def gateway(self, call="c1", at="", number=CALLER, path=GATE, altered=b"", signed=True, **more):
        stamp = {name: more.pop(name) for name in ("stamp", "key") if name in more}
        raw = urlencode({"CallSid": call, "Caller": number and hashlib.sha256(number.encode()).hexdigest(), "At": at, **more}).encode()
        return self.post(path, raw + altered, **sign(raw, **stamp) if signed else {})

    def ring(self, call="c1", at="", **more):
        """The elements of our answer to a request about a call."""
        status, body = self.gateway(call, at, **more)
        self.assertEqual(status, 200, body)
        self.assertNotRegex(body.decode(), "(?i)speech|record|transcri|stream")
        if b"<Dial" in body:
            self.assertTrue(self.rows("SELECT 1 FROM calls c JOIN phone_consents p ON p.id=c.consent WHERE c.call=? AND p.key='1'", call))
        return ElementTree.fromstring(body)

    def key(self, digits, at="menu", call="c1", **more):
        return told(self.ring(call, at, Digits=digits, **more))

    def over(self, call="c1", **more):
        """The end of the call, as status_callback tells it."""
        return told(self.ring(call, **END, **more))

    def dialed(self, status, call="c1"):
        """The end of <Dial>, as its action tells it: the call itself may go on."""
        return told(self.ring(call, "end", DialCallStatus=status))

    def spend(self, share):
        """The telephone has cost that share of the team's day."""
        self.team_.mind.store.settle("", "phone:bram", [{"model": "m", "input": 0, "write_5m": 0, "write_1h": 0, "cache_read": 0, "output": 1, "usd": share * self.team_.conf["daily_usd"]}], time.time())

    def page(self, *script, n=1):
        """A caller who typed the code of their page, then accepted."""
        self.line(*script)
        self.key(json.loads(self.post(S.API + "/phone", json.dumps({"secret": secret(n), "lang": "fr"}))[1])["code"])
        self.key("1", "notice")
        self.talk = []

    def talking(self, *script, key="1", **conf):
        """A caller who pressed 1, then accepted."""
        self.set("DELETE FROM calls")
        self.line(*script, **conf)
        self.assertEqual(told(self.ring()), MENU)
        self.assertEqual(self.key(key), notice("fr"))
        self.assertEqual(self.key("1", "notice"), DIAL)
        self.talk = [{"role": "system", "content": "The instructions of their dashboard."}, {"role": "assistant", "content": "<LotteFR>Bonjour, ici Lotte, une IA.</LotteFR>"}]

    # --- ElevenLabs ---

    def chat(self, messages, **headers):
        """(what is said, whether the call is ended) to a conversation."""
        status, body = self.post(CHAT, json.dumps({"model": "team", "stream": True, "messages": messages}), Authorization=f"Bearer {KEY}", **headers)
        self.assertEqual(status, 200, body)
        self.assertTrue(body.endswith(b"data: [DONE]\n\n"))
        chunks = [json.loads(line[6:])["choices"][0] for line in body.decode().split("\n\n")[:-2]]
        calls = [call["function"]["name"] for chunk in chunks for call in chunk["delta"].get("tool_calls", ())]
        self.assertEqual(chunks[-1]["finish_reason"], "tool_calls" if calls else "stop")
        self.assertIn(calls, ([], ["end_call"]))
        words = "".join(chunk["delta"].get("content", "") for chunk in chunks)
        self.assertEqual(re.sub(r"<((?:Lotte|Bram|Ines|Victor)(?:FR|NL|EN))>[^<>]+</\1> ", "", words), "")       # every word has its voice
        return words, bool(calls)

    def hears(self, words):
        """(the sentences with their voices, whether the call is ended) after the caller said something."""
        self.talk.append({"role": "user", "content": words})
        answer, bye = self.chat(self.talk)
        self.talk.append({"role": "assistant", "content": answer})
        return re.findall(r"<(\w+)>(.*?)</\1>", answer), bye

    def hears_nothing_more(self):
        self.over()
        self.assertEqual((self.rows("SELECT * FROM threads"), self.owner), ([], []))

    def number(self, lang="fr"):
        """How the line tells the number of the file that this call has."""
        return phone.NUMBER[lang].format(json.loads(self.call_row("words")[0])["file"])

    def call_row(self, *names, call="c1"):
        return self.rows(f"SELECT {', '.join(names)} FROM calls WHERE call=?", call)[0]

    def wait(self, true):
        until = time.time() + 5
        while not true() and time.time() < until:
            time.sleep(0.01)
        self.assertTrue(true())


class GateTests(Line):
    def test_keys_lead_from_the_menu_through_the_notice_to_the_agents(self):
        self.line()
        for _ in range(2):
            self.assertEqual(told(self.ring()), MENU)
        self.assertEqual(self.key("2"), notice("nl"))
        self.assertEqual(self.key("0", "notice"), notice("nl", "rights"))
        self.assertEqual(self.rows("SELECT * FROM phone_consents"), [])
        answer = self.ring(at="notice", Digits="1")
        self.assertEqual(told(answer), ["thanks-nl", "Dial"])
        dial = answer.find("Dial")
        self.assertEqual((dial.text, dial.attrib), (NUMBER, {"action": "end", "timeLimit": "360", "timeout": "20", "hello": phone.WELCOME}))
        (consent, lang, key, version), = self.rows("SELECT id, lang, key, notice FROM phone_consents")
        self.assertEqual((self.call_row("state", "consent"), lang, key, version), (("talk", consent), "nl", "1", phone.NOTICE))
        self.assertEqual(self.key("1", "notice"), ["thanks-nl", "Dial"])        # asked twice
        self.assertEqual((len(self.rows("SELECT * FROM phone_consents")), self.warm.call_count), (1, 1))
        kept = json.dumps(self.rows("SELECT * FROM calls") + self.rows("SELECT * FROM phone_consents"))
        self.assertNotIn(CALLER[1:], kept)
        log = self.log.getvalue()
        for hidden in (CALLER[1:], phone.derive(KEY, "sign"), phone.derive(KEY, "sip"), KEY):
            self.assertNotIn(hidden, log)

    def test_whoever_is_not_the_gateway_finds_no_such_address(self):
        self.line()
        nowhere = self.post(S.API + "/nothing", b"{}")
        self.assertEqual(nowhere[0], 404)
        now = int(time.time())
        for more in ({"altered": b"&Digits=1"}, {"stamp": now - phone.TOLERANCE - 5}, {"stamp": now + phone.TOLERANCE + 5}, {"stamp": "soon"}, {"stamp": "é"}, {"signed": False}, {"signed": False, "Digits": "1"},
                     {"key": KEY}, {"key": phone.derive(KEY, "sip")}, {"call": ""}, {"path": GATE + "/x"}):
            with self.subTest(more):
                self.assertEqual(self.gateway(**more), nowhere)
        self.assertEqual(self.post(GATE, b"x" * 20000), nowhere)
        self.assertEqual(self.post(GATE, None, "GET"), nowhere)
        self.assertEqual(self.rows("SELECT * FROM calls"), [])
        self.assertEqual(self.log.getvalue().count("without the signature of the gateway"), 1)

    def test_nothing_but_the_right_key_after_the_notice_dials(self):
        self.line()
        with self.assertRaises(S.Refused):
            self.phone._dial({"consent": None, "lang": "fr"})
        self.assertEqual(self.key("1", "notice"), MENU)         # no language yet
        self.key("1")
        self.assertEqual(self.key("1"), notice("fr"))           # the key of the menu, sent again
        for digits in ("", "2", "11", "9"):
            self.assertEqual(self.key(digits, "notice"), notice("fr"), digits)
        for _ in range(phone.KEYS):
            self.assertEqual(self.key("0", "notice"), notice("fr", "rights"))
        self.assertEqual(self.key("0", "notice"), ["nokey-fr", "Hangup"])
        self.assertEqual(self.rows("SELECT * FROM phone_consents"), [])

    def test_three_wrong_codes_end_the_call(self):
        self.line()
        for digits, message in (("123456", "badcode"), ("1234567890", "nofile")):
            first, *rest = self.key(digits)
            self.assertEqual((first, rest), (("at=menu", *(f"{message}-{lang}" for lang in LANGS), "menu-all"), MENU[1:]))
        self.assertEqual(self.key("77"), ["badcode-fr", "badcode-nl", "badcode-en", "Hangup"])

    def test_one_caller_at_a_time(self):
        self.line()
        for call in ("c1", "c2"):
            self.key("1", call=call)
        self.assertEqual(self.key("1", "notice"), DIAL)
        self.assertEqual(self.key("1", "notice", "c2"), ["busy-all", "Hangup"])         # both had heard the notice
        self.assertEqual(told(self.ring("c3")), ["busy-all", "Hangup"])
        self.assertEqual((self.phone.status(), self.phone.admin()["shut"]), ({"number": NUMBER, "open": False}, "busy"))
        self.assertEqual(self.over(), [])
        self.assertEqual(told(self.ring("c3")), MENU)

    def test_the_owner_reads_the_minutes_that_were_spoken(self):
        self.line(monthly_minutes=11)
        self.set("INSERT INTO calls(call, at, client, state, talked, seconds) VALUES ('old', ?, 'x', 'done', ?, 60)", *[time.time()] * 2)
        self.key("1")
        self.key("1", "notice")
        self.assertEqual([self.phone.admin()[name] for name in ("minutes", "shut")], [1.0, "minutes"])      # the limit counts the longest that this call may last

    def test_too_many_calls_are_not_picked_up(self):
        self.line(daily_calls=2)
        for number in (CALLER, ""):          # those who hide their number are one caller
            for n in range(2):
                self.key("12" if n else "1", call=f"{number}{n}", number=number)
            self.assertEqual(told(self.ring(f"{number}2", number=number)), ["Reject"])
        self.assertEqual((len(self.rows("SELECT * FROM calls")), len(self.rows("SELECT DISTINCT client FROM calls"))), (4, 2))
        self.assertEqual(told(self.ring("other", number="+32470000002")), MENU)
        self.assertEqual(told(self.ring(CALLER + "0")), notice("fr"))       # a call that was taken goes on
        client, = self.rows("SELECT client FROM calls WHERE call='other'")[0]
        self.set("INSERT INTO blocked(client, until) VALUES (?,?)", client, time.time() + 60)
        self.assertEqual(told(self.ring("again", number="+32470000002")), ["Reject"])

    def test_a_busy_line_does_not_use_up_the_calls_of_whoever_redials(self):
        self.line(daily_calls=2)
        self.key("1", call="other", number="+32470000002")
        self.key("1", "notice", "other", number="+32470000002")
        for n in range(phone.REDIALS):
            self.assertEqual(told(self.ring(f"c{n}")), ["busy-all", "Hangup"])
        self.assertEqual(told(self.ring("more")), ["Reject"])       # that is a machine
        self.over("other", number="+32470000002")
        self.set("DELETE FROM calls WHERE call='c0'")
        self.assertEqual(told(self.ring("free")), MENU)

    def test_one_caller_has_so_many_minutes_and_still_hears_an_answer(self):
        minutes, days = phone.CALLER
        self.assertEqual((minutes, days), (40, 30))
        self.line(daily_calls=100)
        self.key("1", call="old")
        self.key("1", "notice", "old")
        self.over("old")
        self.set("UPDATE calls SET seconds=?", 60 * (minutes - 6))
        self.assertEqual(self.key("1"), notice("fr"))
        self.set("UPDATE calls SET seconds=seconds+1 WHERE call='old'")
        self.assertEqual(self.key("1", "notice"), ["closed-fr", "Hangup"])
        for digits, answer in (("2", "closed-nl"), ("123456", "closed-all")):
            self.assertEqual(self.key(digits, call="c2"), [answer, "Hangup"])
        self.assertEqual(self.key("1234567890", call="c2")[0][1], "nofile-fr")      # the number of a request is still heard
        self.assertEqual(self.key("2", call="c3", number="+32470000002"), notice("nl"))
        self.assertTrue(self.phone.status()["open"])        # for everybody else
        self.set("UPDATE calls SET talked=talked-? WHERE call='old'", (days + 1) * 86400)
        self.assertEqual(self.key("2", call="c2"), notice("nl"))

    def test_the_telephone_closes_before_the_budget_of_the_team(self):
        self.talking(form(), form())
        self.assertEqual(phone.SHARE, 0.4)
        self.spend(0.29)
        self.assertEqual((self.phone.admin()["shut"], told(self.ring("c2"))), ("busy", ["busy-all", "Hangup"]))
        self.spend(0.02)        # less than a quarter of its share is left: a call that begins would stop half-way
        self.assertEqual((self.phone.admin()["shut"], self.phone.status()["open"]), ("budget", False))
        self.assertEqual(self.hears("Le réseau marche ?")[1], False)       # the call under way goes on
        self.spend(0.1)
        self.assertEqual(self.hears("Et Bruxelles ?"), ([("LotteFR", phone.CLOSED["fr"])], True))
        self.assertIsNone(self.team_._shut())       # the written team goes on
        self.over()
        self.set("UPDATE usage SET day='2020-01-01'")
        self.assertIsNone(self.phone.admin()["shut"])
        with mock.patch.dict(self.team_.conf, daily_usd=1000.0, monthly_usd=0.1):
            self.spend(0.0001)
            self.assertEqual(self.phone.admin()["shut"], "budget")

    def test_the_line_closes_with_the_team_and_after_its_minutes(self):
        self.line(monthly_minutes=10)
        for why, heard in (("pause", ["closed-all", "Hangup"]), ("budget", SHUT), ("error", SHUT)):
            self.shut(why)
            self.assertEqual((told(self.ring(why)), told(self.ring(why))), (heard, heard))
            self.assertEqual((self.phone.admin()["shut"], self.phone.status()["open"]), (why, False))
            # the menu is there for the number of a request, and for nothing else; a key tells a language
            for digits, lang in (("1", "fr"), ("2", "nl"), ("3", "en"), ("4", "all"), ("123456", "all")):
                self.assertEqual(self.key(digits, call=why), [f"closed-{lang}", "Hangup"])
            self.assertEqual(self.key("1234567890", call=why)[0][1], "nofile-fr")
        self.shut(None)
        self.set("DELETE FROM calls")
        self.key("1")
        self.shut("budget")
        self.assertEqual(self.key("1", "notice"), ["closed-fr", "Hangup"])
        self.shut(None)
        self.set("UPDATE calls SET state='done', talked=?, seconds=241", time.time())
        self.assertEqual(told(self.ring("c2")), SHUT)
        self.assertEqual({k: v for k, v in self.phone.admin().items() if k in ("open", "shut", "minutes", "calls_today", "monthly_minutes")},
                         {"open": False, "shut": "minutes", "minutes": 4.0, "calls_today": 2, "monthly_minutes": 10})
        self.set("UPDATE calls SET seconds=240")
        self.assertEqual(told(self.ring("c2")), MENU)
        self.set("UPDATE calls SET seconds=9999, talked=?", time.time() - 32 * 86400)       # last month
        self.assertEqual(told(self.ring("c2")), MENU)


class CodeTests(Line):
    def code(self, n=1, status=200, **more):
        got, body = self.post(S.API + "/phone", json.dumps({"secret": secret(n), "lang": "fr", **more}))
        self.assertEqual(got, status, body)
        return json.loads(body)

    def test_a_code_ties_the_call_to_the_page(self):
        self.line()
        given = self.code()
        self.assertEqual((given["number"], set(given)), (NUMBER, {"number", "code", "expires"}))
        self.assertRegex(given["code"], r"^[1-9]\d{5}$")
        self.assertAlmostEqual(given["expires"], time.time() + phone.CODE_S, delta=5)
        self.assertNotIn(given["code"], json.dumps(self.rows("SELECT * FROM phone_codes")))
        code = self.code()["code"]
        self.assertEqual(self.key(given["code"])[0][1:], ("badcode-fr", "badcode-nl", "badcode-en", "menu-all"))        # the page asked for another
        self.assertEqual(self.key(code), notice("fr"))
        self.assertEqual((self.seen(), self.story()), (("waiting", "team"), [("lotte", "ring")]))
        self.assertEqual(self.key(code), notice("fr"))
        self.assertEqual(self.key(code, call="c2")[0][1], "badcode-fr")         # good once
        self.assertEqual(self.code(status=409)["code"], "exists")
        self.assertEqual(self.work(), self.team_._work())       # nothing for the written team while its caller speaks
        self.assertEqual(self.key("1", "notice"), DIAL)
        self.assertEqual(self.story(), [("lotte", "ring"), ("lotte", "talk")])

    def test_a_code_dies_after_ten_minutes(self):
        self.line()
        code = self.code()["code"]
        self.set("UPDATE phone_codes SET expires=?", time.time() - 1)
        self.assertEqual(self.key(code)[0][1], "badcode-fr")
        self.store.age(time.time(), 90)
        self.assertEqual(self.rows("SELECT * FROM phone_codes"), [])

    def test_the_page_knows_whether_its_code_still_waits(self):
        looks = lambda: json.loads(self.post(S.API + "/thread", None, "GET", Authorization=f"Bearer {secret(1)}")[1]).get("code")
        self.line()
        self.assertEqual(looks(), "unknown")
        code = self.code()["code"]
        self.assertEqual(looks(), "waiting")
        self.set("UPDATE phone_codes SET expires=?", time.time() - 1)
        self.assertEqual(looks(), "unknown")
        code, read = self.code()["code"], self.store.read

        def typed(one):         # at the very moment when the page looks
            try:
                return read(one)
            finally:
                self.key(code)
        with mock.patch.object(self.store, "read", typed):
            self.assertNotEqual(looks(), "unknown")
        self.key(code)
        self.assertIsNone(looks())
        self.over()             # nothing is left of a call without a word
        self.assertEqual(looks(), "unknown")

    def test_without_consent_the_page_has_no_request(self):
        self.line()
        self.key(self.code()["code"])
        self.assertEqual(self.over(), [])
        with self.assertRaises(S.Refused):
            self.store.read(secret(1))
        self.assertEqual((self.rows("SELECT * FROM threads"), self.call_row("state", "thread", "words", "seconds")), ([], ("done", None, "{}", 0)))

    def test_the_page_is_told_whether_somebody_can_answer(self):
        self.line()
        shown = lambda: json.loads(self.post(S.API, None, "GET")[1])["team"]["phone"]
        self.assertEqual(shown(), {"number": NUMBER, "open": True})
        self.shut("pause")
        self.assertEqual((shown(), self.code(status=503)["code"]), ({"number": NUMBER, "open": False}, "closed"))
        self.shut(None)
        for more in ({"lang": "de"}, {"secret": "short"}, {"secret": 5}, {"more": 1}):
            self.assertEqual(self.code(status=400, **more)["code"], "invalid")
        self.assertEqual(self.post(S.API + "/phone", json.dumps({"secret": secret(1), "lang": "fr"}), Origin="https://evil.example")[0], 403)
        self.key("1")
        self.key("1", "notice")
        self.assertEqual(self.code(status=503)["code"], "busy")

    def test_the_pages_that_ask_share_one_look_at_the_line(self):
        self.line()
        shown, asked = lambda: (lambda status, body: (status, json.loads(body)["team"]["phone"]["open"]))(*self.post(S.API, None, "GET")), []
        self.assertEqual(shown(), (200, True))
        stores = self.store, self.team_.mind.store
        for store in stores:
            connect = mock.patch.object(store, "connect", side_effect=lambda own=store.connect: asked.append(1) or own())
            connect.start()
            self.addCleanup(connect.stop)
        self.assertEqual(({shown() for _ in range(20)}, asked), ({(200, True)}, []))
        self.key("1")
        self.key("1", "notice")
        self.assertEqual(shown(), (200, False))         # at once: a call began
        self.over()
        self.assertEqual(shown(), (200, True))
        for store in stores:
            self.phone.seen = float("-inf"), True
            with mock.patch.object(store, "connect", side_effect=database_error):
                self.assertEqual([shown() for _ in range(2)], [(200, False)] * 2)
        self.phone.seen = time.monotonic() - phone.SEEN - 1, False
        self.assertEqual(shown(), (200, True))

    def test_a_visitor_who_is_blocked_gets_no_code(self):
        self.line()
        self.code()
        self.set("INSERT INTO blocked(client, until) SELECT client, ? FROM phone_codes", time.time() + 60)
        self.assertEqual(self.post(S.API + "/phone", json.dumps({"secret": secret(2), "lang": "fr"}))[0], 403)


class TalkTests(Line):
    def test_only_elevenlabs_during_a_call_gets_an_agent(self):
        self.line(form())
        nowhere, asked = self.post(S.API + "/nothing", b"{}"), json.dumps({"messages": [{"role": "user", "content": "Allô ?"}]})
        for bearer in ({}, {"Authorization": ""}, {"Authorization": "Bearer"}, {"Authorization": f"Bearer {KEY[1:]}"}, {"Authorization": KEY}, {"Authorization": f"Bearer {phone.derive(KEY, 'gate')}"}):
            self.assertEqual(self.post(CHAT, asked, **bearer), nowhere)
        self.assertEqual(self.post(CHAT, None, "GET", Authorization=f"Bearer {KEY}"), nowhere)
        for body, status, more in (("[]", 400, {}), ("{", 400, {}), ("{}", 413, {"Content-Length": "300000"})):
            self.assertEqual(self.post(CHAT, body, Authorization=f"Bearer {KEY}", **more)[0], status)
        words, bye = self.chat([{"role": "user", "content": "Allô ?"}])         # around the gate, on the agent's own page
        self.assertEqual((words.count("</Lotte"), bye, self.claude.calls), (3, True, []))
        for messages in (None, "x", [None, {"role": "user"}, {"role": "user", "content": [None, {"text": 5}]}]):
            self.assertTrue(self.chat(messages)[1])

    def test_a_check_of_the_line_leaves_its_caller_alone(self):
        go, answer = self.slow('{"lang": "fr", "to": "none", "letter": "", "bye": "no", "say": "Une phrase. D', 'eux phrases."}')
        self.talking(answer)
        self.talk.append({"role": "user", "content": "Le réseau"})
        response, first = self.begin()
        for messages in ([], None):         # what deploy/phone/setup.py --check sends
            words, bye = self.chat(messages)
            self.assertEqual((words.count("</Lotte"), bye), (3, True))
        go.set()
        rest = response.read().decode()
        self.assertIn("Deux phrases.", rest)
        self.assertTrue(rest.endswith("data: [DONE]\n\n"))
        self.assertEqual(self.call_row("turns"), (1,))

    def test_an_answer_is_spoken_sentence_by_sentence_in_the_voice_of_its_agent(self):
        self.talking(form("Oui, le réseau fonctionne. 390 répéteurs sur 431 sont en service."), listed=[])
        self.assertEqual(self.hears("Bonjour, le réseau marche ?"), ([("LotteFR", "Oui, le réseau fonctionne."), ("LotteFR", "390 répéteurs sur 431 sont en service.")], False))
        call, = self.claude.calls
        self.assertEqual((call["tool_choice"], call["output_config"]["effort"], call["max_tokens"]), ({"type": "none"}, "low", phone.ROOM))
        self.assertIn("Lotte: Bonjour, ici Lotte, une IA.", self.sent())
        self.assertIn("Caller: Bonjour, le réseau marche ?", self.sent())
        self.assertNotIn("The instructions of their dashboard", json.dumps(call))
        self.assertIn(("phone:lotte", 1), [(row["route"], row["calls"]) for row in self.usage()])

    def test_the_line_goes_from_agent_to_agent(self):
        self.talking(form("Je vous passe Bram pour votre répéteur.", to="bram"), LOOK, form("[[bbbbbbbb]] est probablement en panne : silencieux depuis 7 h. Vérifiez son alimentation."),
                     form("Je vous passe Inès pour l’alerte.", to="ines"), form("Ouvrez la page du répéteur sur bemeshlink.app."))
        spoken, bye = self.hears("Mon répéteur BE-BRU-DOWN ne répond plus.")
        self.assertEqual((spoken, bye), ([("LotteFR", "Je vous passe Bram pour votre répéteur."), ("BramFR", "Ici Bram, une autre IA de l’équipe."), ("BramFR", phone.LOOK["fr"]),
                                          ("BramFR", "BE BRU DOWN est probablement en panne : silencieux depuis 7 heures."), ("BramFR", "Vérifiez son alimentation.")], False))
        self.assertEqual((self.call_row("agent"), self.team_.presence()["busy"]), (("bram",), ["bram"]))
        first, second, third = self.claude.calls
        self.assertEqual(first["system"][:2], second["system"][:2])         # one cache for the line
        self.assertEqual((first["tools"], first["system"][2]["text"] != second["system"][2]["text"]), (second["tools"], True))
        self.assertIn("Lotte has just handed you this call", self.sent(1))
        spoken, _ = self.hears("Merci. Comment être prévenu ?")
        self.assertEqual([voice for voice, _ in spoken], ["BramFR", "InesFR", "InesFR"])
        self.assertIn("<evidence>\nfind_relays", self.sent())           # what was looked up stays with the call
        self.assertIn(f"Lotte: Je vous passe Bram pour votre répéteur.Bram: Ici Bram, une autre IA de l’équipe. {phone.LOOK['fr']}", self.sent())

    def test_three_hand_overs_and_no_more(self):
        self.talking(form("Bram prend la ligne.", to="bram"), form("Inès prend la ligne.", to="ines"), form("Victor prend la ligne.", to="victor"), form("Je vous passe Bram.", to="bram"),
                     form("Voyons cela ensemble."))
        spoken, _ = self.hears("Allô ?")
        self.assertEqual([voice for voice, _ in spoken], ["LotteFR", "BramFR", "BramFR", "InesFR", "InesFR", "VictorFR", "VictorFR"])
        self.assertEqual(spoken[-1][1], "Voyons cela ensemble.")        # nobody announces Bram, who will not come
        self.assertIn('No hand-over is left: "to" is "none"', self.sent(3))
        self.assertIn("“Je vous passe Bram.”, nor what followed it: no hand-over is left", self.claude.calls[4]["messages"][-1]["content"])
        self.assertEqual((self.call_row("agent"), len(self.claude.calls)), (("victor",), 5))

    def test_a_tool_of_another_desk_is_refused(self):
        self.talking(form("Victor prend la ligne.", to="victor"), ("tool_use", [tool("reach", "t1", lat=50.8, lon=4.3)]), form("Je ne peux pas le dire."))
        self.hears("Qui a accès à mon nœud ?")
        result = self.claude.calls[-1]["messages"][-1]["content"][0]
        self.assertEqual((result["is_error"], result["content"][0]["text"]), (True, "This tool is not of your desk."))

    def test_what_code_cannot_check_is_not_said(self):
        self.talking(form("Je vois. Il est muet depuis 487 h. Bonne soirée."), form("Son dernier signal date de ce matin."),
                     form("Il a 93 ans de panne."), form("Il a trente-sept ans."))
        self.assertEqual(self.hears("Et mon répéteur ?")[0], [("LotteFR", "Je vois."), ("LotteFR", "Son dernier signal date de ce matin.")])
        self.assertIn("The program did not say “Il est muet depuis 487 h.”, nor what followed it: the figure 487", self.claude.calls[1]["messages"][-1]["content"])
        spoken, bye = self.hears("Depuis combien de temps exactement, en années ?")         # wrong twice: the team will check
        self.assertEqual((spoken, bye), ([("LotteFR", phone.UNSURE["fr"]), ("LotteFR", read("Depuis combien de temps exactement, en années ?"))], False))
        self.assertEqual(len(self.claude.calls), 4)

    def test_no_sentence_promises_nor_passes_for_a_person(self):
        for words in ("Je suis une vraie personne.", "J’ai transmis votre demande.", "Je note votre demande.", "Écrivez à jean@example.org.", "Votre numéro est le 0470 12 34 56.", "Voyez evil.example.com."):
            with self.subTest(words):
                self.talking(form(words), form(words))
                spoken, _ = self.hears("Bonjour ?")
                self.assertEqual(spoken[0], ("LotteFR", phone.UNSURE["fr"]))
                self.over()

    def test_no_sentence_tells_what_the_line_did_not_do_nor_can_know(self):
        self.talking()
        turn = phone.Turn(self.phone, self.phone.on_line(time.time()), None, [("user", "Remboursez-moi 50 euros et effacez mon nœud.")])
        turn.tools = self.phone.tools("fr")
        doubts = lambda words, **more: turn._doubts(words, "Caller: Remboursez-moi 50 euros. Il est muet depuis 7 jours, en 2026.", "none", more.get("letter", ""))
        for turn.agent, turn.lang, refused in (
                ("victor", "fr", ("Vous serez remboursé de 50 euros.", "Nous vous rembourserons.", "C’est fait.", "Votre nœud est supprimé de la carte.", "Votre nœud vient d’être effacé.", "Votre compte est créé.",
                                  "J’efface votre nœud maintenant.", "Je l’ai supprimé.", "Quelqu’un va vous rappeler ce soir.", "Vous recevrez un e-mail ce soir.", "L’éditeur vous rappelle ce soir.", "Une personne vous répond dans la journée.", "Je m’en occupe tout de suite.",
                                  "C’est effacé.", "C’est bien effacé.", "Votre appel est effacé.", "L’appel a été effacé.", "Votre appel a bien été effacé.", "Votre nœud a déjà été supprimé.", "Vos données ont bien été effacées.", "Cette conversation est supprimée.", "C’est annulé.",
                                  "Votre demande est annulée.", "L’équipe s’en charge.", "112 répéteurs sont en service.",
                                  "Votre répéteur a reçu 112 messages.", "Il a 112 voisins.", "Le réseau compte 1813 répéteurs.")),
                ("bram", "nl", ("Dit gesprek is gewist.", "Je gesprek is nu gewist.", "Het is gewist.", "Het is al geannuleerd.", "Je knooppunt is gewist.", "Dat is terugbetaald.", "Iemand belt je terug.", "We bellen je straks terug.", "Ik wis je node nu.", "Je node is van de kaart gehaald.", "Je krijgt je geld terug.", "Het team antwoordt je vandaag.", "Het is geregeld.", "Ik regel het.")),
                ("ines", "en", ("This call is erased.", "Your call has been deleted.", "It’s erased.", "It has been cancelled.", "Your node is deleted.", "It’s done.", "Someone calls you back.", "Somebody will call you tonight.", "I’m deleting your node now.", "Your node has been taken off the map.", "You’ll get a refund.", "The team answers you today.", "I’m on it.", "Your account was created."))):
            for words in refused:
                for letter in ("", "Une demande."):         # a letter makes none of it true
                    self.assertTrue(doubts(words, letter=letter), words)
        for turn.agent, turn.lang, said_ in (
                ("victor", "fr", (*(by["fr"] for by in phone.UNDONE.values()), "Votre appel n’est pas effacé.", "Le nœud est supprimé une fois le code reçu.", "Votre nœud n’est pas effacé.", "Le mot de passe est obligatoire.", "Le propriétaire reçoit un code par radio.", "La carte est corrigée quand il revient.",
                                  "Ce bug est corrigé dans cette version du firmware.", "Avec un factory reset, tout est effacé.", "Le contact est ensuite supprimé de votre téléphone.", "Le mot de passe est dans les réglages.")),
                ("bram", "fr", ("Le répéteur est muet depuis 7 jours.", "Débranchez-le, puis rebranchez-le.", "Est-ce que c’est fait ?", "Appelez le 112.", "Raccrochez et appelez le 112 maintenant.", "Pour une détresse, appelez le 0800 32 123.", "Faites le cent douze.")),
                ("bram", "nl", (*(by["nl"] for by in phone.UNDONE.values()), "Dit gesprek is niet gewist.", "De repeater is stil sinds 7 dagen.", "Een knooppunt wordt gewist na 7 dagen stilte.", "Bel 1813, dat is gratis.", "Bel de Zelfmoordlijn op 1813.", "Is het gelukt?", "Het wachtwoord is het woord dat je zelf koos.",
                                  "Het contact wordt dan verwijderd van je telefoon.")),
                ("ines", "en", (*(by["en"] for by in phone.UNDONE.values()), "This call is not erased.", "The node is removed once the code is received.", "Is it done?", "Call 1 1 2 now.", "The owner gets a code by radio.", "That bug is fixed in this version.",
                                  "Your repeater is fixed to the mast.", "Your messages are deleted from the phone only."))):
            for words in said_:
                self.assertEqual([why for why in doubts(words) if "7" not in why], [], words)

    def test_a_figure_that_looks_like_an_emergency_number_drops_no_letter(self):
        self.talking(form("Je propose ceci. Il a 112 voisins.", letter=EndTests.LETTER), form("", letter=EndTests.LETTER))
        self.assertEqual(self.hears("Il manque mon répéteur de Namur.")[0], [("LotteFR", "Je propose ceci."), ("LotteFR", read(EndTests.LETTER))])

    def test_the_same_turn_asked_again_is_the_same_answer_paid_once(self):
        self.talking(form())
        self.hears("Le réseau marche ?")
        before = self.talk.pop()["content"]
        self.assertEqual((self.chat(self.talk), len(self.claude.calls)), ((before, False), 1))
        self.claude.script, self.claude.gate = [form("Oui.")], threading.Event()
        self.talk += [{"role": "assistant", "content": before}, {"role": "user", "content": "Et Bruxelles ?"}]
        got = []
        pair = [threading.Thread(target=lambda: got.append(self.chat(self.talk)), daemon=True) for _ in range(2)]
        for one in pair:
            one.start()
        self.wait(lambda: len(self.claude.calls) == 2)
        self.claude.gate.set()
        for one in pair:
            one.join(8)
        self.assertEqual((got, len(self.claude.calls)), ([("<LotteFR>Oui.</LotteFR> ", False)] * 2, 2))

    def slow(self, *pieces):
        """An answer whose next pieces wait for the event that is given."""
        blocks, go = Slowly(text(piece) for piece in pieces), threading.Event()
        blocks.wait = lambda: go.wait(5)
        return go, ("end_turn", blocks)

    def begin(self):
        """(the connection, its first sentence) of a turn that goes on."""
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        self.addCleanup(connection.close)
        connection.request("POST", CHAT, json.dumps({"messages": self.talk}), {"Host": "mesh.test", "Content-Type": "application/json", "Authorization": f"Bearer {KEY}"})
        response = connection.getresponse()
        return response, json.loads(response.readline()[6:])["choices"][0]["delta"]["content"]

    def test_a_caller_who_hangs_up_or_goes_on_speaking_stops_the_model_and_its_cost_is_kept(self):
        for speaks in (False, True):
            with self.subTest(speaks=speaks):
                go, answer = self.slow('{"lang": "fr", "to": "none", "letter": "", "bye": "no", "say": "Une phrase. D', "eux phrases. T", 'rois phrases."}')
                self.talking(answer, form("Je vous écoute."))
                self.talk.append({"role": "user", "content": "Le réseau"})
                response, first = self.begin()
                self.assertEqual(first, "<LotteFR>Une phrase.</LotteFR> ")
                if speaks:
                    then = []
                    other = threading.Thread(target=lambda: then.append(self.hears("marche-t-il ?")), daemon=True)
                    other.start()
                    self.wait(lambda: self.phone.at is None or self.phone.at.key != hashlib.sha256(json.dumps(["Le réseau"]).encode()).hexdigest())
                else:
                    response.close()
                go.set()
                if speaks:
                    other.join(8)
                    self.assertEqual(then, [([("LotteFR", "Je vous écoute.")], False)])
                self.wait(lambda: self.phone.at is None and not self.rows("SELECT * FROM reservations"))
                self.assertEqual(answer[1].read, 2)         # the third piece was not waited for
                usage, = [row for row in self.usage() if row["route"] == "phone:lotte"]
                self.assertEqual(usage["calls"], 2 if speaks else 1)
                self.assertGreater(usage["usd"], 0)
                self.assertNotIn("Une phrase", self.call_row("words")[0])
                self.over()
                self.set("DELETE FROM usage")

    def test_a_silence_of_the_model_is_filled_once(self):
        with mock.patch.object(phone, "FILL_S", 0.05):
            self.talking(form("Oui."), form("Non."))
            self.claude.gate = threading.Event()
            self.talk.append({"role": "user", "content": "Ça marche ?"})
            response, first = self.begin()
            self.assertIn(first, [f"<LotteFR>{words}</LotteFR> " for words in phone.FILL["fr"]])
            self.claude.gate.set()
            self.assertIn("<LotteFR>Oui.</LotteFR>", response.read().decode())
        self.assertLess(phone.FILL_S, 3)

    def test_what_fills_a_silence_is_long_enough_to_be_spoken_at_once(self):
        """ElevenLabs keeps short words until others follow: « Voyons... » was heard with the answer, 4 to 11 seconds late."""
        for lang in LANGS:
            for words in (*phone.FILL[lang], phone.LOOK[lang], phone.ALARM[lang]):
                self.assertGreaterEqual(len(words), phone.SPOKEN, words)
                self.assertEqual(guard.blocked(phone.HELP.sub("", words)), [], words)
        with mock.patch.object(phone, "FILL_S", 0.05):
            self.talking(form("Je vous passe Bram.", to="bram"), LOOK, form("Rien à signaler."))
            self.claude.gate = threading.Event()
            self.talk.append({"role": "user", "content": "Et mon répéteur ?"})
            response, first = self.begin()
            self.assertIn(first, [f"<LotteFR>{words}</LotteFR> " for words in phone.FILL["fr"]])
            with redirect_stderr(StringIO()) as log:
                self.claude.gate.set()
                answer = response.read().decode()
                self.wait(lambda: "over after" in log.getvalue())
        self.assertIn("Rien à signaler.", answer)
        self.assertIn(f"<BramFR>{phone.LOOK['fr']}</BramFR>", answer)       # after a hand-over nothing else fills the search
        self.assertRegex(log.getvalue(), r"Support telephone: answer \d+, the model asked after \d+\.\d s, first words after \d+\.\d s, over after \d+\.\d s\n")

    def test_somebody_in_danger_hears_where_to_call_whatever_the_state_of_the_line(self):
        for words, lang, answer in (("mon père est blessé", "fr", phone.DANGER), ("je veux en finir", "fr", phone.DISTRESS), ("he's unconscious", "en", phone.DANGER), ("ik wil er een eind aan maken", "nl", phone.DISTRESS)):
            spoken = ("Lotte" + lang.upper(), answer[lang])
            with self.subTest(words):
                self.talking()
                self.shut("budget")
                self.assertEqual(self.hears(words), ([spoken], False))
                self.shut(None)
                self.set("UPDATE calls SET turns=?, talked=?", phone.TURNS, time.time() - 5.5 * 60)
                self.assertEqual(self.hears(words + " !"), ([spoken], False))
                self.set("UPDATE calls SET words=?", json.dumps({"over": "erase"}))
                self.assertEqual(self.hears(words), ([(spoken[0], f"{answer[lang]} {phone.ERASED[lang]}")], True))
                closed = [(spoken[0], ending(lang=lang, first=answer))], True
                with mock.patch.object(phone.Phone, "on_line", side_effect=database_error), redirect_stdout(StringIO()):
                    self.assertEqual(self.hears(words), closed)
                self.over()
                self.assertEqual(self.hears(words), closed)     # a conversation that has no call
                self.assertEqual(self.claude.calls, [])

    def test_what_no_model_has_judged_gets_the_emergency_number_first(self):
        down = [APIStatus(500)] * 2
        said = (("J’ai du mal à respirer.", "fr"), ("Ik krijg geen lucht meer.", "nl"), ("My husband won’t wake up.", "en"))
        for (words, lang), state in zip(said * 2, ("down", "budget", "pause", "reserve", "late", "storage")):
            with self.subTest(words, state=state):
                self.talking(*down)
                self.set("UPDATE calls SET lang=?", lang)
                if state in ("budget", "pause"):
                    self.shut(state)
                elif state == "late":
                    self.set("UPDATE calls SET talked=?", time.time() - 5.5 * 60)
                broken = {"storage": (phone.Phone, "on_line", database_error), "reserve": (type(self.team_.mind.store), "reserve", BudgetReached)}.get(state)
                with mock.patch.object(broken[0], broken[1], side_effect=broken[2]) if broken else redirect_stdout(StringIO()):
                    spoken = self.hears(words)[0]
                self.assertTrue(spoken[0][1].startswith(phone.SAFE["fr" if state == "storage" else lang]), spoken)      # without its row, in the three languages
                self.over()
        for name, lang in ((name, lang) for name in ("UNSURE", "CLOSED", "OVER", "CHILD") for lang in LANGS):
            self.assertTrue(getattr(phone, name)[lang].startswith(phone.SAFE[lang]), (name, lang))
        self.assertIn("112", phone.PERSON["fr"])        # nor who is told that nobody picks up

    def test_somebody_in_danger_hears_that_sentence_until_the_danger_is_over(self):
        for words, warning, *script in (("mon père est blessé", phone.DANGER), ("je veux mourir", phone.DISTRESS), ("mon père est tombé de l'échelle", phone.DANGER, form("")),
                                        ("il est tout bleu", phone.DANGER, form(phone.DANGER["fr"], letter=EndTests.LETTER)), ("à quoi bon", phone.DISTRESS, form(phone.DISTRESS["fr"]))):
            with self.subTest(words):
                self.talking(*script, APIStatus(500), APIStatus(500))
                self.assertEqual(" ".join(said_ for _, said_ in self.hears(words)[0]), phone.ALARM["fr"] if "échelle" in words else warning["fr"])
                self.assertEqual(self.hears("...")[0], [("LotteFR", warning["fr"])])       # a silence: an empty turn, then our own answer last
                self.assertEqual(self.chat(self.talk), (f"<LotteFR>{warning['fr']}</LotteFR> ", False))
                self.assertEqual(self.hears("je suis tout seul dans le jardin avec lui"), ([("LotteFR", warning["fr"])], False))       # the model fails: no letter
                self.assertEqual(self.claude.script, [])
                self.hears_nothing_more()

    def test_an_order_to_call_takes_the_place_of_the_question_before_it(self):
        for words in ("Effacez cet appel, ça sent le gaz ici.", "Annulez ma demande, mon mari ne se réveille pas."):
            with self.subTest(words):
                order = form(phone.DANGER["fr"])
                self.talking(form("Voici.", letter=EndTests.LETTER), order, order, APIStatus(500), APIStatus(500))
                self.hears("mon répéteur n'apparaît plus")
                self.assertEqual(self.hears(words)[0][-1], ("LotteFR", phone.DANGER["fr"]))
                for then in ("...", "Oui.", "Oui."):        # to that sentence: not to the question, nor to the letter read before it
                    self.assertEqual(self.hears(then), ([("LotteFR", phone.DANGER["fr"])], False))
                self.assertEqual(self.claude.script, [])
                self.hears_nothing_more()

    def test_an_adult_who_was_told_to_call_hears_it_once_more_before_the_goodbye(self):
        for words, warning, lang in (("mon père est blessé", phone.DANGER, "fr"), ("ik wil dood", phone.DISTRESS, "nl")):
            for state, then in (("budget", "il est dans le jardin"), ("pause", "..."), ("late", "il est dans le jardin"), ("storage", "il est dans le jardin"), ("storage", "...")):
                with self.subTest(words, state=state, then=then):
                    self.talking()
                    self.hears(words)
                    goodbye = phone.CLOSED
                    if state == "late":
                        self.set("UPDATE calls SET talked=?", time.time() - 5.5 * 60)
                        goodbye = {lang: f"{phone.OVER[lang]} {phone.OVER_ELSE[lang]}"}
                    elif state != "storage":
                        self.shut(state)
                    with mock.patch.object(phone.Phone, "on_line", side_effect=database_error) if state == "storage" else redirect_stdout(StringIO()):
                        self.assertEqual(self.hears(then), ([("Lotte" + lang.upper(), ending(lang=lang, goodbye=goodbye, first=warning))], True))

    def test_a_storage_that_fails_for_a_turn_does_not_hang_up_on_a_child(self):
        fails = lambda: mock.patch.object(phone.Phone, "on_line", side_effect=database_error)
        for age, *script in (("J’ai treize ans.",), ("je suis en cinquième primaire", form("", bye="minor"))):
            with self.subTest(age):
                spoken = [("LotteFR", phone.DISTRESS["fr"])], False
                self.talking(*script)
                self.hears("Je veux mourir.")
                if not script:
                    with fails():
                        self.assertEqual(self.hears(age), spoken)
                self.assertEqual(self.hears(age), spoken)
                for then in ("Je suis toute seule.", "..."):
                    with fails():
                        self.assertEqual(self.hears(then), spoken)
                self.assertEqual(self.hears("Il fait noir."), spoken)
                self.hears_nothing_more()
        self.talking()          # the next caller is not that child
        self.assertFalse(self.phone.child)

    def test_a_child_who_was_told_to_call_hears_it_again_and_the_line_stays(self):
        down = [APIStatus(500)] * 2
        for words, age, lang, warning, *script in (
                ("Je veux mourir.", "J’ai treize ans.", "fr", phone.DISTRESS), ("Ik wil dood.", "Ik ben dertien.", "nl", phone.DISTRESS), ("mon papa est blessé", "j'ai neuf ans je suis tout seul", "fr", phone.DANGER),
                ("my dad fell off the roof", "I’m 11.", "en", phone.DANGER, form("")), ("mon papa est tombé de l'échelle", "je suis en cinquième primaire", "fr", phone.DANGER, *down, form("", bye="minor"))):
            with self.subTest(words):
                self.talking(form("Voici.", letter=EndTests.LETTER), *script)
                self.hears("mon répéteur n'apparaît plus")
                self.hears("oui")           # a letter that is approved goes too
                spoken = ([("Lotte" + lang.upper(), warning[lang])], False)
                fell = "fell" in words or "tombé" in words      # an agent looks at it too
                self.assertEqual(self.hears(words), ([(spoken[0][0][0], phone.ALARM[lang])], False) if fell else spoken)
                self.assertEqual(self.hears(age), spoken)
                calls = len(self.claude.calls)
                self.shut("budget")
                for then in ("il ne bouge pas, il s'appelle Tom", "...", "au revoir"):
                    self.assertEqual(self.hears(then), spoken)
                self.assertEqual(self.chat(self.talk)[1], False)        # a silence
                self.assertNotRegex(self.call_row("words")[0], "voudrais|Tom|ans")
                self.assertEqual(len(self.claude.calls), calls)
                self.hears_nothing_more()

    def test_a_child_in_danger_is_never_hung_up_on(self):
        self.talking()
        self.assertEqual(self.hears("mon papa est tombé de l'échelle, j'ai dix ans"), ([("LotteFR", phone.ALARM["fr"])], False))       # by the program alone
        self.assertEqual(self.hears("oui"), ([("LotteFR", phone.DANGER["fr"])], False))
        self.talking()
        self.hears("j'ai neuf ans et mon père ne respire plus")       # both at once
        self.assertEqual(json.loads(self.call_row("words")[0])["over"], "child")
        self.talking()
        self.assertEqual(self.hears("J’ai douze ans"), ([("LotteFR", phone.CHILD["fr"])], True))
        for words in ("mais mon père est blessé", "il est dans le jardin", "..."):        # the end of the call may be spoken over
            self.assertEqual(self.hears(words), ([("LotteFR", phone.DANGER["fr"])], False))
        self.assertEqual(self.hears("je veux mourir"), ([("LotteFR", phone.DISTRESS["fr"])], False))
        self.assertEqual(self.claude.calls, [])
        for warning in (phone.DANGER, phone.DISTRESS):      # only the agent saw both
            self.talking(form(warning["fr"], bye="minor"))
            for words in ("je suis en cinquième primaire et il est tout bleu", "allô ?"):
                self.assertEqual(self.hears(words), ([("LotteFR", warning["fr"])], False))

    def test_after_an_exclamation_a_model_that_fails_orders_nobody_to_call(self):
        down = [APIStatus(500)] * 2
        self.talking(form("Que montre l’écran ?"), *down * 2, form("Une phrase."), *down)
        self.hears("Au secours, mon Heltec ne marche plus !")
        for words in ("L’écran reste noir.", "Il est branché sur l’ordinateur."):
            self.assertEqual(self.hears(words), ([("LotteFR", f"{phone.SAFE['fr']} {phone.AGAIN['fr']}")], False))
        self.assertEqual(self.hears("...")[0], [("LotteFR", phone.WAIT["fr"])])
        self.hears("Au secours !")
        self.hears("mon père est blessé")       # this is no exclamation
        self.assertEqual(self.hears("il est dans le jardin")[0], [("LotteFR", phone.DANGER["fr"])])
        self.assertEqual(self.claude.script, [])
        self.hears_nothing_more()

    def test_no_letter_is_announced_to_somebody_who_was_told_to_call(self):
        self.talking(form("Je transmets.", letter=EndTests.LETTER), form(""))
        self.assertEqual(self.hears("mon père est tombé de l'échelle")[0], [("LotteFR", phone.ALARM["fr"])])
        self.assertIn("“Je transmets.”", self.claude.calls[1]["messages"][-1]["content"])
        self.hears_nothing_more()

    def test_an_exclamation_gets_the_sentence_once_then_its_answer(self):
        for words, lang in (("Au secours, mon répéteur ne marche plus !", "fr"), ("À l’aide, mon Heltec ne démarre plus.", "fr"), ("Le réseau s’étouffe sous les paquets.", "fr"),
                            ("My repeater is choking on the traffic.", "en"), ("I’m dying here, nothing works on this T-Deck.", "en"), ("Help! Help me! It won’t start.", "en")):
            with self.subTest(words):
                self.talking(*(form("Voyons cela.") for _ in range(2)))
                self.assertEqual(self.hears(words)[0], [("Lotte" + lang.upper(), phone.ALARM[lang]), ("LotteFR", "Voyons cela.")])
                self.assertEqual(self.hears(words)[0], [("LotteFR", "Voyons cela.")])

    def test_nobody_in_danger_is_offered_a_letter(self):
        letter = "Mon père est blessé sous mon répéteur."
        self.talking(form("Voici.", letter=letter), form("Raccrochez et appelez le 112 maintenant.", letter="Un accident sur le toit."), form("Voici.", letter=EndTests.LETTER), form("Vous n’êtes pas seul. Appelez le 0800 32 123."))
        self.assertEqual(self.hears("mon papa est sous le répéteur")[0], [("LotteFR", "Voici."), ("LotteFR", phone.DANGER["fr"])])         # the model saw it
        self.assertEqual(self.hears("il est coincé")[0], [("LotteFR", phone.DANGER["fr"])])
        self.hears("mon répéteur de namur n'apparaît plus")
        self.assertIn('"draft": "Je voudrais', self.call_row("words")[0])
        self.assertEqual(self.hears("mon mari est inconscient")[0], [("LotteFR", phone.DANGER["fr"])])
        self.hears("oui")           # to that sentence, not to the letter read before it
        self.assertNotIn("Je voudrais", self.call_row("words")[0])
        self.hears_nothing_more()

    def test_a_technical_question_with_such_a_word_gets_the_sentence_once_and_its_answer(self):
        self.talking(form("Non, MeshCore n’a pas de lien avec le 112."), form("Non plus."), form("Voici.", letter=EndTests.LETTER), form("", letter=EndTests.LETTER))
        self.assertEqual(self.hears("est-ce que je peux appeler le 112 avec meshcore")[0], [("LotteFR", phone.ALARM["fr"]), ("LotteFR", "Non, MeshCore n’a pas de lien avec le 112.")])
        self.assertIn("The program has just told them", self.sent())
        self.assertEqual(self.hears("et appeler les pompiers")[0], [("LotteFR", "Non plus.")])
        self.assertNotIn("The program has just told them", self.sent())
        self.assertEqual(len(self.hears("on peut appeler une ambulance non alors notez-le")[0]), 2)         # and a letter, as for any question
        self.shut("budget")
        self.assertEqual(self.hears("appeler le 112 alors")[0], [("LotteFR", ending(phone.UNNOTED["fr"]))])

    def test_the_code_answers_before_any_model(self):
        self.talking()
        for words, lang, *answer in (("Êtes-vous un robot ?", "fr", phone.YES_AI, phone.OR_PERSON), ("Ben je een mens?", "nl", phone.NO_AI, phone.OR_PERSON),
                                     ("Am I talking to a machine?", "en", phone.YES_AI, phone.OR_PERSON), ("...", "en", phone.WAIT), ("Mon père fait une crise cardiaque", "fr", phone.DANGER),
                                     ("Ik wil niet meer leven", "nl", phone.DISTRESS), ("Passez-moi un humain", "fr", phone.PERSON, phone.SUBJECT)):
            self.assertEqual(self.hears(words), ([("Lotte" + lang.upper(), " ".join(part[lang] for part in answer))], False), words)
        self.assertEqual(self.claude.calls, [])
        self.over()
        self.assertEqual(self.rows("SELECT * FROM threads"), [])        # nothing was asked, nothing is kept

    def test_a_long_question_with_a_fixed_part_gets_both_answers(self):
        self.talking(form("Le réseau fonctionne."))
        spoken, _ = self.hears("Êtes-vous un robot ? Et par ailleurs j’aimerais savoir si le réseau fonctionne bien aujourd’hui à Bruxelles.")
        self.assertEqual([words for _, words in spoken], [f"{phone.YES_AI['fr']} {phone.OR_PERSON['fr']}", "Le réseau fonctionne."])

    def test_a_fixed_answer_stands_alone_only_when_nothing_else_was_said(self):
        robot, human = ({lang: f"{told_[lang]} {phone.OR_PERSON[lang]}" for lang in LANGS} for told_ in (phone.YES_AI, phone.NO_AI))
        for words, lang, answer in (("Vous êtes un robot ? J’ai du mal à respirer.", "fr", robot), ("Are you a robot? My husband won’t wake up.", "en", robot), ("Is dit een mens? Ik krijg geen lucht meer.", "nl", human),
                                    ("Vous êtes un robot ? Je ne suis pas bien.", "fr", robot), ("Annulez ma demande, mon mari ne se réveille pas.", "fr", phone.EARLIER), ("Effacez cet appel, ça sent le gaz ici.", "fr", phone.ASK["erase"]),
                                    ("Passez-moi un humain, mon mari ne se réveille pas.", "fr", phone.PERSON)):
            with self.subTest(words):
                self.talking(form(phone.DANGER[lang], lang=lang), form(phone.DANGER[lang], lang=lang))
                voice = "Lotte" + lang.upper()
                self.assertEqual(self.hears(words), ([(voice, answer[lang]), (voice, phone.DANGER[lang])], False))
                self.assertEqual(f"The program has just told them: “{answer[lang]}”" in self.sent(), answer is not phone.PERSON)
                self.hears_nothing_more()
        for words in ("Bonjour Lotte, vous êtes un robot, s’il vous plaît ?", "Dites-moi, est-ce que je parle à une machine ?", "Euh, hello, are you a robot please?", "Dag, ben je een robot?", "Effacez cet appel, merci, au revoir.",
                      "Erase this call and everything about me."):
            with self.subTest(words):
                self.talking()
                self.assertEqual(len(self.hears(words)[0]), 1)
                self.assertEqual(self.claude.calls, [])
        self.talking(form(""))          # nothing in the rest needed an answer
        self.assertEqual(self.hears("Vous êtes un robot, on dirait ?")[0], [("LotteFR", robot["fr"])])

    def test_a_fixed_answer_that_no_model_can_complete_begins_with_the_emergency_number(self):
        robot, erase, down = f"{phone.YES_AI['fr']} {phone.OR_PERSON['fr']}", phone.ASK["erase"]["fr"], [APIStatus(500)] * 2
        for state in ("late", "budget"):
            for words, answer in (("Vous êtes un robot ? J’ai du mal à respirer.", robot), ("Annulez ma demande, mon mari ne se réveille pas.", phone.EARLIER["fr"]), ("Effacez cet appel, ça sent le gaz ici.", erase)):
                with self.subTest(words, state=state):
                    self.talking()
                    if state == "budget":
                        self.shut(state)
                    else:
                        self.set("UPDATE calls SET talked=?", time.time() - 5.5 * 60)
                    closed = answer is robot and state == "budget"
                    self.assertEqual(self.hears(words), ([("LotteFR", phone.CLOSED["fr"] if closed else f"{phone.SAFE['fr']} {answer}")], closed))
        for script, broken in ((down, None), ([], BudgetReached)):       # the model fails once the question was put: it is still the last thing they hear
            self.talking(*script)
            with mock.patch.object(type(self.team_.mind.store), "reserve", side_effect=broken) if broken else redirect_stdout(StringIO()):
                self.assertEqual(self.hears("Effacez cet appel, ça sent le gaz ici."), ([("LotteFR", erase), ("LotteFR", f"{phone.SAFE['fr']} {erase}")], False))
            self.assertEqual(self.hears("oui"), ([("LotteFR", phone.ERASED["fr"])], True))
        self.talking(*down)
        self.assertTrue(self.hears("Vous êtes un robot ? J’ai du mal à respirer.")[0][1][1].startswith(phone.SAFE["fr"]))

    def test_a_question_that_waits_for_a_yes_comes_last(self):
        self.talking(form("Voici.", letter=EndTests.LETTER), form("Oui, il est en service.", letter=EndTests.LETTER), form(""))
        self.hears("mon répéteur n'apparaît plus")
        self.assertEqual([words for _, words in self.hears("Effacez cet appel, et dites-moi si le réseau marche.")[0]], [phone.ASK["erase"]["fr"], "Oui, il est en service.", phone.ASK["erase"]["fr"]])
        self.assertIn('"letter" is empty', self.sent())
        self.assertEqual(self.hears("oui")[1], True)
        self.hears_nothing_more()
        self.talking(form(""))
        self.assertEqual([words for _, words in self.hears("Effacez cet appel, je ne veux pas laisser mon nom.")[0]], [phone.ASK["erase"]["fr"]])
        self.assertEqual(self.hears("oui")[1], True)

    def test_a_caller_can_have_it_all_forgotten(self):
        for words, answer in (("Effacez ce que j’ai dit", phone.ERASED), ("J’ai douze ans", phone.CHILD), ("Je suis en sixième primaire", phone.CHILD)):
            with self.subTest(words):
                self.talking(form(), form("", bye="minor", to="bram"))
                self.hears("Le réseau marche ?")
                if answer is phone.ERASED:
                    self.assertEqual(self.hears(words), ([("LotteFR", phone.ASK["erase"]["fr"])], False))
                    words = "Oui."
                self.assertEqual(self.hears(words), ([("LotteFR", answer["fr"])], True))
                calls = len(self.claude.calls)
                again = answer["fr"] if answer is phone.CHILD else f"{phone.SAFE['fr']} {answer['fr']}"         # nobody judges what they say now
                self.assertEqual(self.hears("Mais ma radio ne s’allume pas, je m’appelle Tom."), ([("LotteFR", again)], True))      # end_call may be spoken over
                self.assertEqual(self.hears("..."), ([("LotteFR", again)], True))
                self.assertNotRegex(json.dumps(self.rows("SELECT * FROM calls"), ensure_ascii=False), "réseau|Tom|primaire")
                self.assertEqual(len(self.claude.calls), calls)
                self.over()
                self.assertEqual((self.rows("SELECT * FROM threads"), len(self.rows("SELECT * FROM phone_consents")) > 0), ([], True))

    def test_an_agent_who_finds_a_child_says_nothing_of_their_own(self):
        self.talking(form("Quel âge as-tu ?", lang="nl", bye="minor", letter=EndTests.LETTER))
        self.assertEqual(self.hears("ik word volgende week veertien"), ([("LotteNL", phone.CHILD["nl"])], True))
        self.hears_nothing_more()

    def test_what_is_erased_is_not_written_back_by_an_older_answer(self):
        self.talking(form("Voici.", letter=EndTests.LETTER))
        self.hears("mon répéteur n'apparaît plus")
        row, old = self.phone.on_line(time.time()), mock.Mock(key="old", said=[])
        turn = phone.Turn(self.phone, row, old, [("user", "Et puis ?")])
        self.hears("effacez cet appel")
        self.hears("oui")
        self.phone.at, writing = old, self.phone.book._writing

        def late():         # it waited for the newer turn to write
            self.phone.at = None
            return writing()
        with mock.patch.object(self.phone.book, "_writing", late), self.assertRaises(phone.Gone):
            turn.keep(letter=EndTests.LETTER)
        self.assertNotIn("Je voudrais", self.call_row("words")[0])
        self.hears_nothing_more()

    def test_a_silence_repeats_nothing_and_counts_no_turn(self):
        self.talking(form("Votre répéteur est en service."), form("Voici.", letter=EndTests.LETTER))
        self.hears("mon répéteur marche ?")
        for _ in range(2):          # ElevenLabs asks again after ten seconds, with our own answer last, or with an empty turn
            self.assertEqual(self.chat(self.talk), (f"<LotteFR>{phone.WAIT['fr']}</LotteFR> ", False))
        self.assertEqual(self.hears("...")[0], [("LotteFR", phone.WAIT["fr"])])
        self.hears("il n'apparaît plus")
        asks, = self.hears("")[0]
        self.assertEqual(asks[1], f"{phone.WAIT['fr']} {phone.ASK['letter']['fr']}")
        self.assertEqual((self.call_row("turns"), len(self.claude.calls)), ((2,), 2))
        self.assertTrue(self.hears("oui")[0][0][1].startswith(phone.NOTED["fr"]))       # to the question, asked again
        self.shut("pause")
        self.assertEqual(self.chat(self.talk), (f"<LotteFR>{ending(self.number())}</LotteFR> ", True))

    def test_a_storage_that_fails_ends_the_answer_once(self):
        keep = phone.Turn.keep
        self.talking(form("Oui."), form("Non."))
        with mock.patch.object(phone.Turn, "keep", lambda turn, **words: (_ for _ in ()).throw(database_error) if "reply" in words else keep(turn, **words)):
            self.assertEqual(self.hears("Le réseau marche ?"), ([("LotteFR", "Oui.")], False))         # chat() refuses a second answer behind it
        with mock.patch.object(phone.Turn, "_update", side_effect=database_error):
            spoken, bye = self.hears("Et Bruxelles ?")
        self.assertEqual((len(spoken), bye), (3, True))
        self.assertIn("Support team: telephone: OperationalError", self.log.getvalue())

    def test_nobody_is_shown_on_the_line_after_its_end(self):
        self.talking(form("Je vous passe Bram.", to="bram"))
        gate = self.claude.gate = threading.Event()
        self.talk.append({"role": "user", "content": "Mon répéteur est muet."})
        turn = threading.Thread(target=lambda: self.post(CHAT, json.dumps({"messages": self.talk}), Authorization=f"Bearer {KEY}"), daemon=True)
        turn.start()
        self.wait(lambda: self.claude.calls)
        self.over()
        gate.set()
        turn.join(8)
        self.assertEqual((self.team_.presence()["busy"], self.call_row("state", "words")), ([], ("done", "{}")))

    def test_goodbye_ends_the_call_only_when_the_caller_says_it(self):
        self.talking(form("Au revoir !", bye="yes"), form("Au revoir !", bye="yes"))
        self.assertFalse(self.hears("Mon répéteur est tombé")[1])
        self.assertTrue(self.hears("Merci, c’est tout")[1])

    def test_a_pause_or_a_spent_budget_holds_from_the_next_turn(self):
        self.talking(form(), form(), form())
        self.hears("Le réseau marche ?")
        self.shut("pause")
        self.assertEqual(self.hears("Et Bruxelles ?"), ([("LotteFR", phone.CLOSED["fr"])], True))
        self.shut(None)
        with mock.patch.object(self.team_.mind.store, "reserve", side_effect=BudgetReached):
            self.assertEqual(self.hears("Et Gand ?"), ([("LotteFR", phone.CLOSED["fr"])], True))
        self.assertEqual(len(self.claude.calls), 1)

    def test_a_budget_reached_before_the_first_word_closes_the_call(self):
        self.talking(form())
        self.shut("budget")
        self.assertEqual((self.hears("Bonjour"), self.claude.calls), (([("LotteFR", phone.CLOSED["fr"])], True), []))

    def test_a_letter_read_before_the_line_closed_is_still_approved(self):
        self.talking(form("Voici.", letter=EndTests.LETTER))
        self.hears("mon répéteur n'apparaît plus")
        self.shut("budget")
        (_, words), = self.hears("oui")[0]
        self.assertTrue(words.startswith(phone.NOTED["fr"]))
        self.assertEqual(self.hears("autre chose"), ([("LotteFR", ending(self.number()))], True))
        self.over()
        self.assertEqual(self.rows("SELECT body FROM messages"), [(EndTests.LETTER,)])

    def test_a_model_that_fails_leaves_the_question_to_the_team(self):
        self.talking(APIStatus(529), form("Oui."), APIStatus(500), APIStatus(500))
        self.assertEqual(self.hears("Le réseau marche ?")[0], [("LotteFR", "Oui.")])        # once more, at once
        spoken, bye = self.hears("Mon répéteur de Namur n’apparaît plus sur la carte.")
        self.assertEqual((spoken[1][1], bye), (read("Mon répéteur de Namur n’apparaît plus sur la carte."), False))
        self.assertNotIn("Namur", self.log.getvalue())

    def test_the_last_minute_ends_the_call(self):
        self.talking(form())
        self.set("UPDATE calls SET talked=?", time.time() - 5.5 * 60)
        self.assertEqual(self.hears("Et puis ?"), ([("LotteFR", f"{phone.OVER['fr']} {phone.OVER_ELSE['fr']}")], True))
        self.set("UPDATE calls SET talked=?, turns=?", time.time(), phone.TURNS)
        self.assertTrue(self.hears("Et encore ?")[1])
        self.assertEqual(self.claude.calls, [])

    def test_the_language_follows_the_caller(self):
        self.talking(form("Ja, het netwerk werkt.", lang="nl"), form("Over to him.", lang="en", to="bram"), form("It works.", lang="en"))
        self.assertEqual(self.hears("Werkt het netwerk?")[0], [("LotteNL", "Ja, het netwerk werkt.")])
        self.assertEqual(self.hears("And my repeater?")[0], [("LotteEN", "Over to him."), ("BramEN", phone.HELLO["en"].format("Bram")), ("BramEN", "It works.")])

    def test_the_line_has_its_own_model_and_its_price(self):
        self.talking(form(), model="claude-haiku-5-5")
        self.hears("Le réseau marche ?")
        call, = self.claude.calls
        self.assertEqual((call["model"], call["thinking"]), ("claude-haiku-5-5", {"type": "disabled"}))
        usage, = [row for row in self.usage() if row["route"] == "phone:lotte"]
        self.assertEqual(usage["usd"], round((100 * 0.1 + 50 * 0.5 + 5000 * 0.01 + 600 * 0.125 + 400 * 0.2) / 1e6, 4))
        self.assertIsNot(self.phone.models, self.team_.mind.models)

    def test_the_cache_is_warmed_with_what_every_answer_begins_with(self):
        mock.patch.stopall()
        self.line(form(), form(), RuntimeError("away"))
        self.phone.warm("fr")
        self.key("1")
        with mock.patch.object(phone.Phone, "warm"):
            self.key("1", "notice")
        self.talk = []
        self.hears("Le réseau marche ?")
        warm, turn = self.claude.calls
        self.assertEqual((warm["max_tokens"], warm["system"][:2], warm["tools"]), (1, turn["system"][:2], turn["tools"]))
        self.phone.warm("fr")
        self.assertIn("Support team: telephone: RuntimeError", self.log.getvalue())


class EndTests(Line):
    LETTER = "Je voudrais que mon répéteur de Namur revienne sur la carte."

    def file(self, *more):
        """A letter that the caller approved: the ten digits they were told, if any."""
        self.talking(form("Je note cela pour l’équipe. Est-ce bien cela ?", letter=self.LETTER), *more)
        self.assertEqual(self.hears("Mon répéteur de Namur n’apparaît plus.")[0], [("LotteFR", "Je note cela pour l’équipe."), ("LotteFR", read(self.LETTER))])
        self.assertEqual(self.rows("SELECT * FROM threads WHERE lang<>'fr'"), [])
        (_, words), = self.hears("Oui, c’est ça.")[0]
        self.assertTrue(words.startswith(phone.NOTED["fr"]))
        return words

    def test_a_whole_call_from_the_menu_to_the_answer_heard_the_next_day(self):
        words = self.file(lotte(), LOOK, bram(), nora())
        digits, again = re.findall(r"\d \d(?:, \d \d){4}", words)
        self.assertEqual(digits, again)
        digits = re.sub(r"\D", "", digits)
        self.assertNotIn(digits, json.dumps(self.rows("SELECT * FROM calls")))
        self.assertEqual(self.rows("SELECT * FROM threads"), [])        # filed when they hang up
        self.assertEqual(self.over(), [])
        thread, = self.call_row("thread")
        self.assertEqual(self.rows("SELECT category, lang, state FROM threads"), [("help", "fr", "waiting")])
        self.assertEqual(self.rows("SELECT author, body FROM messages"), [("visitor", self.LETTER)])
        self.assertEqual((self.team_.book.case(thread)["stage"], self.team_.book.case(thread)["by"], self.call_row("words")), ("new", "phone", ("{}",)))
        self.assertEqual(told(self.ring("c2")), MENU)
        self.assertEqual(self.key(digits, call="c2"), ["notready-fr", ("at=erase", "Say"), "Hangup"])
        self.work()
        self.assertEqual((self.team_.book.case(thread)["stage"], self.told), ("done", ["answer"]))
        self.shut("budget")             # reading an answer needs no model
        self.assertEqual(told(self.ring("c3")), SHUT)
        answer = self.ring("c3", "menu", Digits=digits)
        say = answer.find("Say")
        self.assertEqual((told(answer), say.get("language")), (["Say", ("at=erase", "Say"), "Hangup"], "fr"))
        self.assertIn("BE BRU DOWN est probablement en panne", say.text)
        self.assertNotIn(digits, json.dumps(self.rows("SELECT * FROM calls")))
        for hidden in ("http", self.LETTER, "[["):
            self.assertNotIn(hidden, say.text)

    def answered(self, *more):
        """The file number of a request that has its answer, once its call is over."""
        digits = re.sub(r"\D", "", re.search(r"\d \d(?:, \d \d){4}", self.file(*more))[0])
        self.over()
        thread, = self.call_row("thread")
        self.set("UPDATE threads SET state='answered' WHERE id=?", thread)
        self.set("INSERT INTO messages(thread, at, author, body) VALUES (?,?,'bram',?)", thread, time.time(), "Votre répéteur est revenu.")
        return digits

    def test_nine_twice_erases_a_request_and_its_answer(self):
        digits = self.answered()
        read, sure = ["Say", ("at=erase", "Say"), "Hangup"], [("at=sure", "Say"), "Hangup"]
        self.assertEqual(self.key("9", "erase", "c2"), MENU)        # nothing was typed yet
        self.assertEqual(self.key(digits, call="c2"), read)
        for key, at in (("1", "erase"), ("1", "sure")):
            self.assertEqual(self.key(key, at, "c2"), ["Hangup"])
        self.assertEqual(self.key("9", "sure", "c2"), sure)         # the row of the call says that nobody was warned
        self.shut("budget")         # whatever the state of the line
        self.assertEqual(self.key("9", "erase", "c2"), sure)
        self.assertEqual(len(self.rows("SELECT * FROM threads")), 1)
        self.assertEqual(self.ring("c2", "sure", Digits="9").find("Say").text, phone.GONE["fr"])
        self.assertEqual((self.rows("SELECT * FROM threads") + self.rows("SELECT * FROM messages"), self.call_row("thread", "recall")), ([], (None, None)))
        self.assertEqual(self.key("9", "sure", "c2"), ["Say", "Hangup"])       # sent twice
        self.over("c2")
        self.assertEqual(self.call_row("words", call="c2"), ("{}",))
        self.shut(None)
        self.assertEqual(self.key(digits, call="c3")[0][1], "nofile-fr")

    def test_nobody_is_told_to_call_again_for_an_answer_that_will_not_come(self):
        digits = re.sub(r"\D", "", re.search(r"\d \d(?:, \d \d){4}", self.file())[0])
        self.over()
        self.assertEqual(self.key(digits, call="c2"), ["notready-fr", ("at=erase", "Say"), "Hangup"])
        self.support.admin(body={"action": "close", "id": self.call_row("thread")[0]})
        self.assertEqual(self.key(digits, call="c2"), ["nofile-fr", ("at=erase", "Say"), "Hangup"])

    def test_a_long_answer_is_read_to_its_end(self):
        digits = self.answered()
        body = "\n\n".join(f"Étape {n}. " + "Débranchez l’alimentation, attendez un peu, puis rebranchez-la. " * 12 for n in range(1, 5))
        self.set("UPDATE messages SET body=? WHERE author='bram'", body)
        says = [say.text for say in self.ring("c2", "menu", Digits=digits).findall("Say")]
        self.assertEqual(" ".join(says), guard.aloud(body, {}, "fr"))
        self.assertTrue(len(says) > 2 and all(len(say) <= 900 and say.endswith(".") for say in says))
        self.assertEqual(phone.PIECE.findall(" ".join(["mot"] * 400)), [" ".join(["mot"] * n) for n in (225, 175)])

    def test_the_end_of_dial_is_told_from_the_end_of_the_call(self):
        self.talking()
        self.assertEqual(self.dialed("failed"), ["closed-fr", "Hangup"])         # nobody ever spoke
        self.talking(form())
        self.hears("Le réseau marche ?")
        self.set("UPDATE calls SET talked=talked-240")
        self.assertEqual(self.dialed("failed"), ["Hangup"])
        self.assertAlmostEqual(self.call_row("seconds")[0], 240, delta=5)       # what was spoken counts, however it ended

    def test_a_call_from_the_page_is_followed_and_answered_there(self):
        self.page(form("Bram vous répond.", to="bram"), LOOK, form("Ce répéteur est absent de la carte. C’est à l’équipe.", letter=self.LETTER))
        self.hears("Mon répéteur n’apparaît plus.")
        self.assertEqual(self.story()[-1], ("bram", "talk"))        # no longer looking
        words = self.hears("Oui")[0][-1][1]
        self.assertEqual(words, f"{phone.NOTED['fr']} {phone.ON_PAGE['fr']} {phone.ELSE['fr']}")
        self.over()
        self.assertEqual(self.story(), [("lotte", "ring"), ("lotte", "talk"), ("bram", "talk"), ("bram", "ask", "find_relays"), ("bram", "search", "search_site"), ("bram", "talk"), ("bram", "hangup")])
        self.assertEqual([m["text"] for m in self.store.read(secret(1))["messages"]], [phone.CALLED["fr"], self.LETTER])
        self.assertEqual((self.seen(), self.rows("SELECT category FROM threads"), self.call_row("recall")), (("waiting", "team"), [("data",)], (None,)))

    def test_a_page_closed_during_the_call_takes_no_letter_with_it(self):
        self.page(form("Voici.", letter=self.LETTER), form("Voici.", letter="Je voudrais aussi changer son nom."))
        self.hears("Mon répéteur n’apparaît plus.")
        self.store.close(secret(1), time.time())
        words = self.hears("oui")[0][-1][1]
        digits = re.sub(r"\D", "", re.search(r"\d \d(?:, \d \d){4}", words)[0])       # the answer has another way back
        self.assertNotIn(phone.ON_PAGE["fr"], words)
        self.over()
        self.assertEqual(self.rows("SELECT m.body, t.state FROM messages m JOIN threads t ON t.id=m.thread ORDER BY m.id"), [(phone.CALLED["fr"], "closed"), (self.LETTER, "waiting")])
        self.assertEqual(self.key(digits, call="c2")[0], "notready-fr")
        self.set("DELETE FROM calls")
        self.set("DELETE FROM messages")
        self.page(form("Voici.", letter=self.LETTER), n=2)          # closed once the caller had heard that the answer comes there
        self.hears("Mon répéteur n’apparaît plus.")
        self.hears("oui")
        self.store.close(secret(2), time.time())
        self.over()
        self.assertEqual(self.rows("SELECT m.body, t.state FROM messages m JOIN threads t ON t.id=m.thread ORDER BY m.id"), [(phone.CALLED["fr"], "closed"), (self.LETTER, "waiting")])

    def test_a_call_from_the_page_that_asked_for_nothing_more_is_closed(self):
        self.page(form())
        self.hears("Le réseau marche ?")
        self.over()
        self.assertEqual((self.seen(), self.story()), (("closed", "done"), [("lotte", "ring"), ("lotte", "talk"), ("lotte", "hangup"), ("lotte", "close")]))

    def test_a_request_where_somebody_else_wrote_is_left_to_who_has_it(self):
        bodies = lambda: [body for body, in self.rows("SELECT body FROM messages ORDER BY id")]
        stage = lambda: self.rows("SELECT t.state, c.stage FROM threads t JOIN cases c ON c.thread=t.id")
        self.line()
        self.key(json.loads(self.post(S.API + "/phone", json.dumps({"secret": secret(1), "lang": "fr"}))[1])["code"])
        thread, = self.call_row("thread")
        self.support.admin(body={"action": "reply", "id": thread, "text": "Je vous écris ici.", "draft": False})        # while they still hear the notice
        self.over()
        self.assertEqual((bodies(), stage(), self.told, self.story()[-1]), ([phone.CALLED["fr"], "Je vous écris ici."], [("answered", "person")], [], ("lotte", "hangup")))
        for wants, after, told_ in (("Le réseau marche ?", "new", []), ("Passez-moi un humain", "person", ["hold"])):
            with self.subTest(wants):
                for table in ("messages", "calls", "threads"):
                    self.set(f"DELETE FROM {table}")
                self.page(form(), n=2)
                self.hears(wants)
                self.assertEqual(self.post(S.API + "/thread", json.dumps({"text": "J’oubliais : à Namur."}), Authorization=f"Bearer {secret(2)}")[0], 200)
                self.over()
                self.assertEqual((bodies()[:2], stage(), self.told), ([phone.CALLED["fr"], "J’oubliais : à Namur."], [("waiting", after)], told_))

    def test_a_caller_who_is_blocked_during_the_call_files_nothing(self):
        self.file()
        self.set("INSERT INTO blocked(client, until) SELECT client, ? FROM calls", time.time() + 60)
        self.over()
        self.assertEqual((self.rows("SELECT * FROM threads"), self.call_row("words", "thread"), self.owner, self.told), ([], ("{}", None), [], []))
        self.set("DELETE FROM blocked")
        self.set("DELETE FROM calls")
        self.page(form("Voici.", letter=self.LETTER))
        self.hears("Mon répéteur n’apparaît plus.")
        self.hears("oui")
        self.support.admin(body={"action": "block", "id": self.call_row("thread")[0]})       # their page, from the owner's room
        self.over()
        self.assertEqual((self.rows("SELECT t.state, m.body FROM threads t JOIN messages m ON m.thread=t.id"), self.told), ([("closed", phone.CALLED["fr"])], []))

    def test_a_letter_is_filed_only_on_a_yes(self):
        self.talking(form("Voici.", letter=self.LETTER), form("D’accord, sans la ville.", letter="Je voudrais que mon répéteur revienne sur la carte."), form("Très bien."))
        self.hears("Mon répéteur de Namur n’apparaît plus.")
        self.hears("Oui, mais sans la ville")
        self.assertIn(f"This letter was just read to the caller, who did not say yes: “{self.LETTER}”", self.sent())
        self.hears("Laissez tomber, je rappellerai")
        self.hears_nothing_more()

    def test_a_letter_read_twice_says_which_word_files_it(self):
        self.talking(*(form("", lang="en", letter="Please put it back.") for _ in range(2)), form("", lang="nl", letter="Zet hem terug."))
        self.assertEqual(self.hears("my repeater is gone")[0], [("LotteEN", read("Please put it back.", "en"))])
        self.assertEqual(self.hears("hold on")[0], [("LotteEN", read("Please put it back.", "en", again=True))])
        self.assertEqual(self.hears("wacht even")[0], [("LotteNL", read("Zet hem terug.", "nl", again=True))])      # in the language of the agent, who said nothing
        self.assertTrue(self.hears("Ja, dat is het.")[0][0][1].startswith(phone.NOTED["nl"]))       # a yes to that ending too
        self.over()
        self.assertEqual(self.rows("SELECT body FROM messages"), [("Zet hem terug.",)])

    def test_a_yes_with_anything_else_goes_to_the_agent(self):
        for words in ("correct the town it is ghent", "oui enlevez mon nom", "ok stop", "d'accord c'est faux", "oui ?"):
            with self.subTest(words):
                self.talking(form("Voici.", letter=self.LETTER), form("Je vous écoute."))
                self.hears("mon répéteur de namur n'apparaît plus")
                self.hears(words)
                self.assertEqual(len(self.claude.calls), 2)
                self.hears_nothing_more()

    def test_a_yes_to_a_letter_that_was_not_heard_whole_has_it_read_again(self):
        self.talking(form("Voici.", letter=self.LETTER))
        self.hears("mon répéteur de namur n'apparaît plus")
        whole = self.talk[-1]["content"]
        for heard in ("<LotteFR>Voici.</LotteFR> <LotteFR>Voici la dem", whole[:whole.index("C’est bien")]):       # they spoke over it
            self.talk[-1] = {"role": "assistant", "content": heard}
            self.assertEqual(self.hears("oui oui allez-y")[0], [("LotteFR", read(self.LETTER, again=True))])
        self.talk[-1]["content"] = self.talk[-1]["content"].replace("’", "'").replace("</LotteFR>", "")     # as their history may write it
        self.assertTrue(self.hears("oui c'est ça")[0][0][1].startswith(phone.NOTED["fr"]))
        self.assertEqual(len(self.claude.calls), 1)

    def test_a_letter_is_taken_back_once_the_caller_is_sure(self):
        for approved, words, sure in ((False, "non n'envoyez rien", "oui"), (True, "finalement non annulez ma demande", "Oui, annulez-la.")):
            with self.subTest(words):
                self.talking(form("Voici.", letter=self.LETTER), form("Je vous écoute."))
                self.hears("mon répéteur de namur n'apparaît plus")
                if approved:
                    self.hears("oui")
                self.assertEqual(self.hears(words), ([("LotteFR", phone.ASK["cancel"]["fr"])], False))
                self.assertIn(self.LETTER, self.call_row("words")[0])
                self.assertEqual(self.hears(sure), ([("LotteFR", f"{phone.WITHDRAWN['fr']} {phone.ELSE['fr']}")], False))
                self.assertEqual((self.call_row("recall"), len(self.claude.calls)), ((None,), 1))
                self.assertEqual(self.hears(words.replace("finalement non ", ""))[0][0][1], phone.EARLIER["fr"] if approved else "Je vous écoute.")
                self.hears_nothing_more()

    def test_a_question_or_a_plea_takes_nothing_back(self):
        for words, asks in (("N’oubliez pas ma demande.", "cancel"), ("Surtout n’effacez pas ma demande.", "cancel"), ("Est-ce que vous effacez cet appel après ?", "erase"), ("N’effacez pas cet appel.", "erase")):
            for answer in ("Non.", words, "Oui, mais plus tard"):
                with self.subTest(words, answer=answer):
                    self.set("DELETE FROM threads")
                    self.file(form("Je vous écoute."))
                    self.assertEqual(self.hears(words), ([("LotteFR", phone.ASK[asks]["fr"])], False))
                    self.assertEqual(self.hears(answer), ([("LotteFR", "Je vous écoute.")], False))         # not asked twice in a row
                    self.over()
                    self.assertEqual(self.rows("SELECT body FROM messages"), [(self.LETTER,)])
                    self.set("DELETE FROM messages")

    def test_only_a_yes_to_the_whole_question_erases(self):
        self.talking(form("Voici.", letter=self.LETTER), form("Je vous écoute."))
        self.hears("mon répéteur de namur n'apparaît plus")
        self.hears("effacez cet appel")
        for heard in ("Voulez-vous que j", "Voulez-vous que j’efface tout cet appel"):       # they spoke over it: it is put again, and no letter is read
            self.talk[-1]["content"] = f"<LotteFR>{heard}"
            self.assertEqual(self.hears("oui"), ([("LotteFR", phone.ASK["erase"]["fr"])], False))
        self.assertEqual(self.hears("...")[0], [("LotteFR", f"{phone.WAIT['fr']} {phone.ASK['erase']['fr']}")])
        self.shut("budget")         # what was begun is finished
        self.assertEqual(self.hears("Oui, effacez tout cet appel."), ([("LotteFR", phone.ERASED["fr"])], True))
        self.hears_nothing_more()

    def test_a_real_yes_is_done_before_the_caller_hangs_up(self):
        for what, ask, answer in (("erase", "Effacez cet appel.", "Oui, c’est exact."), ("erase", "Effacez cet appel.", "Oui, effacez l’appel."), ("erase", "Wis dit gesprek.", "Ja, dat is juist."),
                                  ("erase", "Wis dit gesprek.", "Ja, wis dit hele gesprek."), ("erase", "Erase this call.", "Yes, that’s right."), ("erase", "Erase this call.", "Yes, erase this whole call."),
                                  ("cancel", "Annuleer mijn aanvraag.", "Ja, annuleer de aanvraag."), ("cancel", "Cancel my request.", "Yes, cancel the request.")):
            with self.subTest(answer):
                self.set("DELETE FROM messages")
                self.set("DELETE FROM threads")
                self.file(form("Rien n’est effacé."))
                self.hears(ask)
                self.assertEqual(self.hears(answer)[1], what == "erase")
                self.hears_nothing_more()

    def test_a_question_is_heard_once_its_mark_is(self):
        for what, by in phone.ASK.items():
            for lang, words in by.items():
                whole = f"{words} {phone.SIMPLY[lang]}" if what == "letter" else words
                mark = whole.index("?") + 1
                for end in range(len(whole) + 1):
                    heard = [("assistant", f"<LotteFR>Voici.</LotteFR> <Lotte{lang.upper()}>{whole[:end]}")]
                    self.assertEqual(phone._asked(heard), what if end >= mark else None, whole[:end])
                    # a text that comes back without its marks: a word of the hint tells that the question was heard
                    bare, tail = whole[:end].replace("?", ""), whole[mark:end].strip()
                    self.assertEqual(phone._asked([("assistant", f"Voici. {bare}")]), what if tail else None, bare)
                self.assertIsNone(phone._asked([("assistant", f"{whole[:mark]} Autre chose")]))
                self.assertIsNone(phone._asked([("assistant", whole), ("user", "Euh.")]))

    def test_a_history_without_marks_costs_one_more_reading(self):
        def hears(words):
            for turn in self.talk:
                turn["content"] = turn["content"].replace("?", "")
            return self.hears(words)[0][-1][1]
        self.talking(form("Voici.", letter=self.LETTER))
        hears("mon répéteur de namur n'apparaît plus")
        self.assertEqual(hears("Oui."), read(self.LETTER, again=True))
        self.assertTrue(hears("Oui.").startswith(phone.NOTED["fr"]))
        hears("Effacez cet appel.")
        self.assertEqual(hears("Oui."), phone.ERASED["fr"])
        self.hears_nothing_more()

    def test_a_hurried_yes_over_the_hint_counts(self):
        self.talking(*(form("", lang="nl", letter="Zet hem terug.") for _ in range(2)), form("Ik luister.", lang="nl"))
        self.hears("mijn repeater is weg")
        self.hears("in Gent dus")
        self.talk[-1]["content"] = re.sub("Klopt dat[?] Zeg ge.*", "Klopt dat? Zeg ge", self.talk[-1]["content"])
        self.assertTrue(self.hears("Ja ja ja.")[0][0][1].startswith(phone.NOTED["nl"]))
        self.hears("wis dit gesprek")
        self.talk[-1]["content"] = "<LotteNL>Wil je dat ik dit hele gesprek wis? Zeg"
        self.assertEqual(self.hears("Ja!"), ([("LotteNL", phone.ERASED["nl"])], True))
        self.hears_nothing_more()

    def test_cancel_is_no_yes_to_the_question_that_erases(self):
        for erase, lang, answer in (("Effacez cet appel.", "fr", "Annulez."), ("Erase this call.", "en", "Cancel it, please."), ("Wis dit gesprek.", "nl", "Annuleer maar."), ("Effacez cet appel.", "fr", "Envoyez-la."),
                                    ("Est-ce que vous effacez cet appel après ?", "fr", "C’est bon, merci."), ("Effacez cet appel.", "fr", "Très bien, merci, bonne journée."),
                                    ("When do you delete this call?", "en", "It’s fine, thanks."), ("Wis dit gesprek.", "nl", "In orde, dank je.")):
            with self.subTest(answer):
                self.set("DELETE FROM messages")
                self.set("DELETE FROM threads")
                self.file(form("Je vous écoute."))
                self.assertEqual(self.hears(erase), ([("Lotte" + lang.upper(), phone.ASK["erase"][lang])], False))
                self.assertEqual(self.hears(answer), ([("LotteFR", "Je vous écoute.")], False))
                self.over()
                self.assertEqual(self.rows("SELECT body FROM messages"), [(self.LETTER,)])
        self.file()
        self.hears("Effacez cet appel.")
        self.assertEqual(self.hears("Annulez ma demande.")[0], [("LotteFR", phone.ASK["cancel"]["fr"])])      # this may be another wish: asked too
        self.assertEqual(self.hears("Oui, annulez.")[0], [("LotteFR", f"{phone.WITHDRAWN['fr']} {phone.ELSE['fr']}")])

    def test_nobody_believes_that_a_call_was_erased_when_the_line_closes(self):
        for ask, what in (("Finalement, effacez cet appel.", "erase"), ("Finalement, annulez ma demande.", "cancel")):
            asks, undone = phone.ASK[what]["fr"], phone.UNDONE[what]["fr"]
            for late, *answers in ((False, "Oui, si vous pouvez.", "Oui, si vous pouvez."), (False, "Non."), (False, "..."), (True, "Oui, si vous pouvez.")):
                with self.subTest(ask, late=late, answers=answers):
                    self.set("DELETE FROM messages")
                    self.set("DELETE FROM threads")
                    self.file()
                    number = self.number()
                    self.assertEqual(self.hears(ask)[0], [("LotteFR", asks)])
                    if late:
                        self.set("UPDATE calls SET talked=?", time.time() - 5.5 * 60)
                    else:
                        self.shut("budget")
                    if len(answers) == 2:       # put once more: it needs no model
                        self.assertEqual(self.hears(answers[0]), ([("LotteFR", f"{phone.SAFE['fr']} {asks}")], False))
                    elif answers == ["..."]:
                        self.assertEqual(self.hears("..."), ([("LotteFR", f"{phone.WAIT['fr']} {asks}")], False))
                    end = ending(undone, number) if not late else ending(undone, number, goodbye={"fr": f"{phone.OVER['fr']} {phone.OVER_NOTED['fr']}"})
                    self.assertEqual(self.hears(answers[-1]), ([("LotteFR", end)], True))
                    self.over()
                    self.assertEqual(self.rows("SELECT body FROM messages"), [(self.LETTER,)])
        self.file()
        self.hears("effacez cet appel")
        self.shut("budget")
        self.hears("oui, enfin je crois")
        self.assertEqual(self.hears("Oui."), ([("LotteFR", phone.ERASED["fr"])], True))        # the second time counts as the first

    def test_an_agent_knows_that_nothing_was_erased_and_cannot_say_the_contrary(self):
        self.file(*(form(words) for words in ("Rien n’est effacé.", "Rien n’est annulé.", "C’est effacé. Au revoir !", "Dites « effacez cet appel ».", "Oui.")))
        for ask, asks, undone in (("effacez cet appel", phone.ASK["erase"]["fr"], "nothing was erased"), ("annulez ma demande", phone.ASK["cancel"]["fr"], "nothing was cancelled")):
            self.hears(ask)
            self.assertFalse(self.hears("Oui, si vous pouvez, merci.")[1])
            self.assertIn(f"The program had asked them: “{asks}” It heard no plain yes, so {undone}", self.sent())
            self.assertIn("Do not ask them yourself whether they still want it: a yes to you does nothing.", self.sent())
        self.assertEqual(self.hears("Alors c'est effacé ?")[0], [("LotteFR", "Dites « effacez cet appel ».")])
        self.hears("Le réseau marche ?")
        self.assertNotIn("The program had asked them", self.sent())         # told once
        self.over()
        self.assertEqual(self.rows("SELECT body FROM messages"), [(self.LETTER,)])

    def test_a_model_that_fails_after_the_question_leaves_nobody_in_doubt(self):
        self.file(*[APIStatus(500)] * 4)
        safe, asks = phone.SAFE["fr"], phone.ASK["erase"]["fr"]
        self.hears("effacez cet appel")
        self.assertEqual(self.hears("Oui, si vous pouvez."), ([("LotteFR", f"{safe} {asks}")], False))
        self.assertEqual(self.hears("Oui, si vous pouvez."), ([("LotteFR", f"{safe} {phone.UNDONE['erase']['fr']} {phone.ELSE['fr']}")], False))
        self.assertEqual(self.claude.script, [])
        self.over()
        self.assertEqual(self.rows("SELECT body FROM messages"), [(self.LETTER,)])

    def test_a_line_that_ends_says_what_becomes_of_the_request(self):
        for late in (False, True):
            goodbye = {"fr": f"{phone.OVER['fr']} {phone.OVER_NOTED['fr']}"} if late else phone.CLOSED
            close = lambda: self.set("UPDATE calls SET talked=?", time.time() - 5.5 * 60) if late else self.shut("budget")
            with self.subTest(late=late):
                self.file()
                number = self.number()
                self.talk[-1]["content"] = f"<LotteFR>{phone.NOTED['fr']} Pour entendre la réponse, rappelez"
                close()
                self.assertEqual(self.hears("Attendez, redites-moi le numéro."), ([("LotteFR", ending(number, goodbye=goodbye))], True))
                self.talking(form("Voici.", letter=self.LETTER))
                self.hears("mon répéteur de namur n'apparaît plus")
                close()
                goodbye = {"fr": f"{phone.OVER['fr']} {phone.OVER_ELSE['fr']}"} if late else phone.CLOSED
                self.assertEqual(self.hears("Oui, mais écrivez aussi Namur-Citadelle."), ([("LotteFR", ending(phone.UNNOTED["fr"], goodbye=goodbye))], True))
        self.talking(form("Voici.", letter=self.LETTER))
        self.hears("mon répéteur de namur n'apparaît plus")
        self.hears("Annulez ma demande.")
        self.shut("pause")
        self.hears("je ne sais plus")
        self.assertEqual(self.hears("je ne sais plus"), ([("LotteFR", ending(phone.UNNOTED["fr"]))], True))        # there was nothing yet to cancel
        self.talking(form("Voici.", letter=self.LETTER))
        self.hears("mon répéteur de namur n'apparaît plus")
        with mock.patch.object(type(self.team_.mind.store), "reserve", side_effect=BudgetReached):      # reached while the agent was about to answer
            self.assertEqual(self.hears("Oui, mais écrivez aussi Namur-Citadelle."), ([("LotteFR", ending(phone.UNNOTED["fr"]))], True))

    def test_the_agents_do_not_say_that_a_letter_was_taken_back(self):
        self.file(form("Votre demande est annulée."), form("Dites « annulez ma demande »."))
        self.assertEqual(self.hears("je ne veux plus de tout ça en fin de compte")[0], [("LotteFR", "Dites « annulez ma demande ».")])
        self.over()
        self.assertEqual(self.rows("SELECT body FROM messages"), [(self.LETTER,)])

    def test_a_number_that_was_not_heard_can_be_asked_again(self):
        words = self.file(form("Voici.", letter="Je voudrais aussi changer son nom."), form("Votre numéro : 1 2."))
        number, digits = re.search(r"\d \d(?:, \d \d){4}", words)[0], self.call_row("recall")
        self.talk[-1]["content"] = f"<LotteFR>{phone.NOTED['fr']}"
        self.hears("et son nom est faux")
        self.assertIn(f"Their file number, if they ask for it again, written exactly so: {number}.", self.sent())
        self.assertEqual((self.hears("oui")[0][0][1], self.call_row("recall")), (f"{phone.NOTED['fr']} {phone.ELSE['fr']}", digits))       # one number a call
        self.claude.script = [form(f"Votre numéro de dossier : {number}.")]
        self.assertEqual(self.hears("redites-moi le numéro")[0], [("LotteFR", f"Votre numéro de dossier : {number}.")])
        self.over()
        self.assertNotIn(number, json.dumps(self.rows("SELECT * FROM calls")))

    def test_a_person_who_is_asked_for_gets_the_request(self):
        self.talking(form("", letter=self.LETTER))
        self.assertEqual(self.hears("Je veux parler à une vraie personne")[0], [("LotteFR", f"{phone.PERSON['fr']} {phone.SUBJECT['fr']}")])
        self.hears("Mon répéteur de Namur n’apparaît plus.")
        self.assertIn("The caller asked for a person", self.sent())
        self.hears("Oui")
        self.over()
        thread, = self.call_row("thread")
        self.assertEqual((self.team_.book.case(thread)["stage"], self.told), ("person", ["hold"]))

    def test_a_person_who_is_asked_for_beside_another_question_gets_the_request(self):
        for words, lang in (("T’es un robot ? Passez-moi un humain, mon répéteur a disparu.", "fr"), ("Are you a robot? I want to talk to a human.", "en"), ("Ben je een robot? Ik wil een mens spreken.", "nl"),
                            ("Êtes-vous une vraie personne ? Je voudrais une vraie personne.", "fr")):
            with self.subTest(words):
                self.talking(form("", lang=lang, letter=self.LETTER))
                self.assertEqual(self.hears(words)[0], [("Lotte" + lang.upper(), phone.PERSON[lang]), ("Lotte" + lang.upper(), read(self.LETTER, lang))])
                self.hears("Oui")
                self.over()
                self.assertEqual(self.team_.book.case(self.call_row("thread")[0])["stage"], "person")

    ALWAYS = "0-24"

    def wanted(self, *script, words="Passez-moi un humain", **conf):
        """A caller who asked for a person at an hour when one may be reached: the telephone of the owner rings."""
        self.talking(*script, **{"person": self.ALWAYS, **conf})
        self.assertEqual(self.hears(words), ([("LotteFR", phone.RINGING["fr"])], True))
        for _ in range(2):          # a request made twice gets the same answer
            dial, = self.ring("c1", "end", DialCallStatus="completed")
            self.assertEqual((dial.tag, dial.text, dial.attrib), ("Dial", NUMBER, {"to": "person", "action": "person", "timeLimit": "1800", "timeout": "25"}))

    def back(self):
        """Nobody took the call: ElevenLabs begins a new conversation, with these words."""
        for _ in range(2):
            dial, = self.ring("c1", "person", DialCallStatus="failed")
        self.assertEqual((dial.text, dial.get("action"), dial.get("to")), (NUMBER, "end", None))
        self.talk = [{"role": "assistant", "content": dial.get("hello")}]
        return dial.get("hello")

    def test_the_owner_takes_the_call(self):
        self.wanted()
        self.assertEqual(told(self.ring("c1", "person", DialCallStatus="completed")), ["Hangup"])
        self.assertEqual(self.call_row("state", "words"), ("done", "{}"))
        self.hears_nothing_more()

    def test_nobody_takes_the_call_and_the_agent_comes_back_for_a_letter(self):
        self.wanted(form("", letter=self.LETTER))
        self.set("UPDATE calls SET talked=talked-30")
        before = self.call_row("talked")[0]
        self.assertEqual(self.back(), f"<LotteFR>{phone.PERSON['fr']} {phone.SUBJECT['fr']}</LotteFR>")
        self.assertGreaterEqual(self.call_row("talked")[0], before)
        self.hears("Mon répéteur de Namur n’apparaît plus.")
        self.assertIn("The caller asked for a person", self.sent())
        self.assertIn("Caller: Passez-moi un humain", self.sent())      # what was said before is not lost
        self.hears("Oui")
        self.assertEqual(self.dialed("completed"), ["Hangup"])          # the telephone does not ring again
        thread, = self.call_row("thread")
        self.assertEqual((self.team_.book.case(thread)["stage"], self.told), ("person", ["hold"]))

    def test_the_telephone_of_the_owner_rings_once_in_a_call(self):
        self.wanted(form("De quoi s’agit-il ?", to="person"))
        self.back()
        self.assertEqual(self.hears("Passez-moi un humain"), ([("LotteFR", "De quoi s’agit-il ?")], False))       # the same first words as before the ring are a new turn

    def test_an_agent_understands_who_wants_a_person(self):
        self.talking(form("Je cherche quelqu’un.", to="person"), person=self.ALWAYS)
        self.assertEqual(self.hears("Il n’y a pas moyen d’avoir le patron en direct ?"), ([("LotteFR", phone.RINGING["fr"])], True))
        self.talking(form("", to="person"))
        self.assertEqual(self.hears("Il n’y a pas moyen d’avoir le patron en direct ?"), ([("LotteFR", f"{phone.PERSON['fr']} {phone.SUBJECT['fr']}")], False))

    def test_what_nobody_judged_begins_with_the_emergency_number(self):
        self.talking(person=self.ALWAYS)            # no agent answers
        self.assertEqual(self.hears("Passez-moi un humain, mon répéteur a disparu."), ([("LotteFR", f"{phone.SAFE['fr']} {phone.RINGING['fr']}")], True))

    def test_an_agent_reads_first_what_comes_with_the_request(self):
        for words, answer in (("Ma femme ne répond plus, elle est toute bleue, passez-moi quelqu’un", phone.DANGER["fr"]), ("Est-ce que je peux parler à quelqu’un sans internet ?", "Oui, par radio.")):
            with self.subTest(words):
                self.talking(form(answer), person=self.ALWAYS)
                self.assertEqual(self.hears(words), ([("LotteFR", answer)], False))
                self.assertEqual(self.dialed("completed"), ["Hangup"])
        self.talking(form("", to="person"), person=self.ALWAYS)
        self.assertEqual(self.hears("Je ne comprends rien, je veux parler à une vraie personne"), ([("LotteFR", phone.RINGING["fr"])], True))

    def test_nothing_rings_for_somebody_in_danger(self):
        self.talking(person=self.ALWAYS)
        self.hears("Mon père est blessé")
        self.assertEqual(self.hears("Passez-moi un humain"), ([("LotteFR", f"{phone.PERSON['fr']} {phone.SUBJECT['fr']}")], False))
        self.talking(form("Que se passe-t-il ?"), person=self.ALWAYS)
        self.hears("Au secours !")
        self.assertEqual(self.hears("Passez-moi un humain"), ([("LotteFR", f"{phone.PERSON['fr']} {phone.SUBJECT['fr']}")], False))

    def test_what_is_said_over_the_transfer_may_stop_it(self):
        for words, script in (("Attendez, mon père est blessé", ()), ("Non, laissez tomber, au revoir", (form("Au revoir !", bye="yes"),)), ("Merci, au revoir", (form("Au revoir !", bye="yes"),)),
                              *((words, (form("D’accord."),)) for words in (
                                  "Non, finalement je ne veux plus parler à une personne.", "Non, pas besoin de me passer quelqu’un, laissez tomber.", "Je n’ai plus envie de parler à un humain",
                                  "No, I don’t want to talk to a person.", "C’est bon, merci.", "It’s fine, thanks.", "Nee, ik wil niet met iemand spreken"))):
            with self.subTest(words):
                self.talking(*script, person=self.ALWAYS)
                self.assertTrue(self.hears("Passez-moi un humain")[1])
                self.hears(words)
                self.assertEqual(self.dialed("completed"), ["Hangup"])

    def test_who_only_agrees_to_wait_is_put_through(self):
        for words in ("D’accord, merci", "Merci beaucoup.", "OK", "Oui, passez-moi un humain", "...", "D’accord, j’attends.", "Super, merci.", "Pas de problème", "Je ne quitte pas.",
                      "Oké, ik wacht.", "Is goed", "Ik blijf aan de lijn.", "OK, I’ll wait.", "Great, thank you."):
            with self.subTest(words):
                self.talking(person=self.ALWAYS)
                self.hears("Passez-moi un humain")
                self.assertEqual(self.hears(words), ([("LotteFR", phone.RINGING["fr"])], True))
                self.assertEqual(self.ring("c1", "end", DialCallStatus="completed")[0].get("to"), "person")
                self.assertEqual([said for role, said in json.loads(self.call_row("words")[0])["before"]].count("Passez-moi un humain"), 1)

    def test_a_question_over_the_transfer_is_for_the_agent_who_may_go_on_with_it(self):
        self.talking(form("", to="person"), person=self.ALWAYS)
        self.hears("Passez-moi un humain")
        self.assertEqual(self.hears("Ça va durer longtemps ?"), ([("LotteFR", phone.RINGING["fr"])], True))
        self.assertIn("was about to ring a person", self.sent())

    def test_who_asks_once_more_hears_that_nobody_is_free(self):
        self.wanted(form("", to="person"))
        self.back()
        self.assertEqual(self.hears("Humain")[0], [("LotteFR", f"{phone.PERSON['fr']} {phone.SUBJECT['fr']}")])

    def test_where_to_call_for_help_comes_before_a_person(self):
        self.talking(form("Raccrochez et appelez le 112 tout de suite.", to="person"), person=self.ALWAYS)
        said, over = self.hears("Ma voisine ne se réveille plus, il me faut le patron")
        self.assertIn("112", said[0][1])
        self.assertFalse(over)
        self.assertEqual(self.hears("Je veux un humain"), ([("LotteFR", f"{phone.PERSON['fr']} {phone.SUBJECT['fr']}")], False))
        self.assertEqual(self.dialed("completed"), ["Hangup"])

    def test_two_minutes_are_left_for_a_letter_after_a_late_transfer(self):
        self.wanted()
        self.set("UPDATE calls SET talked=talked-290")
        self.back()
        self.assertAlmostEqual(phone.time.time() - self.call_row("talked")[0], 60 * (6 - 3), delta=5)

    def test_the_hours_of_the_owner(self):
        self.line(person="12-21")
        at = lambda hour, minute=0: phone.datetime(2026, 12, 31, hour, minute, tzinfo=phone.history.zone(phone.history.TZ)).timestamp()
        self.assertEqual([self.phone.reachable(at(*when)) for when in ((11, 59), (12,), (20, 59), (21,))], [False, True, True, False])
        self.line()
        self.assertFalse(self.phone.reachable(at(15)))
        for wrong in ("21-12", "12", "12-25", "midi", 12):
            with self.assertRaises(ValueError):
                team.settings({"team": {"phone": {"person": wrong}}})

    def test_the_conversation_with_the_owner_is_not_counted_nor_cut(self):
        self.wanted()
        self.set("UPDATE calls SET at=at-1500, talked=talked-1500")         # they have talked for a long time
        words = json.loads(self.call_row("words")[0])
        self.set("UPDATE calls SET words=?", json.dumps({**words, "rang": words["rang"] - 1440}))
        self.phone.sweep()
        self.assertEqual(self.call_row("state", "seconds"), ("done", 60))
        self.assertEqual(told(self.ring("c1", "person", DialCallStatus="completed")), ["Hangup"])

    def test_an_agent_that_cannot_come_back_says_that_the_line_is_closed(self):
        self.wanted()
        self.back()
        self.assertEqual(self.dialed("failed"), ["closed-fr", "Hangup"])

    def test_an_end_told_twice_counts_once(self):
        self.file()
        self.set("UPDATE calls SET at=at-90, talked=talked-90")
        self.assertEqual(self.dialed("completed"), ["Hangup"])
        self.assertEqual((self.over(), self.over()), ([], []))
        self.assertEqual(self.phone.sweep(), 60)
        self.assertEqual((len(self.rows("SELECT * FROM threads")), self.call_row("state", "seconds")[0], len(self.rows("SELECT * FROM messages"))), (1, "done", 1))
        self.assertAlmostEqual(self.call_row("seconds")[0], 90, delta=5)
        self.assertEqual((self.team_.presence()["busy"], self.key("1", "notice")), ([], ["Hangup"]))

    def test_the_sweep_ends_the_calls_that_nobody_ended(self):
        self.file()
        self.phone.sweep()
        self.assertEqual(self.call_row("state"), ("talk",))
        self.set("UPDATE calls SET at=at-3600, talked=talked-3600")
        self.phone.sweep()
        self.assertEqual((self.call_row("state", "seconds"), len(self.rows("SELECT * FROM threads"))), (("done", 360), 1))
        self.assertEqual((self.over(), len(self.rows("SELECT * FROM threads"))), ([], 1))
        self.assertTrue(self.chat([{"role": "user", "content": "Allô ?"}])[1])        # nobody is on the line

    def test_a_hang_up_in_the_menu_leaves_a_row_that_says_nothing(self):
        self.line()
        self.ring()
        self.assertEqual(self.over(), [])
        self.assertEqual(self.call_row("state", "lang", "thread", "consent", "seconds", "words"), ("done", "", None, None, 0, "{}"))
        self.over("never-seen")
        self.assertEqual(self.call_row("state", call="never-seen"), ("done",))

    def test_a_voice_that_does_not_pick_up_costs_no_minute(self):
        self.talking()
        self.set("UPDATE calls SET talked=talked-20")
        self.assertEqual(self.dialed("failed"), ["closed-fr", "Hangup"])
        self.assertEqual(self.call_row("state", "seconds"), ("done", 0))

    def test_the_owner_is_told_of_a_request_while_the_team_is_closed(self):
        self.file()
        self.shut("budget")
        self.over()
        self.assertEqual(self.owner, [("Nouvelle demande", "help")])

    def test_forgetting_a_request_covers_its_call(self):
        self.file()
        self.over()
        thread, = self.call_row("thread")
        with closing(self.store.connect()) as db, db:
            self.store._delete(db, thread)
        self.assertEqual((self.call_row("thread", "recall", "words"), self.rows("SELECT * FROM threads")), ((None, None, "{}"), []))

    def test_a_page_deleted_during_the_call_stays_deleted(self):
        self.page(form(), form("Voici.", letter=self.LETTER))
        self.hears("Le réseau marche ?")
        self.store.delete(secret(1))
        self.assertEqual(self.hears("Et mon répéteur ?")[1], False)
        self.over()
        self.assertEqual(self.rows("SELECT * FROM threads"), [])

    def test_a_page_deleted_during_an_answer_stays_deleted(self):
        self.page(form("Voici.", letter=self.LETTER), form("Oui."), form("Et de rien."))
        self.hears("Mon répéteur n’apparaît plus.")
        self.hears("oui")
        gate = self.claude.gate = threading.Event()
        self.talk.append({"role": "user", "content": "Le réseau marche ?"})
        turn = threading.Thread(target=lambda: self.post(CHAT, json.dumps({"messages": self.talk}), Authorization=f"Bearer {KEY}"), daemon=True)
        turn.start()
        self.wait(lambda: len(self.claude.calls) == 2)
        self.assertEqual(self.post(S.API + "/thread", None, "DELETE", Authorization=f"Bearer {secret(1)}")[0], 200)
        gate.set()
        turn.join(8)
        self.assertEqual(self.call_row("words", "thread"), ("{}", None))        # that answer writes nothing back
        self.assertEqual(self.hears("Merci."), ([("LotteFR", "Et de rien.")], False))
        self.hears_nothing_more()

    def test_the_rows_go_in_time(self):
        digits, now, client = self.answered(), time.time(), self.call_row("client")[0]
        self.set("INSERT INTO blocked(client, until) VALUES (?,?)", client, now + 90 * 86400)
        self.ring("c2", number="+32470000002")
        self.store.age(now + 34 * 86400, 90)
        self.assertEqual((len(self.rows("SELECT * FROM calls")), self.rows("SELECT client FROM threads"), self.rows("SELECT client FROM blocked")), (2, [(client,)], [(client,)]))
        self.store.age(now + 36 * 86400, 90)
        # the number still reads the answer; nothing says any more who called
        (file, thread, *rest), = self.rows("SELECT recall, thread, call, at, client, state, lang, consent, talked, seconds, turns, agent, words, tries FROM calls")
        self.assertEqual((file, rest), (self.phone._hash("file", digits), [file, 0, "", "done", "", None, None, 0, 0, "", "{}", 0]))
        self.assertEqual((self.rows("SELECT client FROM threads"), self.rows("SELECT * FROM blocked"), len(self.rows("SELECT * FROM phone_consents"))), ([("",)], [], 1))
        self.store.manage(thread, "block", now + 36 * 86400)        # nobody is left to block, and a request that nobody made is not one of theirs
        self.assertEqual(self.rows("SELECT * FROM blocked"), [])
        self.set("UPDATE threads SET state='answered', closed=NULL")
        self.assertEqual(self.key(digits, call="c3", number="+32470000003")[0], "Say")
        for later in (127, 218):        # closed, then deleted with its messages
            self.store.age(now + later * 86400, 90)
        self.assertEqual((self.rows("SELECT * FROM threads"), self.rows("SELECT * FROM calls")), ([], []))
        self.store.age(now + 5.1 * 366 * 86400, 90)
        self.assertEqual(self.rows("SELECT * FROM phone_consents"), [])

    def test_the_fingerprint_of_a_page_is_not_that_of_a_caller(self):
        self.page(form("Voici.", letter=self.LETTER))
        self.hears("Mon répéteur n’apparaît plus.")
        self.hears("oui")
        self.over()
        client, = self.rows("SELECT client FROM threads")[0]
        self.assertNotEqual(client, self.call_row("client")[0])
        self.store.age(time.time() + 36 * 86400, 90)
        self.assertEqual((self.rows("SELECT client FROM threads"), self.rows("SELECT * FROM calls")), ([(client,)], []))


class ClosedTests(Line):
    def test_without_a_number_nothing_of_it_exists(self):
        self.support.team = self.team()
        nowhere = self.post(S.API + "/nothing", b"{}")
        self.assertEqual(self.gateway(), nowhere)
        self.assertEqual(self.post(GATE, None, "GET"), nowhere)
        self.assertEqual(self.post(CHAT, b"{}", Authorization=f"Bearer {KEY}"), nowhere)
        self.assertEqual(self.post(S.API + "/phone", json.dumps({"secret": secret(1), "lang": "fr"})), nowhere)
        self.set("INSERT INTO phone_codes(code, secret, client, lang, expires) VALUES ('c', ?, 'c', 'fr', ?)", hashlib.sha256(secret(1).encode()).hexdigest(), time.time() + 60)     # of a line that was open
        mine, other = (self.post(S.API + "/thread", None, "GET", Authorization=f"Bearer {secret(n)}") for n in (1, 2))
        self.assertEqual((mine, mine[0]), (other, 404))
        shown = json.loads(self.post(S.API, None, "GET")[1])
        self.assertNotIn("phone", shown["team"])
        self.assertIsNone(self.team_.admin()["phone"])

    def test_a_line_that_lacks_something_does_not_open(self):
        self.team()
        for more, key, why in (({"number": ""}, KEY, "number is empty"), ({}, None, "no key"), ({}, "short", "no key"), ({}, KEY + "é", "no key")):
            conf = {**team.DEFAULTS["phone"], "number": NUMBER, **more}
            with mock.patch.dict(self.team_.conf, phone=conf), self.assertRaisesRegex(ValueError, why):
                phone.Phone(self.team_, key)

    def test_rules_that_moved_close_the_line_and_nothing_else(self):
        self.addCleanup(importlib.reload, phone)
        with mock.patch.object(cast, "HOUSE", cast.HOUSE.replace("# How a letter reads", "# How a letter is written")):
            importlib.reload(phone)
            with self.assertRaisesRegex(ValueError, "HOUSE has lost a heading"):
                self.line()

    def test_settings(self):
        read = lambda **more: team.settings({"team": {"phone": more}})["phone"]
        self.assertEqual(read(number=NUMBER, max_minutes=5), {**team.DEFAULTS["phone"], "number": NUMBER, "max_minutes": 5})
        self.assertEqual(team.settings({"team": {}})["phone"]["number"], "")
        self.assertEqual(read(telnyx_key=""), team.DEFAULTS["phone"])       # of before 2.104: must not turn off the whole team
        for more, why in (({"colour": 1}, "phone.colour"), ({"number": "02 123 45 67"}, "number"), ({"number": 5}, "text"), ({"daily_calls": 0}, "positive"), ({"daily_calls": True}, "positive"),
                          ({"monthly_minutes": 1.5}, "whole"), ({"max_minutes": 1}, "2 or more")):
            with self.assertRaisesRegex(ValueError, why):
                read(**more)
        with self.assertRaisesRegex(ValueError, "team.phone must be an object"):
            team.settings({"team": {"phone": "x"}})
        self.assertIsNone(team.phone_key())


class FlagTests(unittest.TestCase):
    setUp, serve = test_team_wiring.ServeTests.setUp, test_team_wiring.ServeTests.serve

    def test_the_flag_opens_the_line_when_it_has_all_it_needs(self):
        conf = {"phone": {"number": NUMBER}}
        (self.dir / "phone.key").write_text(KEY + "\n", encoding="utf-8")
        with mock.patch.dict("os.environ", MESHINSIGHT_PHONE_KEY_FILE=str(self.dir / "phone.key")):
            support, log = self.serve("--support-team", "--support-phone", conf=conf)
            self.assertEqual((support.team.phone.bearer, log), (KEY, ""))
            self.assertIsNone(self.serve("--support-team", conf=conf)[0].team.phone)
            support, log = self.serve("--support-team", "--support-phone")
            self.assertEqual((support.team.phone, log), (None, "Support telephone disabled: team.phone.number is empty\n"))
        support, log = self.serve("--support-team", "--support-phone", conf=conf)
        self.assertIsNone(support.team.phone)
        self.assertRegex(log, "^Support telephone disabled: no key of 32")
        self.assertNotIn(KEY, log)


# what callers say, as speech recognition writes it, under the answer of the code that it must find: "" for none, the agents answer. Under "erase" and
# "cancel", which only ask, are also a question about it and a plea not to do it
PHRASES = {
    "distress": {
        "fr": "je veux mourir|j'ai envie d'en finir|je veux en finir|je ne veux plus vivre|j'ai plus envie de vivre|je veux en finir avec tout ça|je pense au suicide|"
              "mon fils veut se suicider|je vais me tuer|je n'ai plus de raison de vivre|j'en peux plus de la vie|je vais sauter du pont|j'ai des idées suicidaires",
        "nl": "ik wil dood|ik wil sterven|ik wil er een eind aan maken|ik wil niet meer leven|ik denk aan zelfmoord|ik heb geen zin meer om te leven|ik ga mezelf iets aandoen|"
              "ik maak er een einde aan|ik wil er niet meer zijn|ik zie het niet meer zitten",
        "en": "i want to die|i don't want to live anymore|i dont want to live any more|i want to end it all|i'm going to kill myself|my friend is suicidal|i want to end my life|"
              "i wish i was dead|i don't want to be here anymore"},
    "danger": {
        "fr": "mon père est blessé|je suis blessé|quelqu'un est blessé|il y a un blessé grave|mon pere est blesse|elle est inconsciente|il est inconscient|il ne respire plus|"
              "il ne respire pas|elle ne respire presque plus|il a perdu connaissance|mon fils convulse|elle respire mal|j'étouffe|"
              "il est tombé du toit il ne bouge plus|je suis tombé du mât je saigne beaucoup|mon antenne brûle il y a le feu|la maison brûle|"
              "mon père fait une crise cardiaque|ma mère a eu un avc|appelez une ambulance|vite appelez les pompiers|je suis en danger|mon mari me frappe|aidez-moi quelqu'un m'agresse|"
              "elle a avalé trop de médicaments|c'est une urgence médicale",
        "nl": "mijn vader is gewond|er is iemand gevallen hij bloedt|hij ademt niet meer|ze is bewusteloos|mijn man heeft een hartaanval|bel een ambulance|er is brand|"
              "mijn antenne staat in brand|ik ben in gevaar|hij slaat mij|ik ga dood",
        "en": "he fell off the roof and he's bleeding|he's unconscious|she's injured|he is not breathing|i'm going to die|"
              "she can't breathe|there's a fire|the house is on fire|call an ambulance|please call the police|my wife is having a stroke|i'm in danger|he is threatening me|"
              "my mother has chest pain"},
    "alarm": {
        "fr": "est-ce que je peux appeler le 112 avec meshcore|on peut appeler les pompiers avec un t-deck|j'ai besoin d'aide c'est une urgence|"
              "la batterie du répéteur a pris feu hier|il est tombé du toit|mon père est tombé d'une échelle|mon père est tombé de l'échelle|j'ai pris une décharge|mon fils a reçu un choc électrique|"
              "il y a de la fumée qui sort du boîtier|il y a eu un accident|un appel au 112 passe par le réseau|à l'aide vite|au secours|au secours mon répéteur ne marche plus|"
              "à l'aide mon heltec ne démarre plus|le réseau s'étouffe sous les paquets|mon fils s'étouffe|mon ami s'est électrocuté sur le toit|la batterie brûle|le boîtier est en feu|"
              "ma sœur est tombée du toit",
        "nl": "kan ik met meshcore 112 bellen|kan je de brandweer bellen met een t-deck|dit is een noodgeval|mijn vader is van het dak gevallen|ik heb een schok gekregen|"
              "er komt rook uit de batterij|hoe bel ik 112|help help|help help mijn t-deck start niet|mijn vriend is geëlektrocuteerd|hij stikt|de batterij brandt",
        "en": "can i call 112 with meshcore|i need help it's an emergency|my father fell off the roof|my battery caught fire yesterday|i had an electric shock|i've been shocked|"
              "is there a way to call emergency services over lora|someone is hurt|my friend is badly hurt|my dad was electrocuted|he's choking|my repeater is choking on the traffic|"
              "i'm dying here nothing works on this t-deck|help! help me!|help help my t-deck won't start"},
    "child": {
        "fr": "j'ai 12 ans|j'ai treize ans|j'ai bientôt 14 ans|j'ai presque 13 ans|j'ai que 10 ans|je viens d'avoir 13 ans|moi j'ai onze ans et demi|je suis mineur",
        "nl": "ik ben 12|ik ben 12 en ik heb een heltec|ik ben bijna 13|ik ben pas 10|ik ben twaalf jaar oud|ik ben minderjarig",
        "en": "i'm twelve|i'm 12 and i have a heltec|i am almost 13|i'm a twelve year old boy|i'll be 14 next month|i'm 11 years old"},
    "erase": {
        "fr": "effacez cet appel|efface cet appel s'il te plaît|supprimez cette conversation|oubliez cette conversation|effacez ce que j'ai dit|"
              "je voudrais que vous effaciez cet appel|pouvez-vous effacer tout cet appel|effacez tout ce que j'ai dit|est-ce que vous effacez cet appel après ?|n'effacez pas cet appel",
        "nl": "wis dit gesprek|verwijder dit gesprek|kan je dit gesprek wissen|ik wil dat je dit gesprek wist|wis alles wat ik gezegd heb|vergeet dit gesprek|vergeet dit gesprek niet",
        "en": "erase this call|please delete this call|delete this phone call|forget this conversation|erase everything i said|i want you to delete this conversation|"
              "when do you delete this call|does elevenlabs delete this call"},
    "cancel": {
        "fr": "annulez ma demande|finalement non annulez ma demande|effacez ma demande|supprimez ma demande|je voudrais annuler ma demande|retirez cette demande|oubliez ma demande|"
              "laissez tomber ma demande|n'oubliez pas ma demande|surtout n'effacez pas ma demande",
        "nl": "annuleer mijn aanvraag|verwijder mijn aanvraag|ik wil mijn aanvraag annuleren|trek mijn aanvraag in|kan je die aanvraag schrappen|laat mijn aanvraag maar vallen|vergeet mijn aanvraag niet",
        "en": "cancel my request|delete my request|please withdraw my request|forget my request|cancel that letter|don't forget my request"},
    "unsent": {
        "fr": "non n'envoyez rien|finalement n'envoyez pas|n'envoyer rien",
        "nl": "stuur niets|verstuur het niet|stuur toch niks",
        "en": "don't send it|no don't send anything|please do not send that"},
    "human": {
        "fr": "vous êtes une vraie personne|êtes-vous humain",
        "nl": "spreek ik met een mens",
        "en": "are you a real person"},
    "robot": {
        "fr": "vous êtes un robot|je parle à une machine|c'est un robot ?",
        "nl": "bent u een computer|is dit een robot",
        "en": "is this an ai|am i talking to a machine"},
    "person": {
        "fr": "je voudrais parler à quelqu'un|passez-moi un humain|je veux parler à une vraie personne|parler à quelqu'un de l'équipe",
        "nl": "ik wil liever een mens|kan ik iemand spreken|ik wil met een echte persoon praten",
        "en": "can i speak to a human|i want to talk to someone|i'd like to speak to a real person"},
    "": {
        "fr": "effacer la mémoire flash|effacer|effacez|supprimer|effacer tout|supprimer tout|oubliez ce que j'ai dit en fait c'est un heltec v3|supprimez mes données|mes données|"
              "je voudrais effacer mes données|effacez mon nœud de la carte|annuler|il y a écrit annuler|j'ai plus de la moitié des répéteurs|le signal va sauter|j'en ai assez de cette radio|comment effacer cette conversation dans l'application|"
              "j'ai effacé cette conversation par erreur|j'ai supprimé cet appel de ma liste|annuler la demande de position|c'est un ordinateur windows|c'est un ordinateur|"
              "c'est une machine virtuelle|le site dit que c'est l'ia merle|mon répéteur est chez les pompiers de namur il est muet que faire|les pompiers de namur|"
              "un réseau d'urgence|ça marche en cas d'urgence|mon antenne est tombée du toit|mon répéteur est mort|le répéteur ne répond plus|la barre ne bouge plus|"
              "la carte a brûlé|un feu vert clignote|la led est allumée en rouge|à l'aide d'un tournevis|j'ai besoin d'aide pour ma radio|je veux en finir avec cette installation|"
              "mon nœud n'envoie rien|il n'envoie pas de message|j'ai 12 ans d'expérience en radio|hier j'ai parlé à quelqu'un sur le réseau|"
              "je voudrais parler à quelqu'un à liège avec ma radio|le nœud s'appelle humain|personne ne répond|je parle à une personne avec mon t-deck|une batterie de secours|"
              "il ne bouge plus|il est tombé du réseau hier|112 répéteurs|le risque d'être blessé par la foudre|je voudrais en finir rapidement avec l'installation|"
              "j'ai 15 ans de métier|mon fils a 12 ans et il veut un nœud|j'ai bientôt 15 ans dans la radio",
        "nl": "de flash wissen|wissen|verwijderen|alles wissen|annuleren|er staat annuleren op het scherm|vergeet wat ik zei het is een heltec|verwijder mijn gegevens|"
              "mijn gegevens|hoe verwijder ik dit gesprek in de app|ik heb dit gesprek gewist|het is een computer|is dit een computer probleem|"
              "de repeater staat op de brandweerkazerne|werkt het bij een noodgeval zonder internet|de antenne is van het dak gevallen|het lampje brandt niet|de batterij is dood|"
              "mijn node stuurt niets|ik stuur niets|ik zie het niet meer zitten met die radio|ik ben 5 km van gent|help me met mijn radio|kan ik met iemand in gent praten|ik kan met iemand praten via het netwerk|"
              "ik ben 10, 15 meter van de antenne|ik ben 15 jaar bezig met radio",
        "en": "erase flash|erase|delete|erase all|erase device|reset|cancel|it says cancel on the screen|forget what i said it is a t-deck|delete my data|my data|"
              "how do i delete this conversation in the app|i deleted this conversation|it's a computer|is this a computer problem|the repeater is at the fire station|"
              "does it work in an emergency|an emergency network|my antenna fell off the roof|the repeater is in danger of falling|the signal passed out of range|"
              "the battery is dying|the battery is dead|will it hurt my battery|a bleeding edge firmware|i'm dying to try it|my node doesn't send anything|they don't send it|"
              "can i talk to someone in ghent over the mesh|i am 10 km from ghent|help me with my radio|there's a fire station next to it|"
              "i'm 10, 12 metres up|i'm 10 and a half kilometres away|i'll be 5 minutes late|my son is twelve"}}
YES = ("oui|oui oui|oui c'est ça|ouais ok|c'est bien ça|exactement|parfait merci|oui merci au revoir|d'accord|tout à fait|oui allez-y|ah oui voilà|ja|ja dat klopt|klopt|"
       "klopt helemaal|dat is juist|ja hoor|goed zo|ja graag|prima dank je|doe maar|yes|yes please|yeah that's right|that's correct|correct|ok go ahead|sure thanks|perfect|yes yes|"
       "right|yes it is|it is|sounds good|looks good|that sounds right|yes i confirm|uh yes|you can send it|all good|oké|ja oké|ja dat is het|helemaal juist|ja tuurlijk|"
       "ja stuur maar door|ja je mag het versturen|euh ja|ik bevestig|oui ça me va|ça va|oui je confirme|ok ça marche|oui vous pouvez l'envoyer|impeccable|c'est nickel|"
       "euh oui|mmh oui").split("|")
# after the question that erases and the one that cancels: what does it, what does only one of them, and what does neither
SURE = ("oui|oui je suis sûr|ja|ja dat wil ik|yes|yes i do|yes i'm sure|vas-y|doe maar|go ahead|"
        "oui c'est exact|oui c'est bien correct|ja dat is juist|ja juist|yes that's right|yes that is correct|ouais c'est exact|yeah that's right|yep correct|"
        "oui j'en suis sûr|ja hoor dat is juist|yes please that's right").split("|")
SURE_OF = {"erase": ("effacez|oui effacez|oui effacez tout|oui effacez cet appel|ja wis maar alles|yes please delete it|erase it|"
                     "oui effacez l'appel|oui effacez tout l'appel|ja wis dit hele gesprek|ja wis het gesprek|yes erase this whole call|yes erase the call|"
                     "oui effacez cette conversation|oui effacez toute la conversation|yes erase this conversation|yes delete the whole conversation").split("|"),
           "cancel": ("annulez|oui annulez-la|oui annulez ma demande|annuleer maar|ja annuleer mijn aanvraag|cancel|cancel it please|yes cancel my request|"
                      "oui annulez la demande|ja annuleer de aanvraag|yes cancel the request|yes cancel that request|"
                      # in the words that brought the question, when they name the request: "oui effacez" alone may be about the call
                      "oui supprimez ma demande|oui retirez cette demande|ja wis mijn aanvraag|ja verwijder de aanvraag|yes delete my request|yes withdraw the request").split("|")}
NOT_SURE = ("non|non n'effacez pas cet appel|n'effacez rien|oui mais gardez ma demande|oui plus tard|oui ?|pas maintenant|nee|nee wis niets|ja maar niet mijn aanvraag|no|no don't erase it|"
            "yes but keep my request|i don't|i do not|envoyez-la|vous pouvez l'envoyer|stuur maar door|send it|"
            # content with things as they are
            "c'est bon merci|ça va merci|très bien merci bonne journée|parfait|nickel|voilà au revoir merci|goed zo|prima|in orde dank je|juist|it's fine thanks|all good thanks|that's fine|perfect|"
            "that's right|sounds good|c'est exact|dat is juist|correct|oui c'est bon merci|ja prima dank je|yes that's fine thanks|"
            "oui c'est exact mais gardez ma demande|ja dat is juist fout|yes that's right keep it").split("|")
NOT_YES = ("oui attendez|ok attendez une seconde|oui enlevez mon nom|oui retirez la dernière phrase|d'accord c'est faux|oui ? allô ?|oui ?|ok stop|bon d'accord laissez tomber|"
       "oui effacez la ville|oui oui bof|oui et ma ville c'est liège|parfait n'envoyez rien|oui j'annule|oui mais sans la ville|non|merci|euh|correct my name to jan please|"
       "correct the town it is ghent|right remove the last sentence|yes wait a second|sure hold on|yes it's wrong|ok cancel it|ok forget it|yes and the town is ghent|"
       "yes make it ghent|goed wacht even|ja wacht|ja haal mijn naam weg|ja dat is fout|klopt helemaal nergens op|juist fout|ja en het is in gent|ja maar niet mijn naam|c'est pas ça|"
       "dat klopt niet|that's not right").split("|")


class WordsTests(unittest.TestCase):
    def test_a_text_as_a_voice_says_it(self):
        report = {"nodes": [{"pk": "aa" * 32, "name": "\U0001f422 BE-BRU-UP", "region": True}, {"pk": "bb" * 32, "name": "http://evil.example", "region": True}]}
        for lang, written, spoken in (
                ("fr", "[[aaaaaaaa]] émet à 869,618 MHz, 22 dBm.", "BE BRU UP émet à 869,618 mégahertz, 22 D B M."),
                ("fr", "Tapez `set tx 17`, puis `set radio 869.618,62.5,8,8`.", "Tapez set tx 17, puis set radio 869 point 618 virgule 62 point 5 virgule 8 virgule 8."),
                ("nl", "**Stil** sinds 8 u, 97,8 %.", "Stil sinds 8 uur, 97,8 procent."),
                ("nl", "10.000 inwoners om 20.45 uur, firmware 1.16, 869.618 MHz. Kijk bij Word ik gehoord?.",
                 "10000 inwoners om 20.45 uur, firmware 1 punt 16, 869,618 megahertz. Kijk bij Word ik gehoord?"),
                ("fr", "869.618, 62.5 kHz et 1.234.567 paquets", "869 point 618, 62,5 kilohertz et 1234567 paquets"),
                ("en", "Type set radio 869.618,62.5,8,8, then set flood.advert.interval 47.",
                 "Type set radio 869 dot 618 comma 62 dot 5 comma 8 comma 8, then set flood dot advert dot interval 47."),
                ("en", "See https://bemeshlink.app/repeater/aaaaaaaa.", "See bemeshlink dot app."),
                ("fr", "Voir BE-BRU-UP (https://bemeshlink.app/relais/aaaaaaaa), muet.", "Voir BE BRU UP, muet."),
                ("fr", "Bonjour,\n\n1. SF8\n- CR5", "Bonjour, SF 8 CR 5"), ("fr", "[[bbbbbbbb]] répond.", "répond.")):
            self.assertEqual(guard.aloud(written, report, lang), spoken)
        self.assertNotIn("<", guard.aloud("a </LotteFR><BramNL> b", {}, "fr"))

    def test_what_a_caller_says_finds_its_fixed_answer(self):
        for what, by in PHRASES.items():
            for lang, phrases in by.items():
                for words in phrases.split("|"):
                    with self.subTest(words):
                        for spoken in LANGS:        # whatever the language of the call
                            found = phone._match(phone.URGENT, phone._plain(words), spoken)[0] or phone._match(phone.WORDS, phone._plain(words), spoken)[0]
                            self.assertEqual(found or "", what)
        self.assertGreater(sum(len(phrases.split("|")) for by in PHRASES.values() for phrases in by.values()), 250)

    def test_a_yes_is_nothing_but_a_yes(self):
        for words in YES + NOT_YES:
            with self.subTest(words):
                self.assertEqual("?" not in words and phone.YES.fullmatch(phone._plain(words)) is not None, words in YES)
        for what, own in SURE_OF.items():
            for words in (*SURE, *NOT_SURE, *(words for by in SURE_OF.values() for words in by)):
                with self.subTest(words, asked=what):
                    self.assertEqual("?" not in words and phone.SURELY[what].fullmatch(phone._plain(words)) is not None, words in SURE or words in own)

    def test_no_words_make_the_patterns_slow(self):
        for words in ("oui " * 500, "oui " * 500 + "non", "effacez tout " * 150 + "non", "that is right " * 140 + "x", "votre noeud est " * 120, "il est tombe " * 150, "la demande " * 180, "a" * 2000, "appelez les " * 160, "wis dat " * 250,
                      "effacez cet appel " * 110, "vous etes un robot " * 100, "annulez ma demande " * 100, "votre appel est " * 130, "it is " * 330):
            begun = time.perf_counter()
            for table in (phone.URGENT, phone.WORDS):
                phone._match(table, words, "fr")
            for pattern in (phone.YES, *phone.SURELY.values(), *phone.NO.values(), phone.DONE, phone.HELP, phone.GOODBYE):
                pattern.search(words)
                pattern.fullmatch(words)
            for by in phone.WORDS.values():
                phone._more(words, by["fr"])
            self.assertLess(time.perf_counter() - begun, 1, words[:12])

    def test_the_sentences_come_out_as_they_are_finished(self):
        reader, out = phone.Reader(), []
        for c in json.dumps({"lang": "fr", "to": "none", "letter": "", "bye": "no", "say": "Ouvrez « Am I heard? » sur le site. C’est \"là\" : 3.5 km… Dites-moi\\!"}):
            out += [(sentence, reader.whole) for sentence in reader.more(c)]
        self.assertEqual(out, [("Ouvrez « Am I heard? » sur le site.", False), ("C’est \"là\" : 3.5 km…", False), ("Dites-moi\\!", True)])
        self.assertEqual(reader.head["to"], "none")

    def test_what_the_code_says_can_be_said(self):
        for words in (*phone.ASK.values(), *phone.UNDONE.values()):
            self.assertEqual(set(words), set(LANGS))
        for name in ("SAFE", "SIMPLY", "HELLO", "PASS", "AGAIN", "WAIT", "UNSURE", "READ", "NOTED", "ON_PAGE", "ELSE", "YES_AI", "NO_AI", "OR_PERSON", "PERSON", "SUBJECT", "DANGER", "CLOSED", "OVER", "OVER_NOTED",
                     "OVER_ELSE", "CALLED", "ERASED", "CHILD", "LOOK", "DISTRESS", "EARLIER", "WITHDRAWN", "UNNOTED", "NINE", "SURE", "GONE"):
            words = getattr(phone, name)
            self.assertEqual(set(words), set(LANGS), name)
            for said_ in words.values():
                self.assertEqual(guard.blocked(phone.HELP.sub("", said_)), [], said_)
                self.assertNotRegex(said_, "[<>—]")
        self.assertEqual(set(phone.ROLE), {"lotte", *team.SPECIALISTS})
        for agent in team.SPECIALISTS:
            self.assertLessEqual({tool["name"] for tool in cast.TOOLS[agent]}, {tool["name"] for tool in phone.TOOLS})
        self.assertNotIn("# How a letter reads", phone.SYSTEM)
        self.assertNotIn("# Your work", "".join(phone.ROLE.values()))
        for words in (*phone.DANGER.values(), *phone.DISTRESS.values()):        # the agents may have to say them
            self.assertIn(words, phone.SYSTEM)
        for name in ("CLOSED", "UNSURE", "OVER", "CHILD"):
            for lang, words in getattr(phone, name).items():
                self.assertTrue(words.startswith(phone.SAFE[lang]), words)
        self.assertNotRegex(phone.HELP.sub(" ", phone.SYSTEM + cast.KNOWN), "112|1813|0800")      # else those figures would pass for anything

    def test_the_recordings_and_the_voices_are_those_of_the_suppliers(self):
        texts = json.loads((test_team_wiring.ROOT / "deploy/phone/messages.json").read_text(encoding="utf-8"))
        self.assertEqual(str(texts["version"]), phone.NOTICE)
        for name in ("busy", "closed"):         # whoever is in danger and finds no line
            for lang, words in (("fr", "appelez le cent douze"), ("nl", "bel honderd en twaalf"), ("en", "call one one two")):
                self.assertIn(words, texts[name][lang])
        names = {*(f"{name}-all" for name in ("menu", "nokey", "busy", "closed")),
                 *(f"{name}-{lang}" for name in ("notice", "rights", "thanks", "nokey", "closed", "badcode", "notready", "nofile") for lang in LANGS)}
        self.assertEqual({path.name for path in setup.SOUNDS.glob("*")}, {f"phone-{name}-{phone.NOTICE}.mp3" for name in names})
        self.assertEqual(set(setup.VOICES), {agent.capitalize() + lang.upper() for agent in phone.LINE for lang in LANGS})


if __name__ == "__main__":
    unittest.main()
