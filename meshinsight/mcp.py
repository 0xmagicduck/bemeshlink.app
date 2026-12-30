"""Read-only MCP server using newline-delimited JSON-RPC over stdio.

The same ``process_request`` entry point serves the Streamable HTTP transport
in ``api.py``: tools, resources and guided prompts over a published snapshot.
Tool answers are cut to a size a model can read, saying what was left out, and a
faulty snapshot row yields a JSON-RPC internal error instead of killing the
stdio loop.
"""
from __future__ import annotations

import json
import math
import re
import sys

from . import __version__
from .api import (
    APIError, COLLECTIONS, DEFAULT_LIMIT, IDENTIFIERS, MAX_LIMIT, MAX_OFFSET, NODE_STATUSES, SECTIONS,
    PACKET_TYPES, history_data, incidents_data, json_bytes, packet_data, packets_data, prefixes_data, reach_data, section_data,
)
from .belgium import REGIONS
from .coverage import DEVICES

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_RESULT_BYTES = 40_000            # one tool answer, about 17,000 tokens: Claude Code refuses more than 25,000
MAX_PACKET_BYTES = 60_000            # one packet: its receptions point at its transmissions, so neither list is cut alone
MAX_RESOURCE_BYTES = 1_000_000       # one resource, read whole by a program
MAP_KEYS = 40             # an object with more keys than this holds items (one per repeater), not fields
MAX_TEXT = 2_000          # a longer string is an encoded grid, for a program and not for a model
MAX_BATCH = 20            # requests of one JSON-RPC array
LOG_LEVELS = ("debug", "info", "notice", "warning", "error", "critical", "alert", "emergency")
# Every tool answers with the API envelope; the payload itself varies per tool
# and section, so the schema stays permissive about ``data``.
OUTPUT_SCHEMA = {"type": "object", "required": ["data"], "additionalProperties": True,
                 "properties": {"generated": {}, "computed_at": {}, "data": {}, "shortened": {"type": "object"}}}
