"""The 3D model of a repeater, from cut-outs to the file of the map (repeatermesh.py, scanpaint.py, scanprep.py), on an object drawn here."""
import json
import math
import shutil
import struct
import subprocess
import unittest
import zlib
from pathlib import Path
from unittest import mock

try:
    import numpy as np
    import numba  # noqa: F401
    import PIL  # noqa: F401
    import scipy  # noqa: F401
    from meshinsight import repeatermesh as mesh, scanpaint, scanprep
except ImportError:
    np = None


def box(lo, hi, colour):
    """Six painted sides: (points, faces, colours of the faces)."""
    p = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])], float)
    f = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])
    return p, f, np.tile(np.array(colour, np.uint8), (12, 1))


def scene(antenna):
    """A white box and its red lid on a grey mast, a thin dark antenna beside: metres, the mast down to the ground."""
    parts = [box((-0.02, -0.02, 0), (0.02, 0.02, 1.3), (120, 125, 130)), box((-0.12, -0.2, 1.0), (0.12, -0.02, 1.3), (230, 228, 220)),
             box((-0.12, -0.2, 1.3), (0.12, -0.02, 1.33), (200, 30, 20)), box((-antenna, -antenna, 1.3), (antenna, antenna, 1.9), (60, 60, 65))]
    points, faces, colours, n = [], [], [], 0
    for p, f, c in parts:
        points.append(p)
        faces.append(f + n)
        colours.append(c)
        n += len(p)
    return np.concatenate(points), np.concatenate(faces), np.concatenate(colours)


def photographs(turns=range(0, 360, 15), up=1.2, antenna=0.012):
    """What a phone sees from around the object, with the mask a perfect network would give."""
    points, faces, colours = scene(antenna)
    out = []
    for i, turn in enumerate(turns):
        for height in (up - 0.5, up + 0.7):
            a = math.radians(turn + 5 * (i % 3))
            eye, at = np.array([2.1 * math.cos(a), 2.1 * math.sin(a), height]), np.array([0, -0.05, 1.3])
            z = (at - eye) / np.linalg.norm(at - eye)
            x = np.cross(z, [0, 0, 1.0])
            x /= np.linalg.norm(x)
            R = np.stack([x, np.cross(z, x), z])
            w, h, f = 450, 600, 640.0
            photo = scanprep.Photo(f"{i}", (f, w / 2, h / 2, 0.0, w, h), R, -R @ eye, np.zeros((h, w, 3), np.uint8), np.zeros((h, w), np.uint8))
            _, owner, _ = scanpaint.draw(photo.project(points), faces, w, h)
            photo.rgb = np.where(owner[..., None] >= 0, colours[owner], 90).astype(np.uint8)
            photo.soft = np.where(owner >= 0, 255, 0).astype(np.uint8)
            photo.mask = photo.soft > 127
            out.append(photo)
    return out


