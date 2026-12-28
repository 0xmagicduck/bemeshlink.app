"""The support team whole, in headless Chromium: the real ``serve --support-team --support-mail``, the page with its real office, and /admin,
with a scripted Claude and the mailbox of test_team_mail.py; then the same with ``--support-phone``, and a call whose Telnyx and ElevenLabs are
played here. Opt-in: MESHINSIGHT_BROWSER_TESTS=1; MESHINSIGHT_SCREENSHOTS keeps the pictures,
MESHINSIGHT_TEST_POSTGRES takes the DSN of a scratch database, whose schemas "support" and "assistant" are emptied. It takes five minutes and a
graphics chip: without one the page keeps its picture and never opens the office."""
import base64
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from collections import defaultdict
from pathlib import Path
from socketserver import StreamRequestHandler, ThreadingTCPServer
from types import SimpleNamespace as NS
from unittest import mock
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests import nokey     # noqa: E402  before meshinsight
from tests.test_assistant import Fake  # noqa: E402
from tests.test_support_page import CHROMIUM, NODE, chromium  # noqa: E402
from tests.test_team import LOOK, bram, last, lotte, nora  # noqa: E402
from tests.test_team_mail import OWN, PASSWORD, Imap, Server, Smtp, message  # noqa: E402
from tests.test_team_phone import CALLER, CHAT, END, GATE, KEY, NUMBER, PUBLIC, form, sign  # noqa: E402
from meshinsight import cli  # noqa: E402
from meshinsight.assistant import models  # noqa: E402
from meshinsight.assistant.store import Store  # noqa: E402

DSN = os.environ.get("MESHINSIGHT_TEST_POSTGRES")
SAID = {"fr": ("{} demande une panne : pour toi, Bram.", "Bonjour {},\n\nVotre répéteur est muet depuis ce midi. Vérifiez d’abord son alimentation.", "Tout est vérifié pour {}."),
        "nl": ("{} vraagt naar een storing: voor jou, Bram.", "Dag {},\n\nJe repeater is stil sinds vanmiddag. Kijk eerst zijn voeding na.", "Alles klopt voor {}.")}


class Claude(Fake):
    """Decides by what it is told, so that many requests can be handled at once, and says the name of who wrote everywhere it can. A file
    hold-lotte, hold-bram or hold-nora in ``work`` keeps their answer back."""

    def __init__(self, work, pace):
        super().__init__()
        self.work, self.pace = work, pace

    def stream(self, **request):
        asked = request["output_config"]["format"]["schema"]["properties"]
        told = json.dumps(request["messages"], default=vars, ensure_ascii=False)
        if "bye" in asked:      # on the line: Lotte passes the call to Bram, who looks, then proposes a letter
            return Fake(LOOK if "You are Bram" in told and "tool_result" not in told else form("Voici ce que je propose.", letter="Bonjour, je suis Alphonse et mon répéteur Colline ne répond plus.")
                        if "You are Bram" in told else form("Bram connaît les pannes.", to="bram")).stream(**request)
        who = "lotte" if "specialist" in asked else "bram" if "outcome" in asked else "nora"
        name = re.findall(r"(?:je suis|ik ben) (\w+)", told)
        name, lang = name[0] if name else "vous", "nl" if "ik ben" in told else "fr"
        sort, reply, check = (words.format(name) for words in SAID[lang])
        time.sleep(self.pace)
        while (self.work / f"hold-{who}").exists():
            time.sleep(0.02)
        step = (lotte(lang=lang, say=sort) if who == "lotte" else LOOK if who == "bram" and "tool_result" not in told else bram(reply, say=check) if who == "bram"
                else (nora if "to_specialist" in asked else last)(say=check))
        return Fake(step).stream(**request)


def child(work, port, imap, smtp, pace):
    """``serve`` as deploy/home/run.py starts it, but for the model, the mail servers and the shorter rounds."""
    import imaplib
    import smtplib
    from meshinsight.compute.service import Service
    from meshinsight.team import office
    os.environ.update(nokey.ADMIN, MESHINSIGHT_MAIL_PASSWORD_FILE=str(work / "mail.key"), MESHINSIGHT_PHONE_KEY_FILE=str(work / "phone.key"))
    room = NS(sweep=lambda: None, dashboard=lambda: {"now": time.time(), "flags": {}, "counts": [], "audit": [], "workers": [], "jobs": [], "versions": {}})
    office.MAIL = office.IDLE = office.AGAIN = 1
    imaplib.IMAP4_SSL = lambda *_, **__: imaplib.IMAP4("127.0.0.1", imap, timeout=5)
    smtplib.SMTP_SSL = lambda *_, **__: smtplib.SMTP("127.0.0.1", smtp, timeout=5, local_hostname="test")
    with mock.patch("meshinsight.compute.service.from_environment", lambda: Service(room, None, "workers.test", "a" * 43)), mock.patch("meshinsight.compute.community.enabled", set), \
            mock.patch("meshinsight.assistant.service.make_client", lambda *_: Claude(work, pace)), nokey.awake():
        cli.main(["--config", str(work / "config.json"), "serve", "--report", str(work / "site/report.json"), "--port", str(port), "--support-db", str(work / "data/support.db"),
                  "--assistant-db", str(work / "data/assistant.db"), "--support-team", "--support-mail", *(["--support-phone"] if (work / "phone.key").exists() else [])])


