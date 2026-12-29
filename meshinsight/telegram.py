"""The owner's Telegram (serve --support-telegram): a bot writes to them when a request needs a person, and their answer leaves from there.

Everything it does is also in /admin, and nothing is lost while Telegram is away: what to tell is read from the requests themselves (support.py),
each time, never from a list in memory. Two threads: one asks Telegram what the owner wrote (``listen``, getUpdates, since nothing of ours is open to
Telegram), the other says what there is to say and erases what must go (``send``). Works without the team of agents: then every request is the owner's.

A message of the bot is posted with its title alone, and gets its text once its number is in the database: one whose number was lost on the way
(a crash, an answer that never came) then holds nothing of a request, since nobody could ever erase it. The bot belongs to one account, known by
its number, linked with a code from /admin; to anybody else it says nothing, and nothing of what they write is kept. The tables are explained in
support.py: SCHEMA. The key is in the address of each call to Telegram, so no error of urllib leaves ``Bot._call``.

With ``support.secretary``, what the owner writes outside of a request goes to their secretariat (team/secretary.py), which answers in two threads of its own.
"""
from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event, Thread

from . import database
from .api import PUBLIC_ORIGIN
from .support import ANSWERED, CATEGORIES, REPORTS, Refused
from .team import guard, phone
from .team.store import Book

KEY_FILE = "/etc/brumesh/telegram.key"
KEY = re.compile(r"\d{5,20}:[\w-]{20,100}", re.A)
ORIGIN = "https://api.telegram.org"
LIMIT = 4096                    # of a message, in UTF-16 units, as Telegram counts everything
LONG, TIMEOUT = 50, 20          # seconds: that Telegram may keep a question for news, that any other call may take
IDLE, SUMMARY = 30, 20          # seconds between two looks at the requests, and that the summaries of one look may take
LONGEST = 300                   # seconds between two tries while Telegram is away
CODE_S, THEIRS_S = 600, 48 * 3600       # a code is good for that long; a bot may delete the owner's message for that long
KEPT_S = 86400                  # and one that went to nobody is left to them for that long, to copy it
FRESH = 2 * 86400               # Telegram keeps an update for a day, and after a week of silence numbers them anew: then an old number says nothing
MANY = 5                        # requests to tell at once, above which one message counts them
ADMIN = "/\u2060admin"         # with nothing in between, Telegram would make a command of it
OPEN = {"text": "Ouvrir dans /admin", "url": f"{PUBLIC_ORIGIN}/admin#support"}
GIVE = {"text": "Rendre à l’équipe", "callback_data": "give"}

START = re.compile(r"/start(?:@\w+)? ([\w-]{22})", re.A)
COMMAND = re.compile(r"/([a-z]\w*)(?:@\w+)?", re.I)
HELP = ("Répondez au message d’une demande dans cette conversation (sur iPhone, glissez-le vers la gauche), pas depuis la notification, et votre texte part à la personne ;"
        " /absent coupe le son, /dispo le remet, /aide redit cette phrase.")
LOST = "Rien n’est parti"      # begins what is said with the sound: whoever answered from a notification does not look at the conversation
SAY = {
    "linked": "Ce compte est relié : les demandes qui ont besoin d’une personne arrivent ici. " + HELP,
    "replaced": f"Un autre compte est maintenant relié à ce bot, qui ne vous écrira plus. Si ce n’est pas vous, déliez-le dans {ADMIN}, puis changez sur le serveur le mot de passe de {ADMIN}.",
    "absent": "Vous êtes absent : les messages arrivent sans son.", "dispo": "Vous êtes disponible : les messages arrivent avec le son.",
    "edited": "Une correction ne part jamais : pour écrire à la personne, répondez de nouveau au message de la demande.",
    "command": f"{LOST} : un message fait d’un seul mot après / est une commande, et le bot connaît /absent, /dispo et /aide.",
    "alone": f"{LOST} : répondez au message d’une demande qui existe encore, dans la conversation et pas depuis la notification, pour que je sache à qui écrire.",
    "text": f"{LOST} : seul du texte peut être envoyé.",
    "form": f"{LOST} : envoyez votre réponse sans mise en forme, ni liste, ni titre, ni tableau."}
SERVICE = ("pinned_message", "message_auto_delete_timer_changed", "chat_background_set")       # messages that Telegram writes in the owner's name
# what tell_owner says of a request that waits for the owner, which this module finds by itself
OF_REQUESTS = ("Demande pour vous", "Nouvelle demande", "Nouveau message", "Signalement")

# Why the owner has a request (cases.why), in their words.
REASONS = {"person": "La personne veut un humain", "legal": "Question juridique", "security": "Question de sécurité", "proof": "Propriété à prouver",
           "unsure": "L’équipe n’a pas de réponse sûre", "limit": "Limite de l’équipe atteinte"}
