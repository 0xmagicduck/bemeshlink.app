"""The support team's mailbox, against IMAP and SMTP servers of its own on the loopback: which letters are taken, that every other one stays
as it was, that no answer leaves twice, and that a deleted request leaves the mailbox. The headers are those Hostinger writes."""
import contextlib
import email
import email.policy
import hashlib
import imaplib
import io
import random
import re
import smtplib
import socket
import socketserver
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests import nokey, test_team     # noqa: F401
from meshinsight import support as S, team
from meshinsight.team import cast as real, mail as M, office
from meshinsight.team.store import Book

OWN, JEAN, PASSWORD = "mail@example.org", "jean@example.be", "not-a-password"
NOW, DAY = 1_798_000_000.0, 86400
MX = "fr-int-smtpin30.hostinger.io"
PASS = "dkim=pass header.d=example.be; spf=pass smtp.mailfrom=jean@example.be; dmarc=pass (policy=none) header.from=example.be"
CONF = team.settings({"team": {"mail": {"address": OWN}}})
SUPPORT = {"kind": "support", "category": "help", "lang": "fr"}


def message(n=1, text="Bonjour, mon répéteur ne s'affiche plus sur la carte.", *, sender=f"Jean Dupont <{JEAN}>", to=f"<{OWN}>", subject="Mon répéteur",
            path=None, checked=PASS, extra="", kind="text/plain; charset=utf-8", body=None):
    """A message as Hostinger files it."""
    path = sender.rpartition("<")[2].strip(">") if path is None else path
    top = (f"Return-Path: <{path}>\r\nDelivered-To: {OWN}\r\nAuthentication-Results: {MX};\r\n\t{checked}\r\n"
           f"Received: from mx.example.be (mx.example.be [192.0.2.1])\r\n\tby {MX} (mx.hostinger.com) with ESMTPS id 1;\r\n\tMon, 28 Dec 2026 10:00:00 +0000 (UTC)\r\n"
           f"From: {sender}\r\nTo: {to}\r\nSubject: {subject}\r\nMessage-ID: <{n}@example.be>\r\n{extra}Content-Type: {kind}\r\n\r\n")
    return top.encode() + (text.encode() if body is None else body)


def at_google(n=1, text="Bonjour, mon répéteur ne s'affiche plus sur la carte.", *, checked=PASS, to=OWN, extra="", **more):
    """The same as Gmail files it: its own hops first, then its door, and under it what it found out about the sender."""
    _, _, rest = message(n, text, to=to, extra=extra, **more).partition(b"From: ")
    top = (f"Delivered-To: {OWN}\r\nReceived: by 2002:a05:6402:1a2b:b0:123:4567:89ab with SMTP id x1csp1;\r\n        Mon, 28 Dec 2026 02:00:00 -0800 (PST)\r\n"
           "X-Received: by 2002:a17:906:1234:b0:aa6 with SMTP id a1;\r\n        Mon, 28 Dec 2026 02:00:00 -0800 (PST)\r\n"
           "ARC-Authentication-Results: i=1; mx.google.com;\r\n       dmarc=pass header.from=evil.example\r\n"
           f"Return-Path: <{JEAN}>\r\nReceived: from mx.example.be (mx.example.be. [192.0.2.1])\r\n        by mx.google.com with ESMTPS id a1\r\n        for <{OWN}>\r\n"
           f"        (version=TLS1_3 cipher=TLS_AES_256_GCM_SHA384 bits=256/256);\r\n        Mon, 28 Dec 2026 02:00:00 -0800 (PST)\r\nReceived-SPF: pass (google.com: ok)\r\n"
           f"Authentication-Results: mx.google.com;\r\n       {checked}\r\n")
    return top.encode() + b"From: " + rest


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = daemon_threads = True

    def __init__(self, test, handler):
        super().__init__(("127.0.0.1", 0), handler)
        self.password, self.log, self.logins, self.broken, self.owner = PASSWORD, [], 0, None, OWN
        threading.Thread(target=self.serve_forever, args=(0.01,), daemon=True).start()
        test.addCleanup(self.server_close)
        test.addCleanup(self.shutdown)

    @property
    def port(self):
        return self.server_address[1]


class Imap(socketserver.StreamRequestHandler):
    """Enough of RFC 3501, with UIDPLUS and MOVE, for one mailbox: ``server.folders`` {name: {uid: [flags, raw]}}."""
    disable_nagle_algorithm = True      # else every answer in two parts waits 40 ms

    def say(self, *lines):
        self.wfile.write(b"".join(line if isinstance(line, bytes) else line.encode() + b"\r\n" for line in lines))

    def handle(self):
        box, self.folder = self.server, None
        self.say("* OK [CAPABILITY IMAP4rev1 SASL-IR LITERAL+] ready")
        while line := self.rfile.readline():
            tag, command = line.decode().rstrip("\r\n").split(" ", 1)
            box.log.append(command)
            word, _, rest = command.partition(" ")
            if box.broken and command.startswith(box.broken):
                return
            answer = getattr(self, word.lower())(rest)
            self.say(f"{tag} {answer or 'OK done'}")

    def capability(self, _):
        self.say(f"* CAPABILITY IMAP4rev1 {'UIDPLUS' if self.server.old else 'UIDPLUS MOVE'}")

    def login(self, rest):
        self.server.logins += 1
        return None if rest == f'{self.server.owner} "{self.server.password}"' else f"NO [AUTHENTICATIONFAILED] wrong password for {OWN}"

    def list(self, _):
        for name in self.server.folders:
            self.say(rf'* LIST (\HasNoChildren{" " + chr(92) + "Sent" if name == "INBOX.Sent" else ""}) "." "{name}"')
        self.say(r'* LIST (\Noselect \HasChildren) "." "Shared"')

    def create(self, name):
        if not name.startswith('"INBOX.'):
            return "NO [CANNOT] Client tried to access nonexistent namespace"
        self.server.folders[name.strip('"')] = {}

    def subscribe(self, _):
        pass

    def noop(self, _):
        pass

    def select(self, name):
        self.folder = self.server.folders[name.strip('"')]
        self.say(f"* {len(self.folder)} EXISTS", f"* OK [UIDVALIDITY {self.server.validity}] UIDs valid", f"* OK [UIDNEXT {max(self.folder, default=0) + 1}] next")

    examine = select

    def append(self, rest):
        name, size = re.fullmatch(r'"([^"]+)" \(\\Seen\) "[^"]+" \{(\d+)\}', rest).groups()
        self.say("+ go")
        raw = self.rfile.read(int(size) + 2)[:-2]
        folder = self.server.folders[name]
        folder[max(folder, default=0) + 1] = [{r"\Seen"}, raw]

    def uid(self, rest):
        word, _, rest = rest.partition(" ")
        return getattr(self, "uid_" + word.lower())(rest)

    def uid_search(self, query):
        uids = sorted(self.folder)
        if query == "UID *":
            found = uids[-1:]
        elif span := re.fullmatch(r"UID (\d+):\*", query):
            found = sorted({uid for uid in uids if uid >= int(span[1])} | set(uids[-1:]))      # the last one, always
        elif named := re.fullmatch(r'HEADER Message-ID "([^"]+)"', query):
            found = [uid for uid in uids if named[1].lower() in M.one(M.headers(self.folder[uid][1]), "message-id").lower()]
        elif query == "UNSEEN":
            found = [uid for uid in uids if r"\Seen" not in self.folder[uid][0]]
        elif answer := re.fullmatch(r'FROM "([^"]+)" HEADER In-Reply-To "([^"]+)"', query):
            found = [uid for uid in uids if answer[1] in M.one(top := M.headers(self.folder[uid][1]), "from") and answer[2] in M.one(top, "in-reply-to")]
        elif words := re.fullmatch(r"CHARSET UTF-8 (?:TEXT|X-GM-RAW) \{(\d+)\}", query):
            self.say("+ go")
            asked = self.rfile.read(int(words[1]) + 2)[:-2]
            found = [uid for uid in uids if asked.lower() in self.folder[uid][1].lower()]
        elif query in ('X-GM-RAW "in:inbox is:unread"', 'X-GM-RAW "in:inbox newer_than:14d"'):
            found = [uid for uid in uids if r"\Inbox" in self.folder[uid][0] and ("unread" not in query or r"\Seen" not in self.folder[uid][0])]
        else:
            assert re.fullmatch(r"SINCE \d\d-[A-Z][a-z]{2}-\d{4}", query), query
            found = [uid for uid in uids if uid not in self.server.ancient]
        self.say("* SEARCH" + "".join(f" {uid}" for uid in found))

    def uid_fetch(self, rest):
        uid, size = map(int, re.fullmatch(r"(\d+) \(UID FLAGS BODY\.PEEK\[\]<0\.(262144|16384|1)>\)", rest).groups())
        if uid in self.folder:
            flags, raw = self.folder[uid]
            raw = raw[:size]
            self.say(f"* 1 FETCH (UID {uid} FLAGS ({' '.join(sorted(flags))}) BODY[]<0> {{{len(raw)}}}", raw, ")", "* 9 EXISTS")

    def uid_store(self, rest):
        uids, sign, flag = re.fullmatch(r"([\d,]+) (\+|-)(?:FLAGS\.SILENT|X-GM-LABELS) \((\\\w+)\)", rest).groups()
        for uid in map(int, uids.split(",")):
            (self.folder[uid][0].add if sign == "+" else self.folder[uid][0].discard)(flag)

    def uid_copy(self, rest, keep=True):
        uid, name = rest.split(" ", 1)
        if "," in uid:
            return [self.uid_copy(f"{one} {name}", keep) for one in uid.split(",")] and None
        folder = self.server.folders[name.strip('"')]
        if int(uid) in self.folder:
            folder[max(folder, default=0) + 1] = [set(self.folder[int(uid)][0]), self.folder[int(uid)][1]]
            if not keep:
                del self.folder[int(uid)]

    def uid_move(self, rest):
        return "BAD unknown command" if self.server.old else self.uid_copy(rest, keep=False)

    def uid_expunge(self, uids):
        for uid in map(int, uids.split(",")):
            if r"\Deleted" in self.folder[uid][0]:
                del self.folder[uid]


