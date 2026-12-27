"""Read-only, versioned access to a published dashboard snapshot."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import math
import re
import sys
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import takewhile
from time import time
from pathlib import Path
from os import environ, fstat
from sys import stderr
from threading import Event, Lock, Thread
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import uuid4
from weakref import WeakSet

from . import __version__, database, decoder
from . import coverage as COV
from . import packets as PK
from . import prefixes as PX
from . import privacy as PV
from . import wardrive as WD
from .belgium import REGIONS, leaves, origin

PREFIX = "/api/v1"
MCP_PATH = f"{PREFIX}/mcp"
OPENAPI_PATH = f"{PREFIX}/openapi.json"
REACH_PATH = f"{PREFIX}/reach"
HISTORY_PATH = f"{PREFIX}/history"
PREFIXES_PATH = f"{PREFIX}/prefixes/suggest"
INCIDENTS_PATH = f"{PREFIX}/incidents"     # GET: outages by area, open or over
INCIDENTS_FEED = f"{PREFIX}/incidents.atom"   # GET: Atom feed of the outages (pages.py)
PACKETS_PATH = f"{PREFIX}/packets"
LIVE_PATH = f"{PREFIX}/live"               # GET: Server-Sent Events (recent packets + new snapshot)
HEARD_PATH = f"{PREFIX}/heard"             # GET: latest receptions of one node's adverts (live store)
HEARD_DAYS, HEARD_LIMIT = 7, 200
WARDRIVE_PATH = f"{PREFIX}/wardrive"          # POST: MeshMapper's Custom API Endpoint; GET: the report section
WARDRIVE_MINE = f"{WARDRIVE_PATH}/mine"       # GET, DELETE: what the holder of an individual key sent
MESHMAPPER_PATH = "/wardrive-api.php/"        # the MeshMapper app's own API, for a build pointed here
SCAN_PATH = f"{PREFIX}/scan"                  # street scan pilot (scan.py), only with street_scan.enabled
SCAN_PAGES = {"scan.html": "fr", "scan.en.html": "en"}
SCAN_VIEWER = "scan-viewer.html"               # private viewer of the walks (serve --scan-admin)
PACKET_TYPES = ("REQ", "RESPONSE", "TXT_MSG", "ACK", "ADVERT", "GRP_TXT", "GRP_DATA", "ANON_REQ", "PATH", "TRACE", "MULTIPART", "CONTROL", "RAW_CUSTOM")
PUBLIC_ORIGIN = origin("be")
SECTIONS = {
    "validation": "Prospective coverage validation against future wardriving campaigns",
    "delivery": "Conditional multi-observer link and emitter PDR with intervals: every link that delivered a packet or was expected to, never_decoded counts the others",
    "link_margins": "Measured median and lower-decile SNR margins per link",
    "airtime_accounting": "Observed flood airtime, relay overhead and per-band duty",
    "evidence_layers": "Strictly separate declared, measured and predicted map data",
    "meta": "Analysis window, data freshness and packet counts",
    "summary": "Plain-language status: level, sentence, key numbers and current problems",
    "score": "Health score, component weights and history",
    "areas": "Health score of each Belgian area below this one: pillars after borrowing from the parent area, evidence level and drop alerts",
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
    "coverage": "Probability of reaching the main mesh: grid over the region, devices and the repeaters it counts",
    "uptime": "Availability record: history depth, collector coverage, mean availability, incidents, MTBF, MTTR and the median time to repair with open outages counted",
    "prefixes": "Path-hash prefix holders around the region, weighted by activity, for choosing a free prefix",
    "models": "Learned model parameters: the hop resolver's distance prior, unknown-node rate, role weights and link memory",
    "wardrive": "Wardriving pings against the coverage model: scores, calibration of the street offset, map cells, SNR residuals per repeater",
    "learned": "Learned radio layer: boosted trees on the censored link likelihood, out-of-fold scores against the physical model, sector residuals",
    "unheard": "Repeaters announced on the MeshCore map that no observer has identified (only with that source enabled)",
    "incidents": "Outages of the repeaters: every open one, then the most important closed ones of the last 7 days, with who lost its only path, what was seen at that moment and what to check",
    "bottlenecks": "Where the network gets stuck: repeaters close to the legal airtime, single points of failure, channel load per province and busiest hours",
    "hours": "The last 168 hours: packets, relays and airtime of the network, repeaters out and outages begun",
    "area_reach": "Floods sent from each province that an observer of each other one heard: texts apart, scoped and unscoped, with intervals and which observers count",
    "bemesh": "#BEmesh check: how far each Belgian repeater follows the community settings (path hash size, advert interval, scope, position, prefix), with the command to fix it",
}
COLLECTIONS = {"nodes", "edges", "observers", "insights"}
IDENTIFIERS = {"nodes": "pk", "observers": "id"}
NODE_STATUSES = ("up", "uncertain", "likely-down", "down", "idle", "retired")
# uploads may come from the app's web build (wd.meshmapper.net) or a fork of it: any origin, no cookies
CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, X-API-Key"}
HEAVY_PER_MINUTE = 60     # /reach, /prefixes/suggest and /heard, in MCP too: up to 0.3 s of CPU or a database query each
LIVE_PER_CLIENT = 10      # live streams one address may hold, of MESHINSIGHT_LIVE_MAX_STREAMS in all
DEFAULT_LIMIT = 25
MAX_LIMIT = 200
MAX_OFFSET = 2**31 - 1


class APIError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def same_origin(handler):
    """Whether a write comes from a page of this site; a client that is no browser says nothing and passes."""
    origin, site = handler.headers.get("Origin"), handler.headers.get("Sec-Fetch-Site")
    return site in (None, "same-origin") and (not origin or origin.split("://")[-1] == handler.headers.get("Host"))


def network(address):
    """What the limits count an address by: an IPv6 visitor by its /56, what a provider gives one customer."""
    if ":" in address:
        try:
            return str(ipaddress.ip_network(address + "/56", strict=False))
        except ValueError:
            pass
    return address


def json_body(handler, limit):
    """The JSON object of a request, read only within ``limit`` bytes."""
    try:
        size = int(handler.headers.get("Content-Length", ""))
    except ValueError:
        size = -1
    if not 0 < size <= limit or handler.headers.get_content_type() != "application/json":
        raise APIError(413 if size > limit else 400, "Expected a JSON body")
    try:
        body = json.loads(handler.rfile.read(size))
    except (ValueError, RecursionError):
        raise APIError(400, "Invalid JSON") from None
    if not isinstance(body, dict):
        raise APIError(400, "Expected a JSON object")
    return body


def forwarded_client(forwarded):
    """The rightmost public address of an X-Forwarded-For chain, else its last entry."""
    hops = [hop.strip()[:64] for hop in forwarded.split(",") if hop.strip()]
    for hop in reversed(hops):
        try:
            if ipaddress.ip_address(hop).is_global:
                return hop
        except ValueError:
            continue
    return hops[-1] if hops else ""


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


class Snapshot:
    def __init__(self, path: Path, blocklist=None):
        self.path = path
        self.blocklist = blocklist      # privacy.Blocklist: hidden nodes leave every answer, the file rewritten or not
        self._cached = None
        self._history = None
        self._packets = None
        self._body = None
        self._terrain = (None, None)
        self._clutter = (None, None)

    def hidden(self) -> frozenset:
        return self.blocklist.keys() if self.blocklist is not None else frozenset()

    def history(self):
        """history.json next to the report (availability per repeater), re-read when replaced."""
        path = self.path.parent / "history.json"
        try:
            with path.open("rb") as stream:
                info = fstat(stream.fileno())
                stamp = (info.st_ino, info.st_mtime_ns, info.st_size, hidden := self.hidden())
                cached = self._history
                if cached is not None and cached[0] == stamp:
                    return cached[1]
                data = json.load(stream)
                if not isinstance(data, dict) or not isinstance(data.get("nodes"), dict):
                    raise ValueError("missing history nodes")
                data = PV.redact(data, hidden)
                self._history = stamp, data
                return data
        except (OSError, ValueError) as exc:
            raise APIError(404, "History unavailable") from exc

    def packets(self):
        """packets.json next to the report (packet explorer), re-read when replaced."""
        path = self.path.parent / "packets.json"
        try:
            with path.open("rb") as stream:
                info = fstat(stream.fileno())
                stamp = (info.st_ino, info.st_mtime_ns, info.st_size, hidden := self.hidden())
                cached = self._packets
                if cached is not None and cached[0] == stamp:
                    return cached[1]
                data = json.load(stream)
                if not isinstance(data, dict) or not isinstance(data.get("packets"), list):
                    raise ValueError("missing packets")
                data = PV.redact_packets(data, hidden)
                index = {p["h"]: p for p in data["packets"]}
                self._packets = stamp, (data, index)
                return data, index
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise APIError(404, "Packets unavailable") from exc

    def terrain(self, report):
        """The report's terrain grid, parsed once per snapshot."""
        if self._terrain[0] is not report:
            self._terrain = (report, COV.from_report(report.get("planner") or {}))
        return self._terrain[1]

    def clutter(self, report):
        """The report's clutter grid and typical street losses, parsed once per snapshot."""
        if self._clutter[0] is not report:
            self._clutter = (report, COV.clutter_from_report(report.get("coverage") or {}))
        return self._clutter[1]

    def body(self):
        """(bytes, ETag) of report.json as published, read and hashed once per snapshot."""
        self.read()                  # an unreadable report answers 503 here as everywhere
        stamp, cached = self._cached[0], self._body
        if cached is None or cached[0] != stamp:
            data, hidden = self.path.read_bytes(), stamp[-1]
            if hidden and PV.leaks(data.decode("utf-8"), hidden):       # not rewritten yet, or it could not be
                data = json_bytes(self._cached[1])
            cached = self._body = stamp, data, '"' + hashlib.sha256(data).hexdigest() + '"'
        return cached[1:]

    def read(self):
        try:
            with self.path.open("rb") as stream:
                # The publisher replaces the file atomically. Take the stamp from the
                # same file descriptor used to read the snapshot.
                info = fstat(stream.fileno())
                stamp = (info.st_ino, info.st_mtime_ns, info.st_size, hidden := self.hidden())
                cached = self._cached
                if cached is not None and cached[0] == stamp:
                    return cached[1]
                report = json.load(stream)
                if not isinstance(report, dict) or not isinstance(report.get("meta"), dict):
                    raise ValueError("missing report metadata")
                report = PV.redact_report(report, hidden)
                self._cached = stamp, report
                return report
        except (OSError, ValueError) as exc:
            raise APIError(503, "Analysis snapshot unavailable") from exc