RESOURCES = {
    f"brumesh://report/{section}": {"name": section, "description": description, "mimeType": "application/json"}
    for section, description in {**SECTIONS, "report": "Complete analysis snapshot"}.items()
    if section not in COLLECTIONS
}
TOOLS = {
    "get_mesh_section": {
        "title": "Get mesh section",
        "description": "Read one non-collection section of the latest BeMeshLink analysis for the {region} mesh. "
                       "Use 'summary' for a plain-language status, 'meta' for freshness and counts, and 'score' for "
                       "the health score. Collections (nodes, edges, observers, insights) are not sections here: use "
                       "list_mesh_items and get_mesh_item for those. Every result carries generated/computed_at. The long lists of "
                       "a large section are cut: 'shortened' maps the path of each to its full length (null for an encoded "
                       "grid, which only the HTTP API gives). path, such as 'nodes' or 'coverage.cells', reads one list alone, "
                       "page by page with offset and next_offset; a '*' in a path stands for a position or a key.",
        "inputSchema": {"type": "object", "required": ["section"], "additionalProperties": False,
                        "properties": {"section": {"type": "string", "enum": sorted(set(SECTIONS) - COLLECTIONS)},
                                       "path": {"type": "string", "minLength": 1, "maxLength": 256,
                                                "description": "Part of the section to read: field names, list positions or keys, joined by dots."},
                                       "offset": {"type": "integer", "minimum": 0, "maximum": MAX_OFFSET, "default": 0,
                                                  "description": "First entry of the list at path."}}},
    },
    "list_mesh_items": {
        "title": "List mesh items",
        "description": "List repeaters (nodes), links (edges), observers or findings (insights), paginated by "
                       "limit/offset with next_offset; a page may hold fewer items than limit. For nodes and observers, q matches a name fragment or an "
                       "identifier prefix, region=true keeps only regional members, and status (nodes only: up, "
                       "uncertain, likely-down, down, idle, retired) filters by repeater status. Use get_mesh_item "
                       "for one repeater or observer by exact id.",
        "inputSchema": {"type": "object", "required": ["section"], "additionalProperties": False,
                        "properties": {"section": {"type": "string", "enum": sorted(COLLECTIONS)},
                                       "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": DEFAULT_LIMIT},
                                       "offset": {"type": "integer", "minimum": 0, "maximum": MAX_OFFSET, "default": 0},
                                       "q": {"type": "string", "maxLength": 256},
                                       "region": {"type": "boolean"},
                                       "status": {"type": "string", "enum": list(NODE_STATUSES)}}},
    },
    "get_mesh_item": {
        "title": "Get mesh item",
        "description": "Get one repeater (nodes) or observer by exact identifier (public key for a repeater). "
                       "A repeater result adds its neighbours (links oriented from it, with SNR and predictions) "
                       "and its clock state.",
        "inputSchema": {"type": "object", "required": ["section", "id"], "additionalProperties": False,
                        "properties": {"section": {"type": "string", "enum": sorted(IDENTIFIERS)},
                                       "id": {"type": "string", "minLength": 1}}},
    },
    "get_node_history": {
        "title": "Get repeater history",
        "description": "Availability record of a regional repeater by exact public key: availability over 7 and 30 days, "
                       "one value per day, one status per hour over a week, incidents and a weekday x hour heatmap of outages.",
        "inputSchema": {"type": "object", "required": ["id"], "additionalProperties": False,
                        "properties": {"id": {"type": "string", "minLength": 1}}},
    },
    "list_incidents": {
        "title": "List outages",
        "description": "Repeater outages of the {region} mesh: open ones first, then the most important closed ones of the last "
                       "7 days. Each has the last sign of life, when it was declared, its end, the repeaters it cut off, what "
                       "was seen at that moment (cause.code: a likely cause, not a proven one, and 'unknown' most of the time) "
                       "and what to check. Filter by Belgian area code (be-vbr, be-wal...) and open=true|false; next_offset "
                       "gives the next page, which may hold fewer items than limit. 'groups' lists "
                       "repeaters that fell within the same hour more often than chance would have it.",
        "inputSchema": {"type": "object", "required": [], "additionalProperties": False,
                        "properties": {"area": {"type": "string", "enum": sorted(REGIONS)}, "open": {"type": "boolean"},
                                       "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": DEFAULT_LIMIT},
                                       "offset": {"type": "integer", "minimum": 0, "maximum": MAX_OFFSET, "default": 0}}},
    },
    "check_reach": {
        "title": "Check reach at a point",
        "description": "Can a MeshCore radio at this point reach the {region} main mesh? Returns the reach probability "
                       "for each setup (street: handheld outside, window: inside near glass, roof: antenna on the roof), "
                       "the requested device's probability, the repeaters most likely to answer with distance and "
                       "direction, and advice. The result is a model's prediction, not a measurement.",
        "inputSchema": {"type": "object", "required": ["lat", "lon"], "additionalProperties": False,
                        "properties": {"lat": {"type": "number", "minimum": -90, "maximum": 90},
                                       "lon": {"type": "number", "minimum": -180, "maximum": 180},
                                       "device": {"type": "string", "enum": list(DEVICES), "default": "street"}}},
    },
    "list_packets": {
        "title": "List recent packets",
        "description": "Latest MeshCore packets that touched the {region} region, newest first: type, route, origin, hops and "
                       "receptions. Filter by a node (full public key or its first hex bytes, at least 2) or a payload type, "
                       "and paginate with limit/offset: next_offset gives the next page, which may hold fewer items than limit.",
        "inputSchema": {"type": "object", "required": [], "additionalProperties": False,
                        "properties": {"node": {"type": "string", "pattern": "^[0-9a-fA-F]{2,64}$"},
                                       "type": {"type": "string", "enum": list(PACKET_TYPES)},
                                       "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": DEFAULT_LIMIT},
                                       "offset": {"type": "integer", "minimum": 0, "maximum": MAX_OFFSET, "default": 0}}},
    },
    "get_packet": {
        "title": "Get one packet",
        "description": "One packet by hash (from list_packets): each transmission with the repeater the resolver chose, its "
                       "confidence and the runner-up, and each reception with its delay, SNR and RSSI. Only the latest "
                       "packets that touched the region are kept.",
        "inputSchema": {"type": "object", "required": ["hash"], "additionalProperties": False,
                        "properties": {"hash": {"type": "string", "minLength": 1}}},
    },
    "suggest_prefixes": {
        "title": "Suggest a free prefix",
        "description": "Free path-hash prefixes for a new MeshCore repeater near {region}: the first bytes of its public key that no "
                       "active relay in reach uses, ranked by risk (see counts by tier), with a free 2-byte prefix under each "
                       "suggestion. Optionally checks a given key or prefix at the point. lat and lon must come together and "
                       "default to the region centre.",
        "inputSchema": {"type": "object", "required": [], "additionalProperties": False,
                        "properties": {"lat": {"type": "number", "minimum": -90, "maximum": 90},
                                       "lon": {"type": "number", "minimum": -180, "maximum": 180},
                                       "limit": {"type": "integer", "minimum": 1, "maximum": 32, "default": 8},
                                       "prefix": {"type": "string", "pattern": "^([0-9a-fA-F]{2}){1,32}$"}}},
    },
}
for _spec in TOOLS.values():
    _spec["outputSchema"] = OUTPUT_SCHEMA