CAME = {"site": "Reçue sur le site", "mail": "Reçue par e-mail", "phone": "Reçue par téléphone"}       # as Book.case: by
TONGUES = {"fr": "français", "nl": "néerlandais", "en": "anglais"}
# The requests of which Telegram gets only the number, the subject, the reason and the link: by subject (support.CATEGORIES), by any reason they were
# ever left to the owner for (cast.WHY; a person who is threatened is under "security"), the reports made elsewhere on the site (support.REPORTS), and by the words
# that the telephone knows for distress, danger and a minor (phone.URGENT, phone.WORDS), whatever way the request came. The choice is all in _sensitive.
SUBJECTS, WHYS = ("privacy", "security"), ("legal", "security", "proof")
ALARMS = {**phone.URGENT, "child": phone.WORDS["child"]}
# These words are for the ear. Typed, they come with slips, and in ways that nobody has on the telephone: each is put in words that the lists know, on folded text
_AGE = r"([5-9]|1[0-7]) (?:ans|jaar(?: oud)?|years old)"
TYPED = [(re.compile(typed), known) for typed, known in (
    (r"(?<=\d)(?=(?:ans|jaar)\b)", " "), (r"\b(\d\d?) ?(?:yo|y/o|yrs?(?: old)?|years? old)\b", r"\1 years old"), (rf"\({_AGE}\)|, ?{_AGE}\W*$|\bsuis agee? de {_AGE}\b", r". i'm \1\2\3 years old. "),
    (r"\bj ?ai\b|\bg(?= ?\d\d? ans\b)", "j'ai"), (r"\bj[' ]?(?=v(?:ais?|eu[xt]?|oudrais?)\b)", "je "), (r"\bje veut?\b", "je veux"), (r"\bmour+ire?\b", "mourir"),
    (r"(?<!ce qui )\b(?:me|m'a|m'ont|nous ont) (?:(?:menac|frapp|agress|viol)(?:ent|ee?s?)|bat|battent|battue?s?)\b|\bmenace(?:nt)? de (?:me|nous)\b|\b(?:va|vont|veut|veulent) (?:me|nous) (?:tuer|frapper|battre|violer)\b", "il me menace"),
    (r"(?<!\w)'?k ben\b", "ik ben"), (r"\b(?:dreigt|dreigde|bedreigt|bedreigde|slaat|sloeg|mishandelt) (?:me|mij|ons)\b", "ik word bedreigd"),
    (r"\bi ?m\b", "i'm"), (r"\bmy self\b", "myself"),
    (r"\bthreaten(?:s|ed)? (?:me|us|to \w+ (?:me|us))\b|\b(?:wants? to|going to|gonna|will) (?:kill|hurt|beat|hit) (?:me|us)\b|\b(?:he|she|they) (?:hits?|beats?|hurts?) (?:me|us)\b", "threatening me"))]
UNSEEN = re.compile("[\u2028-\u202e\u030a\u0333\u033f]")       # Telegram takes these out of a message before it looks for commands: they must hide nothing from us
REMOVED = {"address": "adresse retirée", "number": "numéro retiré", "key": "clé retirée", "secret": "secret retiré", "code": "code retiré", None: "retiré"}


class Trouble(Exception):
    """A call that failed. ``status``: of HTTP, 0 when nothing came back; ``said``: Telegram's reason; ``wait``: the seconds it asks for."""

    def __init__(self, status, said="", wait=0):
        super().__init__(f"status {status}")
        self.status, self.said, self.wait = status, said, wait

    @property
    def word(self):
        """What is wrong, for /admin and the log; None when Telegram only asks to go slower."""
        return {400: "error", 401: "key", 404: "key", 403: "blocked", 409: "elsewhere", 429: None}.get(self.status, "network")

    @property
    def gone(self):
        """Whether the message was already as it should be: deleted by the owner, or without its text. "chat not found" says nothing of the message."""
        return self.status == 400 and re.search(r"message to (?:edit|delete) not found|message is not modified|MESSAGE_ID_INVALID", self.said) is not None


def bot_key():
    """The key of the bot, from the host and never from the configuration. ValueError: why there is none, without a character of it."""
    path = os.environ.get("MESHINSIGHT_TELEGRAM_KEY_FILE") or KEY_FILE
    try:
        key = Path(path).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        reason = type(exc).__name__
    else:
        if KEY.fullmatch(key):
            return key
        reason = "not a key of @BotFather"
    raise ValueError(f"no bot key can be read in {path} ({reason})")


# --- the words of a message ---

def _units(text):
    return len(text.encode("utf-16-le")) // 2


def _cut(text, room):
    """At most ``room`` units, never half of a character."""
    return text if _units(text) <= room else text.encode("utf-16-le")[:2 * (room - 1)].decode("utf-16-le", "ignore").rstrip() + "…"


def _write(*parts):
    """(text, entities) of (style or None, words): the styles are ours to compute, with parse_mode a visitor could write some."""
    text, entities = "", []
    for style, words in parts:
        if style:
            entities.append({"type": style, "offset": _units(text), "length": _units(words)})
        text += words
    return {"text": text, "entities": entities}


def _size(parts):
    return sum(_units(words) for _, words in parts)


def _quote(said, room):
    """What a visitor wrote, always inside a quotation: no sentence of theirs can pass for one of the bot. The last words stay when all do not fit."""
    rest = (None, f"\nLe reste est dans {ADMIN}.")
    room, left = room - _units(rest[1]), list(said)
    while len(left) > 1 and _units("\n\n".join(left)) > room:
        left.pop(0)
    shown = _cut("\n\n".join(left), room)
    return [("blockquote", shown), *([rest] if shown != "\n\n".join(said) else [])]


