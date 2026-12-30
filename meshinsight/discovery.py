"""What an AI agent reads to find this site's API, MCP server and skill, before it knows any of them.

Four documents and the skill itself, for the national site only (their addresses are absolute): the API catalog
(RFC 9727), the AI Catalog (ARD), the MCP Server Card (SEP-2127) and the Agent Skills index (v0.2.0). They are built
from the constants of ``api.py`` and ``mcp.py``, so they cannot name a route or a protocol the server lacks. api.py
serves them; deploy/doks/runtime.py writes the Caddy routes, the home page's Link header and robots.txt from here.
"""
from __future__ import annotations

import hashlib
import json
import re

from . import __version__
from .api import MCP_PATH, OPENAPI_PATH, PREFIX, PUBLIC_ORIGIN
from .belgium import DOMAIN
from .mcp import PROTOCOLS, TOOLS
from .render import API_PAGES, WEB

API_CATALOG = "/.well-known/api-catalog"
AI_CATALOG = "/.well-known/ai-catalog.json"
SKILLS = "/.well-known/agent-skills"
CARD = f"{MCP_PATH}/server-card"
CARD_TYPE = "application/mcp-server-card+json"
MAX_AGE = "public, max-age=3600"
CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET",
        "Access-Control-Allow-Headers": "Content-Type, If-None-Match", "Access-Control-Expose-Headers": "ETag"}
# The home page's Link header (RFC 8288). ai-catalog is the AI Catalog draft's own relation, not registered yet.
LINK = ", ".join([f'<{API_CATALOG}>; rel="api-catalog"; type="application/linkset+json"',
                  f'<{AI_CATALOG}>; rel="ai-catalog"; type="application/ai-catalog+json"',
                  f'<{OPENAPI_PATH}>; rel="service-desc"; type="application/json"',
                  *(f'</{page}>; rel="service-doc"; type="text/html"; hreflang={lang}' for lang, page in API_PAGES.items())])
# https://contentsignals.org: agents may read the site to answer (ai-input), as the MCP server invites them to. No training:
# the report names nodes and places them, and a model that learned a node could not honour its owner's erasure.
ROBOTS = ("User-agent: *\nContent-Signal: search=yes, ai-input=yes, ai-train=no\nAllow: /\n"
          f"Sitemap: {PUBLIC_ORIGIN}/sitemap.xml\nAgentmap: {PUBLIC_ORIGIN}{AI_CATALOG}\n")


def _skills():
    """{name: (description, SKILL.md)} of web/skills/, the bytes as served: the index gives their digest."""
    found = {}
    for path in sorted((WEB / "skills").glob("*/SKILL.md")):
        body = path.read_bytes()
        found[path.parent.name] = re.search(r"^description: (.+)$", body.decode("utf-8"), re.M)[1], body
    return found


def _api_catalog():
    def api(path, description, kind):
        return {"anchor": PUBLIC_ORIGIN + path,
                "service-desc": [{"href": PUBLIC_ORIGIN + description, "type": kind}],
                "service-doc": [{"href": f"{PUBLIC_ORIGIN}/{page}", "type": "text/html", "hreflang": [lang]} for lang, page in API_PAGES.items()],
                "status": [{"href": f"{PUBLIC_ORIGIN}/healthz", "type": "application/json"}]}
    return {"linkset": [api(PREFIX, OPENAPI_PATH, "application/json"), api(MCP_PATH, CARD, CARD_TYPE)]}


def _server_card():
    return {"$schema": "https://static.modelcontextprotocol.io/schemas/v1/server-card.schema.json",
            "name": f"{'.'.join(reversed(DOMAIN.split('.')))}/bemeshlink", "version": __version__, "title": "BeMeshLink",
            "description": "Read-only health data of the Belgian MeshCore radio mesh: repeaters, links, outages and coverage.",
            "websiteUrl": f"{PUBLIC_ORIGIN}/{API_PAGES['en']}",
            "remotes": [{"type": "streamable-http", "url": PUBLIC_ORIGIN + MCP_PATH, "supportedProtocolVersions": list(PROTOCOLS)}]}


def _ai_catalog(skills):
    def entry(name, title, kind, path, description, queries, **more):
        return {"identifier": f"urn:air:{DOMAIN}:{name}", "displayName": title, "type": kind, "url": PUBLIC_ORIGIN + path,
                "description": description, "representativeQueries": queries, **more}
    return {"specVersion": "0.9",
            "host": {"displayName": "BeMeshLink", "identifier": DOMAIN, "documentationUrl": f"{PUBLIC_ORIGIN}/{API_PAGES['en']}"},
            "entries": [
                entry("mesh:mcp", "BeMeshLink MCP server", CARD_TYPE, CARD,
                      "Read-only MCP server for the health of the Belgian MeshCore radio mesh: repeaters, links, outages, "
                      "reach at a point and free prefixes.",
                      ["Which MeshCore repeaters are down in Belgium right now?",
                       "Can my MeshCore radio reach the Belgian mesh from this address?",
                       "Which path-hash prefix is free for a new repeater near Ghent?"],
                      version=__version__, capabilities=list(TOOLS)),
                entry("mesh:openapi", "BeMeshLink HTTP API", "application/openapi+json", OPENAPI_PATH,
                      "Read-only JSON API over the latest published analysis of the Belgian MeshCore mesh, described in OpenAPI 3.1.",
                      ["Get the health score of the Belgian MeshCore mesh as JSON",
                       "List every MeshCore repeater in Belgium with its availability"],
                      version=__version__),
                *(entry(f"{name}:skill", name, "application/agent-skills+md", f"{SKILLS}/{name}/SKILL.md", description,
                        ["How do I query the data of the Belgian MeshCore mesh?",
                         "Is this MeshCore repeater in Belgium offline, and since when?"])
                  for name, (description, _) in skills.items())]}


def documents():
    """{path: (body, content type, headers)} of everything above."""
    skills = _skills()
    index = {"$schema": "https://schemas.agentskills.io/discovery/0.2.0/schema.json", "skills": [
        {"name": name, "type": "skill-md", "description": description, "url": f"{SKILLS}/{name}/SKILL.md",
         "digest": "sha256:" + hashlib.sha256(body).hexdigest()} for name, (description, body) in skills.items()]}
    headers = {"Cache-Control": MAX_AGE, **CORS}
    written = {API_CATALOG: (_api_catalog(), 'application/linkset+json; profile="https://www.rfc-editor.org/info/rfc9727"',
                             {**headers, "Link": f'<{PUBLIC_ORIGIN}{API_CATALOG}>; rel="api-catalog"'}),    # RFC 9727, section 2
               AI_CATALOG: (_ai_catalog(skills), "application/ai-catalog+json", headers),
               CARD: (_server_card(), CARD_TYPE, headers),
               f"{SKILLS}/index.json": (index, "application/json", headers)}
    return {**{path: (json.dumps(value, ensure_ascii=False, indent=1).encode("utf-8"), kind, more) for path, (value, kind, more) in written.items()},
            **{f"{SKILLS}/{name}/SKILL.md": (body, "text/markdown; charset=utf-8", headers) for name, (_, body) in skills.items()}}