PROMPTS = {
    "diagnose_mesh_health": {
        "title": "Diagnose mesh health",
        "description": "Assess the latest {region} mesh snapshot: score, worst repeaters, main findings and next actions.",
        "arguments": [],
        "template": "Assess the health of the {region} MeshCore mesh using the BeMeshLink tools, and report in plain language.\n\n"
                    "1. Call get_mesh_section with section 'summary' and 'score', and note the generated/computed_at freshness. For a Belgian instance, also read 'areas': the score of each region and province, its evidence level and drop alerts.\n"
                    "2. Call list_mesh_items for nodes with status 'down', then 'likely-down' (limit 10 each), then for insights.\n"
                    "3. For the weakest repeaters, call get_node_history when you have their public key.\n"
                    "Conclude with: overall level, the three most important problems, what is measured versus predicted, "
                    "and the next actions you recommend.",
    },
    "diagnose_repeater": {
        "title": "Diagnose a repeater",
        "description": "Explain one repeater's status, availability, neighbours and clock state in the {region} mesh.",
        "arguments": [{"name": "repeater", "description": "Repeater name or public key (or its first bytes)", "required": True}],
        "template": "Diagnose the repeater '{repeater}' in the {region} mesh.\n\n"
                    "1. Find it with list_mesh_items (section 'nodes', q set to the name fragment or public-key prefix above).\n"
                    "2. Call get_mesh_item with its exact public key, and get_node_history with the same key.\n"
                    "3. If recent traffic matters, call list_packets with node set to the first bytes of the key.\n"
                    "Explain its status and basis, availability over 7/30 days and incidents, its neighbours and weakest "
                    "links, and clock state if present. Say plainly what you could not find.",
    },
    "check_reach_here": {
        "title": "Can I reach the mesh?",
        "description": "Check from a latitude/longitude whether a radio joins the {region} main mesh, and how to improve it.",
        "arguments": [{"name": "lat", "description": "Latitude in degrees", "required": True},
                      {"name": "lon", "description": "Longitude in degrees", "required": True},
                      {"name": "device", "description": "street, window or roof (default street)", "required": False}],
        "template": "Check whether a MeshCore radio at latitude {lat}, longitude {lon} can reach the {region} main mesh "
                    "(device: {device}). Call check_reach with these coordinates. Report p and by_device (street, window, "
                    "roof), the advice field, and the best repeaters likely to answer (name, distance, direction). If p is "
                    "low, say what would improve it (a window, a roof antenna, more height) instead of only refusing.",
    },
    "plan_new_repeater": {
        "title": "Plan a new repeater",
        "description": "Choose a free path-hash prefix for a new repeater near a point in the {region} mesh.",
        "arguments": [{"name": "lat", "description": "Latitude in degrees (region centre by default)", "required": False},
                      {"name": "lon", "description": "Longitude in degrees (region centre by default)", "required": False},
                      {"name": "prefix", "description": "A public key or prefix to check at that point", "required": False}],
        "template": "Help choose a path-hash prefix for a new repeater near latitude {lat}, longitude {lon} in the {region} "
                    "mesh (the region centre when not specified), optionally checking prefix '{prefix}' at that point. Call "
                    "suggest_prefixes, then explain: the free 1-byte prefixes ranked by risk and what the counts by tier mean, "
                    "the free 2-byte prefix under the best first byte, and the nearest holders for a checked prefix. Recommend "
                    "one choice together with its risk tier.",
    },
}


