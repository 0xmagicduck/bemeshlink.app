import contextlib
import functools
import io
import json
import math
import random
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import nokey  # noqa: F401
from meshinsight import accel, cli, localization as LOC, placement as PM
from meshinsight.analysis import Analyzer
from meshinsight.config import load_config
from meshinsight.geo import haversine_km
from meshinsight.planner import Proj
from meshinsight.store import Store

NOW = 1765000000
CENTRE = (50.85, 4.35)
TARGETS = {"aligned": (4.0, 3.0), "moved": (-6.0, 5.0), "silent": (3.0, -7.0)}


def key(i):
    return f"{i:04x}" + f"{i:060x}"


def mesh(seed=42, anchors=90):
    """Anchors over 60 x 60 km, three targets among them, links drawn from a law of distance.
    ({pk: (x, y)}, {name: pk}, {(a, b): packets})"""
    rng = random.Random(seed)
    at = {key(i): (rng.uniform(-30, 30), rng.uniform(-30, 30)) for i in range(1, anchors + 1)}
    names = {name: key(500 + i) for i, name in enumerate(TARGETS)}
    at.update((names[name], xy) for name, xy in TARGETS.items())
    pks, counts = sorted(at), {}
    for i, a in enumerate(pks):
        for b in pks[i + 1:]:
            x = math.log10(max(0.3, math.dist(at[a], at[b])))
            if rng.random() < 1 / (1 + math.exp(7 * x - 8)):
                counts[a, b] = max(1, round(10 ** (1.6 - 0.8 * x + rng.gauss(0, 0.2))))
    return at, names, counts


def evidence(at, counts):
    out = PM.Evidence({pk[:4]: pk for pk in at})
    for (a, b), n in counts.items():
        for _ in range(n):
            out.add([("nobody", f"{a[:4]},{b[:4]}")])
    return out


class TestPlacement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = Proj(*CENTRE)
        cls.at, cls.names, cls.counts = mesh()
        cls.places = {pk: cls.project.ll(*xy) for pk, xy in cls.at.items()}
        cls.evidence = evidence(cls.at, cls.counts)

    def model(self, positions=None, np=None):
        return PM.Model(self.evidence, positions or self.places, np=np)

    def test_finds_a_hidden_repeater_and_says_how_surely(self):
        model = self.model()
        for name in ("aligned", "moved"):
            pk = self.names[name]
            found = model.locate(pk, self.places[pk])
            self.assertLess(haversine_km(*self.places[pk], found["lat"], found["lon"]), 4, name)
            self.assertLessEqual(found["declared_rank"], 0.95)
            self.assertLess(found["radius50_km"], found["radius80_km"])
            self.assertEqual(found["anchors"], sum(pk in pair for pair in self.counts))

    def test_the_declared_position_never_reaches_the_estimate(self):
        pk = self.names["moved"]
        elsewhere = {**self.places, pk: self.project.ll(28, -25)}
        here, there = (self.model(p).locate(pk) for p in (self.places, elsewhere))
        self.assertEqual(here, there)

    def test_a_wrong_position_is_overruled_and_a_right_one_kept(self):
        pk = self.names["moved"]
        for declared, status in ((self.places[pk], "retain-reported"), (self.project.ll(24, -20), "accepted")):
            model = self.model({**self.places, pk: declared})
            found = PM.locate_all(model, {pk: declared})[pk]
            self.assertEqual(found["status"], status, found)
        self.assertGreaterEqual(found["held_out_gain"], PM.GAIN_MIN)
        self.assertGreater(found["shift_km"], 25)

    def test_one_anchor_is_not_a_position(self):
        """One link leaves a wide zone; none, or too few to learn from, leaves nothing."""
        pk, first = self.names["aligned"], min(p for p in self.counts if self.names["aligned"] in p)
        counts = {p: n for p, n in self.counts.items() if pk not in p or p == first}
        model = PM.Model(evidence(self.at, {**counts, first: 5}), self.places)
        full = self.model().locate(pk)
        self.assertGreater(model.locate(pk)["radius80_km"], 2 * full["radius80_km"])
        nothing = PM.Model(evidence(self.at, {p: n for p, n in counts.items() if p != first}), self.places)
        self.assertIsNone(nothing.locate(pk))
        few = dict(list(self.counts.items())[:20])
        self.assertIsNone(PM.Model(evidence(self.at, few), self.places).locate(next(iter(few))[0]))

    def test_two_separate_places_stay_two(self):
        zone = [((0.0, 0.0), 0.3), ((1.0, 0.0), 0.2), ((9.0, 9.0), 0.25), ((9.0, 8.0), 0.05)]
        self.assertEqual([(x, y, round(s, 2)) for x, y, s in PM._pieces(zone, 1.0)], [(0.0, 0.0, 0.5), (9.0, 9.0, 0.3)])

    def test_only_a_prefix_with_one_owner_names_a_relay(self):
        a, b, c = "aabb" + "0" * 60, "ccdd" + "0" * 60, "eeff" + "0" * 60
        ev = PM.Evidence({"aabb": a, "ccdd": b})
        ev.add([(c, "aabb,11,ccdd"), (c, "aabb,ccdd"), (c, "aabb,ccdd")], origin=c)
        self.assertEqual(ev.relayed, {(a, b): 1, (a, c): 1})
        self.assertEqual(ev.heard, {(b, c): 1})

    def test_street_cells_keep_the_reserved_places_out(self):
        pk = self.names["aligned"]
        samples = [{"type": "DISC", "lat": 50.85, "lon": 4.35, "hears": [{"kind": "disc", "pubkey": pk}]},
                   {"type": "DISC", "lat": 50.85, "lon": 4.35, "hears": []},
                   {"type": "RX", "lat": 50.95, "lon": 4.35, "hears": [{"kind": "rx", "hop": pk[:4]}, {"kind": "rx", "hop": "zz"}]},
                   {"type": "DISC", "lat": 51.0, "lon": 4.0, "hears": [{"kind": "disc", "pubkey": pk}]}]
        cells = PM.street_cells(samples, self.project, {pk[:4]: pk}, lambda lat, lon: lat >= 51)
        self.assertEqual([c[2:] for c in cells], [(2, {pk}), (0, {pk})])

    def test_numpy_gives_the_numbers_of_the_pure_path(self):
        B = accel.backend()
        if B is None:
            self.skipTest("NumPy is not installed")
        pk = self.names["aligned"]
        cells = [(*self.project.ll(x, y), 3, {pk} if y < 4 else set()) for x in (3.0, 5.0) for y in (2.0, 8.0)]
        pure, fast = (PM.Model(self.evidence, self.places, cells, np=np) for np in (None, B.np))
        self.assertEqual(len(pure.pairs), len(fast.pairs))
        for q in (pk, self.names["moved"]):
            a, b = (m.locate(q, self.places[q]) for m in (pure, fast))
            self.assertAlmostEqual(pure.held_out_gain(q, self.project.ll(20, 20)), fast.held_out_gain(q, self.project.ll(20, 20)), 6)
            for d in (a, b):
                d.pop("places")
            self.assertEqual(a.keys(), b.keys())
            for k in a:
                self.assertAlmostEqual(a[k], b[k], 6, k)

    def test_processes_give_the_numbers_of_one_process(self):
        B = accel.backend()
        for np in {None, B and B.np}:
            model, targets = self.model(np=np), dict(self.places, **{self.names["moved"]: self.project.ll(24, -20)})
            targets = dict(list(targets.items())[-8:])
            with patch.object(PM, "ordered_map", functools.partial(PM.ordered_map, minimum=2)):
                split = PM.locate_all(model, targets, workers=2)
            self.assertEqual(split, PM.locate_all(model, targets, workers=1))
            self.assertGreater(len(split), 4)