@unittest.skipIf(np is None, "needs NumPy, SciPy, Numba and Pillow")
class TestModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        photos = photographs()
        for photo in photos:            # something else that the network liked, at the same place of each photo
            photo.soft[10:70, 10:70] = 255
            photo.mask = photo.soft > 127
        cls.cut, cls.sent, cls.held = scanprep.package(photos)
        cls.raw = mesh.run_job(cls.sent)
        cls.blob, cls.marks = scanprep.accept(cls.raw, cls.held, cls.cut)
        cls.points, cls.faces = mesh.shape(cls.raw, *mesh.unpack(cls.sent))

    def test_the_model_looks_like_photos_its_maker_never_had(self):
        self.assertGreater(self.marks["outline"], 0.85)
        self.assertLess(self.marks["colour"], 25)
        self.assertLess(len(self.blob), 600_000)

    def test_the_antenna_is_kept_and_the_bare_mast_cut(self):
        points = self.points
        height = np.ptp(points[:, 2])
        thin = points[points[:, 2] > points[:, 2].max() - 0.4 * height]
        self.assertLess(np.ptp(thin[:, 0]), 0.1 * height)       # nothing but the rod up there
        # box and antenna make 0.9 m of the 1.9: what is left of the mast below is short
        wide = max(np.ptp(points[:, :2] @ [math.cos(a), math.sin(a)]) for a in np.linspace(0, math.pi, 37))
        self.assertAlmostEqual(wide / height, math.hypot(0.24, 0.22) / 1.05, delta=0.04)

    def test_the_foot_is_closed(self):
        """The mast is cut at the edge of the grid: nobody looks into it from below."""
        edges = np.sort(np.concatenate([self.faces[:, [0, 1]], self.faces[:, [1, 2]], self.faces[:, [2, 0]]]), 1)
        self.assertEqual((np.unique(edges, axis=0, return_counts=True)[1] == 1).sum(), 0)

    def test_the_file_of_the_map(self):
        raw = zlib.decompress(self.blob)
        magic, version, points, faces = struct.unpack_from("<6sHHH", raw)
        half, height, wide, *tip = struct.unpack_from("<5f", raw, 12)
        skin = struct.unpack_from("<I", raw, 32)[0]
        self.assertEqual((magic, version), (b"BMLOWN", 1))
        self.assertEqual(len(raw), 36 + 16 * points + 6 * faces + skin)
        order = np.frombuffer(raw, "<u2", 3 * faces, 36 + 16 * points)
        self.assertLess(order.max(), points)
        at = np.frombuffer(raw, "<i2", 8 * points, 36).reshape(-1, 8)[:, :3] / 32767 * half
        self.assertAlmostEqual(at[:, 2].min(), 0, places=3)
        self.assertAlmostEqual(at[:, 2].max(), height, places=3)
        self.assertLess(np.hypot(*tip), 0.03 * height)          # this antenna stands in line with its mast
        a, b, c = (at[order.reshape(-1, 3)[:, k]] for k in range(3))
        self.assertGreater((np.cross(b - a, c - a) * a).sum(), 0)      # outside is outside
        self.assertEqual(raw[-skin:][:2], b"\xff\xd8")
        self.assertGreaterEqual(wide + half / 32767, np.abs(at[:, :2]).max())       # the points are rounded, the width is not

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_map_reads_the_file(self):
        """The reader has tests of its own, on files it draws itself (scanned.test.ts)."""
        raw = zlib.decompress(self.blob)
        reader = Path(__file__).parent.parent / "frontend/src/lib/engines/scanned.js"
        program = (f"import {{ readScan }} from {json.dumps(reader.as_uri())}; import {{ readFileSync }} from 'node:fs';"
                   "const m = readScan(new Uint8Array(readFileSync(0))); console.log(JSON.stringify([m.vertices.length / 16, m.order.length / 3, m.height, m.skin.length]))")
        read = subprocess.run(["node", "--input-type=module", "-e", program], input=raw, capture_output=True, timeout=60)
        self.assertEqual(read.returncode, 0, read.stderr.decode())
        self.assertEqual(json.loads(read.stdout), [*struct.unpack_from("<HH", raw, 8), struct.unpack_from("<f", raw, 16)[0], struct.unpack_from("<I", raw, 32)[0]])

    def test_a_worker_gets_outlines_and_no_picture(self):
        views, _, _ = mesh.unpack(self.sent)
        self.assertEqual({view.rgb is None for view in views}, {True})
        self.assertLess(len(zlib.decompress(self.sent[len(mesh.IN):])), 1000 * len(views) + sum(view.mask.size for view in views) / 8)
        self.assertNotIn(b"name", zlib.decompress(self.sent[len(mesh.IN):])[:20000])
        for view in mesh.unpack(self.cut)[0]:           # and what paints the model holds nothing of what was behind
            self.assertFalse(view.rgb[~view.mask].any())

    def test_an_answer_out_of_bounds_is_refused(self):
        for raw in (b"", b"PK\x03\x04", self.raw[:-20], mesh.OUT + zlib.compress(bytes(200_000_000), 1), mesh.OUT + zlib.compress(b"few"), b"BMLRAW\x02\x00" + self.raw[8:]):
            with self.assertRaises(scanprep.Refused):
                scanprep.accept(raw, self.held, self.cut)

    def answer(self, sent):
        """What an honest volunteer says, on a coarser grid: (the cells, what the site makes of others)."""
        coarse = mock.patch.object(mesh, "CELLS", 128)
        coarse.start()
        self.addCleanup(coarse.stop)
        views, lo, hi = mesh.unpack(sent)
        size = mesh.grid(lo, hi)[2]
        inside = np.unpackbits(np.frombuffer(zlib.decompress(mesh.run_job(sent)[len(mesh.OUT):]), np.uint8), count=math.prod(size)).reshape(size)
        return inside, lambda cells: mesh.shape(mesh.OUT + zlib.compress(np.packbits(cells).tobytes(), 1), views, lo, hi)[0]

    def test_nobody_writes_on_the_repeater_of_somebody_else(self):
        """The site works out again every cell the surface depends on: a single one on the wrong side is seen."""
        inside, shape = self.answer(self.sent)
        shape(inside)
        i, j, k = np.median(np.argwhere(inside), 0).astype(int)
        front = int(np.argmax(inside[i, :, k]))                 # the first cell of the box, seen from its side
        top = int(np.argwhere(inside)[:, 2].max())
        for what, at, to in (("a cell sunk", np.s_[i, front, k], 0), ("a cell raised", np.s_[i, front - 1, k], 1), ("a cell inside", np.s_[i, j, k], 0),
                             ("a line, sunk", np.s_[i - 4:i + 4, front, k], 0), ("a hole through it", np.s_[i - 4:i + 4, :, k - 4:k + 4], 0),
                             ("a sign beside", np.s_[:12, :12, :12], 1), ("no tip", np.s_[..., top - 10:], 0), ("half", np.s_[..., :k], 0),
                             ("everything", np.s_[:], 1), ("nothing", np.s_[:], 0)):
            wrong = inside.copy()
            wrong[at] = to
            with self.subTest(what), self.assertRaises(ValueError):
                shape(wrong)
        with self.assertRaises(ValueError):
            shape(inside[::-1])

    def test_a_part_that_the_answer_does_not_mention(self):
        """A box and a rod that do not touch: an answer with the box alone agrees everywhere it says something. The second rod
        is under two cells wide, in the middle of four of the places that are looked at everywhere."""
        z = np.array([-0.3, 0.3])
        for body, x, y, half in ((0.15, 0.32, 0.0, 0.02), (0.05, 107 / 128 - 0.515625, 27 / 128 - 0.215625, 0.0066)):
            parts = [box(*ends, (0, 0, 0))[:2] for ends in (((-body, -body, -2 * body), (body, body, 2 * body)), ((x - half, y - half, z[0]), (x + half, y + half, z[1])))]
            views = []
            for turn in np.arange(0, 2 * math.pi, 0.3):
                ahead = -np.array([math.cos(turn), math.sin(turn), 0])
                right = np.cross(ahead, [0, 0, 1.0])
                view = {"f": 1800.0, "cx": 350.0, "cy": 350.0, "R": np.stack([right, np.cross(ahead, right), ahead]), "t": np.array([0, 0, 3.0]), "mask": np.zeros((700, 700), bool)}
                for points, faces in parts:
                    view["mask"] |= scanpaint.draw(mesh.View(**view, rgb=None).project(points), faces, 700, 700)[1] >= 0
                views.append(view)
            inside, shape = self.answer(mesh.pack(views, [-0.5, -0.2, -0.5], [0.5, 0.2, 0.5], False))
            with self.subTest(half=half):
                self.assertGreater(shape(inside)[:, 0].max(), 0.3)
                between = int(0.7 * len(inside))
                self.assertFalse(inside[between].any())
                inside[between:] = 0
                with self.assertRaisesRegex(ValueError, "not the shape"):
                    shape(inside)

    def test_photos_that_make_no_good_model(self):
        """The volunteer did the work all the same: it is not refused."""
        with mock.patch.object(scanprep, "judge", return_value={"outline": 0.5, "colour": 10.0, "wrong": 0.0}), self.assertRaises(scanprep.Redo) as caught:
            scanprep.accept(self.raw, self.held, self.cut)
        self.assertEqual(caught.exception.code, "poor")

    def test_the_antenna_leans_to_the_east(self):
        """A scan does not know its north: the map turns every model the same way, and the links leave from its tip."""
        x, y = struct.unpack_from("<2f", zlib.decompress(self.blob), 24)
        self.assertGreaterEqual(x, 0)
        self.assertAlmostEqual(y, 0, delta=0.01)

    def test_a_wide_repeater_in_many_photos_still_fits(self):
        """Less detail, never a set the queue refuses nor a grid a volunteer cannot hold."""
        with mock.patch.object(scanprep, "PIXELS", 600_000), mock.patch.object(mesh, "MOST_CELLS", 100_000):
            cut, sent, held = scanprep.package(photographs())
            self.assertLess(sum(view.mask.size for some in (sent, held) for view in mesh.unpack(some)[0]), 800_000)
            grids, hull = [], mesh.hull
            with mock.patch.object(mesh, "hull", lambda *args: grids.append(hull(*args)) or grids[-1]):
                raw = mesh.run_job(sent)
            scanprep.accept(raw, held, cut)         # coarser, and still held to be the shape of its outlines
        self.assertLess(grids[0].size, 200_000)

    def test_it_stops_when_told(self):
        with self.assertRaises(mesh.Cancelled):
            mesh.run_job(self.sent, lambda: True)


