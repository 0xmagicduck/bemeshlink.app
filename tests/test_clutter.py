"""Buildings around a device: the street-loss formula, the cached grid, the GeoTIFF reader and the
builder (on synthetic rasters), and how "Can I connect here?" uses the grid, in Python and in the
dashboard's JavaScript port."""
import base64
import json
import math
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from meshinsight import clutter as K
from meshinsight import coverage as C
from meshinsight.planner import Proj
from tests.test_coverage import CENTER, MODEL, WEB, fake_report, place

NODES = place({"n": (0, 3, 0, 0), "e": (4, 0, 2, -1), "s": (0, -2, -1, 1), "w": (-5, 0.5, 0, 0)})


def tiff(width, height, values, nodata=-9999.0, tiled=False):
    """A little-endian, uncompressed float32 GeoTIFF, as the WCS answers."""
    entries = []
    extra = bytearray()
    base = 8

    def add(tag, typ, count, value):
        entries.append((tag, typ, count, value))

    pixels = struct.pack("<%df" % len(values), *values)
    nd = (repr(nodata) + "\x00").encode()
    if tiled:
        tw = th = 16
        across, down = -(-width // tw), -(-height // th)
        tiles = []
        for ty in range(down):
            for tx in range(across):
                block = [nodata] * (tw * th)
                for r in range(th):
                    for c in range(tw):
                        y, x = ty * th + r, tx * tw + c
                        if y < height and x < width:
                            block[r * tw + c] = values[y * width + x]
                tiles.append(struct.pack("<%df" % len(block), *block))
        data = b"".join(tiles)
    else:
        data = pixels
    n_tags = 9 if not tiled else 10
    ifd_size = 2 + 12 * n_tags + 4
    data_off = base + ifd_size
    extra_off = data_off + len(data)
    if tiled:
        offs = [data_off + k * tw * th * 4 for k in range(len(tiles))]
        offs_pos = extra_off + len(extra)
        extra += struct.pack("<%dI" % len(offs), *offs)
        nd_pos = extra_off + len(extra)
        extra += nd
        add(256, 3, 1, width), add(257, 3, 1, height), add(258, 3, 1, 32), add(259, 3, 1, 1), add(277, 3, 1, 1)
        add(322, 3, 1, tw), add(323, 3, 1, th), add(324, 4, len(offs), offs_pos), add(339, 3, 1, 3), add(42113, 2, len(nd), nd_pos)
    else:
        nd_pos = extra_off
        extra += nd
        add(256, 3, 1, width), add(257, 3, 1, height), add(258, 3, 1, 32), add(259, 3, 1, 1), add(273, 4, 1, data_off)
        add(277, 3, 1, 1), add(278, 3, 1, height), add(339, 3, 1, 3), add(42113, 2, len(nd), nd_pos)
    head = b"II*\x00" + struct.pack("<I", base)
    ifd = struct.pack("<H", len(entries)) + b"".join(struct.pack("<HHII", *e) for e in sorted(entries)) + b"\x00\x00\x00\x00"
    return head + ifd + data + bytes(extra)


def grid(cells, size=5, step_m=200.0):
    """A clutter grid around CENTER; ``cells``: {(i, j): (height_m, cover)} (others empty ground)."""
    dlat, dlon = step_m / 111_195.0, step_m / (111_195.0 * math.cos(math.radians(CENTER[0])))
    rings = size // 2
    height, cover = bytearray(size * size), bytearray(size * size)
    for (i, j), (h, f) in cells.items():
        k = (j + rings) * size + i + rings
        height[k], cover[k] = (K.NODATA, K.NODATA) if h is None else (round(h / K.HEIGHT_UNIT_M), round(f / K.COVER_UNIT))
    return K.Clutter({"origin": [CENTER[0] - rings * dlat, CENTER[1] - rings * dlon], "step": [dlat, dlon],
                      "size": [size, size], "step_m": step_m, "mhz": 869.6,
                      "height": base64.b64encode(bytes(height)).decode(), "cover": base64.b64encode(bytes(cover)).decode()})


class TestStreetLoss(unittest.TestCase):
    def test_shape(self):
        k = K.rts_constant()
        self.assertAlmostEqual(k, -8.2 - 10 * math.log10(15) + 10 * math.log10(869.6))
        self.assertEqual(K.street_loss(10, 0.6, 12, k), 0.0)            # above the roofs
        self.assertEqual(K.street_loss(10, 0.0, 1.5, k), 0.0)           # nothing around
        self.assertLess(K.street_loss(8, 0.6, 1.5, k), K.street_loss(16, 0.6, 1.5, k))
        self.assertLess(K.street_loss(12, 0.1, 1.5, k), K.street_loss(12, 0.3, 1.5, k))
        self.assertEqual(K.street_loss(12, 0.35, 1.5, k), K.street_loss(12, 0.9, 1.5, k))
        self.assertLess(K.street_loss(12, 0.6, 6, k), K.street_loss(12, 0.6, 1.5, k))
        self.assertEqual(K.street_loss(60, 1, 1.5, k), K.MAX_LOSS_DB)


class TestGrid(unittest.TestCase):
    def test_lookup_reference_and_shift(self):
        g = grid({(0, 0): (16, 0.7), (1, 0): (6, 0.3), (0, 1): (None, None)})
        P = Proj(*CENTER)
        self.assertEqual(g.at(*CENTER), (16.0, 0.7))
        self.assertIsNone(g.at(*P.ll(0, 0.2)))                          # no data
        self.assertIsNone(g.at(*P.ll(3, 0)))                            # off the grid
        self.assertEqual(g.at(*P.ll(0.2, 0)), (6.0, 0.3))
        ref = g.reference(CENTER, 5, {"street": 1.5})["street"]
        dense, low = g.loss(*CENTER, 1.5), g.loss(*P.ll(0.2, 0), 1.5)
        self.assertAlmostEqual(ref, (0.7 * dense + 0.3 * low) / 1.0, places=2)
        self.assertLess(g.shift(*CENTER, 1.5, ref), 0)
        self.assertGreater(g.shift(*P.ll(0.2, 0), 1.5, ref), 0)
        self.assertEqual(g.shift(*P.ll(0, 0.2), 1.5, ref), 0.0)
        self.assertEqual(g.shift(*P.ll(-0.2, 0), 1.5, 100.0), K.MAX_GAIN_DB_SHIFT)   # empty ground, capped
        self.assertEqual(g.shift(*CENTER, 1.5, -100.0), -K.MAX_LOSS_DB_SHIFT)
        with self.assertRaises(ValueError):
            K.Clutter({**g.data, "size": [4, 4]})

    def test_load_checks_the_centre(self):
        g = grid({(0, 0): (10, 0.5)})
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "c.json"
            path.write_text(json.dumps(g.data))
            self.assertEqual(K.Clutter.load(path, CENTER).at(*CENTER), (10.0, 0.5))
            with self.assertRaises(ValueError):
                K.Clutter.load(path, (51.5, 4.35))


class TestTiffAndBuilder(unittest.TestCase):
    def test_read_strips_and_tiles(self):
        vals = [float(i % 37) for i in range(40 * 23)]
        for tiled in (False, True):
            w, h, out, nodata = K.read_tiff(tiff(40, 23, vals, tiled=tiled))
            self.assertEqual((w, h, nodata), (40, 23, -9999.0))
            self.assertEqual(out, vals)
        with self.assertRaises(ValueError):
            K.read_tiff(b"<?xml version='1.0'?><ServiceException/>")

    def test_cell_stats(self):
        dsm = [20.0] * 50 + [32.0] * 50
        dtm = [20.0] * 100
        self.assertEqual(K.cell_stats(dsm, dtm), (round(12 / K.HEIGHT_UNIT_M), round(0.5 / K.COVER_UNIT)))
        self.assertEqual(K.cell_stats([None] * 60 + [20.0] * 40, [20.0] * 100), (K.NODATA, K.NODATA))
        self.assertEqual(K.cell_stats([21.0] * 10, [20.0] * 10), (0, 0))     # 1 m: not an obstacle

    def test_fetch_orients_cells(self):
        """Buildings 12 m tall north of the centre, open ground south, nothing past 4.354 E."""
        calls = []

        def coverage(name, bbox, width, height):
            west, south, east, north = bbox
            calls.append(name)
            vals = []
            for r in range(height):
                lat = north - (r + 0.5) * (north - south) / height
                for c in range(width):
                    lon = west + (c + 0.5) * (east - west) / width
                    if lon > 4.354:
                        vals.append(-9999.0)
                    elif name.endswith("DSM_1m"):
                        vals.append(50.0 + (12.0 if lat > CENTER[0] + 0.0005 and c % 2 else 0.0))
                    else:
                        vals.append(50.0)
            return tiff(width, height, vals, tiled=True)

        with tempfile.TemporaryDirectory() as d:
            data = K.fetch(Path(d) / "c.json", CENTER, 0.5, step_m=100, sample_m=10, tile_cells=4, workers=2,
                           coverage=coverage)
            g = K.Clutter.load(Path(d) / "c.json")
        self.assertEqual(data["size"], [11, 11])
        self.assertEqual(len(calls) % 2, 0)
        P = Proj(*CENTER)
        north, south = g.at(*P.ll(-0.2, 0.3)), g.at(*P.ll(-0.2, -0.3))
        self.assertEqual(north, (12.0, 0.5))
        self.assertEqual(south, (0.0, 0.0))
        self.assertIsNone(g.at(*P.ll(0.4, 0)))                          # outside the LiDAR


class TestReachWithClutter(unittest.TestCase):
    def reach(self, g):
        ref = g.reference(CENTER, 5, {k: C.DEVICES[k][1] for k in C.CLUTTER_DEVICES})
        return C.Reach(MODEL, NODES, NODES, CENTER, sigma_db=4.0, clutter=g, clutter_ref=ref), ref

    def test_dense_blocks_lower_the_street_and_leave_the_roof(self):
        P = Proj(*CENTER)
        g = grid({(0, 0): (20, 0.8), (1, 0): (5, 0.2), (-1, 0): (12, 0.5)})
        R, ref = self.reach(g)
        plain = C.Reach(MODEL, NODES, NODES, CENTER, sigma_db=4.0)
        here = R.at(*CENTER)
        self.assertLess(here["offset_db"]["street"], C.DEVICES["street"][0])
        self.assertEqual(here["offset_db"]["roof"], C.DEVICES["roof"][0])
        self.assertLess(here["by_device"]["street"], plain.at(*CENTER)["by_device"]["street"])
        self.assertEqual(here["by_device"]["roof"], plain.at(*CENTER)["by_device"]["roof"])
        self.assertEqual(here["clutter"], {"height_m": 20.0, "cover": 0.8})
        low = R.at(*P.ll(0.2, 0))
        self.assertGreater(low["offset_db"]["street"], C.DEVICES["street"][0])
        far = R.at(*P.ll(2, 2))
        self.assertIsNone(far["clutter"])
        self.assertEqual(far["offset_db"]["street"], C.DEVICES["street"][0])
        for point in (CENTER, P.ll(0.2, 0), P.ll(-0.2, 0)):
            r = R.at(*point)
            self.assertLessEqual(r["by_device"]["street"], r["by_device"]["window"])
            self.assertLessEqual(r["by_device"]["window"], r["by_device"]["roof"])

    def test_report_round_trip(self):
        g = grid({(0, 0): (20, 0.8), (1, 0): (5, 0.2)})
        plan = {"ok": True, "model": MODEL, "nodes": NODES, "terrain": None}
        sec = C.build(plan, NODES, CENTER, 3.0, sigma_db=4.0, clutter=g)
        self.assertEqual(set(sec["clutter"]["ref_db"]), set(C.CLUTTER_DEVICES))
        report = fake_report(NODES, NODES)
        report["coverage"] = {**report["coverage"], "clutter": sec["clutter"]}
        R, _ = self.reach(g)
        R.clutter_ref = sec["clutter"]["ref_db"]
        self.assertEqual(C.reach_from_report(report, *CENTER)["by_device"], R.at(*CENTER)["by_device"])
        self.assertIsNone(C.build(plan, NODES, CENTER, 3.0, sigma_db=4.0)["clutter"])
        json.dumps(sec, allow_nan=False)

    def test_shipped_brussels_grid(self):
        g = K.Clutter.load(Path(C.__file__).with_name("brussels-clutter.json"), (50.8503, 4.3517))
        centre, waterloo = g.at(50.8467, 4.3525), g.at(50.715, 4.399)
        self.assertGreater(centre[0], 10)            # the Grand-Place block: tall and dense
        self.assertGreater(centre[1], 0.5)
        self.assertLess(waterloo[0], centre[0])
        self.assertGreater(g.stats()["valid"], 0.8 * g.stats()["cells"])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestJavaScriptParity(unittest.TestCase):
    def test_reach_with_clutter_matches_python(self):
        P = Proj(*CENTER)
        g = grid({(0, 0): (20, 0.8), (1, 0): (5, 0.2), (-1, 0): (12, 0.5), (0, -1): (7, 0.4), (0, 1): (None, None)})
        plan = {"ok": True, "model": MODEL, "nodes": NODES, "terrain": None}
        report = fake_report(NODES, NODES)
        report["coverage"] = {**report["coverage"], "clutter": C.build(plan, NODES, CENTER, 3.0, sigma_db=4.0, clutter=g)["clutter"]}
        points = [CENTER, P.ll(0.2, 0), P.ll(-0.2, 0), P.ll(0, -0.2), P.ll(0, 0.2), P.ll(3, 1)]
        expected = [C.reach_from_report(report, lat, lon, dev) for (lat, lon), dev in zip(points, ["street", "window", "roof"] * 2)]
        harness = (WEB / "js" / "30-models.js").read_text(encoding="utf-8") + """
  const input = JSON.parse(require("fs").readFileSync(process.argv[2], "utf8"));
  const R = reachContext(input.planner, input.coverage);
  console.log(JSON.stringify(input.points.map(([lat, lon, dev]) => reachAt(R, lat, lon, dev))));
"""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "h.js").write_text(harness, encoding="utf-8")
            (Path(d) / "in.json").write_text(json.dumps({"planner": report["planner"], "coverage": report["coverage"],
                                                         "points": [[lat, lon, e["device"]] for (lat, lon), e in zip(points, expected)]}))
            out = subprocess.run(["node", str(Path(d) / "h.js"), str(Path(d) / "in.json")], capture_output=True, text=True, check=True)
        for js, py in zip(json.loads(out.stdout), expected):
            for dev, p in py["by_device"].items():
                self.assertAlmostEqual(js["byDevice"][dev], p, delta=6e-4)
                self.assertAlmostEqual(js["offsetDb"][dev], py["offset_db"][dev], delta=0.06)
            if py["clutter"] is None:
                self.assertIsNone(js["clutter"])
            else:
                self.assertAlmostEqual(js["clutter"]["height"], py["clutter"]["height_m"])
                self.assertAlmostEqual(js["clutter"]["cover"], py["clutter"]["cover"], places=3)
            self.assertEqual(js["advice"], py["advice"])


if __name__ == "__main__":
    unittest.main()
