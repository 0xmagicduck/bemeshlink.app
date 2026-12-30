"""The support team put in service: serve --support-team and --support-mail, the launcher, the published files, the proxy. The agents,
the mailbox and the database are tested in test_team.py, test_team_mail.py and test_team_store.py."""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
from contextlib import redirect_stderr
from http.server import ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from tests import nokey, test_team
from meshinsight import api, cli, support as S, team
from meshinsight.config import load_config
from meshinsight.render import OFFICE, WEB, render_support
from meshinsight.team import cast

ROOT = Path(__file__).resolve().parents[1]
FLAGS = ("--support-team", "--support-mail")
VALUES = {"category": "help", "lang": "fr", "message": "Bonjour, une question.", "contact": "", "context": {}, "transcript": []}


class ServeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        (self.dir / "report.json").write_text('{"meta": {"generated": 1}, "nodes": []}', encoding="utf-8")
        (self.dir / "mail.key").write_text("not-a-password\n", encoding="utf-8")
        self.addCleanup(signal.signal, signal.SIGTERM, signal.getsignal(signal.SIGTERM))

    def serve(self, *flags, conf=None, room=True, key=True, password=True):
        """(the support service that serve would run, what the log says)."""
        (self.dir / "c.json").write_text(json.dumps({"team": conf or {}}), encoding="utf-8")
        served, log = {}, StringIO()
        environ = {**(nokey.ADMIN if room else {}), "MESHINSIGHT_MAIL_PASSWORD_FILE": str(self.dir / ("mail.key" if password else "none"))}
        with mock.patch.dict("os.environ", environ), mock.patch("meshinsight.api.serve", lambda *_, **more: served.update(more)), \
                mock.patch("meshinsight.compute.service.from_environment"), mock.patch("meshinsight.compute.community.enabled", return_value=set()), \
                mock.patch("meshinsight.assistant.service.make_client", return_value=object()), mock.patch("meshinsight.assistant.service.Assistant.warm"), \
                mock.patch("meshinsight.assistant.service.Assistant.keep_clean"), redirect_stderr(log):
            args = ["--config", str(self.dir / "c.json"), "serve", "--report", str(self.dir / "report.json"), "--support-db", str(self.dir / "s.db"),
                    "--assistant-db", str(self.dir / "a.db"), *flags]
            if key:
                with nokey.awake():
                    cli.main(args)
            else:
                cli.main(args)
        return served["support"], log.getvalue()

    def without(self, support):
        """Written support as it is without a team: the request is the owner's."""
        self.assertEqual((support.team, support.store.book), (None, None))
        self.assertEqual(support.store.create("a" * 43, "net", {**VALUES, "team": True}, 100.0)[0]["stage"], "person")

    def test_both_flags_put_the_team_and_its_mailbox_in_service_over_one_book(self):
        support, log = self.serve(*FLAGS, conf={"mail": {"address": "mail@example.org"}, "daily_usd": 2})
        made = support.team
        self.assertIs(made.book, support.store.book)
        self.assertIs(made.book.postman, made.postman)
        self.assertEqual((made.postman.address, made.postman.password, made.postman.notify), ("mail@example.org", "not-a-password", support.tell_owner))
        self.assertEqual((made.conf["daily_usd"], made.assistant, log), (2, support.assistant, ""))
        self.assertFalse(made.presence()["open"])       # until serve starts it

    def test_the_team_works_for_the_site_alone_when_the_mailbox_cannot(self):
        box = {"mail": {"address": "mail@example.org"}}
        for conf, password, why in (({}, True, "team.mail.address is empty"), (box, False, f"no password in {self.dir / 'none'}"),
                                    ({"mail": {**box["mail"], "folder": "Été"}}, True, "ASCII")):
            support, log = self.serve(*FLAGS, conf=conf, password=password)
            self.assertIsNone(support.team.postman)
            self.assertIn("Support mailbox disabled: ", log)
            self.assertIn(why, log)
            with mock.patch.dict("os.environ", MESHINSIGHT_MAIL_PASSWORD_FILE=str(self.dir / ("mail.key" if password else "none"))):
                off = support.team.admin()["mail_off"]          # what the owner reads; the last reason is known to the log alone
            self.assertEqual(off, {"ASCII": None, "team.mail.address is empty": "team.mail.address est vide dans config.json."}.get(why, f"aucun mot de passe lisible dans {self.dir / 'none'}."))
        support, log = self.serve("--support-team", conf=box)       # not asked for: nothing to say
        self.assertEqual((support.team.postman, log), (None, ""))

    def test_without_its_flag_no_team_is_made(self):
        support, log = self.serve()
        self.assertEqual(log, "")
        self.without(support)

    def test_a_team_that_cannot_be_made_leaves_the_owner_and_the_site_at_work(self):
        for more, why in (({"key": False}, "it needs"), ({"conf": {"enabled": False}}, "team.enabled"), ({"conf": {"colour": "blue"}}, "unknown team setting")):
            with self.subTest(why):
                support, log = self.serve(*FLAGS, **more)
                self.assertRegex(log, f"(?m)^Support team disabled: .*{why}")
                self.assertEqual((support.team, support.store.book), (None, None))
        for broken in ("office.Team", "store.Book._writing", "mail.Postman"):
            with self.subTest(broken), mock.patch(f"meshinsight.team.{broken}", side_effect=RuntimeError("away")):
                support, log = self.serve(*FLAGS, conf={"mail": {"address": "mail@example.org"}})
                self.assertIn("Support team disabled: RuntimeError('away')", log)
        self.without(support)
        support, log = self.serve(*FLAGS, room=False)
        self.assertIsNone(support)
        self.assertIn("Support team disabled: it needs", log)

    def test_the_server_starts_the_team_and_stops_it_with_itself(self):
        started = []
        crew = NS(start=lambda stopped: started.append((stopped, stopped.is_set())))
        with mock.patch.object(ThreadingHTTPServer, "serve_forever", lambda _: self.assertEqual(len(started), 1)):
            api.serve(api.Snapshot(self.dir / "report.json"), "127.0.0.1", 0, support=NS(team=crew))
        (stopped, before), = started
        self.assertEqual((before, stopped.is_set()), (False, True))

    def test_a_deploy_lets_the_letter_under_way_leave(self):
        script = """
import os, signal, threading, time
from types import SimpleNamespace as NS
from meshinsight import cli
team = NS(stopped=threading.Event(), postman=NS(delivering=threading.Lock()))
cli._last_letter(team)
def deliver():
    with team.postman.delivering:
        os.kill(os.getpid(), signal.SIGTERM)
        team.stopped.wait(10)
        os.kill(os.getpid(), signal.SIGTERM)    # the launcher's own
        time.sleep(.3)
        print("sent", flush=True)
threading.Thread(target=deliver, daemon=True).start()
time.sleep(20)
print("too late", flush=True)
"""
        run = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual((run.stdout, run.returncode), ("sent\n", -signal.SIGTERM), run.stderr)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class AdminTests(test_team.Desk):
    """What the owner reads in /admin, from a real team over a real database."""

    def setUp(self):
        super().setUp()
        self.support = S.Support(self.store, {"retention_days": 90}, "a" * 43, api.Snapshot(self.dir / "report.json"))

    def read(self, inbox=None):
        inbox = inbox or self.support.admin()
        page = {"inbox": inbox, "threads": {t["id"]: self.support.admin(t.get("thread", t["id"])) for t in inbox["threads"]}}
        done = subprocess.run(["node", str(ROOT / "tests/js/support_admin.mjs"), str(WEB)], input=json.dumps(page), capture_output=True, text=True, check=True)
        return json.loads(done.stdout)

    def test_only_what_waits_for_the_owner_is_an_alarm_and_the_rest_says_who_has_it(self):
        crew = self.support.team = self.team(test_team.lotte(), test_team.LOOK, test_team.bram(), test_team.nora(), test_team.lotte(kind="person"))
        self.ask()
        self.ask("Je veux une personne", 2)
        self.work()
        self.work()
        self.ask("Et la suite ?", 3)
        crew.book.adopt(time.time())
        page = self.read()
        self.assertEqual(page["rows"], [[2, "Pour vous : la personne veut un humain"], [3, "Chez l’équipe"], [1, None]])
        self.assertEqual((page["verdict"], page["counts"].partition(".")[0]), ("1 demande attend votre réponse", "1 pour vous, 1 chez l’équipe, 1 répondue, 0 fermées"))
        self.assertEqual((page["on"], page["state"]), ("true", "En service, personne au travail. 1 demande attend."))
        buttons = {n: (one["give"], one["take"], one["theirs"]) for n, one in page["threads"].items()}
        self.assertEqual(buttons, {"1": (False, True, False), "2": (True, False, False), "3": (False, True, True)})
        self.assertEqual(page["threads"]["1"]["from"], ["Visiteur", "Nora, IA"])
        self.assertEqual(page["threads"]["1"]["steps"], [
            "La demande arrive sur le site", "Lotte la relève", "Lotte lit", "Lotte la passe à Bram« Une panne de répéteur : je la porte à Bram. »", "Bram lit",
            "Bram demande à Merle les répéteurs", "Bram cherche dans la documentation", "Bram écrit", "Bram la passe à Nora« J’ai trouvé, Nora relit. »", "Nora relit",
            "Nora envoie la réponse« Tout est vérifié. »", "La réponse est sur le site"])
        crew.act("take", 3)
        crew.act("give", 2)
        page = self.read()
        self.assertEqual([page["threads"][n]["steps"][-1] for n in ("3", "2")], ["Vous la reprenez", "Vous la rendez à l’équipe"])
        self.assertEqual(page["rows"][0], [3, "Pour vous"])

    def test_the_troubles_of_the_team_are_said_in_words(self):
        crew = self.support.team = self.team()
        self.ask()
        box = {"address": "mail@example.org", "trouble": {}, "checked": time.time(), "waiting": 0, "unsure": [], "failed": [], "left": {}}
        crew.postman = NS(address=box["address"], status=lambda: box)
        page = self.read()
        self.assertEqual((page["verdict"], [fact.split("|")[1] for fact in page["facts"]]), ("", ["Dépense", "Boîte mail@example.org"]))
        self.assertRegex(page["facts"][0], r"0,00\s\$ sur 5,00\s\$ aujourd’hui")
        self.assertIn("Aucun message laissé pour vous", page["facts"][1])
        box.update(trouble={"imap": "password", "smtp": "connection"}, unsure=[1], failed=[1], left={"bulk": 2, "auto": 1, "legal": 1, "new": 3})
        crew.errors["RateLimitError 429"] = 4, time.time()
        crew.act("pause")
        page = self.read()
        self.assertEqual((page["on"], page["state"]), ("false", "En pause : rien ne part."))
        self.assertEqual(page["verdict"], "l’équipe IA est en pause, la boîte mail du support est en panne, lettres non remises, lettres à vérifier")
        self.assertEqual(page["summary"], "À voir : " + page["verdict"])
        self.assertIn("la réception refuse le mot de passe, l’envoi ne répond pas", page["facts"][1])
        self.assertIn("automatiques ou de listes (3), juridiques (1), illisibles ou inclassables (3)", page["facts"][1])
        self.assertIn("RateLimitError 429, 4 fois", page["facts"][-1])

    def test_every_reason_of_the_team_has_its_words(self):
        self.support.team = self.team()
        self.ask()
        inbox, reasons = self.support.admin(), (*cast.WHY[1:], "limit")
        row, = inbox["threads"]
        inbox["threads"] = [{**row, "id": n, "stage": "person", "why": why, "thread": row["id"]} for n, why in enumerate(reasons, 1)]
        said = [text for _, text in self.read(inbox)["rows"]]
        self.assertEqual(len({text for text in said if text.startswith("Pour vous : ")}), len(reasons), said)

    def test_a_server_without_a_team_shows_the_requests_as_before(self):
        self.ask()
        page = self.read()
        self.assertEqual((page["team"], page["rows"], page["counts"]), (False, [[1, None]], "1 pour vous, 0 répondues, 0 fermées"))
        self.assertEqual([page["threads"]["1"][name] for name in ("give", "take", "theirs")], [False] * 3)


