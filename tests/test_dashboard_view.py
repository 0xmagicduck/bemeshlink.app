"""The dashboard's slim view of the report (render.dashboard_view): it keeps what the React app (frontend/src) reads and drops the rest."""
import contextlib
import copy
import html
import io
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests import nokey  # noqa: F401
from meshinsight.cli import main
from meshinsight.render import FIRST_SECTIONS, KEY, MAP_ASSETS, SECTION_TRIM, SHOWN, UNREAD, WEB, dashboard_view, pack, render, split_view
from tests.test_i18n import dashboard_sources


def synthetic_report():
    pk = lambda i: f"{i:064x}"
    return {
        "meta": {"generated": 1.0},
        "nodes": [{"pk": pk(i), "name": f"n{i}", "status": "up", "spark": [1, 2], "days7": [1.0] * 7,
                   "adverts_seen": 3, "own_tx_24h": 1, "sig_bad": 0, "known7_h": 1.0,
                   "location_estimate": {"lat": 50.8}} for i in range(3)],
        "edges": [{"a": pk(0), "b": pk(1), "w": 2.0, "live": True, "source": "measured",
                   "prediction_source": "predicted", "last_h": 0.5}],
        "delivery": {"method": "conditional",
                     "links": [{"tx": pk(i), "rx": pk(i + 1), "attempts": 9, "pdr": 0.5, "ci95": [0.2, 0.8],
                                "source": "measured"} for i in range(SHOWN + 50)],
                     "emitters": [{"tx": pk(i), "pdr": 0.5, "receivers": 3, "redundancy_receivers": 2}
                                  for i in range(SHOWN + 50)],
                     "paths": [{"nodes": [pk(0), pk(1)], "p": 0.4}]},
        "airtime_accounting": {"floods": 4, "total_s": 1.5,
                               "repeaters": [{"pk": pk(i), "subband": "g3", "duty_1h": 0.01, "duty_window": 0.02}
                                             for i in range(SHOWN + 1)]},
        "link_margins": {"threshold_db": -7.5, "links": [{"tx": pk(0), "rx": pk(1), "median_db": 3.0}] * (SHOWN + 1)},
        "evidence_layers": {"declared": {"nodes": [{"pk": pk(0)}]}, "measured": {"cells": {"rows": [[1, 2]]}}},
        "summary": {"level": "ok"},
    }


class DashboardViewTest(unittest.TestCase):
    def test_keeps_read_fields_and_drops_the_rest(self):
        report = synthetic_report()
        before = copy.deepcopy(report)
        view = dashboard_view(report)
        self.assertEqual(report, before)  # report.json stays whole
        self.assertEqual(view, dashboard_view(view))
        self.assertEqual(view["meta"], report["meta"])
        self.assertEqual(view["summary"], report["summary"])
        self.assertEqual(view["nodes"], [{"pk": n["pk"], "name": n["name"], "status": "up", "spark": [1, 2]}
                                         for n in report["nodes"]])
        self.assertEqual(view["edges"], [{"a": report["edges"][0]["a"], "b": report["edges"][0]["b"], "w": 2.0,
                                          "live": True, "source": "measured"}])
        delivery = view["delivery"]
        self.assertNotIn("paths", delivery)
        self.assertEqual(delivery["method"], "conditional")
        self.assertEqual(delivery["links"], report["delivery"]["links"][:SHOWN])  # same head, same order
        self.assertEqual(delivery["emitters"], report["delivery"]["emitters"][:SHOWN])
        self.assertEqual(view["airtime_accounting"]["repeaters"], report["airtime_accounting"]["repeaters"][:SHOWN])
        self.assertEqual(view["airtime_accounting"]["floods"], 4)
        self.assertEqual(len(view["link_margins"]["links"]), SHOWN)
        self.assertEqual(view["link_margins"]["threshold_db"], -7.5)
        self.assertEqual(view["evidence_layers"], {"measured": {"cells": {"rows": [[1, 2]]}}})

    def test_missing_sections_stay_missing(self):
        self.assertEqual(dashboard_view({"meta": {"generated": 1.0}}), {"meta": {"generated": 1.0}})

    def test_dashboard_script_reads_no_dropped_field(self):
        js = dashboard_sources()
        dropped = [name for names in UNREAD.values() for name in names]
        dropped += [name for _, names in SECTION_TRIM.values() for name in names]
        for name in dropped:
            self.assertIsNone(re.search(r"\.\s*" + name + r"\b", js), name)

