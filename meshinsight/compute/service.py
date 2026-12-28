"""Coordinator routes. Worker tokens never grant access to owner routes."""
from __future__ import annotations

import base64
import binascii
import hmac
import json
from os import environ
from pathlib import Path
import re
from urllib.parse import urlsplit

from .. import database
from ..render import theme_css
from ..s3 import S3, S3Error
from . import grid, mesh, tasks
from .store import (BLOB_LEASE, CREDENTIAL, JOB_ID, PRIVATE_CATEGORIES, QueueError, Store, private_kernel,
                    private_result_key)

ADMIN = "/admin"
WORKER = "/api/compute/v1"
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self';"
                               " font-src 'self' data:; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}
WEB = Path(__file__).resolve().parents[1] / "web"
ADMIN_ASSETS = {
    ADMIN: ("compute-admin.html", "text/html"),
    ADMIN + "/app.js": ("compute-admin.js", "text/javascript"),
    ADMIN + "/style.css": ("compute-admin.css", "text/css"),
    ADMIN + "/support.js": ("support-admin.js", "text/javascript"),
    ADMIN + "/theme.css": ("theme.css", "text/css"),
    ADMIN + "/theme.js": ("theme.js", "text/javascript"),
    ADMIN + "/archivo.woff2": ("vendor/archivo.woff2", "font/woff2"),
}
WORKER_OPERATIONS = {"claim", "heartbeat", "upload", "result", "fail", "enroll"}
# `curl -fsSL https://bemeshlink.app/worker-install | sh` installs and enrolls a worker.
INSTALL = "/worker-install"


SECRET = re.compile(r"[A-Za-z0-9_-]{43,128}")


def admin_configured():
    """Whether this server has a control room its owner can open."""
    return environ.get("BEMESH_COMPUTE_ENABLED") == "1" and bool(SECRET.fullmatch(environ.get("BEMESH_COMPUTE_ADMIN_SECRET", "")))


def store_from_env():
    return Store(environ.get("BEMESH_COMPUTE_SQLITE"))


def spaces_from_env():
    options = [environ.get("BEMESH_COMPUTE_" + key, "") for key in ("S3_ENDPOINT", "S3_BUCKET",
               "S3_KEY", "S3_SECRET", "S3_REGION")]
    if not all(options) or urlsplit(options[0]).scheme != "https":
        raise ValueError("Configurez un bucket S3 privé dédié au pilote")
    # Spaces takes virtual hosts; a self-hosted S3 behind one hostname (Garage) takes "path".
    return S3(*options, addressing=environ.get("BEMESH_COMPUTE_S3_ADDRESSING") or "virtual")


def is_route(path):
    return path == INSTALL or any(path == prefix or path.startswith(prefix + "/") for prefix in (ADMIN, WORKER))


def from_environment():
    if environ.get("BEMESH_COMPUTE_ENABLED") != "1":
        return None
    host = environ.get("BEMESH_COMPUTE_WORKER_HOST", "")
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]+\.[a-z]{2,}", host):
        raise ValueError("Configurez un hôte HTTPS dédié aux workers")
    secret = environ.get("BEMESH_COMPUTE_ADMIN_SECRET", "")
    if not SECRET.fullmatch(secret):
        raise ValueError("Configurez un secret propriétaire aléatoire (32 octets minimum)")
    return Service(store_from_env(), spaces_from_env(), host, secret)


