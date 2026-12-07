"""Georegistration of a reconstructed walk (meshinsight/recon.py): needs NumPy, skipped without it."""
import math
import unittest

try:
    import numpy as np
except ImportError:          # the core is standard library only; recon.py runs in its own environment
    np = None

from meshinsight import recon


def rot(axis, a):
    c, s = math.cos(a), math.sin(a)
    x, y, z = axis / np.linalg.norm(axis)
    return np.array([[c + x * x * (1 - c), x * y * (1 - c) - z * s, x * z * (1 - c) + y * s],
                     [y * x * (1 - c) + z * s, c + y * y * (1 - c), y * z * (1 - c) - x * s],
                     [z * x * (1 - c) - y * s, z * y * (1 - c) + x * s, c + z * z * (1 - c)]])


@unittest.skipIf(np is None, "NumPy is not installed")
class TestGeoregister(unittest.TestCase):
    def walk(self, seed=1, wiggle=1.0):
        rnd = np.random.default_rng(seed)
        n = 60
        # a nearly straight street walk north-east, phones 1.5 m up, image "down" = world down
        along = np.linspace(0, 280, n)
        true = np.stack([along * 0.6, along * 0.8, np.full(n, 1.5)], 1) + np.stack(
            [rnd.normal(0, wiggle, n), rnd.normal(0, wiggle, n), np.zeros(n)], 1)
        gps = true.copy()
        gps[:, :2] += rnd.normal(0, 2.0, (n, 2))
        gps[:, 2] = 0.0
        down = np.tile([0.0, 0.0, -1.0], (n, 1)) + rnd.normal(0, 0.05, (n, 3))
        # an arbitrary SfM frame: scale, rotation (with roll about the walk), shift
        s0, R0, t0 = 0.037, rot(np.array([0.3, -0.5, 0.8]), 2.1), np.array([4.0, -7.0, 1.0])
        sfm = (s0 * (R0 @ true.T)).T + t0
        sfm_down = (R0 @ down.T).T
        return true, gps, sfm, sfm_down

    def test_straight_walk_is_recovered_with_gravity(self):
        true, gps, sfm, sfm_down = self.walk()
        s, R, t, res = recon.georegister(sfm, sfm_down, gps)
        mapped = (s * (R @ sfm.T)).T + t
        self.assertLess(float(np.median(res)), 3.0)
        # positions within GPS noise of the truth, horizontally
        self.assertLess(float(np.median(np.linalg.norm(mapped[:, :2] - true[:, :2], axis=1))), 1.5)
        # gravity: the phones' down axis now points down
        down = (R @ sfm_down.T).T.mean(0)
        self.assertGreater(-down[2] / np.linalg.norm(down), 0.99)
        # metric scale
        self.assertAlmostEqual(s * 0.037, 1.0, delta=0.03)
        # and the walk sits about 1.5 m above z = 0
        self.assertAlmostEqual(float(np.median(mapped[:, 2])), 1.5, delta=0.01)

    def test_a_wrong_gps_fix_is_left_out(self):
        true, gps, sfm, sfm_down = self.walk(seed=2)
        gps[10, :2] += [60.0, -40.0]
        s, R, t, res = recon.georegister(sfm, sfm_down, gps)
        self.assertGreater(res[10], 30.0)
        self.assertLess(float(np.median(res)), 3.0)

    def test_enu(self):
        x, y, z = recon.enu(50.901, 4.386, 50.900, 4.385)
        self.assertAlmostEqual(y, 110.574, places=2)
        self.assertAlmostEqual(x, 111.32 * math.cos(math.radians(50.9)), places=2)
        self.assertEqual(z, 0.0)


if __name__ == "__main__":
    unittest.main()


class TestScripts(unittest.TestCase):
    def test_run_from_their_folder_without_shadowing_the_standard_library(self):
        """recon.py and blur.py run as scripts from meshinsight/, whose signal.py once hid the
        standard library's (torch's multiprocessing failed on the server)."""
        import subprocess
        import sys
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        for name in ("recon.py", "blur.py"):
            probe = ("import sys, runpy; sys.path.insert(0, 'meshinsight'); "
                     f"runpy.run_path('meshinsight/{name}', run_name='probe'); "
                     "sys.modules.pop('signal', None); import signal; print(signal.__file__)")
            out = subprocess.run([sys.executable, "-c", probe], cwd=root, capture_output=True, text=True, timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertNotIn("meshinsight", out.stdout, name)