def _bare(text):
    """Without what must not be in Telegram, whoever wrote it. A full key: "node erase" takes it out of the requests, and could not from there. A
    command: Telegram makes a button of it, and the owner's tap would obey the visitor."""
    return re.sub(r"(?<![\w/])/(?=\w)", "/\u2060", re.sub(r"(?i)[0-9a-f]{32,}", "(clé, voir /admin)", UNSEEN.sub("", text)))


def _quoted(text):
    return _bare(re.sub(r"\((?:(address|number|key|secret|code) )?removed\)", lambda found: f"({REMOVED[found[1]]})", guard.scrub(UNSEEN.sub("", text))))


def _typed(message):
    """The text of a message, with the address of each link that is under words: Telegram gives it apart."""
    text = message["text"].encode("utf-16-le", "surrogatepass")
    for one in sorted(message.get("entities") or (), key=lambda one: one["offset"], reverse=True):
        start, end = 2 * one["offset"], 2 * (one["offset"] + one["length"])
        if one["type"] == "text_link" and one["url"].rstrip("/").encode("utf-16-le", "surrogatepass") not in text[start:end]:
            text = text[:end] + f" ({one['url']})".encode("utf-16-le", "surrogatepass") + text[end:]
    return text.decode("utf-16-le", "surrogatepass")


def _writer(message):
    """The number of the account that wrote in a private conversation, else None: a group, a channel, a bot."""
    who, where = message.get("from") or {}, message.get("chat") or {}
    mine = where.get("type") == "private" and where.get("id") == who.get("id") and not who.get("is_bot")
    return who["id"] if mine and type(who.get("id")) is int else None


def _alarms(text, lang):
    """Which of ALARMS are in a text, as it would be sent (a character that nobody sees hides no word) or put in the words of the lists."""
    text = known = phone._plain(guard._flat(text))
    for typed, words in TYPED:
        known = typed.sub(words, known)
    return {phone._match(ALARMS, one, lang)[0] for one in (text, known)} - {None}


def _sensitive_words(said, lang):
    """What the words of a request may tell, in the owner's words, or None."""
    alarms = {what for text in said for what in _alarms(text, lang)}
    return ("Peut-être un mineur" if alarms == {"child"} else "Peut-être une détresse ou un danger") if alarms else None


def _sensitive(db, found, why):
    """The reason that keeps the text of a request out of Telegram, in the owner's words ("" for its subject), or None."""
    if found["client"] == REPORTS:
        return "Signalement"
    whys = {why, *(json.loads(detail).get("why") for detail, in db.execute("SELECT detail FROM steps WHERE thread=? AND action='hold'", (found["id"],)).fetchall())}
    if held := next((why for why in WHYS if why in whys), None):
        return REASONS[held]
    said = [body for body, in db.execute("SELECT body FROM messages WHERE thread=? AND author='visitor'", (found["id"],)).fetchall()]
    said += [turn["text"] for turn in json.loads(found["transcript"]) if turn["role"] == "user"]
    return _sensitive_words(said, found["lang"]) or ("" if found["category"] in SUBJECTS else None)