class LauncherTests(unittest.TestCase):
    def api_command(self, rehearsal):
        artifacts = types.ModuleType("deploy.home.artifacts")      # needs boto3, which the core does not install
        artifacts.sync = mock.Mock()
        with mock.patch.dict(sys.modules, {"deploy.home.artifacts": artifacts}):
            from deploy.home import run
        with mock.patch.dict("os.environ", BRUMESH_REHEARSAL=rehearsal), mock.patch.object(run.subprocess, "Popen", side_effect=SystemExit) as start, \
                mock.patch.object(run.os, "statvfs", lambda path: NS(f_fsid=str(path))), mock.patch.object(run, "load_config", lambda _: load_config(None)), \
                mock.patch.multiple(run, schema_for=mock.DEFAULT, sync=mock.DEFAULT, Lease=mock.DEFAULT), \
                mock.patch.multiple(run.runtime, initialize=mock.DEFAULT, caddy=mock.DEFAULT, refresh_dashboard=mock.DEFAULT), self.assertRaises(SystemExit):
            run.loop()
        return start.call_args_list[0][0][0]

    def test_a_rehearsal_never_answers_the_people_that_production_answers(self):
        self.assertFalse(set(FLAGS) & set(self.api_command("1")))
        command = self.api_command("0")
        self.assertLessEqual(set(FLAGS), set(command))
        with mock.patch.object(cli, "cmd_api") as serve:        # an option that serve does not know would end the container at each start
            cli.main(command[5:])      # after --config and its file, which is not here
        self.assertTrue(serve.call_args[0][0].support_team and serve.call_args[0][0].support_mail)

    def test_the_password_is_mounted_in_production_only_and_only_where_it_is(self):
        with tempfile.TemporaryDirectory() as folder:
            docker = Path(folder, "docker")
            docker.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n', encoding="utf-8")
            docker.chmod(0o755)
            environ = {**os.environ, "PATH": f"{folder}:{os.environ['PATH']}", "BRUMESH_HOME_CONFIG": folder, "BRUMESH_HOME_IMAGE": "image"}
            mounted = lambda mode: "dst=/etc/brumesh/mail.key,readonly" in subprocess.run(
                ["sh", str(ROOT / "deploy/home/start.sh"), mode], env=environ, capture_output=True, text=True, check=True, timeout=30).stdout
            self.assertFalse(mounted("production"))
            Path(folder, "mail.key").touch()
            self.assertEqual((mounted("production"), mounted("rehearsal")), (True, False))
        self.assertEqual(team.PASSWORD_FILE, "/etc/brumesh/mail.key")


