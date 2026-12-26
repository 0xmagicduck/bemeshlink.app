"""The Home Assistant integration reads the public API, and its own tests answer it from tests/home_assistant/sample.json.
Every field of that sample must exist in a report the analyzer really makes: renaming one breaks the integration."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from meshinsight import tropo
from meshinsight.analysis import Analyzer, persist
from meshinsight.api import section_data
from tests import test_scenarios as SC

HOUR = 3600.0
SAMPLE = json.loads((Path(__file__).parent / "home_assistant" / "sample.json").read_text(encoding="utf-8"))
KEYED = ("areas", "nodes", "clock", "channel.areas", "region_relays_identity")      # dicts whose keys are areas or public keys


def missing(sample, real, at=""):
    """Paths of the fields of ``sample`` that ``real`` lacks. What is null or empty on one side tells nothing."""
    if isinstance(sample, dict) and isinstance(real, dict):
        if at.endswith(KEYED):
            return missing(list(sample.values()), list(real.values()), at)
        return [f"{at}.{k}" for k in sample.keys() - real.keys()] + [
            path for k in sample.keys() & real.keys() for path in missing(sample[k], real[k], f"{at}.{k}")]
    if isinstance(sample, list) and isinstance(real, list) and sample and real:
        return missing(sample[0], real[0], at)
    return []


class TestContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        store = SC.make_store(os.path.join(folder.name, "m.db"), dead_from=SC.T_END - 8 * HOUR, dead_node="D")
        cls.addClassCleanup(store.close)
        for k in (2, 0):
            an = Analyzer(store, SC.cfg(), now=SC.T_END - k * HOUR)
            cls.report = an.run()
            persist(store, an, cls.report)

    def section(self, name, **params):
        return section_data(type("Snap", (), {"read": lambda _: self.report})(), name, params)["data"]

    def test_sections(self):
        for name in ("summary", "score", "uptime", "areas", "bottlenecks", "bemesh"):
            self.assertEqual(missing(SAMPLE[name], self.section(name), name), [])
        meta = {k: v for k, v in SAMPLE["meta"].items() if k != "region"}       # that one comes from the configuration
        self.assertEqual(missing(meta, self.section("meta"), "meta"), [])
        self.assertEqual(missing(SAMPLE["clock"], {c["pk"]: c for c in self.report["clock"]["nodes"]}, "clock"), [])

    def test_repeaters_and_outages(self):
        self.assertEqual(missing(SAMPLE["nodes"], self.section("nodes")["items"]), [])
        outages = self.report["incidents"]
        self.assertTrue(outages["items"])
        named = [{k: v for k, v in i.items() if k != "name"} for i in SAMPLE["incidents"]]      # the API adds the name
        self.assertEqual(missing(named, outages["items"]), [])
        self.assertEqual(missing(SAMPLE["incident_counts"], outages["counts"]), [])

    def test_forecast(self):
        now = 1_798_300_800
        doc = tropo.forecast([(now + h * HOUR, [40] * 120, 45) for h in range(6)], now)
        self.assertLessEqual(set(missing(SAMPLE["tropo"], doc, "tropo")), {"tropo.far", "tropo.far_km", "tropo.window_h"})   # update() adds them
        self.assertEqual(len(doc["values"][0]), doc["grid"]["rows"] * doc["grid"]["cols"])


if __name__ == "__main__":
    unittest.main()
