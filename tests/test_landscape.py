"""The Belgian landscape grid (landscape.py): province scan, the Walloon identify paging, a build
from fake services, and the crops Terrain and Clutter read."""
import tempfile
import unittest
from pathlib import Path

from meshinsight import clutter as CL
from meshinsight import landscape as LS
from meshinsight.terrain import Terrain
from tests.test_clutter import tiff


class TestScan(unittest.TestCase):
    def test_provinces(self):
        scan = LS.Scan()
        for (lat, lon), code in {(50.8467, 4.3525): "be-bru", (51.2194, 4.4025): "be-van",
                                 (50.6326, 5.5797): "be-wlg", (49.68, 5.8): "be-wlx", (48.85, 2.35): None}.items():
            self.assertEqual(LS.Scan.at(scan.intervals(lat), lon), code, (lat, lon))


class TestIdentifyPaging(unittest.TestCase):
    def test_the_answer_stops_at_the_first_gap(self):
        calls = []

        def fake(url, data=None, timeout=0):
            import json
            from urllib.parse import parse_qs
            pts = json.loads(parse_qs(data.decode())["geometry"][0])["points"]
            calls.append(len(pts))
            out = []
            for lon, lat in pts:
                if lon < 0:                      # no data: the service ends its list here
                    break
                out.append({"attributes": {"Stretch.Pixel Value": f"{lat:.3f}"}})
            return json.dumps({"results": out}).encode()

        old, LS._get = LS._get, fake
        try:
            v = LS.wal_identify("X", [(1.0, 1.0), (2.0, -1.0), (3.0, 1.0), (4.0, -1.0), (5.0, 1.0)])
        finally:
            LS._get = old
        self.assertEqual(v, [1.0, None, 3.0, None, 5.0])
        self.assertEqual(calls, [5, 3, 1])


class TestBaseName(unittest.TestCase):
    def test_older_grids_name_their_base_from_their_sources(self):
        """Grids built before the build named its base: GLO-90 from Open-Meteo, unless Open Topo
        Data is among the sources (the grid installed on 2026-12-07)."""
        import base64
        grid = {"origin": [50.0, 4.0], "step": [0.01, 0.01], "size": [1, 1], "step_m": 250.0,
                "ground_dm": base64.b64encode(b"\0\0").decode(), "height": base64.b64encode(b"\xff").decode(),
                "cover": base64.b64encode(b"\xff").decode()}
        self.assertEqual(LS.Landscape({**grid, "source": ["https://open-meteo.com/en/docs/elevation-api"]}).base,
                         "Copernicus DEM GLO-90")
        self.assertEqual(LS.Landscape({**grid, "source": ["https://www.opentopodata.org/datasets/eudem/"]}).base,
                         "Copernicus EU-DEM v1.1")
        self.assertEqual(LS.Landscape({**grid, "source": [], "base": "X"}).base, "X")


class TestBuildAndCrop(unittest.TestCase):
    def test_build_from_fake_services_and_crop(self):
        # Brussels tile from the WCS (a 10 m block of buildings in every cell), one Walloon tile
        # from identify (forest: 20 m trees everywhere), a flat 50 m base elsewhere
        def wcs(name, bbox, w, h):
            dsm = name.endswith("DSM_1m")
            vals = [(30.0 + (10.0 if (c % 10) < 5 else 0.0)) if dsm else 30.0 for r in range(h) for c in range(w)]
            return tiff(w, h, vals)

        def identify(layer, pts):
            return [300.0 + (20.0 if "MNS" in layer else 0.0) for _ in pts]

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "be.json.gz"
            LS.build(out, Path(tmp) / "work", only={(13, 15), (21, 13)}, wcs=wcs, identify=identify,
                     base_batch=lambda pts: [50.0] * len(pts), log=lambda m: None)
            land = LS.Landscape.load(out)
            L = LS.Lattice()

            def cell(lat, lon):
                i, j = round((lon - land.lon) / land.dlon), round((lat - land.lat) / land.dlat)
                k = j * land.cols + i
                return land.ground[k] * LS.GROUND_UNIT_M, land.height[k], land.cover[k]

            self.assertEqual(land.data["base"], LS.BASE_NAME)
            self.assertIn(LS.BASE_NAME, land.crop((50.85, 4.35), 5)[0]["source"])
            g, h, c = cell(50.8467, 4.3525)                 # Grand-Place
            self.assertAlmostEqual(g, 30.0)
            self.assertAlmostEqual(h * CL.HEIGHT_UNIT_M, 10.0)
            self.assertAlmostEqual(c * CL.COVER_UNIT, 0.5)
            g, h, c = cell(50.6326, 5.5797)                 # Liège
            self.assertAlmostEqual(g, 300.0)
            self.assertAlmostEqual(h * CL.HEIGHT_UNIT_M, 20.0)
            self.assertAlmostEqual(c * CL.COVER_UNIT, 1.0)
            g, h, c = cell(51.0, 3.0)                       # tile not built: base ground, no clutter
            self.assertAlmostEqual(g, 50.0)
            self.assertEqual((h, c), (CL.NODATA, CL.NODATA))
            self.assertEqual((land.cols, land.rows), (L.cols, L.rows))

            # crops read back as Terrain and Clutter, same numbers at native resolution
            t, cl = land.crop((50.8467, 4.3525), 3.0)
            T, C = Terrain(t), CL.Clutter(cl)
            self.assertAlmostEqual(T.elevation(50.8467, 4.3525), 30.0, places=3)
            hh, cc = C.at(50.8467, 4.3525)
            self.assertAlmostEqual((hh, cc), (10.0, 0.5))
            self.assertEqual(cl["step_m"], 250.0)
            self.assertEqual(t["step_km"], 0.5)
            # a large crop is coarsened to its budget, cover and height kept
            t2, c2 = land.crop((50.8467, 4.3525), 30.0, max_cells=2000, max_points=500)
            self.assertLessEqual(c2["size"][0] * c2["size"][1], 2000)
            self.assertLessEqual(len(t2["elevation_m"]), 500)
            C2 = CL.Clutter(c2)
            hh, cc = C2.at(50.8467, 4.3525)
            self.assertAlmostEqual(hh, 10.0, delta=0.3)
            self.assertAlmostEqual(cc, 0.5, delta=0.02)

            # grids(): full grids for the links, crops for the region, cached per file version
            full_t, full_c, crop_t, crop_c = LS.grids(out, (50.8467, 4.3525), 18.0)
            self.assertAlmostEqual(full_t.elevation(50.6326, 5.5797), 300.0, delta=0.5)
            self.assertIsNotNone(full_c.at(50.6326, 5.5797))
            self.assertIsNone(crop_c.at(50.6326, 5.5797))      # 80 km away: outside the Brussels crop
            self.assertIs(LS.grids(out, (50.8467, 4.3525), 18.0)[2], crop_t)
            self.assertIsNone(LS.grids(out, (40.0, 4.0), 18.0))


if __name__ == "__main__":
    unittest.main()
