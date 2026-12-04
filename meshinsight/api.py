"""Read-only, versioned access to a published dashboard snapshot."""
from __future__ import annotations

import hashlib
import hmac
import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from os import fstat
from threading import Event, Thread
from urllib.parse import parse_qs, unquote, urlsplit

PREFIX = "/api/v1"
MCP_PATH = f"{PREFIX}/mcp"
SECTIONS = {
    "meta": "Analysis window, data freshness and packet counts",
    "score": "Health score, component weights and history",
    "insights": "Network findings",
    "nodes": "Repeater status, measurements and neighbours",
    "edges": "Inferred radio links",
    "observers": "Observation sources and their contribution",
    "signal": "Observer-corrected signal measurements",
    "traffic": "Hourly traffic and airtime",
    "resilience": "Topology resilience and single points of failure",
    "collisions": "Relay key prefix collisions",
    "clock": "Repeater clock offsets and reboots",
    "quality": "Packet path inference quality",
    "radio": "Censored radio model, receiver estimates and calibration",
    "planner": "Coverage, candidate sites and planned upgrades",
}
COLLECTIONS = {"nodes", "edges", "observers", "insights"}
IDENTIFIERS = {"nodes": "pk", "observers": "id"}


class APIError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


class Snapshot:
    def __init__(self, path: Path):
        self.path = path
        self._cached = None

    def read(self):
        try:
            with self.path.open("rb") as stream:
                # The publisher replaces the file atomically. Take the stamp from the
                # same file descriptor used to read the snapshot.
                info = fstat(stream.fileno())
                stamp = (info.st_ino, info.st_mtime_ns, info.st_size)
                cached = self._cached
                if cached is not None and cached[0] == stamp:
                    return cached[1]
                report = json.load(stream)
                if not isinstance(report, dict) or not isinstance(report.get("meta"), dict):
                    raise ValueError("missing report metadata")
                self._cached = stamp, report
                return report
        except (OSError, ValueError) as exc:
            raise APIError(503, "Analysis snapshot unavailable") from exc


def _integer(values, key, default, minimum, maximum):
    value = values.get(key, default)
    try:
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            raise ValueError
        value = int(value)
    except ValueError:
        raise APIError(400, f"{key} must be an integer") from None
    if not minimum <= value <= maximum:
        raise APIError(400, f"{key} must be between {minimum} and {maximum}")
    return value


def _page(section, rows, params):
    allowed = {"limit", "offset"}
    if section in IDENTIFIERS:
        allowed |= {"q", "region"}
    if section == "nodes":
        allowed.add("status")
    if set(params) - allowed:
        raise APIError(400, "Unknown filter")
    limit = _integer(params, "limit", 25, 1, 200)
    offset = _integer(params, "offset", 0, 0, 2**31 - 1)
    if "region" in params:
        scope = params["region"]
        if scope is True or scope == "true":
            rows = [r for r in rows if r.get("region")]
        elif scope is False or scope == "false":
            rows = [r for r in rows if not r.get("region")]
        else:
            raise APIError(400, "region must be true or false")
    if "status" in params:
        if params["status"] not in ("up", "uncertain", "likely-down", "down", "idle", "retired"):
            raise APIError(400, "Unknown repeater status")
        rows = [r for r in rows if r.get("status") == params["status"]]
    if "q" in params:
        if not isinstance(params["q"], str) or len(params["q"]) > 256:
            raise APIError(400, "q must be a string of at most 256 characters")
        query = params["q"].strip().casefold()
        identity = IDENTIFIERS[section]
        rows = [r for r in rows if query in (r.get("name") or "").casefold()
                or r[identity].casefold().startswith(query)]
    end = offset + limit
    return {"items": rows[offset:end], "total": len(rows), "limit": limit, "offset": offset,
            "next_offset": end if end < len(rows) else None}