UNPACK_JS = """
import { decode, unpack } from %s;
import { readFileSync } from "node:fs";
const { packed, first, late, parts } = JSON.parse(readFileSync(0, "utf8"));
console.log(JSON.stringify([unpack(packed), unpack(first), decode(late, first["~"]), decode(parts, first["~"]), unpack({ meta: { generated: 1 } })]));
"""


class PackTest(unittest.TestCase):
    def unpack(self, view):
        """What the page rebuilds from the packed view: (whole document, first part, late part)."""
        if not shutil.which("node"):
            self.skipTest("needs Node.js")
        packed = pack(view)
        first, late, parts = split_view(packed)
        module = json.dumps((WEB.parents[1] / "frontend" / "src" / "lib" / "logic" / "pack.js").as_uri())
        out = subprocess.run(["node", "--input-type=module", "-e", UNPACK_JS % module], text=True, capture_output=True, check=True,
                             input=json.dumps({"packed": packed, "first": first, "late": late, "parts": parts}))
        whole, first, late, parts, plain = json.loads(out.stdout)
        self.assertEqual(plain, {"meta": {"generated": 1}})   # a plain dashboard.json still reads
        return whole, first, late, parts

    def test_the_page_rebuilds_exactly_what_was_packed(self):
        view = dashboard_view(synthetic_report())
        k = view["nodes"][0]["pk"]
        view["odd"] = {"strings": ["~", "~~", "~0", "~name", ""], "empty": [[], {}, None, False, 0, -1.5e-7],
                       k: {k: k}, "~": "a field named like the mark", "once": "f" * 64, "upper": "A" * 64,
                       "ragged": [{"a": 1}, {"b": None}, {"a": "~", "b": k}, {"~": [k]}, {"c": [{"d": k}] * 5}],
                       "mixed": [{"a": 1}, 2, {"a": 3}, {"a": 4}, None], "hollow": [{}, {}, {}, {}], "pair": ({"a": 1}, {"a": 2})}
        whole, first, late, parts = self.unpack(view)
        self.assertEqual(whole, json.loads(json.dumps(view)))
        self.assertEqual(set(first), set(view) & set(FIRST_SECTIONS))
        for part in ({name: section for sections in parts.values() for name, section in sections.items()},):
            self.assertEqual({**first, **late, **{k: {**{**first, **late}[k], **v} for k, v in part.items()}}, whole)

    def test_the_heavy_parts_of_a_first_section_come_late_and_meet_again(self):
        view = {"meta": {}, "coverage": {"inside": {"people_50": 0.4}, "field": {"cells": [1]}, "main": [2], "grid": 3},
                "planner": {"terrain": 4, "ok": True}}
        _whole, first, late, parts = self.unpack(view)
        self.assertEqual(first["coverage"], {"inside": {"people_50": 0.4}})
        self.assertEqual(late, {"coverage": {"main": [2]}, "planner": {"ok": True}})
        self.assertEqual(parts, {"grid": {"coverage": {"grid": 3}}, "reach": {"coverage": {"field": {"cells": [1]}}, "planner": {"terrain": 4}}})
        self.assertIsNone(split_view(pack({"coverage": None}))[0]["view"]["coverage"])

    def test_a_key_is_written_once(self):
        text = json.dumps(pack(dashboard_view(synthetic_report())))
        found = KEY.findall(text)
        self.assertEqual(len(found), len(set(found)))


