"""The "my node" page and its API (serve): the owner of a node hides, shows, exports or erases it, proving the
key with one advert signed by the radio (privacy.py), without an account. A repeater is claimed the same way
(repeaters.py). The publisher's side of the same list (/admin/privacy) is served by the control room (compute/service.py)."""
from __future__ import annotations

import hmac
import json
import secrets
import time
from contextlib import closing
from pathlib import Path
from threading import Lock

from . import database, privacy
from .api import APIError, RateLimiter, network
from .feedback import HEADERS, PAGE_HEADERS, Feedback
from .repeaters import active as repeaters_active

API = "/api/v1/privacy"
PAGES = {"fr": "/noeud", "nl": "/mijn-node", "en": "/node"}
ALIASES = {"/mon-noeud": "fr"}
PER_NETWORK = 10            # unproven requests one network may hold: its next one replaces its oldest
EXPORT_ROWS = 50_000        # each list of a downloaded export; the publisher's command has no limit


class MyNode:
    def __init__(self, path, blocklist, cfg, states=(), wardrive_db=None, brand="BeMeshLink", origin="", repeaters_db=None):
        from .render import render_node
        self.path, self.blocklist, self.states, self.wardrive_db = Path(path), blocklist, tuple(states), wardrive_db
        self.repeaters_db, self.claims = repeaters_db, repeaters_active(cfg)
        self.settings = cfg["privacy"]
        self.delay = float(self.settings["erase_delay_days"]) * 86400
        if not 0 <= self.delay < float("inf"):
            raise ValueError("privacy.erase_delay_days must be 0 or more")
        with closing(self.connect()):       # its tables exist, or the service does not start
            pass
        pages = {lang: render_node(lang, cfg, brand, origin).encode("utf-8") for lang in PAGES}
        self.pages = {path: pages[lang] for lang, path in PAGES.items()} | {path: pages[lang] for path, lang in ALIASES.items()}
        self.reads, self.writes, self.exports = RateLimiter(120), RateLimiter(6), RateLimiter(3)
        # who asked, in memory only and under a secret of this process: {request: (network's fingerprint, when)}
        self.secret, self.asked, self.lock = secrets.token_bytes(32), {}, Lock()

    def connect(self):
        return privacy.connect(self.path)

    @staticmethod
    def is_route(path):
        path = path.rstrip("/")
        return path in ALIASES or path in PAGES.values() or path == API or path.startswith(API + "/")

    def serve(self, handler, path, head=False):
        try:
            self._serve(handler, path.rstrip("/"), head)
        except APIError as exc:
            handler._respond(exc.status, {"error": str(exc)}, head, headers=HEADERS)
        except (OSError, *database.errors()):
            handler._respond(503, {"error": "Storage unavailable"}, head, headers={**HEADERS, "Retry-After": "30"})

    def _serve(self, handler, path, head):
        if self.settings["self_service"] is not True:
            raise APIError(404, "Self-service is not enabled on this server")
        read = handler.command in ("GET", "HEAD")
        if path in self.pages:
            if not read:
                raise APIError(405, "Only GET and HEAD are supported")
            handler._send(200, self.pages[path], "text/html; charset=utf-8", head, headers=PAGE_HEADERS)
            return
        if handler.command not in ("GET", "HEAD", "POST"):
            raise APIError(405, "Only GET, HEAD and POST are supported")
        parts, client, now = path[len(API):].strip("/").split("/"), network(handler._client()), time.time()
        if (self.reads if read else self.writes).allow(client):
            raise APIError(429, "Too many requests")
        if parts == ["requests"] and not read:
            body = Feedback._body(handler)
            try:
                key = privacy.key_of(body.get("key", ""))
            except ValueError as exc:
                raise APIError(400, str(exc)) from None
            if body.get("action") not in privacy.ACTIONS or body["action"] == "claim" and not self.claims:
                raise APIError(400, "Invalid action")
            who = hmac.digest(self.secret, client.encode(), "sha256")
            with self.lock, closing(self.connect()) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                # a hidden node answers like one never heard, which its own advert will describe (privacy.prove)
                if body["action"] == "claim" and conn.execute(
                        "SELECT 1 FROM nodes WHERE pubkey=? AND adv_type NOT IN (?,?) AND pubkey NOT IN (SELECT pubkey FROM blocked)",
                        (key, *privacy.CLAIMED_TYPES)).fetchone():
                    raise APIError(400, "Only a repeater or a room server can be claimed")
                self.asked = {i: seen for i, seen in self.asked.items() if now - seen[1] < privacy.CODE_TTL_S}
                mine = [i for i, seen in self.asked.items() if seen[0] == who]      # oldest first
                try:
                    made = privacy.create_request(conn, key, body["action"], now, self.delay, mine[:max(0, len(mine) - PER_NETWORK + 1)])
                except OverflowError:
                    raise APIError(503, "Too many open requests, try again tomorrow") from None
                self.asked[made["id"]] = who, now
            handler._respond(200, made, headers=HEADERS)
            return
        if read and len(parts) in (2, 3) and parts[0] == "requests" and parts[2:] in ([], ["export"]):
            auth = handler.headers.get("Authorization", "")
            with closing(self.connect()) as conn:
                request = privacy.request_of(conn, parts[1], auth[7:] if auth.startswith("Bearer ") else "")
                if request is None:
                    raise APIError(404, "Unknown request")
                hidden = request["key"] in privacy.blocked(conn)
            if len(parts) == 2:
                # whether the node is hidden is told to its proven owner only
                handler._respond(200, {**request, **({"hidden": hidden} if request["state"] != "open" else {})}, head, headers=HEADERS)
                return
            if request["action"] != "export" or request["state"] != "done" or request["expires"] < now:
                raise APIError(403, "This export has not been proven by the node, or it has expired")
            if self.exports.allow(client):
                raise APIError(429, "Too many requests")
            doc = privacy.export(request["key"], self.path, self.states, self.wardrive_db, now, EXPORT_ROWS, self.repeaters_db)
            handler._send(200, json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                          "application/json; charset=utf-8", head,
                          headers={**HEADERS, "Content-Disposition": f'attachment; filename="node-{request["key"][:8]}.json"'})
            return
        raise APIError(404, "Unknown endpoint")

    def admin(self, body=None) -> dict:
        """The publisher's list, requests and erasure queue; ``body`` {action, key} changes it first. An erasure
        is only queued here: deleting takes minutes on millions of receptions, the queue job does it."""
        now = time.time()
        with closing(self.connect()) as conn, conn:
            if body is not None:
                key, action = privacy.key_of(body.get("key", "")), body.get("action")
                if action == "block":
                    privacy.block(conn, key, "owner", now)
                elif action == "unblock":
                    privacy.unblock(conn, key, now)
                elif action == "erase":
                    privacy.queue_erase(conn, key, now)
                else:
                    raise ValueError("unknown action")
            rows = conn.execute("SELECT b.pubkey, b.since, b.origin, n.name FROM blocked b LEFT JOIN nodes n ON n.pubkey=b.pubkey"
                                " ORDER BY b.since DESC").fetchall()
            out = {"blocked": [dict(zip(("key", "since", "origin", "name"), row)) for row in rows],
                   "requests": privacy.requests(conn), "self_service": self.settings["self_service"] is True,
                   "erase_queue": self.settings["erase_queue"] is True, "erase_delay_days": self.settings["erase_delay_days"]}
        if body is not None:
            self.blocklist.refresh()
        return out