@unittest.skipIf(np is None, "needs NumPy, SciPy, Numba and Pillow")
class TestPhotos(unittest.TestCase):
    def code(self, photos):
        with self.assertRaises(scanprep.Redo) as caught:
            scanprep.package(photos)
        return caught.exception.code

    def test_half_a_tour_is_not_enough(self):
        photos = photographs(range(0, 180, 9))
        with self.assertRaises(scanprep.Redo) as caught:
            scanprep.package(photos)
        self.assertEqual(caught.exception.code, "round")
        # the way that is missing lies between the first photo and the last
        first, last = sorted(caught.exception.details["between"])
        self.assertLess(first, 4)
        self.assertGreater(last, 15)

    def test_a_thin_antenna_does_not_spoil_a_cut_out(self):
        """Thinner than the cells of the coarse search, it was held for a mask that had kept something else."""
        said = []
        scanprep.package(photographs(antenna=0.003), said.append)
        self.assertIn("48 of 48 cut-outs agree", said[-1])

    def test_a_cut_out_that_lost_half_of_the_repeater_is_left_out(self):
        photos, said = photographs(), []
        for photo in photos[::12]:
            photo.soft[: int(np.argwhere(photo.soft)[:, 0].mean())] = 0
            photo.mask = photo.soft > 127
        scanprep.package(photos, said.append)
        self.assertIn("44 of 48 cut-outs agree", said[-1])

    def test_close_ups_that_forgot_the_antenna(self):
        """The first repeater scanned in the field: in a few pictures of one side the network forgot the antenna, and it kept now and
        then a stay. Its antenna hung in the air, and the stays that it lacked made it a poor model."""
        photos, (points, faces, _), said = photographs(), scene(0.012), []
        stay, sides, _ = box((0.02, -0.01, 1.1), (0.9, 0.01, 1.12), (0, 0, 0))
        for i, photo in enumerate(photos):
            h, w = photo.soft.shape
            if i < 6:
                photo.mask = scanpaint.draw(photo.project(points), faces[:36], w, h)[1] >= 0
            elif i % 2:
                photo.mask |= scanpaint.draw(photo.project(stay), sides, w, h)[1] >= 0
        cut, sent, held = scanprep.package(photos, said.append)
        _, marks = scanprep.accept(mesh.run_job(sent), held, cut)
        self.assertGreater(marks["outline"], 0.85)
        views, lo, hi = mesh.unpack(sent)
        corner, step, size = mesh.grid(lo, hi)
        inside = mesh.hull(views, corner, step, np.ones(size, bool)).reshape(size) > 0
        levels = np.nonzero(inside.any((0, 1)))[0]
        self.assertEqual(len(levels), levels[-1] - levels[0] + 1)       # from the mast to the tip without a gap

    def test_photos_of_nothing_in_common(self):
        photos = photographs(range(0, 360, 30))
        for photo in photos:
            photo.soft[:] = 0
        self.assertEqual(self.code(photos), "nothing")


if __name__ == "__main__":
    unittest.main()
