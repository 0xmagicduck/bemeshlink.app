"""The mailbox of the support team: letters come in over IMAP and become requests, answers go out over SMTP.

The mailbox is also the owner's own. So a message is left alone, unread and in INBOX, unless it is surely a person writing to the team:
``read`` and ``Postman._joins`` hold every reason to leave it, and only what passes them all is shown to the team (``sort``), which
still says whether it asks for support. What is taken is moved to the team's folder once it is in the database.

No letter may stop the ones behind it, whatever its sender wrote: what cannot be read or answered is left to the owner, and what the team
cannot sort yet waits in INBOX while the others go on.

A letter leaves at most once. It is written whole in ``mail_out`` with the answer it carries (Book.answer), marked ``sending`` before
the server gets its text, and never sent again when nobody knows how that ended (``unsure``). The tables are explained in support.py.
Written for Hostinger and for Gmail (Google Workspace), which it tells apart by team.mail.imap; the facts about their servers date from December 2026.
"""
from __future__ import annotations

import base64
import codecs
import email
import email.errors
import email.header
import email.parser
import email.policy
import hashlib
import hmac
import imaplib
import re
import smtplib
import ssl
import sys
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from email.headerregistry import Address, HeaderRegistry, UnstructuredHeader
from email.message import EmailMessage
from email.utils import format_datetime, getaddresses, make_msgid
from html.parser import HTMLParser
from itertools import islice
from threading import Lock

from .. import database
from ..api import PUBLIC_ORIGIN
from ..support import BY_MAIL, CATEGORIES, DAILY_ALL, LANGS, MESSAGE, OPEN_ALL, Refused, _text

