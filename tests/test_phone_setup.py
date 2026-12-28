"""deploy/phone/setup.py against a stand-in of Telnyx, ElevenLabs and our site: what it writes, what it leaves alone, what it refuses to call
ready. Then the line on the server: its recordings, its key and its flag, and a site that stays whole without it."""
import contextlib
import copy
import io
import json
import re
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

from deploy.phone import setup
from meshinsight import api
from meshinsight.compute import community, service     # noqa: F401  before a test patches sys.modules: Python 3.10 would then patch stale ones
from meshinsight.render import PHONE
from meshinsight.team import phone
from tests import test_team_wiring

KEY, NUMBER, SITE, BIN = "k" * 43, "+3220000000", "https://mesh.example", "https://bins.example/closed"
SECRETS = {"telnyx": "tx-not-a-key", "elevenlabs": "el-not-a-key", "phone": KEY}
GATE, SIP = "ZN_kpFFH9ftUL6byTZWkcz9cxrANcf90", "ZNRb_BVVTsv3quF4o7x2tkmYWmLfIh-S"


def merge(old, new):
    return {**old, **{key: merge(old.get(key) or {}, value) if isinstance(value, dict) else value for key, value in new.items()}}


class World:
    """The two accounts, with things of the owner's that are not the line's, and our site."""

    def __init__(self):
        self.asked, self.media, self.recharge, self.balance, self.lost, self.server, self.voices_lost = [], {}, False, "13.57", set(), 200, set()
        self.page = '<Response><Play mediaStorage="true">support-line-closed-1</Play><Hangup/></Response>'
        self.profiles = {"p0": {"id": "p0", "name": "Default"}, "p1": {"id": "p1", "name": "support-line-old"}}
        self.applications = {"a0": {"id": "a0", "friendly_name": "support-line (test)", "voice_url": "https://other.example"}}
        self.numbers = {"n0": {"id": "n0", "phone_number": "+3230000000", "status": "active", "connection_id": "a0", "connection_name": "Other"},
                        "n1": {"id": "n1", "phone_number": NUMBER, "status": "active", "connection_id": "", "deletion_lock_enabled": False}}
        self.voice = {"n0": {}, "n1": {"call_recording": {"inbound_call_recording_enabled": True}, "usage_payment_method": "pay-per-minute"}}
        self.orders = []
        self.secrets, self.agents = {"s0": {"secret_id": "s0", "name": "support-line"}}, {"g0": {"agent_id": "g0", "name": "Other", "conversation_config": {}}}
        self.trunks = {"t0": {"phone_number_id": "t0", "phone_number": "+3230000000", "label": "Other"}}

    def others(self):
        return copy.deepcopy([self.profiles["p0"], self.profiles["p1"], self.applications["a0"], self.numbers["n0"], self.voice["n0"], self.secrets["s0"], self.agents["g0"], self.trunks["t0"]])

    def urlopen(self, request, timeout):
        address, method = urllib.parse.urlsplit(request.full_url), request.get_method()
        self.asked.append((method, address.netloc, address.path))
        status, answer = self.answer(method, address, request)
        if status != 200:
            raise urllib.error.HTTPError(request.full_url, status, "", {}, io.BytesIO(answer.encode()))
        page = mock.MagicMock(status=200, read=lambda: answer.encode() if isinstance(answer, str) else json.dumps(answer).encode())
        page.__enter__.return_value = page
        return page

    def answer(self, method, address, request):
        if request.full_url == BIN:
            return (200, self.page) if method == "POST" else (405, "")
        if address.netloc == "mesh.example":
            if method == "HEAD":
                return (404 if address.path.rpartition("/")[2] in self.lost else 200), ""
            self.said = json.loads(request.data)
            return (self.server if (address.path, request.headers["Authorization"]) == ("/api/v1/support/phone/v1/chat/completions", f"Bearer {KEY}") else 404), ""
        multipart = "multipart" in request.headers.get("Content-type", "")
        body = {} if multipart or not request.data else json.loads(request.data)
        if address.netloc == "api.telnyx.com":
            assert request.headers["Authorization"] == "Bearer tx-not-a-key"
            return self.telnyx(method, address.path.removeprefix("/v2").split("/")[1:], body, request.data if multipart else b"")
        assert request.headers["Xi-api-key"] == "el-not-a-key"
        return self.elevenlabs(method, address.path.removeprefix("/v1/").removeprefix("convai/").split("/"), body)

    def table(self, rows, method, path, body, made, key="id"):
        if method == "POST":
            rows[made] = {key: made, **body}
            return rows[made]
        if len(path) == 1:
            return list(rows.values())
        if method == "PATCH":
            rows[path[1]] = merge(rows[path[1]], body)
        return rows[path[1]]

    def telnyx(self, method, path, body, sound):
        what = path[0]
        if what == "media":
            if method == "POST":
                assert b'name="media_name"\r\n\r\nsupport-line-closed-1\r\n' in sound and b"630720000" in sound and len(sound) > 100_000
                self.media["support-line-closed-1"] = {"media_name": "support-line-closed-1"}
            elif path[1] not in self.media:
                return 404, "{}"
            return 200, {"data": self.media["support-line-closed-1"]}
        if path[-1] == "voice":
            if method == "PATCH":
                self.voice[path[1]] = merge(self.voice[path[1]], body)
            return 200, {"data": self.voice[path[1]]}
        return 200, {"data": {
            "payment": lambda: {"enabled": self.recharge}, "balance": lambda: {"available_credit": self.balance, "currency": "USD"}, "public_key": lambda: {"public": "PUBLIC="},
            "requirement_types": lambda: {"name": f"Document {path[1]}"}, "number_order_phone_numbers": lambda: self.orders,
            "outbound_voice_profiles": lambda: self.table(self.profiles, method, path, body, "p9"),
            "texml_applications": lambda: self.table(self.applications, method, path, body, "a9"),
            "phone_numbers": lambda: self.table(self.numbers, method, path, body, None)}[what]()}

    def elevenlabs(self, method, path, body):
        what = path[0]
        if what == "voices":
            return (404, "") if path[1] in self.voices_lost else (200, {"voice_id": path[1]})
        if what == "secrets":
            if method == "POST":
                assert body.pop("value") == KEY and body.pop("type") == "new"
                return 200, self.table(self.secrets, method, path, body, "s9", "secret_id")
            return 200, {"secrets": list(self.secrets.values())}
        if what == "agents":
            done = self.table(self.agents, method, path, body, "g9", "agent_id")
            return 200, {"agents": done} if isinstance(done, list) else done
        if method != "GET":     # written one way, read another; the password is never read
            trunk, agent = body.pop("inbound_trunk_config"), body.pop("agent_id")
            body = {**body, "inbound_trunk": {**{key: trunk[key] for key in ("allowed_addresses", "media_encryption")}, "username": trunk["credentials"]["username"], "has_auth_credentials": True},
                    "assigned_agent": {"agent_id": agent}, "outbound_trunk": None}
            assert trunk["credentials"]["password"] == SIP
        return 200, self.table(self.trunks, method, path, body, "t9", "phone_number_id")