class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _arguments(schema, args):
    """Validate tool arguments against the declared input schema, with the
    leniency hosts actually exercise: integral floats and digit strings for
    integers, "true"/"false" strings for booleans. Numbers stay numbers, so a
    quoted latitude is still refused, as before."""
    if not isinstance(args, dict):
        raise APIError(400, "Tool arguments must be an object")
    properties = schema["properties"]
    if args.keys() - properties.keys() or not set(schema["required"]) <= args.keys():
        raise APIError(400, "Invalid tool arguments")
    out = {}
    for key, value in args.items():
        spec = properties[key]
        kind = spec.get("type")
        if kind == "integer":
            if isinstance(value, bool):
                raise APIError(400, f"{key} must be an integer")
            if isinstance(value, int):
                value = value
            elif isinstance(value, float) and math.isfinite(value) and value.is_integer():
                value = int(value)
            elif isinstance(value, str) and re.fullmatch(r"[+-]?\d+", value.strip()):
                value = int(value)
            else:
                raise APIError(400, f"{key} must be an integer")
            if ("minimum" in spec and value < spec["minimum"]) or ("maximum" in spec and value > spec["maximum"]):
                raise APIError(400, f"{key} must be between {spec.get('minimum')} and {spec.get('maximum')}")
        elif kind == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise APIError(400, f"{key} must be a number")
            if ("minimum" in spec and value < spec["minimum"]) or ("maximum" in spec and value > spec["maximum"]):
                raise APIError(400, f"{key} must be between {spec.get('minimum')} and {spec.get('maximum')}")
        elif kind == "boolean":
            if isinstance(value, str) and value.strip().lower() in ("true", "false"):
                value = value.strip().lower() == "true"
            if not isinstance(value, bool):
                raise APIError(400, f"{key} must be a boolean")
        elif kind == "string":
            if not isinstance(value, str):
                raise APIError(400, f"{key} must be a string")
            if len(value) < spec.get("minLength", 0) or len(value) > spec.get("maxLength", float("inf")):
                raise APIError(400, f"{key} has an invalid length")
            if "pattern" in spec and not re.search(spec["pattern"], value):
                raise APIError(400, f"{key} has an invalid format")
        if "enum" in spec and value not in spec["enum"]:
            raise APIError(400, f"{key} must be one of {', '.join(map(str, spec['enum']))}")
        out[key] = value
    return out


def _call(snapshot, params, protocol):
    name = params.get("name")
    if not isinstance(name, str) or name not in TOOLS:
        raise RpcError(-32602, "Unknown tool")
    schema = TOOLS[name]["inputSchema"]
    try:
        args = _arguments(schema, params.get("arguments", {}))
        if name == "get_node_history":
            return _result(history_data(snapshot, args["id"]), protocol)
        if name == "list_incidents":
            return _result(incidents_data(snapshot, args), protocol)
        if name == "list_packets":
            return _result(packets_data(snapshot, args), protocol)
        if name == "get_packet":
            return _result(packet_data(snapshot, args["hash"]), protocol, MAX_PACKET_BYTES)
        if name == "suggest_prefixes":
            return _result(prefixes_data(snapshot, args), protocol)
        if name == "check_reach":
            return _result(reach_data(snapshot, args), protocol)
        if name == "get_mesh_section" and args.keys() & {"path", "offset"}:
            path = args.get("path")
            return _result(_part(section_data(snapshot, args["section"]), path, args.get("offset", 0)), protocol,
                           at=tuple(path.split(".")) if path else ())
        key = args.get("id")
        filters = {k: v for k, v in args.items() if k not in ("section", "id")}
        data = section_data(snapshot, args["section"], filters, key)
    except APIError as exc:
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    return _result(data, protocol)


