#!/usr/bin/python3
"""The gateway of the telephone line: between the OVH line, our site and ElevenLabs (README.md, in French).

``gateway.py start`` writes Asterisk's pjsip.conf from the two secrets and becomes Asterisk, which stays registered at OVH; beside it,
``gateway.py watch`` starts it again when the public address of the machine has changed. For each call,
Asterisk runs ``gateway.py call`` (AGI, on stdin and stdout; asterisk/extensions.conf): it asks the site what to do (meshinsight/team/phone.py: Phone._gate), does it,
and tells it the key that was pressed. The site decides everything. This file keeps nothing and prints no word, key nor number of a call:
the site gets a keyed fingerprint of the caller's number, ElevenLabs the number of the line.
"""
from __future__ import annotations

import base64
import hmac
import http.client
import ipaddress
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from functools import cache
from pathlib import Path
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
SOUNDS, CONF, RUN = Path("/opt/phone/sounds"), HERE / "asterisk", Path("/run/asterisk")
KEYS = Path(os.environ.get("PHONE_KEYS", "/run/keys"))
PERSON = os.environ.get("PHONE_PERSON", "")         # the only number we ever call through OVH, a line of the owner: the site says when, never which
SCREEN = "Appel de la ligne d'aide, tapez 1 pour le prendre."          # to whoever picks up there, before the caller: a voicemail types nothing
SITE = os.environ.get("PHONE_SITE", "https://bemeshlink.app").rstrip("/")
VOICES, PACE = Path("/opt/phone/voices"), {"fr": 1, "nl": 1.15, "en": 1}      # the Flemish voice speaks too fast for a telephone


def derive(bearer, label):
    """As meshinsight/team/phone.py: "sign" signs what we ask the site, "sip" is our password at ElevenLabs."""
    return base64.urlsafe_b64encode(hmac.digest(bearer.encode(), label.encode(), "sha256")).decode()[:32]


def secret(name):
    return (KEYS / name).read_text(encoding="utf-8").strip()


def fingerprint(number, key):
    """Of a caller's number, whatever way OVH writes it (0470…, 0032470…, +32470…); empty when it is hidden."""
    number = re.sub(r"[\s().-]", "", number)
    number = re.sub(r"^0(?!0)", "0032", number)
    number = re.sub(r"^(?:00|\+)?", "+", number, count=1)
    return hmac.new(key.encode(), f"caller|{number}".encode(), "sha256").hexdigest() if re.fullmatch(r"\+[1-9]\d{7,14}", number) else ""


