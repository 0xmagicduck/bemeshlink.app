import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from tests import nokey  # noqa: F401
from meshinsight.analysis import Analyzer
from meshinsight.belgium import REGIONS, configure, contains, leaves, origin, province
from meshinsight.config import load_config
from meshinsight.directory import FILES, publish
from meshinsight.store import Store


class BelgiumTest(unittest.TestCase):
    def test_provinces_follow_coordinates_and_regions_include_their_provinces(self):
        cities = {
            "be-bru": (50.85, 4.35), "be-van": (51.22, 4.40), "be-vbr": (50.88, 4.70),
            "be-vov": (51.05, 3.72), "be-vwv": (51.21, 3.22), "be-vli": (50.93, 5.34),
            "be-wbr": (50.72, 4.61), "be-wht": (50.41, 4.44), "be-wlg": (50.63, 5.57),
            "be-wlx": (49.68, 5.81), "be-wna": (50.46, 4.87),
        }
        self.assertEqual(set(cities), set(leaves("be")))
        for code, loc in cities.items():
            with self.subTest(code=code):
                self.assertEqual(province(*loc), code)
                self.assertTrue(contains("be", "", loc))
        self.assertTrue(contains("be-wal", "", cities["be-wlg"]))
        self.assertFalse(contains("be-wlg", "BE-LGG", (50.85, 4.35)))
        self.assertFalse(contains("be", "BE-LGG", (50.85, 6.08)))
        self.assertTrue(contains("be-wlg", "BE-LGG-ON0ABC", None))
        self.assertTrue(contains("be-wal", "BE-WLG-ON0ABC", (0, 0)))
        self.assertFalse(contains("be-vlg", "BE-WLG-ON0ABC", None))
        self.assertFalse(contains("be-wlg", "BE-LGGH", None))

    def test_observations_are_shared_read_only_and_scores_are_local(self):
        # a regional instance reads every reception, local or not, as the Brussels one does
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            collector = Store(path / "mesh.db")
            collector.upsert_observer({"id": "lgg", "lat": 50.63, "lon": 5.57}, "test")
            collector.upsert_observer({"id": "van", "lat": 51.22, "lon": 4.40}, "test")
            collector.conn.executemany("INSERT INTO packets(hash, first_seen, raw_hex) VALUES (?, 100, '')",
                                       [("lgg-packet",), ("van-packet",)])
            collector.conn.executemany(
                "INSERT INTO observations(hash, observer, ts, source, ext_id) VALUES (?, ?, 100, 'test', ?)",
                [("lgg-packet", "lgg", "1"), ("van-packet", "van", "2")],
            )
            collector.close()
            lgg = Store(path / "lgg.db")
            lgg.attach_observations(path / "mesh.db")
            cfg = configure(load_config(None), "be-wlg")
            analyzer = Analyzer(lgg, cfg, now=120)
            analyzer.load()
            self.assertEqual(set(analyzer.packets), {"lgg-packet", "van-packet"})
            self.assertEqual(analyzer.region_observers, {"lgg"})
            lgg.put_state("regional", {"value": 1})
            self.assertEqual(lgg.get_state("regional"), {"value": 1})
            reopened = Store(path / "mesh.db")
            self.assertIsNone(reopened.get_state("regional"))
            reopened.close()
            with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
                lgg.conn.execute("DELETE FROM feed.packets")
            lgg.close()

    def test_directory_has_a_unique_link_to_each_instance_in_all_languages(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            publish(out)
            for lang, file in FILES.items():
                with self.subTest(language=lang):
                    page = (out / file).read_text(encoding="utf-8")
                    self.assertIn(f'<html lang="{lang}">', page)
                    for code in REGIONS.keys() - {"be"}:
                        self.assertEqual(page.count(f'href="{origin(code)}/"'), 1)
                    data = page.split('<script id="areas" type="application/json">')[1].split("</script>")[0]
                    self.assertEqual({area["id"] for area in json.loads(data)["features"]}, set(leaves("be")))