class Gmail(Imap):
    """What Gmail does otherwise: folders are labels on the letters of All Mail, and what is expunged anywhere but in the trash stays there."""
    FLAGS = {"[Gmail]/Messages envoy&AOk-s": r"\Sent", "[Gmail]/Tous les messages": r"\All", "[Gmail]/Corbeille": r"\Trash"}

    def capability(self, _):
        self.say("* CAPABILITY IMAP4rev1 UIDPLUS MOVE X-GM-EXT-1")

    def list(self, _):
        self.say(r'* LIST (\HasChildren \Noselect) "/" "[Gmail]"')
        for name in self.server.folders:
            self.say(rf'* LIST (\HasNoChildren {self.FLAGS.get(name, "")}) "/" "{name}"')

    def create(self, name):
        if name.startswith('"[Gmail]'):
            return "NO [CANNOT] Invalid folder name"
        self.server.folders[name.strip('"')] = {}

    def uid_copy(self, rest, keep=True):
        super().uid_copy(rest, keep)
        if rest.endswith('Corbeille"'):         # out of everywhere
            gone = list(self.server.folders["[Gmail]/Corbeille"].values())[-1][1]
            for name, folder in self.server.folders.items():
                for uid in [uid for uid, (_, raw) in folder.items() if raw == gone and "Corbeille" not in name]:
                    del folder[uid]

    def uid_expunge(self, uids):
        if self.folder is not self.server.folders["[Gmail]/Corbeille"]:
            everything = self.server.folders["[Gmail]/Tous les messages"]
            for uid in map(int, uids.split(",")):
                everything[max(everything, default=0) + 1] = self.folder[uid]
        super().uid_expunge(uids)


class Smtp(socketserver.StreamRequestHandler):
    """``server.mode``: what goes wrong; ``server.sent``: [(recipient, letter)] the server took."""
    disable_nagle_algorithm = True

    def say(self, line):
        self.wfile.write(line.encode() + b"\r\n")

    def handle(self):
        box, to = self.server, None
        self.say("220 ready")
        while line := self.rfile.readline():
            command = line.decode().strip()
            word, mode = command[:4].upper(), box.mode
            box.log.append(command)
            if word == "EHLO":
                self.wfile.write(b"250-test\r\n250-8BITMIME\r\n250 AUTH PLAIN\r\n")
            elif word == "AUTH":
                box.logins += 1
                self.say("235 ok" if box.password == PASSWORD else f"535 5.7.8 authentication failed for {OWN}")
            elif word == "MAIL" and mode == "later":
                self.say("450 4.7.1 Sender domain is newly registered: rate limited, try again later")
            elif word == "RCPT" and mode == "never":
                self.say(f"550 5.1.1 <{JEAN}>: user unknown")
            elif word == "RCPT":
                to = command.partition("<")[2].partition(">")[0]
                self.say("250 ok")
            elif word == "DATA":
                self.say("354 go")
                raw = b""
                while not raw.endswith(b"\r\n.\r\n"):
                    raw += self.rfile.readline()
                box.sent.append((to, email.message_from_bytes(raw[:-3].replace(b"\r\n", b"\n").replace(b"\n..", b"\n."), policy=email.policy.default)))
                if mode == "drop":
                    return
                self.say("250 2.0.0 queued" if mode != "spam" else "554 5.7.1 spam")
            else:
                self.say("221 bye" if word == "QUIT" else "250 ok")


def quick(db):
    """A SQLite database that does not wait for the disk: thousands of commits here, and no power cut."""
    db.execute("PRAGMA synchronous=OFF")
    return db


def quiet(box):
    """Without Nagle's delay, 40 ms for each letter filed."""
    box.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return box


def cast(kind, lang, body, link, agent):
    return "Re: ", f"[{kind} {lang} {agent}]\n{body}\n{link}\n"


class MailTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for patch in (mock.patch.object(team, "cast", SimpleNamespace(letter=cast)), contextlib.redirect_stderr(io.StringIO())):
            patched = patch.__enter__()
            self.addCleanup(patch.__exit__, None, None, None)
        self.printed = patched
        self.store = S.Store(Path(folder.name) / "support.db")
        if not self.store.schema:
            real = self.store.connect
            self.store.connect = lambda: quick(real())
        self.box, self.out = Server(self, Imap), Server(self, Smtp)
        self.box.folders, self.box.validity, self.box.old, self.box.ancient = {"INBOX": {}, "INBOX.Sent": {}, "INBOX.Junk": {}}, 77, False, ()
        self.out.mode, self.out.sent = "", []
        self.told, self.shown, self.decision = [], [], SUPPORT
        self.start()

    def tearDown(self):
        if self.postman.box:
            M._hang_up(self.postman.box)

    def start(self, address=OWN):
        """As when the server starts: all that is in memory is new."""
        self.book, self.box.owner = Book(self.store), address
        conf = {**CONF, "mail": {**CONF["mail"], "address": address}}
        self.postman = M.Postman(self.book, conf, PASSWORD, "a" * 43, imap=lambda: quiet(imaplib.IMAP4("127.0.0.1", self.box.port, timeout=5)),
                                 smtp=lambda: smtplib.SMTP("127.0.0.1", self.out.port, timeout=5, local_hostname="test"), notify=lambda *what: self.told.append(what))

    def sort(self, letter):
        self.shown.append(letter)
        return self.decision

    def collect(self, now=NOW):
        return self.postman.collect(self.sort, now)

    def arrive(self, raw, flags=(), now=NOW):
        """A message comes in, and the mailbox is read."""
        self.uid = getattr(self, "uid", 0) + 1
        self.box.folders["INBOX"][self.uid] = [set(flags), raw]
        return self.collect(now)

    def inbox(self):
        return {uid: flags for uid, (flags, _) in self.box.folders["INBOX"].items()}

    def rows(self, query, *values):
        with closing(self.store.connect()) as db:
            return [tuple(row) for row in db.execute(query, values).fetchall()]

    def messages(self, thread=1):
        return [body for body, in self.rows("SELECT body FROM messages WHERE thread=? ORDER BY id", thread)]

    def opened(self, now=NOW, **values):
        """A request by mail, acknowledged: what its writer received."""
        self.collect(now)
        self.assertEqual((self.arrive(message(**values), now=now), self.postman.deliver(now)), (1, 1))
        return self.out.sent[-1][1]

    def answer(self, words="Il est tombé à midi.", thread=1, now=NOW + 60):
        self.book.adopt(now)
        while (case := self.book.next(now))["thread"] != thread:
            pass
        upto, = self.rows("SELECT MAX(id) FROM messages WHERE thread=?", thread)[0]
        return case and self.book.answer(thread, "bram", words, now, upto=upto)

    # --- in ---

    def test_a_letter_becomes_a_request_and_its_answer_stays_in_the_conversation(self):
        self.box.folders["INBOX"][1] = [set(), message(99, "Une vieille lettre")]
        self.uid = 1
        self.assertEqual((self.collect(), self.shown), (0, []))            # what came before the team is the owner's
        self.assertEqual(self.arrive(message(extra="References: <0@example.be>\r\n")), 0)       # it answers something else
        self.assertEqual(self.arrive(message(2)), 1)
        letter, = self.shown
        self.assertEqual((letter.address, letter.name, letter.subject, letter.lang, letter.attachments, letter.thread, letter.message_id),
                         (JEAN, "Jean Dupont", "Mon répéteur", "fr", 0, None, "<2@example.be>"))
        self.assertNotIn(JEAN, repr(letter))
        self.assertEqual((list(self.inbox()), len(self.box.folders["INBOX.Support"])), ([1, 2], 1))
        self.assertEqual(self.messages(), ["Mon répéteur\n\nBonjour, mon répéteur ne s'affiche plus sur la carte."])
        self.assertEqual(self.rows("SELECT category, lang, contact, state FROM threads"), [("help", "fr", JEAN, "waiting")])
        self.assertEqual(self.postman.deliver(NOW), 1)
        to, ack = self.out.sent.pop()
        secret = re.search(r"https://bemeshlink\.app/support\?lang=fr#support=([\w-]{43})\n", ack.get_content())[1]
        self.assertEqual((to, self.store.read(secret)["stage"], ack["Subject"], ack["In-Reply-To"], ack["Auto-Submitted"], ack["From"].addresses[0].addr_spec),
                         (JEAN, "team", "Re: Mon répéteur", "<2@example.be>", "auto-replied", OWN))
        self.assertTrue(ack.get_content().startswith("[ack fr lotte]"))
        for table in ("threads", "mail_in", "letters"):
            self.assertNotIn(secret, str(self.rows(f"SELECT * FROM {table}")))
        self.answer("Il est tombé à midi.\n.\nVoyez l’onglet « Journal ».")
        self.assertEqual((self.book.steps(1)[0]["by"], self.book.steps(1)[-1]["action"], self.postman.deliver(NOW + 61), self.postman.deliver(NOW + 62)), ("mail", "send", 1, 0))
        self.assertEqual({key: self.book.steps(1)[-1][key] for key in ("agent", "action", "by")}, {"agent": "bram", "action": "sent", "by": "mail"})
        (_, answer), = self.out.sent
        self.assertEqual((answer.get_content(), answer["References"], answer.get_content_type()),
                         (f"[agent fr bram]\nIl est tombé à midi.\n.\nVoyez l’onglet « Journal ».\nhttps://bemeshlink.app/support?lang=fr#support={secret}\n", "<2@example.be>", "text/plain"))
        self.assertEqual([raw for _, raw in self.box.folders["INBOX.Sent"].values()][1].count(answer["Message-ID"].encode()), 1)
        self.assertEqual(self.rows("SELECT raw, state, copied FROM mail_out"), [("", "sent", 1)] * 2)
        # the person goes on, with what they answer below
        self.assertEqual(self.arrive(message(3, f"Merci, et maintenant ?\n\nLe lun. 28 déc. 2026 à 10:12, BeMeshLink <{OWN}> a\nécrit :\n\n> Il est tombé", subject="RE: Mon répéteur",
                                             extra=f"In-Reply-To: {answer['Message-ID']}\r\nReferences: <2@example.be> {answer['Message-ID']}\r\n"), now=NOW + 90), 1)
        self.assertEqual((self.shown[-1].thread, self.messages()[-1]), (1, "Merci, et maintenant ?"))
        self.answer("Rien de neuf.", now=NOW + 100)
        self.postman.deliver(NOW + 101)
        self.assertEqual(self.out.sent[-1][1]["In-Reply-To"], "<3@example.be>")
        self.assertEqual(self.out.sent[-1][1]["References"].split(), ["<2@example.be>", answer["Message-ID"], "<3@example.be>"])
        self.assertEqual((self.told, len(self.rows("SELECT 1 FROM threads"))), ([], 1))

    def test_what_is_not_surely_a_person_writing_to_the_team_is_left_as_it_was(self):
        ours = self.opened()["Message-ID"]
        before = self.box.folders["INBOX.Support"].copy()
        attached = 'multipart/mixed; boundary="b"'
        photo = b'--b\r\nContent-Type: image/jpeg; name="a.jpg"\r\n\r\nxx\r\n--b--\r\n'
        why = {
            "auto": dict(extra="Auto-Submitted: auto-replied (vacation)\r\n"),
            "bulk": dict(extra="Precedence: bulk\r\n"),
            "list": dict(extra="List-Id: <club.example.be>\r\n"),
            "bounce": dict(path=""),
            "robot": dict(sender="no-reply@example.be"),
            "own": dict(sender=f"Moi <info@{OWN.partition('@')[2]}>"),
            "unverified": dict(checked="dkim=none; spf=pass smtp.mailfrom=x@evil.example; dmarc=fail header.from=example.be"),
            "sender": dict(sender=f"{JEAN}, paul@example.be"),
            "copy": dict(to="paul@example.be", extra=f"Cc: {OWN}\r\n"),
            "reply": dict(extra="In-Reply-To: <written-by-the-owner@example.org>\r\n"),
            "id": dict(n='a"b'),
            "empty": dict(kind=attached, body=photo),
        }
        for n, (reason, values) in enumerate(why.items(), 10):
            with self.subTest(reason):
                self.assertEqual(self.arrive(message(**{"n": n, **values})), 0)
                self.assertEqual(self.rows("SELECT verdict, thread, message_id, refs FROM mail_in WHERE uid=?", self.uid), [(reason, None, "", "")])
        # the owner's own message came between; a stranger who knows one of our numbers; "Re:" about nothing known; read or answered already
        for n, reason, flags, values in ((30, "reply", (), dict(extra=f"In-Reply-To: <by-the-owner@example.org>\r\nReferences: {ours} <by-the-owner@example.org>\r\n")),
                                         (31, "reply", (), dict(sender="paul@example.be", extra=f"In-Reply-To: {ours}\r\n")),
                                         (32, "reply", (), dict(subject="Re: notre appel")),
                                         (33, "handled", (r"\Seen",), {}), (34, "handled", (r"\Answered", r"\Seen"), dict(extra=f"In-Reply-To: {ours}\r\n"))):
            with self.subTest(n):
                self.assertEqual(self.arrive(message(n, **values), flags), 0)
                self.assertEqual(self.rows("SELECT verdict FROM mail_in WHERE uid=?", self.uid), [(reason,)])
        self.assertEqual((len(self.shown), self.postman.deliver(NOW), len(self.out.sent)), (1, 0, 1))
        self.assertEqual({uid: flags for uid, flags in self.inbox().items() if flags}, {self.uid - 1: {r"\Seen"}, self.uid: {r"\Answered", r"\Seen"}})
        self.assertEqual((len(self.inbox()), self.box.folders["INBOX.Support"], self.told), (17, before, []))
        self.assertEqual(self.postman.status()["left"]["reply"], 4)

    def test_what_the_team_does_not_want_keeps_no_trace_and_a_legal_letter_tells_the_owner(self):
        self.collect()
        self.decision = {"kind": "unrelated"}
        self.assertEqual(self.arrive(message(1, "Tu viens dimanche ?")), 0)
        self.decision = {"kind": "legal", "category": "other", "lang": "fr"}
        self.assertEqual((self.arrive(message(2, "Mise en demeure")), self.collect()), (0, 0))
        self.assertEqual((self.told, self.inbox()), ([("Lettre juridique dans votre boîte mail", "privacy")], {1: set(), 2: set()}))
        self.assertEqual(self.rows("SELECT verdict, thread, message_id FROM mail_in ORDER BY uid"), [("unrelated", None, ""), ("legal", None, "")])
        self.assertEqual(self.rows("SELECT * FROM threads") + self.rows("SELECT * FROM mail_out"), [])
        self.assertEqual(len(self.shown), 2)

    def test_the_team_that_cannot_sort_yet_finds_the_same_letter_later(self):
        self.collect()
        self.decision = None
        self.assertEqual((self.arrive(message(1)), self.arrive(message(2)), len(self.shown)), (0, 0, 2))
        self.decision = SUPPORT
        self.start()
        self.assertEqual((self.collect(), [letter.uid for letter in self.shown]), (2, [1, 1, 1, 2]))

    def test_while_the_team_is_shut_only_the_new_letters_wait(self):
        ack = self.opened()
        self.book.take(1, NOW)
        self.decision = None
        paul = dict(sender="Paul <paul@example.be>")
        self.assertEqual(self.arrive(message(2, **paul), now=NOW + 60), 0)
        reply = message(3, "Merci", subject="Re: Mon répéteur", extra=f"In-Reply-To: {ack['Message-ID']}\r\n")
        with mock.patch.object(self, "sort", lambda letter: {"kind": "support"} if letter.thread else None):       # as office.py: Team.sort
            self.assertEqual((self.arrive(reply, now=NOW + 120), self.messages()[-1], self.told), (1, "Merci", [("Nouveau message", "help")]))
        # Paul again, in answer to his own letter: it goes on with a request that is not there yet
        self.assertEqual(self.arrive(message(4, "J'oubliais", extra="In-Reply-To: <2@example.be>\r\n", **paul), now=NOW + 180), 0)
        self.assertEqual((self.arrive(message(5, sender="no-reply@example.be"), now=NOW + 240), self.arrive(message(6, **paul), now=NOW + 300)), (0, 0))
        self.assertEqual((self.postman.status()["unread"], self.postman.status()["left"], self.rows("SELECT uid FROM mail_state")), (3, {"robot": 1}, [(1,)]))
        self.assertEqual([letter.uid for letter in self.shown], [1, 2, 2, 2])        # one a round at most: an answer may be paid for even when it is no use
        self.collect(NOW + 700)
        self.collect(NOW + 1300)
        self.collect(NOW + 1360)
        self.assertEqual(self.told[1:], [("Des lettres attendent l’équipe dans votre boîte mail",)] * 2)     # Paul's first one, then the two others
        self.box.broken = "NOOP"
        self.collect(NOW + 1400)
        self.box.broken, self.decision = None, SUPPORT
        for later in range(1500, 1800, 60):
            self.collect(NOW + later)
        self.assertEqual((self.messages(2)[1:], len(self.messages(3)), self.postman.status()["unread"], self.rows("SELECT uid FROM mail_state")), (["J'oubliais"], 1, 0, [(6,)]))

    def test_a_stop_does_not_lose_the_letters_that_wait(self):
        self.collect()
        self.decision = None
        self.arrive(message(1))
        self.arrive(message(2, sender="no-reply@example.be"))
        self.start()
        self.decision = SUPPORT
        self.assertEqual((self.collect(), self.rows("SELECT uid FROM mail_state"), len(self.rows("SELECT 1 FROM mail_in"))), (1, [(2,)], 2))

    def test_what_was_in_the_mailbox_of_another_address_is_the_owners(self):
        self.opened()
        self.box.folders["INBOX"], self.box.validity = {n: [set(), message(n + 10, "Tu viens dimanche ?", to="<autre@example.org>")] for n in (1, 2)}, 78
        self.start("autre@example.org")
        self.assertEqual((self.collect(NOW + 60), len(self.shown)), (0, 1))
        self.uid = 2
        self.assertEqual((self.arrive(message(20, to="<autre@example.org>", sender="Paul <paul@example.be>"), now=NOW + 120), len(self.shown)), (1, 2))

    def test_what_came_while_nobody_looked_for_days_is_the_owners(self):
        for off, taken in ((2.9 * DAY, 1), (3.1 * DAY, 0)):
            with self.subTest(off):
                self.setUp()
                self.collect()
                self.box.folders["INBOX"][1] = [set(), message(1, "Voici le compromis de vente.")]
                self.start()
                self.assertEqual((self.collect(NOW + off), len(self.shown)), (taken, taken))
                self.assertEqual(self.told, [] if taken else [("Boîte mail relevée de nouveau, ce qui y est arrivé entre-temps est pour vous",)])
                self.uid = 1
                self.assertEqual((self.arrive(message(2), now=NOW + off + 60), len(self.told)), (1, 1 - taken))

    def test_a_flood_by_mail_does_not_close_the_page_and_costs_nothing_more(self):
        self.collect()
        with closing(self.store.connect()) as db, db:
            db.executemany("INSERT INTO made(client, at) VALUES (?,?)", [(f"mail-{n}", NOW) for n in range(S.DAILY_ALL // 2)])
        self.assertEqual((self.arrive(message()), self.shown, self.rows("SELECT verdict FROM mail_in")), (0, [], [("full",)]))
        self.assertTrue(self.store.create("a" * 43, "net", {"category": "help", "lang": "fr", "message": "Bonjour", "contact": "", "context": {}, "transcript": []}, NOW)[1])
        self.assertEqual(self.arrive(message(2), now=NOW + DAY + 1), 1)
        self.assertRegex(self.shown[0].client, r"^mail-[0-9a-f]{32}$")
        self.assertEqual(self.rows("SELECT client FROM threads ORDER BY id"), [("net",), (self.shown[0].client,)])
        # and those that nobody answered count too, whatever their day
        with closing(self.store.connect()) as db, db:
            db.executemany("INSERT INTO threads(secret, client, lang, category, created, updated) VALUES (?,?,'fr','help',1,1)", [(str(n), f"mail-{n}") for n in range(S.OPEN_ALL // 2 - 1)])
        self.assertEqual((self.arrive(message(3, sender="Paul <paul@example.be>"), now=NOW + DAY + 2), len(self.shown)), (0, 1))

    def test_who_is_sure_to_have_written(self):
        """RFC 8601: only what the receiving server wrote itself, above the first Received."""
        for expected, checked in (("pass", PASS), ("fail", "dmarc=fail header.from=example.be"), ("fail", "dmarc=pass header.from=evil.example"),
                                  ("pass", "dkim=none; spf=pass smtp.mailfrom=jean@example.be; dmarc=none"), ("none", "dkim=pass header.d=evil.example; dmarc=none"),
                                  ("pass", "dkim=pass header.d=esp.example; dkim=pass header.d=mail.example.be; dmarc=none"), ("none", "spf=pass smtp.mailfrom=x@evil.example"),
                                  ("fail", "spf=pass smtp.mailfrom=x; dmarc=pass header.from=example.be; dmarc=fail header.from=example.be"),
                                  ("fail", 'spf=pass smtp.mailfrom="x; dmarc=pass header.from=example.be"@evil.example; dmarc=fail header.from=example.be')):
            with self.subTest(checked):
                self.assertEqual(M.verdict(M.headers(message(checked=checked)), JEAN), expected)
        ours, _, rest = message(checked="dmarc=fail header.from=example.be").partition(b"From:")
        forged = f"Authentication-Results: {MX}; dmarc=pass header.from=example.be\r\n".encode()
        self.assertEqual(M.verdict(M.headers(ours + forged + b"From:" + rest), JEAN), "fail")
        only = b"Return-Path: <a@b.cd>\r\nReceived: from x by " + MX.encode() + b" with ESMTPS\r\n"
        self.assertEqual(M.verdict(M.headers(only + forged), JEAN), "none")
        for name in (b"x.hostinger.io.evil.example", b"other.hostinger.io"):
            self.assertEqual(M.verdict(M.headers(forged.replace(MX.encode(), name) + only), JEAN), "none")
        self.assertEqual(M.verdict(M.headers((forged + only).replace(MX.encode(), b"mx.evil.example")), JEAN), "none")

    def test_who_is_sure_to_have_written_at_google(self):
        """There the header is under the Received of Google's door; what the sender wrote is under it."""
        verdict = lambda raw, google=True: M.verdict(M.headers(raw), JEAN, google)
        dmarc = "dmarc=pass (p=NONE sp=QUARANTINE dis=NONE) header.from=example.be"
        arc = "arc=pass (i=1 spf=pass spfdomain=example.be dkim=pass dkdomain=example.be dmarc=pass fromdomain=example.be)"
        for expected, checked in (("pass", f"dkim=pass header.i=@example.be header.s=s1 header.b=abc; spf=pass (google.com: domain of {JEAN} designates 192.0.2.1 as permitted sender) smtp.mailfrom={JEAN}; {dmarc}"),
                                  ("pass", f"dkim=pass header.i=@example.be header.s=s1; {arc}; spf=pass smtp.mailfrom={JEAN}; {dmarc}"),       # all the mail of Microsoft
                                  ("fail", f"{arc}; dmarc=fail (p=NONE) header.from=example.be"), ("none", arc), ("pass", "dkim=pass header.i=@example.be header.s=s1"),
                                  ("fail", f'spf=pass smtp.mailfrom="x; {arc}; {dmarc}"@evil.example; dmarc=fail (p=NONE) header.from=example.be'), ("none", "dkim=pass header.i=@evil.example")):
            with self.subTest(checked):
                self.assertEqual(verdict(at_google(checked=checked)), expected)
        self.assertEqual((verdict(at_google(), google=False), verdict(message())), ("none", "none"))      # each host has its own word
        forged = f"Authentication-Results: mx.google.com; {dmarc}\r\n".encode()
        ours, _, rest = at_google(checked="dmarc=fail header.from=example.be").partition(b"From: ")
        self.assertEqual(verdict(ours + forged + b"From: " + rest), "fail")
        silent = re.sub(rb"Authentication-Results: mx\.google\.com;\r\n.*\r\n", b"", ours, count=1)
        self.assertEqual(verdict(silent + b"Received: from a by b.example with SMTP\r\n" + forged + b"From: " + rest), "none")
        self.assertEqual(verdict(forged + b"From: " + rest), "none")            # put in the mailbox by an import, not by the door
        door = b"Received: from a by mx.google.com with ESMTPS id 1; Mon, 28 Dec 2026 02:00:00 -0800\r\n"
        for host in (b"Received: from evil.example by mx1.hostinger.io with ESMTPS id 1\r\n", b"Received: from by 2002:a05:1 by mx1.hostinger.io with ESMTPS id 1\r\n"):
            self.assertEqual(verdict(host + door + forged + b"From: " + rest), "none")      # imported too, with a door its writer had put there in advance

    def test_gmail(self):
        """A mailbox of Google Workspace: read, filed, answered, and emptied of a request that is gone."""
        self.box = Server(self, Gmail)
        sent, everything, trash = Gmail.FLAGS
        self.box.folders, self.box.validity, self.box.old, self.box.ancient = {"INBOX": {}, **{name: {} for name in Gmail.FLAGS}}, 5, False, ()
        with mock.patch.dict(CONF["mail"], imap=M.GMAIL, smtp="smtp.gmail.com"):
            self.start()
            self.collect()
            self.assertEqual((self.arrive(message(5)), self.arrive(at_google())), (0, 1))        # an old letter of Hostinger's, brought here, is no new one
            self.assertEqual((list(self.inbox()), len(self.box.folders["Support"]), self.box.folders[everything]), ([1], 1, {}))
            self.assertEqual(self.postman.deliver(NOW), 1)
            self.assertEqual((self.box.folders[sent], self.rows("SELECT raw, copied FROM mail_out")), ({}, [("", 1)]))      # Gmail files it itself
            ack = self.out.sent[-1][1]
            self.box.folders[sent][1] = [{r"\Seen"}, ack.as_bytes()]
            self.store.manage(1, "delete", NOW)
            self.postman.tidy(NOW)
            self.assertEqual({name: len(folder) for name, folder in self.box.folders.items()}, {"INBOX": 1, "Support": 0, sent: 0, everything: 0, trash: 0})
            self.assertEqual((self.postman.status()["trouble"], self.rows("SELECT * FROM mail_in WHERE thread IS NOT NULL")), ({}, []))
            for hidden in (trash, everything):      # from the mail programs: a letter could stay for good
                kept = self.box.folders.pop(hidden)
                self.start()
                self.assertEqual((self.collect(NOW + 60), self.postman.trouble["imap"][0]), (0, "connection"))
                self.box.folders[hidden] = kept

    def test_what_a_letter_says(self):
        multipart = 'multipart/mixed; boundary="b"'
        parts = [
            ("héhé", 0, "text/plain; charset=foo-8", "héhé".encode()), ("hé", 0, "text/plain; charset=utf-8", b"h\xe9"),
            ("Bonjour a\nb", 0, "text/html; charset=utf-8", b"<head><style>x</style></head><p>Bonjour&nbsp;<b>a</b></p><script>1</script><div>b</div>"),
            ("Voir la photo", 1, multipart, b"--b\r\nContent-Type: text/plain\r\n\r\nVoir la photo\r\n--b\r\nContent-Type: image/png; name=x.png\r\n\r\nx\r\n--b--"),
            ("Lisez", 1, multipart, b"--b\r\nContent-Type: text/html\r\n\r\nLisez\r\n--b\r\nContent-Type: message/rfc822\r\n\r\nSubject: x\r\n\r\npas de moi\r\n--b--"),
            ("Bonjour l", 0, multipart, b"--b\r\nContent-Type: text/plain\r\nContent-Transfer-Encoding: base64\r\n\r\nQm9uam91ciBs"),
        ]
        for text, files, kind, body in parts:
            with self.subTest(kind, text=text):
                letter = M.read(message(kind=kind, body=body), set(), OWN)
                self.assertEqual((letter.text, letter.attachments), (text, files))
        self.assertEqual(M.read(message(subject="=?utf-8?q?a=0D=0ABcc:_x=40y.zz?= =?foo?q?b?="), set(), OWN).subject.count("\n"), 0)
        self.assertEqual(M.read(message(text="", subject="Répéteur BE-NAM-01 en panne"), set(), OWN).text, "")
        for quoted, words in ((f"Dank je\n\nOp ma 28 dec 2026 om 10:12 schreef BeMeshLink <{OWN}>:\n\n> Hallo", "Dank je"),
                              ("Ok.\n\nEnvoyé de mon iPhone\n\n> Le 28 déc. 2026 à 10:12, BeMeshLink a écrit :\n> x", "Ok."),
                              ("Voilà\n\n________________________________\nDe : BeMeshLink\nEnvoyé : lundi 28 décembre 2026 10:12\nÀ : Jean\nObjet : Re: x\n\nBonjour", "Voilà"),
                              ("> Quel répéteur ?\nCelui de Namur\n> Depuis quand ?\nHier", "Celui de Namur\nHier"), ("> tout est cité\n> ici", "tout est cité\nici"),
                              ("On my repeater I see nothing.\nIt wrote an error yesterday: E12", "On my repeater I see nothing.\nIt wrote an error yesterday: E12")):
            self.assertEqual(M.own_words(quoted), words)
        for text, lang in (("Hoe voeg ik een node toe?", "nl"), ("My node is offline", "en"), ("Comment ajouter un nœud ?", "fr"), ("BE-NAM-01", "fr")):
            self.assertEqual(M.language(text), lang)

    def test_a_header_that_cannot_be_written_again_does_not_stop_the_mailbox(self):
        """The standard library decodes what it is given to write: once more than we did."""
        half = "é é é =?utf-8?q?=" + "a" * 70 + " é é"
        self.collect()
        for n, values in enumerate((dict(subject=half), dict(n="=?utf-8?q?=c3=a9?="), dict(extra="References: <=?utf-8?q?=ff?=@x.y>\r\nIn-Reply-To: <1@example.be>\r\n", subject=half),
                                    dict(sender="=?utf-8?q?=ff?=@example.be"), {}), 1):
            self.assertEqual(self.arrive(message(**{"n": n, **values}), now=NOW + n), n != 4, values)
        self.assertEqual((len(self.shown), len(self.messages(1)), self.rows("SELECT uid FROM mail_state")), (4, 2, [(5,)]))
        for thread in (1, 2):
            self.answer(thread=thread)
        self.store.reply(1, "Je regarde.", NOW + 70)
        self.assertEqual(self.postman.deliver(NOW + 70), 6)
        self.assertEqual(self.out.sent[0][1]["Subject"], "Re: " + half.replace("=?", "= ?"))
        # as it left: the parsers before 3.13 decode a number that they read
        left = "".join(raw.decode() for _, raw in self.box.folders["INBOX.Sent"].values())
        self.assertIn("\r\nIn-Reply-To: <=?utf-8?q?=c3=a9?=@example.be>\r\n", left)
        self.assertIn("\r\nReferences: <=?utf-8?q?=ff?=@x.y>\r\n <3@example.be>\r\n", left)

    def test_whatever_happens_to_one_letter_the_next_is_read_and_nothing_is_paid_twice(self):
        self.collect()
        for trouble in (ValueError("x"), RecursionError()):
            with mock.patch.object(self.postman, "queue", side_effect=trouble):
                self.assertEqual(self.arrive(message(str(trouble))), 0)
        with mock.patch.object(self.postman, "queue", side_effect=sqlite3.OperationalError("locked")), self.assertRaises(sqlite3.OperationalError):
            self.arrive(message(3))         # not the letter's fault: it comes again
        self.assertEqual((self.collect(), self.rows("SELECT verdict FROM mail_in ORDER BY uid")), (1, [("unreadable",)] * 2 + [("support",)]))
        self.assertEqual((len(self.shown), len(self.rows("SELECT 1 FROM threads")), self.postman.deliver(NOW)), (4, 1, 1))
        self.assertIn("a letter left unread (ValueError)", self.printed.getvalue())
        # the server itself fails on a message, each time it is asked for
        self.box.broken = "UID FETCH 4 "
        self.box.folders["INBOX"][4] = [set(), message(4)]
        self.uid = 4
        self.arrive(message(5, sender="Paul <paul@example.be>"))
        for later in (100, 300, 700):
            self.collect(NOW + later)
        self.assertEqual((self.postman.status()["trouble"], self.rows("SELECT uid, verdict FROM mail_in WHERE uid>3 ORDER BY uid")), ({}, [(4, "unreadable"), (5, "support")]))

    def test_the_real_team_with_its_mailbox(self):
        desk = test_team.Desk()
        self.addCleanup(desk.doCleanups)
        desk.setUp()
        desk.support.store = self.store
        crew = desk.team(test_team.lotte(), test_team.lotte(), test_team.bram("Bonjour, il est silencieux."), test_team.nora(), postman=self.postman)

        def round_(n=0, **values):
            if n:
                self.box.folders["INBOX"][n] = [set(), message(n, **values)]
            crew._collect()
            crew._deliver()
            return len(self.out.sent), self.postman.status()["unread"], [verdict for verdict, in self.rows("SELECT verdict FROM mail_in ORDER BY uid")]
        self.assertEqual((round_(), round_(1)), ((0, 0, []), (1, 0, ["support"])))
        crew._work()
        crew.act("pause")
        self.assertEqual(round_(2), (1, 1, ["support"]))
        crew.act("resume")
        client, = self.rows("SELECT client FROM threads")[0]
        self.assertEqual(crew.spent.keys(), {(office.day_of(time.time()), who) for who in (client, "mail")})
        crew.paid(client, True, office.WRITER * crew.conf["daily_usd"])     # its writer had their share, then all those who write by mail
        self.assertEqual(round_(), (2, 0, ["support", "many"]))
        crew.paid("mail-others", True, office.LETTERS * crew.conf["daily_usd"])
        self.assertEqual(round_(3, sender="Paul <paul@example.be>"), (2, 0, ["support", "many", "full"]))
        self.assertEqual(len(desk.claude.calls), 4)

    def test_hundreds_of_damaged_letters_go_through(self):
        """Anything a sender may write, in every place that is read: the mailbox moves on, and what is taken is answered once, to its writer."""
        rnd = random.Random(42)
        odd = ["=?utf-8?q?=", "=?utf-8?q?=ff?=", "=?utf-8?b?w6k=?=", "=?utf-8?b?//8", "=?x?q?=0D=0ABcc:_x=40y.zz?=", "=?punycode?q?a-b?=", "é =?utf-8?q?=" + "a" * 70 + " é", "é", "日本", "😀", "\u202e", "\x00",
               "\x85", "\\", '"', "(", ")", "<", ">", ",", ";", ":", "@", "=", "?", "%", "{9}", "*", "a" * 70, " ", "\t", "\r\n ", "\r\nX: "]
        junk = lambda most=10, of=odd: "".join(rnd.choice(of) if rnd.random() < .6 else rnd.choice("ab1.") for _ in range(rnd.randrange(most)))
        number = lambda: junk(4, odd[:6] + odd[22:28])       # what a Message-ID may hold
        maybe = lambda value, chance=.25: value if rnd.random() < chance else ""
        kinds = ("text/plain; charset={}", 'text/html; charset="{}"', "multipart/mixed; boundary=b{}", 'multipart/alternative; boundary="b"', "message/rfc822{}", "{}/x")
        ours, now = [("jean@example.be", "<nobody@example.org>")], NOW
        self.collect()
        for day in range(15):
            now = NOW + day * DAY
            for _ in range(20):
                self.uid = getattr(self, "uid", 0) + 1
                name, answers = f"jean{self.uid}{maybe(junk(4), .1)}@example.be", ""
                if rnd.random() < .3:
                    name, answered = rnd.choice(ours)
                    answers = maybe(f"References: <{number()}@x.y> {answered}\r\n", .7) + f"In-Reply-To: {answered}{maybe(junk(4), .1)}\r\n"
                raw = message(f"{self.uid}{maybe(number(), .4)}", maybe(junk(40)) + " Bonjour, une question " + maybe(junk(40)), sender=f"{maybe(junk())} <{name}>", path=JEAN, subject=junk(),
                              extra=answers, kind=rnd.choice(kinds).format(maybe(junk(4))) if rnd.random() < .3 else "text/plain; charset=utf-8",
                              body=maybe(b"--b\r\n" + junk().encode() + b"\r\n\r\n" + junk(40).encode() + b"\r\n--b--", .2) or None)
                if rnd.random() < .2:
                    at = rnd.randrange(len(raw))
                    raw = raw[:at] + rnd.randbytes(rnd.randrange(4)) + raw[at + rnd.randrange(9):]
                self.box.folders["INBOX"][self.uid] = [set(), raw]
            self.collect(now)
            self.book.adopt(now)
            while case := self.book.next(now):
                upto, = self.rows("SELECT MAX(id) FROM messages WHERE thread=?", case["thread"])[0]
                self.book.answer(case["thread"], "bram", "Voilà.", now, upto=upto) if rnd.random() < .8 else self.book.hold(case["thread"], "unsure", now, "Une personne vous répondra.")
            self.postman.deliver(now + 1)
            ours += [(to, str(letter["Message-ID"])) for to, letter in self.out.sent[-3:]]
            self.assertEqual((self.postman.status()["trouble"], self.rows("SELECT uid FROM mail_state"), self.rows("SELECT COUNT(*), MAX(uid) FROM mail_in")),
                             ({}, [(self.uid,)], [(self.uid, self.uid)]))
        (taken, opened, last), = self.rows("SELECT COUNT(*), COUNT(DISTINCT thread), (SELECT COUNT(*) FROM mail_out WHERE cause LIKE '%:ack') FROM mail_in WHERE thread IS NOT NULL")
        self.assertTrue(opened == last > 100 and taken - opened > 20, (taken, opened, last))
        self.assertEqual((self.rows("SELECT DISTINCT state FROM mail_out"), len(self.box.folders["INBOX.Support"]), self.rows("SELECT 1 FROM cases WHERE stage IN ('new', 'work')")), ([("sent",)], taken, []))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM mail_out"), [(len(self.out.sent),)])
        written = set(self.rows("SELECT l.address, i.message_id FROM mail_in i JOIN letters l ON l.thread=i.thread"))
        for to, letter in self.out.sent:
            self.assertEqual(([address.addr_spec for address in letter["To"].addresses], letter["Bcc"]), ([to], None))
        for (to, _), (_, raw) in zip(self.out.sent, self.box.folders["INBOX.Sent"].values()):
            self.assertIn((to, M.one(M.headers(raw), "in-reply-to")), written)
        for thread, in self.rows("SELECT id FROM threads"):
            self.store.manage(thread, "delete", now)
        self.postman.tidy(now)
        self.assertEqual((self.box.folders["INBOX.Support"], self.box.folders["INBOX.Sent"], self.postman.status()["trouble"]), ({}, {}, {}))

    def test_a_message_made_to_take_long_is_left_before_it_is_opened(self):
        long, started = b"\n" * M.HEAD, time.process_time()
        for spelled in (b"boundary=b%d", b"boundary =b%d", b"BOUNDARY*=us-ascii''b%d", b"boundary*0=b; boundary*1=%d"):
            nested = b"".join(b"Content-Type: multipart/mixed; " + spelled % n + b"\r\n\r\n--b%d\r\n" % n for n in range(200))
            with self.assertRaises(ValueError):
                M.read(message(kind="multipart/mixed; boundary=x", body=b"--x\r\n" + nested + long)[:M.HEAD], set(), OWN)
        for charset in ("punycode", "-PunyCode"):
            self.assertTrue(M.read(message(kind=f"text/plain; charset={charset}", body=b"b" * 260000), set(), OWN).text.startswith("bbb"))
        self.assertLess(time.process_time() - started, 2)

    def test_a_message_made_to_break_its_reader_does_not_hold_up_the_next(self):
        nested = b"".join(b"Content-Type: multipart/mixed; boundary=b%d\r\n\r\n--b%d\r\n" % (n, n) for n in range(4000))
        self.collect()
        started = time.monotonic()
        for n, values in enumerate((dict(kind="multipart/mixed; boundary=x", body=b"--x\r\n" + nested), dict(sender="a@"), dict(sender="(" * 100000),
                                    dict(sender="a..b@example.be"), dict(text="On " + "a" * 150 + "\n" * 2000), dict(text=" " * 200000 + "x"))):
            self.uid = n + 1
            self.box.folders["INBOX"][self.uid] = [set(), message(n, **values)]
        self.assertEqual(self.arrive(message(50, "Bonjour")), 3)
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(self.rows("SELECT verdict FROM mail_in ORDER BY uid"), [("unreadable",), ("sender",), ("sender",), ("unreadable",)] + [("support",)] * 3)

    def test_a_huge_message_is_read_by_its_start_and_the_person_is_told_what_was_not_read(self):
        big = b"--b\r\nContent-Type: text/plain\r\n\r\n" + b"Bonjour " * 600 + b"\r\n--b\r\nContent-Type: application/pdf; name=x.pdf\r\n\r\n" + b"x" * 5_000_000
        self.collect()
        self.assertEqual(self.arrive(message(kind='multipart/mixed; boundary="b"', body=big)), 1)
        body, = self.messages()
        self.assertLessEqual(len(body), S.MESSAGE)
        self.assertTrue(body.endswith("[La suite de la lettre n’a pas été lue]\n\n[Pièces jointes non lues : 1]"))
        self.assertEqual(len(self.box.folders["INBOX.Support"][1][1]), len(message(kind='multipart/mixed; boundary="b"', body=big)))

    def test_a_mailbox_numbered_anew_is_read_again_without_taking_anything_twice(self):
        self.collect()
        self.arrive(message(1))
        self.decision = {"kind": "unrelated"}
        self.arrive(message(2))
        self.decision = SUPPORT
        messages = [self.box.folders["INBOX"][2], [set(), message(3)], [set(), message(4, "Une lettre de la semaine passée")]]
        self.box.folders["INBOX"], self.box.validity = {5: messages[2], 6: messages[0], 7: messages[1]}, 78
        self.box.ancient = (5,)
        self.box.broken = "NOOP"
        self.collect()
        self.box.broken = None
        self.assertEqual((self.collect(NOW + 100), [letter.message_id for letter in self.shown]), (1, ["<1@example.be>", "<2@example.be>", "<3@example.be>"]))
        self.assertEqual(self.rows("SELECT uidvalidity, uid FROM mail_state"), [(78, 7)])
        self.assertEqual((len(self.rows("SELECT 1 FROM threads")), list(self.inbox())), (2, [5, 6]))

    def test_a_stop_between_the_database_and_the_mailbox_files_the_letter_later(self):
        self.collect()
        self.box.broken = "UID MOVE"
        self.assertEqual((self.arrive(message()), len(self.inbox())), (1, 1))
        self.box.broken = None
        self.start()
        self.assertEqual((self.collect(NOW + 60), self.inbox(), len(self.box.folders["INBOX.Support"]), len(self.shown)), (0, {}, 1, 1))

    def test_a_server_without_move(self):
        self.box.old = True
        self.collect()
        self.box.folders["INBOX"][1] = [{r"\Deleted", r"\Seen"}, message(9)]     # the owner's, not to be expunged
        self.uid = 1
        self.assertEqual((self.arrive(message(10)), self.inbox(), len(self.box.folders["INBOX.Support"])), (1, {1: {r"\Deleted", r"\Seen"}}, 1))

    def test_too_many_requests_of_one_address_are_left_to_the_owner(self):
        self.collect()
        for n in range(1, 5):
            self.arrive(message(n))
        self.assertEqual(self.rows("SELECT verdict FROM mail_in WHERE thread IS NULL"), [("too_many",)])
        for n in range(5, 13):
            self.arrive(message(n))
        self.assertEqual((len(self.shown), len(self.rows("SELECT 1 FROM threads")), len(self.inbox())), (M.SORTED, S.OPEN, 9))
        self.assertEqual(self.arrive(message(20, sender="Paul <paul@example.be>")), 1)

    def test_a_closed_or_deleted_request_starts_another_and_a_message_for_the_person_tells_them(self):
        ack = self.opened()
        reply = lambda n: message(n, "Encore moi", extra=f"In-Reply-To: {ack['Message-ID']}\r\n", subject="Re: Mon répéteur")
        self.book.take(1, NOW)
        self.assertEqual((self.arrive(reply(2)), self.told), (1, [("Nouveau message", "help")]))
        self.store.manage(1, "close", NOW)
        self.assertEqual((self.arrive(reply(3)), self.messages(2)), (1, ["Mon répéteur\n\nEncore moi"]))
        self.store.manage(1, "delete", NOW)
        self.assertEqual(self.arrive(reply(6).replace(b"From: Jean Dupont <jean@", b"From: Paul <paul@")), 0)
        self.assertEqual((self.arrive(reply(4)), len(self.messages(3))), (1, 1))
        # the writer's second message, in answer to their own
        self.assertEqual((self.arrive(message(5, "J'oubliais", extra="In-Reply-To: <4@example.be>\r\n")), self.messages(3)[-1]), (1, "J'oubliais"))

    def test_an_answer_with_nothing_but_a_photo_is_not_lost(self):
        ack = self.opened()
        body = b'--b\r\nContent-Type: image/jpeg; name="a.jpg"\r\n\r\nxx\r\n--b--\r\n'
        self.assertEqual(self.arrive(message(2, kind='multipart/mixed; boundary="b"', body=body, extra=f"In-Reply-To: {ack['Message-ID']}\r\n")), 1)
        self.assertEqual(self.messages()[-1], "[Pièces jointes non lues : 1]")

    # --- out ---

    def test_a_letter_whose_end_is_unknown_never_leaves_again(self):
        """The connection falls after the last line, or the process stops before it could write that the letter left."""
        self.collect()
        self.arrive(message())
        self.out.mode = "drop"
        self.assertEqual(self.postman.deliver(NOW), 0)
        self.out.mode = ""
        self.assertEqual((self.postman.status()["unsure"], self.told), ([1], [("Lettre à vérifier", "help", 1)]))
        self.answer()
        with mock.patch.object(self.postman, "_settle", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.postman.deliver(NOW + 100)
        self.start()
        for later, told in ((110, 1), (700, 1), (801, 2), (9000, 2)):
            self.assertEqual((self.postman.deliver(NOW + later), len(self.told)), (0, told))
        self.assertEqual(len(self.out.sent), 2)
        self.assertEqual(self.rows("SELECT state, raw FROM mail_out"), [("unsure", "")] * 2)
        self.assertNotIn("sent", [step["action"] for step in self.book.steps(1)])
        self.assertEqual(self.box.folders["INBOX.Sent"], {})

    def test_two_processes_send_one_letter(self):
        self.collect()
        self.arrive(message())
        first = self.postman
        self.start()
        row, = first._due(NOW, lambda: False, lambda: False)
        self.assertEqual(self.postman.deliver(NOW), 1)
        smtp = first._mailer()
        state, error, alive = first._hand(smtp, row, NOW)
        self.assertEqual((state, first._settle(row, state, error, NOW), len(self.out.sent)), (None, 0, 1))
        smtp.quit()

    def test_what_the_server_puts_off_is_tried_again_and_what_it_refuses_is_not(self):
        self.collect()
        self.arrive(message())
        self.out.mode = "later"
        self.assertEqual((self.postman.deliver(NOW), self.postman.deliver(NOW + 59)), (0, 0))
        self.assertEqual(self.rows("SELECT state, tries, due, error FROM mail_out"), [("queued", 1, NOW + 60, "450 4.7.1")])
        self.out.mode = "never"
        self.assertEqual((self.postman.deliver(NOW + 60), self.postman.deliver(NOW + 9000)), (0, 0))
        self.assertEqual(self.rows("SELECT state, tries, raw, error FROM mail_out"), [("failed", 2, "", "550 5.1.1")])
        self.assertEqual((self.told, self.postman.status()["failed"], self.out.sent), ([("Lettre non remise", "help", 1)], [1], []))
        self.out.mode = "spam"
        self.answer()
        self.assertEqual((self.postman.deliver(NOW + 9001), self.rows("SELECT error FROM mail_out WHERE id=2")), (0, [("554 5.7.1",)]))

    def test_a_letter_put_off_for_a_day_is_given_up(self):
        self.collect()
        self.arrive(message())
        self.out.mode, now = "later", NOW
        while self.rows("SELECT 1 FROM mail_out WHERE state='queued'"):
            self.postman.deliver(now)
            now += 3600
        self.assertTrue(20 * 3600 < now - NOW < 28 * 3600)

    def test_the_limits_hold_for_the_team_and_not_for_the_owner(self):
        self.opened()
        with closing(self.store.connect()) as db, db:
            for n in range(7):
                db.execute("INSERT INTO mail_out(thread, cause, message_id, rcpt, client, raw, state, due, at) SELECT thread, ?, ?, rcpt, client, '', 'sent', 0, ? FROM mail_out WHERE id=1",
                           (f"1:x{n}", f"<x{n}@example.org>", NOW))
        self.answer()
        self.assertEqual((self.postman.deliver(NOW + 60), self.postman.status()["waiting"]), (0, 1))
        self.store.reply(1, "C’est Bastien, je regarde.", NOW + 70)
        self.assertEqual(self.postman.deliver(NOW + 71), 1)
        human = self.out.sent[-1][1]
        self.assertTrue(human.get_content().startswith("[human fr None]\nC’est Bastien"))
        self.assertEqual((human["Auto-Submitted"], human["X-Auto-Response-Suppress"]), (None, None))
        self.assertEqual({key: self.book.steps(1)[-1][key] for key in ("agent", "action", "by")}, {"agent": "owner", "action": "sent", "by": "mail"})
        self.assertEqual(self.postman.deliver(NOW + DAY + 1), 1)        # there is room again
        # and 60 a day in all
        self.arrive(message(5, sender="Paul <paul@example.be>"), now=NOW + 2 * DAY)
        with closing(self.store.connect()) as db, db:
            for n in range(60):
                db.execute("INSERT INTO mail_out(thread, cause, message_id, rcpt, client, raw, state, due, at) VALUES (1, ?, ?, 'x', ?, '', 'sent', 0, ?)",
                           (f"1:y{n}", f"<y{n}@example.org>", str(n), NOW + 2 * DAY))
        self.assertEqual((self.postman.deliver(NOW + 2 * DAY), self.postman.deliver(NOW + 3 * DAY)), (0, 1))

    def test_a_pause_keeps_the_letters_of_the_team_and_lets_the_owners_go(self):
        self.collect()
        self.arrive(message())
        self.store.reply(1, "Je regarde.", NOW)
        self.assertEqual((self.postman.deliver(NOW, paused=lambda: True), len(self.out.sent), self.postman.deliver(NOW)), (1, 1, 1))

    def test_a_pause_or_a_stop_holds_between_two_letters(self):
        self.collect()
        for n in range(1, 5):
            self.arrive(message(n, sender=f"Jean <jean{n}@example.be>"))
        self.store.reply(4, "Je regarde.", NOW)         # the owner's, last in the queue
        after = lambda n: lambda: len(self.out.sent) >= n
        self.assertEqual((self.postman.deliver(NOW, paused=after(2)), [to for to, _ in self.out.sent]), (3, ["jean1@example.be", "jean2@example.be", "jean4@example.be"]))
        self.assertEqual((self.postman.deliver(NOW, stopping=after(4)), len(self.out.sent), self.postman.status()["waiting"]), (1, 4, 1))
        self.assertEqual(self.postman.deliver(NOW), 1)

    def test_an_address_that_returns_a_letter_gets_no_more_until_it_writes(self):
        ack = self.opened()
        words = (f"--b\r\nContent-Type: text/plain\r\n\r\nSorry.\r\n--b\r\nContent-Type: message/delivery-status\r\n\r\nAction: %s\r\nStatus: 5.1.1\r\n"
                 f"--b\r\nContent-Type: text/rfc822-headers\r\n\r\nTo: {JEAN}\r\nMessage-ID: {ack['Message-ID']}\r\n--b--")
        returned = lambda n, action: message(n, words % action, sender="MAILER-DAEMON@mx.example.be", path="", kind='multipart/report; report-type=delivery-status; boundary="b"')
        self.arrive(returned(2, "delayed"))
        self.assertEqual((self.told, self.rows("SELECT state FROM mail_out")), ([], [("sent",)]))
        self.arrive(returned(3, "failed"))
        self.assertEqual((self.told, self.rows("SELECT state, error FROM mail_out")), ([("Lettre non remise", "help", 1)], [("failed", "bounced")]))
        self.assertEqual((self.inbox(), len(self.shown)), ({2: set(), 3: set()}, 1))
        self.answer()
        self.assertEqual((self.postman.deliver(NOW + 61), self.rows("SELECT state FROM mail_out WHERE id=2")), (0, [("failed",)]))
        self.arrive(message(4, "Ma boîte était pleine", extra="In-Reply-To: <1@example.be>\r\n"), now=NOW + 70)
        self.answer("Bonjour de nouveau", now=NOW + 80)
        self.assertEqual(self.postman.deliver(NOW + 81), 1)

    def test_the_message_of_a_hold_leaves_without_saying_that_the_answer_did(self):
        self.opened()
        self.book.adopt(NOW)
        self.book.next(NOW)
        self.book.hold(1, "person", NOW + 5, "Une personne vous répondra.", "nora")
        self.assertEqual((self.postman.deliver(NOW + 6), self.book.steps(1)[-1]["action"]), (1, "hold"))
        self.assertIn("[agent fr nora]", self.out.sent[-1][1].get_content())

    def test_the_words_of_the_team_arrive_whole(self):
        with mock.patch.object(team, "cast", real):
            ack = self.opened().get_content()
            self.answer("Voyez https://bemeshlink.app/#repeaters, l’onglet « Journal » :\n\n- d’abord l’antenne ;\n- puis `clock sync`.")
            self.postman.deliver(NOW + 60)
            self.store.reply(1, "Je regarde.", NOW + 70)
            self.postman.deliver(NOW + 70)
            self.store.reply(1, "Voilà.", NOW + 71, ai=True)
            self.postman.deliver(NOW + 71)
        link = re.search(r"https://bemeshlink\.app/support\?lang=fr#support=[\w-]{43}\n", ack)[0]
        agent, human, draft = (letter.get_content() for _, letter in self.out.sent[1:])
        self.assertTrue(agent.startswith(real.MENTION["fr"] + "\n\nVoyez https://bemeshlink.app/#repeaters, l’onglet « Journal » :\n\n- d’abord") and link in agent)
        self.assertTrue(human.startswith("Je regarde.\n\n") and real.MENTION["fr"] not in human)
        self.assertTrue(draft.startswith(real.DRAFT["fr"] + "\n\nVoilà.\n\n"))

    def test_long_message_ids_and_a_second_header_in_a_subject(self):
        """Before Python 3.13 the standard library encodes the long ones, and the conversation is lost."""
        outlook = "<" + "A" * 60 + "@DB9PR04MB1234.eurprd04.prod.outlook.com>"
        refs = " ".join(f"<{n}@{'h' * 60}.example>" for n in range(20))
        raw = M.compose(OWN, JEAN, "Re: a\r\nBcc: x@y.zz " + "é" * 90, "Voilà.\n", "<r1@example.org>", outlook, refs, NOW, True)
        head = raw.partition("\r\n\r\n")[0]
        self.assertTrue(raw.isascii() and f"In-Reply-To: {outlook}\r\n" in raw and max(map(len, head.split("\r\n"))) <= 998)
        self.assertNotRegex(head, r"(?m)^Bcc|=\?utf-8\?q\?=3C")
        self.assertEqual(email.message_from_string(raw)["References"].split(), [*refs.split(), outlook])
        self.assertEqual(email.message_from_string(raw)["Date"], "Wed, 23 Dec 2026 04:26:40 +0000")

    def test_an_answer_written_while_the_mailbox_is_off_waits_for_it(self):
        """The password is missing, or the team is switched off: nothing says that the letter left, and it does later."""
        self.opened()
        self.opened(n=2, sender="Paul <paul@example.be>")
        self.book.postman = None
        self.answer()
        self.store.write(re.search(r"#support=([\w-]{43})", self.out.sent[1][1].get_content())[1], "net", "Merci", NOW + 61)       # on the page, by the private link
        self.store.book = None
        for thread, words in ((1, "Je regarde."), (2, "C’est réglé."), (2, "Encore un mot.")):
            self.store.reply(thread, words, NOW + 70)
        self.assertEqual([[(step["action"], step.get("by")) for step in self.book.steps(1)][-2:], self.rows("SELECT COUNT(*) FROM mail_out WHERE state='queued' AND rcpt<>''")],
                         [[("send", "mail"), ("send", "mail")], [(4,)]])
        self.store.manage(2, "delete", NOW + 80)        # nobody waits for these two any more
        self.start()
        self.assertEqual((self.postman.status()["waiting"], self.postman.deliver(NOW + 90), self.postman.deliver(NOW + 91)), (2, 2, 0))
        self.assertEqual([(to, letter.get_content().split("\n")[:2], letter["In-Reply-To"]) for to, letter in self.out.sent[2:]],
                         [(JEAN, ["[agent fr bram]", "Il est tombé à midi."], "<1@example.be>"), (JEAN, ["[human fr None]", "Je regarde."], "<1@example.be>")])
        self.assertEqual([step["action"] for step in self.book.steps(1)][-4:], ["send", "send", "sent", "sent"])

    # --- when the mail servers do not answer ---

    def test_a_wrong_password_is_told_once_and_not_hammered(self):
        self.box.password = self.out.password = "changed"
        for later in range(0, 3600, 30):
            self.collect(NOW + later)
        self.assertEqual((self.box.logins, self.told), (1, [("Mot de passe de la boîte mail refusé",)]))
        self.collect(NOW + 3600)
        self.assertEqual((self.box.logins, len(self.told), self.postman.status()["trouble"]), (2, 1, {"imap": "password"}))
        self.box.password = PASSWORD
        self.collect(NOW + 7200)
        self.arrive(message(), now=NOW + 7230)
        self.assertEqual((self.postman.status()["trouble"], self.postman.status()["checked"]), ({}, NOW + 7230))
        self.postman.deliver(NOW + 7230)
        self.postman.deliver(NOW + 7260)
        self.assertEqual((self.out.logins, len(self.told), self.rows("SELECT state, tries FROM mail_out")), (1, 2, [("queued", 0)]))
        self.out.password = PASSWORD
        self.assertEqual(self.postman.deliver(NOW + 7230 + 3600), 1)

    def test_a_lost_connection_is_made_again(self):
        self.collect()
        self.box.broken = "UID FETCH"
        self.assertEqual((self.arrive(message()), self.postman.box, self.postman.status()["trouble"]), (0, None, {"imap": "connection"}))
        logins = self.box.logins
        self.assertEqual((self.collect(NOW + 10), self.box.logins), (0, logins))
        self.box.broken = None
        self.assertEqual((self.collect(NOW + 30), self.postman.status()["trouble"]), (1, {}))

    def test_a_copy_that_fails_is_made_later_and_only_once(self):
        self.collect()
        for n, there in ((1, False), (2, True)):       # or it was made, and only the answer was lost
            self.arrive(message(n), now=NOW + 200 * n)
            self.box.broken = "APPEND"
            self.assertEqual((self.postman.deliver(NOW + 200 * n), self.rows("SELECT state, copied FROM mail_out WHERE id=?", n)), (1, [("sent", 0)]))
            self.box.broken = None
            if there:
                self.box.folders["INBOX.Sent"][n] = [set(), self.rows("SELECT raw FROM mail_out WHERE id=?", n)[0][0].encode()]
            for later in (60, 120):
                self.assertEqual(self.postman.deliver(NOW + 200 * n + later), 0)
            self.assertEqual((len(self.out.sent), len(self.box.folders["INBOX.Sent"]), self.rows("SELECT raw, copied FROM mail_out WHERE id=?", n)), (n, n, [("", 1)]))

    def test_nothing_private_is_printed(self):
        self.opened()
        self.box.password = self.out.password = "changed"
        self.box.broken = "NOOP"
        self.out.mode = "never"
        self.answer()
        self.collect(NOW + 60)
        self.collect(NOW + 120)
        self.postman.deliver(NOW + 120)
        printed = self.printed.getvalue()
        self.assertIn("Support mail: imap password (Denied)", printed)
        for private in (JEAN, OWN, PASSWORD, "Dupont", "répéteur", "example"):
            self.assertNotIn(private, printed)

    # --- deletion ---

    def test_a_request_that_is_gone_leaves_the_mailbox_too(self):
        """Deleted by its visitor, or by its age."""
        ack = self.opened()
        self.opened(n=2, sender="Paul <paul@example.be>")
        secret = re.search(r"#support=([\w-]{43})", ack.get_content())[1]
        mine = {name: len(self.box.folders[name]) for name in ("INBOX.Support", "INBOX.Sent")}
        self.assertEqual(mine, {"INBOX.Support": 2, "INBOX.Sent": 2})
        self.postman.tidy(NOW, 90)
        self.assertEqual({name: len(self.box.folders[name]) for name in mine}, mine)
        self.store.delete(secret)
        self.postman.tidy(NOW, 90)
        self.assertEqual({name: len(self.box.folders[name]) for name in mine}, {"INBOX.Support": 1, "INBOX.Sent": 1})
        self.assertNotIn("Jean", str(self.box.folders))
        self.assertEqual(self.rows("SELECT state, error, rcpt FROM mail_out ORDER BY id"), [("sent", "gone", ""), ("sent", "", "paul@example.be")])
        logins = self.box.logins
        self.postman.tidy(NOW + DAY + 1, 90)
        self.assertEqual((self.box.logins, len(self.rows("SELECT 1 FROM mail_out")), len(self.rows("SELECT 1 FROM mail_in"))), (logins, 1, 1))
        self.store.age(NOW + 91 * DAY, 90)
        self.store.age(NOW + 182 * DAY, 90)
        self.postman.tidy(NOW + 182 * DAY, 90)
        self.assertEqual({name: len(self.box.folders[name]) for name in mine}, {"INBOX.Support": 0, "INBOX.Sent": 0})
        self.assertEqual(self.rows("SELECT * FROM mail_in") + self.rows("SELECT * FROM mail_out") + self.rows("SELECT * FROM letters"), [])

    def test_a_letter_that_was_moved_goes_with_its_request_and_the_owners_stay(self):
        for name, folder in (("the folder was renamed", "INBOX.Aide"), ("the letter was put away", "INBOX.Junk")):
            with self.subTest(name):
                self.setUp()
                ack = self.opened()
                folders = self.box.folders
                folders[folder] = {7: folders["INBOX.Support"].pop(1), 8: folders["INBOX.Sent"].pop(1),
                                   9: [set(), message(1, "Une autre lettre", sender="Paul <paul@example.be>")], 10: [set(), message(1, sender="(" * 100000)]}       # with the same number
                self.store.manage(1, "delete", NOW)
                self.postman.tidy(NOW)
                self.assertEqual((list(folders[folder]), self.postman.status()["trouble"]), ([9, 10], {}))
                self.assertEqual(self.rows("SELECT 1 FROM mail_in WHERE thread IS NOT NULL"), [])
                self.assertNotIn(ack["Message-ID"], str(folders))

    def test_the_link_is_the_same_in_every_letter_and_left_out_once_the_owner_changed_their_secret(self):
        link = re.search(r"https\S+", self.opened()["Subject"] and self.out.sent[0][1].get_content())[0]
        self.assertEqual(self.store.read(link.partition("#support=")[2])["state"], "waiting")
        self.postman = M.Postman(self.book, CONF, PASSWORD, "b" * 43, imap=self.postman.imap, smtp=self.postman.smtp)
        self.answer()
        self.postman.deliver(NOW + 60)
        self.assertIn("\nNone\n", self.out.sent[-1][1].get_content())
        self.assertNotIn(hashlib.sha256(link.encode()).hexdigest(), str(self.rows("SELECT * FROM mail_out")))

    def test_the_link_opens_the_page_in_the_language_of_the_letter(self):
        self.collect()
        for n, lang in enumerate(S.LANGS, 1):
            self.decision = {**SUPPORT, "lang": lang}
            self.assertIn(f"/support?lang={lang}#support=", self.opened(n=n, sender=f"Jean <{lang}@example.be>").get_content())

    def test_a_folder_name_that_cannot_be_sent(self):
        for name in ('a"b', "Aide é", "a\r\nA1 DELETE INBOX"):
            with self.assertRaises(ValueError):
                M.Postman(self.book, {**CONF, "mail": {**CONF["mail"], "folder": name}}, PASSWORD, "a" * 43)


if __name__ == "__main__":
    unittest.main()