def section_data(snapshot, section, params=None, key=None):
    if section not in SECTIONS and section != "report":
        raise APIError(404, "Unknown analysis section")
    params = {} if params is None else params
    report = snapshot.read()
    if section == "report":
        if params or key is not None:
            raise APIError(400, "The complete report takes no filters")
        return report
    if section not in report:
        raise APIError(404, "Section unavailable in this snapshot")
    data = report[section]
    if key is not None:
        if section not in IDENTIFIERS or params:
            raise APIError(400, "This section does not accept an identifier or filters")
        item = next((r for r in data if r.get(IDENTIFIERS[section]) == key), None)
        if item is None:
            raise APIError(404, "Unknown identifier")
        data = item
    elif section in COLLECTIONS:
        data = _page(section, data, params)
    elif params:
        raise APIError(400, "This section takes no filters")
    meta = report["meta"]
    return {"generated": meta.get("generated"), "computed_at": meta.get("computed_at"), "data": data}


def openapi():
    response = {"200": {"description": "Successful response"}, "400": {"description": "Invalid filter"},
                "404": {"description": "Section or item unavailable"}, "503": {"description": "No snapshot available"}}
    def parameter(name, schema, location="query"):
        return {"name": name, "in": location, "required": location == "path", "schema": schema}
    paths = {f"{PREFIX}/report": {"get": {"summary": "Complete analysis snapshot", "responses": response}}}
    for section, title in SECTIONS.items():
        parameters = []
        if section in COLLECTIONS:
            parameters += [parameter("limit", {"type": "integer", "minimum": 1, "maximum": 200, "default": 25}),
                           parameter("offset", {"type": "integer", "minimum": 0, "default": 0})]
        if section in IDENTIFIERS:
            parameters += [parameter("q", {"type": "string", "maxLength": 256}), parameter("region", {"type": "boolean"})]
        if section == "nodes":
            parameters.append(parameter("status", {"type": "string", "enum": ["up", "uncertain", "likely-down", "down", "idle", "retired"]}))
        paths[f"{PREFIX}/{section}"] = {"get": {"summary": title, "responses": response, "parameters": parameters}}
        if section in IDENTIFIERS:
            paths[f"{PREFIX}/{section}/{{id}}"] = {"get": {"summary": "Item by exact identifier",
                "parameters": [parameter("id", {"type": "string"}, "path")], "responses": response}}
    return {"openapi": "3.1.0", "info": {"title": "BruMesh Insight", "version": "1.0.0"}, "paths": paths}


PUBLIC_FILES = {"index.html": "text/html; charset=utf-8", "index.en.html": "text/html; charset=utf-8",
                "manifest.webmanifest": "application/manifest+json", "sw.js": "text/javascript; charset=utf-8",
                "app-192.png": "image/png", "app-512.png": "image/png",
                "alerts.json": "application/json", "report.json": "application/json"}