def _visible(rows, hidden):
    """Live receptions without those of a hidden station, nor the packets a hidden node sent."""
    return [r for r in rows if r["observer"] not in hidden and r["origin"] not in hidden] if hidden else rows


def _file_stamp(path):
    try:
        info = Path(path).stat()
    except OSError:
        return None
    return (info.st_ino, info.st_mtime_ns, info.st_size)


class LiveFeed:
    """Recent observations from the packet store, for the SSE stream: a read-only
    connection and one short query per poll, so the collector keeps writing beside it."""

    def __init__(self, path):
        self.path = Path(path)
        schema = database.schema_for(self.path, required=False)
        if schema:
            self.conn = database.Postgres(schema, readonly=True)
        else:
            import sqlite3
            self.conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=10, check_same_thread=False)
            self.conn.row_factory = sqlite3.Row

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass

    def latest_id(self):
        row = self.conn.execute("SELECT COALESCE(MAX(id), 0) AS id FROM observations").fetchone()
        return int(row["id"])

    def recent(self, through_id, limit=50):
        return list(reversed(self._packets("o.id <= ?", "DESC", (through_id,), limit)))

    def since(self, last_id, limit=100):
        return self._packets("o.id > ?", "ASC", (last_id,), limit)

    def heard(self, prefix, since, limit=HEARD_LIMIT):
        """Receptions of the adverts whose public key starts with ``prefix`` (lowercase hex), newest first."""
        return self._packets("o.hash IN (SELECT hash FROM adverts WHERE pubkey >= ? AND pubkey < ? AND first_seen >= ?)",
                             "DESC", (prefix, prefix + "g", since), limit)

    @staticmethod
    def _signal(value):
        return float(value) if value is not None and math.isfinite(value) else None

    def _packets(self, condition, order, args, limit):
        rows = self.conn.execute(
            f"""SELECT o.id, o.hash, o.ts, o.observer, o.snr, o.rssi, o.hops, o.path, o.direction, o.source,
                       p.payload_type, p.origin, observers.name AS observer_name
                FROM observations o LEFT JOIN packets p ON p.hash = o.hash
                LEFT JOIN observers ON observers.id = o.observer
                WHERE {condition} ORDER BY o.id {order} LIMIT ?""", (*args, limit)).fetchall()
        return [{
            "id": int(r["id"]), "hash": r["hash"], "ts": self._signal(r["ts"]),
            "observer": r["observer"], "observer_name": r["observer_name"],
            "snr": self._signal(r["snr"]), "rssi": self._signal(r["rssi"]), "hops": int(r["hops"]),
            "path": r["path"], "direction": r["direction"],
            "source": "mqtt" if r["source"].startswith("mqtt:") else "collector",
            "type": decoder.PAYLOAD_NAMES.get(r["payload_type"]), "origin": r["origin"],
        } for r in rows]


class SharedFeed:
    """One LiveFeed for every SSE stream of a store: the rows are read once per poll into a
    buffer all streams read, so N viewers cost one connection and one query a poll, not N.
    The buffer holds every row with ``id > floor``; a stream behind it falls back to a direct query."""

    KEEP, BATCH = 1000, 500

    def __init__(self, path, poll):
        self.path, self.poll = path, poll
        self.lock = Lock()
        self._reset()

    def _reset(self):
        feed, self.feed = getattr(self, "feed", None), None
        if feed is not None:
            feed.close()
        self.rows, self.top, self.floor, self.fetched = deque(), 0, 0, 0.0

    def _call(self, work):
        with self.lock:
            try:
                if self.feed is None:
                    self.feed = LiveFeed(self.path)
                    self.top = self.floor = self.feed.latest_id()
                return work(self.feed)
            except BaseException:
                self._reset()      # the next call reconnects, and every stream is told to reconnect
                raise

    def _refresh(self, feed):
        now = time()
        if now - self.fetched < self.poll / 2:
            return
        self.fetched = now
        for packet in feed.since(self.top, self.BATCH):
            self.rows.append(packet)
            self.top = packet["id"]
        while len(self.rows) > self.KEEP:
            self.floor = self.rows.popleft()["id"]

    def latest_id(self):
        def work(feed):
            self._refresh(feed)
            return self.top
        return self._call(work)

    def recent(self, through_id, limit=50):
        return self._call(lambda feed: feed.recent(through_id, limit))

    def heard(self, prefix, since, limit=HEARD_LIMIT):
        return self._call(lambda feed: feed.heard(prefix, since, limit))

    def since(self, last_id, limit=100):
        def work(feed):
            self._refresh(feed)
            if last_id < self.floor:
                return feed.since(last_id, limit)
            fresh = list(takewhile(lambda packet: packet["id"] > last_id, reversed(self.rows)))
            return fresh[::-1][:limit]
        return self._call(work)

    def close(self):
        with self.lock:
            self._reset()


class RateLimiter:
    """Fixed-window per-client limiter: ``allow`` returns the seconds to wait before retrying, or 0 to proceed.
    ``serve`` sweeps every limiter each minute: an address stays in memory for its window, as the privacy page says."""

    everyone = WeakSet()

    def __init__(self, rate_per_minute):
        if rate_per_minute <= 0:
            raise ValueError("rate_per_minute must be positive")
        self.rate = rate_per_minute
        self._hits = {}
        self._lock = Lock()
        RateLimiter.everyone.add(self)

    def allow(self, client, now=None, cost=1, rate=None):
        """``rate``: another limit than the usual one, for this client."""
        now = time() if now is None else now
        with self._lock:
            if len(self._hits) > 10000:
                self._hits.clear()
            start, count = self._hits.get(client, (now, 0))
            if now - start >= 60:
                start, count = now, 0
            if count + cost > (self.rate if rate is None else rate):
                return max(1, math.ceil(60 - (now - start)))
            self._hits[client] = (start, count + cost)
            return 0

    def sweep(self, now):
        """Forget the addresses whose minute is over."""
        with self._lock:
            self._hits = {client: hit for client, hit in self._hits.items() if now - hit[0] < 60}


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
    limit = _integer(params, "limit", DEFAULT_LIMIT, 1, MAX_LIMIT)
    offset = _integer(params, "offset", 0, 0, MAX_OFFSET)
    if "region" in params:
        scope = params["region"]
        if scope is True or scope == "true":
            rows = [r for r in rows if r.get("region")]
        elif scope is False or scope == "false":
            rows = [r for r in rows if not r.get("region")]
        else:
            raise APIError(400, "region must be true or false")
    if "status" in params:
        if params["status"] not in NODE_STATUSES:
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


