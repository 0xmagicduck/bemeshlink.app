"""The team's Google Workspace: what the publisher writes for the agents, the appointments they make, the register of the requests.

``Suite`` works with a calendar, a folder of Google Docs and a Google Sheet that ``deploy/google/setup.py`` made, under the only rights it asked
for: what this app made itself, and whether the account is busy. Google refuses it everything else of the account, whatever an agent is made
to say, and no agent calls it: they read what ``brief`` gives, choose a time by its key, and the code does the rest.

Nothing waits for Google: ``sweep`` reads the notes and the calendar every few minutes, and an answer uses the last ones. Only an appointment is made
while the answer waits, since its link is in it. It is a row of ``appointments`` (support.py) before Google hears of it, so that none is left behind.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock

from .. import history
from ..pages import MONTHS
from ..support import CATEGORIES

KEY_FILE = "/etc/brumesh/google.key"
NEEDED = ("client_id", "client_secret", "refresh_token", "calendar", "folder", "register")
OWNED = "https://www.googleapis.com/auth/calendar.events.owned"        # the events of the calendars that the account owns: for the secretariat alone, and a key may be without it
TOKEN = "https://oauth2.googleapis.com/token"
CALENDAR, DRIVE, SHEETS = "https://www.googleapis.com/calendar/v3", "https://www.googleapis.com/drive/v3", "https://sheets.googleapis.com/v4"
TIMEOUT, SWEEP = 15, 300        # seconds: for one call, between two looks at what changed
STALE = 1800                    # seconds after which what the calendar said offers no time any more
NOTES, EVENTS, FILES = 12000, 4000, 20      # characters of the publisher's notes and of their events that the agents read; documents
SOON, AHEAD = 86400, 14         # seconds before an appointment at the earliest; days ahead at the latest
AT_MOST = 5                     # appointments to come, for everybody: a stranger could otherwise fill the calendar
HELD = 900                      # seconds after which an appointment whose answer never left is taken back
ROWS = 900                      # requests in the register, the last ones: a new sheet has 1000 rows
AGENDA = 60                     # days of the calendar that the agents know
WEEK = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAYS = {"fr": "lundi mardi mercredi jeudi vendredi samedi dimanche", "nl": "maandag dinsdag woensdag donderdag vrijdag zaterdag zondag",
        "en": "Monday Tuesday Wednesday Thursday Friday Saturday Sunday"}
AT = {"fr": "à", "nl": "om", "en": "at"}
STATES = {"waiting": "En attente", "answered": "Répondue", "closed": "Fermée"}
COLUMNS = ("N°", "Reçue le", "Par", "Sujet", "Langue", "État", "Chez", "Réponses de l’équipe", "Dernier mouvement", "Rendez-vous")
CANCEL = "cancel"               # in place of a time: the appointment is taken back
UPCOMING = "state IN ('held', 'booked')"


class Trouble(Exception):
    """A call that failed: ``word`` is key, network, busy (asked too often) or error, ``status`` that of HTTP, 0 when nothing came back. Never the
    words of Google, nor the address, which holds the number of a document."""

    def __init__(self, word, status=0):
        super().__init__(f"{word} {status or ''}".strip())
        self.word, self.status_code = word, status


class Taken(Exception):
    """The time was free when it was offered, and is not any more."""


def ranges(hours):
    """{day of the week, 0 for Monday: [(minute it begins, minute it ends)]} of ``team.google.hours``: {"tue": "12:00-13:00, 18:00-20:00"}."""
    out = {}
    for day, said in hours.items():
        spans = [re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)", part.strip()) for part in said.split(",")] if isinstance(said, str) else [None]
        spans = [span and (60 * int(span[1]) + int(span[2]), 60 * int(span[3]) + int(span[4])) for span in spans]
        if day not in WEEK or not all(span and span[0] < span[1] for span in spans):
            raise ValueError('team.google.hours must be as {"tue": "18:00-20:00", "sat": "10:00-12:00, 14:00-16:00"}')
        out[WEEK.index(day)] = spans
    return out


def key():
    """What setup.py wrote, from the host and never from the configuration. ValueError: why there is none, without a character of it."""
    path = os.environ.get("MESHINSIGHT_GOOGLE_KEY_FILE") or KEY_FILE
    try:
        found = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(found, dict) and all(isinstance(found.get(name), str) and found[name] for name in NEEDED):
            return found
        reason = "not a file of deploy/google/setup.py"
    except (OSError, ValueError) as exc:
        reason = type(exc).__name__
    raise ValueError(f"no Google key can be read in {path} ({reason})")


def when(at, lang, tz):
    day = datetime.fromtimestamp(at, tz)
    month = MONTHS[lang].split()[day.month - 1]
    return f"{DAYS[lang].split()[day.weekday()]} {day.day} {month} {day.year} {AT[lang]} {day:%H:%M}"


def _iso(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _seconds(said, tz):
    """The moment that Google gives, or the midnight of a day."""
    moment = datetime.fromisoformat(said.replace("Z", "+00:00"))
    return (moment if moment.tzinfo else moment.replace(tzinfo=tz)).timestamp()


class Suite:
    def __init__(self, store, conf, key, origins=None):
        """``store``: support.Store; ``conf``: the section team.google; ``key``: key(); ``origins``: {address of Google: another} (tests)."""
        self.store, self.key, self.origins = store, key, origins or {}
        self.hours, self.minutes = ranges(conf["hours"]), conf["minutes"]
        self.tz = history.zone(history.TZ)
        self.token = "", 0.0
        self.notes, self.events, self.cut = "", "", False       # as the agents read them
        self.docs, self.busy, self.looked = {}, [], float("-inf")       # {number: (version, name, text)}; (start, stop); when the calendar was read
        self.written, self.trouble, self.at = None, {}, None
        self.asking, self.making = Lock(), Lock()

    # --- calls ---

    def _open(self, request):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:
                return answer.read()
        except urllib.error.HTTPError as exc:
            with exc:
                said = exc.read(4000).decode("utf-8", "replace")
            word = ("busy" if exc.code == 429 or exc.code == 403 and re.search("rateLimit|quota", said, re.I) else "network" if exc.code >= 500
                    else "key" if exc.code == 401 or "invalid_grant" in said or "invalid_client" in said else "error")
            raise Trouble(word, exc.code) from None
        except (OSError, ValueError):
            raise Trouble("network") from None

    def _at(self, url):
        for origin, other in self.origins.items():
            url = url.replace(origin, other, 1) if url.startswith(origin) else url
        return url

    def _bearer(self, fresh=False):
        with self.asking:
            token, until = self.token
            if fresh or time.monotonic() >= until:
                body = urllib.parse.urlencode({"grant_type": "refresh_token", **{name: self.key[name] for name in NEEDED[:3]}}).encode()
                found = json.loads(self._open(urllib.request.Request(self._at(TOKEN), body)))
                token = found["access_token"]
                self.token = token, time.monotonic() + found.get("expires_in", 3600) - 120
            return token

    def call(self, method, url, body=None, match=None, **query):
        """What Google answers, as bytes. ``body``: what is sent as JSON, or bytes, sent as plain text; ``match``: the version of the event that may be changed."""
        address = self._at(url) + (f"?{urllib.parse.urlencode(query)}" if query else "")
        plain = isinstance(body, bytes)
        for fresh in (False, True):
            request = urllib.request.Request(address, body if plain or body is None else json.dumps(body).encode(), method=method)
            request.add_header("Authorization", f"Bearer {self._bearer(fresh)}")
            if match is not None:
                request.add_header("If-Match", match)
            if body is not None:
                request.add_header("Content-Type", "text/plain; charset=utf-8" if plain else "application/json")
            try:
                return self._open(request)
            except Trouble as exc:
                if exc.status_code != 401 or fresh:
                    raise

    def _json(self, *args, **query):
        return json.loads(self.call(*args, **query))

    def _calendar(self, path=""):
        return f"{CALENDAR}/calendars/{urllib.parse.quote(self.key['calendar'], safe='')}/events{path}"

    # --- what is read and written in the background ---

    def sweep(self, now=None):
        """Every part on its own: the notes are read although the register cannot be written. Seconds until the next time."""
        now = time.time() if now is None else now
        for part, work in (("appointments", self._withdraw), ("notes", self._read_notes), ("calendar", self._read_calendar), ("register", self._write_register)):
            try:
                work(now)
                self.trouble.pop(part, None)
                self.at = now
            except Trouble as exc:
                if self.trouble.get(part) != exc.word:
                    print(f"Support Google: {part} ({exc})", file=sys.stderr, flush=True)
                self.trouble[part] = exc.word
        return SWEEP

    def _read_notes(self, _now):
        """The Google Docs of the folder, those that this app made: Google hides the others from it."""
        folder = self.key["folder"].replace("\\", "\\\\").replace("'", "\\'")
        found = self._json("GET", f"{DRIVE}/files", q=f"'{folder}' in parents and mimeType='application/vnd.google-apps.document' and trashed=false",
                           fields="files(id,name,version)", orderBy="name", pageSize=FILES).get("files", [])
        docs = {}
        for one in found:
            known = self.docs.get(one["id"])
            if not known or known[0] != one["version"]:
                text = self.call("GET", f"{DRIVE}/files/{urllib.parse.quote(one['id'], safe='')}/export", mimeType="text/plain").decode("utf-8-sig", "replace")
                known = one["version"], one["name"], re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n")).strip()
            docs[one["id"]] = known
        text = "\n\n".join(f"# {name}\n{said}" for _, name, said in docs.values() if said)
        self.docs, self.notes, self.cut = docs, text[:NOTES], len(text) > NOTES

    def _read_calendar(self, now):
        """What the publisher put in the team's calendar, for the agents to tell, and when they are busy, there or in their own."""
        found = self._json("GET", self._calendar(), timeMin=_iso(now), timeMax=_iso(now + AGENDA * 86400), singleEvents="true", orderBy="startTime", maxResults=50)
        lines = []
        for event in found.get("items", []):
            if (event.get("extendedProperties") or {}).get("private", {}).get("request") or event.get("status") == "cancelled":
                continue
            start, end = event["start"], event["end"]
            whole = "date" in start
            begins, ends = (_seconds(side.get("dateTime") or side["date"], self.tz) for side in (start, end))
            first, last = datetime.fromtimestamp(begins, self.tz), datetime.fromtimestamp(ends - whole, self.tz)
            hours = f"{first:%A %Y-%m-%d}" + ("" if whole else f" {first:%H:%M}") + (f" to {last:%A %Y-%m-%d}" if last.date() != first.date() else "") + ("" if whole else f" to {last:%H:%M}")
            lines.append(" ".join(f"- {hours}: {event.get('summary', '')}{' (' + event['location'] + ')' if event.get('location') else ''}. "
                                  f"{re.sub('<[^>]+>', ' ', event.get('description', ''))[:300]}".split()))
        self.events = "\n".join(lines)[:EVENTS]
        if self.hours:
            self.busy, self.looked = self._busy(now), now

    def _busy(self, now, until=None):
        calendars = "primary", self.key["calendar"]
        found = self._json("POST", f"{CALENDAR}/freeBusy", {"timeMin": _iso(now), "timeMax": _iso(until or now + (AHEAD + 2) * 86400), "items": [{"id": one} for one in calendars]})["calendars"]
        # the main calendar comes under its own name, or under the one it was asked by
        if len(found) < len(calendars) or any(one.get("errors") for one in found.values()):
            raise Trouble("error")
        return [(_seconds(span["start"], self.tz), _seconds(span["end"], self.tz)) for one in found.values() for span in one["busy"]]

    def _write_register(self, _now):
        """One line for each request that is still in the database, without a word of it nor of who wrote it. Written whole: a deleted request leaves it."""
        day = lambda at: f"{datetime.fromtimestamp(at, self.tz):%Y-%m-%d %H:%M}"
        with closing(self.store.connect()) as db, db:
            rows = db.execute(
                "SELECT t.id, t.created, (SELECT COUNT(*) FROM letters l WHERE l.thread=t.id), (SELECT COUNT(*) FROM calls k WHERE k.thread=t.id), t.category, t.lang, t.state, c.stage,"
                " (SELECT COUNT(*) FROM messages m WHERE m.thread=t.id AND SUBSTR(m.author, 1, 6)='agent:'), t.updated,"
                f" (SELECT MAX(start) FROM appointments a WHERE a.thread=t.id AND a.{UPCOMING}) FROM threads t LEFT JOIN cases c ON c.thread=t.id ORDER BY t.id DESC LIMIT {ROWS}").fetchall()
        table = [list(COLUMNS)] + [[n, day(created), "E-mail" if mail else "Téléphone" if phone else "Site", CATEGORIES.get(category, category), lang, STATES[state],
                                    "" if state == "closed" else "Éditeur" if stage == "person" else "Équipe", answers, day(updated), day(meeting) if meeting else ""]
                                   for n, created, mail, phone, category, lang, state, stage, answers, updated, meeting in rows]
        if table == self.written:
            return
        sheet, last = f"{SHEETS}/spreadsheets/{urllib.parse.quote(self.key['register'], safe='')}/values/", chr(ord("A") + len(COLUMNS) - 1)
        self.written = None
        self.call("PUT", f"{sheet}A1:{last}{len(table)}", {"values": table}, valueInputOption="RAW")
        self.call("POST", f"{sheet}A{len(table) + 1}:{last}:clear", {})
        self.written = table

    def _withdraw(self, now):
        """Take out of the calendar the appointments that are cancelled or moved, whose answer never left, or whose request is gone."""
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE appointments SET state='gone' WHERE state='held' AND at<=?", (now - HELD,))
            gone = [event for event, in db.execute("SELECT event FROM appointments WHERE state='gone' OR thread NOT IN (SELECT id FROM threads)").fetchall()]
        for event in gone:
            try:
                self.call("DELETE", self._calendar(f"/{event}"), sendUpdates="none")
            except Trouble as exc:
                if exc.status_code not in (404, 410):      # the publisher deleted it, or it was never made
                    raise
            with closing(self.store.connect()) as db, db:
                db.execute("DELETE FROM appointments WHERE event=?", (event,))

    # --- appointments ---

    def _free(self, db, thread, busy, now):
        """The starts that can be offered to a request, soonest first."""
        client = db.execute("SELECT client FROM threads WHERE id=?", (thread,)).fetchone()
        others = db.execute(f"SELECT a.start, a.stop, t.client FROM appointments a JOIN threads t ON t.id=a.thread WHERE a.{UPCOMING} AND a.stop>? AND a.thread<>?", (now, thread)).fetchall()
        if client is None or len(others) >= AT_MOST or any(who == client[0] for _, _, who in others):
            return []
        mine = db.execute("SELECT start, stop FROM appointments WHERE thread=?", (thread,)).fetchall()       # those taken back too: the calendar may still have them
        busy = [span for span in busy if span not in {tuple(row) for row in mine}] + [(start, stop) for start, stop, _ in others]      # one's own may be moved by less than its length
        today, out = datetime.fromtimestamp(now, self.tz).date(), []
        for ahead in range(AHEAD + 1):
            day = today + timedelta(ahead)
            midnight = datetime(day.year, day.month, day.day, tzinfo=self.tz)
            for begins, ends in self.hours.get(day.weekday(), ()):
                for minute in range(begins, ends - self.minutes + 1, self.minutes):
                    start = midnight.replace(hour=minute // 60, minute=minute % 60).timestamp()
                    if start >= now + SOON and not any(a < start + 60 * self.minutes and start < b for a, b in busy):
                        out.append(start)
        return out

    def name(self, start):
        """A time as an agent chooses it."""
        return f"{datetime.fromtimestamp(start, self.tz):%Y-%m-%dT%H:%M}"

    def brief(self, thread, lang, now):
        """(what the agents are told of the notes, the calendar and the free times; {key: start, or CANCEL} of what they may choose)."""
        parts, free = [("notes", self.notes), ("calendar_of_the_publisher", self.events)], {}
        if self.hours:
            with closing(self.store.connect()) as db, db:
                free = {self.name(start): start for start in self._free(db, thread, self.busy, now)} if now - self.looked < STALE else {}
                mine = db.execute("SELECT start FROM appointments WHERE thread=? AND state='booked' AND stop>?", (thread, now)).fetchone()
            parts += [("free_times", "\n".join(f"{name} = {when(start, lang, self.tz)}" for name, start in free.items()) or "None now."),
                      ("appointment_of_this_person", when(mine[0], lang, self.tz) if mine else "None.")]
            if mine:
                free["cancel"] = CANCEL
        return "\n".join(f"<{name}>\n{text.replace('</', '‹/')}\n</{name}>" for name, text in parts if text), free

    def book(self, thread, start, now):
        """Make an appointment, whose answer has still to leave: (its number, for keep() or drop(); the address of its video call). Taken: too late."""
        stop, event = start + 60 * self.minutes, f"bml{uuid.uuid4().hex}"
        with self.making:
            busy = self._busy(now)
            with closing(self.store.connect()) as db, db:
                if start not in self._free(db, thread, busy, now):
                    raise Taken
                db.execute("INSERT INTO appointments(event, thread, start, stop, at, state) VALUES (?,?,?,?,?,'held')", (event, thread, start, stop, now))
        try:
            return event, self.meeting(event, f"Rendez-vous, demande n° {thread}", "Pris par l’équipe IA du support. La demande est dans /admin.", start, stop, {"request": str(thread)})
        except BaseException:
            self.drop(event)
            raise

    def meeting(self, event, summary, description, start, stop, private):
        """Put an event with a video call in the calendar: the address of the call."""
        made = self._json("POST", self._calendar(), {
            "id": event, "summary": summary, "description": description, "start": {"dateTime": _iso(start)}, "end": {"dateTime": _iso(stop)},
            "extendedProperties": {"private": private},
            "conferenceData": {"createRequest": {"requestId": event, "conferenceSolutionKey": {"type": "hangoutsMeet"}}}}, conferenceDataVersion=1, sendUpdates="none")
        for _ in range(3):
            if re.fullmatch(r"https://meet\.google\.com/[a-z-]{8,20}", made.get("hangoutLink") or ""):
                return made["hangoutLink"]
            time.sleep(1)       # Google may make the call a moment after the event
            made = self._json("GET", self._calendar(f"/{event}"))
        raise Trouble("error")

    def keep(self, event, thread, now):
        """The answer that tells of it has left: it takes the place of the one before."""
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE appointments SET state='gone' WHERE thread=? AND state='booked' AND stop>?", (thread, now))
            db.execute("UPDATE appointments SET state='booked' WHERE event=?", (event,))

    def drop(self, event):
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE appointments SET state='gone' WHERE event=?", (event,))

    def cancel(self, thread, now):
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE appointments SET state='gone' WHERE thread=? AND state='booked' AND stop>?", (thread, now))

    # --- the main calendar of the owner, for their secretariat (secretary.py): no agent of the visitors comes here ---

    @property
    def owned(self):
        """Whether the owner gave the right to their main calendar (setup.py writes what they said yes to)."""
        return OWNED in self.key.get("scope", "").split()

    def agenda(self, start, stop):
        """(the events between two moments, of the main calendar when the right is there and of the team's; when the account is busy)."""
        out = []
        for name, url in (("main", self._main()), ("team", self._calendar()))[not self.owned:]:
            found = self._json("GET", url, timeMin=_iso(start), timeMax=_iso(stop), singleEvents="true", orderBy="startTime", maxResults=100)
            out += [{"calendar": name, **self.event(one)} for one in found.get("items", []) if one.get("status") != "cancelled"]
        return sorted(out, key=lambda one: one["start"]), self._busy(start, stop)

    @staticmethod
    def _main(event=None):
        return f"{CALENDAR}/calendars/primary/events" + (f"/{urllib.parse.quote(event, safe='')}" if event else "")

    def event(self, found):
        """What the secretariat needs of an event: as Google gives it, or by its number in the main calendar."""
        found = self._json("GET", self._main(found)) if isinstance(found, str) else found
        start, stop = (_seconds(side.get("dateTime") or side["date"], self.tz) for side in (found["start"], found["end"]))
        return {"id": found["id"], "etag": found.get("etag"), "title": found.get("summary", ""), "start": start, "stop": stop, "whole": "date" in found["start"], "place": found.get("location", ""),
                "guests": [one.get("email", "") for one in found.get("attendees", []) if not one.get("self")], "repeats": "recurringEventId" in found, "series": "recurrence" in found}

    def change(self, how, event, etag, body, guests):
        """Create, move or delete an event of the main calendar. The number of a new one is ours, so that it is made once; another one is changed only in the
        version that was shown. Google writes to the ``guests``, if there are."""
        tell = {"sendUpdates": "all" if guests else "none"}
        if how == "create":
            try:
                self.call("POST", self._main(), {"id": event, **body}, **tell)
            except Trouble as exc:
                if exc.status_code != 409:      # it is there already
                    raise
        else:
            self.call("PATCH" if how == "move" else "DELETE", self._main(event), body, etag, **tell)

    def status(self, now):
        """For /admin: no word of a request nor of the notes."""
        with closing(self.store.connect()) as db, db:
            coming = db.execute("SELECT thread, start FROM appointments WHERE state='booked' AND stop>? AND thread IN (SELECT id FROM threads) ORDER BY start", (now,)).fetchall()
        return {"trouble": dict(self.trouble), "at": self.at, "docs": len(self.docs), "characters": len(self.notes), "cut": self.cut, "bookable": bool(self.hours),
                "appointments": [{"thread": thread, "start": start} for thread, start in coming]}