RECEIVER = "hostinger.io"           # its receiving servers, whose word on a sender is taken; at another host no letter is ever accepted
GMAIL, GOOGLE = "imap.gmail.com", "mx.google.com"      # the same at Google: where the mailbox is, and who receives its letters
HEAD, READ, AT_ONCE = 262144, 8000, 20      # bytes fetched of a message, characters shown to the team, messages looked at in one go
SORTED = 10                         # letters of one address the team reads in 24 h: each costs a call to the model
NESTED = 30                         # times a message may hold the word "boundary": the time to read one is its lines times its levels
PATIENCE, AWAY = 600, 3 * 86400     # seconds a letter waits for the team before the owner hears of it, and without a look at INBOX before all is theirs
FALLS = 3                           # times the connection may fall on the same message
LISTED = 15                         # letters of the owner that their secretariat is shown at once
PER_ADDRESS, PER_DAY = 8, 60        # letters of the agents in 24 h, acknowledgements included; the owner's have no limit
RETRY, TRIES = (60, 300, 900, 3600), 26     # seconds before each new try of a letter put off by the server; about a day in all
TIMEOUT, LAST_ANSWER, STUCK = 30, 600, 700  # RFC 5321 4.5.3.2.6 gives a server ten minutes to accept a letter
REFUSED_S, DAY = 3600, 86400        # the password was refused: once an hour, no more
ADDRESS = re.compile(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@(?:[a-z0-9-]{1,63}\.)+[a-z0-9-]{2,63}")
MESSAGE_ID = re.compile(r"<[!#-;=?-\[\]-~]{1,250}>")       # without quote nor backslash: it goes into IMAP commands
ROBOT = re.compile(r"(?:mailer-daemon|postmaster|(?:no|do-?not|ne-?pas|niet)[-_.]?(?:reply|repondre|beantwoorden).*|bounces?(?:[-+=].*)?|owner-.*"
                   r"|.*-request|.*-bounces?)")
ANSWERS = re.compile(r"\s*(?:re|aw|antw|sv|r[ée]p|r)\s*(?:\[\d+\])?\s*:\s*", re.I)
NOT_READ = {"fr": ("[La suite de la lettre n’a pas été lue]", "[Pièces jointes non lues : {}]"),
            "nl": ("[De rest van de brief is niet gelezen]", "[Bijlagen niet gelezen: {}]"),
            "en": ("[The rest of the letter was not read]", "[Attachments not read: {}]")}


@dataclass(repr=False)      # an error may print it
class Letter:
    """What the team reads of a message. ``parents``: the messages it answers, None when it starts a conversation; ``thread``: the open
    request it belongs to, None for a new one."""
    key: str
    uid: int
    address: str
    name: str
    subject: str
    text: str
    lang: str
    attachments: int
    message_id: str
    refs: str
    parents: tuple | None
    thread: int | None = None
    client: str = ""        # who wrote it, for the limits: Postman._client, the "client" of the request it opens


class Denied(OSError):
    """The server refused the password."""


# --- reading a message; every function here must bear anything ---

def headers(raw):
    """[(name in lower case, value on one line)], in their order. Not with policy.default, which cuts odd Message-IDs. Some programs write
    a name or a subject in plain UTF-8."""
    top = email.parser.BytesHeaderParser(policy=email.policy.compat32).parsebytes(raw)
    return [(name.lower(), " ".join(value.encode("ascii", "surrogateescape").decode("utf-8", "replace").split())) for name, value in top.raw_items()]


def one(top, name):
    return next((value for key, value in top if key == name), "")


def writer(top):
    """(name, address) of who wrote a message, the address empty unless there is exactly one."""
    (name, address), *more = getaddresses([value for key, value in top if key == "from"]) or [("", "")]
    return name, "" if more else address.lower()


def _bare(value):
    """Without its quoted strings and comments."""
    while (cut := re.sub(r'"(?:[^"\\]|\\.)*"|\((?:[^()\\]|\\.)*\)', " ", value)) != value:
        value = cut
    return value


def _aligned(a, b):
    return bool(a and b) and (a == b or a.endswith("." + b) or b.endswith("." + a))


def _by(received):
    by = re.search(r"\bby ([A-Za-z0-9.-]+)", _bare(received[:4000]))
    return by[1].lower() if by else ""


def _checks(top, google):
    """(what the receiving server found out about the sender, the name of that server), from the header it put itself. The sender writes everything
    below it: at Hostinger it is above the first Received, at Google right under the one of its door, above which are only its own."""
    results = ""
    for at, (name, value) in enumerate(top):
        if google and name == "received" and _by(value) == GOOGLE:
            below = next((pair for pair in top[at + 1:] if pair[0] in ("received", "authentication-results")), ("", ""))
            # what an earlier server says it found is told in a comment, for all the mail of Microsoft: it is not Google's own word
            return re.sub(r"(^|;)\s*arc=\w+ \([^()]*\)", r"\1", below[1]) if below[0] != "received" else "", GOOGLE
        if google and name == "received" and not re.match(r"by (?:[0-9a-f]{1,4}:|10\.)", value):
            return "", ""       # it did not come in by Google's door but by an import: any door further down is the sender's own work
        if name == "received" and not google:
            return results, _by(value) if _by(value).endswith("." + RECEIVER) else ""
        if name == "authentication-results" and not results:
            results = value
    return "", ""


def verdict(top, sender, google=False):
    """Whether the receiving server vouches for the domain of ``sender``: pass, fail or none (RFC 8601, RFC 9989)."""
    results, server = _checks(top, google)
    ident, _, rest = _bare(results[:4000]).partition(";")
    ident = ident.strip().lower()
    if not ident or ident != server or len(results) > 4000:
        return "none"
    if len(re.findall(r"\bdmarc\s*=", results, re.I)) > 1:      # one of them came inside an address
        return "fail"
    domain, found = sender.rpartition("@")[2], {}
    for part in rest.split(";"):
        if method := re.match(r"\s*(spf|dkim|dmarc)\s*=\s*(\w+)(.*)", part.lower()):
            found.setdefault(method[1], []).append((method[2], dict(re.findall(r"([\w.]+)=([^\s;]+)", method[3]))))
    result, given = found.get("dmarc", [("none", {})])[0]
    if result != "none":
        return "pass" if result == "pass" and _aligned(given.get("header.from", ""), domain) else "fail"
    signed = [given.get("header.d") or given.get("header.i", "").rpartition("@")[2] for result, given in found.get("dkim", ()) if result == "pass"]
    signed += [given.get("smtp.mailfrom", "").rpartition("@")[2] for result, given in found.get("spf", ()) if result == "pass"]
    return "pass" if any(_aligned(name, domain) for name in signed) else "none"


def automatic(top, sender, domain):
    """Why a message must not be answered, or None: a machine wrote it, or many people read it (RFC 3834, 2)."""
    said = lambda name: one(top, name).lower()
    if any(key == "auto-submitted" for key, _ in top) and re.split(r"[\s;(]", said("auto-submitted"))[0] != "no":
        why = "auto"
    elif not ADDRESS.fullmatch(said("return-path").strip("<> ")):
        why = "bounce"
    elif re.split(r"[\s;]", said("precedence"))[0] in ("bulk", "list", "junk", "auto_reply"):
        why = "bulk"
    elif any(key.startswith("list-") or key in ("x-autoreply", "x-autorespond", "x-auto-reply", "feedback-id") for key, _ in top):
        why = "list"
    elif set(re.split(r"[,\s]+", said("x-auto-response-suppress"))) & {"all", "autoreply"}:
        why = "auto"
    elif sender.endswith("@" + domain):
        why = "own"
    else:
        why = "robot" if ROBOT.fullmatch(sender.partition("@")[0]) else None
    return "report" if said("content-type").startswith("multipart/report") else why


class _Words(HTMLParser):
    SKIP, BLOCK = {"script", "style", "head", "title", "template"}, {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "table", "blockquote", "hr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def _decoded(part):
    raw = part.get_payload(decode=True) or b""
    for charset in (part.get_content_charset(), "utf-8", "cp1252"):
        try:
            if codecs.lookup(charset).name != "punycode":       # made for one word, it takes seconds for a letter; "-punycode" is the same
                return raw.decode(charset)
        except (LookupError, TypeError, ValueError):
            pass
    return raw.decode("latin-1")


def _parts(message):
    """Its parts, but not those of a message attached to it."""
    yield message
    if message.get_content_maintype() == "multipart" and message.is_multipart():
        for part in message.get_payload():
            yield from _parts(part)


def _written(part):
    """Whether a part is words of the letter, and no attachment."""
    return part.get_content_type() in ("text/plain", "text/html") and part.get_content_disposition() != "attachment" and not part.get_filename()


def content(raw):
    """(text, number of attachments), the attachments unopened. A message cut at HEAD is read as far as it goes."""
    if raw.lower().count(b"boundary") > NESTED:     # the bare word: "boundary=" has other spellings
        raise ValueError("too many parts")
    texts, files = {}, 0
    for part in islice(_parts(email.message_from_bytes(raw)), 50):
        kind = part.get_content_type()
        if _written(part):
            texts.setdefault(kind, part)
        elif not kind.startswith("multipart/") and not kind.endswith("-signature"):
            files += 1
    said = _decoded(texts["text/plain"]) if "text/plain" in texts else ""
    if not said.strip() and "text/html" in texts:
        page = _Words()
        page.feed(_decoded(texts["text/html"])[:200000])
        page.close()
        said = "".join(page.out)
    return said, files


WROTE = r"(?:wrote|writes|a écrit|écrit|schreef|schreef het volgende|heeft .{0,40}geschreven|schrieb)"
QUOTE = re.compile(
    r"(?m)^(?:(?:Le|On|Op|Am)\s[^\n]{5,200}(?:\n[^\n]{1,200}){0,2}?" + WROTE + r"\s*:?\s*$"       # Gmail, Apple Mail, Thunderbird
    r"|[^\n]{3,150}\s" + WROTE + r"[^\n]{0,60}:\s*$(?=\n\s*>)"
    r"|-{2,}\s*(?:Original Message|Message d.origine|Message original|Oorspronkelijk bericht|Forwarded message|Message transféré)\s*-{2,}\s*$"
    r"|_{20,}\s*$(?=\s*\n\*?(?:De|From|Van)\s?:)"                                               # Outlook
    r"|\*?(?:De|From|Van)\s?:\*?[^\n]+\n(?:[^\n]+\n)?\*?(?:Envoyé|Date|Sent|Verzonden|Datum)\s?:)", re.I)
SIGNED = re.compile(r"(?m)^(?:-- ?$|(?:Envoyé (?:de|depuis) mon|Sent from (?:my|Outlook)|Verzonden (?:vanaf|met) mijn|Télécharger Outlook|Get Outlook)\b)", re.I)


def own_words(text):
    """An answer without what it quotes nor its signature; whole when nothing else is left."""
    head = text[:cut.start()] if (cut := QUOTE.search(text)) else text
    head = head[:cut.start()] if (cut := SIGNED.search(head)) else head
    kept = "\n".join(line for line in head.split("\n") if not line.lstrip().startswith(">")).strip()
    return kept or re.sub(r"(?m)^[> ]+", "", text).strip()


WORDS = {lang: set(words.split()) for lang, words in {
    "fr": "le la les des est je vous une pas pour dans sur avec mon ma mes que qui bonjour merci depuis plus mais être c'est j'ai ne au aux du et",
    "nl": "de het een en ik niet is van voor met mijn op dat die hoe waarom hallo dank graag geen maar naar zijn heb kan wat goedendag bij ook aan",
    "en": "the and is i you not for with my on that how why hello thanks please no but to have can what it this are of in from"}.items()}


def language(text):
    seen = re.findall(r"[a-zà-ÿ]+(?:'[a-zà-ÿ]+)?", text.lower().replace("’", "'"))[:400]
    score = {lang: sum(word in words for word in seen) for lang, words in WORDS.items()}
    best, second = sorted(score.values(), reverse=True)[:2]
    return max(score, key=score.get) if best > second else "fr"


def _clean(value, line=False):
    return _text(value, len(value), line=line, empty=True)


def _short(text, most):
    """The start of a text, without the word that the limit cuts: half an address has not the form of one any more, and nothing would take it out."""
    return text if len(text) <= most else (text[:most].rsplit(None, 1) or [""])[0]


def _header(value):
    """A header in words, on one line: an encoded one may hold a line break, and a second header after it. Nothing is left in it to decode a
    second time, which the standard library does when it writes the header of the answer."""
    try:
        value = str(email.header.make_header(email.header.decode_header(value[:2000])))
    except (LookupError, ValueError, email.errors.MessageError):
        pass
    return _short(_clean(re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+", " ", value), line=True).replace("=?", "= ?"), 200)


def read(raw, flags, own, google=False):
    """A message as a Letter without key nor uid, or the reason to leave it alone, in one word."""
    top = headers(raw)
    name, address = writer(top)
    if not ADDRESS.fullmatch(address) or len(address) > 254 or "=?" in address:
        return "sender"
    if why := automatic(top, address, own.rpartition("@")[2]):
        return why
    if verdict(top, address, google) != "pass":
        return "unverified"
    if own not in (to.lower() for _, to in getaddresses([value for name, value in top if name == "to"])):
        return "copy"
    if flags & {b"\\Answered", b"\\Flagged", b"\\Deleted", b"\\Draft"}:       # the owner has it in hand
        return "handled"
    ids = MESSAGE_ID.findall(one(top, "message-id"))
    if len(ids) != 1:
        return "id"
    subject = _header(one(top, "subject"))
    before, refs = one(top, "in-reply-to"), MESSAGE_ID.findall(one(top, "references"))
    parents = tuple(MESSAGE_ID.findall(before) if before else refs[-1:])
    answers = bool(before or one(top, "references") or ANSWERS.match(subject))
    chain = refs or (parents if len(parents) == 1 else ())
    subject = ANSWERS.sub("", subject, count=1)
    said, files = content(raw)
    said = re.sub(r" ?\n ?", "\n", re.sub(r"[^\S\n]+", " ", re.sub(r"\r\n?", "\n", said)))
    said = _clean(re.sub(r"\n{3,}", "\n\n", said))
    said = own_words(said) if answers else said
    if not said and (not files if answers else files or not subject):       # only the owner can open what is attached
        return "empty"
    refs = " ".join([*chain[:1], *chain[1:][-18:]])
    compose(own, address, "Re: " + subject, "", "<try@example.org>", ids[0], refs, 0, True)      # what cannot be answered raises here, before it costs anything
    return Letter("", 0, address, _header(name)[:80], subject, said[:READ], language(f"{subject} {said}"), files, ids[0], refs, parents if answers else None)


# --- writing one ---

class _Ids(UnstructuredHeader):
    """Message-IDs, one a line, as they came. The standard class decodes what looks encoded in them, and before Python 3.13 encodes the long
    ones, as Outlook writes them: no mail program finds the conversation again."""
    max_count = 1

    @staticmethod
    def parse(value, kwds):
        kwds.update(parse_tree=None, decoded=value)

    def fold(self, *, policy):
        return f"{self.name}: " + (policy.linesep + " ").join(self.split()) + policy.linesep


_REGISTRY = HeaderRegistry()
for _name in ("in-reply-to", "references"):
    _REGISTRY.map_to_type(_name, _Ids)
POLICY = email.policy.SMTP.clone(header_factory=_REGISTRY)


def compose(own, to, subject, words, message_id, parent, refs, now, automatic):
    letter = EmailMessage(policy=POLICY)
    letter["From"], letter["To"] = Address("BeMeshLink", addr_spec=own), Address(addr_spec=to)
    letter["Subject"] = _header(subject)
    letter["Date"], letter["Message-ID"] = format_datetime(datetime.fromtimestamp(now, timezone.utc)), message_id
    if parent:
        letter["In-Reply-To"], letter["References"] = parent, " ".join([*(known for known in refs.split() if known != parent), parent])
    if automatic:       # RFC 3834: no machine should answer it. The owner's own letters are a person's. X-AI-Generated follows no standard
        letter["Auto-Submitted"], letter["X-Auto-Response-Suppress"], letter["X-AI-Generated"] = "auto-replied", "All", "true"
    letter.set_content(words, cte="quoted-printable")
    return letter.as_bytes().decode("ascii")


# --- the mailbox ---

HUMAN = "EXISTS (SELECT 1 FROM messages m WHERE m.thread=o.thread AND m.author='human' AND o.cause=o.thread || ':' || m.id)"
GONE = "thread NOT IN (SELECT id FROM threads)"


def _ok(answer):
    """The data of an IMAP answer. A refusal is an error as well: the connection is then made again, and the folder with it."""
    kind, data = answer
    if kind != "OK":
        raise imaplib.IMAP4.error("refused")
    return [line for line in data if line is not None]


def _find(box, query):
    return sorted(int(uid) for line in _ok(box.uid("SEARCH", query)) for uid in line.split())


def _drop(box, uids):
    """For good, and only these: a plain EXPUNGE would take what the owner marked too."""
    uids = ",".join(map(str, uids))
    _ok(box.uid("STORE", uids, "+FLAGS.SILENT", r"(\Deleted)"))
    _ok(box.uid("EXPUNGE", uids))


def _codes(code, said):
    """What a server answered, without its words, which quote the address."""
    extended = re.match(rb"\s*(\d\.\d{1,3}\.\d{1,3})\b", said if isinstance(said, bytes) else str(said).encode("utf-8", "replace"))
    return f"{code} {extended[1].decode() if extended else ''}".strip()


class Postman:
    """The mailbox of a Book. ``conf``: team.settings(cfg); ``key``: the owner's secret, from which come the links and what stands for an
    address in the limits; ``imap`` and ``smtp`` open a connection (tests); ``notify(what, category=None, thread=None)`` tells the
    owner: support.Support.tell_owner.

    collect(), deliver() and tidy() each hold their own connection and may run in different threads. They deal with whatever the mail
    servers do; an error of the database goes up, and nothing is lost by it."""

    def __init__(self, book, conf, password, key, imap=None, smtp=None, notify=None):
        box = conf["mail"]
        self.book, self.store, self.password, self.notify = book, book.store, password, notify or (lambda *what: None)
        self.address, self.folder = box["address"].lower(), box["folder"]
        if not re.fullmatch(r"[ !#-\[\]-~]+", self.folder):
            raise ValueError("team.mail.folder must be plain ASCII, without quotes")
        self.domain = self.address.rpartition("@")[2]
        self.google = box["imap"].lower() == GMAIL
        self.key = hashlib.sha256(b"bemesh-support-mail-v1\0" + key.encode()).digest()
        # neither library checks a certificate unless told to; local_hostname would name this machine in every letter
        self.imap = imap or (lambda: imaplib.IMAP4_SSL(box["imap"], ssl_context=ssl.create_default_context(), timeout=TIMEOUT))
        self.smtp = smtp or (lambda: smtplib.SMTP_SSL(box["smtp"], context=ssl.create_default_context(), timeout=TIMEOUT, local_hostname=self.domain))
        self.trouble = {}           # "imap", "smtp": (what: password or connection, not before, how many in a row)
        self.box = self.checked = None      # the connection collect() keeps; when it last read the mailbox
        self.last = 0               # the last message of INBOX looked at
        self.waits = {}             # letters that the team could not sort yet, uid: (since when, or None once the owner was told; client)
        self.falls = Counter()      # uid: how many times the connection fell on it
        self.collecting, self.delivering = Lock(), Lock()
        book.postman = self

    @contextmanager
    def _reading(self):
        with closing(self.store.connect()) as db, db:
            yield db

    def _sign(self, what, value):
        return hmac.digest(self.key, f"{what}\0{value}".encode(), "sha256")

    def _client(self, address):
        return BY_MAIL + self._sign("client", address).hex()[:32]

    def _key(self, address, message_id):
        """Of a message in mail_in: the same one is never taken twice."""
        return f"{self._client(address)}:{self._sign('letter', f'{address} {message_id}').hex()[:32]}"

    def _secret(self, key):
        """Of the request a letter opened, made again for each answer to it: it is stored nowhere."""
        return base64.urlsafe_b64encode(self._sign("secret", key)).decode().rstrip("=")

    # --- connections ---

    def _late(self, server, now):
        return server in self.trouble and now < self.trouble[server][1]

    def _lost(self, server, exc, now):
        before, _, row = self.trouble.get(server, ("", 0, 0))
        what = "password" if isinstance(exc, Denied) else "connection"
        told = {trouble[0] for trouble in self.trouble.values()}
        self.trouble[server] = what, now + (REFUSED_S if what == "password" else min(30 * 2 ** row, 900)), min(row + 1, 9)
        if what != before:
            print(f"Support mail: {server} {what} ({type(exc).__name__})", file=sys.stderr, flush=True)
        if what == "password" and what not in told:
            self.notify("Mot de passe de la boîte mail refusé")

    def _login(self):
        box = self.imap()
        try:
            box.login(self.address, self.password)
            box.can = b" ".join(_ok(box.capability())).upper().split()      # imaplib keeps the list from before the login
            self._folders(box)
        except imaplib.IMAP4.abort:
            _hang_up(box)
            raise
        except (imaplib.IMAP4.error, UnicodeEncodeError) as exc:
            _hang_up(box)
            if box.state != "NONAUTH" or re.search(r"\[(?:UNAVAILABLE|LIMIT|INUSE|SERVERBUG)|Too many", str(exc)):
                raise
            raise Denied from None
        except BaseException:
            _hang_up(box)
            raise
        return box

    def _folders(self, box):
        """``box.sent`` and ``box.own``, the team's folder, both made when missing; ``box.names``, all those that open. The team's goes beside the
        folder of sent mail: at Hostinger that is under INBOX, and nothing can be made elsewhere. At Gmail, where nothing can be made beside it, it
        goes at the top; ``box.trash``, None elsewhere, is the only folder that Gmail erases from."""
        known = {}
        for line in _ok(box.list()):
            if isinstance(line, bytes) and (found := re.match(rb'\(([^)]*)\) (?:"([^"]*)"|NIL) "?(.*?)"?$', line)):
                known[found[3].decode("ascii", "replace")] = found[1].lower().split(), (found[2] or b"").decode()
        sent = next((name for name, (flags, _) in known.items() if rb"\sent" in flags), None) or next(
            (name for name, (_, mark) in known.items() if name.lower() in ("sent", f"inbox{mark}sent")), "INBOX.Sent")
        trash = next((name for name, (flags, _) in known.items() if rb"\trash" in flags), None)
        if self.google and (trash is None or sent not in known or not any(rb"\all" in flags for flags, _ in known.values())):
            raise imaplib.IMAP4.error("a folder is hidden")       # by the owner, in the settings of Gmail: a letter could not be erased
        box.trash = f'"{trash}"' if self.google else None
        def place(flag, *names):        # of the owner's letters (letters): by what it is for, else by its name
            return next((f'"{name}"' for name, (flags, _) in known.items() if flag in flags), None) or next(
                (f'"{name}"' for name, (_, mark) in known.items() if name.lower().removeprefix(f"inbox{mark}") in names), None)
        box.all, box.bin, box.archive = place(rb"\all") if self.google else '"INBOX"', place(rb"\trash", "trash"), place(rb"\archive", "archive", "archives")
        mark = "" if self.google else known.get(sent, ((), "."))[1]
        above = sent.rpartition(mark)[0] if mark else ""
        own = f"{above}{mark}{self.folder}" if above else self.folder
        box.sent, box.own = f'"{sent}"', f'"{own}"'
        box.names = [f'"{name}"' for name, (flags, _) in known.items() if not {rb"\noselect", rb"\nonexistent"} & set(flags)]
        for name in {sent, own} - set(known):
            _ok(box.create(f'"{name}"'))
            box.subscribe(f'"{name}"')      # else some mail programs do not show it

    def _mailer(self):
        smtp = self.smtp()
        try:
            smtp.login(self.address, self.password)
        except smtplib.SMTPAuthenticationError as exc:
            smtp.close()
            if exc.smtp_code // 100 != 5:
                raise
            raise Denied from None
        except UnicodeEncodeError:
            smtp.close()
            raise Denied from None
        except BaseException:
            smtp.close()
            raise
        return smtp

    # --- in ---

    def collect(self, sort, now):
        """Read what arrived since the last time: how many letters became a request, or a message of one. ``sort(letter)`` is the team's
        decision (office.py: Team.sort): {"kind": "support", "category", "lang"} takes the letter, the last two without effect on a request it goes
        on with; "legal" leaves it and tells the owner; any other kind leaves it. None: not now, for a pause or a spent budget. The letter then
        waits in INBOX, one of those that wait is tried again each time, and everything that needs no decision goes on."""
        taken, uid = 0, None
        with self.collecting:
            if self._late("imap", now):
                return 0
            try:
                if self.box is None:
                    self.box = self._inbox(now)
                else:
                    _ok(self.box.noop())
                # "n:*" always gives the last message, even one already read
                new = [uid for uid in _find(self.box, f"UID {self.last + 1}:*") if uid > self.last][:AT_ONCE]
                asleep = False
                for uid in [*list(self.waits)[:AT_ONCE], *new]:
                    if asleep and uid in self.waits:
                        continue
                    if self.falls[uid] < FALLS:
                        got = self._look(uid, sort, now, asleep)
                    else:
                        got = self._leave(uid, f"{self.box.validity}:{uid}", "unreadable", now)
                    self.falls.pop(uid, None)
                    self.last = max(self.last, uid)
                    if got is None:
                        asleep = True
                    else:
                        self.waits.pop(uid, None)
                    if got:
                        taken += 1
                        self._file(self.box)
                with self.book._writing() as db:
                    db.execute("UPDATE mail_state SET at=? WHERE address=?", (now, self.address))
                self.trouble.pop("imap", None)
                self.checked = now
                if late := [uid for uid, (since, _) in self.waits.items() if since is not None and now - since >= PATIENCE]:
                    self.waits.update({uid: (None, self.waits[uid][1]) for uid in late})
                    self.notify("Des lettres attendent l’équipe dans votre boîte mail")
            except (imaplib.IMAP4.error, OSError) as exc:
                self.falls[uid] += 1
                if self.box is not None:
                    _hang_up(self.box)
                    self.box = None
                self._lost("imap", exc, now)
        return taken

    def _inbox(self, now):
        """A connection with INBOX open. The first time ever for this address, it is read from the last message there: what came before the team is
        the owner's. So is what came while nobody looked for days."""
        box = self._login()
        try:
            _ok(box.select("INBOX"))
            box.validity = int(box.response("UIDVALIDITY")[1][0])
            with self._reading() as db:
                validity, last, at = db.execute("SELECT uidvalidity, uid, at FROM mail_state WHERE address=?", (self.address,)).fetchone() or (None, 0, now)
            away = now - at > AWAY
            if validity == box.validity and not away:
                self.last = max(self.last, last)
            else:
                self.waits.clear()
                self.falls.clear()
                # numbered anew: the last days are read again, mail_in knows what was sorted
                recent = validity and not away and _find(box, f"SINCE {imaplib.Time2Internaldate(now - AWAY)[1:12]}")
                self.last = recent[0] - 1 if recent else max(_find(box, "UID *"), default=0)
                with self.book._writing() as db:
                    self._reached(db, box, self.last, now)
                if away:
                    self.notify("Boîte mail relevée de nouveau, ce qui y est arrivé entre-temps est pour vous")
            self._file(box)
        except BaseException:
            _hang_up(box)
            raise
        return box

    def _reached(self, db, box, uid, now):
        """How far INBOX was read, for the next start: never past a letter that waits."""
        uid = min(self.waits.keys() - {uid}, default=max(uid, self.last) + 1) - 1
        db.execute("INSERT INTO mail_state(address, uidvalidity, uid, at) VALUES (?,?,?,?)"
                   " ON CONFLICT(address) DO UPDATE SET uidvalidity=excluded.uidvalidity, uid=excluded.uid, at=excluded.at", (self.address, box.validity, uid, now))

    def _look(self, uid, sort, now, asleep=False):
        """Whether a message was taken; None when the team cannot say yet, as it already did in this round when ``asleep``."""
        raw, flags = self._fetch(self.box, uid)
        try:
            letter = read(raw, flags, self.address, self.google) if raw else "gone"
        except Exception:       # a message made to break its reader must not stop the ones behind it
            letter = "unreadable"
        if letter == "report":
            self._returned(raw)
        if isinstance(letter, str):
            return self._leave(uid, f"{self.box.validity}:{uid}", letter, now)
        client = letter.client = self._client(letter.address)
        letter.uid, letter.key = uid, self._key(letter.address, letter.message_id)
        with self._reading() as db:
            why = self._joins(db, letter)
            if db.execute("SELECT 1 FROM mail_in WHERE key=?", (letter.key,)).fetchone():
                why = "again"
            elif not why and letter.thread is None and b"\\Seen" in flags:
                why = "handled"
            elif not why and db.execute("SELECT COUNT(*) FROM mail_in WHERE key LIKE ? AND at>?", (client + ":%", now - DAY)).fetchone()[0] >= SORTED:
                why = "many"
            elif not why and letter.thread is None and self._full(db, now):
                why = "full"
        # it may go on with the same person's letter that still waits
        after = why == "reply" and any(who == client and other < uid for other, (_, who) in self.waits.items())
        if why and not after:
            return self._leave(uid, letter.key, why, now)
        try:
            decision = None if after or asleep and letter.thread is None else sort(letter)
            if decision is None:
                self.waits[uid] = self.waits.pop(uid, (now, client))        # at the end: another one is tried first the next time
                return None
            kind = decision["kind"]
            if kind == "support":
                self._take(letter, decision, client, now)
                return True
        except Refused as exc:      # blocked, too many at once, or closed meanwhile
            return self._leave(uid, letter.key, exc.code, now)
        except database.errors():
            raise
        except Exception as exc:    # whatever it is, it must not come back every minute, nor be paid again
            print(f"Support mail: a letter left unread ({type(exc).__name__})", file=sys.stderr, flush=True)
            return self._leave(uid, letter.key, "unreadable", now)
        self._leave(uid, letter.key, kind, now)
        if kind == "legal":
            self.notify("Lettre juridique dans votre boîte mail", "privacy")
        return False

    def _full(self, db, now):
        """Whether Store._create would refuse one more letter: known before the team is paid to read it."""
        today, = db.execute("SELECT COUNT(*) FROM made WHERE client LIKE ? AND at>?", (BY_MAIL + "%", now - DAY)).fetchone()
        return self.store._open(db, True) >= OPEN_ALL // 2 or today >= DAILY_ALL // 2

    @staticmethod
    def _fetch(box, uid, size=HEAD):
        """(the start of a message, its flags); (None, …) for one that is gone. PEEK: it stays unread."""
        data = _ok(box.uid("FETCH", str(uid), f"(UID FLAGS BODY.PEEK[]<0.{size}>)"))
        for part, after in zip(data, [*data[1:], b""]):
            if isinstance(part, tuple) and b"BODY[" in part[0]:
                return part[1], set(imaplib.ParseFlags(part[0] + (after if isinstance(after, bytes) else b"")))
        return None, set()

    def _leave(self, uid, key, why, now):
        """Keep nothing of a message but that it was looked at, and why it was left."""
        with self.book._writing() as db:
            db.execute("INSERT INTO mail_in(key, at, uidvalidity, uid, verdict) VALUES (?,?,?,?,?) ON CONFLICT(key) DO NOTHING",
                       (key, now, self.box.validity, uid, why))
            self._reached(db, self.box, uid, now)
        return False

    def _joins(self, db, letter):
        """Find the request a letter goes on with: ``thread``, None when it opens one. "reply" when it answers something else than a letter of the
        team to that same address, or the person's own: then it is the owner's correspondence, or somebody else's."""
        mine = []
        for parent in letter.parents or ():
            rows = db.execute("SELECT o.thread, o.client, l.address FROM (SELECT thread, client FROM mail_out WHERE message_id=?"
                              " UNION ALL SELECT thread, '' FROM mail_in WHERE message_id=? AND thread IS NOT NULL) o LEFT JOIN letters l ON l.thread=o.thread",
                              (parent, parent)).fetchall()
            found = [thread for thread, client, address in rows if letter.address == address
                     or address is None and hmac.compare_digest(client, self._client(letter.address))]
            if not found:
                return "reply"
            mine += found
        if letter.parents is not None and not mine:
            return "reply"
        for thread in sorted(mine, reverse=True):
            if db.execute("SELECT 1 FROM threads WHERE id=? AND state<>'closed'", (thread,)).fetchone():
                letter.thread = thread
                break
        return None

    def _take(self, letter, decision, client, now):
        """Write a letter where the requests of the site are, all at once: the message, who to answer, the acknowledgement, and how far the
        mailbox was read."""
        lang = decision.get("lang") if decision.get("lang") in LANGS else letter.lang
        rest, files = NOT_READ[lang]
        words = letter.text if letter.thread else "\n\n".join(filter(None, (letter.subject, letter.text)))
        attached = files.format(letter.attachments) if letter.attachments else ""
        room = MESSAGE - len(rest) - len(attached) - 4
        words = "\n\n".join(filter(None, (words if len(words) <= room else f"{words[:room]}\n{rest}", attached)))
        waits = False
        with self.book._writing() as db:
            if letter.thread:
                thread = letter.thread
                found = self.store._by_id(db, thread)
                self.store._write(db, found, client, _text(words, MESSAGE), now)
                waits = db.execute("SELECT 1 FROM cases WHERE thread=? AND stage='person'", (thread,)).fetchone()
            else:
                thread, _ = self.store._create(db, self._secret(letter.key), client, {
                    "category": decision["category"] if decision.get("category") in CATEGORIES else "other", "lang": lang, "message": _text(words, MESSAGE),
                    "contact": letter.address, "context": {}, "transcript": []}, now)
            db.execute("INSERT INTO mail_in(key, at, uidvalidity, uid, thread, message_id, refs, verdict) VALUES (?,?,?,?,?,?,?,'support')",
                       (letter.key, now, self.box.validity, letter.uid, thread, letter.message_id, letter.refs))
            db.execute("INSERT INTO letters(thread, key, address, name, subject, message_id, refs) VALUES (?,?,?,?,?,?,?)"
                       " ON CONFLICT(thread) DO UPDATE SET subject=excluded.subject, message_id=excluded.message_id, refs=excluded.refs",
                       (thread, client, letter.address, letter.name, letter.subject, letter.message_id, letter.refs))
            db.execute("UPDATE mail_out SET error='returned' WHERE client=? AND error='bounced'", (client,))      # the address works
            if not letter.thread:
                self.queue(db, thread, None, "ack", now)
            self._reached(db, self.box, letter.uid, now)
        if waits:
            self.notify("Nouveau message", found["category"])

    def _file(self, box):
        """Move what was taken to the team's folder, what a stop left behind too."""
        with self._reading() as db:
            rows = db.execute("SELECT key, uidvalidity, uid, message_id FROM mail_in WHERE thread IS NOT NULL AND filed=0").fetchall()
        for key, validity, uid, message_id in rows:
            for uid in [uid] if validity == box.validity else _find(box, f'HEADER Message-ID "{message_id}"'):
                _ok(box.uid("STORE", str(uid), "+FLAGS.SILENT", r"(\Seen)"))
                if b"MOVE" in box.can:
                    _ok(box.uid("MOVE", str(uid), box.own))
                else:
                    _ok(box.uid("COPY", str(uid), box.own))
                    _drop(box, [uid])
            with self.book._writing() as db:
                db.execute("UPDATE mail_in SET filed=1 WHERE key=?", (key,))

    def _returned(self, raw):
        """A mail server gives up on one of our letters: it says which by its Message-ID, that only the addressee has."""
        if not re.search(rb"(?im)^action:\s*failed", raw):      # else it is only late
            return
        for message_id in set(re.findall(rb"<[!#-;=?-\[\]-~]{1,250}@" + re.escape(self.domain).encode() + rb">", raw.replace(b"=\r\n", b""))):
            with self.book._writing() as db:
                row = db.execute("SELECT id, thread FROM mail_out WHERE message_id=? AND state IN ('sent', 'unsure')", (message_id.decode(),)).fetchone()
                if row:
                    db.execute("UPDATE mail_out SET state='failed', error='bounced' WHERE id=?", (row[0],))
            if row:
                self._tell("Lettre non remise", row[1])

    def _tell(self, what, thread):
        with self._reading() as db:
            row = db.execute("SELECT category FROM threads WHERE id=?", (thread,)).fetchone()
        if row:
            self.notify(what, row[0], thread)

    # --- out ---

    def queue(self, db, thread, message, kind, now):
        """Write the letter that carries a message to who wrote to the team, in the transaction that writes the message. ``kind``: agent, human
        (the owner), or ack, without a message. The words are cast.letter(kind, lang, body, link, agent) -> (start of the subject, text);
        ``link`` is None when the owner's secret changed since."""
        from . import cast
        address, subject, parent, refs, lang, digest = db.execute(
            "SELECT l.address, l.subject, l.message_id, l.refs, t.lang, t.secret FROM letters l JOIN threads t ON t.id=l.thread WHERE l.thread=?", (thread,)).fetchone()
        body, author, ai = (db.execute("SELECT body, author, ai FROM messages WHERE id=?", (message,)).fetchone() if message else None) or ("", "agent:lotte", 0)
        secrets = (self._secret(key) for key, in db.execute("SELECT key FROM mail_in WHERE thread=?", (thread,)).fetchall())
        secret = next((one for one in secrets if hashlib.sha256(one.encode()).hexdigest() == digest), None)
        link = secret and f"{PUBLIC_ORIGIN}/support?lang={lang}#support={secret}"
        start, words = cast.letter("draft" if kind == "human" and ai else kind, lang, body, link, author.partition(":")[2] or None)
        message_id = make_msgid(domain=self.domain)
        raw = compose(self.address, address, start + subject, words, message_id, parent, refs, now, kind != "human")
        db.execute("INSERT INTO mail_out(thread, cause, message_id, rcpt, client, raw, due, at) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(cause) DO NOTHING",
                   (thread, f"{thread}:{message or 'ack'}", message_id, address, self._client(address), raw, now, now))

    def _unwritten(self, db, now):
        """Write the letters asked for while there was no mailbox: support.py, Store._carry, left a row without a text."""
        for letter, thread, message, author in db.execute("SELECT o.id, m.thread, m.id, m.author FROM mail_out o JOIN messages m ON o.cause=m.thread || ':' || m.id"
                                                          " WHERE o.state='queued' AND o.raw='' ORDER BY o.id").fetchall():
            db.execute("DELETE FROM mail_out WHERE id=?", (letter,))
            self.queue(db, thread, message, "human" if author == "human" else "agent", now)

    def deliver(self, now, paused=lambda: False, stopping=lambda: False):
        """Send the letters that are due: how many left. Both are asked before each letter: ``paused`` for the owner's only, ``stopping`` for none,
        and they leave after the next start. Those of the agents that are over the limits wait until there is room again."""
        sent = 0
        with self.delivering:
            with self._reading() as db:
                if not db.execute("SELECT 1 FROM mail_out WHERE state IN ('queued', 'sending') OR state='sent' AND copied=0 AND raw<>'' LIMIT 1").fetchone():
                    return 0
            with self.book._writing() as db:
                stuck = db.execute("SELECT id, thread FROM mail_out WHERE state='sending' AND at<=?", (now - STUCK,)).fetchall()
                db.execute("UPDATE mail_out SET state='unsure', raw='', error='interrupted' WHERE state='sending' AND at<=?", (now - STUCK,))
                self._unwritten(db, now)
            for _, thread in stuck:
                self._tell("Lettre à vérifier", thread)
            smtp = None
            try:
                for row in () if self._late("smtp", now) else self._due(now, paused, stopping):
                    if smtp is None:
                        smtp = self._mailer()
                    else:
                        smtp.rset()
                    state, error, alive = self._hand(smtp, row, now)
                    sent += self._settle(row, state, error, now)
                    if not alive:
                        raise smtplib.SMTPServerDisconnected
                if smtp:
                    self.trouble.pop("smtp", None)
            except (smtplib.SMTPException, OSError) as exc:
                self._lost("smtp", exc, now)
            finally:
                if smtp:
                    _hang_up_smtp(smtp)
            self._copy(now)
        return sent

    def _due(self, now, paused, stopping):
        """The letters to send now, oldest first. A letter of the agents to an address that returned one is given up."""
        with self._reading() as db:
            rows = db.execute(f"SELECT id, thread, cause, rcpt, client, raw, tries, {HUMAN} FROM mail_out o WHERE state='queued' AND due<=? AND raw<>''"
                              " ORDER BY id", (now,)).fetchall()
            if not rows:
                return
            count = Counter(client for client, in db.execute(f"SELECT client FROM mail_out o WHERE at>? AND state IN ('sending', 'sent', 'unsure')"
                                                             f" AND NOT {HUMAN}", (now - DAY,)).fetchall())
            dead = {client for client, in db.execute("SELECT DISTINCT client FROM mail_out WHERE error='bounced'").fetchall()}
        for *row, human in rows:
            if stopping():
                return
            row = dict(zip(("id", "thread", "cause", "rcpt", "client", "raw", "tries"), row), claimed=False)
            if not human:
                if row["client"] in dead:
                    self._settle(row, "failed", "undeliverable", now)
                    continue
                if paused() or count[row["client"]] >= PER_ADDRESS or count.total() >= PER_DAY:
                    continue
                count[row["client"]] += 1
            yield row

    def _hand(self, smtp, row, now, claim=None):
        """Give a letter to the server: (its state, the server's codes, whether the connection still stands). Command by command, as send_message()
        raises the same error before the letter is out of our hands and after. ``claim()``, for a letter that is not in mail_out: whether it is still to leave."""
        state = "queued"
        try:
            for command, value in ((smtp.mail, self.address), (smtp.rcpt, row["rcpt"])):
                code, said = command(value)
                if code // 100 != 2:
                    return "failed" if code // 100 == 5 else "queued", _codes(code, said), code != 421
            if claim:
                row["claimed"] = claim()
            else:
                with self.book._writing() as db:
                    row["claimed"] = db.execute("UPDATE mail_out SET state='sending', at=? WHERE id=? AND state='queued'", (now, row["id"])).rowcount == 1
            if not row["claimed"]:      # another process has it, or the request was just deleted
                return None, "", True
            state = "unsure"
            smtp.sock.settimeout(LAST_ANSWER)
            code, said = smtp.data(row["raw"])
            smtp.sock.settimeout(TIMEOUT)
            return {2: "sent", 4: "queued", 5: "failed"}.get(code // 100, "unsure"), _codes(code, said), code != 421
        except smtplib.SMTPResponseException as exc:        # the DATA command itself was refused: nothing left
            return "failed" if exc.smtp_code // 100 == 5 else "queued", _codes(exc.smtp_code, exc.smtp_error), exc.smtp_code != 421
        except (smtplib.SMTPException, OSError) as exc:
            return state, type(exc).__name__, False

    def _settle(self, row, state, error, now):
        """Write what became of a letter: 1 when it left, else 0."""
        if state is None:
            return 0
        tries = row["tries"] + 1
        if state == "queued" and tries >= TRIES:
            state = "failed"
        with self.book._writing() as db:
            db.execute("UPDATE mail_out SET state=?, error=?, tries=?, due=?, raw=CASE WHEN ?=1 THEN raw ELSE '' END WHERE id=? AND state=?",
                       (state, "" if state == "sent" else error, tries, now + RETRY[min(tries, len(RETRY)) - 1], int(state in ("queued", "sent")),
                        row["id"], "sending" if row["claimed"] else "queued"))
            message = row["cause"].partition(":")[2]
            if state == "sent" and message.isdigit():
                # the message of a hold has no "send" step: what the visitor waits for is still to come
                step = db.execute("SELECT s.agent FROM messages m JOIN steps s ON s.thread=m.thread AND s.at=m.at AND s.action='send' WHERE m.id=?",
                                  (int(message),)).fetchone()
                if step:
                    self.store._step(db, row["thread"], step[0], "sent", now, by="mail")
        if state in ("failed", "unsure"):
            self._tell("Lettre non remise" if state == "failed" else "Lettre à vérifier", row["thread"])
        return int(state == "sent")

    def _copy(self, now):
        """File what left with the sent mail, as a mail program does. A copy that fails is made later, and never sends anything."""
        with self._reading() as db:
            rows = db.execute("SELECT id, message_id, raw, at FROM mail_out WHERE state='sent' AND copied=0 AND raw<>'' ORDER BY id").fetchall()
        if not rows or self._late("imap", now):
            return
        box = None
        try:
            box = self._login()
            _ok(box.select(box.sent, readonly=True))
            for letter, message_id, raw, at in rows:
                if not self.google and not _find(box, f'HEADER Message-ID "{message_id}"'):       # Gmail files itself what it sends
                    _ok(box.append(box.sent, r"(\Seen)", imaplib.Time2Internaldate(at), raw.encode()))
                with self.book._writing() as db:
                    db.execute("UPDATE mail_out SET copied=1, raw='' WHERE id=?", (letter,))
        except (imaplib.IMAP4.error, OSError) as exc:
            self._lost("imap", exc, now)
        finally:
            if box:
                _hang_up(box)

    # --- the owner's own letters, for their secretariat (secretary.py): no agent of the visitors comes here, and nothing is ever erased ---

    @contextmanager
    def _mine(self, writing=False):
        """A connection on the owner's letters: at Gmail all but the trash and the spam, elsewhere INBOX."""
        box = self._login()
        try:
            _ok(box.select(box.all, readonly=not writing))
            box.validity = int(box.response("UIDVALIDITY")[1][0])
            yield box
        finally:
            _hang_up(box)

    def _seen(self, box, ref, size):
        """(number in the folder, start of the letter, flags) of a letter by the ``ref`` of letters(). LookupError: it is not there any more."""
        validity, _, uid = ref.partition("-")
        raw, flags = self._fetch(box, int(uid), size) if (validity, uid.isdecimal()) == (str(box.validity), True) else (None, set())
        if raw is None:
            raise LookupError("cette lettre n’est plus là")
        return int(uid), raw, flags

    def _about(self, ref, raw, flags):
        top = headers(raw)
        name, address = writer(top)
        back = [one.lower() for _, one in getaddresses([value for key, value in top if key == "reply-to"])]
        ids = MESSAGE_ID.findall(one(top, "message-id"))
        return {"ref": ref, "name": _short(_header(name), 80), "address": address, "back": back[0] if len(back) == 1 else address, "to": len(getaddresses([value for key, value in top if key == "to"])), "subject": _header(one(top, "subject")),
                "date": one(top, "date")[:60], "unread": b"\\Seen" not in flags, "answered": b"\\Answered" in flags, "id": ids[0] if len(ids) == 1 else None,
                "refs": " ".join(MESSAGE_ID.findall(one(top, "references"))[-18:])}

    def _requested(self, found):
        """Whether a letter is of a request, received or sent: it goes with it, and whoever may read the request reads it there."""
        with self._reading() as db:
            return db.execute("SELECT 1 FROM mail_in WHERE message_id=? AND thread IS NOT NULL UNION ALL SELECT 1 FROM mail_out WHERE message_id=?", (found["id"] or "-",) * 2).fetchone() is not None

    def letters(self, which, words, now):
        """The owner's last letters, newest first: the "unread" ones, those of INBOX for two weeks ("recent"), or what is found for ``words`` ("search"). Not those of a request."""
        if which == "search":
            query = f"CHARSET UTF-8 {'X-GM-RAW' if self.google else 'TEXT'}"      # shortcut: the words are one phrase anywhere but at Gmail, one search a word when the mailbox moves
        elif self.google:
            query = f'X-GM-RAW "in:inbox {"is:unread" if which == "unread" else "newer_than:14d"}"'
        else:
            query = "UNSEEN" if which == "unread" else f"SINCE {imaplib.Time2Internaldate(now - 14 * DAY)[1:12]}"
        with self._mine() as box:
            if which == "search":
                box.literal = " ".join(words.split()).encode()      # apart from the command, which no word can then end
            out = []
            for uid in _find(box, query)[:-LISTED - 1:-1]:
                raw, flags = self._fetch(box, uid, 16384)
                if raw is not None:
                    found = self._about(f"{box.validity}-{uid}", raw, flags)
                    if self._requested(found):
                        continue
                    if self.google and found["id"] and not found["answered"]:       # whoever answers on Gmail's page may leave no flag
                        found["answered"] = bool(_find(box, f'FROM "{self.address}" HEADER In-Reply-To "{found["id"]}"'))
                    out.append(found)
            return out

    def opened(self, refs):
        """Some of them, each with its ``text`` and how many ``files`` are attached. They stay unread."""
        with self._mine() as box:
            found = [(ref, *self._seen(box, ref, HEAD)[1:]) for ref in refs]
        out = []
        for ref, raw, flags in found:
            if self._requested(top := self._about(ref, raw, flags)):
                raise LookupError("cette lettre est dans une demande")
            try:
                said, files = content(raw)
                # fetched in part: it is the text that lacks its end, or an attachment behind it
                cut = len(raw) >= HEAD and (not said.strip() or _written([*islice(_parts(email.message_from_bytes(raw)), 50)][-1]))
                said = _short(said, len(said) - cut)
            except Exception:       # a message made to break its reader
                said, files, cut = "[…]", 0, True
            said = re.sub(r" ?\n ?", "\n", re.sub(r"[^\S\n]+", " ", re.sub(r"\r\n?", "\n", said)))
            said = _clean(re.sub(r"\n{3,}", "\n\n", said))
            out.append({**top, "text": _short(said, READ), "cut": cut or len(said) > READ, "files": files})
        return out

    def arrange(self, refs, how, claim):
        """Mark letters "read" or "unread", "archive" them or put them in the "trash": False when ``claim()`` says that it is not to do any more."""
        with self._mine(writing=True) as box:
            uids = ",".join(str(self._seen(box, ref, 1)[0]) for ref in refs)
            place = {"trash": box.bin, "archive": None if self.google else box.archive}.get(how)
            if how in ("trash", "archive") and not (self.google and how == "archive") and not (place and b"MOVE" in box.can):
                raise LookupError("cette boîte n’a pas de dossier pour cela")
            if not claim():
                return False
            if how in ("read", "unread"):
                _ok(box.uid("STORE", uids, "+FLAGS.SILENT" if how == "read" else "-FLAGS.SILENT", r"(\Seen)"))
            elif place:
                _ok(box.uid("MOVE", uids, place))
            else:       # at Gmail a letter is archived when it has not the label of INBOX any more
                _ok(box.uid("STORE", uids, "-X-GM-LABELS", r"(\Inbox)"))
            return True

    def post(self, to, raw, now, claim):
        """Hand over a letter of the owner's, once: (its state, the server's codes), as _hand(). An error raised before ``claim()`` was asked means that nothing left."""
        smtp = self._mailer()
        try:
            return self._hand(smtp, {"rcpt": to, "raw": raw}, now, claim)[:2]
        finally:
            _hang_up_smtp(smtp)

    def keep(self, raw, ref, now):
        """What a mail program does once a letter left: a copy with the sent mail, and a mark on the one that it answers. An error means that there is no copy."""
        with self._mine(writing=True) as box:
            if not self.google:
                _ok(box.append(box.sent, r"(\Seen)", imaplib.Time2Internaldate(now), raw.encode()))
            try:
                if ref:
                    _ok(box.uid("STORE", str(self._seen(box, ref, 1)[0]), "+FLAGS.SILENT", r"(\Answered)"))
            except (LookupError, imaplib.IMAP4.error, OSError):     # filed since, or the connection: only the mark is missing
                pass

    # --- what must go, and what the owner sees ---

    def tidy(self, now, days=None):
        """Take out of the mailbox, for good, the letters of the requests that are gone: deleted, or past the days that Store.age counts, so
        that ``days`` has no use here. What is still in the database about them goes a day later: until then it counts in the limits."""
        with self._reading() as db:
            came = db.execute(f"SELECT key, message_id FROM mail_in WHERE thread IS NOT NULL AND filed=1 AND {GONE}").fetchall()
            went = db.execute(f"SELECT id, message_id FROM mail_out WHERE state<>'sending' AND error<>'gone' AND {GONE}").fetchall()
        if (came or went) and not self._late("imap", now):
            box = None
            try:
                box = self._login()
                for folder, rows, done in ((box.own, came, "DELETE FROM mail_in WHERE key=?"), (box.sent, went, "UPDATE mail_out SET error='gone' WHERE id=?")):
                    for row, message_id in rows:
                        self._erase(box, folder, message_id, row if folder == box.own else None)
                        with self.book._writing() as db:
                            db.execute(done, (row,))
            except (imaplib.IMAP4.error, OSError) as exc:
                self._lost("imap", exc, now)
            finally:
                if box:
                    _hang_up(box)
        with self.book._writing() as db:
            db.execute(f"DELETE FROM mail_out WHERE error='gone' AND at<=? AND {GONE}", (now - DAY,))

    def _erase(self, box, folder, message_id, key):
        """Take a letter out of ``folder`` or, when it is not there, of wherever the owner moved it or renamed the folder to. A stranger chooses the
        Message-ID of theirs: outside the team's folder only the one with the same ``key`` goes, never a letter of the owner's with that number."""
        def there(name):
            uids = _find(box, f'HEADER Message-ID "{message_id}"')
            return [uid for uid in uids if self._is(self._fetch(box, uid)[0], message_id, key)] if name != folder and key else uids
        for name in [folder, *(name for name in box.names if name != folder)]:
            if name == folder:
                _ok(box.select(name))
            elif box.select(name)[0] != "OK":       # one of the owner's that does not open
                continue
            if uids := there(name):
                if box.trash not in (None, name):       # elsewhere Gmail only takes the label off, and the letter stays in All Mail
                    _ok(box.uid("MOVE", ",".join(map(str, uids)), box.trash))
                    _ok(box.select(box.trash))
                    if not (uids := there(box.trash)):
                        raise imaplib.IMAP4.error("not in the trash yet")       # looked for again in an hour, there too
                _drop(box, uids)
                return

    def _is(self, raw, message_id, key):
        try:
            return self._key(writer(headers(raw))[1], message_id) == key
        except Exception:       # a message made to break its reader
            return False

    def status(self):
        """For /admin, without a name nor an address but the mailbox's: ``trouble`` {"imap" or "smtp": "password" or "connection"}, ``checked``, when
        INBOX was last read; ``waiting``, how many letters wait to leave; ``unread``, how many wait in INBOX until the team can sort them;
        ``unsure`` and ``failed``, the open requests with a letter that may not have arrived, or did not; ``left``, how many messages were left
        alone, by reason."""
        with self._reading() as db:
            waiting, = db.execute("SELECT COUNT(*) FROM mail_out WHERE state='queued'").fetchone()
            rows = db.execute("SELECT DISTINCT o.state, o.thread FROM mail_out o JOIN threads t ON t.id=o.thread"
                              " WHERE o.state IN ('unsure', 'failed') AND t.state<>'closed' ORDER BY o.thread").fetchall()
            left = db.execute("SELECT verdict, COUNT(*) FROM mail_in WHERE thread IS NULL GROUP BY verdict").fetchall()
        return {"address": self.address, "trouble": {server: trouble[0] for server, trouble in self.trouble.items()}, "checked": self.checked,
                "waiting": waiting, "unread": len(self.waits), **{state: [thread for kind, thread in rows if kind == state] for state in ("unsure", "failed")},
                "left": dict(tuple(row) for row in left)}


def _hang_up_smtp(smtp):
    try:
        smtp.quit()     # what left is settled: how this ends changes nothing
    except (smtplib.SMTPException, OSError):
        pass


def _hang_up(box):
    try:
        box.shutdown()
    except OSError:
        pass
