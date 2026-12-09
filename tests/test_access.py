import base64
import io
import json
import tempfile
import unittest
from pathlib import Path

from meshinsight.alerts import Push, active_alerts, alert_snapshot
from meshinsight.api import APIError, MCP_PATH, PUBLIC_ORIGIN, Snapshot, openapi, section_data
from meshinsight.mcp import serve_stdio
from meshinsight.render import render, render_api, theme_css


def report():
    return {
        "meta": {"generated": 1000, "last_reception": 1000, "computed_at": 1001, "window_h": 24, "version": "test",
                 "region": {"name": "Brussels"}, "counts": {"observations": 100}},
        "score": {"value": 44},
        "nodes": [{"pk": "a1", "name": "Moris", "region": True, "status": "likely-down", "basis": "packets", "importance": 1},
                  {"pk": "b2", "name": "Nord", "region": False, "status": "up"}],
        "observers": [{"id": "test:radio", "name": "Moniteur", "region": True}],
    }


class TestPublishedAccess(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = self.directory / "report.json"
        self.path.write_text(json.dumps(report()), encoding="utf-8")
        self.snapshot = Snapshot(self.path)

    def test_api_filters_details_and_refresh(self):
        self.assertIn("/api/v1/nodes/{id}", openapi()["paths"])
        first = section_data(self.snapshot, "nodes", {"limit": 1})["data"]
        self.assertEqual(first["items"][0]["pk"], "a1")
        self.assertEqual(first["next_offset"], 1)
        self.assertEqual(section_data(self.snapshot, "nodes", {"q": "mOR", "region": True,
                         "status": "likely-down"})["data"]["total"], 1)
        self.assertEqual(section_data(self.snapshot, "observers", key="test:radio")["data"]["name"], "Moniteur")
        with self.assertRaises(APIError):
            section_data(self.snapshot, "nodes", {"limit": 0})
        with self.assertRaises(APIError):
            section_data(self.snapshot, "nodes", {"region": "yes"})
        next_path = self.path.with_suffix(".new")
        updated = report()
        updated["score"]["value"] = 92
        next_path.write_text(json.dumps(updated), encoding="utf-8")
        next_path.replace(self.path)
        self.assertEqual(section_data(self.snapshot, "score")["data"]["value"], 92)

    def test_mcp_handshake_tools_resource_and_errors(self):
        req = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {"id": 3, "method": "tools/call", "params": {"name": "list_mesh_items",
                "arguments": {"section": "nodes", "region": True, "limit": 1}}},
            {"id": 4, "method": "resources/read", "params": {"uri": "brumesh://report/score"}},
            {"id": 5, "method": "tools/call", "params": {"name": "get_mesh_item",
                "arguments": {"section": "nodes", "id": "missing"}}},
        ]
        lines = "\n".join(json.dumps({"jsonrpc": "2.0", **r}) for r in req)
        output = io.StringIO()
        serve_stdio(self.snapshot, io.StringIO(lines + "\n{"), output)
        replies = [json.loads(x) for x in output.getvalue().splitlines()]
        self.assertEqual([x["id"] for x in replies], [1, 2, 3, 4, 5, None])
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(len(replies[1]["result"]["tools"]), 8)
        self.assertEqual(replies[2]["result"]["structuredContent"]["data"]["items"][0]["pk"], "a1")
        self.assertEqual(json.loads(replies[3]["result"]["contents"][0]["text"])["data"]["value"], 44)
        self.assertTrue(replies[4]["result"]["isError"])
        self.assertEqual(replies[5]["error"]["code"], -32700)

    def test_render_languages_and_atomic_placeholders(self):
        value = report()
        value["meta"]["sources"] = []
        value["meta"]["region"]["name"] = "Example __DATA__ <script>"
        for lang, tab, target, api_path, mcp_label in (
            ("fr", "Vue d’ensemble", "index.en.html", "api.html", "Installer le MCP"),
            ("en", "Overview", "index.html", "api.en.html", "Install MCP"),
        ):
            path = self.directory / f"{lang}.html"
            render(value, path, lang)
            page = path.read_text(encoding="utf-8")
            self.assertIn(f'<html lang="{lang}">', page)
            self.assertIn(f'>{tab}</button>', page)
            self.assertIn(f'href="{target}"', page)
            self.assertIn(f'href="{api_path}">API</a>', page)
            self.assertIn(f'href="{api_path}#mcp">{mcp_label}</a>', page)
            self.assertIn('rel="manifest"', page)
            self.assertIn('rel="icon" type="image/svg+xml"', page)
            self.assertIn("Example __DATA__ &lt;script&gt;", page)

    def test_api_reference_uses_openapi_paths_and_published_origin(self):
        english = render_api("en")
        french = render_api("fr", PUBLIC_ORIGIN)
        published = openapi(PUBLIC_ORIGIN)
        self.assertEqual(openapi()["servers"], [{"url": "/"}])
        self.assertEqual(published["servers"], [{"url": PUBLIC_ORIGIN}])
        for path, methods in published["paths"].items():
            self.assertIn(f'data-endpoint="{path}"', english)
            self.assertIn(f'data-endpoint="{PUBLIC_ORIGIN}{path}"', french)
            self.assertIn("application/json", methods["get"]["responses"]["200"]["content"])
        self.assertIn(f'value="{PUBLIC_ORIGIN}{MCP_PATH}"', french)
        self.assertIn('href="openapi.json"', french)
        self.assertIn("Ajouter à Claude", french)
        self.assertIn("Copier le prompt", french)
        self.assertIn("Set up in ChatGPT", english)
        self.assertNotRegex(french, r"__[A-Z_]+__")

    def test_national_dashboard_links_to_scans_and_its_canonical_address(self):
        value = report()
        value["meta"]["sources"] = []
        value["meta"]["region"].update(code="be", name="Belgium", name_fr="Belgique", brand="Mesh Belgique")
        for lang, suffix, page_name, label in (("fr", "", "scan.html", "Scan de rue"),
                                                ("en", "en", "scan.en.html", "Street scan")):
            path = self.directory / f"{lang}.html"
            render(value, path, lang)
            page = path.read_text(encoding="utf-8")
            self.assertIn(f'<link rel="canonical" href="https://mesh.arborisis.com/{suffix}">', page)
            self.assertIn(f'<a href="{page_name}">{label}</a>', page)

    def test_theme_embeds_the_font_and_night_radio_palette(self):
        css = theme_css()
        self.assertIn('font-family: Geologica;', css)
        self.assertIn('data:font/woff2;base64,d09GMg', css)
        self.assertNotIn('__GEOLOGICA__', css)
        self.assertIn('--page: #17141f;', css)
        self.assertIn('--accent: #ffb25c;', css)

    def test_api_reference_is_fully_translated(self):
        messages = json.loads((Path(__file__).parent.parent / "meshinsight" / "web" / "api.fr.json").read_text(encoding="utf-8"))
        missing = set()
        for methods in openapi()["paths"].values():
            for op in methods.values():
                texts = [op.get("summary"), op.get("description"), *(p.get("description") for p in op.get("parameters", []))]
                missing |= {t for t in texts if t and t not in messages}
        self.assertEqual(sorted(missing), [], "add these to web/api.fr.json")

    def test_alert_transitions_and_expired_subscription(self):
        state = alert_snapshot(report())
        self.assertEqual(len(active_alerts(state, 1100)), 2)
        self.assertEqual(active_alerts(state, 9000)[0]["id"], "stale")
        key = base64.urlsafe_b64encode(b"\x04" + bytes(64)).decode().rstrip("=")
        token = base64.urlsafe_b64encode(bytes(16)).decode().rstrip("=")
        value = {"endpoint": "https://fcm.googleapis.com/fcm/send/example", "keys": {"p256dh": key, "auth": token}}
        sent = []
        def send(sub, payload):
            sent.append(payload)
            return "sent" if len(sent) == 1 else "expired"
        push = Push(self.directory / "push.db", "https://mesh.example.org", key, send)
        self.assertEqual(push.origins, {"https://mesh.example.org"})
        push.change(value, self.snapshot)
        push.publish(report(), 1100)
        push.publish(report(), 1100)
        self.assertEqual(len(sent), 1)
        push.publish(report(), 9000)
        push.publish(report(), 1100)
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0]["lang"], "fr")
        with self.assertRaises(APIError):
            push.change({**value, "endpoint": "https://localhost/push"}, self.snapshot)
        aliases = {"https://mesh.example.org", "https://brumesh.example.org"}
        self.assertEqual(Push(self.directory / "push.db", aliases, key, send).origins, aliases)
        with self.assertRaises(ValueError):
            Push(self.directory / "push.db", aliases | {"https://brumesh.example.org/index.html"}, key, send)
