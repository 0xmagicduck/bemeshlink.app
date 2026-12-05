"""Read-only MCP server using newline-delimited JSON-RPC over stdio."""
from __future__ import annotations

import json
import sys

from . import __version__
from .api import (
    APIError, COLLECTIONS, DEFAULT_LIMIT, IDENTIFIERS, MAX_LIMIT, MAX_OFFSET, NODE_STATUSES, SECTIONS,
    PACKET_TYPES, history_data, json_bytes, packet_data, packets_data, prefixes_data, reach_data, section_data,
)
from .coverage import DEVICES

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
RESOURCES = {
    f"brumesh://report/{section}": {"name": section, "description": description, "mimeType": "application/json"}
    for section, description in {**SECTIONS, "report": "Complete analysis snapshot"}.items()
    if section not in COLLECTIONS
}
TOOLS = {
    "get_mesh_section": {
        "description": "Read a section of the latest BruMesh Insight analysis. Use meta and score for a network summary.",
        "inputSchema": {"type": "object", "required": ["section"], "additionalProperties": False,
                        "properties": {"section": {"type": "string", "enum": sorted(set(SECTIONS) - COLLECTIONS)}}},
    },
    "list_mesh_items": {
        "description": "List repeaters, links, observers or findings. Name and region filters apply to repeaters and observers. Status applies to repeaters.",
        "inputSchema": {"type": "object", "required": ["section"], "additionalProperties": False,
                        "properties": {"section": {"type": "string", "enum": sorted(COLLECTIONS)},
                                       "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": DEFAULT_LIMIT},
                                       "offset": {"type": "integer", "minimum": 0, "maximum": MAX_OFFSET, "default": 0},
                                       "q": {"type": "string", "maxLength": 256},
                                       "region": {"type": "boolean"},
                                       "status": {"type": "string", "enum": list(NODE_STATUSES)}}},
    },
    "get_mesh_item": {
        "description": "Get a repeater or observer by its exact identifier.",
        "inputSchema": {"type": "object", "required": ["section", "id"], "additionalProperties": False,
                        "properties": {"section": {"type": "string", "enum": sorted(IDENTIFIERS)},
                                       "id": {"type": "string", "minLength": 1}}},
    },
    "get_node_history": {
        "description": "Availability record of a regional repeater by exact public key: availability over 7 and 30 days, "
                       "one value per day, one status per hour over a week, incidents and a weekday x hour heatmap of outages.",
        "inputSchema": {"type": "object", "required": ["id"], "additionalProperties": False,
                        "properties": {"id": {"type": "string", "minLength": 1}}},
    },
    "check_reach": {
        "description": "Can a MeshCore radio at this point reach the {region} main mesh? Returns the probability for a handheld "
                       "in the street, at a window and with a roof antenna, the repeaters most likely to answer, and advice.",
        "inputSchema": {"type": "object", "required": ["lat", "lon"], "additionalProperties": False,
                        "properties": {"lat": {"type": "number", "minimum": -90, "maximum": 90},
                                       "lon": {"type": "number", "minimum": -180, "maximum": 180},
                                       "device": {"type": "string", "enum": list(DEVICES), "default": "street"}}},
    },
    "list_packets": {
        "description": "Latest MeshCore packets that touched the {region} region, newest first: type, route, origin, hops and "
                       "receptions. Filter by a node (public key or its first bytes) or a payload type.",
        "inputSchema": {"type": "object", "required": [], "additionalProperties": False,
                        "properties": {"node": {"type": "string", "pattern": "^[0-9a-fA-F]{2,64}$"},
                                       "type": {"type": "string", "enum": list(PACKET_TYPES)},
                                       "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": DEFAULT_LIMIT},
                                       "offset": {"type": "integer", "minimum": 0, "maximum": MAX_OFFSET, "default": 0}}},
    },
    "get_packet": {
        "description": "One packet by hash: each transmission with the repeater the resolver chose, its confidence and the "
                       "runner-up, and each reception with its delay, SNR and RSSI.",
        "inputSchema": {"type": "object", "required": ["hash"], "additionalProperties": False,
                        "properties": {"hash": {"type": "string", "minLength": 1}}},
    },
    "suggest_prefixes": {
        "description": "Free path-hash prefixes for a new MeshCore repeater near {region}: the first bytes of its public key that no "
                       "active relay in reach uses, ranked by risk, with a free 2-byte prefix under each. Optionally checks a given "
                       "key or prefix. lat and lon default to the region centre.",
        "inputSchema": {"type": "object", "required": [], "additionalProperties": False,
                        "properties": {"lat": {"type": "number", "minimum": -90, "maximum": 90},
                                       "lon": {"type": "number", "minimum": -180, "maximum": 180},
                                       "limit": {"type": "integer", "minimum": 1, "maximum": 32, "default": 8},
                                       "prefix": {"type": "string", "pattern": "^([0-9a-fA-F]{2}){1,32}$"}}},
    },
}


