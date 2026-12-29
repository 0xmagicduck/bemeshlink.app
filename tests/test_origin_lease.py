"""deploy/home/lease.py: which of two machines runs the site, on a database and a clock of the test's own."""
import io
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import Mock, patch

from deploy.home import lease


class Clock:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        if self.now > self.limit:
            raise SystemExit("still waiting after an hour")


class Database:
    """The lease's three queries, unchanged but for the placeholders, on SQLite."""

    def __init__(self, clock):
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        self.db.execute("ATTACH ':memory:' AS mesh")
        self.db.execute("CREATE TABLE mesh.model_state (name TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated REAL NOT NULL)")
        self.db.create_function("clock_timestamp", 0, lambda: 5e8 + clock.now)      # its own clock, far from the machines'
        self.db.create_function("date_part", 2, lambda _, seconds: seconds)
        self.down, self.severed = set(), 0

    def connect(self, machine):
        return Connection(self, machine)


class Connection:
    def __init__(self, server, machine):
        self.server, self.machine = server, machine

    def execute(self, query, params=()):
        if self.machine in self.server.down:
            raise OSError("no route")
        if query is lease.SEVER:
            self.server.severed += 1
            query = "SELECT count(%s)"
        return self.server.db.execute(query.replace("%s", "?"), params)

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


class LeaseTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.database = Database(self.clock)
        self.tunnel = Mock(is_file=lambda: True)
        self.tunnel.name = "tunnel.key"
        self.clock.limit = self.clock.now + 3600         # a wait that never ends fails instead
        for patcher in (patch.object(lease, "time", self.clock), patch.object(lease, "TUNNEL", self.tunnel),
                        patch.object(lease, "Thread"), patch.dict("os.environ"), patch("sys.stdout", io.StringIO())):
            self.addCleanup(patcher.stop)
            self.out = patcher.start()

    def machine(self, name):
        """A Lease whose connections are its own machine's."""
        this = lease.Lease(name)
        ask, wait, give = this.ask, this.wait, this.give
        at = lambda call: lambda *args: self.at(name, call, *args)
        this.ask, this.wait, this.give = at(ask), at(wait), at(give)
        return this

    def at(self, name, call, *args):
        with patch.object(lease, "connect", lambda: self.database.connect(name)):
            return call(*args)

    def beat(self, this):
        """One turn of the renewal thread."""
        this.done = Mock(wait=Mock(side_effect=[False, True]))
        this.keep()

    def test_a_machine_alone_leads_at_once_and_again_after_a_restart(self):
        self.tunnel.is_file = lambda: False
        for _ in range(2):
            self.assertFalse(self.machine("one").wait())
        self.assertEqual(self.clock.now, 1000.0)
        self.assertEqual(self.at("one", lease.holder), ("one", 0.0))
        self.assertEqual(self.database.severed, 2)

    def test_the_second_waits_while_the_first_renews_and_leads_once_it_is_silent(self):
        one, two = self.machine("one"), self.machine("two")
        one.wait()
        start, sleep = self.clock.now, self.clock.sleep

        def slept(seconds):
            sleep(seconds)
            if self.clock.now <= start + 300:
                self.beat(one)
        self.clock.sleep = slept
        self.assertTrue(two.wait())
        self.assertAlmostEqual(self.clock.now - (start + 300), lease.TTL_S, delta=lease.EVERY_S)
        self.beat(one)                              # it comes back
        self.assertTrue(one.lost)
        self.assertFalse(one.give())                # and gives nothing of the other's
        self.assertEqual(self.at("two", lease.holder)[0], "two")

    def test_a_database_that_was_away_moves_nothing(self):
        one, two = self.machine("one"), self.machine("two")
        one.wait()
        start, sleep = self.clock.now, self.clock.sleep

        class Enough(BaseException):
            pass

        def slept(seconds):
            sleep(seconds)
            away = start + 30 < self.clock.now < start + 600
            self.database.down = {"one", "two"} if away else set()
            if self.clock.now > start + 660:        # the first renews last: the second had a minute to be wrong
                self.beat(one)
            if self.clock.now > start + 900:
                raise Enough
        self.clock.sleep = slept
        self.assertRaises(Enough, two.wait)
        self.assertFalse(one.lost)

    def test_given_back_it_moves_at_once(self):
        one, two = self.machine("one"), self.machine("two")
        one.wait()
        self.assertTrue(one.give())
        self.assertFalse(two.wait())
        self.assertEqual(self.clock.now, 1000.0)

    def test_the_leader_goes_on_without_a_database(self):
        one = self.machine("one")
        one.wait()
        self.database.down = {"one"}
        self.beat(one)
        self.assertFalse(one.lost)
        self.assertFalse(one.give())

    def test_a_second_machine_without_the_tunnel_never_leads(self):
        self.machine("one").wait()
        self.tunnel.is_file = lambda: False
        with self.assertRaisesRegex(SystemExit, "one.*tunnel.key"):
            self.machine("two").wait()

    def test_a_machine_that_replaces_a_dead_one_needs_no_tunnel(self):
        """The only machine was renamed, or a dump restored on a new one."""
        self.machine("old").wait()
        self.tunnel.is_file = lambda: False
        self.clock.now += 86400
        self.clock.limit = self.clock.now + lease.TTL_S + lease.EVERY_S
        self.assertTrue(self.machine("new").wait())

    def test_the_row_is_json_like_its_neighbours(self):
        self.machine('o"ne').wait()
        value, = self.database.db.execute("SELECT value_json FROM mesh.model_state").fetchone()
        self.assertEqual(json.loads(value), 'o"ne')

    def test_the_image_and_the_launcher_carry_the_tunnel(self):
        root = Path(__file__).resolve().parent.parent
        self.assertIn("/usr/local/bin/cloudflared", (root / "deploy/doks/Dockerfile").read_text(encoding="utf-8"))
        self.assertIn("dst=/etc/brumesh/tunnel.key,readonly", (root / "deploy/home/start.sh").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
