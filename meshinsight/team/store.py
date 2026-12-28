"""Who has a request, what was done with it, and what was answered: the cases and the steps of the support team.

The tables are in the support database, made and explained by support.py: SCHEMA. A case is

    new      to be taken up              ──next()──>    work
    work     an agent has it             ──answer()──>  done,   ──again()──> waiting,   ──hold()──> person
    waiting  as new, but not before due (budget, pause, an error, a newer message)
    person   the owner's, until give()
    done     answered or closed          ──a new message, then adopt()──> new
    call     its caller is on the line, until phone.py hangs up: new, person, closed or deleted

support.py writes it with the request: ``person``, or ``done`` when the request is for the team, which adopt() then takes as any other message.
``office.py`` calls adopt() then next() at start-up and each time it is told that something arrived; nothing is lost when that call is.
The step that tells of a change is written with it, in one transaction, so that the story never contradicts the thread: ``arrive``
by adopt(), ``send`` and ``sent`` by answer(), ``hold`` by hold() and take(), ``close`` by whoever closes. The team adds the others with
step(): collect, read, pass, search, web, ask, write, check, and ``wait`` before again().
"""
from __future__ import annotations

from contextlib import closing, contextmanager

from .. import database
from ..feedback import text
from ..support import REPORTS, Refused

TRIES = 3                   # times a case is taken up before the person gets it
OPEN = "('new', 'work', 'waiting')"