class PhoneSetup(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.world = Path(folder.name), World()
        for name, key in SECRETS.items():
            (self.folder / name).write_text(key + "\n")
        self.before = self.world.others()

    def run_it(self, *more, number=NUMBER, fallback=BIN):
        """(exit code, what was printed, [what was written at a supplier]); nothing printed ever holds a secret."""
        args = [word for name in SECRETS for word in (f"--{name}-key", str(self.folder / name))] + ["--site", SITE, *more]
        args += (["--number", number] if number else []) + (["--fallback", fallback] if fallback else [])
        self.world.asked, out = [], io.StringIO()
        with mock.patch.object(setup.urllib.request, "urlopen", self.world.urlopen), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = setup.main(args)
            except SystemExit as exc:
                code = exc.code
        said = out.getvalue()
        for secret in (*SECRETS.values(), GATE, SIP):
            self.assertNotIn(secret, said)
        self.assertEqual(self.world.others(), self.before, "something that is not the line's was changed")
        return code, said, [f"{method} {path}" for method, host, path in self.world.asked if method != "GET" and host.startswith("api.")]

    def test_the_two_secrets_are_those_of_the_server(self):
        self.assertEqual((setup.derive(KEY, "gate"), setup.derive(KEY, "sip")), (GATE, SIP))     # made with openssl

    def test_alone_it_only_reads(self):
        (self.folder / "phone").unlink()
        code, said, wrote = self.run_it()
        self.assertEqual((code, wrote), (0, []))
        self.assertFalse((self.folder / "phone").exists())
        for thing in ("message de secours", "profil d'appel limité", "application du standard", "agent", "numéro chez ElevenLabs"):
            self.assertIn(f"✗ {thing} : à créer", said)
        self.assertIn("Rien n'a été changé", said)

    def test_apply_makes_the_line_once(self):
        code, said, wrote = self.run_it("--apply")
        self.assertEqual((code, len(wrote)), (0, 9), said)
        self.assertEqual(self.world.applications["a9"]["voice_url"], f"{SITE}/api/v1/support/phone/call/{GATE}")
        self.assertEqual((self.world.numbers["n1"]["connection_id"], self.world.numbers["n1"]["deletion_lock_enabled"]), ("a9", True))
        self.assertEqual(self.world.trunks["t9"]["assigned_agent"], {"agent_id": "g9"})
        code, said, wrote = self.run_it("--apply")
        self.assertEqual((code, wrote), (0, []), said)
        code, said, wrote = self.run_it()
        self.assertIn("Rien à changer", said)
        code, said, wrote = self.run_it("--check")
        self.assertEqual((code, wrote), (0, []), said)
        self.assertIn("la ligne est prête", said)

    def test_a_key_that_changed_is_noticed(self):
        self.run_it("--apply")
        with mock.patch.dict(SECRETS, phone="z" * 43), mock.patch.multiple(__name__, KEY="z" * 43, GATE=setup.derive("z" * 43, "gate"), SIP=setup.derive("z" * 43, "sip")):
            (self.folder / "phone").write_text(KEY)
            code, said, _ = self.run_it("--check")
            self.assertEqual(code, 1)
            self.assertIn("clé que l'agent envoie à notre serveur : à créer", said)
            self.assertIn("numéro chez ElevenLabs", said)

    def test_the_line_key_is_made_once_for_its_owner_only(self):
        (self.folder / "phone").unlink()
        made = setup.secrets.token_urlsafe
        with mock.patch.object(setup.secrets, "token_urlsafe", lambda n: KEY if n == 32 else made(n)):
            self.run_it("--apply")
        self.assertEqual((self.folder / "phone").read_text(), KEY + "\n")
        self.assertEqual((self.folder / "phone").stat().st_mode & 0o777, 0o600)
        (self.folder / "phone").write_text("too short")
        self.assertIn("43 caractères", self.run_it("--apply")[0])

    def test_check_fails_on_each_wrong_setting(self):
        self.run_it("--apply")
        line = setup.Line(mock.Mock(site=SITE, telnyx_key=self.folder / "telnyx", elevenlabs_key=self.folder / "elevenlabs"), KEY)
        world, told = self.world, ""

        def leaves(want, path=()):
            for key, value in want.items() if isinstance(want, dict) else enumerate(want):
                yield from leaves(value, (*path, key)) if value and isinstance(value, (dict, list)) and not isinstance(next(iter(value)), str) or isinstance(value, dict) else [(*path, key)]
        held = {"agent": (world.agents["g9"], line.agent("s9"))}
        held |= {name: (row, {key: row[key] for key in row if key not in ("id", *left)}) for name, row, *left in (
            ("profile", world.profiles["p9"], "name"), ("application", world.applications["a9"], "friendly_name"), ("voice", world.voice["n1"]),
            ("trunk", world.trunks["t9"], "phone_number_id", "phone_number", "provider", "label"))}
        del held["agent"][1]["name"]
        for name, (row, want) in held.items():
            for path in leaves(want):
                *way, last = path
                place = row
                for key in way:
                    place = place[key]
                kept, place[last] = place[last], "wrong"
                with self.subTest(name, path=path):
                    code, said, _ = self.run_it("--check")
                    self.assertEqual(code, 1)
                    self.assertIn("La ligne n'est PAS prête", said)
                told += said
                place[last] = kept
        for wrong, back, text in (
                ({"recharge": True}, {"recharge": False}, "recharge automatique"), ({"balance": "4.99"}, {"balance": "9"}, "solde est sous"), ({"media": {}}, {"media": world.media}, "message de secours"),
                ({"page": "<Response/>"}, {"page": world.page}, "page de secours"), ({"lost": {"phone-menu-all-1.mp3"}}, {"lost": set()}, "phone-menu-all-1.mp3"),
                ({"server": 404}, {"server": 200}, "ne répond pas à la clé"), ({"server": 409}, {"server": 200}, "team.phone.telnyx_key, sur le serveur"), ({"voices_lost": {setup.VOICES["InesNL"]}}, {"voices_lost": set()}, "InesNL")):
            vars(world).update(wrong)
            code, said, _ = self.run_it("--check")
            self.assertEqual(code, 1)
            self.assertIn(text, said)
            vars(world).update(back)
        world.numbers["n1"]["deletion_lock_enabled"] = False
        told += self.run_it("--check")[1]
        world.numbers["n1"]["deletion_lock_enabled"] = True
        world.agents["g9"]["conversation_config"]["asr"]["emotion_detection"] = True
        told += self.run_it("--check")[1]
        self.assertEqual([key for key, text in setup.SAID.items() if text not in told], [])
        for less in ({"number": None}, {"fallback": None}):
            self.assertEqual(self.run_it("--check", **less)[0], 1)

    def test_a_setting_changed_by_hand_is_mended(self):
        self.run_it("--apply")
        self.world.agents["g9"]["platform_settings"]["privacy"]["record_voice"] = True
        code, said, wrote = self.run_it("--apply")
        self.assertEqual(wrote, ["PATCH /v1/convai/agents/g9"])
        self.assertIn("agent : réglage corrigé", said)
        self.assertFalse(self.world.agents["g9"]["platform_settings"]["privacy"]["record_voice"])

    def test_a_number_not_active_yet_is_left_alone(self):
        self.world.numbers["n1"]["status"] = "requirement-info-pending"
        self.world.orders = [{"phone_number": NUMBER, "status": "pending", "requirements_status": "requirement-info-pending", "deadline": "2026-12-30T02:08:00Z",
                              "regulatory_requirements": [{"requirement_id": "r1", "status": "awaiting-value"}, {"requirement_id": "r2", "status": "approved"}]}]
        code, said, wrote = self.run_it("--apply")
        self.assertIn("échéance 2026-12-30 02:08 UTC", said)
        self.assertIn("à fournir : Document r1", said)
        self.assertNotIn("Document r2", said)
        self.assertFalse([path for path in wrote if "/v2/phone_numbers/" in path])
        self.assertEqual(self.run_it("--check")[0], 1)

    def test_what_is_not_the_lines_stops_it(self):
        def busy(world):
            world.numbers["n1"].update(connection_id="a0", connection_name="Other")

        def twice(world):
            world.profiles.update({name: {"id": name, "name": "support-line"} for name in ("p7", "p8")})

        def known(world):
            world.trunks["t1"] = {"phone_number_id": "t1", "phone_number": NUMBER, "label": "Other"}
        for change, text, untouched in ((busy, "sert déjà à « Other »", "/v2/phone_numbers"), (twice, "2 profils d'appel", "/v2/outbound"), (known, "sous le nom « Other »", "/v1/convai/phone")):
            with self.subTest(text):
                self.world = World()
                change(self.world)
                code, said, wrote = self.run_it("--apply")
                self.assertEqual(code, 2)
                self.assertIn(text, said)
                self.assertFalse([path for path in wrote if untouched in path])

    def test_a_refusal_is_shown_without_the_keys(self):
        self.world.telnyx = lambda *_: (401, "bad key tx-not-a-key")
        code, said, _ = self.run_it()
        self.assertEqual(code, 2)
        self.assertIn("401 bad key •••", said)

    def test_no_part_of_a_key_is_left_by_an_answer_cut_short(self):
        for key, supplier in ((SECRETS["telnyx"], "telnyx"), (KEY, "elevenlabs")):
            for before in range(600 - len(key), 601):       # the cut, in the middle of the key
                with mock.patch.object(self.world, supplier, lambda *_: (422, "." * before + key + "." * 99)):
                    code, said, _ = self.run_it()
                self.assertEqual((code, key[:4] in said), (2, False), (supplier, before))

    def test_a_key_file_with_more_than_the_key_is_refused_unseen(self):
        for name in ("telnyx", "elevenlabs"):
            for text in (f"# {name}, support line\n{SECRETS[name]}\n", f"\ufeff{SECRETS[name]}", f"key {SECRETS[name]}", ""):
                with self.subTest(name, text=text):
                    (self.folder / name).write_text(text, encoding="utf-8")
                    code, said, _ = self.run_it()
                    self.assertRegex(str(code), "doit contenir une clé, seule sur une ligne")
                    self.assertNotIn(SECRETS[name], str(code))
                    self.assertEqual(self.world.asked, [])
            (self.folder / name).write_text(SECRETS[name])

    def test_check_says_nothing_in_the_place_of_a_caller(self):
        self.run_it("--apply")
        self.assertEqual(self.run_it("--check")[0], 0)
        self.assertEqual(phone._heard(self.world.said["messages"]), [])     # what our server answers without touching the call under way
        self.assertEqual(self.world.said["telnyx_key"], "PUBLIC=")      # which it compares with its own (409)

    def test_the_recorded_messages(self):
        texts = json.loads((setup.HERE / "messages.json").read_text(encoding="utf-8"))
        self.assertEqual(set(setup.recordings()), {f"phone-{name}-all-1.mp3" for name in ("menu", "nokey", "busy", "closed")} | {
            f"phone-{name}-{lang}-1.mp3" for name in ("notice", "rights", "thanks", "nokey", "closed", "badcode", "notready", "nofile") for lang in ("fr", "nl", "en")})
        self.assertEqual({file.name for file in setup.VENDOR.glob("phone-*")}, set(setup.recordings()))
        for name in {*texts["all"], *texts["one"]}:
            self.assertEqual(set(texts[name]), {"fr", "nl", "en"})
        for lang in ("fr", "nl", "en"):     # 48 kbit/s: 6,000 bytes a second
            self.assertLess((setup.VENDOR / f"phone-notice-{lang}-1.mp3").stat().st_size, 13 * 6000)


class OnTheServer(unittest.TestCase):
    setUp, serve, api_command = test_team_wiring.ServeTests.setUp, test_team_wiring.ServeTests.serve, test_team_wiring.LauncherTests.api_command

    def test_the_recordings_are_served_as_sound_and_kept_for_good(self):
        caddy = (test_team_wiring.ROOT / "deploy/digitalocean/mesh.caddy").read_text(encoding="utf-8")
        versioned = re.compile(re.search(r"@vendor \{\s+path_regexp (\S+)", caddy)[1])
        self.assertEqual(set(PHONE), {f"vendor/{name}" for name in setup.recordings()})
        for path in PHONE:
            self.assertEqual(api.VENDOR_TYPES[api.VENDOR_FILE.fullmatch(path)[1]], "audio/mpeg")
            self.assertRegex("/" + path, versioned)

    def test_the_line_is_the_productions_only(self):
        self.assertNotIn("--support-phone", self.api_command("1"))
        self.assertIn("--support-phone", self.api_command("0"))

    def test_a_line_that_cannot_be_made_leaves_the_written_team_at_work(self):
        for broken in ({"meshinsight.team.phone": None}, {"meshinsight.team.phone": mock.Mock(Phone=mock.Mock(side_effect=IndexError("a heading")))}):      # absent, or changed under it
            with mock.patch.dict(sys.modules, broken):
                support, log = self.serve("--support-team", "--support-phone")
            self.assertRegex(log, "^Support telephone disabled: (ModuleNotFoundError|IndexError)")
            self.assertIsNone(support.team.phone)
            self.assertIs(support.team.book, support.store.book)


if __name__ == "__main__":
    unittest.main()
