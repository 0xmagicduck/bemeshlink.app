"""The array engine (fastgrid.py, accel.py) against the Python reference: terrain profiles,
clutter offsets, the learned layer's trees and features, the coverage grid and the centring of
the learned residual. Skipped without NumPy; the GPU half runs where CuPy finds a device."""
import json
import math
import os
import random
import unittest
from pathlib import Path

from meshinsight import accel
from meshinsight import coverage as C
from meshinsight.clutter import Clutter
from meshinsight.planner import Proj
from meshinsight.terrain import Terrain

ROOT = Path(__file__).resolve().parent.parent / "meshinsight"
CENTER = (50.85, 4.35)
MODEL = {"mu": 6.0, "beta": -28.0, "xbar": 0.3, "c": -10.0, "tau": 4.0, "block_a0": -2.5, "block_a1": 1.2, "nu": 4}
TREES = [
    [[0, 1, -1, -1, 1, -1, -1], [0.6, 3.0, 0, 0, 0.0, 0, 0], [1, 0, 0, 0, 1, 0, 0], [1, 3, -1, -1, 5, -1, -1],
     [2, 4, -1, -1, 6, -1, -1], [0, 0, 4.0, -2.0, 0, -6.0, 1.0]],
    [[5, -1, 11, -1, -1], [-1.0, 0, 0.2, 0, 0], [0, 0, 1, 0, 0], [1, -1, 3, -1, -1], [2, -1, 4, -1, -1], [0, -5.0, 0, 2.5, -1.5]],
    [[3, -1, 12, -1, -1], [0.5, 0, 8.0, 0, 0], [1, 0, 0, 0, 0], [1, -1, 3, -1, -1], [2, -1, 4, -1, -1], [0, 1.5, 0, 3.0, -2.0]],
    [[13, -1, 14, -1, -1], [4.0, 0, 6.0, 0, 0], [0, 0, 1, 0, 0], [1, -1, 3, -1, -1], [2, -1, 4, -1, -1], [0, 0.8, 0, -1.2, 2.2]],
]


def backends():
    out = []
    for mode in ("cpu", "gpu"):
        accel.reset()
        B = accel.backend(mode)
        if B is not None and B.name == mode:
            out.append(B)
    accel.reset()
    return out


BACKENDS = backends()


def setUpModule():
    if not BACKENDS:
        raise unittest.SkipTest("NumPy is not installed")


def scene(learned=True, clutter=True, field=False, seed=23, street=False):
    terrain = Terrain({**json.loads((ROOT / "brussels-eudem.json").read_text(encoding="utf-8")), "mhz": 869.6})
    cl = Clutter(json.loads((ROOT / "brussels-clutter.json").read_text(encoding="utf-8"))) if clutter else None
    rng = random.Random(seed)
    P = Proj(*CENTER)
    nodes = {f"r{i:02d}": [*P.ll(rng.uniform(-14, 14), rng.uniform(-14, 14)), rng.gauss(0, 3), rng.gauss(0, 4)]
             for i in range(30)}
    payload = None
    if learned:
        payload = {"ok": True, "applied": True, "tau": 3.5, "max_up": 7.0, "features": [], "device_shift": -0.7,
                   "trees": {"features": [], "base": 0.4, "trees": TREES},
                   "te": {pk: [round(rng.gauss(0, 3), 2) if rng.random() < 0.7 else None for _ in range(8)] for pk in nodes}}
        if street:      # trained on street links: each repeater's street effect joins its device links
            payload.update(device={"heard": 40, "street_applied": True},
                           street_effects={pk: round(rng.uniform(-8, 8), 2) for pk in nodes if rng.random() < 0.8})
    fld = None
    if field:
        fld = {"step_km": 0.5, "bandwidth_km": 0.4, "columns": ["i", "j", "logit"],
               "cells": [[i, j, round(rng.uniform(-1.5, 1.5), 3)] for i in range(-30, 31, 2) for j in range(-30, 31, 2)]}
    return C.Reach(MODEL, nodes, set(nodes), CENTER, sigma_db=4.0, terrain=terrain, clutter=cl,
                   clutter_ref={"street": 12.0, "window": 4.0} if cl else None, learned=payload, field=fld), rng


