"""python -m status: measure every minute, and serve the page."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .page import ASSETS, VERSION, WORDS, render
from .probes import measure
from .store import MISSED, PERIOD, Store

log = logging.getLogger("status")
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; connect-src 'self'; "
                               "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "strict-origin-when-cross-origin", "Strict-Transport-Security": "max-age=31536000",
}
PATHS = {words["path"]: lang for lang, words in WORDS.items()}


class Pages:
    """The page of each language, drawn at most every few seconds however many people read it."""
    KEEP = 5

    def __init__(self, store, clock=time.time):
        self.store, self.clock, self.lock, self.drawn = store, clock, threading.Lock(), {}

    def get(self, lang):
        with self.lock:
            at, body = self.drawn.get(lang, (0, b""))
            now = self.clock()
            if not 0 <= now - at < self.KEEP:
                body = render(self.store.snapshot(now), lang).encode()
                self.drawn[lang] = now, body
            return body

    def health(self):
        with self.store.lock:
            last = self.store.db.execute("SELECT max(ts) FROM checks").fetchone()[0]
        return last is not None and self.clock() - last <= MISSED


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version, timeout = "status", "", 15
    pages: Pages

    def log_message(self, *args):
        pass        # the default access log writes client addresses

    def send(self, status, body, kind, cache="no-cache"):
        self.send_response(status)
        for name, value in {**HEADERS, "Content-Type": kind, "Content-Length": len(body), "Cache-Control": cache}.items():
            self.send_header(name, str(value))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        path = self.path.partition("?")[0]
        asset = ASSETS.get(path.removeprefix(f"/static/{VERSION}/"))
        if path in PATHS:
            self.send(200, self.pages.get(PATHS[path]), "text/html; charset=utf-8")
        elif asset:
            self.send(200, *asset, "public, max-age=31536000, immutable")
        elif path == "/healthz":
            fine = self.pages.health()
            self.send(200 if fine else 503, json.dumps({"measuring": fine}).encode(), "application/json", "no-store")
        elif path == "/robots.txt":
            self.send(200, b"User-agent: *\nAllow: /\n", "text/plain; charset=utf-8")
        else:
            self.send(404, b"Not found\n", "text/plain; charset=utf-8")

    do_HEAD = do_GET


def serve(store, host, port, clock=time.time):
    handler = type("Handler", (Handler,), {"pages": Pages(store, clock)})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name="web", daemon=True).start()
    return server


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    store = Store(os.environ.get("STATUS_DB", "/data/status.sqlite3"))
    serve(store, os.environ.get("STATUS_HOST", "127.0.0.1"), int(os.environ.get("STATUS_PORT", "8795")))
    log.info("serving, one round every %d s", PERIOD)
    while True:     # an error here ends the process on purpose: Docker starts it again, and a stopped loop would only be a stale page
        started = time.time()
        results = measure()
        if results:
            store.record(started, results)
        else:
            log.warning("no network here: this minute is not counted")
        if bad := {name: result.reason for name, result in results.items() if result.state}:
            log.info("%s", bad)
        time.sleep(max(0.0, PERIOD - time.time() % PERIOD))


if __name__ == "__main__":
    main()
