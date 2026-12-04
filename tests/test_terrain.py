import tempfile
import unittest
from pathlib import Path

from meshinsight.radio import p_link, p_packet
from meshinsight.terrain import MAX_LOSS_DB, Terrain, fetch


class TestTerrain(unittest.TestCase):
    def test_ridge_penalizes_both_directions_and_predictions(self):
        grid = {"origin": (0, 0), "step": (.009, .009), "size": (5, 3), "step_km": 1,
                "elevation_m": [0, 0, 50, 0, 0] * 3}
        terrain = Terrain(grid)
        a, b = (.009, .003), (.009, .033)
        self.assertAlmostEqual(terrain.elevation(.009, .0135), 25)
        self.assertIsNone(terrain.loss(a, (.1, .1)))
        loss = terrain.loss(a, b)
        self.assertTrue(0 < loss <= MAX_LOSS_DB)
        self.assertAlmostEqual(loss, terrain.loss(b, a))
        model = {"mu": 0, "beta": -20, "xbar": 0, "c": -10, "tau": 5, "omega": 3}
        self.assertLess(p_link(model, 3.3, terrain_loss_db=loss), p_link(model, 3.3))
        self.assertLess(p_packet(model, 3.3, terrain_loss_db=loss), p_packet(model, 3.3))

    def test_grid_written_only_after_all_batches_validate(self):
        batches = []
        def batch(points):
            batches.append(len(points))
            return [42] * len(points)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "terrain.json"
            fetch(path, (50.85, 4.35), 5, batch=batch)
            self.assertEqual(batches, [100, 21])
            self.assertEqual(Terrain.load(path, (50.85, 4.35)).elevation(50.85, 4.35), 42)
            with self.assertRaises(ValueError):
                fetch(path, (50.85, 4.35), 5, batch=lambda pts: [None] * len(pts))
            self.assertEqual(Terrain.load(path, (50.85, 4.35)).elevation(50.85, 4.35), 42)
