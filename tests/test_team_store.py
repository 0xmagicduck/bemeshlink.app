"""The cases and the steps of the support team: who has a request, what its visitor reads of it, what happens when the visitor writes or
deletes meanwhile, when the process dies, and what is left of a request that came by mail. No model, no mailbox."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from tests import nokey
from meshinsight import assistant, privacy, support as S, team
from meshinsight.config import load_config
from meshinsight.team.store import TRIES, Book

DAY = 86400
KEY = "ab" * 32
SAID = {"category": "help", "lang": "fr", "message": "Bonjour", "contact": "", "context": {}, "transcript": [], "team": True}


def secret(n):
    return f"{n:043d}"


class Postman:
    """Writes the rows of team/mail.py: Postman."""

    def queue(self, db, thread, message, kind, now):
        db.execute("INSERT INTO mail_out(thread, cause, message_id, rcpt, raw, due, at) VALUES (?,?,?,'jean@example.org','To: jean@example.org',?,?)",
                   (thread, f"{thread}:{message}", f"<{thread}.{message}@test>", now, now))


class BookTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "support.db"
        self.store = S.Store(self.path)
        self.book = Book(self.store)
        self.told = []
        self.store.tell = lambda what, thread: self.told.append((what, thread["id"]))

    def rows(self, query):
        with closing(self.store.connect()) as db:
            return [tuple(row) for row in db.execute(query).fetchall()]

    def ask(self, n=1, at=100.0):
        self.store.create(secret(n), f"net{n}", SAID, at)

    def by_mail(self, n=1, at=100.0):
        """What team/mail.py does with a letter: everything in one transaction."""
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            thread, new = self.store._create(db, secret(n), f"{S.BY_MAIL}{n}", {**{key: value for key, value in SAID.items() if key != "team"}, "contact": "jean@example.org"}, at)
            db.execute("INSERT INTO letters(thread, key, address, name, subject) VALUES (?, 'k', 'jean@example.org', 'Jean', 'Mon répéteur')", (thread,))
            db.execute("INSERT INTO mail_in(key, at, uidvalidity, uid, thread, message_id) VALUES (?, ?, 1, 7, ?, '<a@b>')", (f"k{n}", at, thread))
        self.assertTrue(new)
        return thread

    def work(self, now=200.0):
        self.book.adopt(now)
        return self.book.next(now)

    def story(self, thread=1):
        return [(s["agent"], s["action"], *(s[k] for k in ("by", "to", "why", "say") if k in s)) for s in self.book.steps(thread)]

    def seen(self, n=1):
        thread = self.store.read(secret(n))
        return thread["state"], thread["stage"]

    def test_a_request_is_taken_up_answered_and_taken_up_again(self):
        self.ask()
        self.assertEqual((self.seen(), self.book.next(150.0), self.book.case(1)["client"]), (("waiting", "team"), None, "net1"))
        self.assertEqual((self.book.adopt(150.0), self.book.adopt(151.0)), (1, 0))
        case = self.book.next(200.0)
        self.assertEqual({k: case[k] for k in ("thread", "stage", "tries", "answers", "by")}, {"thread": 1, "stage": "work", "tries": 1, "answers": 0, "by": "site"})
        self.assertIsNone(self.book.next(201.0))            # one at a time has it
        step = self.book.step(1, "lotte", "pass", 202.0, to="bram", say="  Une panne\nde répéteur ", why=None)
        self.assertEqual({k: v for k, v in step.items() if k != "id"}, {"at": 202.0, "agent": "lotte", "action": "pass", "to": "bram", "say": "Une panne de répéteur"})
        self.assertEqual(self.book.steps(1)[-1], step)
        self.assertEqual(self.book.steps(1, after=step["id"]), [])
        message = self.book.answer(1, "bram", "Il est \x00tombé à midi.\ud800", 210.0, upto=1, say="Tout est vérifié.")
        shown = self.store.read(secret(1))
        self.assertEqual((shown["state"], shown["stage"], shown["messages"][-1]),
                         ("answered", "done", {"id": message, "from": "agent", "agent": "bram", "at": 210.0, "text": "Il est tombé à midi."}))
        self.assertEqual(shown["steps"], self.book.steps(1))
        self.assertEqual(self.story(), [("lotte", "arrive", "site"), ("lotte", "pass", "bram", "Une panne de répéteur"),
                                        ("bram", "send", "site", "Tout est vérifié."), ("bram", "sent", "site")])
        self.assertEqual(self.told, [("answer", 1)])
        self.store.write(secret(1), "net1", "Et maintenant ?", 300.0)
        self.assertEqual(self.seen(), ("waiting", "team"))
        case = self.work(301.0)
        self.assertEqual((case["thread"], case["tries"], case["answers"]), (1, 1, 1))
        self.assertEqual((self.story()[-1], self.book.steps(1)[-1]["at"]), (("lotte", "arrive", "site"), 300.0))

    def test_a_newer_message_stops_the_answer_that_has_not_read_it(self):
        self.ask()
        self.work()
        upto = self.store.read(secret(1))["messages"][-1]["id"]
        self.store.write(secret(1), "net1", "J'oubliais", 205.0)
        steps = self.book.steps(1)
        self.assertIsNone(self.book.answer(1, "bram", "Trop tôt", 210.0, upto=upto))
        self.assertEqual((self.seen(), self.book.steps(1), self.told, len(self.store.read(secret(1))["messages"])), (("waiting", "team"), steps, [], 2))
        self.assertEqual(self.book.case(1)["stage"], "work")
        self.book.again(1, 210.0, "", tries=0)
        self.assertEqual(self.book.next(210.0)["tries"], 1)
        self.assertIsNotNone(self.book.answer(1, "bram", "Avec tout", 220.0, upto=upto + 1))

    def test_what_is_no_longer_the_teams_is_not_answered(self):
        """Closed, deleted, or in the owner's hands while an agent was writing."""
        ends = [lambda n: self.store.close(secret(n), 205.0), lambda n: self.store.delete(secret(n)), lambda n: self.book.take(n, 205.0),
                lambda n: self.store.reply(n, "Je m'en occupe", 205.0)]
        for n, end in enumerate(ends, 1):
            self.ask(n)
            self.assertEqual(self.work()["thread"], n)
            end(n)
            self.assertIsNone(self.book.answer(n, "bram", "Trop tard", 210.0, upto=99))
            self.assertFalse(self.book.hold(n, "unsure", 210.0))
            self.book.again(n, 210.0, "error")
            self.assertIsNone(self.book.next(211.0))
        self.assertEqual([self.seen(n) for n in (1, 3, 4)], [("closed", "done"), ("waiting", "person"), ("answered", "person")])
        self.assertIsNone(self.book.case(2))
        self.assertRaises(S.Refused, self.book.step, 2, "bram", "write", 212.0)
        self.assertEqual((self.told, self.rows("SELECT COUNT(*) FROM steps WHERE thread=2")), ([], [(0,)]))

    def test_the_oldest_due_case_comes_first_and_none_before_its_time(self):
        self.ask(1, 100.0)
        self.ask(2, 90.0)
        self.assertEqual(self.work()["thread"], 2)
        self.book.again(2, 500.0, "budget")
        self.assertEqual((self.book.case(2)["stage"], self.book.case(2)["why"], self.seen(2)), ("waiting", "budget", ("waiting", "team")))
        self.assertEqual((self.book.next(300.0)["thread"], self.book.next(499.0)), (1, None))
        self.assertEqual(self.book.next(500.0)["thread"], 2)

    def test_a_dead_process_gives_its_cases_back_and_a_poisoned_one_ends_with_the_person(self):
        self.ask()
        self.work()
        for tries in range(2, TRIES + 1):
            self.assertIsNone(self.book.next(200.0))
            self.book = Book(self.store)                    # as at the next start
            self.assertEqual(self.book.next(200.0)["tries"], tries)
        self.ask(2)
        self.book = Book(self.store)
        self.assertEqual(self.work(300.0)["thread"], 2)     # the poisoned one does not stop the queue
        self.assertEqual((self.seen(1), self.book.case(1)["why"], self.told), (("waiting", "person"), "unsure", [("hold", 1)]))
        self.assertEqual(self.story()[-1], ("nora", "hold", "unsure"))

    def test_the_person_keeps_a_request_until_it_is_given_back(self):
        self.ask()
        self.work()
        self.assertTrue(self.book.hold(1, "legal", 210.0, "Une personne va vous lire.", "victor"))
        self.assertEqual((self.seen(), self.told, self.story()[-1]), (("waiting", "person"), [("hold", 1)], ("victor", "hold", "legal")))
        self.assertEqual(self.store.read(secret(1))["messages"][-1]["agent"], "victor")
        self.store.reply(1, "Bonjour", 220.0)
        self.assertEqual(self.story()[-2:], [("owner", "send", "site"), ("owner", "sent", "site")])
        self.store.write(secret(1), "net1", "Merci, encore ceci", 230.0)
        self.assertEqual((self.work(231.0), self.seen()), (None, ("waiting", "person")))
        self.book.give(1, 240.0)
        self.assertEqual((self.story()[-1], self.book.next(240.0)["thread"]), (("owner", "pass", "lotte"), 1))
        self.book.take(1, 250.0)
        self.assertEqual((self.story()[-1], self.book.case(1)["stage"]), (("owner", "hold", "person"), "person"))
        self.store.reply(1, "Voilà", 260.0)
        steps = self.story()
        self.book.give(1, 270.0)                            # nothing waits: the team has it from the next message on
        self.assertEqual((self.story(), self.book.next(271.0)), (steps, None))
        self.store.write(secret(1), "net1", "Et ceci", 280.0)
        self.assertEqual(self.work(281.0)["thread"], 1)
        self.book.answer(1, "bram", "ok", 290.0, upto=99)
        self.store.write(secret(1), "net1", "Encore", 300.0)
        self.assertEqual(self.work(301.0)["answers"], 1)
        self.book.hold(1, "limit", 302.0)
        self.book.give(1, 303.0)
        self.assertEqual(self.book.case(1)["answers"], 0)   # or the same limit would send it back at once

    def test_a_request_the_owner_had_before_the_team_stays_the_owners(self):
        old = self.path.with_name("old.db")
        with closing(sqlite3.connect(old)) as db, db:       # as the version before made it
            db.executescript(S.SCHEMA[:S.SCHEMA.index("CREATE TABLE IF NOT EXISTS cases")])
            for n, author in ((1, "human"), (2, "note")):
                db.execute("INSERT INTO threads(secret, client, lang, category, created, updated, waiting) VALUES (?,'net','fr','help',1,1,1)", (f"{n}",))
                db.execute("INSERT INTO messages(thread, at, author, body) VALUES (?,1,?,'x')", (n, author))
        self.store = S.Store(old)
        S.Store(old)                                        # again, on tables that are there
        self.book = Book(self.store)
        self.assertEqual((self.work(), self.book.case(1)["stage"], self.book.case(2)["stage"], self.story(2)), (None, "person", "person", []))
        self.book.give(2, 210.0)
        self.assertEqual((self.story(2), self.book.next(210.0)["thread"]), ([("lotte", "arrive", "site"), ("owner", "pass", "lotte")], 2))

    def test_a_request_is_the_teams_when_its_page_said_so_or_when_it_came_by_mail_and_a_restart_changes_nothing(self):
        self.ask(1)
        self.store.create(secret(2), "net2", {**SAID, "team": False}, 101.0)       # an old page, still open, that says "a person"
        self.by_mail(3, 102.0)
        self.store.book = None
        self.ask(4, 103.0)                                  # the team was turned off since the page was read
        self.store = S.Store(self.path)                     # before the team looked at any of them
        self.book = Book(self.store)
        self.assertEqual([self.seen(n)[1] for n in (1, 2, 3, 4)], ["team", "person", "team", "person"])
        self.assertEqual(self.book.adopt(200.0), 2)
        self.store.write(secret(2), "net2", "Et ceci", 210.0)
        self.assertEqual((self.book.adopt(211.0), self.seen(2)), (0, ("waiting", "person")))
        self.store.book = None                              # turned off: the page says that a person answers
        self.store.write(secret(1), "net1", "Encore ceci", 220.0)
        self.book = Book(self.store)
        self.assertEqual([self.seen(n)[1] for n in (1, 3)], ["person", "team"])

    def test_what_was_answered_or_closed_without_the_team_is_not_answered_again(self):
        for n in (1, 2, 3):
            self.ask(n)
        self.book.adopt(110.0)
        with closing(self.store.connect()) as db, db:       # as a version that knows no team does, put back for a while
            db.execute("UPDATE threads SET state='answered', waiting=NULL WHERE id=1")
            db.execute("UPDATE threads SET state='closed', waiting=NULL WHERE id=2")
        self.book = Book(self.store)
        self.assertEqual((self.work()["thread"], self.book.next(201.0)), (3, None))

    def test_letters_have_half_of_the_room_and_none_of_the_sites(self):
        """One person has as many addresses as they like, and must not close the page."""
        with mock.patch.object(S, "DAILY_ALL", 4):
            for n in (1, 2):
                self.by_mail(n)
            self.assertRaises(S.Refused, self.by_mail, 3)
            for n in range(4, 8):
                self.ask(n)
            self.assertRaises(S.Refused, self.ask, 8)
        with mock.patch.object(S, "OPEN_ALL", 5):
            self.assertRaises(S.Refused, self.by_mail, 9)
            self.assertTrue(self.store.accepting())         # six wait in all, four of the site
            self.ask(10)
            self.assertFalse(self.store.accepting())

    def test_a_report_never_goes_to_the_team(self):
        self.store.report("Une image", "fr", 100.0)
        self.assertIsNone(self.work())
        self.assertRaises(S.Refused, self.book.give, 1, 210.0)
        self.assertEqual(self.store.admin_thread(1, 210.0)["stage"], "person")

    def test_an_agent_closes_and_silence_closes(self):
        self.ask(1)
        self.work()
        self.book.answer(1, "ines", "Bonne journée", 210.0, upto=99, close=True)
        thread = self.store.read(secret(1))
        self.assertEqual((thread["state"], thread["stage"], thread["closed_by"], self.story()[-1]), ("closed", "done", "agent", ("ines", "close")))
        self.ask(2, 300.0)
        self.work(300.0)
        self.store.age(300.0 + 90 * DAY, 90)
        self.assertEqual((self.seen(2), self.story(2)[-1], self.store.read(secret(2))["closed_by"]), (("closed", "done"), ("lotte", "close"), "time"))
        self.assertRaises(S.Refused, self.book.take, 2, 400.0)

    def test_an_answer_counts_as_one_but_not_as_a_persons(self):
        for n in range(1, S.TYPICAL + 1):
            self.ask(n)
            self.work()
            self.book.answer(n, "bram", "ok", 210.0, upto=99)
        for n in range(1, S.IN_A_ROW + 1):
            self.store.write(secret(1), "net1", "x", 210.0 + n)
        self.assertRaises(S.Refused, self.store.write, secret(1), "net1", "x", 230.0)
        self.work(230.0)
        self.book.answer(1, "bram", "ok", 231.0, upto=99)
        self.store.write(secret(1), "net1", "x", 232.0)     # answered: the count starts again
        for n in range(1, S.TYPICAL + 1):
            self.store.reply(n, "ok", 7200.0)
        self.assertIsNone(self.store.typical_h(8000.0))     # none of these waited for a person from the start
        for n in range(11, 11 + S.TYPICAL):
            self.ask(n, 0.0)
            self.work()
            self.book.hold(self.store.number(secret(n)), "person", 210.0, "Une personne vous répondra.")
            self.store.reply(self.store.number(secret(n)), "ok", 7200.0)
        self.assertEqual(self.store.typical_h(8000.0), 2.0)

    def test_answered_requests_leave_room_for_new_ones(self):
        """Nobody closes what the team answered: it would fill the site, and one person's three places, for 90 days."""
        with mock.patch.object(S, "OPEN_ALL", 2), mock.patch.object(S, "OPEN", 1):
            for n in (1, 2):
                self.ask(n)
                self.work()
                self.book.answer(n, "bram", "ok", 210.0, upto=99)
            self.store.create(secret(3), "net1", SAID, 220.0)
            self.assertRaises(S.Refused, self.store.create, secret(4), "net1", SAID, 221.0)
            self.ask(5, 222.0)
            self.assertRaises(S.Refused, self.ask, 6, 223.0)

    def test_the_owners_list_starts_with_what_the_team_left(self):
        for n in range(1, 5):
            self.ask(n, 100.0 + n)
        self.book.adopt(200.0)
        self.book.hold(3, "security", 210.0)
        self.book.next(210.0)
        self.book.answer(1, "bram", "ok", 211.0, upto=99)
        self.store.report("Une image", "fr", 220.0)
        self.assertEqual([(t["id"], t["stage"], t["why"]) for t in self.store.inbox(230.0)["threads"]],
                         [(3, "person", "security"), (5, "person", None), (2, "team", None), (4, "team", None), (1, "done", None)])
        self.assertEqual([s["action"] for s in self.store.admin_thread(3, 230.0)["steps"]], ["arrive", "hold"])

    def test_a_letter_leaves_with_the_answer_or_not_at_all(self):
        thread = self.by_mail()
        self.book.postman = Postman()
        self.assertEqual((self.work()["by"], self.story()), ("mail", [("lotte", "arrive", "mail")]))
        self.book.answer(thread, "bram", "ok", 210.0, upto=99)
        self.assertEqual(self.story()[1:], [("bram", "send", "mail")])          # "sent" is written when it is true
        self.store.write(secret(1), "net1", "Merci", 220.0)                     # on the page this time
        self.work(221.0)
        self.assertEqual(self.story()[-1], ("lotte", "arrive", "site"))
        self.book.hold(thread, "person", 230.0, "Une personne vous répondra.")
        self.store.reply(thread, "Bonjour", 240.0)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM mail_out"), [(3,)])
        self.store.write(secret(1), "net1", "Encore", 250.0)
        self.book.give(thread, 251.0)
        self.book.next(251.0)
        before = self.store.read(secret(1))
        with mock.patch.object(Postman, "queue", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.book.answer(thread, "bram", "ok", 260.0, upto=99)
        self.assertEqual((self.store.read(secret(1)), self.book.case(thread)["stage"]), (before, "work"))
        self.book.postman = None                                                # the mail is off: the letter waits for it
        self.book.answer(thread, "bram", "ok", 270.0, upto=99)
        self.assertEqual((self.story()[-1], self.rows("SELECT raw, state FROM mail_out ORDER BY id DESC LIMIT 1")), (("bram", "send", "mail"), [("", "queued")]))

    def test_a_deleted_request_leaves_only_what_empties_the_mailbox(self):
        thread = self.by_mail()
        self.book.postman = Postman()
        self.work()
        for at in (210.0, 220.0):
            self.book.answer(thread, "bram", "ok", at, upto=99)
            self.store.write(secret(1), "net1", "Encore", at + 1)
            self.work(at + 2)
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE mail_out SET state='sent' WHERE id=1")
            db.execute("INSERT INTO mail_in(key, at, uidvalidity, uid) VALUES ('not support', 100.0, 1, 8)")
        self.store.delete(secret(1))
        for table in ("threads", "messages", "cases", "steps", "letters"):
            self.assertEqual(self.rows(f"SELECT COUNT(*) FROM {table}"), [(0,)], table)
        self.assertEqual(self.rows("SELECT rcpt, raw, state FROM mail_out"), [("", "", "sent")])       # the one not sent yet never leaves
        self.assertEqual(self.rows("SELECT message_id FROM mail_in WHERE thread IS NOT NULL AND thread NOT IN (SELECT id FROM threads)"), [("<a@b>",)])
        self.store.age(100.0 + 3 * DAY, 1)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM mail_in"), [(2,)])
        self.store.age(100.0 + 7 * DAY, 1)
        self.assertEqual(self.rows("SELECT key FROM mail_in"), [("k1",)])

    def test_node_erase_reaches_the_steps_and_the_letters(self):
        thread = self.by_mail()
        self.book.adopt(200.0)
        self.book.step(thread, "lotte", "pass", 201.0, to="bram", say=f"Pour {KEY}")
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE letters SET subject=?", (f"Mon nœud {KEY.upper()}",))
            db.execute("INSERT INTO mail_out(thread, cause, message_id, rcpt, raw, due, at) VALUES (?,'c','m','r',?,1,1)", (thread, f"Le n=C5=93ud {KEY[:20]}=\r\n{KEY[20:]} est"))
        for apply in (False, True, True):
            out = {}
            with closing(self.store.connect()) as db:
                privacy._erase_support(db, KEY, apply, out)
            left = json.dumps(self.rows("SELECT * FROM steps") + self.rows("SELECT * FROM letters") + self.rows("SELECT * FROM mail_out"))
            if not apply:
                self.assertIn(KEY, left)
        self.assertEqual(out["support"], 0)
        self.assertNotIn(KEY[:8], left.lower())
        self.assertEqual((self.book.steps(thread)[-1]["say"], self.rows("SELECT raw FROM mail_out")), ("Pour […]", [("Le n=C5=93ud [...] est",)]))


class SettingsTests(unittest.TestCase):
    def test_a_setting_that_means_nothing_is_refused(self):
        cfg = load_config(None)
        self.assertEqual(team.settings(cfg), team.DEFAULTS)
        self.assertEqual(team.settings({"team": {"mail": {"address": "a@example.org"}}})["mail"]["folder"], "Support")
        self.assertEqual(team.settings(load_config(Path(__file__).parent.parent / "config.example.json"))["monthly_usd"], 30.0)
        for bad in ({"budget": 1}, {"mail": {"password": "x"}}, {"mail": "x@example.org"}, {"mail": {"address": "Jean <x@example.org>"}}, {"mail": {"folder": ""}},
                    {"mail": {"imap": None}}, {"daily_usd": 0}, {"monthly_usd": True}, {"cases": 1.5}):
            with self.assertRaises(ValueError, msg=bad):
                team.settings({"team": bad})
            self.assertFalse(team.active({**cfg, "team": bad}))

    def test_it_needs_the_owners_room_and_merle(self):
        cfg = load_config(None)
        self.assertFalse(team.active(cfg))
        with nokey.awake():
            self.assertFalse(team.active(cfg))
            with mock.patch.dict("os.environ", nokey.ADMIN):
                self.assertTrue(assistant.active(cfg) and team.active(cfg))
                self.assertFalse(team.active({**cfg, "team": {"enabled": False}}))

    def test_the_mailbox_needs_its_password_on_the_host(self):
        cfg = {"team": {"mail": {"address": "a@example.org"}}}
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "mail.key"
            with mock.patch.dict("os.environ", MESHINSIGHT_MAIL_PASSWORD_FILE=str(file)):
                self.assertIsNone(team.mail_address(cfg))
                file.write_text("secret\n", encoding="utf-8")
                self.assertEqual((team.mail_address(cfg), team.mail_password(), team.mail_address({})), ("a@example.org", "secret", None))


if __name__ == "__main__":
    unittest.main()