def neighbours(report, pk, limit=25):
    """Links of one node from the undirected edge list, oriented from that node (report v2
    keeps neighbours only once, in ``edges``)."""
    out = []
    for e in report.get("edges") or ():
        if pk not in (e.get("a"), e.get("b")):
            continue
        fwd = e["a"] == pk
        get = lambda ab, ba: e.get(ab if fwd else ba)
        out.append({"pk": e["b"] if fwd else e["a"], "w": e.get("w"), "d": e.get("d"),
                    "snr_out": get("snr_ab", "snr_ba"), "snr_in": get("snr_ba", "snr_ab"),
                    "pred_out": get("pred_ab", "pred_ba"), "pred_in": get("pred_ba", "pred_ab"),
                    "live": e.get("live"), "bridge": e.get("bridge"), "last_h": e.get("last_h")})
    out.sort(key=lambda x: -(x["w"] or 0))
    return out[:limit]


def node_detail(report, item):
    """One repeater with its neighbours and clock state joined back in."""
    pk = item["pk"]
    clock = next((c for c in (report.get("clock") or {}).get("nodes", ()) if c.get("pk") == pk), None)
    return {**item, "neighbors": neighbours(report, pk), "clock": clock}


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
        data = node_detail(report, item) if section == "nodes" else item
    elif section in COLLECTIONS:
        data = _page(section, data, params)
    elif params:
        raise APIError(400, "This section takes no filters")
    meta = report["meta"]
    return {"generated": meta.get("generated"), "computed_at": meta.get("computed_at"), "data": data}


def reach_data(snapshot, params):
    """Can a radio at (lat, lon) reach the main mesh? Same computation as the dashboard."""
    if params.keys() - {"lat", "lon", "device"} or not {"lat", "lon"} <= params.keys():
        raise APIError(400, "reach takes lat, lon and optionally device")
    lat, lon = _coordinates(params)
    device = params.get("device", "street")
    if device not in COV.DEVICES:
        raise APIError(400, "device must be street, window or roof")
    report = snapshot.read()
    try:
        data = COV.reach_from_report(report, lat, lon, device, terrain=snapshot.terrain(report),
                                     clutter=snapshot.clutter(report))
        data["source"] = "predicted"
    except LookupError:
        raise APIError(404, "Coverage unavailable in this snapshot") from None
    except ValueError as exc:
        raise APIError(400, str(exc)) from None
    meta = report["meta"]
    return {"generated": meta.get("generated"), "computed_at": meta.get("computed_at"), "data": data}


