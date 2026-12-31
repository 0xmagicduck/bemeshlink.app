"""deploy/phone/gateway.py: a scripted Asterisk on one side, the real site of test_team_phone.py on the other. No network, no call."""
import contextlib
import io
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from deploy.phone import gateway, setup
from meshinsight.team import phone
from tests.test_team_phone import CALLER, KEY, NUMBER, Line

OVH = "0032470000001"       # CALLER, as OVH writes it


class Asterisk:
    """Answers the commands of AGI. ``keys``: {recording: the keys that its listener types while they hear it}; "gone" hangs up."""

    def __init__(self, keys=None, number=OVH, dial="ANSWER", early="", privacy=""):
        self.keys, self.dial, self.queue, self.gone = dict(keys or {}), dial, list(early), False
        self.about, self.did, self.heard, self.out = [f"agi_callerid: {number}\n", f"agi_arg_2: {privacy}\n", "\n"], [], [], []

    def readline(self):
        return self.about.pop(0) if self.about else self.out.pop(0) if self.out else ""

    def flush(self):
        pass

    def write(self, line):
        self.did.append(line.strip())
        self.out.append(self.answer(line.strip()) + "\n")

    def answer(self, command):
        if self.gone:
            return "511 Command Not Permitted on a dead channel or intercept routine"
        if found := re.fullmatch(r'STREAM FILE (\S+) "(.*)"', command):
            name = Path(found[1]).name
            self.heard.append(name)
            typed = self.keys.pop(re.sub(r"-\d+$", "", name.removeprefix("phone-")), "")
            if typed == "gone":
                self.gone = True
                return "200 result=-1 endpos=800"
            self.queue += typed
            if found[2]:
                while self.queue:
                    if (key := self.queue.pop(0)) in found[2]:
                        return f"200 result={ord(key)} endpos=800"
            return "200 result=0 endpos=8000"
        if command.startswith("WAIT FOR DIGIT"):
            return f"200 result={ord(self.queue.pop(0)) if self.queue else 0}"
        if command.startswith("GET VARIABLE"):
            return f"200 result=1 ({self.dial if isinstance(self.dial, str) else self.dial.pop(0)})"
        return "200 result=0"


