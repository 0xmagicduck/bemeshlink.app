import base64
import http.client
import io
import json
import re
import socket
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from tests import nokey  # noqa: F401
from meshinsight.alerts import Push, active_alerts, alert_snapshot, failing_repeaters, watch_message
from meshinsight.api import APIError, MCP_PATH, PUBLIC_ORIGIN, RateLimiter, Snapshot, openapi, section_data, serve
from meshinsight.mcp import MAX_RESULT_BYTES, serve_stdio
from meshinsight.render import WEB, render, render_404, render_api, theme_css


def report():
    return {
        "meta": {"generated": 1000, "last_reception": 1000, "computed_at": 1001, "window_h": 24, "version": "test",
                 "region": {"name": "Brussels"}, "counts": {"observations": 100}},
        "score": {"value": 44},
        "nodes": [{"pk": "a1", "name": "Moris", "region": True, "status": "likely-down", "basis": "packets", "importance": 1},
                  {"pk": "b2", "name": "Nord", "region": False, "status": "up"}],
        "observers": [{"id": "test:radio", "name": "Moniteur", "region": True}],
    }



def json_script(page, element_id):
    """The JSON a page embeds in <script id=element_id type="application/json">."""
    return json.loads(re.search(rf'<script id="{element_id}" type="application/json">(.*?)</script>', page, re.S)[1])


def app_of(path):
    """(translations, code) of the script a page loads from vendor/."""
    script = re.search(r'<script async src="(vendor/app-[^"]+)"', path.read_text(encoding="utf-8"))[1]
    text = (path.parent / script).read_text(encoding="utf-8").removeprefix("globalThis.TRANSLATIONS=")
    messages, end = json.JSONDecoder().raw_decode(text)
    return messages, text[end:]