def _coordinates(params):
    try:
        lat, lon = float(params["lat"]), float(params["lon"])
    except (TypeError, ValueError):
        raise APIError(400, "lat and lon must be numbers") from None
    if isinstance(params["lat"], bool) or isinstance(params["lon"], bool) or not (
            math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
        raise APIError(400, "lat and lon must be valid coordinates")
    return lat, lon


def prefixes_data(snapshot, params):
    """Free path-hash prefixes for a new repeater at (lat, lon), the region centre by default, and
    optionally the risk of one given prefix there. Same computation as the dashboard."""
    if params.keys() - {"lat", "lon", "limit", "prefix"} or len({"lat", "lon"} & params.keys()) == 1:
        raise APIError(400, "prefixes take lat and lon together, limit and prefix")
    report = snapshot.read()
    try:
        sec = PX.from_report(report)
    except LookupError:
        raise APIError(404, "Prefix data unavailable in this snapshot") from None
    lat, lon = _coordinates(params) if "lat" in params else sec["center"]
    try:
        limit = int(params.get("limit", 8))
    except (TypeError, ValueError):
        raise APIError(400, "limit must be an integer") from None
    if isinstance(params.get("limit"), bool) or not 1 <= limit <= 32:
        raise APIError(400, "limit must be between 1 and 32")
    prefix = params.get("prefix")
    if prefix is not None and (not isinstance(prefix, str) or not 2 <= len(prefix) <= 64 or len(prefix) % 2
                               or any(c not in "0123456789abcdefABCDEF" for c in prefix)):
        raise APIError(400, "prefix must be 2 to 64 hexadecimal characters, an even number")
    try:
        PX.site_ok(sec, lat, lon)
    except ValueError as exc:
        raise APIError(400, str(exc)) from None
    data = PX.suggest(sec, lat, lon, limit)
    if prefix is not None:
        data["check"] = PX.check(sec, lat, lon, prefix.lower()[:min(len(prefix), 6)])
    meta = report["meta"]
    return {"generated": meta.get("generated"), "computed_at": meta.get("computed_at"), "data": data}


def packets_data(snapshot, params):
    """Latest packets that touched the region, newest first, optionally those a node took part in
    (exact key or prefix) or of one payload type."""
    if params.keys() - {"node", "type", "limit", "offset"}:
        raise APIError(400, "packets take node, type, limit and offset")
    node = params.get("node")
    if node is not None and (not isinstance(node, str) or not 2 <= len(node) <= 64 or any(c not in "0123456789abcdefABCDEF" for c in node)):
        raise APIError(400, "node must be 2 to 64 hexadecimal characters")
    kind = params.get("type")
    if kind is not None and kind not in PACKET_TYPES:
        raise APIError(400, "Unknown packet type")
    limit = _integer(params, "limit", DEFAULT_LIMIT, 1, MAX_LIMIT)
    offset = _integer(params, "offset", 0, 0, MAX_OFFSET)
    doc, _index = snapshot.packets()
    items = [p for p in doc["packets"] if (kind is None or p["type"] == kind) and (node is None or PK.involves(doc, p, node))]
    page = items[offset:offset + limit]
    return {"generated": doc.get("generated"), "computed_at": snapshot.read()["meta"].get("computed_at"),
            "data": {"items": [PK.summary(doc, p) for p in page], "total": len(items), "limit": limit, "offset": offset,
                     "next_offset": offset + limit if offset + limit < len(items) else None}}


def packet_data(snapshot, key, params=None):
    """One packet: every transmission kept with the repeater the joint path chose, its confidence and
    the runner-up, and every reception with its delay, SNR and RSSI."""
    if params:
        raise APIError(400, "A packet takes no filters")
    doc, index = snapshot.packets()
    packet = index.get(key.lower())
    if packet is None:
        raise APIError(404, "Unknown packet (only the latest ones that touched the region are kept)")
    return {"generated": doc.get("generated"), "computed_at": snapshot.read()["meta"].get("computed_at"), "data": PK.expand(doc, packet)}


def history_data(snapshot, pk, params=None):
    """A repeater's availability record: 30 days, 168 hours, incidents and a weekday x hour heatmap."""
    if params:
        raise APIError(400, "History takes no filters")
    history = snapshot.history()
    item = history["nodes"].get(pk)
    if item is None:
        raise APIError(404, "Unknown identifier")
    report = snapshot.read()
    node = next((n for n in report.get("nodes", ()) if n.get("pk") == pk), {})
    return {"generated": history.get("generated"), "computed_at": report["meta"].get("computed_at"),
            "data": {"pk": pk, "name": node.get("name"), "status": node.get("status"), "since": history.get("since"),
                     "day0": history.get("day0"), "tz": history.get("tz"), **item}}


def incidents_data(snapshot, params):
    """Outages with the name of each repeater, open ones first, of one Belgian area or of all."""
    if params.keys() - {"area", "open", "limit", "offset"}:
        raise APIError(400, "incidents take area, open, limit and offset")
    area = params.get("area")
    if area is not None and area not in REGIONS:
        raise APIError(400, "area must be a Belgian area code such as be-vbr")
    opened = params.get("open")
    opened = {"true": True, "false": False}.get(opened, opened)      # a string in a URL, a boolean from MCP
    if opened not in (None, True, False):
        raise APIError(400, "open must be true or false")
    limit = _integer(params, "limit", DEFAULT_LIMIT, 1, MAX_LIMIT)
    offset = _integer(params, "offset", 0, 0, MAX_OFFSET)
    envelope = section_data(snapshot, "incidents")
    section, names = envelope["data"], {n["pk"]: n.get("name") for n in snapshot.read()["nodes"]}
    inside = None if area is None else {area, *leaves(area)}
    items = [{"name": names.get(x["pk"]), **x} for x in section["items"]
             if (inside is None or x["area"] in inside) and opened in (None, x["end"] is None)]
    end = offset + limit
    # counts: of the whole country, whatever the filters; total: of what they keep
    return {**envelope, "data": {"from": section["from"], "counts": section["counts"], "groups": [g for g in section["groups"] if inside is None or g["area"] in inside],
                                 "items": items[offset:end], "total": len(items), "limit": limit, "offset": offset,
                                 "next_offset": end if end < len(items) else None}}


def openapi(origin="/", brand="BeMeshLink"):
    def parameter(name, description, schema, location="query"):
        return {"name": name, "description": description, "in": location,
                "required": location == "path", "schema": schema}

    def response(description, schema):
        return {"description": description, "content": {"application/json": {"schema": schema}}}

    def operation(summary, schema, parameters=()):
        return {"get": {"summary": summary, "parameters": list(parameters), "responses": {
            "200": response("Successful response", schema),
            "400": response("Invalid parameters", error),
            "404": response("Section or item unavailable", error),
            "503": response("No snapshot available", error),
        }}}

    def envelope(data):
        return {"type": "object", "required": ["generated", "computed_at", "data"], "properties": {
            "generated": {"type": ["number", "null"], "description": "Snapshot timestamp in Unix seconds"},
            "computed_at": {"type": ["number", "null"], "description": "Computation time in Unix seconds"},
            "data": data,
        }}

    obj = {"type": "object"}
    integer = {"type": "integer"}
    error = {"type": "object", "required": ["error"], "properties": {"error": {"type": "string"}}}
    page_fields = {
        "items": {"type": "array", "items": obj}, "total": integer, "limit": integer, "offset": integer,
        "next_offset": {"type": ["integer", "null"], "description": "Offset of the next page, or null"},
    }
    page = {"type": "object", "required": list(page_fields), "properties": page_fields}
    paths = {f"{PREFIX}/report": operation("Complete analysis snapshot", {"type": "object", "properties": {
        name: {"type": "array", "items": obj} if name in COLLECTIONS else obj for name in SECTIONS
    }})}
    paths[f"{HISTORY_PATH}/{{id}}"] = operation(
        "Availability record of a repeater: days, hours, incidents and heatmap", envelope(obj),
        [parameter("id", "Exact public key", {"type": "string", "minLength": 1}, "path")])
    paths[REACH_PATH] = operation(
        "Can a radio at this point reach the main mesh? Probability per device, best repeaters and advice",
        envelope(obj),
        [{**parameter("lat", "Latitude in degrees", {"type": "number", "minimum": -90, "maximum": 90}), "required": True},
         {**parameter("lon", "Longitude in degrees", {"type": "number", "minimum": -180, "maximum": 180}), "required": True},
         parameter("device", "Handheld in the street, at a window, or antenna on the roof",
                   {"type": "string", "enum": list(COV.DEVICES), "default": "street"})])
    paths[HEARD_PATH] = operation(
        f"Latest receptions of one node's adverts over {HEARD_DAYS} days, newest first (needs the live store)",
        {"type": "object", "properties": {"node": {"type": "string"}, "days": integer, "data": obj}},
        [{**parameter("node", "The node's public key or its first bytes",
                      {"type": "string", "pattern": "^[0-9a-fA-F]{8,64}$"}), "required": True}])
    paths[PACKETS_PATH] = operation(
        "Latest packets that touched the region, newest first", envelope(page),
        [parameter("node", "A public key or its first bytes: packets this node originated or relayed",
                   {"type": "string", "maxLength": 64, "pattern": "^[0-9a-fA-F]{2,64}$"}),
         parameter("type", "Payload type", {"type": "string", "enum": list(PACKET_TYPES)}),
         parameter("limit", "Maximum items to return", {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": DEFAULT_LIMIT}),
         parameter("offset", "Items to skip", {"type": "integer", "minimum": 0, "maximum": MAX_OFFSET, "default": 0})])
    paths[f"{PACKETS_PATH}/{{hash}}"] = operation(
        "One packet: transmissions with the chosen repeater, confidence and runner-up, and receptions", envelope(obj),
        [parameter("hash", "Packet hash", {"type": "string", "minLength": 1}, "path")])
    paths[INCIDENTS_FEED] = {"get": {
        "summary": "Atom feed of the outages that matter: important repeaters, those that cut others off, and groups that fell together",
        "parameters": [parameter("area", "Belgian area code; the whole country by default", {"type": "string", "enum": sorted(REGIONS)}),
                       parameter("lang", "Language of the entries", {"type": "string", "enum": ["fr", "nl", "en"]})],
        "responses": {"200": {"description": "Successful response", "content": {"application/atom+xml": {"schema": {"type": "string"}}}},
                      "400": response("Invalid parameters", error), "503": response("No snapshot available", error)}}}
    wardrive_item = {"type": "object", "required": ["type", "lat", "lon", "timestamp"], "properties": {
        "type": {"type": "string", "enum": ["TX", "RX", "DISC", "TRACE", "DEFER", "SCOPES"]},
        "lat": {"type": "number"}, "lon": {"type": "number"}, "timestamp": {"type": "integer"},
        "heard_repeats": {"type": "string", "description": "TX / RX: \"4E(12.25),77(8.50)\" or \"None\""},
        "repeater_id": {"type": "string"}, "public_key": {"type": "string"}, "local_snr": {"type": ["number", "null"]},
        "local_rssi": {"type": ["integer", "null"]}, "remote_snr": {"type": ["number", "null"]},
        "noisefloor": {"type": ["integer", "null"]}, "power": {"type": ["string", "null"]},
        "external_antenna": {"type": "boolean"}, "radio_freq": {"type": "string"}, "contact": {"type": "string"},
        "iata": {"type": "string"}}}
    paths[WARDRIVE_PATH] = {**operation("Wardriving pings against the coverage model", envelope(obj)), "post": {
        "summary": "Upload wardriving items in MeshMapper's Custom API Endpoint format",
        "description": "Set this URL and your key in MeshMapper: Settings > API Endpoints. Items stay on the server; "
                       "the report publishes aggregates only.",
        "parameters": [{"name": "X-API-Key", "in": "header", "required": True, "schema": {"type": "string"}}],
        "requestBody": {"required": True, "content": {"application/json": {"schema": {
            "type": "object", "required": ["data"],
            "properties": {"data": {"type": "array", "minItems": 1, "maxItems": 50, "items": wardrive_item}}}}}},
        "responses": {"200": response("Items stored", {"type": "object", "properties": {
            "success": {"type": "boolean"}, "accepted": integer, "duplicates": integer, "rejected": integer}}),
            "401": response("Missing or unknown key", error), "429": response("Too many uploads", error)}}}
    mine = {"parameters": [{"name": "X-API-Key", "in": "header", "required": True, "schema": {"type": "string"},
                            "description": "An individual key: a shared one does not prove whose measurements they are"}]}
    refusals = {"401": response("Missing or unknown key", error), "403": response("The key is shared", error),
                "429": response("Too many requests", error)}
    paths[WARDRIVE_MINE] = {
        "get": {"summary": "Everything stored about the holder of this key", **mine, "responses": {
            "200": response("Items as uploaded, and sessions", {"type": "object", "properties": {
                "data": {"type": "array", "items": wardrive_item}, "sessions": {"type": "array", "items": obj}}}), **refusals}},
        "delete": {"summary": "Erase everything the holder of this key sent, and their ranking nickname", **mine, "responses": {
            "200": response("Erased", {"type": "object", "properties": {"erased": {"type": "object", "properties": {
                "samples": integer, "sessions": integer}}}}), **refusals}}}
    paths[PREFIXES_PATH] = operation(
        "Free path-hash prefixes for a new repeater at this point, and the risk of a given prefix there",
        envelope(obj),
        [parameter("lat", "Latitude in degrees, with lon; the region centre by default", {"type": "number", "minimum": -90, "maximum": 90}),
         parameter("lon", "Longitude in degrees, with lat", {"type": "number", "minimum": -180, "maximum": 180}),
         parameter("limit", "Suggestions to return", {"type": "integer", "minimum": 1, "maximum": 32, "default": 8}),
         parameter("prefix", "A public key or its first bytes, to check at this point", {"type": "string", "maxLength": 64, "pattern": "^([0-9a-fA-F]{2}){1,32}$"})])
    for section, title in SECTIONS.items():
        parameters = []
        if section == "incidents":
            parameters += [
                parameter("area", "Belgian area code; the whole country by default", {"type": "string", "enum": sorted(REGIONS)}),
                parameter("open", "true: the outages under way; false: those that ended", {"type": "boolean"}),
            ]
        if section in COLLECTIONS or section == "incidents":
            parameters += [
                parameter("limit", "Maximum items to return",
                          {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": DEFAULT_LIMIT}),
                parameter("offset", "Items to skip",
                          {"type": "integer", "minimum": 0, "maximum": MAX_OFFSET, "default": 0}),
            ]
        if section in IDENTIFIERS:
            parameters += [
                parameter("q", "Name fragment or identifier prefix", {"type": "string", "maxLength": 256}),
                parameter("region", "Filter by membership in the analysed region", {"type": "boolean"}),
            ]
        if section == "nodes":
            parameters.append(parameter("status", "Repeater status", {"type": "string", "enum": list(NODE_STATUSES)}))
        paths[f"{PREFIX}/{section}"] = {**paths.get(f"{PREFIX}/{section}", {}),
                                         **operation(title, envelope(page if section in COLLECTIONS else obj), parameters)}
        if section in IDENTIFIERS:
            item_title = "Repeater by exact identifier" if section == "nodes" else "Observer by exact identifier"
            paths[f"{PREFIX}/{section}/{{id}}"] = operation(
                item_title, envelope(obj),
                [parameter("id", "Exact public key" if section == "nodes" else "Exact observer ID",
                           {"type": "string", "minLength": 1}, "path")],
            )
    return {"openapi": "3.1.0", "info": {"title": f"{brand}", "version": __version__,
            "description": "Read-only access to the latest published MeshCore analysis snapshot."},
            "servers": [{"url": origin}], "paths": paths}


# the files the pages load (render.publish_vendor), named one by one in them
VENDOR_TYPES = {"js": "text/javascript; charset=utf-8", "bin": "application/octet-stream", "mp4": "video/mp4", "webp": "image/webp"}
VENDOR_FILE = re.compile(rf"vendor/[A-Za-z0-9_-][A-Za-z0-9._-]*\.({'|'.join(VENDOR_TYPES)})")
PUBLIC_FILES = {"index.html": "text/html; charset=utf-8", "index.nl.html": "text/html; charset=utf-8",
                "index.en.html": "text/html; charset=utf-8",
                "privacy.html": "text/html; charset=utf-8", "privacy.nl.html": "text/html; charset=utf-8",
                "privacy.en.html": "text/html; charset=utf-8",
                "flash.html": "text/html; charset=utf-8", "flash.nl.html": "text/html; charset=utf-8",
                "flash.en.html": "text/html; charset=utf-8",
                "solar.html": "text/html; charset=utf-8", "solar.nl.html": "text/html; charset=utf-8",
                "solar.en.html": "text/html; charset=utf-8",
                "tropo.html": "text/html; charset=utf-8", "tropo.nl.html": "text/html; charset=utf-8",
                "tropo.en.html": "text/html; charset=utf-8", "tropo.json": "application/json",
                "manifest.webmanifest": "application/manifest+json", "manifest.nl.webmanifest": "application/manifest+json",
                "manifest.en.webmanifest": "application/manifest+json", "sw.js": "text/javascript; charset=utf-8",
                "app-192.png": "image/png", "app-512.png": "image/png",
                "alerts.json": "application/json", "report.json": "application/json", "dashboard.json": "application/json",
                "dashboard.v2.json": "application/json",
                "history.json": "application/json",
                "packets.json": "application/json", "insights-ai.json": "application/json"}


def byte_range(header, size):
    """(start, end) of the bytes a Range header asks for, end excluded; None for the whole file: no header, or one that
    is not a single range (RFC 9110 lets a server ignore it). A start past the end is left to the caller (416)."""
    asked = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", header or "")
    first, last = asked.groups() if asked else ("", "")
    if not first:
        return (max(0, size - int(last)), size) if last else None
    if last and int(last) < int(first):
        return None
    return int(first), min(size, int(last) + 1) if last else size


def serve(snapshot, host, port, push=None, mcp_origin=None, mcp_token=None, *, public_origin=None, brand="BeMeshLink",
          wardrive=None, scan=None, live_db=None, live_mqtt_db=None, compute=None, community=None, feedback=None,
          mynode=None, assistant=None, support=None, images=None, channels=None, sky=None, jobs=()):
    """``jobs``: housekeeping calls, run hourly beside the server (retention the configuration turned on)."""
    from .alerts import STALE_AFTER
    from .mcp import MAX_BATCH, PROTOCOLS, process_request
    from .pages import FRESH, Pages
    from .render import API_PAGES, render_404, render_api, render_scan

    regional_max_age = int(environ.get("MESHINSIGHT_REGIONAL_HEALTH_MAX_AGE_SECONDS", "3600"))
    if regional_max_age <= 0:
        raise ValueError("MESHINSIGHT_REGIONAL_HEALTH_MAX_AGE_SECONDS must be positive")
    try:
        mcp_limiter = RateLimiter(int(environ.get("MESHINSIGHT_MCP_RATE_PER_MINUTE", "180")))
    except ValueError:
        raise ValueError("MESHINSIGHT_MCP_RATE_PER_MINUTE must be a positive integer") from None
    heavy_limiter = RateLimiter(HEAVY_PER_MINUTE)
    live_stores = {name: path for name, path in (("collector", live_db), ("mqtt", live_mqtt_db)) if path is not None}
    live_stream_id = uuid4().hex
    try:
        live_poll = float(environ.get("MESHINSIGHT_LIVE_POLL_SECONDS", "1"))
    except ValueError:
        raise ValueError("MESHINSIGHT_LIVE_POLL_SECONDS must be a number") from None
    if not 0 < live_poll <= 60:
        raise ValueError("MESHINSIGHT_LIVE_POLL_SECONDS must be between 0 and 60")
    try:
        live_max = int(environ.get("MESHINSIGHT_LIVE_MAX_STREAMS", "200"))
    except ValueError:
        raise ValueError("MESHINSIGHT_LIVE_MAX_STREAMS must be a positive integer") from None
    if live_max <= 0:
        raise ValueError("MESHINSIGHT_LIVE_MAX_STREAMS must be a positive integer")
    live_state = {"streams": 0, "clients": {}, "lock": Lock()}
    live_feeds = {name: SharedFeed(path, live_poll) for name, path in live_stores.items()}

    page_origin = (public_origin or "").rstrip("/")  # the national origin gets the canonical address (render_api)
    pages, missing = Pages(snapshot, page_origin, brand), render_404(brand).encode("utf-8")
    docs = {page: render_api(lang, page_origin, brand).encode("utf-8") for lang, page in API_PAGES.items()}
    scan_pages = {name: render_scan(lang, brand=brand).encode("utf-8") for name, lang in SCAN_PAGES.items()} if scan else {}
    if scan is not None and scan.admin_token:
        from .render import render_scan_viewer
        scan_pages[SCAN_VIEWER] = render_scan_viewer(brand=brand).encode("utf-8")
    stopped = Event()

    def publish():
        import time
        while not stopped.is_set():
            try:
                push.publish(snapshot.read(), time.time())
            except APIError:
                pass      # no report yet
            except Exception as exc:      # a database restart must not end the alerts until the next deploy
                print(f"[push] {type(exc).__name__}: {exc}", file=stderr, flush=True)
            if stopped.wait(60):
                return
    def sweep_compute():
        while not stopped.wait(15):
            try:
                compute.store.sweep()
            except Exception as exc:
                print(f"[compute] {type(exc).__name__}: {exc}", file=stderr, flush=True)

    def sweep_images():
        while not stopped.wait(30):
            try:
                images.sweep()
            except Exception as exc:      # a database restart must not end the deletions until the next deploy
                print(f"[images] {type(exc).__name__}: {exc}", file=stderr, flush=True)

    unhidden = False        # whether the published files may still name a hidden node: /healthz says so

    def forget_addresses():
        while not stopped.wait(60):
            for limiter in list(RateLimiter.everyone):
                limiter.sweep(time())

    def hide():
        # Caddy serves the site's files itself: rewrite those that name a node hidden since the last analysis
        nonlocal unhidden
        done = None
        while not stopped.wait(15):
            try:
                hidden, stamp = snapshot.hidden(), _file_stamp(snapshot.path)
                if hidden and (hidden, stamp) != done:
                    if changed := PV.scrub_site(snapshot.path.parent, hidden):
                        print(f"[privacy] hidden nodes removed from {', '.join(changed)}", file=sys.stderr, flush=True)
                    done = hidden, _file_stamp(snapshot.path)
                unhidden = False
            except (OSError, ValueError, KeyError, TypeError) as exc:
                unhidden = True
                print(f"[privacy] published files not rewritten: {exc!r}", file=sys.stderr, flush=True)
    def housekeeping():
        wait = 60
        while not stopped.wait(wait):
            wait = 3600
            for run in jobs:
                try:
                    run()
                except (APIError, OSError) + database.errors() as exc:
                    print(f"[housekeeping] {exc}", file=sys.stderr, flush=True)

    class Handler(BaseHTTPRequestHandler):
        timeout = 30    # a stalled client must not hold its thread: every body read and write is bounded

        def do_GET(self):
            if urlsplit(self.path).path == WARDRIVE_MINE:
                self._mine()
            else:
                self._read()

        def do_HEAD(self):
            self._read(head=True)

        def do_POST(self):
            path = urlsplit(self.path).path
            if self._compute(path):
                return
            if path == MCP_PATH:
                self._mcp()
            elif path == SCAN_PATH or path.startswith(SCAN_PATH + "/"):
                self._scan(path)
            elif path.rstrip("/") == WARDRIVE_PATH or path.startswith(MESHMAPPER_PATH):
                self._wardrive(path)
            else:
                self._push()

        def site_status(self):
            def probe(source, read):
                if source is None:
                    return {"status": "disabled"}
                try:
                    return {"status": "ok", **read()}
                except (APIError, OSError) + database.errors():
                    return {"status": "unavailable"}

            def published():
                report = snapshot.read()
                meta, model = report["meta"], report.get("learned") or {}
                return {"computed_at": meta.get("computed_at"), "version": meta.get("version"),
                        "compute_seconds": meta.get("compute_s"), "score": report.get("score", {}).get("value"),
                        "model": {key: model.get(key) for key in ("ok", "applied", "reason", "trained", "device")}}

            def reception():
                feed = LiveFeed(live_db)
                try:
                    row = feed.conn.execute("SELECT (SELECT MAX(ts) FROM observations) AS latest, "
                                            "(SELECT MAX(updated) FROM observers) AS directory").fetchone()
                    # how long ago a source's observer list was last read: every 10 min while live collection works
                    return {"latest": row["latest"], "observers_age_seconds":
                            None if row["directory"] is None else max(0, round(time() - row["directory"]))}
                finally:
                    feed.close()

            def uploads():
                with wardrive.store.lock:
                    rows = wardrive.store.conn.execute(
                        "SELECT via, COUNT(*) AS count, MAX(received) AS latest FROM samples"
                        " WHERE received >= ? GROUP BY via", (time() - 86400,)).fetchall()
                return {"channels": [dict(row) for row in rows]}

            def scans():
                with scan.store.lock:
                    rows = scan.store.conn.execute(
                        "SELECT state, COUNT(*) AS count FROM scans GROUP BY state").fetchall()
                return {"counts": [dict(row) for row in rows]}

            return {"report": probe(snapshot, published), "reception": probe(live_db, reception),
                    "wardrive": probe(wardrive, uploads), "scans": probe(scan, scans),
                    "assistant": probe(assistant, lambda: assistant.status())}

        def privacy_admin(self, body=None):
            """Hidden nodes and requests for the control room, or None on a server without a packet store."""
            return None if mynode is None else mynode.admin(body)

        def support_admin(self, thread=None, body=None):
            """The inbox of the control room (support.py), one of its threads, or an action; {} without support."""
            return {} if support is None else support.admin(thread, body)

        def _compute(self, path, head=False):
            if compute is not None:
                from .compute.service import is_route
                if is_route(path):
                    self.connection.settimeout(20)
                    compute.serve(self, path, head)
                    return True
            if community is not None and community.is_route(path):
                self.connection.settimeout(20)
                community.serve(self, path, head)
                return True
            if feedback is not None and feedback.is_route(path):
                feedback.serve(self, path, head)
                return True
            if mynode is not None and mynode.is_route(path):
                mynode.serve(self, path, head)
                return True
            if assistant is not None and assistant.is_route(path):
                assistant.serve(self, path, head)
                return True
            if support is not None and support.is_route(path):
                support.serve(self, path, head)
                return True
            if images is not None and images.is_route(path):
                images.serve(self, path, head)
                return True
            if channels is not None and channels.is_route(path):
                channels.serve(self, path, head)
                return True
            if sky is not None and sky.is_route(path):
                sky.serve(self, path, head)
                return True
            return False

        def do_OPTIONS(self):
            path = urlsplit(self.path).path
            if path.rstrip("/") == WARDRIVE_PATH or path.startswith(MESHMAPPER_PATH):
                self._send(204, b"", "text/plain", True, "POST, OPTIONS", cors=True)
            else:
                self._respond(405, {"error": "Only GET and HEAD are supported"}, allow="GET, HEAD")

        def _client(self):
            """The caller's address; behind the local proxy, the last public address it forwarded.

            Through the relay the chain reads "visitor, relay": the relay's tunnel address is
            private, and the public edge replaces whatever the visitor sent, so it cannot be forged.
            """
            host = self.client_address[0]
            forwarded = self.headers.get("X-Forwarded-For")
            if forwarded and host in ("127.0.0.1", "::1"):
                return forwarded_client(forwarded)
            return host

        def _wardrive(self, path):
            """MeshMapper uploads: the Custom API Endpoint (X-API-Key) or the app's own API."""
            def answer(status, value, headers=None):
                body = json_bytes(value)
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                for k, v in CORS.items():
                    self.send_header(k, v)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            if wardrive is None:
                answer(404, {"success": False, "error": "Wardriving uploads are not enabled on this server"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                size = -1
            if not 0 < size <= WD.MAX_BODY:
                answer(413 if size > WD.MAX_BODY else 400, {"success": False, "reason": "invalid_request", "error": "Expected a JSON body"})
                return
            try:
                body = json.loads(self.rfile.read(size))
            except (ValueError, UnicodeDecodeError):
                answer(400, {"success": False, "reason": "invalid_request", "error": "Invalid JSON"})
                return
            key = body.get("key") if path.startswith(MESHMAPPER_PATH) and isinstance(body, dict) else self.headers.get("X-API-Key")
            wait = wardrive.allow(self._client(), key=key)
            if wait:
                answer(429, {"success": False, "reason": "rate_limited", "error": "Too many uploads"}, {"Retry-After": str(wait)})
                return
            try:
                if path.startswith(MESHMAPPER_PATH):
                    status, value, headers = wardrive.native(path[len(MESHMAPPER_PATH):].strip("/"), body)
                else:
                    status, value, headers = wardrive.custom(self.headers.get("X-API-Key"), body)
            except (OSError, *database.errors()):
                status, value, headers = 503, {"success": False, "error": "Storage unavailable"}, {"Retry-After": "30"}
            except UnicodeError:      # a lone surrogate in a field used as text
                status, value, headers = 400, {"success": False, "reason": "invalid_request", "error": "Invalid text"}, {}
            answer(status, value, headers)

        def do_DELETE(self):
            path = urlsplit(self.path).path
            if self._compute(path):
                return
            if path.startswith(SCAN_PATH + "/"):
                self._scan(path)
            elif self.path == MCP_PATH:
                self._mcp(head=False)
            elif path == WARDRIVE_MINE:
                self._mine(erase=True)
            else:
                self._push(delete=True)

        def _mine(self, erase=False):
            key, private = self.headers.get("X-API-Key"), {"Cache-Control": "no-store"}
            if wardrive is None:
                status, value, headers = 404, {"error": "Wardriving uploads are not enabled on this server"}, {}
            elif wait := wardrive.allow(self._client(), key=key):
                status, value, headers = 429, {"error": "Too many requests"}, {"Retry-After": str(wait)}
            else:
                try:
                    status, value, headers = wardrive.mine(key, erase)
                except database.errors():
                    status, value, headers = 503, {"error": "Storage unavailable"}, {"Retry-After": "30"}
            self._respond(status, value, headers={**private, **headers})

        def _scan(self, path, head=False):
            """The street scan pilot: sessions, presigned uploads, finalization, status."""
            def answer(status, value, headers=None):
                body = json_bytes(value)
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                if not head:
                    self.wfile.write(body)

            if scan is None:
                answer(404, {"error": "Street scan is not enabled on this server"})
                return
            wait = scan.allow(self._client())
            if wait:
                answer(429, {"error": "rate_limited"}, {"Retry-After": str(wait)})
                return
            origin = self.headers.get("Origin")
            if self.command not in ("GET", "HEAD") and origin is not None and public_origin and origin != public_origin.rstrip("/"):
                answer(403, {"error": "Invalid request origin"})
                return
            parts = [p for p in path[len(SCAN_PATH):].split("/") if p]
            method = "GET" if self.command == "HEAD" else self.command
            auth = self.headers.get("Authorization", "")
            token = auth[7:] if auth.startswith("Bearer ") else None
            body = None
            if method == "POST":
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 65536:
                        raise ValueError
                    body = json.loads(self.rfile.read(size))
                except (ValueError, UnicodeDecodeError):
                    answer(400, {"error": "Expected a JSON body"})
                    return
            try:
                if parts[:1] == ["admin"]:
                    # the private viewer: a token only the operator holds, never the scan tokens
                    if not scan.admin_token:
                        status, value, headers = 404, {"error": "Unknown endpoint"}, {}
                    elif not scan.admin_ok(token):
                        status, value, headers = 401, {"error": "Admin token required"}, {"WWW-Authenticate": "Bearer"}
                    elif parts == ["admin", "scans"] and method == "GET":
                        status, value, headers = scan.admin_scans()
                    elif len(parts) == 3 and parts[1] == "scans" and method == "GET":
                        status, value, headers = scan.admin_scan(parts[2])
                    elif len(parts) == 4 and parts[1] == "scans" and parts[3] == "requeue" and method == "POST":
                        status, value, headers = scan.admin_requeue(parts[2])
                    else:
                        status, value, headers = 404, {"error": "Unknown endpoint"}, {}
                elif not parts and method == "GET":
                    status, value, headers = 200, scan.public_config(), {}
                elif parts == ["sessions"] and method == "POST":
                    status, value, headers = scan.start(body, self._client())
                elif len(parts) == 2 and parts[0] == "sessions" and method == "GET":
                    status, value, headers = scan.status(parts[1], token)
                elif len(parts) == 2 and parts[0] == "sessions" and method == "DELETE":
                    status, value, headers = scan.cancel(parts[1], token)
                elif len(parts) == 3 and parts[0] == "sessions" and method == "POST" and parts[2] == "presign":
                    status, value, headers = scan.presign(parts[1], token, body)
                elif len(parts) == 3 and parts[0] == "sessions" and method == "POST" and parts[2] == "finalize":
                    status, value, headers = scan.finalize(parts[1], token, body)
                elif len(parts) == 3 and parts[0] == "sessions" and method == "POST" and parts[2] == "clock":
                    status, value, headers = scan.clock(parts[1], token, body)
                else:
                    status, value, headers = 404, {"error": "Unknown endpoint"}, {}
            except database.errors():
                status, value, headers = 503, {"error": "Storage unavailable"}, {"Retry-After": "30"}
            answer(status, value, headers)

        def _scan_page(self, name, head):
            body = scan_pages[name]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            if name == SCAN_VIEWER:
                self.send_header("Content-Security-Policy", scan.viewer_csp())
                self.send_header("Permissions-Policy", "camera=(), geolocation=(), microphone=(), bluetooth=()")
                self.send_header("X-Robots-Tag", "noindex")
            else:
                self.send_header("Content-Security-Policy", scan.csp())
                self.send_header("Permissions-Policy", "camera=(self), geolocation=(self), microphone=(), bluetooth=()")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            if not head:
                self.wfile.write(body)

        def _mcp(self, head=False):
            # Stateless Streamable HTTP: no server-initiated stream (GET/DELETE are
            # 405), JSON-RPC answers are plain JSON, and an initialize response
            # carries a Mcp-Session-Id that later requests may echo but need not.
            origin = self.headers.get("Origin")
            if origin is not None and origin != mcp_origin:
                self._respond(403, {"error": "Invalid request origin"}, head)
                return
            auth = self.headers.get("Authorization", "")
            if mcp_token and not hmac.compare_digest(auth.encode(), ("Bearer " + mcp_token).encode()):
                self._respond(401, {"error": "Bearer token required"}, head)
                return
            if self.command != "POST":
                self._send(405, b"", "application/json", head, "POST")
                return
            accept = self.headers.get("Accept")
            if accept is not None:
                offered = {part.split(";")[0].strip().lower() for part in accept.split(",")}
                if not offered & {"application/json", "text/event-stream", "*/*"}:
                    self._respond(406, {"error": "MCP responses are JSON or event streams"}, head)
                    return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 65536 or self.headers.get_content_type() != "application/json":
                    raise ValueError
            except ValueError:
                self._respond(400, {"error": "Expected a JSON-RPC message"}, head)
                return
            body = self.rfile.read(size)
            try:
                parsed = json.loads(body)
            except ValueError:
                parsed = None
            is_initialize, negotiated = False, None
            for element in parsed if isinstance(parsed, list) else [parsed]:
                if isinstance(element, dict) and element.get("method") == "initialize":
                    is_initialize = True
                    params = element.get("params") or {}
                    if isinstance(params, dict) and params.get("protocolVersion") in PROTOCOLS:
                        negotiated = params["protocolVersion"]
                    break
            protocol = self.headers.get("MCP-Protocol-Version")
            if is_initialize:
                # A newer client's version header must not block down-negotiation.
                if protocol not in PROTOCOLS:
                    protocol = negotiated or PROTOCOLS[0]
            elif protocol is None:
                protocol = "2025-03-26"
            elif protocol not in PROTOCOLS:
                self._respond(400, {"error": "Unsupported MCP protocol version"}, head)
                return
            # a batch is as many requests as it holds; the costly tools also count with their GET routes
            items = parsed if isinstance(parsed, list) else [parsed]
            heavy = sum(isinstance(item, dict) and isinstance(item.get("params"), dict)
                        and item["params"].get("name") in ("check_reach", "suggest_prefixes") for item in items)
            if not 0 < len(items) <= MAX_BATCH:      # refused as a whole by process_request
                items, heavy = [None], 0
            wait = mcp_limiter.allow(network(self._client()), cost=len(items)) or (
                heavy_limiter.allow(network(self._client()), cost=heavy) if heavy else 0)
            if wait:
                self._respond(429, {"error": "Too many MCP requests"}, head, headers={"Retry-After": str(wait)})
                return
            response, protocol = process_request(snapshot, body, protocol)
            headers = {"MCP-Protocol-Version": protocol}
            if is_initialize and isinstance(response, dict) and "result" in response:
                headers["Mcp-Session-Id"] = str(uuid4())
            if response is None:
                self._send(202, b"", "application/json", head, headers=headers)
            else:
                items = response if isinstance(response, list) else [response]
                code = (items[0].get("error") or {}).get("code") if len(items) == 1 else None
                self._respond(400 if code in (-32700, -32600) else 200, response, head, headers=headers)

        def _push(self, delete=False):
            if self.path != f"{PREFIX}/push/subscriptions":
                self._respond(405, {"error": "Only GET and HEAD are supported"}, allow="GET, HEAD")
                return
            try:
                if push is None:
                    raise APIError(404, "Web Push unavailable")
                if self.headers.get("Origin") not in push.origins:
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
            except database.errors():
                self._respond(503, {"error": "Storage unavailable"}, headers={"Retry-After": "5"})

        def _static(self, name, head):
            try:
                path = snapshot.path if name == "report.json" else snapshot.path.parent / name
                body = path.read_bytes()
            except OSError:
                raise APIError(404, "Dashboard asset unavailable") from None
            if name in PUBLIC_FILES:
                self._send(200, body, PUBLIC_FILES[name], head)
                return
            # Safari plays a video only from a server that answers ranges
            etag, size = '"' + hashlib.sha256(body).hexdigest() + '"', len(body)
            status, headers = 200, {"Accept-Ranges": "bytes"}
            part = byte_range(self.headers.get("Range"), size) if self.headers.get("If-Range", etag) == etag else None
            if part and part[0] >= size:
                status, body, headers["Content-Range"] = 416, b"", f"bytes */{size}"
            elif part:
                status, body, headers["Content-Range"] = 206, body[slice(*part)], f"bytes {part[0]}-{part[1] - 1}/{size}"
            self._send(status, body, VENDOR_TYPES[name.rpartition(".")[2]], head, headers=headers, etag=etag)

        def _page(self, path, params, head):
            """A shareable page, a badge or the feed (pages.py); a repeater that is not there answers a page too."""
            try:
                body, kind = pages.respond(path, params)
            except APIError as exc:
                if exc.status != 404:
                    raise
                self._send(404, missing, "text/html; charset=utf-8", head)
                return
            private = {"X-Robots-Tag": "noindex"} if kind.startswith(("text/html", "image/")) and path.count("/") > 1 else {}
            self._send(200, body, kind, head, headers={"Cache-Control": FRESH, **private})

        def _live(self, head=False):
            if not live_stores:
                self._respond(404, {"error": "Live feed unavailable"}, head)
                return
            if head:
                self._send(405, b"", "text/plain", head, "GET")
                return
            client, clients = network(self._client()), live_state["clients"]
            with live_state["lock"]:
                full = live_state["streams"] >= live_max or clients.get(client, 0) >= LIVE_PER_CLIENT
                if not full:
                    live_state["streams"] += 1
                    clients[client] = clients.get(client, 0) + 1
            if full:
                self._respond(503, {"error": "Live feed busy"}, head, headers={"Retry-After": "5"})
                return
            try:
                self._stream_live()
            finally:
                with live_state["lock"]:
                    live_state["streams"] -= 1
                    clients[client] -= 1
                    if not clients[client]:
                        del clients[client]

        def _heard(self, params, head=False):
            if not live_stores:
                raise APIError(404, "Live feed unavailable")
            node = params.get("node", "")
            if params.keys() - {"node"} or not 8 <= len(node) <= 64 or any(c not in "0123456789abcdefABCDEF" for c in node):
                raise APIError(400, "heard takes node: 8 to 64 hexadecimal characters of a public key")
            since = time() - HEARD_DAYS * 86400
            items = sorted(({**packet, "feed": name} for name, feed in live_feeds.items()
                            for packet in _visible(feed.heard(node.lower(), since), snapshot.hidden())), key=lambda p: -p["ts"])[:HEARD_LIMIT]
            self._respond(200, {"node": node.lower(), "days": HEARD_DAYS, "data": {"items": items}}, head,
                          headers={"Cache-Control": "no-store"})

        def _stream_live(self):
            feeds = live_feeds
            try:
                latest = {name: feed.latest_id() for name, feed in feeds.items()}
                stream, *parts = self.headers.get("Last-Event-ID", "").split(":")
                cursors = [int(value) for value in parts
                           if value.isascii() and value.isdecimal() and len(value) <= 19]
                resume = (stream == live_stream_id and len(parts) == len(cursors) == len(feeds)
                          and all(max(0, end - 500) <= cursor <= end
                                  for cursor, end in zip(cursors, latest.values())))
                last_ids = dict(zip(feeds, cursors)) if resume else latest.copy()
                initial = [] if resume else [
                    {**packet, "feed": name}
                    for name, feed in feeds.items() for packet in _visible(feed.recent(latest[name]), snapshot.hidden())
                ]
            except Exception:
                self._respond(503, {"error": "Live feed unavailable"}, headers={"Retry-After": "5"})
                return

            def send(event, value, with_cursor=False):
                cursor = ":".join(str(last_ids[name]) for name in feeds)
                event_id = f"id: {live_stream_id}:{cursor}\n" if with_cursor else ""
                payload = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                self.wfile.write(f"{event_id}event: {event}\ndata: {payload}\n\n".encode("utf-8"))
                self.wfile.flush()

            def generated():
                try:
                    return snapshot.read()["meta"].get("generated")
                except APIError:
                    return None

            try:
                self.close_connection = True
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store, no-transform")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                stamp = _file_stamp(snapshot.path)
                send("hello", {"generated": generated(), "last_id": next(iter(latest.values())), "reset": not resume,
                               "packets": initial}, with_cursor=True)
                sent_at = time()
                while not stopped.is_set():
                    backlog = False
                    for name, feed in feeds.items():
                        rows = feed.since(last_ids[name])
                        if rows:
                            last_ids[name] = rows[-1]["id"]
                            if shown := _visible(rows, snapshot.hidden()):
                                send("packets", {"packets": [{**packet, "feed": name} for packet in shown]},
                                     with_cursor=True)
                            sent_at = time()
                        backlog |= len(rows) == 100
                    new_stamp = _file_stamp(snapshot.path)
                    if new_stamp is not None and new_stamp != stamp:
                        stamp = new_stamp
                        send("report", {"generated": generated()})
                        sent_at = time()
                    if time() - sent_at >= 15:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        sent_at = time()
                    if not backlog and stopped.wait(live_poll):
                        return
            except (OSError, ValueError):
                return
            except Exception:
                # A database failure must close the stream so EventSource can reconnect.
                self.log_error("Live database read failed")

        def _read(self, head=False):
            try:
                url = urlsplit(self.path)
                path = url.path.rstrip("/")
                if self._compute(path, head):
                    return
                query = parse_qs(url.query, keep_blank_values=True, max_num_fields=12)
                if any(len(v) != 1 for v in query.values()):
                    raise APIError(400, "Filters cannot be repeated")
                if path in (REACH_PATH, PREFIXES_PATH, HEARD_PATH):
                    if wait := heavy_limiter.allow(network(self._client())):
                        self._respond(429, {"error": "Too many requests"}, head, headers={"Retry-After": str(wait)})
                        return
                if path == "/healthz" and public_origin:
                    meta = snapshot.read()["meta"]
                    age = max(0, round(time() - meta["computed_at"]))
                    last = meta["last_reception"]
                    silence = None if last is None else max(0, round(time() - last))
                    self._respond(200 if age < regional_max_age else 503, {
                        "status": "ok" if age < regional_max_age else "stale",
                        "region": meta["region"].get("code") or meta["region"].get("name"),
                        "analysis_age_seconds": age, "max_analysis_age_seconds": regional_max_age,
                        "last_reception": last, "reception_age_seconds": silence,
                        # apart from status: a feed that stops is no reason to roll a release back
                        "reception": "ok" if silence is not None and silence <= STALE_AFTER else "stale",
                        "hidden_nodes": "failed" if unhidden else "ok",
                    }, head)
                elif path == MCP_PATH:
                    self._mcp(head)
                elif path == LIVE_PATH:
                    self._live(head)
                elif pages.is_route(path):
                    self._page(path, {k: v[0] for k, v in query.items()}, head)
                elif path == HEARD_PATH:
                    self._heard({k: v[0] for k, v in query.items()}, head)
                elif path.removeprefix("/") == SCAN_VIEWER:
                    if SCAN_VIEWER not in scan_pages:
                        raise APIError(404, "Unknown endpoint")
                    self._scan_page(SCAN_VIEWER, head)
                elif path.removeprefix("/") in SCAN_PAGES:
                    if not scan:
                        raise APIError(404, "Street scan is not enabled on this server")
                    self._scan_page(path.removeprefix("/"), head)
                elif path == SCAN_PATH or path.startswith(SCAN_PATH + "/"):
                    self._scan(path, head)
                elif path.removeprefix("/") in docs:
                    self._send(200, docs[path.removeprefix("/")], "text/html; charset=utf-8", head)
                elif not path or path.removeprefix("/") in PUBLIC_FILES or VENDOR_FILE.fullmatch(path.removeprefix("/")):
                    self._static(path.removeprefix("/") or "index.html", head)
                elif path == "/privacy":   # the address the Android app links to (Caddy rewrites it the same way)
                    self._static("privacy.html", head)
                elif path.startswith(HISTORY_PATH + "/"):
                    key = unquote(path[len(HISTORY_PATH) + 1:])
                    self._respond(200, history_data(snapshot, key, {k: v[0] for k, v in query.items()}), head)
                elif path == INCIDENTS_PATH:
                    self._respond(200, incidents_data(snapshot, {k: v[0] for k, v in query.items()}), head)
                elif path == PACKETS_PATH:
                    self._respond(200, packets_data(snapshot, {k: v[0] for k, v in query.items()}), head)
                elif path.startswith(PACKETS_PATH + "/"):
                    key = unquote(path[len(PACKETS_PATH) + 1:])
                    self._respond(200, packet_data(snapshot, key, {k: v[0] for k, v in query.items()}), head)
                elif path == PREFIXES_PATH:
                    self._respond(200, prefixes_data(snapshot, {k: v[0] for k, v in query.items()}), head)
                elif path == REACH_PATH:
                    self._respond(200, reach_data(snapshot, {k: v[0] for k, v in query.items()}), head)
                elif path == f"{PREFIX}/push" and not query:
                    self._respond(200, {"public_key": push.public_key if push else None}, head)
                elif path == PREFIX and not query:
                    self._respond(200, {"version": "v1", "report": f"{PREFIX}/report",
                                       "openapi": OPENAPI_PATH, "documentation": "/api.html",
                                       "mcp": MCP_PATH, "live": LIVE_PATH, "heard": HEARD_PATH, "sections": SECTIONS}, head)
                elif path in (OPENAPI_PATH, "/openapi.json") and not query:
                    self._respond(200, openapi(public_origin or "/", brand), head)
                elif path == f"{PREFIX}/report" and not query:
                    body, etag = snapshot.body()
                    self._send(200, body, "application/json; charset=utf-8", head, etag=etag)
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
            except database.errors():      # the feed reconnects at the next request
                self._respond(503, {"error": "Storage unavailable"}, head, headers={"Retry-After": "5"})

        def log_request(self, code="-", size="-"):
            # the path only: a query string can carry a position (/reach)
            self.log_message('"%s %s" %s %s', self.command, urlsplit(self.path).path, str(code), str(size))

        def _respond(self, status, value, head=False, allow=None, headers=None):
            self._send(status, json_bytes(value), "application/json; charset=utf-8", head, allow, headers=headers)

        def _send(self, status, body, content_type, head, allow=None, cors=False, headers=None, etag=None):
            private = headers and headers.get("Cache-Control") == "no-store"
            etag = etag or '"' + hashlib.sha256(body).hexdigest() + '"'
            if not private and status in (200, 206) and self.command in ("GET", "HEAD") and self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                self.send_header("ETag", etag)
                self.end_headers()
                return
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            if not headers or "Cache-Control" not in headers:
                self.send_header("Cache-Control", "no-cache")
            if status in (200, 206) and not private:
                self.send_header("ETag", etag)
            if allow:
                self.send_header("Allow", allow)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            if cors:
                for k, v in CORS.items():
                    self.send_header(k, v)
                self.send_header("Access-Control-Max-Age", "86400")
            self.end_headers()
            if not head:
                self.wfile.write(body)

    with ThreadingHTTPServer((host, port), Handler) as server:
        if push:
            Thread(target=publish, daemon=True).start()
        if compute:
            Thread(target=sweep_compute, daemon=True).start()
        if images:
            Thread(target=sweep_images, daemon=True).start()
        if getattr(snapshot, "blocklist", None) is not None:
            Thread(target=hide, daemon=True).start()
        Thread(target=forget_addresses, daemon=True).start()
        if jobs:
            Thread(target=housekeeping, daemon=True).start()
        try:
            server.serve_forever()
        finally:
            stopped.set()
            for feed in live_feeds.values():
                feed.close()
