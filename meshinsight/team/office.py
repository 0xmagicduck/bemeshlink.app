"""The work of the team: who has a request, in what order, until it is answered, left to the person or put off.

Lotte sorts it, a specialist looks things up and writes, Nora checks and sends. The route, the limits and the sending are here, never in a
model's hands. Each step is written in the database when it begins to be true (store.py), then told to the pages that follow the request.
What stops a request, whatever it is, ends in one of store.py's stages: none is lost, and a restart takes up what was under way.
"""
from __future__ import annotations

import json
import re
import selectors
import socket
import sys
import time
import traceback
from contextlib import closing
from datetime import datetime
from pathlib import Path
from threading import Condition, Event, Lock, Thread

from .. import database, history
from ..api import network
from ..assistant import LANGS, models, prompt, service
from ..assistant.store import BudgetReached, Paused, Store, day_of
from ..assistant.tools import Tools, fold
from ..support import PERSONAL, Refused
from . import AGENTS, cast, google, guard, mail_off
from .mail import NOT_READ
from .mind import CaseLimit, Mind, Stopped, Unusable
from .store import OPEN, TRIES, Book

ANSWERS = 10                    # of the team to one request, after which a person takes over
WRITER, LETTERS = 0.15, 0.5     # of the daily budget, the most that one writer costs, and all those who write by mail: one person has many addresses
AGAIN = 60                      # seconds before a second try after an error; four times as long before the third
UNPAID = 900                    # seconds before the next try once Anthropic said that the account cannot pay
IDLE, MAIL, TIDY = 30, 60, 3600     # seconds between two looks: at the cases, at the mailbox, at what it must forget
STATE = 10                      # seconds the budget and the pause are known for: every page asks
STREAMS, EACH = 200, 6          # pages followed live: in all, by one address
PING, PEEK, LIFE = 15, 3, 1800      # seconds: a sign of life, a look at whether the page is still there, the end of a stream
TALK, FOUND = 8000, 40000       # characters shown to an agent: of what was said before, of what the tools gave
SUMMARY = 500                   # characters of a summary for the owner: a longer one is not what was asked for

STOPS = {"account": "Compte Anthropic à recharger", "month": "Budget du mois atteint", "day": "Budget du jour atteint"}
POLITE = re.compile(r"(?:[ ,]+(?:svp|s'il (?:vous|te) plait|merci(?: beaucoup)?|aub|a\.u\.b|alstublieft|alsjeblieft|graag|bedankt|dank (?:u|je)(?: wel)?|please|thanks|thank you))+$")
AGO = re.compile(r'"(?:silent_h|last_relay_h|last_advert_h|last_reboot_h|started_h_ago|outage_seen_h_ago)":(\d+(?:\.\d+)?)')


class Dated(Tools):
    """Merle's tools, with the day that their hours stand for: a model that works it out from 105.9 is sometimes a day wrong."""

    def run(self, name, arguments):
        text, failed = super().run(name, arguments)
        at = self.report["meta"]["generated"]
        days = [f"{hours:g} h ago = {datetime.fromtimestamp(900 * round((at - 3600 * hours) / 900), self.tz):%A %Y-%m-%d %H:%M}"       # to the quarter, as people say it
                for hours in sorted(set(map(float, AGO.findall(text)))) if hours >= 6]
        return text + ("\nIn Belgian time: " + "; ".join(days) if days else ""), failed


class Moved(Exception):
    """The visitor wrote again, or the request is no longer the team's: what was being written is not sent."""


class Held(Exception):
    """The request is for the person."""


class Stream:
    def __init__(self, thread, address):
        self.thread, self.address, self.news = thread, address, set()