class Book:
    """Make one per process and database: a case the process before left in ``work`` is new again, and from then on the threads of
    this store say that a team has them. Every method opens a connection of its own and commits: call none inside a transaction, and
    hold no transaction during a call to a model or a mail server.

    ``postman``: team/mail.py: Postman, or None. Its ``queue(db, thread, message, kind, now)`` is called in the transaction that
    writes a message to a person who wrote by mail; it only writes its row there."""

    def __init__(self, store):
        self.store, self.postman = store, None
        store.book = self
        with self._writing() as db:
            db.execute("UPDATE cases SET stage='new' WHERE stage='work'")
            # answered or closed by a version that knows no team, put back for a while
            db.execute(f"UPDATE cases SET stage='person' WHERE stage IN {OPEN} AND thread IN (SELECT id FROM threads WHERE state<>'waiting')")

    @contextmanager
    def _writing(self):
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _tell(self, what, found):
        if self.store.tell:
            self.store.tell(what, found)

    # --- the queue ---

    def adopt(self, now):
        """Take every request of the team in which its visitor wrote since the end of its case, or for the first time: how many."""
        with self._writing() as db:
            rows = db.execute("SELECT t.id, t.waiting FROM threads t JOIN cases c ON c.thread=t.id WHERE t.state='waiting' AND c.stage='done' ORDER BY t.id").fetchall()
            for thread, waiting in rows:
                self._arrive(db, thread, waiting)
            return len(rows)

    def _arrive(self, db, thread, waiting):
        self._reset(db, thread, "new", waiting)
        letter = db.execute("SELECT 1 FROM mail_in WHERE thread=? AND at>=? LIMIT 1", (thread, waiting)).fetchone()
        self.store._step(db, thread, "lotte", "arrive", waiting, by="mail" if letter else "site")

    def next(self, now):
        """Take up the oldest due case, or None. One already taken up TRIES times without an end goes to the person."""
        held, case = [], None
        with self._writing() as db:
            while case is None and (row := db.execute("SELECT thread, tries FROM cases WHERE stage IN ('new', 'waiting') AND due<=?"
                                                      " ORDER BY due, thread LIMIT 1", (now,)).fetchone()):
                if row[1] >= TRIES:
                    held.append(self._hold(db, row[0], "unsure", now, None, "nora"))
                    continue
                db.execute("UPDATE cases SET stage='work', tries=tries+1 WHERE thread=?", (row[0],))
                case = self._case(db, row[0])
        for found in held:
            self._tell("hold", found)
        return case

    def again(self, thread, due, why, tries=None):
        """Put down a case in ``work`` until ``due``. ``tries``: the count to go on from; 0 when the case is not at fault (budget, pause,
        a newer message), so that it never ends with the person for that."""
        with self._writing() as db:
            db.execute("UPDATE cases SET stage='waiting', due=?, why=?, tries=COALESCE(?, tries) WHERE thread=? AND stage='work'",
                       (due, why or "", tries, thread))

    @staticmethod
    def _case(db, thread):
        row = db.execute("SELECT thread, stage, due, tries, answers, why, (SELECT client FROM threads t WHERE t.id=c.thread),"
                         " (SELECT COUNT(*) FROM letters l WHERE l.thread=c.thread), (SELECT COUNT(*) FROM calls k WHERE k.thread=c.thread)"
                         " FROM cases c WHERE thread=?", (thread,)).fetchone()
        return row and {**dict(zip(("thread", "stage", "due", "tries", "answers", "why", "client"), row)), "by": "mail" if row[7] else "phone" if row[8] else "site"}

    def case(self, thread):
        """{thread, stage, due, tries, answers, why, client, by}, or None: deleted. ``answers``: sent by the team since the start, or since the
        owner gave the thread; ``client``: the hash of who opened it; ``by``: "mail" when the request came by mail, "phone" when it was said in a call."""
        with closing(self.store.connect()) as db, db:
            return self._case(db, thread)

    @staticmethod
    def _reset(db, thread, stage, due):
        db.execute("INSERT INTO cases(thread, stage, due) VALUES (?,?,?)"
                   " ON CONFLICT(thread) DO UPDATE SET stage=excluded.stage, due=excluded.due, tries=0, why=''", (thread, stage, due))

    # --- the story ---

    def step(self, thread, agent, action, now, **detail):
        """Add a step and give it as the API shows it. support.Refused when the request was deleted meanwhile: nobody is left to
        work for."""
        with self._writing() as db:
            self.store._by_id(db, thread)
            return self.store._step(db, thread, agent, action, now, **detail)

    def steps(self, thread, after=0):
        with closing(self.store.connect()) as db, db:
            return self.store._steps(db, thread, after)

    # --- how a case ends ---

    @staticmethod
    def _say(db, thread, agent, body, now):
        body = text(body, len(body)).encode("utf-8", "ignore").decode()
        return database.inserted_id(db, "INSERT INTO messages(thread, at, author, body) VALUES (?,?,?,?)", (thread, now, f"agent:{agent}", body))

    def answer(self, thread, agent, body, now, *, upto, close=False, say=None):
        """Send an answer, and notify the visitor who asked for it: the number of the message. None when nothing was written: the
        visitor wrote after ``upto``, the number of the last message of theirs that was read (the case is still in ``work``: use again()),
        or the case is not the team's any more (closed, deleted or taken by the owner: case() tells). ``say``: Nora's words on the
        ``send`` step."""
        with self._writing() as db:
            if (not db.execute("SELECT 1 FROM cases WHERE thread=? AND stage='work'", (thread,)).fetchone()
                    or db.execute("SELECT 1 FROM messages WHERE thread=? AND author='visitor' AND id>?", (thread, upto)).fetchone()):
                return None
            message = self._say(db, thread, agent, body, now)
            # its column "answered" is left alone: the time of a person's first reply (Store.typical_h)
            db.execute("UPDATE threads SET state='answered', waiting=NULL, updated=? WHERE id=?", (now, thread))
            db.execute("UPDATE cases SET stage='done', answers=answers+1, tries=0, why='' WHERE thread=?", (thread,))
            self.store._send(db, thread, message, agent, now, say)
            if close:
                self.store._close(db, thread, "agent", now, agent)
            found = self.store._by_id(db, thread)
        self._tell("answer", found)
        return message

    def hold(self, thread, why, now, body=None, agent=None):
        """Leave a case to the person, who gets a notification, with an optional message of ``agent`` to the visitor, who still waits.
        Whether it was still the team's to leave."""
        with self._writing() as db:
            found = self._hold(db, thread, why, now, body, agent or "nora")
        if found:
            self._tell("hold", found)
        return found is not None

    def _hold(self, db, thread, why, now, body, agent):
        if not db.execute(f"UPDATE cases SET stage='person', why=? WHERE thread=? AND stage IN {OPEN}", (why, thread)).rowcount:
            return None
        if body:
            self.store._carry(db, thread, self._say(db, thread, agent, body, now), "agent", now)
            db.execute("UPDATE threads SET updated=? WHERE id=?", (now, thread))
        self.store._step(db, thread, agent, "hold", now, why=why)
        return self.store._by_id(db, thread)

    # --- the owner's buttons ---

    def give(self, thread, now):
        """The owner gives a request to the team, which takes up what still waits for an answer; the others wait for the next message. The step
        tells office.py that the owner has read what is there."""
        with self._writing() as db:
            found = self.store._by_id(db, thread)
            if found["client"] == REPORTS:
                raise Refused(400, "invalid", "Un signalement n’a pas de visiteur à qui l’équipe pourrait répondre")
            case = self._case(db, thread)
            if case and case["stage"] != "person":
                return
            if found["state"] != "waiting":
                self._reset(db, thread, "done", now)
            else:
                if not self.store._begun(db, thread):
                    self._arrive(db, thread, found["waiting"])
                self._reset(db, thread, "new", now)
                self.store._step(db, thread, "owner", "pass", now, to="lotte")
            db.execute("UPDATE cases SET answers=0 WHERE thread=?", (thread,))

    def take(self, thread, now):
        """The owner takes a request: what the team was writing is not sent."""
        with self._writing() as db:
            if self.store._by_id(db, thread)["state"] == "closed":
                raise Refused(409, "closed", "Cette demande est fermée")
            self.store._take(db, thread)
            if self.store._begun(db, thread):
                self.store._step(db, thread, "owner", "hold", now, why="person")
