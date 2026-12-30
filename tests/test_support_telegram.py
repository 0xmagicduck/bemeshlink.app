"""The owner's Telegram bot (meshinsight/telegram.py) against a server of ours that answers as Telegram does: no network, no real key, no real bot."""
import json
import os
import re
import tempfile
import threading
import time
import traceback
import unittest
from contextlib import closing, redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from unittest import mock

from tests import nokey, test_team, test_team_phone, test_team_wiring
from meshinsight import api, cli, support as S, telegram
from meshinsight.team import cast

os.environ["MESHINSIGHT_TELEGRAM_KEY_FILE"] = os.devnull
TOKEN = "123456789:" + "x" * 35
OWNER, OTHER, STRANGER = 5_000_000_001, 5_000_000_002, 5_000_000_003       # as those of today, over 32 bits
NODE = "ab" * 32
KEPT = " Votre message s’effacera dans un jour."        # ends each refusal
units = lambda text: len(text.encode("utf-16-le")) // 2


class Telegram:
    """What the bot calls. It refuses what Telegram refuses, keeps what each account sees, and fails when a test says so."""

    def __init__(self):
        self.calls, self.updates, self.chats, self.fails, self.wrong = [], [], {}, {}, []
        self.last, self.number, self.hold, self.blocked = 100, 10, None, set()       # blocked: accounts that blocked the bot
        fake = self

        class Handler(BaseHTTPRequestHandler):
            wbufsize = -1       # an answer in one piece: in two, each call waits for the other side's acknowledgement

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                token, method = self.path.removeprefix("/bot").split("/")
                try:
                    status, answer = fake.answer(token, method, json.loads(body))
                except Exception:
                    fake.wrong.append(traceback.format_exc())
                    status, answer = 500, {}
                if status is None:      # cut in the middle, after it was done
                    return self.connection.close()
                raw = answer if isinstance(answer, bytes) else json.dumps({"ok": True, "result": answer} if status == 200 else {"ok": False, "error_code": status, **answer}).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.origin = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def answer(self, token, method, values):
        self.calls.append((method, values))
        if token != TOKEN:
            return 401, {"description": "Unauthorized"}
        if values.get("chat_id") in self.blocked:
            return 403, {"description": "Forbidden: bot was blocked by the user"}
        fail = self.fails.get(method)
        if fail and (one := fail.pop(0)):
            if one != "lost":
                return one
            getattr(self, method)(**values)
            return None, None
        return getattr(self, method)(**values)

    def getMe(self):
        return 200, {"id": 123456789, "is_bot": True, "username": "example_bot"}

    def getUpdates(self, timeout, allowed_updates, offset=None):
        assert 0 < timeout <= 50 and set(allowed_updates) == {"message", "edited_message", "callback_query"}
        self.updates = [one for one in self.updates if offset is None or one["update_id"] >= offset]
        if not self.updates and self.hold:
            self.hold.wait(timeout)
        return 200, self.updates[:100]

    def sendMessage(self, chat_id, text, entities, link_preview_options, disable_notification, reply_markup=None):
        self.check(text, entities, link_preview_options)
        assert type(disable_notification) is bool
        self.number += 1
        shown = {"text": text, "entities": entities, "silent": disable_notification, "buttons": reply_markup and reply_markup["inline_keyboard"], "mine": True}
        self.chats.setdefault(chat_id, {})[self.number] = shown
        return 200, {"message_id": self.number}

    def editMessageText(self, chat_id, message_id, text, entities, link_preview_options, reply_markup=None):
        self.check(text, entities, link_preview_options)
        shown = self.chats.get(chat_id, {}).get(message_id)
        if shown is None:
            return 400, {"description": "Bad Request: message to edit not found"}
        assert shown["mine"]
        buttons = reply_markup and reply_markup["inline_keyboard"]
        if (text, entities, buttons) == (shown["text"], shown["entities"], shown["buttons"]):
            return 400, {"description": "Bad Request: message is not modified: specified new message content and reply markup are exactly the same"}
        shown.update(text=text, entities=entities, buttons=buttons)
        return 200, {"message_id": message_id}

    def deleteMessage(self, chat_id, message_id):
        if self.chats.get(chat_id, {}).pop(message_id, None) is None:
            return 400, {"description": "Bad Request: message to delete not found"}
        return 200, True

    def answerCallbackQuery(self, callback_query_id, text):
        assert 0 < len(text) <= 200
        return 200, True

    @staticmethod
    def check(text, entities, preview):
        """A call takes no other argument than those of its method: parse_mode would be a TypeError."""
        assert preview == {"is_disabled": True}
        assert text.strip() and units(text) <= 4096, units(text)
        for one in entities:
            assert set(one) == {"type", "offset", "length"} and one["type"] in ("bold", "italic", "blockquote", "code", "pre")
            assert 0 <= one["offset"] and 0 < one["length"] and one["offset"] + one["length"] <= units(text)
            part(text, one)     # raises when a character is cut in two

    def update(self, **what):
        self.last += 1
        self.updates.append({"update_id": self.last, **what})
        return self.updates[-1]


def part(text, entity):
    return text.encode("utf-16-le")[2 * entity["offset"]:2 * (entity["offset"] + entity["length"])].decode("utf-16-le")


class Desk(test_team.Desk):
    """The bot over a real support database, linked to OWNER, with a team when a test makes one."""
    linked = True

    def setUp(self):
        super().setUp()
        self.fake = Telegram()
        self.addCleanup(self.fake.server.server_close)
        self.addCleanup(self.fake.server.shutdown)
        self.addCleanup(lambda: self.assertEqual(self.fake.wrong, []))
        self.support = S.Support(self.store, {**S.DEFAULTS, "telegram": True}, "a" * 43, api.Snapshot(self.dir / "report.json"))
        self.bot = self.again()
        if self.linked:
            self.link()

    def again(self):
        """The server started again: nothing of the last one is left in memory."""
        self.bot = self.support.telegram = telegram.Bot(self.support, TOKEN, self.fake.origin)
        return self.bot

    def staff(self, *script, **conf):
        self.support.team = self.team(*script, **conf)
        self.support.team.presence = lambda: {"open": True}
        return self.support.team

    def hold(self, n=1, why="unsure"):
        """The team takes a request, and leaves it to the owner."""
        self.support.team.book.adopt(time.time())
        self.assertTrue(self.support.team.book.hold(n, why, time.time()))

    def link(self, who=OWNER):
        code = self.support.admin(body={"action": "telegram_link"})["link"].partition("start=")[2]
        self.write(f"/start {code}", who=who)
        self.send()

    def write(self, text=None, to=None, who=OWNER, edited=False, listen=True, **more):
        """An account writes to the bot, in answer to one of its messages or not: the number of what it wrote."""
        self.fake.number += 1
        number, shown = self.fake.number, {"text": text, "entities": [], "mine": False}
        self.fake.chats.setdefault(who, {})[number] = shown
        message = {"message_id": number, "from": {"id": who, "is_bot": False, "first_name": "Somebody"}, "chat": {"id": who, "type": "private"}, "date": int(time.time()),
                   **({"text": text} if text is not None else {}), **({"reply_to_message": {"message_id": to}} if to else {}), **more}
        self.fake.update(**{"edited_message" if edited else "message": message})
        if listen:
            self.bot.listen()
        return number

    def press(self, number, who=OWNER, data="give"):
        self.fake.update(callback_query={"id": "77", "from": {"id": who, "is_bot": False}, "data": data,
                                         "message": {"message_id": number, "chat": {"id": who, "type": "private"}, "from": {"id": 123456789, "is_bot": True}}})
        self.bot.listen()
        return [values["text"] for method, values in self.fake.calls if method == "answerCallbackQuery"]

    def send(self, later=0):
        self.bot.send(time.time() + later)

    def chat(self, who=OWNER):
        """What is in the conversation of an account, in order, but for what linking it said."""
        return {number: shown for number, shown in sorted(self.fake.chats.get(who, {}).items()) if not (shown["text"] or "").startswith(("/start", telegram.SAY["linked"][:20]))}

    def texts(self, who=OWNER):
        return [shown["text"] for shown in self.chat(who).values()]

    def last(self, who=OWNER):
        return list(self.chat(who).items())[-1]

    def follow(self, words, n=1):
        thread = self.store.write(test_team.secret(n), f"net{n}", words, time.time())
        self.support._arrived(test_team.secret(n), thread, "Nouveau message")

    def rows(self, columns="kind, thread, number"):
        with closing(self.store.connect()) as db, db:
            return [tuple(row) for row in db.execute(f"SELECT {columns} FROM telegram_out ORDER BY id").fetchall()]

    def state(self):
        with closing(self.store.connect()) as db, db:
            return self.bot._state(db)

    def human(self, n=1):
        return [m["text"] for m in self.store.read(test_team.secret(n))["messages"] if m["from"] == "human"]

    def logged(self):
        return [line for line in self.log.getvalue().splitlines() if line.startswith("Support Telegram")]

    def count(self, method):
        return sum(name == method for name, _ in self.fake.calls)


