"""What AI agents read to find the API, the MCP server and the skill (discovery.py), served as production serves it."""
import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from deploy.doks import runtime
from meshinsight import __version__, discovery
from meshinsight.api import MCP_PATH, OPENAPI_PATH, PUBLIC_ORIGIN, openapi
from meshinsight.mcp import TOOLS
from tests.test_pages import ServedCase


class TestDiscovery(ServedCase):
    def read(self, path):
        status, headers, body = self.ask(path)
        self.assertEqual(status, 200, path)
        return headers, json.loads(body)

    def addresses(self, value):
        """Every address of this site a document names."""
        return set(re.findall(re.escape(PUBLIC_ORIGIN) + r'(/[^"\s`|]*)', json.dumps(value)))

    def test_each_document_is_served_with_its_type_for_any_page_to_read(self):
        types = {discovery.API_CATALOG: "application/linkset+json", discovery.AI_CATALOG: "application/ai-catalog+json",
                 discovery.CARD: "application/mcp-server-card+json", discovery.SKILLS + "/index.json": "application/json"}
        self.assertEqual(set(types), {path for path in discovery.documents() if not path.endswith(".md")})
        for path, kind in types.items():
            with self.subTest(path):
                headers, _ = self.read(path)
                self.assertEqual(headers["Content-Type"].split(";")[0], kind)
                self.assertEqual((headers["Access-Control-Allow-Origin"], headers["Cache-Control"]), ("*", "public, max-age=3600"))
                status, head, body = self.ask(path, "HEAD")
                self.assertEqual((status, head["Content-Length"], body), (200, headers["Content-Length"], ""))
                status, again, _ = self.ask(path, If_None_Match=headers["ETag"])
                self.assertEqual((status, again["Access-Control-Allow-Origin"]), (304, "*"))
                status, allowed, _ = self.ask(path, "OPTIONS", Origin="https://agent.example")
                self.assertEqual((status, allowed["Access-Control-Allow-Headers"]), (204, "Content-Type, If-None-Match"))
        self.assertIn('rel="api-catalog"', self.ask(discovery.API_CATALOG, "HEAD")[1]["Link"])      # RFC 9727, section 2

    def test_every_address_they_name_answers(self):
        named = self.addresses([self.read(path)[1] for path in (discovery.API_CATALOG, discovery.AI_CATALOG, discovery.CARD)])
        named |= set(re.findall(r"<([^>]+)>", discovery.LINK))
        self.assertLessEqual({MCP_PATH, OPENAPI_PATH, "/healthz", "/api.html", discovery.CARD, "/api/v1"}, named)
        for path in named - {"/healthz"}:       # which needs a whole report (test_resilience.py)
            with self.subTest(path):
                self.assertEqual(self.ask(path)[0], 405 if path == MCP_PATH else 200)      # the MCP endpoint takes POST only

    def test_the_catalogs_hold_what_their_formats_ask(self):
        linkset = self.read(discovery.API_CATALOG)[1]
        self.assertEqual(list(linkset), ["linkset"])
        for api in linkset["linkset"]:
            self.assertTrue(all(isinstance(api[rel], list) and api[rel][0]["href"] for rel in ("service-desc", "service-doc", "status")))
        entries = self.read(discovery.AI_CATALOG)[1]["entries"]
        self.assertEqual(len({entry["identifier"] for entry in entries}), 3)
        for entry in entries:
            self.assertRegex(entry["identifier"], r"^urn:air:bemeshlink\.app:[a-z0-9./-]+:[a-z]+$")
            self.assertTrue(entry["type"] and entry["displayName"] and "data" not in entry and 2 <= len(entry["representativeQueries"]) <= 5)
        self.assertIn(PUBLIC_ORIGIN + discovery.CARD, [entry["url"] for entry in entries])
        card = self.read(discovery.CARD)[1]
        self.assertRegex(card["name"], r"^[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+$")
        self.assertLessEqual(len(card["description"]), 100)
        self.assertEqual((card["version"], card["remotes"][0]["type"], card["remotes"][0]["url"]), (__version__, "streamable-http", PUBLIC_ORIGIN + MCP_PATH))

    def test_the_skill_is_the_one_its_digest_names_and_speaks_of_what_exists(self):
        index = self.read(discovery.SKILLS + "/index.json")[1]
        self.assertEqual(index["$schema"], "https://schemas.agentskills.io/discovery/0.2.0/schema.json")
        for skill in index["skills"]:
            status, headers, text = self.ask(skill["url"])
            self.assertEqual((status, headers["Content-Type"]), (200, "text/markdown; charset=utf-8"))
            self.assertEqual(skill["digest"], "sha256:" + hashlib.sha256(text.encode()).hexdigest())
            self.assertIn(f"/{skill['name']}/SKILL.md", skill["url"])
            self.assertRegex(skill["name"], r"^(?=.{1,64}$)[a-z0-9]+(-[a-z0-9]+)*$")
            self.assertLessEqual(len(skill["description"]), 1024)
            self.assertNotRegex(skill["description"], ": | #")      # plain YAML
            self.assertTrue(text.startswith(f"---\nname: {skill['name']}\ndescription: {skill['description']}\n"))
            self.assertLessEqual(set(re.findall(r"\| `(\w+)` \|", text)), set(TOOLS))
            self.assertIn("`measurable: false`", text)      # or an agent calls down what the site calls rarely heard
            routes = {re.sub(r"\{.*?\}", "{id}", path) for path in openapi()["paths"]} | {OPENAPI_PATH, MCP_PATH, "/api/v1"}
            for path in re.findall(r"/api/v1[^`?]*", text):
                self.assertIn(re.sub(r"\{.*?\}", "{id}", path), routes)

    def test_production_routes_them_and_points_to_them(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.multiple(runtime, GENERATED=Path(folder), CONFIG=None):
            runtime.caddy(tunnel=True)
            caddyfile, robots = ((Path(folder) / name).read_text(encoding="utf-8") for name in ("Caddyfile", "robots.txt"))
        site = caddyfile.partition("http://bemeshlink.app:8780 {")[2]
        routed = re.search(r"@discovery path (.+)", site)[1].split()
        self.assertEqual(set(routed), set(discovery.documents()))
        self.assertLess(site.index("handle @discovery"), site.index("import mesh-dashboard"))     # whose @api takes /api/v1/*
        self.assertIn(f"@home path / /nl /en\n    header @home Link `{discovery.LINK}`", site)
        self.assertRegex(robots, r"(?m)^User-agent: \*\nContent-Signal: search=yes, ai-input=yes, ai-train=no\n")
        self.assertIn(f"\nAgentmap: {PUBLIC_ORIGIN}{discovery.AI_CATALOG}\n", robots)


class TestElsewhere(ServedCase):
    def setUp(self):
        with mock.patch("tests.test_pages.ORIGIN", "https://mesh.example"):
            super().setUp()

    def test_a_site_at_another_address_does_not_send_agents_to_ours(self):
        for path in discovery.documents():
            self.assertEqual(self.ask(path)[0], 404, path)


del ServedCase      # its own module runs it


if __name__ == "__main__":
    unittest.main()