_TOO_LARGE = "Result too large ({size} bytes, limit {limit}): read a smaller part of it."


def _part(envelope, path, offset):
    """What a section holds at ``path``; a list, or an object that holds items, comes as a page."""
    if path is None:
        if offset:
            raise APIError(400, "offset needs a path")
        return envelope
    value = envelope["data"]
    for key in path.split("."):
        if isinstance(value, dict) and key in value:
            value = value[key]
        elif isinstance(value, list) and re.fullmatch(r"[0-9]{1,9}", key) and int(key) < len(value):
            value = value[int(key)]
        else:
            known = (f"fields here: {', '.join(map(str, list(value)[:MAP_KEYS]))}" if isinstance(value, dict) else
                     f"a list of {len(value)}" if isinstance(value, list) else "nothing below this value")
            raise APIError(404, f"No '{key}' in path '{path}' ({known})")
    if isinstance(value, str) and len(value) > MAX_TEXT:
        raise APIError(400, f"'{path}' is an encoded grid for programs: read the section from the HTTP API")
    if isinstance(value, list) or isinstance(value, dict) and len(value) > MAP_KEYS:
        value = {"items": _slice(value, offset, len(value)), "total": len(value), "offset": offset, "next_offset": None}
    elif offset:
        raise APIError(400, "offset needs the path of a list")
    return {**envelope, "data": value}


def _slice(value, start, stop):
    return dict(list(value.items())[start:stop]) if isinstance(value, dict) else value[start:stop]


def _shorten(value, keep, path, cut):
    """A copy with at most ``keep`` entries in each list and no encoded grid; ``cut`` receives the path and full length
    of each list it cuts, and the path of each grid."""
    if isinstance(value, str) and len(value) > MAX_TEXT:
        cut[".".join(path)] = None
        return None
    if isinstance(value, list) or isinstance(value, dict) and len(value) > MAP_KEYS:
        total = len(value)
        # a short list of plain values is a row or a profile by hour: cut, it no longer matches its columns
        if total > keep and (total > MAP_KEYS or any(isinstance(x, (dict, list)) for x in value)):
            name = ".".join(path)
            cut[name] = max(total, cut.get(name, 0))
            # a history is in time order, and its end is what a reader wants
            value = _slice(value, total - keep, total) if "history" in path else _slice(value, 0, keep)
        path = (*path, "*")
        if isinstance(value, list):
            return [_shorten(x, keep, path, cut) for x in value]
        return {k: _shorten(x, keep, path, cut) for k, x in value.items()}
    if isinstance(value, dict):
        return {k: _shorten(x, keep, (*path, str(k)), cut) for k, x in value.items()}
    return value