class Team:
    def __init__(self, support, assistant, conf, postman=None):
        """``support``: support.Support; ``assistant``: service.Assistant, whose client, documents and tools the agents use; ``conf``:
        team.settings(cfg); ``postman``: mail.Postman, or None for the site alone."""
        self.support, self.assistant, self.conf, self.postman = support, assistant, conf, postman
        self.store = support.store
        self.book = self.store.book or Book(self.store)
        if postman:
            self.book.postman = postman
        self.mind = Mind(assistant, conf, Store(self.store.path))
        self.mind.failed = self.failed
        self.phone = None       # phone.Phone, where there is a line
        self.suite = None       # google.Suite, given by lend()
        self.stopped, self.running = Event(), False
        self.changed, self.rung = Condition(), 0        # rung: how many times there may have been something to do
        self.busy, self.streams = {}, []                # request -> the agent who has it; the pages that follow one
        self.state, self.looking, self.tidied, self.errors = (float("-inf"), None), Lock(), 0.0, {}
        # (day, writer, or "mail" for all of them) -> USD. shortcut: a restart forgets it, keep it in the database if one person ever goes through several
        self.spent = {}
        self.unpaid = float("-inf")     # until when Anthropic is not asked again (UNPAID)

    def lend(self, suite):
        """Give the agents the publisher's Google Workspace (google.Suite)."""
        self.suite, self.mind.suite = suite, ("notes", *(["appointments"] if suite.hours else []))

    def start(self, stopped):
        """Go to work, until ``stopped`` (threading.Event) is set."""
        self.stopped = self.mind.stopped = stopped
        self.running = True
        for turn, bell in ([(self._work, True)] * self.conf["cases"] + ([(self._collect, False), (self._deliver, True)] if self.postman else [])
                           + ([(self.phone.sweep, False)] if self.phone else []) + ([(self.suite.sweep, False)] if self.suite else [])):
            Thread(target=self._forever, args=(turn, bell), daemon=True).start()

    def _forever(self, turn, bell):
        """``turn`` gives the seconds until the next one; with ``bell``, sooner when something arrives."""
        while not self.stopped.is_set():
            rung = self.rung
            try:
                seconds = turn()
            except Exception as exc:        # the database is away: nothing is lost by waiting
                self.failed("work", exc)
                seconds = IDLE
            until = time.monotonic() + seconds
            with self.changed:
                while not (bell and self.rung != rung) and (left := until - time.monotonic()) > 0 and not self.stopped.is_set():
                    self.changed.wait(min(left, 5))

    def _work(self):
        now = time.time()
        self.book.adopt(now)
        case = None if self._shut() else self.book.next(now)
        if case is None:
            return IDLE
        Pass(self, case).run()
        return 0

    # --- the mailbox ---

    def _collect(self):
        now = time.time()
        if self.postman.collect(self.sort, now):
            self.ring(None, work=True)
        if now - self.tidied >= TIDY:
            self.postman.tidy(now, self.support.conf["retention_days"])
            self.tidied = now
        return MAIL

    def _deliver(self):
        if self.postman.deliver(time.time(), paused=lambda: self._shut() == "pause", stopping=self.stopped.is_set):
            self.ring(None, "step")         # its "sent" steps
        return IDLE

    def sort(self, letter):
        """Lotte's reading of a mail (mail.py: Postman.collect): what she decided, with the kind that the mailbox goes by. None: later. The mailbox
        is also the owner's, who gets the legal letters; a letter that she cannot read stays there, as one whose writer had their share of the day."""
        if letter.thread:
            return {"kind": "support"}
        if self._shut():
            return None
        if over := self.over(letter.client, True):
            return {"kind": over}
        self.have("mail", "lotte")
        try:
            found = self.mind.think("lotte", f"<letter>\nSubject: {_said(letter.subject)}\n\n{_said(letter.text)}\n</letter>", tools=None, schema=cast.LOTTE, report=None,
                                    effort=cast.EFFORT["lotte"], on_tool=None, on_write=lambda: None, limit_usd=self.conf["case_usd"],
                                    paid=lambda usd: self.paid(letter.client, True, usd)).data
        except (BudgetReached, Paused, Stopped):
            return None
        except Exception as exc:
            self.failed("letter", exc)
            if self.not_paid(exc):
                return None
            of_this_letter = isinstance(exc, (service.Refused, Unusable, CaseLimit)) or getattr(exc, "status_code", None) in (400, 413)
            return {"kind": "unsorted"} if of_this_letter else None
        finally:
            self.have("mail", None)
        return {**found, "kind": "legal" if found["reason"] == "legal" else "support" if found["kind"] != "not_support" else found["reason"]}

    # --- the owner's Telegram ---

    def summary(self, thread, until):
        """Lotte's two sentences on a request, for the owner alone (telegram.py), or None: the team is closed, the budget spent, the model did not
        answer before ``until`` (time.monotonic), or wrote what may not leave. The caller leaves out the sensitive requests."""
        if time.monotonic() >= until:       # it would be paid for and not read
            return None
        told = []
        worker = Thread(target=lambda: told.append(self._sum_up(thread)), daemon=True)      # a call to the model cannot be cut
        worker.start()
        worker.join(max(0, until - time.monotonic()))
        return told[0] if told else None

    def _sum_up(self, thread):
        try:
            case = self.book.case(thread)
            if case is None or self._shut() or self.over(case["client"], case["by"] == "mail"):
                return None
            # her words go to Telegram, which never gets what was said to Merle nor what was on the screen
            found = {**self.store.admin_thread(thread, time.time()), "transcript": [], "context": {}}
            words = self.mind.think("summary", f"{Pass(self, case)._talk(found, _unanswered(found)[0])}\n\nSum up this request.", tools=None, schema=cast.SUMMARY, report=None,
                                    effort=cast.EFFORT["summary"], on_tool=None, on_write=lambda: None, limit_usd=self.conf["case_usd"],
                                    paid=lambda usd: self.paid(case["client"], case["by"] == "mail", usd)).data["summary"]
            words = " ".join(words.encode("utf-8", "ignore").decode().split())
            return None if len(words) > SUMMARY or guard.blocked(words) or PERSONAL.search(words) or "removed)" in guard.scrub(words) else words
        except (BudgetReached, Paused, Stopped, Refused):
            return None
        except Exception as exc:
            self.failed("summary", exc)
            self.not_paid(exc)
            return None

    # --- what support.py asks and tells ---

    def arrived(self, thread):
        """Something was written, closed or deleted outside the team. Called in the visitor's own call, which it must not break."""
        try:
            now = time.time()
            adopted, stage = self.book.adopt(now), (self.book.case(thread) or {}).get("stage")
            if stage in ("new", "waiting") and self._shut() and _person_asked(self.store.admin_thread(thread, now)):
                self.book.hold(thread, "person", now)       # does not wait for agents who are not at work
            elif stage == "new" and adopted and len(self.busy.keys() - {"mail", "call", "desk"}) >= self.conf["cases"]:
                self.book.step(thread, "lotte", "wait", now, why="busy")
        except Exception as exc:
            self.failed("arrival", exc)
        self.ring(thread, "step", "thread", work=True)

    def presence(self):
        return {"open": self._shut() is None, "busy": self._at_work(), "mail": self.postman.address if self.postman else None,
                **({"phone": self.phone.status()} if self.phone else {})}

    def _shut(self):
        """Why no request is taken up now ("pause", "budget", "error"), or None."""
        if not self.running or self.stopped.is_set():
            return "pause"
        with self.looking:          # one asks for all
            at, why = self.state
            if time.monotonic() - at > STATE:
                try:
                    why = self._why_shut()
                except database.errors():
                    why = "error"
                self.state = time.monotonic(), why
            return why

    def _why_shut(self):
        if self.mind.store.get("paused"):
            return "pause"
        # room for a whole pass: one that stops half-way was paid for nothing
        now, conf = time.time(), self.conf
        (day, month), room = self.mind.store.spent(now), min(conf["case_usd"], conf["daily_usd"] / 5)
        stop = ("account" if time.monotonic() < self.unpaid else f"month {day_of(now)[:7]} {conf['monthly_usd']}" if month + room > conf["monthly_usd"]
                else f"day {day_of(now)} {conf['daily_usd']}" if day + room > conf["daily_usd"] else None)
        # not while a call is under way: what is held for it may come back
        if stop and not self.busy and self.mind.store.get("told") != stop:
            self.mind.store.put("told", stop)
            with closing(self.store.connect()) as db, db:
                n = db.execute(f"SELECT COUNT(*) FROM cases WHERE stage IN {OPEN}").fetchone()[0]
            self.support.tell_owner(f"{STOPS[stop.split()[0]]} : " + (f"{n} demandes attendent" if n > 1 else "une demande attend" if n else "aucune demande n’attend"))
        return stop and "budget"

    # --- what one writer costs ---

    def paid(self, client, by_mail, usd):
        """Count a run against who wrote, whatever became of it."""
        day = day_of(time.time())
        with self.changed:
            self.spent = {key: n for key, n in self.spent.items() if key[0] == day}
            for who in (client, "mail")[:1 + by_mail]:
                self.spent[day, who] = self.spent.get((day, who), 0) + usd
        if usd:         # the account pays again
            self.unpaid = float("-inf")
            if self.mind.store.get("told") == "account":
                self.mind.store.put("told", None)

    def over(self, client, by_mail):
        """Whether a writer had their share of the day ("many"), or all those who write by mail had theirs ("full"), or None."""
        day, budget = day_of(time.time()), self.conf["daily_usd"]
        if self.spent.get((day, client), 0) >= WRITER * budget:
            return "many"
        return "full" if by_mail and self.spent.get((day, "mail"), 0) >= LETTERS * budget else None

    def not_paid(self, exc):
        """Whether an error is that of an account without money: then nothing is asked for a while, and the owner is told (_why_shut)."""
        if models.unpaid(exc):
            self.unpaid, self.state = time.monotonic() + UNPAID, (float("-inf"), None)
            return True
        return False

    def act(self, action, thread=None, now=None):
        """The owner's buttons: pause, resume, give, take."""
        if action in ("pause", "resume"):
            self.mind.store.put("paused", action == "pause")
            self.unpaid = float("-inf")
            with self.looking:      # who looked before must not write after
                self.state = float("-inf"), None
            self.ring(None, "office", work=True)
        else:
            {"give": self.book.give, "take": self.book.take}[action](thread, time.time() if now is None else now)
            self.ring(thread, "step", "thread", work=True)

    def admin(self):
        """For the owner's room: no word of a request."""
        now, conf = time.time(), self.mind.conf
        day, month = self.mind.store.spent(now)
        with closing(self.store.connect()) as db, db:
            cases = dict(tuple(row) for row in db.execute("SELECT stage, COUNT(*) FROM cases GROUP BY stage").fetchall())
        model = conf["model"] if conf["model"] != models.LATEST else ((self.mind.store.get("model") or {}).get("model") or models.START_INFO)["id"]
        with self.changed:
            errors = sorted(({"what": what, "n": n, "at": at} for what, (n, at) in self.errors.items()), key=lambda e: -e["at"])[:10]
        return {"open": self._shut() is None, "shut": self._shut(), "paused": bool(self.mind.store.get("paused")), "busy": self._at_work(), "model": model,
                "usd_today": round(day, 3), "usd_month": round(month, 2), **{name: self.conf[name] for name in ("daily_usd", "monthly_usd", "case_usd")},
                "cases": cases, "errors": errors, "mail": self.postman.status() if self.postman else None, "mail_off": None if self.postman else mail_off(self.conf),
                "phone": self.phone and self.phone.admin(), "google": self.suite and self.suite.status(now)}

    def failed(self, where, exc):
        """An error for the log and the owner: its type and its place, never its message, which could quote a request."""
        kind, place = models.what(exc), traceback.extract_tb(exc.__traceback__)[-1:]
        print(f"Support team: {where}: {kind}" + "".join(f" ({Path(at.filename).name}:{at.lineno})" for at in place), file=sys.stderr, flush=True)
        name = " ".join(str(part) for part in (where if where == "web search" else None, type(exc).__name__, getattr(exc, "status_code", None)) if part)
        with self.changed:
            self.errors[name] = self.errors.get(name, (0, 0))[0] + 1, time.time()

    # --- who is at work, and the pages that watch ---

    def _at_work(self):
        with self.changed:
            return [agent for agent in AGENTS if agent in self.busy.values()]

    def have(self, what, agent):
        """``agent`` has a request on the desk; None: nobody any more."""
        with self.changed:
            before = self._at_work()
            self.busy[what] = agent
            if agent is None:
                del self.busy[what]
            if self._at_work() != before:
                self.ring(None, "office")

    def ring(self, thread, *news, work=False):
        """Give the news (step, thread, office) to the pages that follow a request, or to all of them; ``work``: to the team too."""
        with self.changed:
            for stream in self.streams:
                if thread in (None, stream.thread):
                    stream.news.update(news)
            self.rung += work
            self.changed.notify_all()

    def live(self, handler, thread, after):
        """The steps of a request after ``after``, then as they are made: Server-Sent Events hello, step, thread (read it again), office."""
        me = Stream(thread, network(handler._client()))
        with self.changed:
            if len(self.streams) >= STREAMS:
                raise Refused(503, "unavailable", "Too many pages are followed", 30)
            if sum(stream.address == me.address for stream in self.streams) >= EACH:
                raise Refused(429, "rate", "Too many pages are followed from here", 30)
            self.streams.append(me)
        try:
            steps = self.book.steps(thread, after)      # what fails here is still an ordinary answer
            if (self.book.case(thread) or {}).get("stage") in ("person", "done"):       # the page read the request before its end, which was told before it listened
                me.news.add("thread")
            try:
                self._stream(handler, me, after, steps)
            except OSError:         # the visitor left
                pass
            except Exception as exc:
                self.failed("stream", exc)
        finally:
            with self.changed:
                self.streams.remove(me)

    def _stream(self, handler, me, after, steps):
        def send(event, data):
            handler.wfile.write(f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode())
            handler.wfile.flush()
        handler.close_connection = True
        handler.send_response(200)
        for name, value in (("Content-Type", "text/event-stream; charset=utf-8"), ("Cache-Control", "no-store, no-transform"),
                            ("X-Content-Type-Options", "nosniff"), ("X-Accel-Buffering", "no"), ("Referrer-Policy", "no-referrer")):
            handler.send_header(name, value)
        handler.end_headers()
        send("hello", {"after": steps[-1]["id"] if steps else after, "busy": self._at_work()})
        began = pinged = time.monotonic()
        news = set()
        with selectors.DefaultSelector() as line:
            line.register(handler.connection, selectors.EVENT_READ)
            while True:
                for step in steps:
                    send("step", step)
                    after = step["id"]
                if "office" in news:
                    send("office", {"busy": self._at_work()})
                if "thread" in news:
                    send("thread", {})
                    if self.book.case(me.thread) is None:       # deleted
                        return
                if time.monotonic() - pinged >= PING:
                    handler.wfile.write(b": ping\n\n")
                    handler.wfile.flush()
                    pinged = time.monotonic()
                with self.changed:
                    if not me.news:
                        self.changed.wait(PEEK)
                    news, me.news = me.news, set()
                # a page that is gone leaves a closed line, which only reading tells
                if self.stopped.is_set() or time.monotonic() - began > LIFE or line.select(0) and not handler.connection.recv(1, socket.MSG_PEEK):
                    return
                steps = self.book.steps(me.thread, after) if "step" in news else []