class TestAnalyzer(unittest.TestCase):
    """The same mesh in a store: the anchors are observers, which are never moved nor looked for."""

    def setUp(self):
        self.project = Proj(*CENTRE)
        at, self.names, counts = mesh()
        self.true = {name: self.project.ll(*at[pk]) for name, pk in self.names.items()}
        self.wrong = self.project.ll(24, -20)
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.db = Path(work.name) / "mesh.db"
        self.store = Store(self.db)
        self.addCleanup(self.store.close)
        conn = self.store.conn
        targets = set(self.names.values())
        declared = {self.names["aligned"]: self.true["aligned"], self.names["moved"]: self.wrong, self.names["silent"]: (None, None)}
        self.names["alone"] = key(600)
        for pk, (lat, lon) in {**{pk: self.project.ll(*xy) for pk, xy in at.items()}, **declared, key(600): self.true["aligned"]}.items():
            conn.execute("INSERT INTO nodes(pubkey, name, adv_type, lat, lon, source) VALUES (?, ?, 2, ?, ?, 'advert')",
                         (pk, f"BE-BRU {pk[:4]}", lat, lon))
            if pk not in targets and pk != key(600):
                conn.execute("INSERT INTO observers(id, lat, lon) VALUES (?, ?, ?)", (pk, lat, lon))
        for (a, b), n in counts.items():
            if b in targets:
                a, b = b, a
            for i in range(0 if b in targets else n):
                h = f"{a[:4]}{b[:4]}{i}"
                conn.execute("INSERT INTO packets(hash, first_seen, route_type, payload_type, payload_ver, hash_size, transport,"
                             "payload_len, raw_hex) VALUES (?, ?, 1, 5, 0, 2, 0, 0, '')", (h, NOW - 600))
                conn.execute("INSERT INTO observations(hash, observer, ts, path, source, ext_id) VALUES (?, ?, ?, ?, 'test', ?)",
                             (h, b, NOW - 600, f"{a[:4]},{b[:4]}", h))
        conn.commit()

    def analyzer(self, **opts):
        cfg = load_config(None)
        cfg["localization"].update(opts)
        return Analyzer(self.store, cfg, now=NOW)

    def test_estimates_stay_inside_and_undeclared_repeaters_are_only_counted(self):
        an = self.analyzer(links_apply=True)
        an.load()
        an.localize()
        got = {name: an.locations.get(pk) for name, pk in self.names.items()}
        self.assertEqual((got["aligned"]["status"], got["aligned"]["applied"], got["aligned"]["method"]), ("retain-reported", False, "links"))
        self.assertEqual((got["moved"]["status"], got["moved"]["applied"]), ("accepted", True), got["moved"])
        self.assertLess(haversine_km(*self.true["moved"], *an.loc_of(self.names["moved"])), 5)
        self.assertEqual((got["silent"]["status"], got["silent"]["reason"], got["silent"]["applied"]), ("undeclared", "undeclared", False))
        self.assertFalse(set(LOC.PRIVATE) & got["silent"].keys())
        self.assertFalse({"radius80_km", "shift_km"} & got["silent"].keys())
        self.assertIsNone(an.loc_of(self.names["silent"]))
        self.assertIsNone(got["alone"])
        self.assertFalse(an.observers.keys() & an.locations.keys())
        # published: the declared position, and lengths measured from it
        moved, station = self.names["moved"], key(1)
        self.assertEqual(an.public_loc(moved), self.wrong)
        self.assertAlmostEqual(an.public_dist(moved, station), haversine_km(*self.wrong, *an.loc_of(station)))
        self.assertNotAlmostEqual(an.dist(moved, station), an.public_dist(moved, station), 1)
        self.assertEqual(an._position_sd(1.0)[moved], round(got["moved"]["radius80_km"] / 1.8, 3))

        report = self.analyzer(links_apply=True).run()
        for n in report["nodes"]:
            self.assertFalse(set(LOC.PRIVATE) & n.get("location_estimate", {}).keys())
        node = next(n for n in report["nodes"] if n["pk"] == moved)
        self.assertEqual((node["lat"], node["lon"]), self.wrong)
        self.assertTrue(node["location_estimate"]["applied"])
        numbers = set(re.findall(r"\d+\.\d+", json.dumps(report, default=list)))
        self.assertIn(str(self.wrong[0]), numbers)
        for value in (got["moved"]["lat"], got["moved"]["lon"]):
            self.assertFalse(numbers & {str(value), *(str(round(value, d)) for d in range(3, 8))})

    def test_diagnostic_mode_and_the_option_that_turns_links_off(self):
        for opts in ({}, {"links_apply": True, "apply": False}):        # a diagnostic unless both say otherwise
            an = self.analyzer(**opts)
            an.load()
            an.localize()
            self.assertEqual(an.loc_of(self.names["moved"]), self.wrong)
            self.assertEqual((an.locations[self.names["moved"]]["status"], an.locations[self.names["moved"]]["applied"]), ("accepted", False))
        an = self.analyzer(links=False)
        an.load()
        an.localize()
        self.assertEqual(an.locations, {})

    def test_links_that_agree_with_a_position_veto_the_older_correction(self):
        pk = self.names["aligned"]
        old = {"status": "accepted", "lat": 50.0, "lon": 4.0, "radius_km": 1.0, "method": "fixed"}
        an = self.analyzer()
        an.load()
        with patch("meshinsight.localization.locate", return_value=({pk: old}, {})):
            an.localize()
        self.assertEqual((an.locations[pk]["status"], an.locations[pk]["applied"]), ("retain-reported", False))
        self.assertEqual(an.loc_of(pk), self.true["aligned"])

    def test_without_numpy_a_large_directory_skips_the_links(self):
        an = self.analyzer()
        an.load()
        with patch("meshinsight.accel.backend", return_value=None), patch.object(PM, "PURE_MAX", 10), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            an.localize()
        self.assertEqual(an.locations, {})
        self.assertIn("without NumPy", err.getvalue())

    def test_locate_command_shows_no_place_for_an_undeclared_repeater(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()), \
                patch("meshinsight.analysis.time.time", return_value=NOW):
            cli.main(["--db", str(self.db), "locate"])
        rows = {line.split("\t")[0]: line.split("\t") for line in out.getvalue().splitlines()[1:]}
        moved, silent = (rows[self.names[n][:12]] for n in ("moved", "silent"))
        self.assertEqual(moved[2:4], ["accepted", "no"])
        lat, lon = map(float, moved[-1].split()[0].split(","))
        self.assertLess(haversine_km(*self.true["moved"], lat, lon), 5)
        self.assertEqual((silent[2], silent[-1]), ("undeclared", "-"))


if __name__ == "__main__":
    unittest.main()