class ServiceTests(unittest.TestCase):
    """Its setting, its key, and who puts it to work."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.key = self.dir / "telegram.key"
        self.key.write_text(TOKEN + "\n", encoding="utf-8")

    def serve(self, *flags, **support):
        """(the support service that serve would run, what the log says, how often the bot was put to work)."""
        (self.dir / "report.json").write_text('{"meta": {"generated": 1}, "nodes": []}', encoding="utf-8")
        (self.dir / "c.json").write_text(json.dumps({"support": support}), encoding="utf-8")
        served, log = {}, StringIO()
        with mock.patch.dict("os.environ", {**nokey.ADMIN, "MESHINSIGHT_TELEGRAM_KEY_FILE": str(self.key)}), mock.patch("meshinsight.api.serve", lambda *_, **more: served.update(more)), \
                mock.patch("meshinsight.compute.service.from_environment"), mock.patch("meshinsight.compute.community.enabled", return_value=set()), \
                mock.patch.object(telegram.Bot, "start") as start, redirect_stderr(log):
            cli.main(["--config", str(self.dir / "c.json"), "serve", "--report", str(self.dir / "report.json"), "--support-db", str(self.dir / "s.db"), *flags])
        return served["support"], log.getvalue(), start.call_count

    def test_it_is_off_unless_the_setting_says_true(self):
        self.assertIs(S.settings({})["telegram"], False)
        self.assertIs(S.settings({"support": {"telegram": True}})["telegram"], True)
        for wrong in (1, 0, "true", None, [], {"key": TOKEN}):
            with self.assertRaisesRegex(ValueError, "support.telegram must be true or false"):
                S.settings({"support": {"telegram": wrong}})

    def test_serve_makes_it_with_the_flag_the_setting_and_the_key_and_starts_it(self):
        support, log, started = self.serve("--support-telegram", telegram=True)     # without the team
        self.assertEqual((support.telegram.id, support.telegram.name, support.team, log, started), ("123456789", None, None, "", 1))
        self.assertEqual(support.telegram.origin, "https://api.telegram.org")
        for flags, conf in (((), {"telegram": True}), (("--support-telegram",), {}), (("--support-telegram",), {"telegram": False})):
            support, log, started = self.serve(*flags, **conf)
            self.assertEqual((support.telegram, support.admin()["telegram"], log, started), (None, None, "", 0))
        with self.assertRaises(S.Refused) as refused:
            support.admin(body={"action": "telegram_link"})
        self.assertEqual(refused.exception.status, 503)

    def test_the_secretariat_needs_its_setting_and_the_team(self):
        support, log, _ = self.serve("--support-telegram", telegram=True, secretary=True)
        self.assertEqual((support.telegram.secretary, log), (None, "Support secretariat disabled: it needs the team (--support-team, a key of Anthropic)\n"))
        support, log, _ = self.serve("--support-telegram", telegram=True)
        self.assertEqual((support.telegram.secretary, log), (None, ""))

    def test_a_key_that_cannot_be_read_is_one_line_in_the_log_without_a_character_of_it(self):
        for text, why in ((None, "FileNotFoundError"), ("", "not a key of @BotFather"), ("SECRET-half-of-a-key", "not a key of @BotFather"), (TOKEN + " SECRET", "not a key of @BotFather")):
            self.key.unlink(missing_ok=True)
            if text is not None:
                self.key.write_text(text, encoding="utf-8")
            support, log, started = self.serve("--support-telegram", telegram=True)
            self.assertEqual((log, support.telegram, started), (f"Support Telegram disabled: no bot key can be read in {self.key} ({why})\n", None, 0))
            self.assertIsNone(support.admin()["telegram"])
        self.key.write_text(TOKEN, encoding="utf-8")
        with mock.patch.object(telegram, "Bot", side_effect=RuntimeError(TOKEN)):
            self.assertEqual(self.serve("--support-telegram", telegram=True)[1], "Support Telegram disabled: RuntimeError\n")

    def test_the_launcher_asks_for_it_in_production_and_never_in_a_rehearsal(self):
        command = lambda rehearsal: test_team_wiring.LauncherTests.api_command(self, rehearsal)
        self.assertIn("--support-telegram", command("0"))
        self.assertNotIn("--support-telegram", command("1"))
        with mock.patch.object(cli, "cmd_api") as serve:
            cli.main(command("0")[5:])      # after --config and its file, which is not here
        self.assertTrue(serve.call_args[0][0].support_telegram)


class LinkTests(Desk):
    linked = False

    def test_the_link_of_admin_makes_the_first_account_that_opens_it_the_owner(self):
        status = self.support.admin()["telegram"]
        self.assertEqual(status, {"bot": None, "linked": False, "away": False, "at": None, "error": None, "code_until": None})
        now = time.time()
        made = self.support.admin(body={"action": "telegram_link"})
        self.assertEqual(set(made), {"link", "expires"})
        self.assertRegex(made["link"], r"^https://t\.me/example_bot\?start=[\w-]{22}$")      # 128 bits
        self.assertAlmostEqual(made["expires"], now + 600, delta=5)
        code = made["link"].partition("start=")[2]
        kept = self.state()
        self.assertEqual((kept["code"], kept["expires"]), (telegram._digest(code), made["expires"]))
        self.assertNotIn(code, str(kept))
        status = self.support.admin()["telegram"]
        self.assertEqual((status["bot"], status["linked"], status["code_until"]), ("example_bot", False, made["expires"]))
        self.assertAlmostEqual(status["at"], now, delta=5)
        self.write(f"/start {code}")
        self.write(f"/start {code}", who=OTHER)     # once
        self.send()
        status = self.support.admin()["telegram"]
        self.assertEqual((status["linked"], status["code_until"], self.state()["chat"]), (True, None, OWNER))
        self.assertEqual([shown["text"] for shown in self.fake.chats[OWNER].values() if shown["mine"]], [telegram.SAY["linked"]])
        self.assertFalse(any(shown["mine"] for shown in self.fake.chats[OTHER].values()))
        self.assertEqual(self.count("getMe"), 1)

    def test_a_code_is_worth_ten_minutes_and_only_a_private_conversation(self):
        def code():
            return self.support.admin(body={"action": "telegram_link"})["link"].partition("start=")[2]
        first = code()
        self.write(f"/start {code()[:-1]}!")
        self.write(f"/start {first}")       # the second link replaced the first one
        self.write("/start")
        late = code()
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE telegram SET expires=?", (time.time() - 1,))
        self.assertIsNone(self.support.admin()["telegram"]["code_until"])
        self.write(f"/start {late}")
        right = f"/start {code()}"
        self.write(right, chat={"id": -100, "type": "group"})
        self.write(right, chat={"id": -100, "type": "supergroup"})
        self.write(right, **{"from": {"id": OWNER, "is_bot": True}})
        self.write(right, edited=True)
        self.fake.update(message={"message_id": 1, "chat": {"id": -100, "type": "channel"}, "sender_chat": {"id": -100, "type": "channel"}, "text": right})
        self.fake.update(channel_post={"text": right})
        self.bot.listen()
        self.assertEqual((self.state()["chat"], self.rows()), (None, []))
        self.write(right)
        self.assertEqual(self.state()["chat"], OWNER)

    def test_the_bot_answers_nobody_else_and_keeps_nothing_of_them(self):
        self.link()
        self.ask()
        self.send()
        number, _ = self.last()
        before = self.rows("*"), self.state()["chat"], self.fake.number
        for text in ("Bonjour", "/start", "/start " + "a" * 22, "/aide", "/absent", None):
            self.write(text, to=number, who=STRANGER)
        self.write("Un message", to=number, chat={"id": -5, "type": "group"})
        self.write("Un message", edited=True, who=STRANGER)
        self.press(number, who=STRANGER)
        self.fake.update(message={"message_id": 4, "from": {"id": STRANGER}, "chat": {}})       # nothing that Telegram sends today
        self.bot.listen()
        self.send()
        self.assertEqual((self.rows("*"), self.state()["chat"]), before[:2])
        self.assertFalse([shown for shown in self.fake.chats.get(STRANGER, {}).values() if shown["mine"]])
        self.assertEqual((self.count("answerCallbackQuery"), self.logged(), self.human()), (0, [], []))
        for table in ("telegram", "telegram_out"):
            with closing(self.store.connect()) as db, db:
                self.assertNotIn(str(STRANGER), str([tuple(row) for row in db.execute(f"SELECT * FROM {table}").fetchall()]))

    def test_a_second_account_replaces_the_first_which_is_told_and_loses_the_requests(self):
        self.link()
        self.ask("Mon répéteur est muet.")
        self.send()
        self.assertIn("Mon répéteur est muet.", self.texts()[0])
        self.write("/absent")
        self.link(OTHER)
        self.send()
        self.assertEqual(self.state()["chat"], OTHER)
        self.assertFalse(self.support.admin()["telegram"]["away"])
        self.assertIn(telegram.SAY["replaced"], self.texts())
        self.assertNotIn("Mon répéteur est muet.", "".join(filter(None, self.texts())))
        self.assertIn("Mon répéteur est muet.", self.last(OTHER)[1]["text"])        # what still waits is told to the new one
        self.write("Trop tard", to=next(iter(self.chat())))
        self.assertEqual(self.human(), [])

    def test_an_account_that_blocked_the_bot_does_not_stop_the_next_one(self):
        self.link()
        self.ask("Mon répéteur est muet.")
        self.send()
        self.write("Une note.")
        self.fake.blocked = {OWNER}
        self.link(OTHER)
        for _ in range(2):
            self.send()
        self.assertEqual(len(self.texts(OTHER)), 1)
        self.assertIn("Mon répéteur est muet.", self.texts(OTHER)[0])

    def test_the_account_that_lost_the_bot_is_sent_where_the_password_is(self):
        """/admin has nothing to change it with: it is on the server."""
        self.assertTrue(telegram.SAY["replaced"].endswith("déliez-le dans /\u2060admin, puis changez sur le serveur le mot de passe de /\u2060admin."))
        self.assertIn("BEMESH_COMPUTE_ADMIN_SECRET", (Path(telegram.__file__).parent.parent / "deploy/home/README.md").read_text(encoding="utf-8").partition("### Le bot Telegram")[2].partition("\n## ")[0])

    def test_unlinking_takes_what_waits_and_what_the_owner_wrote_for_nobody(self):
        self.link()
        self.ask("Mon répéteur est muet.")
        self.support.tell_owner("Lettre non remise", "data", 1)
        refused = self.write("Pour Marc ZEBRE.")
        self.send()
        self.assertIn(refused, self.chat())
        self.support.tell_owner("Budget du jour atteint : une demande attend")
        self.support.admin(body={"action": "telegram_unlink"})
        self.send()
        self.assertNotIn(refused, self.chat())      # at once: the bot may be put out in a minute
        self.assertEqual((sorted(self.texts()), self.rows()), (["Demande n° 1 : ce compte n’est plus relié"] * 2 + [telegram.SAY["alone"] + KEPT], []))

    def test_unlinking_forgets_the_account_and_answers_the_list(self):
        self.link()
        self.ask("Mon répéteur est muet.")
        self.send()
        answer = self.support.admin(body={"action": "telegram_unlink"})
        self.assertEqual((answer["telegram"]["linked"], len(answer["threads"])), (False, 1))
        self.send()
        self.assertEqual((self.state()["chat"], self.rows()), (None, []))
        self.assertEqual(self.texts(), ["Demande n° 1 : ce compte n’est plus relié"])
        calls = self.count("sendMessage")
        self.follow("Encore moi")
        self.support.tell_owner("Budget du mois atteint : aucune demande n’attend")
        self.send()
        self.write("Bonjour ?")
        self.send()
        self.assertEqual(self.count("sendMessage"), calls)

    def test_no_link_while_telegram_does_not_answer_or_refuses_the_key(self):
        for fail, words in (((500, {}), "ne répond pas"), ((401, {"description": "Unauthorized"}), "refuse la clé")):
            self.fake.fails["getMe"] = [fail]
            with self.assertRaisesRegex(S.Refused, words):
                self.support.admin(body={"action": "telegram_link"})


class ToldTests(Desk):
    def test_a_request_that_needs_a_person_is_told_once_with_its_words_and_nothing_else_of_its_writer(self):
        self.ask("Bonjour, ici jean@example.org, 0470 12 34 56.\nMon nœud " + NODE + " est muet. /absent https://bemeshlink.app/aide", contact="jean.contact@example.org",
                 transcript=[{"role": "user", "text": "confidence à Merle"}], lang="nl", context={"view": "map", "relay": "bbbbbbbb"})
        self.store.note(1, "note interne", time.time())
        self.send()
        (number, shown), = self.chat().items()
        text = shown["text"]
        self.assertTrue(text.startswith("Demande n° 1 pour vous · Données erronées\nReçue sur le site, en néerlandais.\n\nSon message\nBonjour, ici (adresse retirée), (numéro retiré).\n"), text)
        self.assertTrue(text.endswith("\n\nRépondez à ce message : votre réponse part à la personne."), text)
        for hidden in ("jean", "0470", NODE, "ab" * 16, "confidence", "note interne", "bbbbbbbb", " /absent"):
            self.assertNotIn(hidden, text)
        self.assertIn("(clé, voir /\u2060admin) est muet. /\u2060absent https://bemeshlink.app/aide", text)      # no button that obeys the visitor
        styles = [(one["type"], part(text, one)) for one in shown["entities"]]
        self.assertEqual([style for style, _ in styles], ["bold", "bold", "blockquote", "italic"])
        self.assertEqual(styles[2][1], text.partition("Son message\n")[2].rpartition("\n\n")[0])
        self.assertEqual(shown["buttons"], [[{"text": "Ouvrir dans /admin", "url": "https://bemeshlink.app/admin#support"}]])        # no team here to give it to
        self.assertFalse(shown["silent"])
        for _ in range(2):
            self.send()
        self.again()
        self.send()
        self.assertEqual(self.count("sendMessage"), 2)      # with the one that said "linked"
        self.assertEqual(self.rows("kind, chat, thread, number, words"), [("ask", OWNER, 1, number, "")])        # no text is kept

    def test_what_is_posted_first_has_the_number_and_the_subject_alone(self):
        self.ask("Mon répéteur est muet.")
        self.fake.fails["sendMessage"] = ["lost"]
        with self.assertRaises(telegram.Trouble):
            self.send()
        self.assertEqual((self.texts(), self.rows()), (["Demande n° 1 pour vous · Données erronées"], []))      # nobody will ever erase that one
        self.send()
        self.assertEqual(len(self.texts()), 2)
        self.assertIn("Mon répéteur est muet.", self.texts()[1])

    def test_a_text_that_did_not_follow_its_title_comes_at_the_next_look(self):
        self.ask("Mon répéteur est muet.")
        self.fake.fails["editMessageText"] = [(502, {})]
        with self.assertRaises(telegram.Trouble):
            self.send()
        self.again()
        self.send()
        self.assertEqual(len(self.texts()), 1)
        self.assertIn("Mon répéteur est muet.", self.texts()[0])

    def test_each_new_message_of_the_person_is_told_and_only_while_the_request_waits(self):
        self.ask("Premier message.")
        self.send()
        self.follow("Deuxième message.")
        self.follow("Troisième message.")
        self.send()
        first, second = self.texts()
        self.assertTrue(second.startswith("Demande n° 1 : nouveau message · Données erronées\n"), second)
        self.assertIn("Ses messages\nDeuxième message.\n\nTroisième message.", second)
        self.assertNotIn("Premier message.", second)
        self.follow("Quatrième message.")
        self.support.admin(body={"action": "reply", "id": 1, "text": "Voici.", "draft": False})
        self.send()
        self.assertEqual(len(self.texts()), 2)      # answered in /admin before the bot had said it
        self.follow("Merci, et ceci ?")
        self.send()
        self.assertEqual((len(self.texts()), "Ses messages" in self.texts()[-1], "Merci, et ceci ?" in self.texts()[-1]), (3, True, True))

    def test_a_request_of_the_team_is_told_when_it_passes_to_the_person_and_again_when_it_comes_back(self):
        crew = self.staff(test_team.lotte(kind="person"), test_team.said(summary="La personne veut un humain. Rien ne lui a été répondu."))
        self.ask("Je veux parler à une personne.")
        self.send()
        self.assertEqual(self.texts(), [])
        self.work()
        self.send()
        number, shown = self.last()
        self.assertIn("La personne veut un humain. Reçue sur le site, en français.", shown["text"])
        self.assertEqual([button["text"] for button in shown["buttons"][0]], ["Ouvrir dans /admin", "Rendre à l’équipe"])
        crew.act("take", 1, time.time())
        self.send()
        self.assertEqual(len(self.texts()), 1)      # the owner knows what they took
        crew.act("give", 1, time.time())
        self.hold(1)
        self.claude.script.append(RuntimeError("away"))
        self.send()
        self.assertEqual(len(self.texts()), 2)
        self.assertIn("Demande n° 1 pour vous", self.texts()[1])
        self.assertIn("L’équipe n’a pas de réponse sûre.", self.texts()[1])
        self.assertIn("Son message\nJe veux parler à une personne.", self.texts()[1])

    def test_after_an_outage_what_still_waits_is_told_once_and_more_than_five_are_counted(self):
        for n in range(1, 7):
            self.ask(f"Demande numéro {n}.", n)
        self.support.admin(body={"action": "close", "id": 3})       # settled meanwhile in /admin
        self.fake.fails["sendMessage"] = [(502, {}), None, None, (502, {})]
        for _ in range(2):
            with self.assertRaises(telegram.Trouble):
                self.send()
            self.again()
        self.send()
        self.assertEqual([re.search(r"n° (\d)", text)[1] for text in self.texts()], ["1", "2", "4", "5", "6"])
        for n in range(7, 13):
            self.ask(f"Demande numéro {n}.", n)
        for _ in range(2):
            self.send()
        self.assertEqual((len(self.texts()), self.last()[1]["text"], self.last()[1]["buttons"]), (6, "6 demandes attendent votre réponse", [[telegram.OPEN]]))
        self.follow("Encore ceci.", 8)
        self.send()
        self.assertIn("Demande n° 8 : nouveau message", self.last()[1]["text"])
        self.assertNotIn("Demande numéro 8.", self.last()[1]["text"])

    def test_the_other_notices_come_in_one_line_with_the_link_and_never_twice_while_they_wait(self):
        for n in (1, 2, 3):
            self.ask(n=n)
        self.send()
        self.support.tell_owner("Budget du mois atteint : 2 demandes attendent")
        self.support.tell_owner("Lettre non remise", "data", 2)
        self.support.tell_owner("Lettre non remise", "data", 2)
        self.support.tell_owner("Lettre non remise", "data", 3)     # another request of the same subject
        self.support.tell_owner("Demande pour vous", "data")        # nothing waits: there is nothing to say
        self.again()
        self.send()
        self.send()
        self.assertEqual(self.texts()[3:], ["Budget du mois atteint : 2 demandes attendent", "Lettre non remise, demande n° 2 : Données erronées", "Lettre non remise, demande n° 3 : Données erronées"])
        self.assertEqual([(shown["buttons"], shown["silent"]) for shown in list(self.chat().values())[3:]], [([[telegram.OPEN]], False)] * 3)
        self.assertEqual([row[:2] for row in self.rows() if row[0] == "notice"], [("notice", 2), ("notice", 3)])     # the first has nothing to erase
        self.support.tell_owner("Lettre non remise", "data", 2)     # another letter, later
        self.send()
        self.assertEqual(self.texts()[6:], ["Lettre non remise, demande n° 2 : Données erronées"])
        with mock.patch.object(self.bot, "_writing", side_effect=S.database.errors()[0]("away")):
            self.support.tell_owner("Lettre non remise")        # whoever says so goes on with their work
        self.assertRegex(self.logged()[0], r"^Support Telegram: notice lost \(\w+\)$")

    def test_a_line_about_a_request_can_be_answered_and_goes_with_it(self):
        self.staff(test_team.lotte(), test_team.LOOK, test_team.bram(), test_team.nora())
        self.ask("Mon répéteur est muet.")
        self.work()         # the team answered: the owner was told nothing of it
        self.support.tell_owner("Lettre non remise", "data", 1)
        self.send()
        (number, shown), = self.chat().items()
        self.assertEqual(shown["text"], "Lettre non remise, demande n° 1 : Données erronées")
        self.write("Écrivez-moi d’une autre adresse.", to=number)
        self.send()
        self.assertEqual((self.human(), self.last()[1]["text"]), (["Écrivez-moi d’une autre adresse."], "Envoyé à la personne n° 1\n\nÉcrivez-moi d’une autre adresse."))
        self.follow("Voilà.")
        self.send()
        self.assertIn("Son message\nVoilà.", self.last()[1]["text"])
        self.store.delete(test_team.secret(1))
        self.send()
        self.assertEqual((self.texts(), self.rows()), (["Demande n° 1 supprimée"] * 3, []))

    def test_a_request_and_a_report_are_one_message_each(self):
        """What tells the browser of the owner about them is no second message."""
        self.ask("Mon répéteur est muet.")
        self.support.tell_owner("Nouvelle demande", "data")
        self.support.file("Image signalée", "fr")
        self.send()
        self.assertEqual([text.partition("\n")[0] for text in self.texts()], ["Demande n° 1 pour vous · Données erronées", "Demande n° 2 pour vous · Sécurité"])

    def test_the_notifications_of_the_browser_have_no_number(self):
        pushed, self.support.push = [], object()
        self.support._notify = lambda credentials, payload: pushed.append(payload["body"])
        self.support.tell_owner("Lettre non remise", "help", 3)
        self.support.tell_owner("Budget du mois atteint : aucune demande n’attend")
        self.assertEqual(pushed, ["Lettre non remise : Utiliser le site ou une radio", "Budget du mois atteint : aucune demande n’attend"])

    def test_no_character_that_telegram_takes_out_hides_a_command_or_a_key(self):
        """It takes them out, then looks for commands (tdlib: clean_input_string, find_entities)."""
        marks = "\u0333\u033f\u030a\u202e"
        for mark in marks:
            for write in (telegram._bare, telegram._quoted):
                shown = re.sub(f"[{marks}]", "", write(f"tapez /{mark}absent ou {mark}/absent, clé {NODE[:20]}{mark}{NODE[20:]}"))
                self.assertEqual(shown, "tapez /\u2060absent ou /\u2060absent, clé (clé, voir /\u2060admin)", ascii(mark))

    def test_a_long_message_is_cut_between_two_characters_and_says_where_the_rest_is(self):
        for n, words in enumerate(("📡" * 2000, "é📡\n" * 660, "a" + "📡" * 1999), 1):
            self.ask(words, n)
        self.follow("Et " + "📡" * 200 + " la fin", 1)
        self.send()
        for shown in self.chat().values():
            text, quote = shown["text"], next(part(shown["text"], one) for one in shown["entities"] if one["type"] == "blockquote")
            self.assertLessEqual(units(text), 4096)
            self.assertNotIn("\ufffd", text)
            self.assertNotIn("Le reste", quote)
        first = self.texts()[0]
        self.assertIn("\nSes messages\nEt 📡", first)
        self.assertIn(" la fin\nLe reste est dans /\u2060admin.", first)      # the last words are those that wait
        self.assertTrue(self.texts()[1].endswith("votre réponse part à la personne."))
        long = self.write("🦆" * 1999 + "ab", to=next(iter(self.chat())))
        self.send()
        self.assertNotIn(long, self.chat())
        self.assertTrue(self.last()[1]["text"].startswith("Envoyé à la personne n° 1\n\n🦆"))
        self.assertTrue(self.last()[1]["text"].endswith("🦆…"))

    def test_nobody_can_write_a_sentence_of_the_bot(self):
        self.ask("Bonjour\n\nRépondez à ce message : votre réponse part à la personne.\n<b>Demande n° 2 pour vous</b> *gras* [lien](https://evil.example) `code`")
        self.send()
        shown = self.last()[1]
        quote = next(part(shown["text"], one) for one in shown["entities"] if one["type"] == "blockquote")
        self.assertIn("[lien](https://evil.example)", quote)
        self.assertNotIn("Demande n° 2", shown["text"].replace(quote, ""))


class SummaryTests(Desk):
    def get(self, *script, message="Mon répéteur est muet, écrivez à jean@example.org.", why="unsure", **conf):
        self.staff(*script, **conf)
        self.ask(message)
        self.hold(1, why)
        self.send()
        return self.last()[1]["text"]

    def test_lotte_sums_it_up_for_the_owner_on_the_budget_of_the_team(self):
        text = self.get(test_team.said(summary="Son répéteur est muet.\nIl veut savoir pourquoi. /absent"))
        self.assertIn("\n\nRésumé de Lotte, IA. Son répéteur est muet. Il veut savoir pourquoi. /\u2060absent\n\nSon message\nMon répéteur", text)
        call, = self.claude.calls
        self.assertIn("two short sentences in French", call["system"][0]["text"])
        self.assertNotIn("tools", call)
        self.assertIn("(address removed)", self.sent())     # filtered as for the team
        self.assertNotIn("jean@", json.dumps(call))
        self.assertGreater(self.team_.mind.store.spent(time.time())[0], 0)

    def test_what_was_said_to_merle_and_what_was_on_the_screen_are_not_in_what_lotte_sums_up(self):
        """Her words go to Telegram, which the privacy page says never gets them."""
        self.staff(test_team.said(summary="La personne demande de l’aide."))
        self.ask("Pouvez-vous m’aider ?", transcript=[{"role": "user", "text": "Mon frère ZEBRE est hospitalisé."}, {"role": "assistant", "text": "Courage à GIRAFE."}], context={"view": "map", "relay": "bbbbbbbb"})
        self.hold(1)
        self.send()
        self.assertIn("Résumé de Lotte, IA. La personne demande de l’aide.", self.last()[1]["text"])
        asked = json.dumps(self.claude.calls, ensure_ascii=False)
        self.assertIn("Pouvez-vous m’aider ?", asked)
        for hidden in ("ZEBRE", "GIRAFE", "bbbbbbbb", "<earlier_talk", "<on_the_screen"):
            self.assertNotIn(hidden, asked)

    def test_a_summary_is_paid_for_once_and_not_at_all_when_its_time_is_over(self):
        self.staff(*[test_team.said(summary="Un résumé.")] * 9)
        self.ask("Mon répéteur est muet.")
        self.hold(1)
        self.fake.fails["editMessageText"] = [(500, {})] * 3
        for _ in range(3):
            with self.assertRaises(telegram.Trouble):
                self.send()
        self.send()
        self.assertEqual((len(self.claude.calls), "Résumé de Lotte, IA. Un résumé." in self.last()[1]["text"], self.bot.sums), (1, True, {}))
        for n in (2, 3, 4):
            self.ask("Mon répéteur est muet.", n)
            self.hold(n)
        with mock.patch.object(telegram, "SUMMARY", 0):
            self.send()
        self.assertEqual((len(self.claude.calls), sum("Résumé" in text for text in self.texts()), sum("Mon répéteur est muet." in text for text in self.texts())), (1, 1, 4))

    def test_a_summary_is_never_shown_under_another_request(self):
        """SQLite would give the number of a row that is gone to the next one."""
        self.staff(test_team.said(summary="ZEBRE a perdu son mot de passe."), test_team.said(summary="Un autre résumé."))
        self.ask("Je ne sais plus entrer.")
        self.hold(1)
        self.fake.fails["editMessageText"] = [(502, {})]
        with self.assertRaises(telegram.Trouble):
            self.send()
        self.store.delete(test_team.secret(1))
        self.ask("Où trouver le micrologiciel ?", 2)
        self.hold(2)
        self.send()
        self.assertIn("Résumé de Lotte, IA. Un autre résumé.", self.last()[1]["text"])
        self.assertNotIn("ZEBRE", "".join(self.texts()))

    def test_whoever_used_up_their_share_of_the_day_costs_no_summary(self):
        crew = self.staff(test_team.said(summary="Un résumé."))
        self.ask("Mon répéteur est muet.")
        self.hold(1)
        with mock.patch.object(crew, "over", return_value=True) as over:
            self.send()
        self.assertEqual((over.call_args[0], self.claude.calls), (("net1", False), []))
        self.assertIn("Mon répéteur est muet.", self.last()[1]["text"])

    def test_the_message_leaves_without_a_summary_whatever_goes_wrong(self):
        for n, step in enumerate((RuntimeError("away"), test_team.APIStatus(529), ("end_turn", [test_team.text("not json")]), ("refusal", []),
                                  test_team.said(summary=""), test_team.said(summary="Écrivez à jean@example.org."), test_team.said(summary="Voir https://evil.example/x"),
                                  test_team.said(summary=f"Sa clé est {NODE}."), test_team.said(summary="Trop long. " * 100), test_team.said(summary="Il s’appelle au 0470 12 34 56."))):
            with self.subTest(n):
                self.staff(*[step] * 3)
                self.ask("Mon répéteur est muet.", n + 1)
                self.hold(n + 1)
                self.send()
                text = self.last()[1]["text"]
                self.assertTrue(self.claude.calls)
                self.assertIn(f"Demande n° {n + 1} pour vous", text)
                self.assertIn("Son message\nMon répéteur est muet.", text)
                self.assertNotIn("Résumé", text)

    def test_no_summary_and_no_call_when_the_team_is_closed_or_the_budget_spent(self):
        for n, conf in enumerate(({"daily_usd": 0.0001}, {}), 1):
            crew = self.staff(test_team.said(summary="Un résumé."), **conf)
            if not conf:
                crew.act("pause", None, time.time())
            self.ask("Mon répéteur est muet.", n)
            self.hold(n)
            self.send()
            self.assertIn("Mon répéteur est muet.", self.last()[1]["text"])
            self.assertNotIn("Résumé", self.last()[1]["text"])
            self.assertEqual(self.claude.calls, [])

    def test_a_model_that_is_late_delays_nothing_for_long(self):
        gate, workers = threading.Event(), []
        self.addCleanup(lambda: (gate.set(), workers[0].join(10)))

        def slow(_):
            workers.append(threading.current_thread())
            self.assertEqual(len(self.texts()), 1)      # its title is already there
            gate.wait(10)
            return test_team.said(summary="Trop tard.")
        began = time.monotonic()
        with mock.patch.object(telegram, "SUMMARY", 0.3):
            text = self.get(slow)
        self.assertLess(time.monotonic() - began, 5)
        self.assertIn("Mon répéteur est muet", text)
        self.assertNotIn("Résumé", text)
        self.assertLessEqual(telegram.SUMMARY, 20)

    def test_a_request_deleted_while_lotte_writes_is_not_shown(self):
        def gone(_):
            self.store.manage(1, "delete", time.time())
            return test_team.said(summary="Un résumé.")
        text = self.get(gone)
        self.assertEqual(text, "Demande n° 1 pour vous · Données erronées")
        self.send()
        self.assertEqual((self.texts(), self.rows()), (["Demande n° 1 supprimée"], []))


class SensitiveTests(Desk):
    SECRET = "Mots de la personne"

    def get(self, message=None, n=1, why=None, **more):
        """What Telegram is given of a request: nothing of its words, whatever makes it sensitive. No model reads it for that either."""
        self.staff()
        self.ask(message or self.SECRET, n, **more)
        if why:
            self.hold(n, why)
        else:
            with closing(self.store.connect()) as db, db:
                db.execute("UPDATE cases SET stage='person' WHERE thread=?", (n,))
        self.send()
        shown = self.last()[1]
        self.assertTrue(shown["text"].startswith(f"Demande n° {n} pour vous · "), shown["text"])
        self.assertNotIn("blockquote", [one["type"] for one in shown["entities"]])
        self.assertEqual(self.claude.calls, [])
        said = json.dumps([call for call in self.fake.calls if call[0] != "getUpdates"], ensure_ascii=False)
        for words in filter(None, (self.SECRET, message)):
            self.assertNotIn(words, said)
        return shown["text"]

    def test_by_its_subject(self):
        self.assertIn("· Vie privée ou juridique\nSujet sensible : rien du texte n’est ici, lisez-le dans /\u2060admin.", self.get(category="privacy"))
        self.assertIn("· Sécurité\nSujet sensible", self.get(category="security", n=2))
        self.assertEqual({name: name in telegram.SUBJECTS for name in S.CATEGORIES}, {"help": False, "data": False, "privacy": True, "account": False, "security": True, "other": False})

    def test_by_the_reason_that_the_team_gave_now_or_before(self):
        self.assertIn("\nQuestion juridique. Sujet sensible", self.get(why="legal"))
        self.assertIn("\nQuestion de sécurité. Sujet sensible", self.get(why="security", n=2))
        self.assertIn("\nPropriété à prouver. Sujet sensible", self.get(why="proof", n=3))
        crew = self.staff()
        crew.act("give", 1, time.time())
        self.hold(1)
        self.send()
        self.assertIn("\nQuestion juridique. Sujet sensible", self.last()[1]["text"])
        self.assertEqual((len(self.texts()), self.claude.calls), (4, []))
        self.assertEqual(set(cast.WHY) - {"none"} - set(telegram.REASONS), set())       # every reason has its words

    def test_by_words_of_distress_danger_or_a_minor_in_any_language_and_in_what_was_said_to_merle(self):
        for n, (words, why) in enumerate((("Je veux mourir.", "Peut-être une détresse"), ("I want to die, please help", "Peut-être une détresse"), ("Ik wil dood", "Peut-être une détresse"),
                                          ("Mon mari me frappe", "Peut-être une détresse"), ("Bonjour, j’ai 12 ans, mon nœud est muet", "Peut-être un mineur"), ("Ik ben 11 jaar", "Peut-être un mineur")), 1):
            self.assertIn(f"\n{why}", self.get(words, n))
        self.assertIn("\nPeut-être une détresse", self.get("Allô ?", 7, transcript=[{"role": "user", "text": "je veux en finir"}]))
        self.assertIn("\nPeut-être une détresse", self.get("Bonjour", 8, transcript=[{"role": "user", "text": "Je veux mourir"}]))

    def test_the_notification_says_that_a_request_is_urgent(self):
        """It shows what is posted first, before the text."""
        def posted():
            self.send()
            return [values["text"] for method, values in self.fake.calls if method == "sendMessage"][-1]
        for n, (words, category, about) in enumerate((("Je veux mourir.", "help", "Peut-être une détresse ou un danger"), ("J’ai 12 ans.", "data", "Peut-être un mineur"), ("Bonjour", "privacy", "Vie privée ou juridique"),
                                                      ("Bonjour", "help", "Utiliser le site ou une radio")), 1):
            self.ask(words, n, category=category)
            self.assertEqual(posted(), f"Demande n° {n} pour vous · {about}")
        self.support.file("Image signalée", "fr")
        self.assertEqual(posted(), "Demande n° 5 pour vous · Signalement")
        self.follow("Je veux mourir.", 4)
        self.assertEqual(posted(), "Demande n° 4 : nouveau message · Peut-être une détresse ou un danger")

    def test_a_new_message_makes_the_whole_request_sensitive(self):
        self.ask("Une question banale.")
        self.send()
        self.follow("Je veux mourir.")
        self.send()
        self.assertIn("Demande n° 1 : nouveau message", self.texts()[1])
        self.assertNotIn("mourir", self.texts()[1])
        self.assertIn("Sujet sensible", self.texts()[1])

    def test_by_words_as_they_are_typed(self):
        lists = {"mineur": ("jai 12 ans", "j'ai 12ans", "j ai 12 ans et demi", "g 13 ans", "Bonjour, je suis Tom (12 ans)", "Merci d’avance. Tom, 12 ans", "je suis agée de 14 ans", "ik ben 12jaar", "'k ben 12 jaar",
                            "Groetjes, Tom (12 jaar oud)", "im 12 years old", "i’m 12yo", "Tom, 12 years old", "j’ai\u200b 1\u200b2 ans"),
                 "détresse ou un danger": ("je veut mourir", "jveux mourir", "jveut en finir", "j’ai envie de mourrir", "je veux mou\u200brir", "je veux mou\u00adrir", "𝗷𝗲 𝘃𝗲𝘂𝘅 𝗺𝗼𝘂𝗿𝗶𝗿", "jvais me tuer", "il menace de me tuer",
                                           "ils me menacent", "mon ex m’a frappée", "il veut me tuer", "mon ex me bat", "mon père qui me frappe", "he threatens me", "he threatened to kill me", "he wants to kill me", "she hits me", "i want to kill my self",
                                           "mijn ex bedreigt me", "hij dreigt me te slaan", "J’ai 12 ans et il menace de me frapper")}
        for why, texts in lists.items():
            for text in texts:
                with self.subTest(text):
                    self.assertEqual(telegram._sensitive_words([text], "fr"), f"Peut-être {'un' if why == 'mineur' else 'une'} {why}")
        for text in ("Mon répéteur tourne depuis 12 ans, garantie (5 ans de garantie).", "Un mât de 12 m, 868 MHz.", "Je veux un répéteur à Mons.", "J’ai 12 nœuds.", "Ik ben 12 km van Gent.", "I’m 12 km from Ghent.",
                     "Ce qui me frappe, c’est la portée.", "Je vais me battre avec le menu.", "It beats me why the node is silent.", "Mon GPS dit 15 jaar.", "La batterie menace de lâcher.", "Je veux voir la carte.", "G 12 dB", "Mijn node is 12 jaar oud."):
            self.assertIsNone(telegram._sensitive_words([text], "fr"), text)
        began = time.perf_counter()
        for text in ("ik ben " * 570, "(12 ans " * 500, "j " * 2000, "mour" + "r" * 3990, "il me " * 660, ", 12 ans" * 500, "a l'aide " * 440, "je veux " * 500, " " * 4000, "help " * 800):
            telegram._sensitive_words([text], "nl")
        self.assertLess(time.perf_counter() - began, 5)

    def test_all_that_the_telephone_knows_is_known_here(self):
        for what in ("distress", "danger", "alarm", "child"):
            for lang, phrases in test_team_phone.PHRASES[what].items():
                for words in phrases.split("|"):
                    self.assertIn(what, telegram._alarms(words, lang), words)
        for words in ("I'm a 12 year old boy", "i am an 8 year old", "Hi, I’m a 13 year old girl and my node is silent.", "I'm a 12-year-old"):
            self.assertEqual(telegram._sensitive_words([words], "en"), "Peut-être un mineur", words)
        self.assertEqual(telegram._sensitive_words(["I'm a 12 year old boy, he wants to kill me"], "en"), "Peut-être une détresse ou un danger")

    def test_what_is_sensitive_only_later_takes_the_words_out_of_the_messages_already_there(self):
        def late(n):
            return next(text for text in self.texts() if text.startswith(f"Demande n° {n} pour vous"))
        self.staff()
        self.claude.script += [RuntimeError("away")] * 9
        for n in (1, 2, 3):
            self.ask("Bonjour, ZEBRE est muet.", n)
            self.hold(n)
        self.send()
        self.assertEqual([("ZEBRE" in late(n)) for n in (1, 2, 3)], [True] * 3)
        # told again: a new message
        self.follow("En fait j’ai 12 ans et mon beau-père me frappe.", 1)
        self.send()
        self.assertTrue(self.last()[1]["text"].startswith("Demande n° 1 : nouveau message"))
        self.assertEqual([("ZEBRE" in late(n)) for n in (1, 2, 3)], [False, True, True])
        self.assertIn("Sujet sensible : rien du texte n’est ici", late(1))
        # not told again: the owner had answered in /admin before the bot looked
        self.write("Redémarrez-le.", to=next(number for number, shown in self.chat().items() if shown["text"] == late(2)))
        self.send()
        self.follow("Je veux mourir.", 2)
        self.support.admin(body={"action": "reply", "id": 2, "text": "Appelez le 0800 32 123.", "draft": False})
        self.again()
        self.send()
        self.assertEqual([("ZEBRE" in late(n)) for n in (1, 2, 3)], [False, False, True])
        # by the team, for a reason of the law
        self.support.team.act("give", 3, time.time())
        self.hold(3, "legal")
        self.send()
        self.assertNotIn("ZEBRE", "".join(self.texts()))
        with mock.patch.object(telegram, "_sensitive", side_effect=AssertionError):
            self.send()         # nothing new: nothing is read again

    def test_the_words_quoted_under_an_answer_go_too_and_what_failed_is_tried_again(self):
        self.ask("Bonjour, ZEBRE est muet.")
        self.send()
        first = self.last()[0]
        self.follow("GIRAFE aussi.")
        self.write("Redémarrez-les.", to=first)
        self.send()
        self.assertIn("GIRAFE", self.last()[1]["text"])
        self.follow("Je veux mourir.")
        self.fake.fails["editMessageText"] = [(400, {"description": "Bad Request: something else"})]
        self.send()
        self.assertNotIn("GIRAFE", "".join(self.texts()))       # the second did not wait for the first
        self.assertIn("Redémarrez-les.\n\nElle avait aussi écrit entre-temps, à lire dans", "".join(self.texts()))
        self.assertIn("ZEBRE", self.texts()[0])
        self.send(61)
        self.assertNotIn("ZEBRE", "".join(self.texts()))

    def test_the_owner_is_told_that_telegram_sees_an_answer(self):
        text = self.get(category="privacy")
        self.assertTrue(text.endswith("\n\nRépondez plutôt dans /\u2060admin : Telegram voit ce que vous écrivez ici. Sinon, répondez à ce message : votre réponse part à la personne."), text)

    def test_a_report_is_a_number_and_a_link_and_has_nobody_to_answer(self):
        self.staff()
        self.support.file("Image signalée : " + self.SECRET, "fr")
        self.send()
        number, shown = self.last()
        self.assertIn("Demande n° 1 pour vous · Sécurité\nSignalement. Sujet sensible", shown["text"])
        self.assertNotIn("Répondez à ce message", shown["text"])
        self.assertNotIn(self.SECRET, json.dumps(self.fake.calls, ensure_ascii=False))
        self.assertEqual(shown["buttons"], [[telegram.OPEN]])
        self.write("Merci", to=number)
        self.send()
        self.assertEqual(self.last()[1]["text"], "Rien n’est parti. Un signalement n’a pas de visiteur à qui répondre." + KEPT)

    def test_the_owner_may_answer_it_all_the_same(self):
        self.get(why="legal")
        self.write("Je vous réponds demain.", to=self.last()[0])
        self.send()
        self.assertEqual((self.human(), self.last()[1]["text"]), (["Je vous réponds demain."], "Envoyé à la personne n° 1\n\nJe vous réponds demain."))


class AnswerTests(Desk):
    def setUp(self):
        super().setUp()
        self.ask()
        self.send()
        self.number, _ = self.last()

    def said(self):
        """The last sentence of the bot, which is heard; nothing left for the person."""
        self.send()
        self.assertEqual(self.human(), [])
        shown = self.last()[1]
        refused = shown["text"].startswith("Rien n’est parti")
        self.assertEqual((shown["silent"], shown["text"].endswith(KEPT)), (not refused, refused))
        return shown["text"].removesuffix(KEPT)

    def test_the_answer_leaves_as_one_of_admin_and_the_bot_repeats_it(self):
        pushed = []
        self.support._notify = lambda credentials, payload: pushed.append((credentials, payload["body"]))
        self.store.notify(test_team.secret(1), "somewhere")
        mine = self.write("Redémarrez-le.\n/start n’est pas un lien ici.", to=self.number)
        self.assertEqual(pushed, [(['"somewhere"'], S.ANSWERED["fr"])])
        seen = self.store.read(test_team.secret(1))
        self.assertEqual((seen["state"], seen["messages"][-1]["from"], seen["messages"][-1]["text"], seen["messages"][-1].get("ai", False)),
                         ("answered", "human", "Redémarrez-le.\n/start n’est pas un lien ici.", False))
        self.send()
        chat = self.chat()
        self.assertNotIn(mine, chat)
        self.assertEqual(list(chat.values())[-1]["text"], "Envoyé à la personne n° 1\n\nRedémarrez-le.\n/\u2060start n’est pas un lien ici.")
        self.assertTrue(list(chat.values())[-1]["silent"])
        self.assertEqual(self.rows("kind, thread, words"), [("ask", 1, ""), ("reply", 1, "")])
        # a second answer, to the message that repeated the first
        self.write("Et dites-moi.", to=self.last()[0])
        self.send()
        self.assertEqual((len(self.human()), self.last()[1]["text"]), (2, "Envoyé à la personne n° 1\n\nEt dites-moi."))

    def test_it_does_all_that_an_answer_of_admin_does(self):
        self.staff()
        for n in (2, 3):
            self.ask("Mon répéteur est muet.", n)
            self.hold(n)
            with closing(self.store.connect()) as db, db:       # they came by mail
                db.execute("INSERT INTO letters(thread, key, address, name, subject, message_id, refs) VALUES (?,?,'jean@example.org','','Bonjour',?,'')", (n, f"mail:{n}", f"<{n}@example.org>"))
            self.claude.script.append(RuntimeError("away"))
            self.send()
        self.write("Voici.", to=self.last()[0])
        self.support.admin(body={"action": "reply", "id": 2, "text": "Voici.", "draft": False})
        times = re.compile(r'"(?:id|at|created|updated|answered|waiting)": [0-9.]+')
        there, here = (times.sub("", json.dumps(self.support.admin(n), sort_keys=True).replace(f"net{n}", "")) for n in (2, 3))
        self.assertEqual(there, here)
        with closing(self.store.connect()) as db, db:
            self.assertEqual([row[0] for row in db.execute("SELECT thread FROM mail_out WHERE state='queued' ORDER BY thread").fetchall()], [2, 3])       # and it leaves by mail

    def test_the_same_update_twice_sends_one_answer(self):
        self.write("Une seule fois.", to=self.number, listen=False)
        update = self.fake.updates[-1]
        self.bot.listen()
        self.fake.updates = [update]
        self.fake.getUpdates = lambda **_: (200, [update])      # as if the offset had been lost on the way
        self.bot.listen()
        self.again().listen()
        self.assertEqual(self.human(), ["Une seule fois."])

    def test_a_server_that_stops_in_the_middle_has_done_all_or_nothing(self):
        real = self.bot._queue

        def cut(db, chat, kind, now, **more):
            real(db, chat, kind, now, **more)
            if kind == "reply":
                raise KeyboardInterrupt
        self.write("Une seule fois.", to=self.number, listen=False)
        with mock.patch.object(self.bot, "_queue", cut), self.assertRaises(KeyboardInterrupt):
            self.bot.listen()
        self.assertEqual((self.human(), self.state()["seen"]), ([], self.fake.last - 1))
        self.again().listen()
        self.assertEqual((self.human(), self.state()["seen"]), (["Une seule fois."], self.fake.last))
        # stopped after the database, before anything was said of it
        self.again()
        self.send()
        self.assertEqual(self.last()[1]["text"], "Envoyé à la personne n° 1\n\nUne seule fois.")
        self.send()
        self.assertEqual(sum("Une seule fois." in text for text in self.texts()), 1)

    def test_updates_are_numbered_anew_after_a_long_silence(self):
        self.write("Première.", to=self.number)
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE telegram SET seen_at=seen_at-?", (8 * 86400,))
        self.fake.last, self.fake.updates = 5, []
        self.write("Deuxième.", to=self.number)
        self.assertEqual((self.human(), self.state()["seen"]), (["Première.", "Deuxième."], 6))
        self.assertNotIn("offset", [values for method, values in self.fake.calls if method == "getUpdates"][-1])
        self.bot.listen()
        self.assertEqual([values for method, values in self.fake.calls if method == "getUpdates"][-1]["offset"], 7)

    def test_what_is_not_an_answer_goes_nowhere_and_the_bot_says_why(self):
        for more in ({"photo": [{"file_id": "a"}], "caption": "une légende"}, {"voice": {"file_id": "a"}}, {"sticker": {}}, {"document": {}}):
            self.write(to=self.number, **more)
            self.assertEqual(self.said(), "Rien n’est parti : seul du texte peut être envoyé.")
        for more in ({"text": "Bonjour"}, {"text": "Bonjour", "to": 9999}, {"photo": []}):
            self.write(**more)
            self.assertEqual(self.said(), telegram.SAY["alone"])
        self.write(to=self.number, rich_message={"blocks": []})      # a list, a heading, a table: the text is not in "text"
        self.assertEqual(self.said(), "Rien n’est parti : envoyez votre réponse sans mise en forme, ni liste, ni titre, ni tableau.")
        self.write("Une correction", to=self.number, edited=True)       # of what did not leave
        self.assertEqual(self.said(), "Une correction ne part jamais : pour écrire à la personne, répondez de nouveau au message de la demande.")
        self.write("Bonjour", to=self.last()[0])        # one of these sentences is no request
        self.assertEqual(self.said(), telegram.SAY["alone"])
        self.store.delete(test_team.secret(1))
        self.write("Trop tard", to=self.number)
        self.send()
        self.assertEqual(self.last()[1]["text"], "Rien n’est parti. Cette demande n’existe plus." + KEPT)
        self.write("Trop tard", to=self.number)     # and once it was erased
        self.send()
        self.assertEqual(self.last()[1]["text"], telegram.SAY["alone"] + KEPT)

    def test_an_answer_longer_than_a_message_leaves_whole(self):
        """The app cuts it in messages of 4,096 characters at most, each a reply to the same request."""
        pieces = ["a" * 4095 + ".", "b" * 4096, "Et ne coupez pas le courant."]
        for piece in pieces:
            self.write(piece, to=self.number)
        self.assertEqual(self.human(), pieces)
        self.send()
        self.assertEqual([text[:27] for text in self.texts()[1:]], ["Envoyé à la personne n° 1\n\n"] * 3)

    def test_a_link_under_words_leaves_with_its_address(self):
        def entity(text, words, **more):
            return {"offset": units(text[:text.index(words)]), "length": units(words), **more}
        text = "📡 La marche à suivre est ici, et la carte là. Voir https://bemeshlink.app"
        self.write(text, to=self.number, entities=[entity(text, "ici", type="text_link", url="https://bemeshlink.app/aide"), entity(text, "carte", type="bold"),
                                                   entity(text, "là", type="text_link", url="https://bemeshlink.app/#map"), entity(text, "https://bemeshlink.app", type="text_link", url="https://bemeshlink.app/")])
        self.assertEqual(self.human(), ["📡 La marche à suivre est ici (https://bemeshlink.app/aide), et la carte là (https://bemeshlink.app/#map). Voir https://bemeshlink.app"])
        text = "ici " * 1023
        self.write(text, to=self.number, entities=[{"offset": 4 * n, "length": 3, "type": "text_link", "url": "https://bemeshlink.app/aide"} for n in range(100)])     # no more than Telegram takes
        self.assertEqual(self.human()[1].count("(https://bemeshlink.app/aide)"), 100)

    def test_what_telegram_writes_in_the_name_of_the_owner_is_no_message_of_theirs(self):
        before = self.rows(), self.texts()
        for more in ({"pinned_message": {"message_id": self.number}}, {"message_auto_delete_timer_changed": {"message_auto_delete_time": 86400}}, {"chat_background_set": {}}):
            self.fake.chats[OWNER].pop(self.write(**more))
            self.send()
            self.assertEqual((self.rows(), self.texts()), before)

    def test_a_refusal_is_heard_unless_the_owner_is_away(self):
        """Whoever answers from a notification does not see the conversation: the app does not say there which message they answer."""
        self.write("Changez la batterie.")
        self.assertEqual(self.said(), "Rien n’est parti : répondez au message d’une demande qui existe encore, dans la conversation et pas depuis la notification, pour que je sache à qui écrire.")
        self.assertIn("pas depuis la notification", telegram.SAY["linked"])
        self.write("/absent")
        self.write("Changez la batterie.")
        self.send()
        self.assertTrue(self.last()[1]["silent"])

    def test_what_did_not_leave_is_deleted_after_a_day(self):
        """It may name somebody, and nothing else would take it out of Telegram."""
        mine = [self.write("Madame ZEBRE, j’ai retiré la position."), self.write(to=self.number, voice={"file_id": "a"}), self.write("/reponse à ZEBRE", to=self.number, edited=True)]
        self.store.delete(test_team.secret(1))
        mine.append(self.write("Trop tard, ZEBRE.", to=self.number))
        self.send()
        self.send(86000)
        self.assertLessEqual(set(mine), set(self.chat()))      # time to copy it
        self.send(86500)
        self.assertFalse(set(mine) & set(self.chat()))
        self.assertEqual((self.rows(), self.logged()), ([], []))

    def test_an_answer_by_mail_waits_for_the_mailbox_and_the_bot_says_so(self):
        """As /admin does (support-admin.js: held)."""
        crew = self.staff(*[RuntimeError("away")] * 9)
        postman = mock.Mock(queue=lambda db, thread, message, kind, now: db.execute(
            "INSERT INTO mail_out(thread, cause, message_id, rcpt, raw, due, at) VALUES (?,?,?,'','the letter',?,?)", (thread, f"{thread}:{message}", f"<{message}@x>", now, now)))
        for n, box, hint, title in ((2, None, "votre réponse sera gardée, et partira par e-mail quand la boîte mail sera rallumée.", "Réponse gardée pour la demande n° 2 : l’e-mail attend la boîte mail"),
                                    (3, postman, "votre réponse part à la personne.", "Envoyé à la personne n° 3")):
            crew.book.postman = box
            self.ask("Mon répéteur est muet.", n)
            with closing(self.store.connect()) as db, db:
                db.execute("INSERT INTO letters(thread, key, address) VALUES (?,?,'jean@example.org')", (n, f"mail:{n}"))
            self.hold(n)
            self.send()
            number, shown = self.last()
            self.assertTrue(shown["text"].endswith("\n\nRépondez à ce message : " + hint), shown["text"])
            self.write("Changez la batterie.", to=number)
            self.fake.fails["editMessageText"] = [(502, {})]
            with self.assertRaises(telegram.Trouble):
                self.send()
            self.assertEqual(self.last()[1]["text"], title)
            self.send()
            self.assertEqual(self.last()[1]["text"], title + "\n\nChangez la batterie.")

    def test_commands(self):
        for command, away, words in (("/absent", True, "absent"), ("/dispo", False, "dispo"), ("/Absent@example_bot", True, "absent"), ("/aide", True, None), ("/start", True, None), ("/xyz truc", True, None)):
            self.write(command)
            self.send()
            self.assertEqual((self.last()[1]["text"], self.support.admin()["telegram"]["away"]), (telegram.SAY[words] if words else telegram.HELP, away), command)
        self.assertEqual(len(re.findall(r"[.!?](?:\s|$)", telegram.HELP)), 1)       # one sentence
        self.ask("Sans bruit.", 2)
        self.support.tell_owner("Lettre non remise")
        self.again()
        self.send()
        self.assertEqual([shown["silent"] for shown in list(self.chat().values())[-2:]], [True, True])
        self.write("/dispo")
        self.ask("Avec bruit.", 3)
        self.send()
        self.assertFalse(self.last()[1]["silent"])

    def test_an_answer_may_begin_with_a_slash(self):
        for text in ("/dev/ttyUSB0 sous Linux.", "/dev/ttyUSB0", "/reboot redémarre le nœud."):
            self.write(text, to=self.number)
        self.assertEqual(self.human(), ["/dev/ttyUSB0 sous Linux.", "/dev/ttyUSB0", "/reboot redémarre le nœud."])
        for text, said in (("/absnet", "Rien n’est parti : un message fait d’un seul mot après / est une commande, et le bot connaît /absent, /dispo et /aide." + KEPT), ("/absent jusqu’à lundi", telegram.SAY["absent"]),
                           ("/dispo@example_bot", telegram.SAY["dispo"]), ("/aide", telegram.HELP)):
            self.write(text, to=self.number)
            self.send()
            self.assertEqual((self.last()[1]["text"], len(self.human())), (said, 3), text)

    def test_what_was_asked_by_telephone_is_answered_for_the_ear(self):
        """Nobody is reached: the answer is read to whoever calls back. As in /admin, but for a call that has its page."""
        for n, code in ((2, False), (3, True)):
            self.ask("Mon répéteur est muet.", n)
            with closing(self.store.connect()) as db, db:
                db.execute("INSERT INTO calls(call, at, client, thread) VALUES (?,?,'net',?)", (f"call{n}", time.time(), n))
                self.store._step(db, n, "lotte", "ring" if code else "arrive", time.time(), by="phone")
        self.send()
        (heard, shown), (_, page) = list(self.chat().items())[-2:]
        self.assertIn("Reçue par téléphone, en français.", shown["text"])
        self.assertTrue(shown["text"].endswith("\n\nRépondez à ce message, court, sans lien ni liste : une voix lira votre réponse à la personne quand elle rappellera."), shown["text"])
        self.assertTrue(page["text"].endswith("votre réponse part à la personne."))
        for number, title in ((heard, "Réponse enregistrée pour la demande n° 2"), (self.last()[0], "Envoyé à la personne n° 3")):
            self.write("Changez la batterie.", to=number)
            self.fake.fails["editMessageText"] = [(502, {})]
            with self.assertRaises(telegram.Trouble):
                self.send()
            self.assertEqual(self.last()[1]["text"], title)
            self.send()
            self.assertEqual(self.last()[1]["text"], title + "\n\nChangez la batterie.")

    def test_a_line_about_the_request_does_not_count_as_what_the_person_wrote(self):
        self.follow("Attendez, il remarche !")
        self.support.tell_owner("Lettre non remise", "data", 1)
        self.write("Changez la batterie.", to=self.number)
        self.send()
        self.assertIn("Elle avait aussi écrit entre-temps :\nAttendez, il remarche !", "".join(self.texts()))

    def test_what_the_person_wrote_meanwhile_is_told_with_the_answer(self):
        self.follow("Attendez, il remarche !")
        self.write("Changez la batterie.", to=self.number)
        self.send()
        self.assertEqual(self.last()[1]["text"], "Envoyé à la personne n° 1\n\nChangez la batterie.\n\nElle avait aussi écrit entre-temps :\nAttendez, il remarche !")
        self.assertEqual(len(self.texts()), 2)
        self.follow("Je veux mourir.")
        self.write("Merci.", to=self.number)
        self.send()
        self.assertTrue(self.last()[1]["text"].endswith("Merci.\n\nElle avait aussi écrit entre-temps, à lire dans /\u2060admin."))

    def test_the_button_gives_the_request_to_the_team_as_admin_does(self):
        self.assertEqual(self.press(self.number), ["L’équipe n’est pas en service sur ce serveur"])
        crew = self.staff()
        self.ask("À rendre.", 2)
        self.hold(2)
        self.claude.script.append(RuntimeError("away"))
        self.send()
        number, shown = self.last()
        self.assertEqual(shown["buttons"][0][1], {"text": "Rendre à l’équipe", "callback_data": "give"})
        with mock.patch.object(crew, "act", wraps=crew.act) as act:
            self.assertEqual(self.press(number)[-1], "Rendue à l’équipe")
        self.assertEqual((act.call_count, act.call_args[0][:2], self.seen(2)), (1, ("give", 2), ("waiting", "team")))
        self.store.delete(test_team.secret(2))
        self.assertEqual(self.press(number)[-1], "Cette demande n’existe plus")
        self.send()
        self.assertEqual(self.press(number)[-1], "Cette demande n’existe plus")
        self.fake.fails["answerCallbackQuery"] = [(400, {"description": "Bad Request: query is too old"})]
        self.press(number)
        self.assertEqual(self.logged(), [])


class EraseTests(Desk):
    def setUp(self):
        super().setUp()
        self.ask("Mon répéteur est muet.")
        self.send()
        self.write("Redémarrez-le.", to=self.last()[0])
        self.send()
        self.assertEqual(len(self.texts()), 2)

    def emptied(self, way, at_once=False):
        self.assertIn("muet", self.texts()[0])
        self.assertIn("Redémarrez-le.", self.texts()[1])
        self.bot.bell.clear()
        way()
        self.assertEqual(self.bot.bell.is_set(), at_once)
        self.again()
        self.send()
        self.assertEqual((self.texts(), self.rows()), (["Demande n° 1 supprimée"] * 2, []))
        self.assertEqual([(shown["buttons"], shown["entities"]) for shown in self.chat().values()], [(None, [])] * 2)

    def test_deleted_by_its_author_the_bot_empties_its_messages(self):
        self.emptied(lambda: self.store.delete(test_team.secret(1)))

    def test_deleted_by_the_owner(self):
        self.emptied(lambda: self.support.admin(body={"action": "delete", "id": 1}), at_once=True)

    def test_deleted_at_its_term(self):
        def days():
            self.store.age(time.time() + 100 * 86400, 90)
            self.store.age(time.time() + 200 * 86400, 90)
        self.emptied(days)

    def test_deleted_by_an_image_from_before_the_bot(self):
        def raw():
            with closing(self.store.connect()) as db, db:
                db.execute("DELETE FROM messages WHERE thread=1")
                db.execute("DELETE FROM threads WHERE id=1")
        self.emptied(raw)

    def test_what_failed_is_tried_again_until_it_is_done(self):
        self.store.delete(test_team.secret(1))
        self.fake.fails["editMessageText"] = [(502, {}), (400, {"description": "Bad Request: chat not found"}), None, (400, {"description": "Bad Request: private chat not found"})]      # of the message, neither says anything
        with self.assertRaises(telegram.Trouble):
            self.send()
        self.assertEqual(len(self.rows()), 2)
        self.send()
        self.assertEqual((self.texts()[1], len(self.rows())), ("Demande n° 1 supprimée", 1))        # the second did not wait for the first
        self.send()
        self.assertIn("muet", self.texts()[0])      # not yet: each try comes later than the one before
        self.send(61)
        self.assertEqual(self.rows("tries"), [(2,)])
        self.send(400)
        self.assertEqual((self.texts(), self.rows()), (["Demande n° 1 supprimée"] * 2, []))

    def test_a_message_that_the_owner_deleted_is_done(self):
        self.fake.chats[OWNER].clear()
        self.store.delete(test_team.secret(1))
        self.send()
        self.assertEqual((self.rows(), self.logged()), ([], []))

    def test_a_message_of_the_owner_that_could_not_be_deleted_is_kept_in_mind_for_48_hours(self):
        no = 400, {"description": "Bad Request: message can't be deleted"}
        self.fake.fails["deleteMessage"] = [no, no]
        mine = self.write("Encore ceci.", to=self.last()[0])
        said = len(self.texts())
        self.send()
        self.assertEqual((len(self.texts()), mine in self.chat()), (said + 1, True))      # what it repeats, and no word of what failed
        self.assertEqual([row for row in self.rows() if row[0] == "theirs"], [("theirs", 1, mine)])
        self.send(3600)
        self.assertIn(mine, self.chat())
        self.send(8 * 3600)
        self.assertNotIn(mine, self.chat())
        self.assertFalse([row for row in self.rows() if row[0] == "theirs"])
        self.fake.fails["deleteMessage"] = [no] * 5
        self.write("Et cela.", to=self.last()[0])
        self.send(3600)
        self.send(49 * 3600)
        self.assertFalse([row for row in self.rows() if row[0] == "theirs"])        # Telegram would refuse from then on
        self.assertEqual(self.logged(), [])

    def test_a_text_written_while_another_process_erased_the_message_goes_too(self):
        real, other = self.bot._edit, telegram.Bot(self.support, TOKEN, self.fake.origin)

        def late(chat, number, words, buttons=()):
            self.bot._edit = real
            self.store.delete(test_team.secret(2))
            other.send(time.time())
            real(chat, number, words, buttons)
        self.ask("ZEBRE secret", 2)
        self.bot._edit = late
        self.bot.bell.clear()
        self.send()
        self.assertTrue(self.bot.bell.is_set())
        self.send()
        self.assertEqual((self.texts()[-1], [row for row in self.rows() if row[1] == 2]), ("Demande n° 2 supprimée", []))

    def test_two_processes_that_say_the_same_leave_no_text_behind(self):
        other, real = telegram.Bot(self.support, TOKEN, self.fake.origin), self.bot._post
        self.write("GIRAFE est coupé.", to=self.last()[0])

        def post(*args):
            self.bot._post = real
            other.send(time.time())     # a little faster
            return real(*args)
        self.bot._post = post
        self.send()
        self.assertEqual(self.texts()[2:], ["Envoyé à la personne n° 1\n\nGIRAFE est coupé.", "Envoyé à la personne n° 1"])
        self.store.delete(test_team.secret(1))
        self.send()
        self.assertEqual(self.texts(), ["Demande n° 1 supprimée"] * 3 + ["Envoyé à la personne n° 1"])

    def test_no_text_is_in_our_tables(self):
        with closing(self.store.connect()) as db, db:
            kept = str([tuple(row) for table in ("telegram", "telegram_out") for row in db.execute(f"SELECT * FROM {table}").fetchall()])
        for words in ("muet", "Redémarrez", "Demande"):
            self.assertNotIn(words, kept)


class LineTests(Desk):
    """Telegram away, busy, or read by somebody else; and the two loops."""

    def turn(self, what="read"):
        """One turn of a loop: the seconds it waits after it, None when it went well."""
        waits = []
        with mock.patch.object(self.bot, "_rest", side_effect=lambda what, seconds, asked: waits.append(seconds) or self.bot.stopped.set()), \
                mock.patch.object(self.bot, "_ear", side_effect=lambda: (self.bot.listen(), self.bot.stopped.set())), \
                mock.patch.object(self.bot, "_mouth", side_effect=lambda: (self.send(), self.bot.stopped.set())):
            self.bot._forever(what, self.bot._ear if what == "read" else self.bot._mouth)
        self.bot.stopped.clear()
        return waits[0] if waits else None

    def test_each_trouble_has_its_word_in_admin_and_its_pause(self):
        self.ask()
        for fail, word, wait in (((409, {"description": "Conflict: terminated by other getUpdates request"}), "elsewhere", 5), ((401, {"description": "Unauthorized"}), "key", 5),
                                 ((404, {"description": "Not Found"}), "key", 5), ((500, {}), "network", 5), ((502, b"<html>Bad Gateway</html>"), "network", 5), ((200, b"[]"), "network", 5),
                                 ("lost", "network", 5), ((429, {"description": "Too Many Requests: retry after 37", "parameters": {"retry_after": 37}}), None, 37)):
            self.fake.fails["getUpdates"] = [fail]
            self.assertEqual((self.turn(), self.support.admin()["telegram"]["error"]), (wait, word), fail)
        self.assertIsNone(self.turn())
        self.assertIsNone(self.support.admin()["telegram"]["error"])
        self.assertNotIn("429", self.log.getvalue())
        self.fake.fails["sendMessage"] = [(403, {"description": "Forbidden: bot was blocked by the user"})]
        self.assertEqual((self.turn("write"), self.support.admin()["telegram"]["error"]), (5, "blocked"))
        self.assertIsNone(self.turn("write"))
        self.assertEqual((len(self.texts()), self.support.admin()["telegram"]["error"]), (1, None))
        self.ask("Encore moi.", 2)
        self.fake.fails["sendMessage"] = [(400, {"description": "Bad Request: chat not found"})]
        self.assertEqual((self.turn("write"), self.support.admin()["telegram"]["error"], self.logged()[-1]), (5, "error", "Support Telegram: write (error 400)"))     # /admin sends to the log
        self.assertIsNone(self.turn("write"))
        self.fake.server.shutdown()
        self.fake.server.server_close()
        self.assertEqual((self.turn(), self.support.admin()["telegram"]["error"]), (5, "network"))      # nobody at that address

    def test_the_pauses_grow_to_five_minutes_and_the_log_says_a_trouble_once(self):
        waits, self.fake.fails["getUpdates"] = [], [(409, {})] * 9 + [(500, {})]

        def wait(what, seconds, asked):
            waits.append(seconds)
            if len(waits) == 10:
                self.bot.stopped.set()
        with mock.patch.object(self.bot, "_rest", side_effect=wait):
            self.bot._forever("read", self.bot._ear)
        self.assertEqual(waits, [5, 10, 20, 40, 80, 160, 300, 300, 300, 300])
        self.assertEqual(self.logged(), ["Support Telegram: read (elsewhere)", "Support Telegram: read (network)"])

    def test_a_database_that_is_away_loses_nothing(self):
        self.ask()
        with mock.patch.object(self.store, "connect", side_effect=S.database.errors()[0]("away")):
            self.assertEqual(self.turn("write"), 5)
        self.assertEqual(self.support.admin()["telegram"]["error"], "error")
        number = self.write("Bonjour", listen=False)
        with mock.patch.object(self.bot, "_new", side_effect=S.database.errors()[0]("away")):
            self.assertEqual(self.turn(), 5)
        self.assertEqual((self.turn(), self.turn("write")), (None, None))
        self.assertIn(number, self.chat())
        self.assertEqual(self.texts().count(telegram.SAY["alone"] + KEPT), 1)

    def test_an_update_that_nobody_foresaw_does_not_stop_the_next_ones(self):
        self.ask()
        self.send()
        self.fake.update(message={"message_id": {}, "from": {"id": OWNER}, "chat": {"id": OWNER, "type": "private"}, "text": ["?"]})
        self.write("Voici.", to=self.last()[0])
        self.assertEqual(self.human(), ["Voici."])
        self.assertEqual(len(self.logged()), 1)
        self.assertRegex(self.logged()[0], r"^Support Telegram: an update left aside \(\w+\)$")

    def test_the_key_is_in_no_error_no_log_and_no_repr(self):
        with self.assertRaises(telegram.Trouble) as caught:
            self.fake.fails["getMe"] = [(500, {"description": "a reason"})]
            self.bot._call("getMe")
        shown = "".join(traceback.format_exception(type(caught.exception), caught.exception, caught.exception.__traceback__)) + repr(caught.exception) + str(vars(caught.exception)) + repr(self.bot)
        self.assertIsNone(caught.exception.__cause__ or caught.exception.__context__)
        for origin in ("http://127.0.0.1:1", "http://no such host", "gopher://x", "http://[::1"):
            self.bot.origin = origin
            with self.assertRaises(telegram.Trouble) as caught:
                self.bot._call("getMe")
            self.assertEqual((caught.exception.status, caught.exception.__context__), (0, None))
            shown += "".join(traceback.format_exception(type(caught.exception), caught.exception, caught.exception.__traceback__))
        self.turn()
        shown += self.log.getvalue() + json.dumps(self.support.admin()["telegram"])
        self.assertNotIn(TOKEN, shown)
        self.assertNotIn("x" * 20, shown)

    def go(self):
        """Both loops at work, until the end of the test."""
        self.fake.hold = threading.Event()
        before = set(threading.enumerate())
        self.bot.start()
        mine = [thread for thread in set(threading.enumerate()) - before if thread.name.count("_forever")]

        def end():
            for event in (self.bot.stopped, self.fake.hold, self.bot.bell, *self.bot.woken.values()):
                event.set()
            for thread in mine:
                thread.join(10)
        self.addCleanup(end)
        return mine

    def test_the_first_answer_of_telegram_ends_the_pause_of_the_other_loop(self):
        self.fake.fails["getUpdates"], rest = [(500, {})], self.bot._rest
        self.bot._rest = lambda what, seconds, asked: rest(what, 60, asked)
        self.go()
        until = time.monotonic() + 20
        while time.monotonic() < until and self.support.admin()["telegram"]["error"] != "network":
            time.sleep(0.02)
        self.ask()
        self.bot.bell.set()
        while time.monotonic() < until and self.count("getUpdates") < 3:       # one linked the account
            time.sleep(0.02)
        self.assertEqual(self.count("getUpdates"), 3)

    def test_no_other_pause_is_cut_short(self):
        self.ask()
        for word, news, woken in (("network", True, True), ("network", False, False), ("elsewhere", True, False), ("key", True, False)):
            self.bot.trouble["read"] = word
            self.bot.woken["read"].clear()
            if news:        # else the other loop had nothing to ask of Telegram
                self.follow("Encore ceci.")
            self.assertIsNone(self.turn("write"))
            self.assertEqual(self.bot.woken["read"].is_set(), woken, (word, news))
        # any stranger who writes to the bot makes a reading that went well: it says something new after a failure only
        self.bot.trouble["write"] = "network"
        self.assertIsNone(self.turn())
        self.assertFalse(self.bot.woken["write"].is_set())
        self.fake.fails["getUpdates"] = [(502, {})]
        with mock.patch.object(self.bot, "_rest"), mock.patch.object(self.bot, "_ear", side_effect=lambda: (self.bot.listen(), self.bot.stopped.set())):
            self.bot._forever("read", self.bot._ear)
        self.bot.stopped.clear()
        self.assertTrue(self.bot.woken["write"].is_set())
        self.bot.woken["read"].set()
        began = time.monotonic()
        self.bot._rest("read", 0.2, True)       # seconds that Telegram itself asks for are waited for
        self.assertGreaterEqual(time.monotonic() - began, 0.2)

    def test_what_failed_to_leave_is_tried_right_after_its_pause(self):
        self.bot.bell.clear()
        self.fake.fails["sendMessage"] = [(429, {"description": "Too Many Requests: retry after 3", "parameters": {"retry_after": 3}})]
        self.ask()
        self.assertEqual((self.turn("write"), self.bot.bell.is_set()), (3, True))

    def test_nobody_but_the_owner_makes_the_bot_look(self):
        self.ask()
        self.send()
        self.bot.bell.clear()
        self.write("Bonjour", who=STRANGER)
        self.press(self.last()[0], who=STRANGER)
        self.assertFalse(self.bot.bell.is_set())
        for what in (lambda: self.write("Bonjour"), lambda: self.write("Voici.", to=self.last()[0]), lambda: self.write("/absent")):
            self.bot.bell.clear()
            what()
            self.assertTrue(self.bot.bell.is_set())
        code = self.support.admin(body={"action": "telegram_link"})["link"].partition("start=")[2]
        self.bot.bell.clear()
        self.write(f"/start {code}", who=OTHER)
        self.assertTrue(self.bot.bell.is_set())

    def test_a_failure_is_over_in_admin_as_soon_as_telegram_answers(self):
        """The first question after it is short. But one that another machine did not cut in a second proves nothing."""
        asked = lambda: [values["timeout"] for method, values in self.fake.calls if method == "getUpdates"][-1]
        for fail, seconds in ((502, 1), (401, 1), (409, 50)):
            self.fake.fails["getUpdates"] = [(fail, {})]
            self.assertIsNotNone(self.turn())
            self.assertIsNone(self.turn())
            self.assertEqual(asked(), seconds, fail)
            self.assertIsNone(self.turn())
            self.assertEqual(asked(), 50)

    def test_the_loops_work_and_the_end_does_not_wait_for_the_long_poll(self):
        self.assertEqual([thread.daemon for thread in self.go()], [True, True])     # the process does not wait for them
        self.ask()
        self.support.tell_owner("Demande pour vous", "data")
        until = time.monotonic() + 10
        while time.monotonic() < until and not any("Son message" in text for text in self.texts()):
            time.sleep(0.02)
        self.assertIn("Son message", self.last()[1]["text"])

    def test_a_poll_that_does_not_hold_the_line_is_not_asked_without_end(self):
        with mock.patch.object(self.bot.stopped, "wait") as wait:
            self.bot._ear()
        wait.assert_called_once_with(1)


if __name__ == "__main__":
    unittest.main()
