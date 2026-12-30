"""The gateway of the telephone line: between the OVH line, our site and ElevenLabs (README.md, in French).

``gateway.py start`` writes Asterisk's settings from the two secrets and becomes Asterisk, which stays registered at OVH. For each call,
Asterisk runs this file again (AGI, on stdin and stdout): it asks the site what to do (meshinsight/team/phone.py: Phone._gate), does it,
and tells it the key that was pressed. The site decides everything. This file keeps nothing and prints no word, key nor number of a call:
the site gets a keyed fingerprint of the caller's number, ElevenLabs the number of the line.
"""
from __future__ import annotations

import base64
import hmac
import os
import re
import secrets
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
SOUNDS, CONF, RUN = Path("/opt/phone/sounds"), HERE / "asterisk", Path("/run/asterisk")
KEYS = Path(os.environ.get("PHONE_KEYS", "/run/keys"))
SITE = os.environ.get("PHONE_SITE", "https://bemeshlink.app").rstrip("/")
VOICES = Path("/opt/phone/voices")


def derive(bearer, label):
    """As meshinsight/team/phone.py: "gate" signs what we ask the site, "sip" is our password at ElevenLabs."""
    return base64.urlsafe_b64encode(hmac.digest(bearer.encode(), label.encode(), "sha256")).decode()[:32]


def secret(name):
    return (KEYS / name).read_text(encoding="utf-8").strip()


def fingerprint(number, key):
    """Of a caller's number, whatever way OVH writes it (0470…, 0032470…, +32470…); empty when it is hidden."""
    number = re.sub(r"[\s().-]", "", number)
    number = re.sub(r"^0(?!0)", "0032", number)
    number = re.sub(r"^(?:00|\+)?", "+", number, count=1)
    return hmac.new(key.encode(), f"caller|{number}".encode(), "sha256").hexdigest() if re.fullmatch(r"\+[1-9]\d{7,14}", number) else ""


class HungUp(Exception):
    """The caller is gone."""


class Call:
    def __init__(self, asterisk, answers, key):
        """``asterisk``, ``answers``: what we write to it and read from it. ``key``: that of the signature."""
        self.asterisk, self.answers, self.key = asterisk, answers, key
        about = {}
        while line := answers.readline().strip():
            name, _, value = line.partition(": ")
            about[name] = value
        hidden = about.get("agi_arg_1", "none") not in ("", "none")       # the header Privacy of the call (asterisk/extensions.conf): the number may be there all the same
        self.about = {"CallSid": secrets.token_hex(16), "Caller": "" if hidden else fingerprint(about.get("agi_callerid", ""), key)}
        self.picked_up = self.talked = False

    # --- Asterisk ---

    def do(self, command):
        """The result of a command of AGI."""
        self.asterisk.write(command + "\n")
        self.asterisk.flush()
        line = self.answers.readline()
        while line.startswith("HANGUP"):
            line = self.answers.readline()
        found = re.match(r"200 result=(-?\d+)", line)
        if not line or line.startswith("511") or found and found[1] == "-1":
            raise HungUp
        if not found:
            raise RuntimeError("Asterisk refused a command")
        return int(found[1])

    def wait(self, ms):
        """The key pressed within that time, or ""."""
        pressed = self.do(f"WAIT FOR DIGIT {ms}")
        return chr(pressed) if pressed else ""

    def hear(self, node, keys=""):
        """Play a recording, or read a text aloud. Returns the one of ``keys`` that cut it short, or ""."""
        if node.tag == "Say":
            file = self.read_aloud(node.text, node.get("language"))
        else:
            file = SOUNDS / f"{node.text}.wav"
            if not re.fullmatch(r"[\w-]+", node.text) or not file.is_file():       # another version of the messages: nobody accepts a notice that they did not hear
                raise FileNotFoundError("a recording that this image does not have")
        try:
            pressed = self.do(f'STREAM FILE {file.with_suffix("")} "{keys}"')
        finally:
            if node.tag == "Say":
                file.unlink()
        return chr(pressed) if pressed else ""

    def read_aloud(self, text, lang):
        raise NotImplementedError

    def gather(self, node):
        """The keys typed during or after what is played, up to #, a silence or the number asked for."""
        valid, most, typed, key = node.get("validDigits"), int(node.get("numDigits", 0)), "", ""
        for played in node:
            if key := self.hear(played, valid + "#"):
                break
        while key := key or self.wait(1000 * int(node.get("timeout"))):
            if key == "#":
                break
            typed += key if key in valid else ""
            if len(typed) == most:
                break
            key = ""
        return typed

    def dial(self, node):
        """Hand the caller to ElevenLabs, until one of them hangs up or the time is over (S). It is shown our own number."""
        number = node.text
        if not re.fullmatch(r"\+\d{8,15}", number):
            raise ValueError("not a number")
        self.do(f'SET VARIABLE CALLERID(all) "{number}"')
        self.do(f'EXEC Dial "PJSIP/{number}@elevenlabs,{int(node.get("timeout"))},grS({int(node.get("timeLimit"))})"')
        self.asterisk.write("GET VARIABLE DIALSTATUS\n")
        self.asterisk.flush()
        self.talked = "(ANSWER)" in self.answers.readline()
        return "completed" if self.talked else "failed"

    # --- the site ---

    def ask(self, timeout=10, **more):
        """What the site wants done, as XML."""
        body, now = urllib.parse.urlencode({**self.about, **more}).encode(), str(int(time.time()))
        sign = hmac.new(self.key.encode(), f"{now}|".encode() + body, "sha256").hexdigest()
        request = urllib.request.Request(f"{SITE}/api/v1/support/phone/call", body, {"X-Line-Time": now, "X-Line-Signature": sign, "User-Agent": "phone-gateway/1"})
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return ElementTree.fromstring(answer.read(65536))

    def obey(self, answer):
        """Do what the site said, in order. Returns what to tell it next, or None when the call is over."""
        if answer.find("Reject") is not None:
            self.do("EXEC Hangup 21")       # not picked up
            return None
        if not self.picked_up:
            self.do("ANSWER")
            self.picked_up = True
            self.wait(400)          # until the sound flows
        while self.wait(1):         # a key counts only for what has begun to play: the notice is accepted by whoever could hear it
            pass
        for node in answer:
            if node.tag == "Hangup":
                return None
            if node.tag == "Dial":
                return {"At": node.get("action"), "DialCallStatus": self.dial(node)}
            if node.tag != "Gather":
                self.hear(node)
            elif typed := self.gather(node):
                return {"At": node.get("action"), "Digits": typed}
        return None

    def run(self):
        try:
            step = {}
            while step is not None:
                step = self.obey(self.ask(**step))
        except HungUp:
            pass
        except Exception as exc:        # the site restarts, or we lack something: never a silence
            print(f"Telephone gateway: {type(exc).__name__}", file=sys.stderr, flush=True)
            try:
                if not self.talked:
                    if not self.picked_up:
                        self.do("ANSWER")
                        self.wait(400)
                    self.do(f'STREAM FILE {closed().with_suffix("")} ""')
            except HungUp:
                pass
        finally:
            try:
                self.ask(CallStatus="completed")
            except Exception as exc:        # the site ends the calls whose end never came (Phone.sweep)
                print(f"Telephone gateway: the end of a call was not told: {type(exc).__name__}", file=sys.stderr, flush=True)


def closed():
    return max(SOUNDS.glob("phone-closed-all-*.wav"))
