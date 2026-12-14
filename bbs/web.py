"""HTTP side of the BBS: public read-only pages and API, private moderation behind a server-side session."""
import hashlib
import hmac
import json
import logging
import os
import re
import time
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .feeds import CITIES, describe

STATIC = Path(__file__).with_name("static")
FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
         "/app.css": ("app.css", "text/css; charset=utf-8")}
COOKIE = "__Host-bbs"
MAX_BODY = 8192
MAX_NEWS = 2000
LOGIN_LIMIT = (10, 900)  # failed logins allowed per window, all visitors together (no address is kept)
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                               "img-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}
log = logging.getLogger("bbs")


def hash_password(password, salt=None):
    salt = salt or os.urandom(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${key.hex()}"


def check_password(password, stored):
    try:
        scheme, salt, _key = stored.split("$")
    except (AttributeError, ValueError):
        return False
    return scheme == "scrypt" and hmac.compare_digest(hash_password(password, bytes.fromhex(salt)), stored)


class App:
    def __init__(self, store, bbs, radio, admin_hash, origin="", sim_api=False):
        self.store, self.bbs, self.radio = store, bbs, radio
        self.admin_hash = admin_hash
        self.origin = origin.rstrip("/")
        self.sim_api = sim_api and radio.kind == "simulated"
        self.failures = []

    def health(self):
        feeds = self.bbs.feeds.updated if self.bbs.feeds else None
        return {"web": "ok", "radio": {**self.radio.status(), "replies": "on" if self.bbs.replies_on() else "off"},
                "feeds": feeds}

    def login_allowed(self):
        now = time.time()
        self.failures = [t for t in self.failures if t > now - LOGIN_LIMIT[1]]
        return len(self.failures) < LOGIN_LIMIT[0]


class Handler(BaseHTTPRequestHandler):
    server_version = "bbs"
    sys_version = ""
    app: App = None

    def log_message(self, *args):
        pass  # the default access log writes client addresses

    # Responses -------------------------------------------------------------
    def send(self, status, body=b"", ctype="application/json", extra=()):
        self.send_response(status)
        for key, value in HEADERS.items():
            self.send_header(key, value)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in extra:
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, status, data, extra=()):
        self.send(status, json.dumps(data, ensure_ascii=False).encode(), extra=extra)

    # Requests ----------------------------------------------------------------
    def token(self):
        jar = cookies.SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except cookies.CookieError:
            return None
        return jar[COOKIE].value if COOKIE in jar else None

    def admin(self):
        return self.app.store.valid_session(self.token())

    def body(self):
        if self.headers.get_content_type() != "application/json":
            return None  # also forces a CORS preflight on any cross-site attempt
        size = int(self.headers.get("Content-Length") or 0)
        if size > MAX_BODY:
            return None
        try:
            data = json.loads(self.rfile.read(size) or b"{}")
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    def same_origin(self):
        origin = self.headers.get("Origin")
        return origin is None or (self.app.origin and origin == self.app.origin)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path, _, query = self.path.partition("?")
        app = self.app
        if path in FILES:
            name, ctype = FILES[path]
            return self.send(200, (STATIC / name).read_bytes(), ctype)
        if path == "/healthz":
            return self.json(200, app.health())
        if path == "/healthz/radio":
            radio = app.health()["radio"]
            return self.json(200 if radio["state"] == "connected" else 503, radio)
        if path == "/api/posts":
            params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
            kind = params.get("kind") if params.get("kind") in {"news", "board"} else None
            page = int(params["page"]) if params.get("page", "").isdigit() and int(params["page"]) > 0 else 1
            items = app.store.published(limit=21, offset=(page - 1) * 20, kind=kind)
            return self.json(200, {"items": items[:20], "more": len(items) > 20, "page": page})
        if path == "/api/rss":
            items = app.bbs.feeds.items if app.bbs.feeds else []
            return self.json(200, {"items": items[:60]})
        if path == "/api/meteo":
            weather = app.bbs.feeds.weather if app.bbs.feeds else {}
            return self.json(200, {"cities": [{"key": k, "name": CITIES[k][0], **w, "sky": describe(w["code"])}
                                              for k, w in weather.items()], "credit": "Open-Meteo.com (CC BY 4.0)"})
        match = re.fullmatch(r"/api/posts/(\d{1,9})", path)
        if match:
            item = app.store.post(int(match[1]))
            return self.json(200, item) if item else self.json(404, {"error": "introuvable"})
        if path == "/api/admin/state":
            if not self.admin():
                return self.json(401, {"error": "connexion requise"})
            return self.json(200, {"pending": app.store.pending(), **app.health()})
        return self.json(404, {"error": "introuvable"})

    def do_POST(self):
        app = self.app
        path = self.path.partition("?")[0]
        if not self.same_origin():
            return self.json(403, {"error": "origine refusée"})
        data = self.body()
        if data is None:
            return self.json(400, {"error": "requête invalide"})
        if path == "/api/admin/login":
            if not app.login_allowed():
                return self.json(429, {"error": "trop d'essais, réessayez plus tard"})
            if not check_password(str(data.get("password", "")), app.admin_hash):
                app.failures.append(time.time())
                log.warning("web: failed admin login")
                return self.json(401, {"error": "mot de passe refusé"})
            token = app.store.new_session()
            log.info("web: admin login")
            cookie = f"{COOKIE}={token}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=43200"
            return self.json(200, {"ok": True}, extra=[("Set-Cookie", cookie)])
        if path == "/api/sim/dm" and app.sim_api:
            replies = app.radio.deliver(str(data.get("sender", ""))[:64], str(data.get("text", ""))[:200],
                                        data.get("sender_ts"))
            return self.json(200, {"replies": replies})
        if not self.admin():
            return self.json(401, {"error": "connexion requise"})
        # Every route below is admin only.
        if path == "/api/admin/logout":
            app.store.end_session(self.token())
            return self.json(200, {"ok": True}, extra=[("Set-Cookie", f"{COOKIE}=; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=0")])
        match = re.fullmatch(r"/api/admin/posts/(\d{1,9})/(publish|reject|delete)", path)
        if match:
            post_id, action = int(match[1]), match[2]
            done = app.store.delete(post_id) if action == "delete" else app.store.decide(
                post_id, "published" if action == "publish" else "rejected")
            log.info("web: admin %s", action)
            return self.json(200 if done else 404, {"ok": done})
        if path == "/api/admin/news":
            body = str(data.get("body") or "").strip()
            if not body or len(body) > MAX_NEWS:
                return self.json(400, {"error": f"texte vide ou plus long que {MAX_NEWS} caractères"})
            return self.json(200, {"id": app.store.add_post("news", body, "web", "published")})
        if path == "/api/admin/radio":
            if data.get("replies") not in {"on", "off"}:
                return self.json(400, {"error": "replies: on ou off"})
            app.store.set_setting("radio_replies", data["replies"])
            log.info("web: radio replies %s", data["replies"])
            return self.json(200, app.health())
        if path == "/api/admin/advert":
            try:
                # zero-hop ({"flood": false}) reaches only radios in direct range: enough for a bench test
                return self.json(200, {"advert": app.radio.advert(flood=data.get("flood", True) is not False)})
            except Exception as exc:
                return self.json(503, {"error": f"radio indisponible ({type(exc).__name__})"})
        return self.json(404, {"error": "introuvable"})


def serve(app, host, port):
    handler = type("BoundHandler", (Handler,), {"app": app})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server