class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _call(snapshot, params, protocol):
    name = params.get("name")
    if not isinstance(name, str) or name not in TOOLS:
        raise RpcError(-32602, "Unknown tool")
    schema = TOOLS[name]["inputSchema"]
    args = params.get("arguments", {})
    try:
        if not isinstance(args, dict) or not set(schema["required"]) <= args.keys() or args.keys() - schema["properties"].keys():
            raise APIError(400, "Invalid tool arguments")
        if name == "get_node_history":
            if not isinstance(args["id"], str) or not args["id"]:
                raise APIError(400, "id must be a non-empty string")
            return _result(history_data(snapshot, args["id"]), protocol)
        if name == "list_packets":
            return _result(packets_data(snapshot, args), protocol)
        if name == "get_packet":
            if not isinstance(args["hash"], str) or not args["hash"]:
                raise APIError(400, "hash must be a non-empty string")
            return _result(packet_data(snapshot, args["hash"]), protocol)
        if name == "suggest_prefixes":
            if any(isinstance(args[k], bool) or not isinstance(args[k], (int, float)) for k in ("lat", "lon") if k in args):
                raise APIError(400, "lat and lon must be numbers")
            if "limit" in args and (isinstance(args["limit"], bool) or not isinstance(args["limit"], int)):
                raise APIError(400, "limit must be an integer")
            return _result(prefixes_data(snapshot, args), protocol)
        if name == "check_reach":
            if any(isinstance(args[k], bool) or not isinstance(args[k], (int, float)) for k in ("lat", "lon")):
                raise APIError(400, "lat and lon must be numbers")
            return _result(reach_data(snapshot, args), protocol)
        section = args["section"]
        if section not in schema["properties"]["section"]["enum"]:
            raise APIError(400, "Invalid section for this tool")
        key = args.get("id")
        if "id" in args and (not isinstance(key, str) or not key):
            raise APIError(400, "id must be a non-empty string")
        filters = {k: v for k, v in args.items() if k not in ("section", "id")}
        data = section_data(snapshot, section, filters, key)
    except APIError as exc:
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    return _result(data, protocol)


def _result(data, protocol):
    result = {"content": [{"type": "text", "text": json_bytes(data).decode()}]}
    if protocol >= "2025-06-18":
        result["structuredContent"] = data
    return result


def _region_name(snapshot):
    """The dashboard's region, for the tool descriptions: one server per regional instance."""
    try:
        return snapshot.read()["meta"]["region"]["name"]
    except (APIError, KeyError, TypeError):
        return "the dashboard's"


def _dispatch(snapshot, method, params, protocol):
    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in PROTOCOLS else PROTOCOLS[0]
        return {"protocolVersion": version,
                "serverInfo": {"name": "brumesh-insight", "version": __version__},
                "capabilities": {"tools": {}, "resources": {}}}
    if method == "ping":
        return {}
    if protocol is None:
        raise RpcError(-32002, "Server has not been initialized")
    if method == "tools/list":
        return {"tools": [{"name": name, **spec, "description": spec["description"].replace("{region}", _region_name(snapshot)),
                           "annotations": {"readOnlyHint": True, "openWorldHint": False}}
                          for name, spec in TOOLS.items()]}
    if method == "tools/call":
        return _call(snapshot, params, protocol)
    if method == "resources/list":
        return {"resources": [{"uri": uri, **r} for uri, r in RESOURCES.items()]}
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read":
        uri = params.get("uri")
        if not isinstance(uri, str) or uri not in RESOURCES:
            raise RpcError(-32002, "Unknown resource")
        data = section_data(snapshot, RESOURCES[uri]["name"])
        return {"contents": [{"uri": uri, "mimeType": "application/json", "text": json_bytes(data).decode()}]}
    raise RpcError(-32601, "Method not found")


def process_request(snapshot, raw, protocol=None):
    """Return one JSON-RPC response and the negotiated protocol, or no response for a notification."""
    request_id = None
    try:
        try:
            request = json.loads(raw)
        except ValueError:
            raise RpcError(-32700, "Parse error") from None
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
            raise RpcError(-32600, "Invalid request")
        if "id" not in request:
            return None, protocol
        request_id = request["id"]
        if isinstance(request_id, bool) or not isinstance(request_id, (int, str)):
            request_id = None
            raise RpcError(-32600, "Invalid request id")
        params = request.get("params", {})
        if not isinstance(params, dict):
            raise RpcError(-32602, "Invalid params")
        method = request["method"]
        result = _dispatch(snapshot, method, params, protocol)
        if method == "initialize":
            protocol = result["protocolVersion"]
        payload = {"result": result}
    except (RpcError, APIError) as exc:
        payload = {"error": {"code": exc.code if isinstance(exc, RpcError) else -32000, "message": str(exc)}}
    return {"jsonrpc": "2.0", "id": request_id, **payload}, protocol


def serve_stdio(snapshot, stdin=None, stdout=None):
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    protocol = None
    for line in stdin:
        response, protocol = process_request(snapshot, line, protocol)
        if response is not None:
            print(json_bytes(response).decode(), file=stdout, flush=True)
