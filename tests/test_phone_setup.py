"""deploy/phone/setup.py against a stand-in of ElevenLabs and our site: what it writes, what it leaves alone, what it refuses to call
ready. Then the line on the server: its flag, and a site that stays whole without it."""
import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

from deploy.phone import gateway, setup
from meshinsight.compute import community, service     # noqa: F401  before a test patches sys.modules: Python 3.10 would then patch stale ones
from meshinsight.team import phone
from tests import test_team_wiring

KEY, NUMBER, SITE, GATEWAY = "k" * 43, "+3220000000", "https://mesh.example", "192.0.2.7"
SECRETS = {"elevenlabs": "el-not-a-key", "phone": KEY}
SIP = "ZNRb_BVVTsv3quF4o7x2tkmYWmLfIh-S"


def merge(old, new):
    return {**old, **{key: merge(old.get(key) or {}, value) if isinstance(value, dict) else value for key, value in new.items()}}


class World:
    """The account, with things of the owner's that are not the line's, and our site."""

    def __init__(self):
        self.asked, self.server, self.voices_lost = [], 200, set()
        self.secrets, self.agents = {"s0": {"secret_id": "s0", "name": "support-line"}}, {"g0": {"agent_id": "g0", "name": "Other", "conversation_config": {}}}
        self.trunks = {"t0": {"phone_number_id": "t0", "phone_number": "+3230000000", "label": "Other"}}

    def others(self):
        return copy.deepcopy([self.secrets["s0"], self.agents["g0"], self.trunks["t0"]])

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
        if address.netloc == "mesh.example":
            self.said = json.loads(request.data)
            return (self.server if (address.path, request.headers["Authorization"]) == ("/api/v1/support/phone/v1/chat/completions", f"Bearer {KEY}") else 404), ""
        assert request.headers["Xi-api-key"] == "el-not-a-key"
        return self.elevenlabs(method, address.path.removeprefix("/v1/").removeprefix("convai/").split("/"), json.loads(request.data or b"{}"))

    def table(self, rows, method, path, body, made, key="id"):
        if method == "POST":
            rows[made] = {key: made, **body}
            return rows[made]
        if len(path) == 1:
            return list(rows.values())
        if method == "PATCH":
            rows[path[1]] = merge(rows[path[1]], body)
        return rows[path[1]]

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

    def run_it(self, *more):
        """(exit code, what was printed, [what was written at a supplier]); nothing printed ever holds a secret."""
        args = [word for name in SECRETS for word in (f"--{name}-key", str(self.folder / name))] + ["--site", SITE, "--number", NUMBER, "--gateway", GATEWAY, *more]
        self.world.asked, out = [], io.StringIO()
        with mock.patch.object(setup.urllib.request, "urlopen", self.world.urlopen), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = setup.main(args)
            except SystemExit as exc:
                code = exc.code
        said = out.getvalue()
        for secret in (*SECRETS.values(), SIP):
            self.assertNotIn(secret, said)
        self.assertEqual(self.world.others(), self.before, "something that is not the line's was changed")
        return code, said, [f"{method} {path}" for method, host, path in self.world.asked if method != "GET" and host.startswith("api.")]

    def test_the_password_is_that_of_the_gateway(self):
        self.assertEqual([script.derive(KEY, "sip") for script in (setup, gateway, phone)], [SIP] * 3)     # made with openssl
        self.assertEqual(gateway.derive(KEY, "sign"), phone.derive(KEY, "sign"))

    def test_alone_it_only_reads(self):
        (self.folder / "phone").unlink()
        code, said, wrote = self.run_it()
        self.assertEqual((code, wrote), (0, []))
        self.assertFalse((self.folder / "phone").exists())
        for thing in ("agent", "numéro chez ElevenLabs"):
            self.assertIn(f"✗ {thing} : à créer", said)
        self.assertIn("Rien n'a été changé", said)

    def test_apply_makes_the_line_once(self):
        code, said, wrote = self.run_it("--apply")
        self.assertEqual((code, len(wrote)), (0, 4), said)
        self.assertEqual(self.world.trunks["t9"]["assigned_agent"], {"agent_id": "g9"})
        self.assertEqual(self.world.trunks["t9"]["inbound_trunk"]["allowed_addresses"], [f"{GATEWAY}/32"])
        code, said, wrote = self.run_it("--apply")
        self.assertEqual((code, wrote), (0, []), said)
        code, said, wrote = self.run_it()
        self.assertIn("Rien à changer", said)
        code, said, wrote = self.run_it("--check")
        self.assertEqual((code, wrote), (0, []), said)
        self.assertIn("Tout est comme prévu", said)

    def test_the_ranges_of_a_provider_replace_one_address(self):
        self.run_it("--apply")
        code, said, wrote = self.run_it("--gateway", "192.0.2.0/24", "198.51.100.0/24", "--apply")
        self.assertEqual((code, wrote), (0, ["PATCH /v1/convai/phone-numbers/t9"]), said)
        self.assertEqual(self.world.trunks["t9"]["inbound_trunk"]["allowed_addresses"], ["192.0.2.0/24", "198.51.100.0/24"])

    def test_a_key_that_changed_is_noticed(self):
        self.run_it("--apply")
        with mock.patch.dict(SECRETS, phone="z" * 43), mock.patch.multiple(__name__, KEY="z" * 43, SIP=setup.derive("z" * 43, "sip")):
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
        line = setup.Line(mock.Mock(site=SITE, elevenlabs_key=self.folder / "elevenlabs"), KEY)
        world, told = self.world, ""

        def leaves(want, path=()):
            for key, value in want.items() if isinstance(want, dict) else enumerate(want):
                yield from leaves(value, (*path, key)) if value and isinstance(value, (dict, list)) and not isinstance(next(iter(value)), str) or isinstance(value, dict) else [(*path, key)]
        held = {"agent": (world.agents["g9"], line.agent("s9"))}
        trunk = world.trunks["t9"]
        held["trunk"] = trunk, {key: trunk[key] for key in trunk if key not in ("phone_number_id", "phone_number", "provider", "label")}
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
                ({"server": 404}, {"server": 200}, "ne répond pas à la clé"), ({"voices_lost": {setup.VOICES["InesNL"]}}, {"voices_lost": set()}, "InesNL")):
            vars(world).update(wrong)
            code, said, _ = self.run_it("--check")
            self.assertEqual(code, 1)
            self.assertIn(text, said)
            vars(world).update(back)
        world.agents["g9"]["conversation_config"]["asr"]["emotion_detection"] = True
        told += self.run_it("--check")[1]
        self.assertEqual([key for key, text in setup.SAID.items() if text not in told], [])
        for wrong in (("--number", "021234567"), ("--gateway", "mesh.example"), ("--gateway", "192.0.2.7/24"), ("--site", "http://mesh.example")):
            self.assertEqual(self.run_it("--check", *wrong)[0], 2)

    def test_a_setting_changed_by_hand_is_mended(self):
        self.run_it("--apply")
        self.world.agents["g9"]["platform_settings"]["privacy"]["record_voice"] = True
        code, said, wrote = self.run_it("--apply")
        self.assertEqual(wrote, ["PATCH /v1/convai/agents/g9"])
        self.assertIn("agent : réglage corrigé", said)
        self.assertFalse(self.world.agents["g9"]["platform_settings"]["privacy"]["record_voice"])

    def test_what_is_not_the_lines_stops_it(self):
        def twice(world):
            world.agents.update({name: {"agent_id": name, "name": "support-line"} for name in ("g7", "g8")})

        def known(world):
            world.trunks["t1"] = {"phone_number_id": "t1", "phone_number": NUMBER, "label": "Other"}
        for change, text, untouched in ((twice, "2 agents s'appellent", "/v1/convai/agents"), (known, "sous le nom « Other »", "/v1/convai/phone")):
            with self.subTest(text):
                self.world = World()
                change(self.world)
                code, said, wrote = self.run_it("--apply")
                self.assertEqual(code, 2)
                self.assertIn(text, said)
                self.assertFalse([path for path in wrote if untouched in path])

    def test_a_refusal_is_shown_without_the_keys(self):
        self.world.elevenlabs = lambda *_: (401, "bad key el-not-a-key")
        code, said, _ = self.run_it()
        self.assertEqual(code, 2)
        self.assertIn("401 bad key •••", said)

    def test_no_part_of_a_key_is_left_by_an_answer_cut_short(self):
        for key, supplier in ((SECRETS["elevenlabs"], "elevenlabs"), (KEY, "elevenlabs")):
            for before in range(600 - len(key), 601):       # the cut, in the middle of the key
                with mock.patch.object(self.world, supplier, lambda *_: (422, "." * before + key + "." * 99)):
                    code, said, _ = self.run_it()
                self.assertEqual((code, key[:4] in said), (2, False), (supplier, before))

    def test_a_key_file_with_more_than_the_key_is_refused_unseen(self):
        for text in (f"# support line\n{SECRETS['elevenlabs']}\n", f"\ufeff{SECRETS['elevenlabs']}", f"key {SECRETS['elevenlabs']}", ""):
            with self.subTest(text=text):
                (self.folder / "elevenlabs").write_text(text, encoding="utf-8")
                code, said, _ = self.run_it()
                self.assertRegex(str(code), "doit contenir une clé, seule sur une ligne")
                self.assertNotIn(SECRETS["elevenlabs"], str(code))
                self.assertEqual(self.world.asked, [])

    def test_check_says_nothing_in_the_place_of_a_caller(self):
        self.run_it("--apply")
        self.assertEqual(self.run_it("--check")[0], 0)
        self.assertEqual(phone._heard(self.world.said["messages"]), [])     # what our server answers without touching the call under way

    def test_the_recorded_messages(self):
        texts = json.loads((setup.HERE / "messages.json").read_text(encoding="utf-8"))
        version = texts["version"]
        self.assertEqual(set(setup.recordings()), {f"phone-{name}-all-{version}.mp3" for name in ("menu", "nokey", "busy", "closed")} | {
            f"phone-{name}-{lang}-{version}.mp3" for name in ("notice", "rights", "thanks", "nokey", "closed", "badcode", "notready", "nofile") for lang in ("fr", "nl", "en")})
        self.assertEqual({file.name for file in setup.SOUNDS.glob("*")}, set(setup.recordings()))
        for name in {*texts["all"], *texts["one"]}:
            self.assertEqual(set(texts[name]), {"fr", "nl", "en"})
        for lang in ("fr", "nl", "en"):     # 48 kbit/s: 6,000 bytes a second
            self.assertLess((setup.SOUNDS / f"phone-notice-{lang}-{version}.mp3").stat().st_size, 13 * 6000)


class OnTheServer(unittest.TestCase):
    setUp, serve, api_command = test_team_wiring.ServeTests.setUp, test_team_wiring.ServeTests.serve, test_team_wiring.LauncherTests.api_command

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