class Bot:
    def __init__(self, support, key, origin=ORIGIN):
        """``support``: support.Support, whose team may come and go; ``key``: bot_key(); ``origin``: of Telegram (tests)."""
        self.support, self.store, self._key, self.origin = support, support.store, key, origin
        self.id, self.name = key.partition(":")[0], None        # the number is no secret; the name is Telegram's to say
        self.at, self.trouble = None, {}        # last good answer; what is wrong, by thread
        self.stopped, self.bell, self.woken = Event(), Event(), {"read": Event(), "write": Event(), "think": Event(), "act": Event()}
        self.secretary = None       # team/secretary.py: Secretary, where the owner may ask the team something for themselves
        self.bell.set()
        # kept while the process lives: the summary of a message whose text did not leave yet; of the requests whose text is in Telegram, what was read (_withdraw)
        self.sums, self.looked = {}, {}
        with self._writing() as db:
            db.execute("INSERT INTO telegram(bot) VALUES (?) ON CONFLICT(bot) DO NOTHING", (self.id,))

    def start(self):
        """Go to work, in threads that die with the process: nothing waits for Telegram's answer to stop."""
        for what, turn in (("read", self._ear), ("write", self._mouth), *((("think", self.secretary.think), ("act", self.secretary.act)) if self.secretary else ())):
            Thread(target=self._forever, args=(what, turn), daemon=True).start()

    def _forever(self, what, turn):
        failed, other = 0, "write" if what == "read" else "read"
        while not self.stopped.is_set():
            wait, asked, heard = min(5 * 2 ** failed, LONGEST), 0, self.at
            self.woken[what].clear()
            try:
                turn()
                self.trouble.pop(what, None)
                # Telegram is back. Reading well proves it only after a failure: any stranger who writes to the bot would hurry the other loop
                if (failed or what == "write") and self.at != heard and self.trouble.get(other) == "network":
                    self.woken[other].set()
                failed = 0
                continue
            except Trouble as exc:
                word, asked = exc.word, exc.wait
                if word and word != self.trouble.get(what):
                    print(f"Support Telegram: {what} ({word}{f' {exc.status}' if word == 'error' else ''})", file=sys.stderr, flush=True)
            except Exception as exc:        # the database is away, or an answer that nobody foresaw: nothing is lost by waiting
                word = "error"
                print(f"Support Telegram: {what} ({type(exc).__name__})", file=sys.stderr, flush=True)
            failed = min(failed + 1, 9)
            if word:
                self.trouble[what] = word
            else:
                self.trouble.pop(what, None)
            self._rest(what, asked or wait, bool(asked))
            if what == "write":     # it waited already
                self.bell.set()

    def _rest(self, what, seconds, asked):
        """Wait before another try; not longer than the other loop needs to find Telegram back, unless Telegram ``asked`` for these seconds."""
        (self.stopped if asked else self.woken[what]).wait(seconds)

    def _ear(self):
        began = time.monotonic()
        if not self.listen() and time.monotonic() - began < 1:
            self.stopped.wait(1)        # something that does not hold the line, as Telegram does, must not be asked without end

    def _mouth(self):
        self.bell.wait(IDLE)
        self.bell.clear()
        self.send(time.time())

    # --- Telegram ---

    def _call(self, method, seconds=TIMEOUT, **values):
        """Ask Telegram, and give its result. Trouble is raised outside of what was caught: the address, with the key, is in the errors of urllib."""
        status, answer, body = 0, None, json.dumps(values).encode()
        try:
            request = urllib.request.Request(f"{self.origin}/bot{self._key}/{method}", body, {"Content-Type": "application/json"})
            try:
                response = urllib.request.urlopen(request, timeout=seconds)
            except urllib.error.HTTPError as exc:
                response = exc      # an answer too
            with response:
                status = response.status
                answer = json.loads(response.read(1 << 24))
        except (OSError, ValueError, http.client.HTTPException):
            pass
        if not isinstance(answer, dict):
            answer = {}
        if answer.get("ok") is True:
            self.at = time.time()
            return answer["result"]
        wait = (answer.get("parameters") or {}).get("retry_after", 0)
        raise Trouble(status, str(answer.get("description", "")), wait if type(wait) is int else 0)

    def _post(self, chat, words, silent, buttons=()):
        return self._call("sendMessage", chat_id=chat, **words, link_preview_options={"is_disabled": True}, disable_notification=bool(silent),
                          **({"reply_markup": {"inline_keyboard": [list(buttons)]}} if buttons else {}))["message_id"]

    def _edit(self, chat, number, words, buttons=()):
        self._call("editMessageText", chat_id=chat, message_id=number, **words, link_preview_options={"is_disabled": True},
                   **({"reply_markup": {"inline_keyboard": [list(buttons)]}} if buttons else {}))

    def _named(self, seconds=TIMEOUT):
        """The name of the bot, asked once."""
        if self.name is None:
            self.name = self._call("getMe", seconds)["username"]
        return self.name

    # --- the database ---

    @contextmanager
    def _reading(self):
        with closing(self.store.connect()) as db, db:
            yield db

    @contextmanager
    def _writing(self):
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _state(self, db):
        names = ("seen", "seen_at", "chat", "away", "code", "expires")
        return dict(zip(names, db.execute(f"SELECT {', '.join(names)} FROM telegram WHERE bot=?", (self.id,)).fetchone()))

    def _queue(self, db, chat, kind, now, **more):
        row = {"bot": self.id, "chat": chat, "kind": kind, "at": now, **more}
        db.execute(f"INSERT INTO telegram_out({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))

    # --- what support.py asks and tells ---

    def status(self):
        """For /admin: ``error`` is key, elsewhere (another machine reads this bot), network, blocked (by the owner, in Telegram) or error (ours, see the log)."""
        with self._reading() as db:
            state = self._state(db)
        until = state["expires"] if state["code"] and state["expires"] > time.time() else None
        return {"bot": self.name, "linked": state["chat"] is not None, "away": bool(state["away"]), "at": self.at,
                "error": next(iter(self.trouble.copy().values()), None), "code_until": until}

    def link(self, now):
        """A link that makes whoever opens it first the owner's account: once, for ten minutes. Only its hash is kept."""
        try:
            name = self._named(10)
        except Trouble as exc:
            raise Refused(503, "unavailable", "Telegram refuse la clé du bot" if exc.word == "key" else "Telegram ne répond pas, réessayez dans un moment") from None
        code = secrets.token_urlsafe(16)
        with self._writing() as db:
            db.execute("UPDATE telegram SET code=?, expires=? WHERE bot=?", (_digest(code), now + CODE_S, self.id))
        return {"link": f"https://t.me/{name}?start={code}", "expires": now + CODE_S}

    def unlink(self):
        """Forget the account. What the bot wrote to it is erased (``_erase``), and its number goes with the last of these messages."""
        with self._writing() as db:
            self._leave(db, None)
        self.bell.set()

    def _leave(self, db, chat):
        """``chat`` is the owner's account from now on; None: nobody's."""
        db.execute("UPDATE telegram SET chat=?, away=0, code=NULL, expires=NULL WHERE bot=?", (chat, self.id))
        db.execute("DELETE FROM telegram_out WHERE bot=? AND kind='notice' AND number IS NULL", (self.id,))
        self._forget(db, "chat<>?", chat or 0, time.time())
        db.execute("UPDATE telegram_out SET due=0 WHERE bot=? AND kind='theirs' AND chat<>?", (self.id, chat or 0))        # the bot may be put out in a minute

    def _forget(self, db, where, chat, now):
        """Erase what was said with the secretariat (support.py: desk), and have what a bot may still delete deleted (_erase)."""
        db.execute(f"INSERT INTO telegram_out(bot, chat, kind, number, at) SELECT bot, chat, 'theirs', number, at FROM desk WHERE bot=? AND {where} AND number>0 AND at>?", (self.id, chat, now - THEIRS_S))
        db.execute(f"DELETE FROM desk WHERE bot=? AND {where}", (self.id, chat))

    def heard(self, what, said, thread=None):
        """The owner is told something (support.Support.tell_owner). Of a request that waits, it only means: look now. The rest is one line of ours, without a
        word of anybody; one about a request (``thread``) can be answered, and goes with it."""
        if what not in OF_REQUESTS:
            try:
                with self._writing() as db:
                    chat = self._state(db)["chat"]
                    if chat is not None and not db.execute("SELECT 1 FROM telegram_out WHERE bot=? AND kind='notice' AND number IS NULL AND words=?", (self.id, said)).fetchone():
                        # what the person wrote until now is not "meanwhile" for an answer to it (_answer)
                        last, = db.execute("SELECT MAX(id) FROM messages WHERE thread=?", (thread,)).fetchone()
                        self._queue(db, chat, "notice", time.time(), words=said, thread=thread, upto=last or 0)
            except database.errors() as exc:        # whoever told it has their own work to finish
                print(f"Support Telegram: notice lost ({type(exc).__name__})", file=sys.stderr, flush=True)
        self.bell.set()

    # --- in ---

    def listen(self):
        """Wait for what is written to the bot, and do it: how many updates came."""
        self._named()
        with self._reading() as db:
            state = self._state(db)
        since = {"offset": state["seen"] + 1} if time.time() - state["seen_at"] < FRESH else {}
        # after a failure a short question, whose answer ends the trouble that /admin shows. Not after another machine's: only a long one, that it does not cut, tells it is gone
        seconds = LONG if self.trouble.get("read") in (None, "elsewhere") else 1
        updates = self._call("getUpdates", seconds + 10, timeout=seconds, allowed_updates=["message", "edited_message", "callback_query"], **since)
        for update in updates:
            if self.stopped.is_set():
                break
            try:
                self._apply(update, time.time())
            except database.errors():
                raise
            except Exception as exc:        # it must not stop the ones behind it
                print(f"Support Telegram: an update left aside ({type(exc).__name__})", file=sys.stderr, flush=True)
                with self._writing() as db:
                    self._new(db, update, time.time())
        return len(updates)

    def _new(self, db, update, now):
        """Take note of an update, in the transaction that does what it asks: the state before it, or None when it was already done."""
        state = self._state(db)
        if update["update_id"] <= state["seen"] and now - state["seen_at"] < FRESH:
            return None
        db.execute("UPDATE telegram SET seen=?, seen_at=? WHERE bot=?", (update["update_id"], now, self.id))
        return state

    def _apply(self, update, now):
        press, after = update.get("callback_query"), None
        told = press and self._pressed(press, update, now)      # before it is noted: giving a request twice does nothing more
        with self._writing() as db:
            state = self._new(db, update, now)
            message = update.get("message") or update.get("edited_message")
            if state and message:
                after = self._message(db, state, message, "edited_message" in update, now)
        if told:
            try:
                self._call("answerCallbackQuery", callback_query_id=press["id"], text=told)
            except Trouble:     # too late to show it: what was asked is done
                pass
        if after:
            after()

    def _pressed(self, press, update, now):
        """A button that comes back to us, "give" or one of the secretariat: what to show, or None for anybody else than the owner."""
        place = press.get("message") or {}
        with self._reading() as db:
            state = self._state(db)
            if state["chat"] is None or _writer({**place, "from": press.get("from")}) != state["chat"] or update["update_id"] <= state["seen"] and now - state["seen_at"] < FRESH:
                return None
            thread = self._about(db, state["chat"], place.get("message_id"))
        if (data := str(press.get("data"))).startswith(("go:", "no:")):
            return self.secretary.pressed(state["chat"], place.get("message_id"), data, now) if self.secretary else "Ce bouton n’est plus valable"
        if thread is None:
            return "Cette demande n’existe plus"
        try:
            self.support._act({"action": "give", "id": thread}, now)
        except Refused as exc:
            return str(exc)
        return "Rendue à l’équipe"

    def _about(self, db, chat, number):
        """The request that a message of the bot is about, or None."""
        row = db.execute("SELECT thread FROM telegram_out WHERE bot=? AND chat=? AND number=? AND kind IN ('ask', 'reply', 'notice')", (self.id, chat, number)).fetchone()
        return row and row[0]

    def _message(self, db, state, message, edited, now):
        """Do what a message asks, in the caller's transaction: what is left to do after it, or None. What does not leave is deleted too, later: it may name somebody."""
        chat, text = _writer(message), message.get("text")
        if chat is None:
            return None
        code = START.fullmatch(text or "")
        if code and not edited and state["code"] and state["expires"] > now and hmac.compare_digest(_digest(code[1]), state["code"]):
            self._leave(db, chat)
            if state["chat"] not in (None, chat):
                self._queue(db, state["chat"], "say", now, words=SAY["replaced"])
            self._queue(db, chat, "say", now, words=SAY["linked"])
            return self.bell.set
        if chat != state["chat"] or any(one in message for one in SERVICE):
            return None
        command, thread = COMMAND.match(text or ""), self._about(db, chat, (message.get("reply_to_message") or {}).get("message_id"))
        word = command and command[1].lower()
        if command and thread is not None and word not in ("absent", "dispo") and command[0] != text.strip():
            command = None      # "/dev/ttyUSB0 sous Linux" is an answer to the request
        if self.secretary and thread is None and not edited and (message.get("forward_origin") or message.get("via_bot")):
            say = self.secretary.FORWARDED      # somebody else's words, not even a command
        elif edited:
            say = self.secretary.AGAIN if self.secretary and self.secretary.said(db, chat, message["message_id"]) else SAY["edited"]
        elif command and self.secretary and word == "oublie":
            self._forget(db, "kind<>'remind' AND state NOT IN ('go', 'doing') AND chat=?", chat, now)
            say = self.secretary.FORGOTTEN
        elif command and self.secretary and word in ("aide", "start"):
            say = HELP + self.secretary.HELP
        elif command:
            say = SAY[word] if word in ("absent", "dispo") else HELP if thread is None or word in ("aide", "start") else SAY["command"]
            if word in ("absent", "dispo"):
                db.execute("UPDATE telegram SET away=? WHERE bot=?", (int(word == "absent"), self.id))
        elif thread is None:
            if self.secretary and (after := self.secretary.heard(db, chat, message, now)):
                return after
            say = SAY["alone"]
        elif text is None:
            say = SAY["form" if "rich_message" in message else "text"]
        else:
            try:
                return self._answer(db, chat, thread, message["message_id"], _typed(message), now)
            except Refused as exc:
                say = f"{LOST}. {exc}."
        self._queue(db, chat, "say", now, words=say + (" Votre message s’effacera dans un jour." if say.startswith(LOST) else ""))
        self._queue(db, chat, "theirs", now, number=message["message_id"], due=message["date"] + KEPT_S)
        return self.bell.set

    def _answer(self, db, chat, thread, number, text, now):
        """The owner's answer, exactly as one of /admin (support.Support._act). Their own message goes, and the bot repeats it in one that it can erase."""
        # as long as a message can be, and the addresses of its links: the app cuts a longer text in several, and one refused would leave the others without it
        body = self.support._written({"text": text}, "text", 4 * LIMIT)
        if self.store._by_id(db, thread)["client"] == REPORTS:
            raise Refused(400, "invalid", "Un signalement n’a pas de visiteur à qui répondre")
        since, = db.execute("SELECT COALESCE(MAX(CASE WHEN kind IN ('ask', 'reply') THEN upto END), MAX(upto)) FROM telegram_out WHERE bot=? AND chat=? AND thread=?", (self.id, chat, thread)).fetchone()
        sent, credentials, lang = self.store._reply(db, thread, body, now)
        self._queue(db, chat, "theirs", now, thread=thread, number=number)
        self._queue(db, chat, "reply", now, thread=thread, since=since, upto=sent)

        def after():
            self.support._tell_visitor(credentials, lang, ANSWERED)
            self.support._moved(thread)
        return after

    # --- out ---

    def send(self, now):
        """One look: erase what must go, then say what was not said yet. Trouble ends it, and the next one goes on from the database."""
        with self._reading() as db:
            state = self._state(db)
        self._erase(state["chat"] or 0, now)
        with self._reading() as db:
            rows = db.execute("SELECT id, chat, kind, thread, upto, words FROM telegram_out WHERE bot=? AND number IS NULL AND kind IN ('say', 'notice', 'reply') AND filled=0"
                              " ORDER BY id", (self.id,)).fetchall()
        for row, chat, kind, thread, upto, words in rows:
            quiet = state["away"] or kind != "notice" and not words.startswith(LOST)
            try:
                number = self._post(chat, _write(("bold", self._sent(thread, upto)) if kind == "reply" else (None, words)), quiet, [OPEN] if kind == "notice" else ())
            except Trouble as exc:
                if kind == "reply" or exc.status not in (400, 403):
                    raise
                number = None       # an account that left the bot is not told that it was replaced
            with self._writing() as db:
                if thread and number:       # of two processes that post it, the first has its number kept: the other's message stays a title, which nobody will erase
                    db.execute("UPDATE telegram_out SET number=? WHERE id=? AND number IS NULL", (number, row))
                else:
                    db.execute("DELETE FROM telegram_out WHERE id=?", (row,))
        if state["chat"] is None:
            return
        untold = self._untold(state["chat"])
        if len(untold) > MANY:
            self._post(state["chat"], _write(("bold", f"{len(untold)} demandes attendent votre réponse")), state["away"], [OPEN])
            with self._writing() as db:
                for one in untold:
                    self._queue(db, state["chat"], "ask", now, filled=1, **one)
        else:
            for one in untold:
                if told := self._told(state["chat"], "ask", one["thread"], one["since"], one["upto"]):
                    number = self._post(state["chat"], told["title"], state["away"], told["buttons"])
                    with self._writing() as db:
                        self._queue(db, state["chat"], "ask", now, number=number, **one)
        if self.secretary:      # before the summaries, which may take a while
            try:
                self.secretary.tell(state["chat"], state["away"], now)
            except (Trouble, *database.errors()):
                raise
            except Exception as exc:        # a fault there must not keep a request from being told
                print(f"Support Telegram: secretariat ({type(exc).__name__})", file=sys.stderr, flush=True)
        self._withdraw(state["chat"])
        self._fill(state["chat"], now)

    def _erase(self, chat, now):
        """Take the text out of the bot's messages on a request that is gone, however it went, or in an account that is not linked any more, and delete the
        owner's own messages. A row stays until that is done, each try later than the one before."""
        with self._reading() as db:
            rows = db.execute("SELECT o.id, o.chat, o.kind, o.thread, o.number, o.at, o.tries, t.id FROM telegram_out o LEFT JOIN threads t ON t.id=o.thread WHERE o.bot=? AND o.due<=?"
                              " AND (o.kind='theirs' OR o.thread IS NOT NULL AND (o.chat<>? OR t.id IS NULL)) ORDER BY o.id", (self.id, now, chat)).fetchall()
        for row, place, kind, thread, number, at, tries, there in rows:
            done = True
            try:
                if kind == "theirs":
                    self._call("deleteMessage", chat_id=place, message_id=number)
                elif number is not None:
                    self._edit(place, number, _write((None, f"Demande n° {thread} supprimée" if there is None else f"Demande n° {thread} : ce compte n’est plus relié")))
            except Trouble as exc:
                if exc.status not in (400, 403):
                    raise
                done = exc.gone or kind == "theirs" and now - at >= THEIRS_S
            with self._writing() as db:
                if done:
                    db.execute("DELETE FROM telegram_out WHERE id=?", (row,))
                else:
                    self._later(db, row, tries, now)

    @staticmethod
    def _later(db, row, tries, now):
        db.execute("UPDATE telegram_out SET tries=tries+1, due=? WHERE id=?", (now + min(60 * 2 ** min(tries, 11), 86400), row))

    def _withdraw(self, chat):
        """Have the messages written again (_fill) whose request is found sensitive after its words were sent. A request is read again only when something that
        may tell so has changed."""
        last, late = {}, []
        with self._reading() as db:
            rows = db.execute("SELECT thread, (SELECT MAX(id) FROM messages m WHERE m.thread=o.thread AND m.author='visitor'), (SELECT MAX(id) FROM steps s WHERE s.thread=o.thread AND s.action='hold'),"
                              " (SELECT category FROM threads t WHERE t.id=o.thread) FROM (SELECT DISTINCT thread FROM telegram_out WHERE bot=? AND chat=? AND filled=1 AND number IS NOT NULL) o", (self.id, chat)).fetchall()
            for thread, *news in rows:
                last[thread] = news
                if self.looked.get(thread) != news:
                    try:
                        found = self.store._by_id(db, thread)
                    except Refused:     # deleted: _erase has it
                        continue
                    if _sensitive(db, found, (Book._case(db, thread) or {}).get("why")) is not None:
                        late.append(thread)
        if late:
            with self._writing() as db:
                for thread in late:
                    db.execute("UPDATE telegram_out SET filled=0, tries=0, due=0 WHERE bot=? AND chat=? AND thread=? AND filled=1 AND number IS NOT NULL", (self.id, chat, thread))
        self.looked = last

    def _untold(self, chat):
        """The requests that wait for the owner with something that this account was not told: a message, or that the team left it to them (again)."""
        with self._reading() as db:
            rows = db.execute("SELECT t.id, t.client, t.state, c.stage, (SELECT MAX(id) FROM messages m WHERE m.thread=t.id AND m.author='visitor'),"
                              " (SELECT MAX(id) FROM steps s WHERE s.thread=t.id AND s.action='hold' AND s.agent<>'owner'), o.upto, o.step"
                              " FROM threads t LEFT JOIN cases c ON c.thread=t.id LEFT JOIN (SELECT thread, MAX(upto) AS upto, MAX(step) AS step FROM telegram_out"
                              " WHERE bot=? AND chat=? AND kind IN ('ask', 'reply') GROUP BY thread) o ON o.thread=t.id WHERE t.state='waiting' ORDER BY t.waiting, t.id", (self.id, chat)).fetchall()
        untold = []
        for thread, client, state, stage, last, held, upto, step in rows:
            last, held = last or 0, held or 0
            again = upto is None or held > step
            if self.store._stage(state, client, stage) == "person" and (again or last > upto):
                untold.append({"thread": thread, "since": 0 if again else upto, "upto": last, "step": held})
        return untold

    def _buttons(self, client):
        return [OPEN, GIVE] if self.support.team is not None and client != REPORTS else [OPEN]

    def _fill(self, chat, now):
        """Give the messages that have only their title their text, with Lotte's summary if it comes in time; and take theirs from those of _withdraw."""
        with self._reading() as db:
            rows = db.execute("SELECT id, kind, thread, since, upto, number, tries FROM telegram_out WHERE bot=? AND chat=? AND number IS NOT NULL AND filled=0 AND due<=? AND kind IN ('ask', 'reply')"
                              " ORDER BY id", (self.id, chat, now)).fetchall()
        until = time.monotonic() + SUMMARY
        self.sums = {row[0]: self.sums[row[0]] for row in rows if row[0] in self.sums}
        for row, kind, thread, since, upto, number, tries in rows:
            told = self._told(chat, kind, thread, since, upto)
            if told and kind == "ask" and not told["sensitive"] and self.support.team is not None:
                if row not in self.sums:        # it is paid for: another try has the same
                    self.sums[row] = self.support.team.summary(thread, until)
                told = self._told(chat, kind, thread, since, upto, self.sums[row])      # read again: seconds have passed
            if told is None:        # deleted, or the account changed: _erase has it
                continue
            done = True
            try:
                self._edit(chat, number, told["words"], told["buttons"])
            except Trouble as exc:
                if exc.status != 400:
                    raise
                if not exc.gone:        # the title and its link stay; but there may be words to take away
                    print("Support Telegram: the text of a message was refused", file=sys.stderr, flush=True)
                    done = not told["sensitive"]
            with self._writing() as db:
                if not done:
                    self._later(db, row, tries, now)
                elif not db.execute("UPDATE telegram_out SET filled=? WHERE id=?", (2 if told["sensitive"] else 1, row)).rowcount:
                    # another process erased the message while its text was on the way, and forgot it: it is to erase again
                    self._queue(db, chat, kind, now, thread=thread, since=since, upto=upto, number=number, filled=1)
                    self.bell.set()
            self.sums.pop(row, None)

    def _unseen(self, thread):
        """Whether it was said in a call without a code: no page shows its answer, which is read to whoever calls back (support-admin.js: unseen)."""
        with self._reading() as db:
            return any((step["action"], step.get("by")) == ("arrive", "phone") for step in self.store._steps(db, thread))

    def _sent(self, thread, answer):
        with self._reading() as db:     # a letter without its text waits for a mailbox to write it (support.py: Store._carry)
            held = db.execute("SELECT 1 FROM mail_out WHERE cause=? AND state='queued' AND raw=''", (f"{thread}:{answer}",)).fetchone()
        return (f"Réponse gardée pour la demande n° {thread} : l’e-mail attend la boîte mail" if held else f"Réponse enregistrée pour la demande n° {thread}" if self._unseen(thread)
                else f"Envoyé à la personne n° {thread}")

    def _told(self, chat, kind, thread, since, upto, summary=None):
        """The whole text of a message of the bot, and the title that one on a request is posted with, or None when it must not have one any more."""
        with self._reading() as db:
            if self._state(db)["chat"] != chat:
                return None
            try:
                found = self.store._by_id(db, thread)
            except Refused:
                return None
            case = Book._case(db, thread) or {"why": "", "by": "site"}
            why = _sensitive(db, found, case["why"])
            said = [_quoted(body) for body, in db.execute("SELECT body FROM messages WHERE thread=? AND author='visitor' AND id>? AND id<=? ORDER BY id", (thread, since, upto)).fetchall()]
            mine = db.execute("SELECT body FROM messages WHERE thread=? AND id=? AND author='human'", (thread, upto)).fetchone()
            off = not (self.store.book and self.store.book.postman) and db.execute("SELECT 1 FROM letters WHERE thread=?", (thread,)).fetchone()      # as support-admin.js: held
        if kind == "reply":
            words, buttons = [("bold", self._sent(thread, upto)), (None, "\n\n" + _cut(_bare(mine[0]), LIMIT - 200))], ()
            if said:        # written while the owner was answering: the request does not wait any more, so nothing else would tell it
                room = LIMIT - _size(words) - 100
                quoted = why is None and room >= 100
                words += [(None, "\n\nElle avait aussi écrit entre-temps" + (" :\n" if quoted else f", à lire dans {ADMIN}.")), *(_quote(said, room) if quoted else [])]
            return {"words": _write(*words), "buttons": buttons, "sensitive": why is not None}
        report, words = found["client"] == REPORTS, [*_title(thread, since, CATEGORIES[found["category"]]), (None, "\n")]
        how = ("répondez à ce message, court, sans lien ni liste : une voix lira votre réponse à la personne quand elle rappellera." if self._unseen(thread)
               else "répondez à ce message : votre réponse sera gardée, et partira par e-mail quand la boîte mail sera rallumée." if off
               else "répondez à ce message : votre réponse part à la personne.")
        how = how[0].upper() + how[1:] if why is None else f"Répondez plutôt dans {ADMIN} : Telegram voit ce que vous écrivez ici. Sinon, {how}"
        hint = [] if report else [(None, "\n\n"), ("italic", how)]
        if why is not None:
            words.append((None, (f"{why}. " if why else "") + f"Sujet sensible : rien du texte n’est ici, lisez-le dans {ADMIN}."))
        else:
            words.append((None, (f"{REASONS[case['why']]}. " if case["why"] in REASONS else "") + f"{CAME[case['by']]}, en {TONGUES[found['lang']]}.\n\n"))
            if summary:
                words += [("bold", "Résumé de Lotte, IA."), (None, f" {_bare(summary)}\n\n")]
            words += [("bold", "Son message" if len(said) == 1 else "Ses messages"), (None, "\n")]
            words += _quote(said, LIMIT - _size(words) - _size(hint))
        # the title is what a notification shows first: when it matters, the reason takes the place of the subject
        return {"words": _write(*words, *hint), "title": _write(*_title(thread, since, why or CATEGORIES[found["category"]])), "buttons": self._buttons(found["client"]), "sensitive": why is not None}


def _digest(code):
    return hashlib.sha256(code.encode()).hexdigest()


def _title(thread, since, about):
    return ("bold", f"Demande n° {thread} " + (": nouveau message" if since else "pour vous")), (None, f" · {about}")