class TestEngine(unittest.TestCase):
    def test_forest_matches_python_bit_for_bit(self):
        """fastgrid.Trees against ml.GBDT.predict: missing values, street-gated trees, the sum's order."""
        from meshinsight import learn as LR, ml
        rng = random.Random(4)

        def tree(depth):
            t = ml.Tree()

            def grow(d):
                k = t.add(feature=-1 if d == depth else rng.randrange(15), threshold=rng.random(), nan_left=rng.random() < 0.5,
                          value=rng.gauss(0, 3))
                if d < depth:
                    left = grow(d + 1)
                    right = grow(d + 1)
                    t.left[k], t.right[k] = left, right
                return k
            grow(0)
            return t
        gb = ml.GBDT(list(LR.FEATURES), base=0.37)
        gb.trees = [tree(rng.randrange(1, 5)) for _ in range(60)] + [LR.gated(tree(3)) for _ in range(20)] + [LR.gated(None, 1.25)]
        rows = [[None if rng.random() < 0.15 else rng.random() for _ in range(15)] for _ in range(3000)]
        for r in rows[::3]:
            r[2] = rng.choice([1.5, 5.0, 15.0])
        payload = gb.to_json()
        exact = ml.GBDT.from_json(payload)
        want = [exact.predict(r) for r in rows]           # the rounding to_json applies
        for B in BACKENDS:
            from meshinsight.fastgrid import Trees
            X = B.xp.asarray(B.np.array([[float("nan") if v is None else v for v in r] for r in rows]))
            got = B.asnumpy(Trees(B, payload).predict(X)).tolist()
            if B.gpu:      # the forest kernel adds in Python's order
                self.assertEqual(got, want)
            else:          # NumPy sums the leaves by pairwise reduction
                for g, w in zip(got, want):
                    self.assertAlmostEqual(g, w, places=9)

    def test_terrain_profiles_match(self):
        R, rng = scene(learned=False)
        P = Proj(*CENTER)
        pairs = [(P.ll(rng.uniform(-25, 25), rng.uniform(-25, 25)), P.ll(rng.uniform(-25, 25), rng.uniform(-25, 25)))
                 for _ in range(400)]
        pairs.append(((CENTER[0], CENTER[1]), (CENTER[0] + 0.0005, CENTER[1])))      # under 100 m
        pairs.append(((CENTER[0], CENTER[1]), (52.5, 4.35)))                         # outside the grid
        from meshinsight.fastgrid import Engine
        from meshinsight.geo import haversine_km
        expected = []
        for a, b in pairs:
            v = R.terrain.loss(a, b, haversine_km(*a, *b), 1.5, 15.0)
            expected.append(math.nan if v is None else v)
        for B in BACKENDS:
            with self.subTest(backend=B.name):
                E = Engine(B, R.terrain)
                xp = B.xp
                cols = [xp.asarray([p[k][m] for p in pairs]) for k in (0, 1) for m in (0, 1)]
                d = xp.asarray([haversine_km(*a, *b) for a, b in pairs])
                got = B.asnumpy(E.terrain_loss(cols[0], cols[1], cols[2], cols[3], d, 1.5, 15.0))
                for g, e in zip(got, expected):
                    if math.isnan(e):
                        self.assertTrue(math.isnan(g))
                    else:
                        self.assertAlmostEqual(float(g), e, delta=2e-3 if B.gpu else 1e-9)   # FP32 profile on the GPU
                self.assertGreater(sum(1 for e in expected if not math.isnan(e) and e > 0), 50)
                if B.gpu:                       # the FP64 twin of the kernel rounds as Python does
                    from meshinsight import fastgrid
                    fastgrid.SINGLE = False
                    try:
                        got = B.asnumpy(E.terrain_loss(cols[0], cols[1], cols[2], cols[3], d, 1.5, 15.0))
                    finally:
                        fastgrid.SINGLE = True
                    for g, e in zip(got, expected):
                        if not math.isnan(e):
                            self.assertAlmostEqual(float(g), e, delta=1e-9)

    def test_points_match_with_terrain_clutter_learned_and_field(self):
        R, rng = scene(field=True)
        P = Proj(*CENTER)
        pts = [P.ll(rng.uniform(-16, 16), rng.uniform(-16, 16)) for _ in range(60)]
        from meshinsight.fastgrid import ArrayReach
        for device in ("street", "window", "roof"):
            expected = [R.probability(lat, lon, device, 5)[0] for lat, lon in pts]
            self.assertGreater(max(expected), 0.2)
            for B in BACKENDS:
                with self.subTest(backend=B.name, device=device):
                    got = ArrayReach(B, R).probability([p[0] for p in pts], [p[1] for p in pts], device, 5)
                    for g, e in zip(got, expected):
                        self.assertAlmostEqual(float(g), e, delta=2e-4 if B.gpu else 1e-7)

    def test_points_match_with_street_effects(self):
        R, rng = scene(street=True)
        plain, _ = scene()
        self.assertTrue(R.learned.street_effects)
        P = Proj(*CENTER)
        pts = [P.ll(rng.uniform(-16, 16), rng.uniform(-16, 16)) for _ in range(40)]
        from meshinsight.fastgrid import ArrayReach
        for device in ("street", "window"):
            expected = [R.probability(lat, lon, device, 5)[0] for lat, lon in pts]
            base = [plain.probability(lat, lon, device, 5)[0] for lat, lon in pts]
            if device == "street":
                self.assertNotEqual(expected, base)
            else:                          # above the street gate: the effects stay out
                self.assertEqual(expected, base)
            for B in BACKENDS:
                with self.subTest(backend=B.name, device=device):
                    got = ArrayReach(B, R).probability([p[0] for p in pts], [p[1] for p in pts], device, 5)
                    for g, e in zip(got, expected):
                        self.assertAlmostEqual(float(g), e, delta=2e-4 if B.gpu else 1e-7)

    def test_wardrive_evaluation_matches_with_link_losses_ahead(self):
        """wardrive.evaluate computes its link losses ahead on the array engine: the section is the
        pure Python one, decisions included."""
        from meshinsight import wardrive as WD
        R0, _ = scene(learned=False)
        RL, rng = scene(learned=True)
        P = Proj(*CENTER)
        now = 1_796_000_000
        samples = []
        for k in range(160):
            lat, lon = P.ll(rng.uniform(-12, 12), rng.uniform(-12, 12))
            samples.append({"type": "TX", "lat": lat, "lon": lon, "ts": now - 86400 * (k % 5) + k, "ok": int(rng.random() < 0.55),
                            "contributor": "sim", "contact": f"{k // 40:08X}", "external_antenna": int(k % 17 == 0),
                            "radio_freq": None, "hears": []})
        nodes = {n[0]: (n[3], n[4], n[5], n[6], n[0]) for n in RL.nodes}

        def run(engine):
            return WD.evaluate(samples, model=MODEL, reach=R0, reach_learned=RL, nodes=nodes, base_db=-20.0, spread_db=6.0,
                               center=CENTER, radius_km=15, band=(869.618, 62.5, 8), now=now,
                               cfg={"min_learned_pings": 20}, engine=engine)

        def same(a, b, path=""):
            if isinstance(a, dict):
                self.assertEqual(sorted(a), sorted(b), path)
                for k in a:
                    same(a[k], b[k], f"{path}.{k}")
            elif isinstance(a, list):
                self.assertEqual(len(a), len(b), path)
                for i, (x, y) in enumerate(zip(a, b)):
                    same(x, y, f"{path}[{i}]")
            elif isinstance(a, float) and not isinstance(b, bool):
                self.assertAlmostEqual(a, b, delta=max(2e-3, 1e-6 * abs(a)), msg=path)
            else:
                self.assertEqual(a, b, path)

        ref = run(None)
        self.assertTrue(ref["ok"])
        self.assertTrue(ref["learned"]["held_out"], ref["learned"])
        for B in BACKENDS:
            with self.subTest(backend=B.name):
                same(run(B), ref)

    def test_grid_matches_the_python_grid(self):
        for learned in (False, True):
            R, _ = scene(learned=learned)
            accel.reset()
            os.environ["MESHINSIGHT_ACCEL"] = "off"
            try:
                ref = R.grid(16.0, 1.0)
            finally:
                os.environ.pop("MESHINSIGHT_ACCEL")
                accel.reset()
            self.assertEqual(ref["engine"], "python")
            for B in BACKENDS:
                with self.subTest(backend=B.name, learned=learned):
                    g = R.grid(16.0, 1.0, backend=B)
                    self.assertEqual(g["engine"], B.name)
                    a, b = C.grid_bytes(ref), C.grid_bytes(g)
                    self.assertEqual(len(a), len(b))
                    self.assertLessEqual(max(abs(x - y) for x, y in zip(a, b)), 1)
                    self.assertLessEqual(sum(x != y for x, y in zip(a, b)), 2)
                    self.assertAlmostEqual(g["expected_km2"], ref["expected_km2"], delta=0.2)

    def test_centring_matches(self):
        R, _ = scene()
        accel.reset()
        os.environ["MESHINSIGHT_ACCEL"] = "off"
        try:
            ref = R.centre_learned(14.0)
        finally:
            os.environ.pop("MESHINSIGHT_ACCEL")
            accel.reset()
        from meshinsight.fastgrid import ArrayReach
        for B in BACKENDS:
            with self.subTest(backend=B.name):
                R2, _ = scene()
                self.assertAlmostEqual(ArrayReach(B, R2).centre_learned(14.0), ref, delta=0.0011)

    def test_large_grids_are_compressed_and_round_trip(self):
        raw = bytes((i * 7 + (i // 300)) % 251 if i % 13 else 255 for i in range(300 * 300))
        enc = C.encode_grid(raw, 300)
        self.assertEqual(enc["encoding"], "zlib-up")
        self.assertEqual(C.grid_bytes({**enc, "size": 300}), raw)
        self.assertNotIn("encoding", C.encode_grid(raw[:100 * 100], 100))

    def test_map_step_follows_the_engine(self):
        self.assertEqual(C.map_step(18.0, 1.0, "python"), (1.0, 3))
        self.assertEqual(C.map_step(18.0, 1.0, "gpu"), (0.1, 5))
        self.assertEqual(C.map_step(152.0, 5.0, "gpu"), (0.25, 5))
        self.assertEqual(C.map_step(152.0, 5.0, "gpu", {"map_cells": 400_000}), (0.5, 5))
        self.assertEqual(C.map_step(152.0, 5.0, "cpu"), (2.0, 3))
        self.assertEqual(C.map_step(18.0, 1.0, "gpu", {"map_step_km": 0.25}), (0.25, 5))


if __name__ == "__main__":
    unittest.main()