def shell_of(page):
    return json_script(page, "shell")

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
        self.assertIn("/api/v1/bemesh", openapi()["paths"])   # report["bemesh"] was missing from the API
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
        self.assertEqual(len(replies[1]["result"]["tools"]), 9)
        for tool in replies[1]["result"]["tools"]:
            self.assertEqual(tool["annotations"], {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False})
        sections = replies[1]["result"]["tools"][0]["inputSchema"]["properties"]["section"]["enum"]
        self.assertIn("score", sections)
        self.assertEqual([x for x in sections if x not in report()], [])      # an announced section answers
        self.assertEqual(replies[2]["result"]["structuredContent"]["data"]["items"][0]["pk"], "a1")
        self.assertEqual(json.loads(replies[3]["result"]["contents"][0]["text"])["data"]["value"], 44)
        self.assertTrue(replies[4]["result"]["isError"])
        self.assertEqual(replies[5]["error"]["code"], -32700)

    def run_stdio(self, req, snapshot=None):
        lines = "\n".join(r if isinstance(r, str) else json.dumps({"jsonrpc": "2.0", **r}) for r in req) + "\n"
        out = io.StringIO()
        serve_stdio(snapshot or self.snapshot, io.StringIO(lines), out)
        return [json.loads(x) for x in out.getvalue().splitlines()]

    INIT = {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}}

    def test_mcp_prompts_logging_and_instructions(self):
        replies = self.run_stdio([self.INIT,
            {"id": 2, "method": "prompts/list"},
            {"id": 3, "method": "prompts/get", "params": {"name": "diagnose_repeater", "arguments": {"repeater": "Moris"}}},
            {"id": 4, "method": "prompts/get", "params": {"name": "diagnose_repeater", "arguments": {}}},
            {"id": 5, "method": "prompts/get", "params": {"name": "nope", "arguments": {}}},
            {"id": 6, "method": "prompts/get", "params": {"name": "check_reach_here", "arguments": {"lat": "50.8", "lon": "4.3"}}},
            {"id": 7, "method": "logging/setLevel", "params": {"level": "info"}},
            {"id": 8, "method": "logging/setLevel", "params": {"level": "shout"}},
        ])
        hello = replies[0]["result"]
        self.assertIn("Brussels", hello["instructions"])
        self.assertIn("get_mesh_section", hello["instructions"])
        self.assertIn("prompts", hello["capabilities"])
        self.assertIn("logging", hello["capabilities"])
        prompts = replies[1]["result"]["prompts"]
        self.assertEqual([p["name"] for p in prompts],
                         ["diagnose_mesh_health", "diagnose_repeater", "check_reach_here", "plan_new_repeater"])
        self.assertTrue(prompts[1]["arguments"][0]["required"])
        self.assertNotIn("{region}", " ".join(p["description"] for p in prompts))
        text = replies[2]["result"]["messages"][0]["content"]["text"]
        self.assertIn("'Moris'", text)
        self.assertIn("Brussels", text)
        self.assertIn("get_node_history", text)
        self.assertEqual(replies[3]["error"]["code"], -32602)
        self.assertEqual(replies[4]["error"]["code"], -32602)
        self.assertIn("device: not specified", replies[5]["result"]["messages"][0]["content"]["text"])
        self.assertEqual(replies[6]["result"], {})
        self.assertEqual(replies[7]["error"]["code"], -32602)

    def test_mcp_output_schema_cursors_and_coerced_arguments(self):
        replies = self.run_stdio([self.INIT,
            {"id": 2, "method": "tools/list"},
            {"id": 3, "method": "tools/call", "params": {"name": "list_mesh_items",
                "arguments": {"section": "nodes", "limit": 1.0, "region": "true"}}},
            {"id": 4, "method": "tools/call", "params": {"name": "list_mesh_items",
                "arguments": {"section": "nodes", "status": "sideways"}}},
            {"id": 5, "method": "tools/list", "params": {"cursor": "2"}},
            {"id": 6, "method": "tools/list", "params": {"cursor": "x"}},
            {"id": 7, "method": "tools/list", "params": {"cursor": "999"}},
            {"id": 8, "method": "resources/list", "params": {"cursor": "0"}},
        ])
        for tool in replies[1]["result"]["tools"]:
            self.assertIn("data", tool["outputSchema"]["required"], tool["name"])
            self.assertTrue(tool["title"], tool["name"])
        data = replies[2]["result"]["structuredContent"]["data"]
        self.assertEqual((data["total"], data["items"][0]["pk"]), (1, "a1"))
        self.assertTrue(replies[3]["result"]["isError"])
        page = replies[4]["result"]["tools"]
        self.assertEqual(len(page), 7)
        self.assertNotIn("nextCursor", replies[4]["result"])
        self.assertEqual(replies[5]["error"]["code"], -32602)
        self.assertEqual(replies[6]["error"]["code"], -32602)
        self.assertIn("brumesh://report/score", [r["uri"] for r in replies[7]["result"]["resources"]])

    def test_mcp_blank_lines_batches_and_strict_json(self):
        batch = json.dumps([{"jsonrpc": "2.0", "id": 7, "method": "ping"},
                            {"jsonrpc": "2.0", "method": "notifications/initialized"},
                            {"jsonrpc": "2.0", "id": 8, "method": "tools/list"}])
        nan = '{"jsonrpc":"2.0","id":10,"method":"tools/call","params":{"name":"check_reach","arguments":{"lat":NaN,"lon":4.3}}}'
        replies = self.run_stdio([self.INIT, "", "   ", batch, nan, "[]", {"id": 9, "method": "ping"}])
        self.assertEqual(replies[0]["id"], 1)
        self.assertEqual([x["id"] for x in replies[1]], [7, 8])
        self.assertEqual(replies[2]["error"]["code"], -32700)
        self.assertEqual(replies[3]["error"]["code"], -32600)
        self.assertEqual(replies[4], {"jsonrpc": "2.0", "id": 9, "result": {}})

    def test_mcp_internal_error_keeps_stdio_alive(self):
        value = report()
        value["nodes"] = [{"name": "SansCle"}]
        self.path.write_text(json.dumps(value), encoding="utf-8")
        replies = self.run_stdio([self.INIT,
            {"id": 2, "method": "tools/call", "params": {"name": "list_mesh_items",
                "arguments": {"section": "nodes", "q": "zzz"}}},
            {"id": 3, "method": "ping"}], snapshot=Snapshot(self.path))
        self.assertEqual(replies[1]["error"]["code"], -32603)
        self.assertEqual(replies[2], {"jsonrpc": "2.0", "id": 3, "result": {}})

    def section(self, snapshot, **arguments):
        reply = self.run_stdio([self.INIT, {"id": 2, "method": "tools/call", "params": {
            "name": "get_mesh_section", "arguments": arguments}}], snapshot=snapshot)[1]["result"]
        self.assertLessEqual(len(reply["content"][0]["text"].encode()), MAX_RESULT_BYTES)
        return reply

    def test_mcp_long_sections_are_shortened_and_read_by_path(self):
        value = report()
        rows = [{"pk": f"{i:064x}", "row": list(range(11))} for i in range(3000)]
        value["score"] = {"value": 44, "blob": "x" * 2_000_000, "history": rows, "links": rows,
                          "nodes": {x["pk"]: x for x in rows}}
        self.path.write_text(json.dumps(value), encoding="utf-8")
        snapshot = Snapshot(self.path)
        got = self.section(snapshot, section="score")["structuredContent"]
        self.assertEqual(got["shortened"], {"blob": None, "history": 3000, "links": 3000, "nodes": 3000})
        self.assertEqual(got["data"]["value"], 44)
        self.assertIsNone(got["data"]["blob"])
        self.assertEqual(got["data"]["links"][0], rows[0])                       # a row keeps all its columns
        self.assertEqual(got["data"]["history"][-1], rows[-1])                   # a history keeps its end
        for path in ("links", "nodes"):
            seen, offset = [], 0
            while offset is not None:
                page = self.section(snapshot, section="score", path=path, offset=offset)["structuredContent"]["data"]
                seen += page["items"] if path == "links" else page["items"].values()
                offset = page["next_offset"]
            self.assertEqual(seen, rows)
        self.assertEqual(self.section(snapshot, section="score", path="links.7.row.10")["structuredContent"]["data"], 10)
        # offset 0 is the declared default: it changes nothing
        self.assertEqual(self.section(snapshot, section="score", offset=0)["structuredContent"], got)
        self.assertEqual(self.section(snapshot, section="score", path="value", offset=0)["structuredContent"]["data"], 44)
        for wrong in ({"path": "nope"}, {"path": "links.3000"}, {"path": "value.x"}, {"path": "blob"}, {"offset": 1},
                      {"path": "value", "offset": 1}):
            self.assertTrue(self.section(snapshot, section="score", **wrong)["isError"], wrong)
        reply = self.run_stdio([self.INIT, {"id": 2, "method": "resources/read",
                                            "params": {"uri": "brumesh://report/score"}}], snapshot=snapshot)[1]
        self.assertEqual(reply["error"]["code"], -32000)                         # a resource is read whole or refused

    def test_mcp_cut_lists_are_named_from_the_section(self):
        value, days = report(), [{"day": i, "text": "x" * 20} for i in range(3000)]
        value["score"] = {"a": {"history": {"rows": days}}, "b": [{"links": days}], "pad": days}
        self.path.write_text(json.dumps(value), encoding="utf-8")
        snapshot = Snapshot(self.path)
        for path, name in (("a", "a.history.rows"), ("a.history", "a.history.rows"), ("b", "b.*.links"), ("b.0", "b.0.links")):
            got = self.section(snapshot, section="score", path=path)["structuredContent"]
            self.assertEqual(got["shortened"], {name: 3000})
            page = self.section(snapshot, section="score", path=name.replace("*", "0"))["structuredContent"]["data"]
            self.assertEqual(page["total"], 3000)
        rows = self.section(snapshot, section="score", path="a.history")["structuredContent"]["data"]["rows"]
        self.assertEqual(rows[-1], days[-1])

    def test_mcp_pages_shrink_to_fit(self):
        value = report()
        value["nodes"] = [{**value["nodes"][0], "pk": f"{i:064x}", "note": "x" * 1000} for i in range(120)]
        self.path.write_text(json.dumps(value), encoding="utf-8")
        snapshot, seen, offset = Snapshot(self.path), [], 0
        while offset is not None:
            data = self.run_stdio([self.INIT, {"id": 2, "method": "tools/call", "params": {"name": "list_mesh_items",
                "arguments": {"section": "nodes", "limit": 200, "offset": offset}}}], snapshot=snapshot)[1]["result"][
                    "structuredContent"]["data"]
            self.assertLess(len(data["items"]), 41)
            seen += [x["pk"] for x in data["items"]]
            offset = data["next_offset"]
        self.assertEqual(sorted(seen), [x["pk"] for x in value["nodes"]])

    def test_rate_limiter_window(self):
        limiter = RateLimiter(2)
        self.assertEqual(limiter.allow("a", now=100.0), 0)
        self.assertEqual(limiter.allow("a", now=100.0), 0)
        self.assertEqual(limiter.allow("a", now=100.0), 60)
        self.assertEqual(limiter.allow("b", now=100.0), 0)
        self.assertEqual(limiter.allow("a", now=161.0), 0)
        with self.assertRaises(ValueError):
            RateLimiter(0)

    def test_mcp_http_negotiation_session_accept_and_rate_limit(self):
        def call(port, method, body=None, headers=None, path=MCP_PATH):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request(method, path,
                             body=None if body is None else body if isinstance(body, str) else json.dumps(body),
                             headers=headers or {})
                response = conn.getresponse()
                payload = response.read()
                return (response.status, {k.lower(): v for k, v in response.getheaders()},
                        json.loads(payload) if payload else None)
            finally:
                conn.close()

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        with patch.dict("os.environ", {"MESHINSIGHT_MCP_RATE_PER_MINUTE": "3"}):
            threading.Thread(target=serve, args=(Snapshot(self.path), "127.0.0.1", port), daemon=True).start()
            for _ in range(100):
                try:
                    status, _, _ = call(port, "GET", path="/api/v1")
                    break
                except OSError:
                    time.sleep(0.05)
            else:
                self.fail("API did not start")
            self.assertEqual(status, 200)
            json_headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
            status, headers, payload = call(port, "POST", {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                           "clientInfo": {"name": "test", "version": "0"}}},
                {**json_headers, "MCP-Protocol-Version": "2026-01-01"})
            self.assertEqual(status, 200)
            self.assertEqual(payload["result"]["protocolVersion"], "2024-11-05")
            self.assertTrue(headers.get("mcp-session-id"))
            self.assertEqual(headers.get("mcp-protocol-version"), "2024-11-05")
            status, _, _ = call(port, "POST", {"jsonrpc": "2.0", "id": 2, "method": "ping"},
                                {"Content-Type": "application/json", "Accept": "text/plain"})
            self.assertEqual(status, 406)
            status, headers, _ = call(port, "GET")
            self.assertEqual(status, 405)
            self.assertEqual(headers.get("allow"), "POST")
            ping = {"jsonrpc": "2.0", "id": 3, "method": "ping"}
            for _ in range(2):
                status, _, _ = call(port, "POST", ping, {**json_headers, "MCP-Protocol-Version": "2024-11-05"})
                self.assertEqual(status, 200)
            status, headers, payload = call(port, "POST", ping,
                                            {**json_headers, "MCP-Protocol-Version": "2024-11-05"})
            self.assertEqual(status, 429)
            self.assertTrue(headers.get("retry-after"))
            self.assertIn("Too many", payload["error"])

    def test_render_languages_and_atomic_placeholders(self):
        value = report()
        value["meta"]["sources"] = []
        value["meta"]["region"]["name"] = "Example __DATA__ <script>"
        for lang, overview, target, api_path in (
            ("fr", "Vue d’ensemble", "index.en.html", "api.html"),
            ("nl", "Overzicht", "index.html", "api.nl.html"),
            ("en", "Overview", "index.nl.html", "api.en.html"),
        ):
            path = self.directory / f"{lang}.html"
            render(value, path, lang)
            page = path.read_text(encoding="utf-8")
            shell = shell_of(page)
            self.assertIn(f'<html lang="{lang}"', page)
            self.assertEqual(shell["lang"], lang)
            self.assertEqual(app_of(path)[0].get("Overview", "Overview"), overview)
            self.assertIn(target, [link["href"] for link in shell["languages"]])
            self.assertEqual(shell["apiPage"], api_path)
            self.assertEqual(shell["region"], "Example __DATA__ <script>")
            self.assertIn('rel="manifest"', page)
            self.assertIn('rel="icon" type="image/svg+xml"', page)
            self.assertIn("Example __DATA__ &lt;script&gt;", page)
            self.assertNotIn("__SHELL__", page)

    def test_render_tokens_stay_out_of_the_app_script(self):
        # a token replaced inside the bundle copies its content into a JS string: the method text doubled the
        # page, and one backtick or ${ in it would have been a syntax error blanking the dashboard
        value = report()
        value["meta"]["sources"] = []
        template = (WEB / "app" / "index.html").read_text(encoding="utf-8")
        module = re.compile(r'<script type="module"[^>]*>(.*?)</script>', re.S)
        for lang, method_file in (("en", "method.en.html"), ("fr", "method.fr.html"), ("nl", "method.en.html")):
            heading = re.search(r"<h3>(.*?)</h3>", (WEB / method_file).read_text(encoding="utf-8"))[1]
            path = self.directory / f"method-{lang}.html"
            render(value, path, lang)
            page = path.read_text(encoding="utf-8")
            app = app_of(path)[1]
            self.assertIn(module.search(template)[1], app)
            self.assertNotIn(heading, app)
            method = re.search(r'<template id="method-text">(.*?)</template>', page, re.S)[1]
            self.assertIn(f"<h3>{heading}</h3>", method)

    def test_react_page_sizes_from_the_browser_root_not_the_legacy_14px(self):
        # theme.css pins html to 14px for the old pages; the React design is drawn in rem from 16px
        value = report()
        value["meta"]["sources"] = []
        path = self.directory / "root.html"
        render(value, path, "en")
        page = path.read_text(encoding="utf-8")
        self.assertIn("font: 14px", theme_css(font=False))
        self.assertRegex(page, r":root\{font-size:100%\}")

    def test_api_reference_uses_openapi_paths_and_published_origin(self):
        english = render_api("en")
        french = render_api("fr", PUBLIC_ORIGIN)
        published = openapi(PUBLIC_ORIGIN)
        self.assertEqual(openapi()["servers"], [{"url": "/"}])
        self.assertEqual(published["servers"], [{"url": PUBLIC_ORIGIN}])
        for path, methods in published["paths"].items():
            self.assertIn(f'data-endpoint="{path}"', english)
            self.assertIn(f'data-endpoint="{PUBLIC_ORIGIN}{path}"', french)
            self.assertIn("application/atom+xml" if path.endswith(".atom") else "application/json", methods["get"]["responses"]["200"]["content"])
        self.assertIn(f'value="{PUBLIC_ORIGIN}{MCP_PATH}"', french)
        self.assertIn('href="openapi.json"', french)
        self.assertIn("Ajouter à Claude", french)
        self.assertIn("Copier le prompt", french)
        self.assertIn("Set up in ChatGPT", english)
        self.assertNotRegex(french, r"__[A-Z_]+__")
        self.assertIn('<link rel="canonical" href="https://bemeshlink.app/api.html">', french)
        self.assertIn('<link rel="alternate" hreflang="en" href="https://bemeshlink.app/api.en.html">', french)
        self.assertNotIn('rel="canonical"', english)  # no published origin: a relative alternate only
        self.assertIn('<link rel="alternate" hreflang="fr" href="api.html">', english)
        self.assertIn('aria-label="FR – Français">FR</a>', english)

    def test_national_dashboard_links_to_the_networks_and_its_canonical_address(self):
        value = report()
        value["meta"]["sources"] = []
        value["meta"]["region"].update(code="be", name="Belgium", name_fr="Belgique", name_nl="België", brand="Mesh Belgique")
        for lang, suffix, label in (("fr", "", "Réseaux belges"), ("nl", "nl", "Belgische netwerken"), ("en", "en", "Belgian networks")):
            path = self.directory / f"{lang}.html"
            render(value, path, lang)
            page = path.read_text(encoding="utf-8")
            self.assertIn(f'<link rel="canonical" href="https://bemeshlink.app/{suffix}">', page)
            self.assertEqual({link["href"] for link in shell_of(page)["languages"]}, {"/", "/nl", "/en"} - {f"/{suffix}"})
            self.assertIn(f'<meta property="og:url" content="https://bemeshlink.app/{suffix}">', page)
            for code, path_suffix in (("fr", ""), ("nl", "nl"), ("en", "en"), ("x-default", "")):
                self.assertIn(f'<link rel="alternate" hreflang="{code}" href="https://bemeshlink.app/{path_suffix}">', page)
            self.assertEqual(shell_of(page)["networkLink"], {"href": "https://bemeshlink.app/", "label": label})
            if lang == "nl":
                self.assertIn("<title>MeshCore-kaart van België: repeaters en dekking live · Mesh Belgique</title>", page)
            # what a crawler reads without running the app: what the site is, and plain links to its pages
            first = page[page.index('class="first-paint"'):page.index('<script id="report"')]
            self.assertEqual(re.findall(r'<a href="([^"]+)"', first), [link["href"] for link in shell_of(page)["about"]])
            self.assertIn({"fr": "/rejoindre", "nl": "/meedoen", "en": "/join"}[lang], re.findall(r'<a href="([^"]+)"', first))
            self.assertIn({"fr": "https://status.bemeshlink.app/", "nl": "https://status.bemeshlink.app/nl", "en": "https://status.bemeshlink.app/en"}[lang], re.findall(r'<a href="([^"]+)"', first))
            self.assertIn("LoRa", first)
            named = re.findall(r'<script type="application/ld\+json">(.*?)</script>', page)
            self.assertEqual([json.loads(one) for one in named], [{"@context": "https://schema.org", "@type": "WebSite", "name": "Mesh Belgique",
                                                                   "alternateName": "bemeshlink.app", "url": "https://bemeshlink.app/"}] if lang == "fr" else [])

    def test_another_network_says_nothing_of_the_national_site(self):
        value = report()
        value["meta"]["sources"] = []
        path = self.directory / "other.html"
        render(value, path, "fr")
        page = path.read_text(encoding="utf-8")
        self.assertNotIn("about", shell_of(page))
        self.assertNotIn("ld+json", page)
        self.assertNotIn("Ce que montre ce site", page[:page.index('<script id="report"')])

    def test_not_found_page_is_self_contained_and_links_home(self):
        page = render_404("Mesh <Belgique>")
        for path in ("", "nl", "en"):
            self.assertIn(f'href="https://bemeshlink.app/{path}"', page)
        self.assertIn("Mesh &lt;Belgique&gt;", page)
        self.assertNotIn("<link rel=\"stylesheet\"", page)

    def test_theme_embeds_the_font_and_chirp_palette(self):
        css = theme_css()
        self.assertIn('font-family: Chirp;', css)
        self.assertIn('data:font/woff2;base64,d09GMg', css)
        self.assertNotIn('__ARCHIVO__', css)
        self.assertIn('--page: #16191b;', css)
        self.assertIn('--sun: #fdda24;', css)

    def test_api_reference_is_fully_translated(self):
        messages = json.loads((Path(__file__).parent.parent / "meshinsight" / "web" / "api.fr.json").read_text(encoding="utf-8"))
        missing = set()
        for methods in openapi()["paths"].values():
            for op in methods.values():
                texts = [op.get("summary"), op.get("description"), *(p.get("description") for p in op.get("parameters", []))]
                missing |= {t for t in texts if t and t not in messages}
        self.assertEqual(sorted(missing), [], "add these to web/api.fr.json")

    def test_alert_snapshot_reports_failing_and_repeater_states(self):
        value = report()
        value["nodes"][0]["gap_h"] = 5.25
        state = alert_snapshot(value)
        self.assertEqual([n["pk"] for n in failing_repeaters(value)], ["a1"])
        self.assertEqual(state["repeaters"], {"a1": ["likely-down", 5.25]})
        self.assertEqual(watch_message(value["nodes"][0], "fr"),
                         "Moris est probablement en panne (silence depuis 5,2 h).")
        self.assertEqual(watch_message({**value["nodes"][0], "status": "down", "gap_h": 0.05}, "en"),
                         "Moris is down (silent for 3 min).")
        self.assertEqual(watch_message(value["nodes"][0], "nl"),
                         "Moris is waarschijnlijk uitgevallen (stil sinds 5,2 h).")

    def test_an_area_whose_health_drops_raises_an_alert_on_the_regions_view(self):
        value = report()
        value["areas"] = {"be-wlx": {"name": "Luxembourg (province)", "name_fr": "Luxembourg (province)", "value": 41.0,
                                     "alert": {"baseline": 70.0, "threshold": 6.0}},
                          "be-wna": {"name": "Namur", "name_fr": "Namur", "value": None, "alert": None}}
        alerts = {a["id"]: a for a in alert_snapshot(value)["alerts"]}
        self.assertEqual(alerts["area:be-wlx"]["view"], "regions")
        self.assertEqual(alerts["area:be-wlx"]["fr"], "Santé en baisse · Luxembourg (province) : 41/100, habituellement 70.")
        self.assertNotIn("area:be-wna", alerts)

    NOW = time.time()      # Push.change reads the clock to tell a stale report

    def outages(self, *extra):
        """A report with key repeaters in every state an alert has to tell apart."""
        now = self.NOW
        def node(pk, status="down", importance=0.9, start=now - 3600, measurable=True):
            return {"pk": pk, "name": pk, "region": True, "status": status, "basis": "packets", "importance": importance,
                    "gap_h": 3.0, "measurable": measurable, "outage_start": start}
        value = report()
        value["meta"].update(generated=now, last_reception=now)
        value["score"]["value"] = 80
        value["nodes"] = [node("a1"), node("old", start=now - 3 * 86400), node("once", start=None),
                          node("rare", measurable=False), node("quiet", status="up"), node("minor", importance=0.2),
                          *(node(f"calm{i}", "up", 0.3, None) for i in range(20)), *(node(pk) for pk in extra)]
        return value

    def test_only_a_fresh_measured_outage_of_a_key_repeater_alerts_everyone(self):
        alerts = alert_snapshot(self.outages())["alerts"]
        self.assertEqual([a["id"] for a in alerts], ["down:a1"])
        self.assertEqual((alerts[0]["pk"], alerts[0]["nl"]), ("a1", "a1 is uitgevallen (stil sinds 3,0 h)."))

    def test_each_outage_is_told_once_whatever_the_others_do(self):
        """The list of repeaters down used to be one alert whose id changed with it: any repeater
        joining or leaving sent the whole list again."""
        subscription, key = self.subscription(lang="en")
        self.path.write_text(json.dumps(self.outages()), encoding="utf-8")
        sent = []
        push = Push(self.directory / "push.db", "https://mesh.example.org", key, lambda s, p: (sent.append(p), "sent")[1])
        push.change(subscription, Snapshot(self.path))
        now = self.NOW
        push.publish(self.outages("b2"), now)
        self.assertEqual([p["body"] for p in sent], ["b2 is down (silent for 3.0 h)."])   # a1 was down before
        push.publish(self.outages(), now)
        for status, start in (("uncertain", now - 3600), ("down", now - 3600), ("down", now - 2 * 86400), ("down", now - 60)):
            value = self.outages("b2")
            value["nodes"][-1].update(status=status, outage_start=start)
            push.publish(value, now)
        self.assertEqual(len(sent), 1)
        value["nodes"][-1]["status"] = "up"
        push.publish(value, now)
        push.publish(self.outages("b2"), now)                                             # a new outage
        self.assertEqual(len(sent), 2)

    def test_many_outages_at_once_make_one_short_notice(self):
        subscription, key = self.subscription(lang="fr", watch=["a5"])
        sent = []
        push = Push(self.directory / "push.db", "https://mesh.example.org", key, lambda s, p: (sent.append(p), "sent")[1])
        push.change(subscription, self.snapshot)
        push.publish(self.outages("a2", "a3", "a4", "a5"), self.NOW)
        mesh = [p["body"] for p in sent if p["tag"] == "mesh"]
        self.assertEqual(len(mesh), 1)
        self.assertEqual(mesh[0].split("\n")[3:], ["et 1 de plus"])
        self.assertEqual([p["node"] for p in sent if "node" in p], ["a5"])                # watched: its own notice only

    def test_a_falling_state_and_a_quiet_province_alert(self):
        value = self.outages()
        value["score"].update(now={"value": 61.5}, alert={"baseline": 88.0, "threshold": 4.0})
        value["traffic"] = {"areas": {"be-wlg": {"ratio": 0.2, "low": True}, "be-wna": {"ratio": 0.3, "low": True},
                                      "be-bru": {"ratio": 0.3, "low": False}, "be-wlx": {"ratio": None, "low": False}}}
        alerts = {a["id"]: a for a in alert_snapshot(value)["alerts"]}
        self.assertEqual(alerts["score-now"]["en"], "The state of the mesh is dropping: 61.5/100, usually 88.")
        # one id per province, so a second one going quiet does not tell the first again
        self.assertEqual({i for i in alerts if i.startswith("flow:")}, {"flow:be-wlg", "flow:be-wna"})
        self.assertEqual((alerts["flow:be-wlg"]["view"], alerts["flow:be-wlg"]["en"], alerts["flow:be-wlg"]["nl"]),
                         ("regions", "Traffic in Liège is at 20% of its usual level.", "Verkeer op 20% van het gewone niveau · Luik."))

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

    def subscription(self, **extra):
        key = base64.urlsafe_b64encode(b"\x04" + bytes(64)).decode().rstrip("=")
        token = base64.urlsafe_b64encode(bytes(16)).decode().rstrip("=")
        return {"endpoint": "https://fcm.googleapis.com/fcm/send/watch",
                "keys": {"p256dh": key, "auth": token}, **extra}, key

    def test_watch_validation_normalizes_and_keeps_stored_list(self):
        value, key = self.subscription(lang="en", watch=["b2", "a1", "b2"])
        push = Push(self.directory / "push.db", "https://mesh.example.org", key, lambda s, p: "sent")
        for bad in ("a1", ["zz"], ["a"], ["a1" * 65], [123], ["b2"] * 41, {"a1": True}):
            with self.assertRaises(APIError, msg=bad):
                push.change({**value, "watch": bad}, self.snapshot)
        push.change(value, self.snapshot)
        with closing(push.connect()) as db:
            row = db.execute("SELECT lang, watch FROM subscriptions").fetchone()
        self.assertEqual((row[0], json.loads(row[1])), ("en", ["a1", "b2"]))
        # an older page re-posts without "watch": the stored list survives, the language updates
        changed = {k: v for k, v in value.items() if k != "watch"}
        push.change({**changed, "lang": "fr"}, self.snapshot)
        with closing(push.connect()) as db:
            row = db.execute("SELECT lang, watch FROM subscriptions").fetchone()
        self.assertEqual((row[0], json.loads(row[1])), ("fr", ["a1", "b2"]))
        push.change({**changed, "lang": "nl"}, self.snapshot)
        with closing(push.connect()) as db:
            self.assertEqual(db.execute("SELECT lang FROM subscriptions").fetchone()[0], "nl")
        push.change({**value, "watch": []}, self.snapshot)
        with closing(push.connect()) as db:
            row = db.execute("SELECT watch FROM subscriptions").fetchone()
        self.assertEqual(json.loads(row[0]), [])
        # the same endpoint with other credentials leaves the stored subscription alone
        other_key = base64.urlsafe_b64encode(b"\x04" + bytes(63) + b"\x01").decode().rstrip("=")
        other = {**value, "keys": {"p256dh": other_key, "auth": value["keys"]["auth"]}, "watch": ["a1"]}
        push.change(other, self.snapshot)
        with closing(push.connect()) as db:
            rows = db.execute("SELECT credentials, watch FROM subscriptions").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(json.loads(rows[0][1]), [])

    def test_watch_notifies_each_new_outage_individually(self):
        value = report()
        value["nodes"][0]["gap_h"] = 5.25
        self.path.write_text(json.dumps(value), encoding="utf-8")
        subscription, key = self.subscription(lang="en", watch=["a1", "b2"])
        sent = []
        push = Push(self.directory / "push.db", "https://mesh.example.org", key,
                    lambda s, p: (sent.append(p), "sent")[1])
        push.change(subscription, Snapshot(self.path))
        push.publish(value, 1100)
        self.assertEqual(len(sent), 1)  # the ongoing outage counts as seen, like grouped alerts
        value["nodes"][0]["status"] = "up"
        push.publish(value, 1200)
        self.assertEqual(sent[1]["body"], "Moris is back up.")  # its recovery is still news
        value["nodes"][0].update(status="down", gap_h=2.5)
        push.publish(value, 1300)
        self.assertEqual(len(sent), 3)                       # a watched repeater is not told twice
        individual = sent[2]
        self.assertEqual((individual["title"], individual["view"], individual["node"], individual["lang"]),
                         ("Moris", "node", "a1", "en"))
        self.assertEqual(individual["body"], "Moris is down (silent for 2.5 h).")
        self.assertTrue(all("node" not in p or p["node"] == "a1" for p in sent))  # b2 stays up
        # an uncertain spell is neither a recovery nor a new outage: one notice each way
        for status in ("uncertain", "likely-down", "uncertain"):
            value["nodes"][0]["status"] = status
            push.publish(value, 1400)
        value["nodes"][0]["status"] = "up"
        push.publish(value, 1500)
        push.publish(value, 1600)
        watched = [p for p in sent[3:]]
        self.assertEqual([p["body"] for p in watched], ["Moris is back up."])
        self.assertEqual(watched[0]["tag"], individual["tag"])  # the recovery replaces the outage notice

    def test_watch_covers_repeaters_outside_the_region(self):
        value = report()
        value["nodes"][1].update(status="down", basis="packets", gap_h=3.0)
        self.path.write_text(json.dumps(value), encoding="utf-8")
        self.assertEqual(alert_snapshot(value)["repeaters"]["b2"], ["down", 3.0])
        self.assertNotIn("down:b2", [a["id"] for a in alert_snapshot(value)["alerts"]])  # mesh alerts stay regional
        self.assertEqual(set(alert_snapshot(value)["names"]), {n["pk"] for n in value["nodes"] if n.get("status") in ("likely-down", "down")
                                                                and n["pk"] in alert_snapshot(value)["repeaters"]})
        subscription, key = self.subscription(lang="fr", watch=["b2"])
        sent = []
        push = Push(self.directory / "push.db", "https://mesh.example.org", key,
                    lambda s, p: (sent.append(p), "sent")[1])
        push.change(subscription, Snapshot(self.path))
        value["nodes"][1]["status"] = "up"
        push.publish(value, 1100)
        self.assertEqual(sent[-1]["body"], "Nord est de nouveau en service.")
        value["nodes"][1]["status"] = "down"
        push.publish(value, 1200)
        self.assertEqual(sent[-1]["body"], "Nord est en panne (silence depuis 3,0 h).")

    def test_watch_expired_subscription_is_dropped(self):
        value = report()
        self.path.write_text(json.dumps(value), encoding="utf-8")
        subscription, key = self.subscription(watch=["a1"])
        sent = []
        def send(credentials, payload):
            sent.append(payload)
            return "expired" if "node" in payload else "sent"
        push = Push(self.directory / "push.db", "https://mesh.example.org", key, send)
        push.change(subscription, Snapshot(self.path))
        value["nodes"][0]["status"] = "up"
        push.publish(value, 1200)  # the recovery notice finds the subscription gone
        value["nodes"][0]["status"] = "down"
        push.publish(value, 1300)
        self.assertEqual([("node" in p) for p in sent], [False, True])
        with closing(push.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM subscriptions").fetchone()[0], 0)
        push.publish(value, 1400)
        self.assertEqual(len(sent), 2)

    def test_watch_migrates_subscriptions_without_the_column(self):
        import sqlite3
        path = self.directory / "legacy.db"
        db = sqlite3.connect(path)
        with db:
            db.execute("""CREATE TABLE subscriptions
                (endpoint TEXT PRIMARY KEY, credentials TEXT NOT NULL, lang TEXT NOT NULL, seen TEXT NOT NULL)""")
            db.execute("INSERT INTO subscriptions VALUES (?, ?, ?, ?)", ("e", '{"endpoint":"e"}', "fr", "[]"))
        db.close()
        push = Push(path, "https://mesh.example.org",
                    base64.urlsafe_b64encode(b"\x04" + bytes(64)).decode().rstrip("="), lambda s, p: "sent")
        with closing(push.connect()) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(subscriptions)")}
            row = db.execute("SELECT endpoint, lang, seen, watch FROM subscriptions").fetchone()
        self.assertIn("watch", columns)
        self.assertEqual((row[0], row[1], row[2], row[3]), ("e", "fr", "[]", "[]"))
        push.publish(report(), 1100)  # a legacy row publishes without watches

    def test_bbs_link_only_when_configured(self):
        value = report()
        value["meta"]["sources"] = []
        path = self.directory / "bbs.html"
        for url, shown in [(None, False), ("javascript:alert(1)", False), ("https://bbs.example.org/", True)]:
            if url:
                value["meta"]["region"]["bbs_url"] = url
            render(value, path, "fr")
            page = path.read_text(encoding="utf-8")
            links = shell_of(page)["links"]
            self.assertEqual({"href": "https://bbs.example.org/", "label": "BBS"} in links, shown, url)
            self.assertNotIn("javascript:", json.dumps(links))