def _fit(envelope, limit, at):
    """The envelope within ``limit`` bytes: a page gives fewer items and moves its next_offset, the rest is shortened.
    ``at`` is where in its section the data was read, so that a cut list is named by its path from the section."""
    size, data = len(json_bytes(envelope)), envelope["data"]
    paged = isinstance(data, dict) and {"items", "total", "offset", "next_offset"} <= data.keys()
    if paged:
        while size > limit and len(data["items"]) > 1:
            keep = max(1, len(data["items"]) * limit // size)
            data = {**data, "items": _slice(data["items"], 0, keep), "next_offset": data["offset"] + keep}
            envelope = {**envelope, "data": data}
            size = len(json_bytes(envelope))
    for keep in (200, 100, 50, 25, 10, 5):
        if size <= limit:
            break
        cut = {}
        short = {**data, "items": _shorten(data["items"], keep, at, cut)} if paged and at else _shorten(data, keep, at, cut)
        short = {**envelope, "data": short}
        short["shortened"] = cut
        size = len(json_bytes(short))
        if size <= limit:
            return short
    return envelope


def _result(data, protocol, limit=MAX_RESULT_BYTES, at=()):
    data = _fit(data, limit, at)
    raw = json_bytes(data)
    if len(raw) > limit:
        return {"content": [{"type": "text", "text": _TOO_LARGE.format(size=len(raw), limit=limit)}],
                "isError": True}
    result = {"content": [{"type": "text", "text": raw.decode()}]}
    if protocol is not None and protocol >= "2025-06-18":
        result["structuredContent"] = data
    return result


def _region_name(snapshot):
    """The dashboard's region, for the tool descriptions: one server per regional instance."""
    try:
        return snapshot.read()["meta"]["region"]["name"]
    except (APIError, KeyError, TypeError):
        return "the dashboard's"


def _held(snapshot, sections):
    """The sections of this snapshot among those given: some depend on an option of the analysis."""
    try:
        report = snapshot.read()
    except APIError:
        return list(sections)
    return [s for s in sections if s in report or s == "report"]


def _instructions(snapshot):
    region = _region_name(snapshot)
    return (f"Read-only BeMeshLink data for the {region} MeshCore mesh, from the latest published analysis "
            "(every result carries generated/computed_at: say how fresh it is). Start with get_mesh_section "
            "'summary' or 'score' for an overview. Find repeaters and observers with list_mesh_items (q matches "
            "name fragments or identifier prefixes; status filters repeaters; follow next_offset), inspect one "
            "with get_mesh_item, list outages with list_incidents, and use get_node_history for 30-day availability of a regional repeater. Use "
            "check_reach before advising whether a radio at a point can join the mesh, suggest_prefixes before "
            "naming a prefix for a new repeater, and list_packets/get_packet for recent traffic. A long answer is "
            "cut: 'shortened' names each list cut, with its full length, and get_mesh_section reads it alone by path. "
            "A page may hold fewer items than limit: next_offset gives the next one.")


def _list_page(items, params, size=100):
    """One cursor page of a static list; the cursor is the decimal offset."""
    cursor = params.get("cursor")
    if cursor is None:
        start = 0
    elif isinstance(cursor, str) and re.fullmatch(r"\d+", cursor) and int(cursor) <= len(items):
        start = int(cursor)
    else:
        raise RpcError(-32602, "Invalid cursor")
    page = items[start:start + size]
    return page, str(start + size) if start + size < len(items) else None


def _prompt(name, arguments, snapshot):
    spec = PROMPTS.get(name) if isinstance(name, str) else None
    if spec is None:
        raise RpcError(-32602, "Unknown prompt")
    if not isinstance(arguments, dict):
        raise RpcError(-32602, "Prompt arguments must be an object")
    for argument in spec["arguments"]:
        if argument.get("required") and argument["name"] not in arguments:
            raise RpcError(-32602, f"Missing prompt argument: {argument['name']}")
    text = spec["template"].replace("{region}", _region_name(snapshot))
    for argument in spec["arguments"]:
        key = argument["name"]
        if key not in arguments:
            text = text.replace("{" + key + "}", "not specified")
            continue
        value = arguments[key]
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise RpcError(-32602, f"Prompt argument must be a string: {key}")
        text = text.replace("{" + key + "}", str(value))
    return {"description": spec["description"].replace("{region}", _region_name(snapshot)),
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}


def _dispatch(snapshot, method, params, protocol):
    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in PROTOCOLS else PROTOCOLS[0]
        return {"protocolVersion": version,
                "serverInfo": {"name": "bemeshlink", "version": __version__},
                "capabilities": {"tools": {"listChanged": False},
                                 "resources": {"subscribe": False, "listChanged": False},
                                 "prompts": {"listChanged": False}, "logging": {}},
                "instructions": _instructions(snapshot)}
    if method == "ping":
        return {}
    if protocol is None:
        raise RpcError(-32002, "Server has not been initialized")
    if method == "tools/list":
        region = _region_name(snapshot)
        tools = [{"name": name, **spec, "description": spec["description"].replace("{region}", region),
                  "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}}
                 for name, spec in TOOLS.items()]
        schema = tools[0]["inputSchema"]      # get_mesh_section
        held = _held(snapshot, schema["properties"]["section"]["enum"])
        tools[0]["inputSchema"] = {**schema, "properties": {**schema["properties"], "section": {"type": "string", "enum": held}}}
        page, next_cursor = _list_page(tools, params)
        result = {"tools": page}
        if next_cursor is not None:
            result["nextCursor"] = next_cursor
        return result
    if method == "tools/call":
        return _call(snapshot, params, protocol)
    if method == "prompts/list":
        region = _region_name(snapshot)
        prompts = [{"name": name, "title": spec["title"],
                    "description": spec["description"].replace("{region}", region),
                    "arguments": spec["arguments"]} for name, spec in PROMPTS.items()]
        page, next_cursor = _list_page(prompts, params)
        result = {"prompts": page}
        if next_cursor is not None:
            result["nextCursor"] = next_cursor
        return result
    if method == "prompts/get":
        return _prompt(params.get("name"), params.get("arguments") or {}, snapshot)
    if method == "logging/setLevel":
        if params.get("level") not in LOG_LEVELS:
            raise RpcError(-32602, "Invalid log level")
        return {}
    if method == "resources/list":
        page, next_cursor = _list_page([{"uri": f"brumesh://report/{s}", **RESOURCES[f"brumesh://report/{s}"]}
                                        for s in _held(snapshot, [r["name"] for r in RESOURCES.values()])], params)
        result = {"resources": page}
        if next_cursor is not None:
            result["nextCursor"] = next_cursor
        return result
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read":
        uri = params.get("uri")
        if not isinstance(uri, str) or uri not in RESOURCES:
            raise RpcError(-32002, "Unknown resource")
        data = section_data(snapshot, RESOURCES[uri]["name"])
        raw = json_bytes(data)
        if len(raw) > MAX_RESOURCE_BYTES:
            raise RpcError(-32000, "Resource too large to return whole; read a single section resource "
                                   "or use the tools with filters instead")
        return {"contents": [{"uri": uri, "mimeType": "application/json", "text": raw.decode()}]}
    raise RpcError(-32601, "Method not found")


def _process_one(snapshot, request, protocol):
    """One parsed JSON-RPC request: (response or None for a notification, protocol)."""
    request_id = None
    try:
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
        json_bytes(payload)
    except RpcError as exc:
        payload = {"error": {"code": exc.code, "message": str(exc)}}
    except APIError as exc:
        payload = {"error": {"code": -32000, "message": str(exc)}}
    except Exception:
        payload = {"error": {"code": -32603, "message": "Internal error"}}
    return {"jsonrpc": "2.0", "id": request_id, **payload}, protocol


def _reject_constant(value):
    raise ValueError(value)


def process_request(snapshot, raw, protocol=None):
    """Return one JSON-RPC response and the negotiated protocol, or no response for a notification.

    A JSON array is a batch (protocol 2024-11-05): responses are collected in
    order, notifications dropped, and an empty batch or one of more than
    MAX_BATCH requests is a single invalid-request error. NaN/Infinity constants are not strict JSON and fail as parse errors.
    """
    try:
        request = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, TypeError):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, protocol
    if isinstance(request, list):
        if not request:
            return {"jsonrpc": "2.0", "id": None,
                    "error": {"code": -32600, "message": "Invalid request"}}, protocol
        if len(request) > MAX_BATCH:
            return {"jsonrpc": "2.0", "id": None,
                    "error": {"code": -32600, "message": f"A batch holds at most {MAX_BATCH} requests"}}, protocol
        responses = []
        for item in request:
            response, protocol = _process_one(snapshot, item, protocol)
            if response is not None:
                responses.append(response)
        return (responses if responses else None), protocol
    return _process_one(snapshot, request, protocol)


def serve_stdio(snapshot, stdin=None, stdout=None):
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    protocol = None
    for line in stdin:
        if not line.strip():
            continue
        response, protocol = process_request(snapshot, line, protocol)
        if response is None:
            continue
        try:
            print(json_bytes(response).decode(), file=stdout, flush=True)
        except BrokenPipeError:
            return