class GatewayTests(Line):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.sounds = Path(folder.name)
        for name in setup.recordings():
            (self.sounds / name).with_suffix(".wav").touch()
        for change in (mock.patch.object(gateway, "SOUNDS", self.sounds), mock.patch.object(gateway, "SITE", f"http://127.0.0.1:{self.server.server_address[1]}")):
            change.start()
            self.addCleanup(change.stop)

    def call(self, keys=None, **more):
        """A call from its first ring to its end: the Asterisk that carried it."""
        asterisk, said = Asterisk(keys, **more), io.StringIO()
        with contextlib.redirect_stderr(said):
            gateway.Call(asterisk, asterisk, gateway.derive(KEY, "sign")).run()
        self.said = "".join(line for line in said.getvalue().splitlines(True) if '"POST /api/' not in line)       # the site of the test is in this process
        return asterisk

    def heard(self, asterisk):
        return [re.sub(r"^phone-|-\d+$", "", name) for name in asterisk.heard]

    def ended(self):
        """The one call of the site is over, and nothing is waiting."""
        row, = self.rows("SELECT state, consent FROM calls")
        self.assertEqual(row[0], "done")
        return row[1]

    def test_from_the_menu_to_elevenlabs(self):
        self.line()
        asterisk = self.call({"menu-all": "2", "notice-nl": "1"})
        self.assertEqual(self.heard(asterisk), ["menu-all", "notice-nl", "thanks-nl"])
        self.assertIn(f'EXEC Dial "PJSIP/{NUMBER}@elevenlabs,20,grS(360)b(hello^s^1)"', asterisk.did)
        self.assertIn(f'SET VARIABLE __HELLO "{phone.WELCOME}"', asterisk.did)
        self.assertEqual(asterisk.did[0], "ANSWER")
        self.assertTrue(self.ended())
        self.assertNotIn(CALLER[4:], " ".join(asterisk.did) + self.said + self.log.getvalue())
        self.assertEqual(self.said, "")

    def test_a_key_typed_before_the_notice_is_no_consent(self):
        self.line()
        for more in ({"keys": {"menu-all": "2#1"}}, {"keys": {"menu-all": "2#"}, "early": "1"}):
            self.set("DELETE FROM calls")
            asterisk = self.call(**more)
            self.assertEqual(self.heard(asterisk), ["menu-all", "notice-nl", "notice-nl", "nokey-nl"])
            self.assertIsNone(self.ended())

    def test_the_keys_of_a_code(self):
        self.line()
        asterisk = self.call({"menu-all": "12*34 56#".replace(" ", "")})        # a star is not a digit
        self.assertEqual(self.heard(asterisk)[:4], ["menu-all", "badcode-fr", "badcode-nl", "badcode-en"])

    def test_whoever_hangs_up_is_forgotten_at_once(self):
        self.line()
        for keys, heard in (({"menu-all": "gone"}, 1), ({"menu-all": "1", "notice-fr": "gone"}, 2), ({"menu-all": "1", "notice-fr": "1", "thanks-fr": "gone"}, 3)):
            self.set("DELETE FROM calls")
            self.assertEqual(len(self.call(keys).heard), heard)
            self.ended()
            self.assertEqual(self.said, "")

    def test_a_caller_who_called_too_often_is_not_picked_up(self):
        self.line(daily_calls=1)
        self.call({"menu-all": "1"})
        asterisk = self.call()
        self.assertEqual((asterisk.did, asterisk.heard), (["EXEC Hangup 21"], []))

    def test_the_owner_is_called_at_the_number_of_the_gateway_only(self):
        """Then, as they did not take it, ElevenLabs again, with the words of the site."""
        self.line(person="0-24")
        ask, steps = gateway.Call.ask, []

        def asked(call, **more):
            if more.get("At") == "end" and "end" not in steps:       # the caller asked for a person during that conversation
                self.set("UPDATE calls SET words='{\"person\": true}'")
            steps.append(more.get("At"))
            return ask(call, **more)
        for number, dials in (("+3220000001", 3), ("", 2)):
            self.set("DELETE FROM calls")
            steps.clear()
            with mock.patch.object(gateway, "PERSON", number), mock.patch.object(gateway.Call, "ask", asked):
                asterisk = self.call({"menu-all": "1", "notice-fr": "1"}, dial=["ANSWER", "BUSY", "ANSWER"][:: 1 if number else 2])
            did = [line for line in asterisk.did if "Dial" in line]
            self.assertEqual(len(did), dials)
            self.assertEqual([line for line in did if "@person" in line], ['EXEC Dial "PJSIP/003220000001@person,25,grS(1800)U(person)"'] if number else [])
            self.assertIn(phone.PERSON["fr"], " ".join(asterisk.did))
            self.assertEqual(steps[-3:], ["person", "end", None])
            self.assertNotIn(CALLER[4:], " ".join(asterisk.did))
            self.ended()

    def test_elevenlabs_does_not_pick_up(self):
        self.line()
        self.assertEqual(self.heard(self.call({"menu-all": "1", "notice-fr": "1"}, dial="CHANUNAVAIL"))[-1], "closed-fr")

    def test_a_site_that_is_away_is_told_to_the_caller(self):
        self.line()
        ask, asked = gateway.Call.ask, []

        def away(call, **more):
            asked.append(more)
            if len(asked) == turn:
                raise OSError("connection refused, for 0470 00 00 01")
            return ask(call, **more)
        for turn, heard in ((1, ["closed-all"]), (2, ["menu-all", "closed-all"])):
            asked.clear()
            with mock.patch.object(gateway.Call, "ask", away):
                asterisk = self.call({"menu-all": "1"})
            self.assertEqual((self.heard(asterisk), asterisk.did.count("ANSWER")), (heard, 1))
            self.assertEqual(self.said, "Telephone gateway: OSError\n")

    def test_a_site_that_is_away_after_a_conversation_is_asked_once_more(self):
        ask = gateway.Call.ask
        for times, heard in ((1, []), (2, ["closed-all"])):        # they may have been told to hold: never a silence
            self.line()
            self.set("DELETE FROM calls")
            left = [None] * times

            def away(call, left=left, **more):
                if more.get("At") == "end" and left:
                    left.pop()
                    raise OSError("connection refused")
                return ask(call, **more)
            with mock.patch.object(gateway.Call, "ask", away), mock.patch.object(gateway.time, "sleep"):
                asterisk = self.call({"menu-all": "1", "notice-fr": "1"})
            self.assertEqual(self.heard(asterisk), ["menu-all", "notice-fr", "thanks-fr", *heard])
            self.assertTrue(self.ended())

    def test_messages_of_another_version_close_the_line(self):
        self.line()
        (self.sounds / f"phone-notice-fr-{phone.NOTICE}.wav").unlink()
        asterisk = self.call({"menu-all": "1", "closed-all": "1"})
        self.assertEqual(self.heard(asterisk), ["menu-all", "closed-all"])
        self.assertIsNone(self.ended())

    def test_an_answer_is_read_aloud_sentence_by_sentence_and_not_kept(self):
        self.line()
        made, spoken = [], []

        def read(call, text, lang):
            spoken.append((lang, text))
            for n in range(3):
                self.assertFalse([file for file in made if file.exists()])       # one is heard before the next is made: no long silence
                made.append(self.sounds / f"spoken{n}.wav")
                made[-1].touch()
                yield made[-1]
        answer = phone._tag("Gather", phone._speak("L’antenne & le câble.", "fr"), action="erase", timeout=1, validDigits="9") + phone.HANG_UP
        with mock.patch.object(gateway.Call, "read_aloud", read), mock.patch.object(phone.Phone, "_read_out", lambda *_: answer):
            for keys, heard in (({}, 3), ({"spoken1": "#"}, 2)):        # a key cuts the rest short
                made.clear()
                asterisk = self.call({"menu-all": "1234567890#", **keys})
                self.assertEqual(asterisk.heard, [f"phone-menu-all-{phone.NOTICE}", *(f"spoken{n}" for n in range(heard))])
                self.assertFalse([file for file in made if file.exists()])
        self.assertEqual(spoken, [("fr", "L’antenne & le câble.")] * 2)

    def test_whoever_hides_their_number_is_nobody(self):
        self.line()
        for more in ({}, {"privacy": "none"}, {"privacy": "id"}, {"privacy": "user;id"}, {"number": "anonymous"}):
            self.call(**more)
        self.assertEqual([len({client for client, in self.rows(f"SELECT client FROM calls ORDER BY at LIMIT {n} OFFSET {start}")}) for n, start in ((2, 0), (3, 2), (5, 0))], [1, 1, 2])

    def test_one_number_has_one_fingerprint(self):
        same = {gateway.fingerprint(number, "k") for number in (OVH, CALLER, "0470000001", "32470000001", "0470 00 00 01")}
        self.assertEqual(len(same), 1)
        self.assertRegex(same.pop(), "^[0-9a-f]{64}$")
        self.assertNotEqual(gateway.fingerprint(OVH, "k"), gateway.fingerprint(OVH, "l"))
        self.assertNotEqual(gateway.fingerprint("0033612345678", "k"), gateway.fingerprint(OVH, "k"))
        for hidden in ("", "anonymous", "Anonymous", "unknown", "Restricted", "0", "112"):
            self.assertEqual(gateway.fingerprint(hidden, "k"), "", hidden)