@cache
def voice(lang):
    """PiperVoice.load, but with one thread: ONNX takes one per core of the machine, which fight for the two that line.sh allows."""
    from onnxruntime import InferenceSession, SessionOptions       # in the image only, and slow to load
    from piper_tts import PiperConfig, PiperVoice
    options, model = SessionOptions(), VOICES / f"{lang}.onnx"
    options.intra_op_num_threads = 1
    return PiperVoice(InferenceSession(str(model), options, providers=["CPUExecutionProvider"]), PiperConfig.from_dict(json.loads(Path(f"{model}.json").read_text(encoding="utf-8"))))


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
        hidden = about.get("agi_arg_2", "none") not in ("", "none")       # the header Privacy of the call (asterisk/extensions.conf): the number may be there all the same
        self.about = {"CallSid": secrets.token_hex(16), "Caller": "" if hidden else fingerprint(about.get("agi_callerid", ""), key)}
        self.picked_up = False

    # --- Asterisk ---

    def tell(self, command):
        """What Asterisk answers to a command of AGI."""
        try:
            self.asterisk.write(command + "\n")
            self.asterisk.flush()
            line = self.answers.readline()
            while line.startswith("HANGUP"):
                line = self.answers.readline()
        except OSError:
            raise HungUp from None
        return line

    def do(self, command):
        """The result of a command, as a number."""
        line = self.tell(command)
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
            for file in self.read_aloud(node.text, node.get("language")):
                try:
                    if key := self.play(file, keys):
                        return key
                finally:
                    file.unlink()
            return ""
        file = SOUNDS / f"{node.text}.wav"
        if not re.fullmatch(r"[\w-]+", node.text) or not file.is_file():       # another version of the messages: nobody accepts a notice that they did not hear
            raise FileNotFoundError("a recording that this image does not have")
        return self.play(file, keys)

    def play(self, file, keys):
        pressed = self.do(f'STREAM FILE {file.with_suffix("")} "{keys}"')
        return chr(pressed) if pressed else ""

    @staticmethod
    def read_aloud(text, lang):
        """A text as files of sound, one for each sentence as soon as it is ready, by a voice that runs here: these words go to no other company."""
        from piper_tts import SynthesisConfig
        speaker = voice(lang)
        rate = speaker.config.sample_rate
        for said in speaker.synthesize(re.sub(r"[][]", "", text), SynthesisConfig(length_scale=PACE[lang], volume=0.75)):
            file = RUN / f"{secrets.token_hex(8)}.wav"
            subprocess.run(["sox", *f"-t raw -r {rate} -e signed -b 16 -c 1 - -r 8000".split(), str(file), "highpass", "200"], input=said.audio_int16_bytes + bytes(rate // 4 * 2), check=True)
            yield file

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
        """Hand the caller to ElevenLabs, or to the owner (``to``), until one of them hangs up or the time is over (S). Both are shown our own number."""
        number, person, hello = node.text, node.get("to") == "person", node.get("hello", "")
        if not re.fullmatch(r"\+\d{8,15}", number) or not re.fullmatch(r'[^"\\\x00-\x1f]*', hello):
            raise ValueError("not a number, or not a greeting")
        if person and not re.fullmatch(r"\+\d{8,15}", PERSON):
            return "failed"
        self.do(f'SET VARIABLE CALLERID(all) "{number}"')
        self.do(f'SET VARIABLE __HELLO "{hello}"')       # "__": the channel that Dial makes has it too
        target, more = (f"00{PERSON[1:]}@person", "U(person)") if person else (f"{number}@elevenlabs", "b(hello^s^1)")         # asterisk/extensions.conf
        self.do(f'EXEC Dial "PJSIP/{target},{int(node.get("timeout"))},grS({int(node.get("timeLimit"))}){more}"')
        return "completed" if "(ANSWER)" in self.tell("GET VARIABLE DIALSTATUS") else "failed"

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
                try:
                    answer = self.ask(**step)
                except OSError:
                    if "DialCallStatus" not in step:
                        raise
                    time.sleep(2)       # they may have been told to hold: once more, the site answers the same
                    answer = self.ask(**step)
                step = self.obey(answer)
        except HungUp:
            pass
        except Exception as exc:        # the site restarts, or we lack something: never a silence
            print(f"Telephone gateway: {type(exc).__name__}", file=sys.stderr, flush=True)
            try:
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


def public():
    """The address the world sees this machine at, as the edge of our own site (Cloudflare) tells it; "" when it does not."""
    try:
        edge = http.client.HTTPSConnection(urllib.parse.urlsplit(SITE).hostname, timeout=5, source_address=(os.environ.get("PHONE_ADDRESS", ""), 0))     # from our IPv4 address, so never the IPv6 one
        edge.request("GET", "/cdn-cgi/trace", headers={"User-Agent": "phone-gateway/1"})
        return str(ipaddress.IPv4Address(re.search(r"(?m)^ip=(.*)$", edge.getresponse().read(4096).decode())[1]))
    except (OSError, http.client.HTTPException, ValueError, TypeError):
        return ""


def watch(known):
    """Until the address is no longer ``known``: Asterisk then stops after the last call, and Docker starts it with the new one."""
    while (now := public()) in ("", known) or now != public():
        time.sleep(60)
    print("Telephone gateway: the public address changed, starting again after the last call", file=sys.stderr, flush=True)
    subprocess.run(["asterisk", "-rx", "core stop when convenient"], check=True)


def pjsip(seen):
    """asterisk/pjsip.conf with the settings of the line. A ";" would begin a comment there, and cut a password short."""
    address = os.environ.get("PHONE_ADDRESS", "")
    told = {"user": os.environ.get("PHONE_USER", ""), "domain": os.environ.get("PHONE_DOMAIN", ""), "address": address, "public": seen or address,
            "password": secret("line.password"), "sip": derive(secret("phone.key"), "sip")}
    text = (CONF / "pjsip.conf").read_text(encoding="utf-8")
    if PERSON:
        told |= {"person": f"00{PERSON[1:]}", "person_password": secret("person.password")}
    else:
        text = text.partition("; --- the owner")[0]
    if wrong := [name for name, value in told.items() if not re.fullmatch(r"[!-~]+", value)]:
        raise SystemExit(f"Telephone gateway: missing, or not on one line without a space: {', '.join(wrong)}")
    return re.sub(r"\{(\w+)\}", lambda found: told[found[1]].replace(";", r"\;"), text)


def main():
    if sys.argv[1:] == ["start"]:
        file = RUN / "pjsip.conf"
        file.touch(0o600)
        seen = public()
        file.write_text(pjsip(seen), encoding="utf-8")
        subprocess.Popen([sys.executable, __file__, "watch", seen or os.environ["PHONE_ADDRESS"]])
        os.execvp("asterisk", ["asterisk", "-f"])
    if sys.argv[1:2] == ["watch"]:
        if PERSON:
            for file in Call.read_aloud(SCREEN, "fr"):
                file.rename(RUN / "person.wav")
        time.sleep(60)
        return watch(sys.argv[2])
    signal.signal(signal.SIGHUP, signal.SIG_IGN)        # Asterisk's way to say that the caller hung up: the site has still to be told
    Call(sys.stdout, sys.stdin, derive(secret("phone.key"), "sign")).run()


if __name__ == "__main__":
    main()