class PublishedTests(unittest.TestCase):
    def test_an_analysis_publishes_the_office_and_the_menu_leads_there_only_where_someone_answers(self):
        for room in (False, True):
            with self.subTest(room=room), tempfile.TemporaryDirectory() as folder, mock.patch.dict("os.environ", nokey.ADMIN if room else {}):
                out = Path(folder, "site")
                cli.main(["--quiet", "--db", str(Path(folder, "mesh.db")), "analyze", "--out", str(out)])
                for name in (*OFFICE.values(), "vendor/three-LICENSE.txt"):
                    self.assertTrue((out / name).is_file(), name)
                self.assertIs(json.loads((out / "report.json").read_text(encoding="utf-8"))["meta"]["region"]["support_page"], room)

    def test_the_manifest_names_files_that_are_there_and_that_may_be_cached_for_good(self):
        caddy = (ROOT / "deploy/digitalocean/mesh.caddy").read_text(encoding="utf-8")
        versioned = re.compile(re.search(r"@vendor \{\s+path_regexp (\S+)", caddy)[1])
        self.assertEqual(len(OFFICE), len(json.loads((WEB / "office.json").read_text(encoding="utf-8"))))
        script = json.loads(re.search(r'data-office="([^"]+)"', render_support())[1].replace("&quot;", '"'))["script"]
        for path in (*OFFICE.values(), script.lstrip("/")):
            self.assertRegex("/" + path, versioned)
            self.assertTrue(api.VENDOR_FILE.fullmatch(path), path)

    def test_the_proxy_and_the_check_of_a_deploy_know_the_page(self):
        caddy = (ROOT / "deploy/digitalocean/mesh.caddy").read_text(encoding="utf-8")
        self.assertIn(S.PAGE, re.search(r"@api path ([^\n]*)", caddy)[1].split())
        self.assertRegex(S.PAGE + "/", re.search(r"@slash path_regexp slash (\S+)", caddy)[1])
        self.assertIn("flush_interval -1", re.search(r"(?s)handle @api \{(.*?)\n\t\}", caddy)[1])      # the live steps
        smoke = (ROOT / "deploy/doks/smoke.py").read_text(encoding="utf-8")
        mark = re.search(r"if not previous:.*?check\(host, '/support', ip, contents=b'([^']+)'\)", smoke, re.S)[1]
        for lang in S.LANGS:
            self.assertIn(mark, render_support(lang))
        mark = re.search(r"title = b'([^']+)'", smoke)[1]       # what says that a home page is ours, or the deploy rolls back
        self.assertIn(mark.replace("BeMeshLink", "__BRAND__"), (ROOT / "meshinsight/web/app/index.html").read_text(encoding="utf-8"))
        self.assertIn(re.search(r"'/rejoindre', ip, contents=b'([^']+)'", smoke)[1], (ROOT / "meshinsight/web/guide.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