def _said(text):
    """What a visitor wrote, for a model: only our own labels begin a line."""
    return guard.scrub(text).strip().replace("\n", "\n  ")


def _cut(text, most):
    return text if len(text) <= most else "[…] " + text[-most:]


def _close(text):
    """Text of a tool or a colleague, which cannot end the mark it is put in."""
    return text.replace("</", "‹/")


class Pass:
    """One request taken up, from Lotte's desk to the end of the case or to the next time."""

    def __init__(self, team, case):
        self.team, self.case, self.thread, self.usd = team, case, case["thread"], 0.0
        self.agent, self.lang, self.report, self.upto, self.last = "lotte", "fr", None, None, None      # upto: the last message of the visitor that was read
        self.slot = None        # what the answer does with the calendar: the start of an appointment, google.CANCEL, or None

    def run(self):
        try:
            self._route()
        except Moved:       # does nothing to a case that is not ours any more
            self._put_off(None, 0, tries=0)
        except BudgetReached:
            self._put_off("budget", AGAIN, tries=0)
        except Paused:
            self._put_off("pause", 0, tries=0)
        except Held as exc:
            self._hold(str(exc))
        except CaseLimit:
            self._hold("limit")
        except (Stopped, Refused):      # the next start takes it up again; its visitor deleted it
            pass
        except Exception as exc:
            self.team.failed("case", exc)
            if self.team.not_paid(exc):
                self._put_off("budget", AGAIN, tries=0)
            elif isinstance(exc, service.Refused) or self.case["tries"] >= TRIES:     # the model declines: it would again
                self._hold("unsure")
            else:
                self._put_off("error", AGAIN * 4 ** (self.case["tries"] - 1))
        finally:
            self.team.have(self.thread, None)
            self.team.ring(self.thread, "step", "thread", work=True)

    def _surely(self, action):
        """Until the database takes it: a case left at work would wait for the next start of the server."""
        while True:
            try:
                return action()
            except Refused:         # deleted
                return None
            except database.errors() as exc:
                self.team.failed("case", exc)
                if self.team.stopped.wait(10):
                    return None

    def _put_off(self, why, seconds, tries=None):
        if why:
            self.team.state = float("-inf"), None
            self._surely(lambda: self.step("wait", why=why))
        self._surely(lambda: self.team.book.again(self.thread, time.time() + seconds, why, tries))

    def _hold(self, why):
        why, words = ("security", cast.THREAT) if why == "threat" else (why, cast.HOLD[why])

        def leave():
            if self.upto:
                self._still()
            self.step("pass", to="owner")
            self.team.book.hold(self.thread, why, time.time(), words[self.lang], self.agent)
        try:
            self._surely(leave)
        except Moved:
            self._put_off(None, 0, tries=0)

    # --- one after the other ---

    def step(self, action, **detail):
        if guard.blocked(detail.get("say") or ""):
            detail["say"] = None
        self.team.book.step(self.thread, self.agent, action, time.time(), **detail)
        self.last = action
        self.team.ring(self.thread, "step")

    def _still(self):
        with closing(self.team.store.connect()) as db, db:
            row = db.execute("SELECT stage, (SELECT MAX(id) FROM messages WHERE thread=cases.thread AND author='visitor') FROM cases WHERE thread=?",
                             (self.thread,)).fetchone()
        if row is None or tuple(row) != ("work", self.upto):
            raise Moved

    def _sit(self, agent, action):
        self.agent = agent
        self.team.have(self.thread, agent)
        self.step(action)

    def _think(self, brief, schema, tools=None):
        self._still()

        def looks(name):
            self._still()
            self.step({"search_site": "search", "search_web": "web"}.get(name, "ask"), what=name)

        def writes():
            if tools and self.last != "write":
                self.step("write")
        found = self.team.mind.think(self.agent, brief, tools=tools, schema=schema, report=self.report, effort=cast.EFFORT[self.agent],
                                     on_tool=looks, on_write=writes, limit_usd=self.team.conf["case_usd"] - self.usd,
                                     paid=lambda usd: self.team.paid(self.case["client"], self.case["by"] == "mail", usd))
        self.usd += found.usd
        return found

    def _route(self):
        found = self.team.store.admin_thread(self.thread, time.time())
        new, given = _unanswered(found)
        self.upto, self.lang = new[-1]["id"], found["lang"]
        self.team.have(self.thread, "lotte")
        if next((step["action"] for step in reversed(found["steps"]) if step["action"] != "wait"), None) == "arrive":
            self.step("collect")
        self.step("read")
        if _person_asked(found):
            raise Held("person")
        if self.case["answers"] >= ANSWERS or day_of(given) != day_of(time.time()) and self.team.over(self.case["client"], self.case["by"] == "mail"):
            raise Held("limit")
        talk = self._talk(found, new)
        back = "" if new[-1]["at"] > given else ("\n\nThe publisher has read this request and gave it back to the team: choose a specialist, even if it asks for a person, or was "
                                                 "left to one before.")
        sorted_ = self._think(f"{talk}{back}\n\nSort this request.", cast.LOTTE).data
        self.lang = sorted_["lang"]
        if sorted_["kind"] == "person":
            raise Held(sorted_["reason"] if sorted_["reason"] in ("legal", "security", "threat") else "person")
        if sorted_["reason"] == "thanks":
            return self._send(cast.THANKS[self.lang])
        if sorted_["kind"] == "not_support":
            return self._send(cast.NOT_SUPPORT[self.lang])
        self.step("pass", to=sorted_["specialist"], say=sorted_["say"])
        say, body = self._answer(sorted_, talk)
        if any(files.partition("{}")[0] in m["text"] for m in new for _, files in NOT_READ.values()):
            body += "\n\n" + cast.ATTACHMENTS[self.lang]
        self._send(body, say)

    def _answer(self, sorted_, talk):
        """The specialist's work, then Nora's: (what she says, the text to send)."""
        assistant = self.team.assistant
        tools = Dated(assistant.snapshot, assistant.docs, self.lang, live=assistant._live())
        self.report = tools.report          # the same for both, whatever is published meanwhile
        now = datetime.fromtimestamp(time.time(), history.zone(history.TZ)).strftime("%A %Y-%m-%d %H:%M")
        first = "The first answer to this request: greet." if not self.case["answers"] else "The team already answered this request: no greeting."
        end = f"\n\nIt is {now} in Belgium. {first} Write in {LANGS[self.lang]}.{prompt._menu(self.lang)}"
        suite = self.team.suite
        told, free = suite.brief(self.thread, self.lang, time.time()) if suite else ("", {})
        evidence, sent_back, end = "", "", f"\n\n{told}{end}" if told else end
        while True:
            self._sit(sorted_["specialist"], "read")
            thought = self._think(f"{talk}\n\n<note from=\"Lotte\">{_close(sorted_['brief'])}</note>{sent_back}{end}", cast.SPECIALIST_BOOKS if suite and suite.hours else cast.SPECIALIST, tools)
            evidence = "\n".join(filter(None, (evidence, thought.evidence)))
            draft = thought.data
            if draft["outcome"] == "person" or not draft["reply"].strip():
                raise Held("unsure" if draft["why"] == "none" else draft["why"])
            slot = draft.get("slot", "").strip()
            if slot and slot not in free:
                raise Held("person")
            self.slot = free.get(slot)
            self.step("pass", to="nora", say=draft["say"])
            verdict, body = self._check(talk, AGENTS[self.agent], draft, evidence, end, last=bool(sent_back))
            if body is not None:
                return verdict["say"], body
            self.step("pass", to=sorted_["specialist"], say=verdict["say"])
            sent_back = (f"\n\n<evidence>\n{_close(_cut(evidence, FOUND))}\n</evidence>\n<proposal>\n{_close(draft['reply'])}\n</proposal>\n"
                         f"Nora sent your proposal back. <remark from=\"Nora\">{_close(verdict['to_specialist'])}</remark>")

    def _check(self, talk, author, draft, evidence, end, last):
        """Nora's decision, and the text to send, or None when the letter goes back. ``last``: it already did."""
        reply, refused = draft["reply"], []
        doubts = guard.notes(reply, talk + end, evidence, self.report, cast.HOUSE + cast.KNOWN)
        slot = f' slot="{draft["slot"].strip()}"' if self.slot else ""
        for _ in range(2):
            self._sit("nora", "check")
            told = "".join(f"\n- {doubt}" for doubt in doubts) or " none"
            brief = (f"{talk}\n\n<evidence>\n{_close(_cut(evidence, FOUND)) or 'No tool was used.'}\n</evidence>\n\n"
                     f"<proposal from=\"{author}\" outcome=\"{draft['outcome']}\"{slot}>\n{_close(reply)}\n</proposal>\n\nDoubts raised by code:{told}")
            if refused:
                brief += "\nThe code refuses to send this text because " + "; ".join(refused) + ". Put it right with \"fix\", or choose \"person\"."
            found = self._think(brief + end, cast.NORA_LAST if last or refused else cast.NORA).data
            if found["verdict"] == "person":
                raise Held("unsure" if found["why"] == "none" else found["why"])
            if found["verdict"] == "back":
                return found, None
            if found["verdict"] == "fix" and found["reply"].strip():
                reply = found["reply"]
            body = guard.plain(reply, self.report, self.lang)
            refused = guard.blocked(body)
            if not refused:
                return found, body
        raise Held("unsure")

    def _send(self, body, say=None):
        if self.team.mind.store.get("paused"):      # since the last call began: "nothing leaves" is what the owner reads
            raise Paused
        if self.slot:
            return self._meet(body, say)
        self._leave(body, say)

    def _meet(self, body, say):
        """Send the answer that takes, moves or cancels an appointment: the calendar first, since its link is in it."""
        suite, now = self.team.suite, time.time()
        if self.slot == google.CANCEL:
            self._leave(f"{body}\n\n{cast.CANCELLED[self.lang]}", say)
            self._surely(lambda: suite.cancel(self.thread, now))
            return self.team.support.tell_owner("Rendez-vous annulé", thread=self.thread)
        self._still()
        try:
            event, link = suite.book(self.thread, self.slot, now)
        except (google.Taken, google.Trouble) as exc:       # the person asked for it all the same: the publisher sees to it
            self.team.failed("appointment", exc)
            raise Held("person") from None
        day = google.when(self.slot, self.lang, suite.tz)
        try:
            self._leave(f"{body}\n\n{cast.BOOKED[self.lang].format(when=day, minutes=suite.minutes, link=link)}", say)
        except BaseException:
            suite.drop(event)
            raise
        self._surely(lambda: suite.keep(event, self.thread, now))
        self.team.support.tell_owner(f"Rendez-vous pris, {google.when(self.slot, 'fr', suite.tz)}", thread=self.thread)

    def _leave(self, body, say):
        if self.team.book.answer(self.thread, self.agent, body, time.time(), upto=self.upto, say=None if guard.blocked(say or "") else say) is None:
            raise Moved

    def _talk(self, found, new):
        """The request as every agent reads it: what is not ours is inside the marks, without a way out of them."""
        since = new[0]["id"]
        who = {"visitor": "Visitor", "human": "Publisher", "agent": "Team"}
        before = "\n".join(f"{who[m['from']]}: {_said(m['text'])}" for m in found["messages"] if m["from"] in who and m["id"] < since)
        merle = "\n".join(f"{'Visitor' if turn['role'] == 'user' else 'Merle'}: {_said(turn['text'])}" for turn in found["transcript"])
        screen = ", ".join(f"{name} {value}" for name, value in found["context"].items())
        parts = [("on_the_screen_of_the_visitor", screen), ("earlier_talk_with_Merle_the_AI_of_the_site", _cut(merle, TALK)), ("earlier_in_this_request", _cut(before, TALK)),
                 ("letter", "\n".join(f"Visitor: {_said(m['text'])}" for m in new))]
        inside = "\n".join(f"<{name}>\n{text}\n</{name}>" for name, text in parts if text)
        return f"<case category=\"{found['category']}\" came_by=\"{self.case['by']}\" page_in=\"{LANGS[found['lang']]}\">\n{inside}\n</case>"


def _unanswered(found):
    """What the visitor of a request wrote since its last answer, and when the publisher last gave it back."""
    letters = [m for m in found["messages"] if m["from"] == "visitor"]
    return ([m for m in letters if m["at"] >= (found["waiting"] or 0)] or letters[-1:],
            max((step["at"] for step in found["steps"] if (step["agent"], step["action"]) == ("owner", "pass")), default=0))


def _person_asked(found):
    """Whether its visitor asks for a person. The publisher had read what was there when they gave it back: that is no reason any more to leave it to them."""
    new, given = _unanswered(found)
    return any(_wants_a_person(m["text"]) for m in new if m["at"] > given)


def _wants_a_person(text):
    """Whether a message only asks for a person, in the words that we tell people to use: first, or right after a greeting or the subject of a letter."""
    plain = lambda said: fold(said.replace("’", "'")).rstrip(".")
    said = plain(text.strip())
    bare = lambda line: POLITE.sub("", line.strip(" .,!?'\"«»“”‘")).strip(" .,!?'\"«»“”‘")
    return said.startswith(tuple(map(plain, cast.BUTTON))) or len(text) <= 200 and any(bare(part.split("\n")[0]) in cast.PERSON for part in said.split("\n\n")[:2])