class Wire(StreamRequestHandler):
    """What the proxy is to ``serve``: an address that stays, an origin in https, a 502 when nobody is behind. It keeps what each network was
    sent, byte for byte; /stage/<what> is for the script of the test."""

    def handle(self):
        stage, head = self.server.stage, b""
        while not head.endswith(b"\r\n\r\n"):
            if not (line := self.rfile.readline()):
                return
            head += line
        path, field = head.split(b" ")[1].decode(), lambda name: (re.search(rf"(?im)^{name}: *(.*?)\r$".encode(), head) or (b"", b""))[1].decode()
        body = self.rfile.read(int(field("Content-Length") or 0))
        if path.startswith("/stage/"):
            said = json.dumps(getattr(stage, path[7:])(**json.loads(body)), ensure_ascii=False).encode()
            self.wfile.write(b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n" + said)
            return
        try:
            behind = socket.create_connection(("127.0.0.1", stage.port))
        except OSError:
            self.wfile.write(b"HTTP/1.0 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            return
        with behind:
            head = re.sub(rb"(?im)^Accept-Encoding:.*\r\n", b"", head)       # what is kept can be read
            behind.sendall(head.replace(b"\r\nOrigin: http:", b"\r\nOrigin: https:") + body)
            threading.Thread(target=self.leave, args=(behind,), daemon=True).start()
            got = stage.seen[field("X-Forwarded-For")]
            try:
                while part := behind.recv(65536):
                    got.append(part)
                    self.wfile.write(part)
            except OSError:
                pass

    def leave(self, behind):
        """The page is gone: so is its connection to the server."""
        try:
            self.connection.recv(1)
            behind.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class Stage:
    """The server, its mailbox and its budget, in the hands of the test and of its script in the browser."""

    def __init__(self, test, pace=0.7, phone=False):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        test.addCleanup(folder.cleanup)
        self.work, self.pace, self.seen, self.serving = Path(folder.name), pace, defaultdict(list), None
        cli.main(["--quiet", "--db", str(self.work / "mesh.db"), "analyze", "--out", str(self.work / "site")])
        line = {"phone": {"number": NUMBER, "telnyx_key": base64.b64encode(PUBLIC).decode()}} if phone else {}
        (self.work / "config.json").write_text(json.dumps({"team": {"mail": {"address": OWN}, **line}}), encoding="utf-8")
        if phone:
            (self.work / "phone.key").write_text(KEY, encoding="utf-8")
        self.talk = []
        (self.work / "mail.key").write_text(PASSWORD, encoding="utf-8")
        self.box, self.out = Server(test, Imap), Server(test, Smtp)
        self.box.folders, self.box.validity, self.box.old, self.box.ancient = {"INBOX": {}, "INBOX.Sent": {}, "INBOX.Junk": {}}, 77, False, ()
        self.out.mode, self.out.sent = "", []
        environ = mock.patch.dict(os.environ, {"MESHINSIGHT_POSTGRES_ROOT": str(self.work), "MESHINSIGHT_POSTGRES_DSN": DSN} if DSN else {})
        environ.start()
        test.addCleanup(environ.stop)
        if DSN:
            import psycopg
            with psycopg.connect(DSN) as db:
                for schema in ("support", "assistant"):
                    db.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        ThreadingTCPServer.daemon_threads, ThreadingTCPServer.request_queue_size = True, 512
        self.wire = ThreadingTCPServer(("127.0.0.1", 0), Wire)
        self.wire.stage, self.origin = self, f"http://127.0.0.1:{self.wire.server_address[1]}"
        threading.Thread(target=self.wire.serve_forever, daemon=True).start()
        test.addCleanup(self.wire.server_close)
        test.addCleanup(self.wire.shutdown)
        self.log = open(self.work / "serve.log", "a+", encoding="utf-8")
        test.addCleanup(self.log.close)
        test.addCleanup(self.stop, "SIGKILL")
        self.start()

    def start(self):
        self.serving = subprocess.Popen([sys.executable, __file__, "serve", str(self.work), *map(str, (self.port, self.box.port, self.out.port, self.pace))],
                                        cwd=ROOT, stdout=self.log, stderr=self.log)
        for _ in range(300):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/v1/support", timeout=5).close()
                return True
            except OSError:
                time.sleep(0.1)
        raise AssertionError(self.said())

    def stop(self, how="SIGTERM"):
        self.serving.send_signal(getattr(signal, how))
        return self.serving.wait(20)

    def hold(self, who):
        (self.work / f"hold-{who}").touch()

    def release(self, who):
        (self.work / f"hold-{who}").unlink()

    def letter(self, n, text, **more):
        """A letter comes in; not before the mailbox was read once, what is there then being the owner's."""
        while not any(command.startswith("UID SEARCH") for command in self.box.log):
            time.sleep(0.05)
        self.box.folders["INBOX"][n] = [set(), message(n, text, **more)]

    def post(self):
        """The letters that left, and what is in each folder."""
        return {"sent": [{"to": to, "id": mail["Message-ID"], "subject": mail["Subject"], "text": mail.get_content()} for to, mail in self.out.sent],
                "folders": {name: len(folder) for name, folder in self.box.folders.items()}}

    def spend(self, usd):
        """What the team spent today, more or less."""
        Store(self.work / "data/support.db").settle("none", "nora", models.unknown_bill("claude-opus-5-6", usd), time.time())

    # --- what Telnyx and ElevenLabs send during a call: their routes are tested in test_team_phone.py ---

    def gate(self, at="", **more):
        """Telnyx tells that the call began, that a key was pressed or that it is over: what the caller then hears."""
        raw, stamp = urlencode({"CallSid": "c1", "From": CALLER, "To": NUMBER, "CallStatus": "in-progress", **more}).encode(), str(int(time.time()))
        return self.outside(f"{GATE}?at={at}" if at else GATE, raw, **{"Content-Type": "application/x-www-form-urlencoded", "telnyx-timestamp": stamp,
                            "telnyx-signature-ed25519": base64.b64encode(sign(stamp.encode() + b"|" + raw)).decode()})

    def hangup(self, **more):
        return self.gate(**END, **more)

    def hears(self, words):
        """ElevenLabs wrote down what the caller said: what the agents answer."""
        self.talk.append({"role": "user", "content": words})
        stream = self.outside(CHAT, json.dumps({"model": "team", "stream": True, "messages": self.talk}).encode(), **{"Content-Type": "application/json", "Authorization": f"Bearer {KEY}"})
        said = "".join(json.loads(line[6:])["choices"][0]["delta"].get("content", "") for line in stream.split("\n\n")[:-2])
        self.talk.append({"role": "assistant", "content": said})
        return said

    def outside(self, path, body, **headers):
        with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", body, headers), timeout=30) as answer:
            return answer.read().decode()

    def received(self, network):
        return b"".join(self.seen[network]).decode("utf-8", "replace")

    def said(self):
        self.log.flush()
        return (self.work / "serve.log").read_text(encoding="utf-8")


@unittest.skipUnless(os.environ.get("MESHINSIGHT_BROWSER_TESTS") == "1" and NODE and CHROMIUM, "set MESHINSIGHT_BROWSER_TESTS=1 with Chromium and Node.js")
class WholeTests(unittest.TestCase):
    def test_from_a_visitor_and_a_letter_to_their_answers(self):
        self.play("support_whole.mjs")

    def test_a_call_from_its_code_to_the_answer_on_the_page(self):
        self.play("support_call.mjs", phone=True)

    def play(self, script, **conf):
        stage = Stage(self, **conf)
        shots = Path(os.environ.get("MESHINSIGHT_SCREENSHOTS") or stage.work / "shots")
        shots.mkdir(parents=True, exist_ok=True)
        run = subprocess.run([NODE, str(ROOT / "tests/js" / script), chromium(self, stage.work), stage.origin, str(shots)], capture_output=True, text=True, timeout=600)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr + stage.said())
        self.assertNotRegex(stage.said(), "Traceback|Support team|Alphonse|Wannes")       # neither an error nor a word of a request


if __name__ == "__main__":
    if sys.argv[1:2] == ["serve"]:
        child(Path(sys.argv[2]), *map(int, sys.argv[3:6]), float(sys.argv[6]))
    else:
        unittest.main()