def serve(snapshot, host, port, push=None, mcp_origin=None, mcp_token=None):
    from .mcp import PROTOCOLS, process_request
    stopped = Event()

    def publish():
        import time
        while not stopped.is_set():
            try:
                push.publish(snapshot.read(), time.time())
            except (APIError, OSError):
                pass
            if stopped.wait(60):
                return
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self._read()

        def do_HEAD(self):
            self._read(head=True)

        def do_POST(self):
            if self.path == MCP_PATH:
                self._mcp()
            else:
                self._push()

        def do_DELETE(self):
            if self.path == MCP_PATH:
                self._mcp(head=False)
            else:
                self._push(delete=True)

        def _mcp(self, head=False):
            origin = self.headers.get("Origin")
            if origin is not None and origin != mcp_origin:
                self._respond(403, {"error": "Invalid request origin"}, head)
                return
            auth = self.headers.get("Authorization", "")
            if mcp_token and not hmac.compare_digest(auth.encode(), ("Bearer " + mcp_token).encode()):
                self._respond(401, {"error": "Bearer token required"}, head)
                return
            protocol = self.headers.get("MCP-Protocol-Version", "2025-03-26")
            if protocol not in PROTOCOLS[:-1]:
                self._respond(400, {"error": "Unsupported MCP protocol version"}, head)
                return
            if self.command != "POST":
                self._send(405, b"", "application/json", head, "POST")
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 65536 or self.headers.get_content_type() != "application/json":
                    raise ValueError
            except ValueError:
                self._respond(400, {"error": "Expected a JSON-RPC message"}, head)
                return
            response, _ = process_request(snapshot, self.rfile.read(size), protocol)
            if response is None:
                self._send(202, b"", "application/json", head)
            else:
                code = response.get("error", {}).get("code")
                self._respond(400 if code in (-32700, -32600) else 200, response, head)

        def _push(self, delete=False):
            if self.path != f"{PREFIX}/push/subscriptions":
                self._respond(405, {"error": "Only GET and HEAD are supported"}, allow="GET, HEAD")
                return
            try:
                if push is None:
                    raise APIError(404, "Web Push unavailable")
                if self.headers.get("Origin") != push.origin:
                    raise APIError(403, "Invalid request origin")
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 4096 or self.headers.get_content_type() != "application/json":
                    raise APIError(400, "Expected a JSON subscription")
                value = json.loads(self.rfile.read(size))
                if not isinstance(value, dict):
                    raise APIError(400, "Invalid push subscription")
                push.change(value, snapshot, delete)
                self._respond(200, {"ok": True})
            except APIError as exc:
                self._respond(exc.status, {"error": str(exc)})
            except ValueError:
                self._respond(400, {"error": "Invalid JSON subscription"})

        def _static(self, name, head):
            try:
                path = snapshot.path if name == "report.json" else snapshot.path.parent / name
                body = path.read_bytes()
            except OSError:
                raise APIError(404, "Dashboard asset unavailable") from None
            self._send(200, body, PUBLIC_FILES[name], head)


        def _read(self, head=False):
            try:
                url = urlsplit(self.path)
                path = url.path.rstrip("/")
                query = parse_qs(url.query, keep_blank_values=True, max_num_fields=12)
                if any(len(v) != 1 for v in query.values()):
                    raise APIError(400, "Filters cannot be repeated")
                if path == MCP_PATH:
                    self._mcp(head)
                elif not path or path.removeprefix("/") in PUBLIC_FILES:
                    self._static(path.removeprefix("/") or "index.html", head)
                elif path == f"{PREFIX}/push" and not query:
                    self._respond(200, {"public_key": push.public_key if push else None}, head)
                elif path == PREFIX and not query:
                    self._respond(200, {"version": "v1", "report": f"{PREFIX}/report",
                                       "openapi": f"{PREFIX}/openapi.json", "mcp": MCP_PATH, "sections": SECTIONS}, head)
                elif path == f"{PREFIX}/openapi.json" and not query:
                    self._respond(200, openapi(), head)
                elif path.startswith(PREFIX + "/"):
                    section, _, key = path[len(PREFIX) + 1:].partition("/")
                    data = section_data(snapshot, section, {k: v[0] for k, v in query.items()}, unquote(key) if key else None)
                    self._respond(200, data, head)
                else:
                    raise APIError(404, "Unknown endpoint")
            except APIError as exc:
                self._respond(exc.status, {"error": str(exc)}, head)
            except ValueError:
                self._respond(400, {"error": "Invalid request"}, head)

        def _respond(self, status, value, head=False, allow=None):
            self._send(status, json_bytes(value), "application/json; charset=utf-8", head, allow)

        def _send(self, status, body, content_type, head, allow=None):
            etag = '"' + hashlib.sha256(body).hexdigest() + '"'
            if status == HTTPStatus.OK and self.command in ("GET", "HEAD") and self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                self.send_header("ETag", etag)
                self.end_headers()
                return
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            if status == 200:
                self.send_header("ETag", etag)
            if allow:
                self.send_header("Allow", allow)
            self.end_headers()
            if not head:
                self.wfile.write(body)

    with ThreadingHTTPServer((host, port), Handler) as server:
        if push:
            Thread(target=publish, daemon=True).start()
        try:
            server.serve_forever()
        finally:
            stopped.set()