class StartTests(unittest.TestCase):
    """The pjsip.conf that Asterisk reads, and what surrounds it."""
    LINE = {"PHONE_USER": "003220000000", "PHONE_DOMAIN": "sip.test", "PHONE_ADDRESS": "192.0.2.1"}

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.keys = Path(folder.name)
        (self.keys / "phone.key").write_text(KEY + "\n")
        change = mock.patch.object(gateway, "KEYS", self.keys)
        change.start()
        self.addCleanup(change.stop)

    def conf(self, password, seen="", **line):
        (self.keys / "line.password").write_text(password + "\n")
        with mock.patch.dict("os.environ", {**self.LINE, **line}):
            return gateway.pjsip(seen)

    def test_a_password_is_whole_whatever_it_holds(self):
        """As Asterisk reads a line: "=>" before a value that may begin with ">", and a comment from any ";" that has no backslash."""
        for password in ("abc", "a;b", ";--a", ">a=b#c", "{user}", "a\\;b\\"):
            line = re.search(r"(?m)^password => (.*)$", self.conf(password))[1]
            self.assertEqual(re.sub(r"\\;", ";", re.split(r"(?<!\\);", line)[0]), password)
        said = self.conf("abc")
        self.assertIn(f"password => {phone.derive(KEY, 'sip')}\n", said)
        self.assertNotRegex(re.sub(r"(?m)^;.*", "", said), r"[{}]")
        self.assertIn("client_uri = sip:003220000000@sip.test\n", said)

    def test_the_line_of_the_owner_is_there_only_with_its_number(self):
        self.assertNotIn("[person]", self.conf("abc"))
        with mock.patch.object(gateway, "PERSON", "+3220000001"):
            with self.assertRaises(Exception):
                self.conf("abc")            # its password is missing
            (self.keys / "person.password").write_text("x;y\n")
            said = self.conf("abc")
        self.assertIn("username = 003220000001\npassword => x\\;y\n", said)
        self.assertEqual(said.count("type = registration"), 1)
        self.assertNotRegex(re.sub(r"(?m)^;.*", "", said), r"[{}]")

    def test_behind_a_box_elevenlabs_is_told_the_public_address(self):
        """Asterisk binds the machine's own address; the sound of ElevenLabs is sent to the one it is told."""
        for seen, told in (("198.51.100.7", "198.51.100.7"), ("", "192.0.2.1")):
            said = self.conf("abc", seen)
            self.assertEqual(re.findall(r"(?m)^bind = (.*)$", said), ["192.0.2.1:5060", "192.0.2.1:5061"])
            self.assertEqual(re.findall(r"(?m)^external_signaling_address = (.*)$", said), [told])
            self.assertEqual(re.findall(r"(?m)^media_address = (.*)$", said), ["192.0.2.1", told])

    def test_only_an_ipv4_address_is_taken_from_the_site(self):
        for answer, seen in ((b"fl=1\nip=198.51.100.7\nts=2\n", "198.51.100.7"), (b"ip=2001:db8::1\n", ""), (b"ip=1.2.3.4;x\n", ""), (b"<html>", ""), (b"\xff", ""), (OSError(), "")):
            with mock.patch("http.client.HTTPSConnection") as edge:
                edge.return_value.getresponse.return_value.read.side_effect = [answer]
                self.assertEqual(gateway.public(), seen)

    def test_an_address_that_changed_starts_the_gateway_again(self):
        """Not for an answer that is missing, nor for one that is not confirmed at once."""
        answers = ["old", "", "new", "old", "new", "", "new", "new"]
        with mock.patch.object(gateway, "public", lambda: answers.pop(0)), mock.patch("time.sleep") as slept, mock.patch("subprocess.run") as run, contextlib.redirect_stderr(io.StringIO()) as said:
            gateway.watch("old")
        self.assertEqual((answers, slept.call_count), ([], 4))
        run.assert_called_once_with(["asterisk", "-rx", "core stop when convenient"], check=True)
        self.assertNotIn("new", said.getvalue())

    def test_what_is_missing_is_said_without_a_secret(self):
        for password, line in (("abc", {"PHONE_USER": ""}), ("s3cret word", {}), ("s3cret\nmax_retries = 1", {})):
            with self.assertRaises(SystemExit) as end:
                self.conf(password, **line)
            self.assertNotIn("s3cret", str(end.exception))

    def test_the_header_of_a_caller_never_starts_a_gateway(self):
        """Asterisk gives the script what the caller sent: it comes after a word of ours."""
        plan = (gateway.CONF / "extensions.conf").read_text()
        self.assertIn("AGI(gateway.py,call,${PJSIP_HEADER(read,Privacy)})", plan)

    def test_the_log_has_no_level_that_names_a_caller(self):
        self.assertEqual(re.findall(r"(?m)^console => (.*)$", (gateway.CONF / "logger.conf").read_text()), ["warning,error"])


if __name__ == "__main__":
    unittest.main()