class PageOrderTest(unittest.TestCase):
    def test_the_first_screen_comes_before_what_would_hold_it_back(self):
        """First paint, then the data and the app it starts on; method and the other sections after it."""
        marks = ('class="first-paint"', '<script id="report" ', '<script async src="vendor/app-en-1.', '<template id="method-text">', '<script id="report-late" ', 'src="vendor/fonts-1.')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.html"
            render({**synthetic_report(), "meta": {"generated": 1.0, "window_h": 24, "region": {"name": "Belgium"}, "sources": []}}, path, "en")
            page = path.read_text(encoding="utf-8")
            for name in re.findall(r'"(vendor/[a-z-]+-1\.[0-9a-f]{12}\.js)"', page):
                self.assertTrue((Path(directory) / name).is_file(), name)
            assets = json.loads(html.unescape(re.search(r'data-map-assets="([^"]+)"', page)[1]))
            self.assertRegex(assets["depth"], r"^vendor/depth-1\.[0-9a-f]{12}\.js$")
            self.assertRegex((Path(directory) / assets["depth"]).read_text(encoding="utf-8"), r"^var DEPTH\b")   # a classic script: also from file://
            self.assertEqual({**assets, **MAP_ASSETS}, assets)
            self.assertNotIn("models", assets)      # the owners' scans: asked for only where this site has some
            render({**synthetic_report(), "meta": {"generated": 1.0, "window_h": 24, "region": {"name": "Belgium", "scans": True}, "sources": []}}, path, "en")
            scans = json.loads(html.unescape(re.search(r'data-map-assets="([^"]+)"', path.read_text(encoding="utf-8"))[1]))
            self.assertEqual(scans, {**assets, "models": "api/v1/repeaters/models"})
        places = [page.find(mark) for mark in marks]
        self.assertNotIn(-1, places)
        self.assertEqual(places, sorted(places))
        self.assertLess(places[0], 150_000)   # the state of the network within the first seconds of a slow link
        first, late = (json.loads(re.search(rf'<script id="{name}" type="application/json">(.*?)</script>', page, re.S)[1])
                       for name in ("report", "report-late"))
        self.assertTrue(first["late"])
        self.assertIn("nodes", first["view"])
        self.assertIn("delivery", late)

    def test_a_config_that_is_not_there_stops_the_command(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit):
            main(["--config", f"{directory}/confg.json", "--db", f"{directory}/mesh.db", "status"])
        self.assertIn("confg.json", said.getvalue())

    def test_the_licences_of_what_the_page_holds_are_published(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            main(["--quiet", "--db", f"{directory}/mesh.db", "analyze", "--out", directory])
            vendor, page = Path(directory) / "vendor", (Path(directory) / "privacy.html").read_text(encoding="utf-8")
            notices = (vendor / "licenses.txt").read_text(encoding="utf-8")
            for package in ("react", "@radix-ui/react-dialog", "@tanstack/table-core", "lucide-react"):      # the build lists them all (vite.config.ts)
                self.assertRegex(notices, rf"(?m)^## {package} - ")
            for name in ("three", "maplibre", "pmtiles", "esptool-js"):
                self.assertTrue((vendor / f"{name}-LICENSE.txt").is_file(), name)
        self.assertIn('href="vendor/licenses.txt"', page)
        self.assertNotIn("Modal", page)
        self.assertIn("Kontur Population", page)

    def test_the_3d_map_looks_for_scans_only_where_both_settings_are_on(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            folder = Path(directory)
            for repeaters, asked in (({}, False), ({"scans": True}, False), ({"enabled": True, "scans": True}, True)):
                (folder / "config.json").write_text(json.dumps({"repeaters": repeaters}), encoding="utf-8")
                main(["--config", str(folder / "config.json"), "--quiet", "--db", str(folder / "mesh.db"), "analyze", "--out", str(folder)])
                self.assertIs(json.loads((folder / "report.json").read_text(encoding="utf-8"))["meta"]["region"]["scans"], asked)
                self.assertEqual("api/v1/repeaters/models" in (folder / "index.html").read_text(encoding="utf-8"), asked)


if __name__ == "__main__":
    unittest.main()