class Service:
    def __init__(self, store, artifacts, worker_host, admin_secret):
        from ..api import RateLimiter
        self.store, self.artifacts = store, artifacts
        self.worker_host, self.admin_secret = worker_host, admin_secret
        self.worker_limit = RateLimiter(240)
        self.admin_limit = RateLimiter(90)
        self.enroll_limit = RateLimiter(5)

    def serve(self, handler, path, head=False):
        wait = (self.worker_limit if path.startswith(WORKER) else self.admin_limit).allow(handler._client())
        if wait:
            handler._respond(429, {"error": "Trop de requêtes"}, head, headers={**HEADERS, "Retry-After": str(wait)})
            return
        try:
            if path == INSTALL:
                if handler.command not in ("GET", "HEAD"):
                    raise QueueError(405, "Méthode non autorisée")
                # Plain text so a browser shows the script that `curl | sh` would run.
                handler._send(200, (WEB / "install-worker.sh").read_bytes(), "text/plain; charset=utf-8", head,
                              headers={**HEADERS, "Cache-Control": "no-cache"})
                return
            if path == ADMIN or path.startswith(ADMIN + "/"):
                if self.worker_host == handler.headers.get("Host", "").partition(":")[0].lower():
                    raise QueueError(404, "Route inconnue")
                self.admin(handler, path, head)
            else:
                if self.worker_host != handler.headers.get("Host", "").partition(":")[0].lower():
                    raise QueueError(404, "Route inconnue")
                self.worker(handler, path)
        except QueueError as exc:
            headers = dict(HEADERS)
            if exc.status == 401 and (path == ADMIN or path.startswith(ADMIN + "/")):
                headers["WWW-Authenticate"] = 'Basic realm="BeMeshLink administration", charset="UTF-8"'
            handler._respond(exc.status, {"error": str(exc)}, head, headers=headers)
        except (S3Error, OSError) + database.errors():
            handler._respond(503, {"error": "Service de calcul indisponible"}, head, headers=HEADERS)

    @staticmethod
    def body(handler, limit=tasks.MAX_RESULT):
        if handler.headers.get("Transfer-Encoding") or len(handler.headers.get_all("Content-Length", [])) != 1:
            raise QueueError(400, "Longueur de requête requise")
        try:
            size = int(handler.headers["Content-Length"])
        except (TypeError, ValueError):
            raise QueueError(400, "Longueur invalide") from None
        if not 0 < size <= limit:
            raise QueueError(413, "Corps de requête trop grand")
        if handler.headers.get_content_type() != "application/json":
            raise QueueError(415, "Envoyez du JSON")
        try:
            result = json.loads(handler.rfile.read(size))
        except (ValueError, RecursionError):
            raise QueueError(400, "JSON invalide") from None
        if not isinstance(result, dict):
            raise QueueError(400, "Objet JSON requis")
        return result

    def admin(self, handler, path, head):
        auth = handler.headers.get("Authorization", "")
        try:
            basic = base64.b64decode(auth[6:], validate=True) if auth.startswith("Basic ") else b""
        except (binascii.Error, ValueError):
            basic = b""
        if not hmac.compare_digest(basic, f"owner:{self.admin_secret}".encode("ascii")):
            raise QueueError(401, "Identifiants propriétaire requis")
        if handler.command in ("GET", "HEAD"):
            if path == ADMIN + "/site":
                handler._respond(200, handler.site_status(), head, headers=HEADERS)
                return
            if path == ADMIN + "/privacy":
                handler._respond(200, handler.privacy_admin() or {}, head, headers=HEADERS)
                return
            if path == ADMIN + "/support" or path.startswith(ADMIN + "/support/"):
                self.support(handler, path, head=head)
                return
            if path == ADMIN + "/state":
                handler._respond(200, self.store.dashboard(), head, headers=HEADERS)
                return
            if path in ADMIN_ASSETS:
                file, content_type = ADMIN_ASSETS[path]
                charset = "" if content_type.startswith("font/") else "; charset=utf-8"
                content = theme_css(font=False).encode() if file == "theme.css" else (WEB / file).read_bytes()     # its face is a file here
                handler._send(200, content, content_type + charset, head, headers=HEADERS)
                return
        # No invitations: workers enroll themselves (POST /api/compute/v1/enroll); the owner
        # keeps the kill switches (community flag, pauses) and per-worker suspend/revoke.
        if handler.command == "POST" and path in (ADMIN + "/control", ADMIN + "/privacy", ADMIN + "/support"):
            # Reject browser cross-origin writes, including simple HTML form submissions.
            origin = handler.headers.get("Origin")
            if handler.headers.get("X-BeMesh-Admin") != "1" or (origin and origin != "https://" + handler.headers["Host"]):
                raise QueueError(403, "Origine de l’action refusée")
            if path == ADMIN + "/support":
                self.support(handler, path, self.body(handler, 65536))
                return
            body = self.body(handler)
            if path == ADMIN + "/privacy":
                try:
                    result = handler.privacy_admin(body)
                except ValueError as exc:
                    raise QueueError(400, "Donnez une clé publique complète et une action connue") from exc
                if result is None:
                    raise QueueError(404, "Aucune base de paquets sur ce serveur")
                handler._respond(200, result, headers=HEADERS)
                return
            action, target = body.get("action"), body.get("target")
            if not isinstance(action, str) or not isinstance(target, str) or len(target) > 64:
                raise QueueError(400, "Paramètres d’action invalides")
            self.store.control(action, target, body.get("enabled"))
            handler._respond(200, {"ok": True}, headers=HEADERS)
            return
        raise QueueError(404, "Route inconnue")

    @staticmethod
    def support(handler, path, body=None, head=False):
        """The inbox of support.py; its refusals have a code the page explains."""
        from ..api import APIError
        thread = path.removeprefix(ADMIN + "/support").strip("/")
        if thread and not (thread.isascii() and thread.isdecimal() and len(thread) <= 12):
            raise QueueError(404, "Route inconnue")
        try:
            handler._respond(200, handler.support_admin(int(thread) if thread else None, body), head, headers=HEADERS)
        except APIError as exc:
            handler._respond(exc.status, {"error": str(exc), "code": getattr(exc, "code", None)}, head, headers=HEADERS)

    def worker(self, handler, path):
        operation = path.removeprefix(WORKER + "/")
        if handler.command in ("GET", "HEAD") and operation == "bootstrap":
            # Public, no secret: lets install-worker.sh configure a machine from the domain alone.
            handler._respond(200, {"origin": "https://" + self.worker_host, "space_host": self.artifacts.host()},
                             handler.command == "HEAD", headers=HEADERS)
            return
        if handler.command != "POST" or operation not in WORKER_OPERATIONS:
            raise QueueError(404, "Route inconnue")
        if operation == "enroll":
            if self.enroll_limit.allow(handler._client()):
                raise QueueError(429, "Trop d’inscriptions, réessayez plus tard")
            body = self.body(handler)
            if set(body) - {"resource"} or body.get("resource", "cpu") not in ("cpu", "gpu"):
                raise QueueError(400, "Requête d’inscription invalide")
            handler._respond(200, self.store.enroll(body.get("resource", "cpu")), headers=HEADERS)
            return
        token = handler.headers.get("Authorization", "").removeprefix("Bearer ")
        if not CREDENTIAL.fullmatch(token) or not handler.headers.get("Authorization", "").startswith("Bearer "):
            raise QueueError(401, "Jeton invalide")
        body = self.body(handler, grid.MAX_RESULT if operation == "result" else tasks.MAX_RESULT)
        if operation == "claim":
            # 2.47 workers send {}; 2.48 workers declare their slots and tile kernels.
            if set(body) - {"capabilities"}:
                raise QueueError(400, "Requête de prise invalide")
            job = self.store.claim(token, body.get("capabilities"))
            if job:
                now = self.store.clock()
                ttl = int(job.pop("expires") - now)
                if ttl < 1:
                    raise QueueError(409, "Bail périmé")
                key = job.pop("input_key")
                if "task" in job:
                    # Content-addressed inputs: a worker downloads only the blobs it has not cached.
                    job["blobs"] = {digest: self.artifacts.presign("GET", grid.blob_key(digest), ttl, now=now)
                                    for digest in job["task"]["blobs"]}
                else:
                    job["input_url"] = self.artifacts.presign("GET", key, ttl, now=now)
                if job.get("private"):      # a trusted worker uploads its result for the whole runtime
                    job["result_url"] = self.artifacts.presign("PUT", private_result_key(job["id"], job["lease"]),
                                                               job["max_seconds"] + 60, now=now)
            # The kernels in service: a worker built from other code knows to update. Private ones
            # follow the release, so a trusted worker left on an older one gets no training or plan.
            kernels = {grid.CATEGORY: grid.KERNEL, mesh.CATEGORY: mesh.KERNEL, **{c: private_kernel(c) for c in PRIVATE_CATEGORIES}}
            handler._respond(200, {"job": job, "kernels": kernels}, headers=HEADERS)
            return
        job, lease = body.get("id"), body.get("lease")
        if (not isinstance(job, str) or not JOB_ID.fullmatch(job) or not isinstance(lease, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{43}", lease)):
            raise QueueError(400, "Identifiant de tâche ou bail invalide")
        if operation == "heartbeat":
            self.store.heartbeat(token, job, lease)
        elif operation == "upload":
            # A volunteer's URL is signed for the exact size it announces: it can store nothing larger.
            size = body.get("size")
            if type(size) is not int or not 0 < size <= mesh.MAX_RESULT:
                raise QueueError(413, "Résultat hors limites")
            self.store.held(token, job, lease)
            url = self.artifacts.presign("PUT", private_result_key(job, lease), BLOB_LEASE + 60,
                                         headers={"Content-Length": size}, now=self.store.clock())
            handler._respond(200, {"url": url}, headers=HEADERS)
            return
        elif operation == "fail":
            self.store.fail(token, job, lease)
        else:
            self.store.submit(token, job, lease, body.get("result"), self.artifacts.put)
        handler._respond(200, {"ok": True}, headers=HEADERS)
