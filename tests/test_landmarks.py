"""The landmarks of the 3D map: which OpenStreetMap elements are kept, how they are packed, and the published file."""
from __future__ import annotations

import struct
import sys
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build_landmarks  # noqa: E402


def unpack(blob: bytes) -> list:
    """What the browser does: the places (lon, lat, height) of each kind."""
    raw = zlib.decompress(blob)
    assert raw[:6] == b"BMLMRK"
    version, kinds = struct.unpack_from("<2H", raw, 6)
    assert version == 1
    counts, at, out = struct.unpack_from(f"<{kinds}H", raw, 10), 10 + 2 * kinds, []
    for n in counts:
        lons, lats = struct.unpack_from(f"<{n}H", raw, at), struct.unpack_from(f"<{n}H", raw, at + 2 * n)
        out.append([(2.3 + x / 65535 * 4.3, 49.3 + y / 65535 * 2.6, h) for x, y, h in zip(lons, lats, raw[at + 4 * n:at + 5 * n])])
        at += 5 * n
    assert at == len(raw)
    return out


def node(lon, lat, **tags):
    return {"type": "node", "lon": lon, "lat": lat, "tags": {k.replace("__", ":"): v for k, v in tags.items()}}


def way(lon, lat, half=0.0002, **tags):
    box = {"minlon": lon - half, "maxlon": lon + half, "minlat": lat - half, "maxlat": lat + half}
    return {"type": "way", "bounds": box, "tags": {k.replace("__", ":"): v for k, v in tags.items()}}


class SelectionTest(unittest.TestCase):
    def kinds(self, *elements):
        return build_landmarks.landmarks(list(elements))

    def test_turbine_heights(self):
        def hub(**tags):
            return build_landmarks.hub({k.replace("__", ":"): v for k, v in tags.items()})
        self.assertEqual(hub(), 100)
        self.assertEqual(hub(height__hub="105m", height="150"), 105)
        self.assertEqual(hub(height="139,4", rotor__diameter="82 m"), 98.4)     # the tip of the blade
        self.assertEqual(hub(height="85", rotor__diameter="164"), 85)           # the hub, written as the height
        self.assertEqual(hub(height="150"), 100)
        self.assertEqual(hub(height="21.5", rotor__diameter="13"), 0)
        self.assertEqual(hub(generator__output__electricity="11kW"), 0)
        self.assertEqual(hub(generator__output__electricity="2050 kW"), 100)
        self.assertEqual(hub(generator__type="vertical_axis"), 0)

    def test_turbines_drop_twins_and_dutch_waters(self):
        wind = {"power": "generator"}
        turbines = self.kinds(node(5, 50.5, **wind), node(5.0001, 50.5, **wind), node(2.9, 51.6, **wind), node(3.05, 51.7, **wind),
                              node(4.4, 51.45, **wind), node(6.7, 50.5, **wind))[0]
        self.assertEqual([p[:2] for p in turbines], [(2.9, 51.6), (4.4, 51.45), (5.0001, 50.5)])

    def test_windmills_without_sails_are_left_out(self):
        mill = {"man_made": "windmill"}
        mills = self.kinds(node(3, 51, **mill), node(3.1, 51, windmill__vanes="no", **mill), node(3.2, 51, ruins="yes", **mill),
                           node(3.3, 51, description="Molenromp", **mill), node(3.4, 51, name="Bruinmolen", ruins="no", **mill))[1]
        self.assertEqual([p[0] for p in mills], [3, 3.4])

    def test_one_church_per_site_and_no_wayside_chapel(self):
        churches = self.kinds(way(4, 50, building="church"), way(4.001, 50, building="yes", amenity="place_of_worship", name="Sint-Jan"),
                              way(4.1, 50, half=0.00005, building="church"), way(4.2, 50, building="yes", amenity="place_of_worship", denomination="jehovahs_witness"),
                              way(4.3, 50, building="yes"))[2]
        self.assertEqual([round(p[0], 4) for p in churches], [4.001])

    def test_a_belfry_replaces_only_the_church_it_stands_on(self):
        listed = {"ref:whc": "943-012", "building": "church"}
        kinds = self.kinds({**way(4.7, 50.88), "tags": listed}, way(4.71, 50.88, building="church"),
                           way(4.7003, 50.88, half=0.0001, man_made="tower", ref__whc="943-013", height="83"), node(5, 50, man_made="lighthouse", wikidata="Q1"))
        self.assertEqual([round(p[0], 4) for p in kinds[2]], [4.71])
        self.assertEqual([round(p[2]) for p in kinds[4]], [0, 83])
        self.assertEqual(kinds[3], [])

    def test_pack_round_trip(self):
        places = [[(2.3, 49.3, 0), (6.6, 51.9, 300)], [], [(4.3415, 50.8949, 101.6)]]
        back = unpack(build_landmarks.pack(places))
        self.assertEqual([len(k) for k in back], [2, 0, 1])
        self.assertEqual([p[2] for k in back for p in k], [0, 255, 102])
        for a, b in zip([p for k in places for p in k], [p for k in back for p in k]):
            self.assertLess(build_landmarks.distance(a, b), 5)


class PublishedFileTest(unittest.TestCase):
    def setUp(self):
        self.blob = build_landmarks.OUT.read_bytes()
        self.kinds = unpack(self.blob)

    def test_counts_and_bounds(self):
        self.assertLess(len(self.blob), 40_000)
        turbines, mills, churches, lights, *single = [len(k) for k in self.kinds]
        self.assertTrue(1500 <= turbines <= 2500 and 150 <= mills <= 300 and 3500 <= churches <= 5500 and 5 <= lights <= 10)
        self.assertEqual(single, [33, 1, 1])
        for places in self.kinds:
            self.assertEqual(places, sorted(places, key=lambda p: p[0]))
            self.assertTrue(all(2.3 <= lon <= 6.6 and 49.4 <= lat <= 51.9 for lon, lat, _ in places))
        self.assertTrue(all(h >= 40 for _, _, h in self.kinds[0]))

    def test_known_places(self):
        for kind, name, lon, lat in ((5, "Atomium", 4.34139, 50.895), (6, "Lion's Mound", 4.4048, 50.6784), (4, "Belfry of Bruges", 3.2253, 51.20798),
                                     (4, "Belfry of Ghent", 3.7248, 51.0536), (3, "Lange Nelle, Ostend", 2.93046, 51.23636),
                                     (2, "Basilica of Koekelberg", 4.3172, 50.8667), (1, "Sint-Janshuismolen, Bruges", 3.2395, 51.2163)):
            near = min(build_landmarks.distance((lon, lat), p) for p in self.kinds[kind])
            self.assertLess(near, 300, name)
        offshore = [p for p in self.kinds[0] if p[0] < 3.19 and p[1] > 51.37]
        self.assertEqual(len(offshore), 399)        # the nine wind farms of the Belgian zone


if __name__ == "__main__":
    unittest.main()
