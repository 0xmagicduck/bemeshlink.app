"""Unprivileged, outbound-only worker client."""
from __future__ import annotations

import json
import os
from pathlib import Path
import random
import signal
import sys
from threading import Event, Thread
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .. import __version__
from . import tasks
from .service import WORKER

USER_AGENT = f"BeMeshLink-worker/{__version__}"
ALIVE = Path(os.environ.get("BEMESH_WORKER_ALIVE_FILE", "/tmp/bemesh-worker.alive"))
# Waits in seconds. A suspended or revoked token is retried slowly rather than exiting,
# so a container restart policy cannot turn it into a tight loop and a resume needs no action.
IDLE, BUSY, REFUSED, CLOSED, BACKOFF_MAX = 5, 1, 600, 60, 300


def log(message):
    print(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), message, flush=True)


def retry_after(exc, default):
    try:
        return min(BACKOFF_MAX, max(1, int(exc.headers.get("Retry-After", default))))
    except (AttributeError, TypeError, ValueError):
        return default


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Worker:
    def __init__(self, origin, token, resource, *, loopback=False):
        url = urlsplit(origin)
        if (not url.hostname or url.username or url.password or url.path or url.query or url.fragment
                or (url.scheme != "https" and not (loopback and url.scheme == "http" and url.hostname == "127.0.0.1"))
                or resource not in ("cpu", "gpu")):
            raise ValueError("Hôte HTTPS ou type de worker invalide")
        self.origin, self.token, self.resource = origin, token, resource
        self.loopback = loopback
        self.http = build_opener(NoRedirect())
        self.done = 0

    def request(self, operation, value):
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
                   "User-Agent": USER_AGENT}
        request = Request(self.origin + WORKER + "/" + operation, tasks.encode(value), headers)
        with self.http.open(request, timeout=15) as result:
            return json.loads(result.read(16_384))

    def download(self, job):
        url = urlsplit(job["input_url"])
        if url.scheme != "https" and not (self.loopback and url.scheme == "http" and url.hostname == "127.0.0.1"):
            raise ValueError("URL de l’objet non sécurisée")
        with self.http.open(Request(job["input_url"], headers={"User-Agent": USER_AGENT}), timeout=15) as response:
            raw = response.read(tasks.MAX_INPUT + 1)
        if len(raw) > tasks.MAX_INPUT or tasks.digest(raw) != job["input_hash"]:
            raise ValueError("Objet incomplet ou modifié")
        return json.loads(raw)

    def run_once(self, stop):
        job = self.request("claim", {})["job"]
        if not job:
            return False
        lease = {"id": job["id"], "lease": job["lease"]}
        done, lost = Event(), Event()

        def renew():
            while not done.wait(job["lease_seconds"] / 3):
                if stop.is_set():
                    break
                try:
                    self.request("heartbeat", lease)
                except (OSError, ValueError):
                    lost.set()
                    break

        heartbeat = Thread(target=renew, daemon=True)
        heartbeat.start()
        started = time.monotonic()
        try:
            if job["category"] != tasks.CATEGORY or job["resource"] != self.resource:
                raise ValueError("Tâche incompatible")
            result = tasks.execute(self.download(job), self.resource)
        except Exception as exc:
            log(f"tâche {job['id'][:12]} en échec : {type(exc).__name__}")
            if not (stop.is_set() or lost.is_set()):
                self.request("fail", lease)
            return True
        finally:
            done.set()
        if lost.is_set():
            log(f"tâche {job['id'][:12]} abandonnée : bail perdu")
        elif not stop.is_set():
            self.request("result", {**lease, "result": result})
            self.done += 1
            log(f"tâche {job['id'][:12]} envoyée en {time.monotonic() - started:.2f} s ({self.done} depuis le démarrage)")
        return True

    def run(self, stop):
        log(f"{USER_AGENT} ({self.resource}) vers {self.origin}")
        failures = 0
        state = None
        while not stop.is_set():
            alive()
            try:
                ran = self.run_once(stop)
                failures = 0
                if state != "ok":
                    log("connecté au coordinateur")
                    state = "ok"
                stop.wait(BUSY if ran else IDLE)
            except HTTPError as exc:
                failures += 1
                if exc.code == 401:
                    if state != 401:
                        log("jeton refusé (worker suspendu ou révoqué) : nouvel essai toutes les 10 min")
                    state = 401
                    stop.wait(REFUSED)
                elif exc.code == 403:
                    if state != 403:
                        log("mode bénévole fermé par le propriétaire : en attente de réouverture")
                    state = 403
                    stop.wait(CLOSED)
                elif exc.code in (409, 422):
                    log(f"résultat refusé par le coordinateur (HTTP {exc.code})")
                    stop.wait(IDLE)
                else:
                    state = exc.code
                    wait = retry_after(exc, self.backoff(failures))
                    log(f"coordinateur indisponible (HTTP {exc.code}) : nouvel essai dans {wait} s")
                    stop.wait(wait)
            except (URLError, OSError, ValueError) as exc:
                failures += 1
                state = "network"
                wait = self.backoff(failures)
                log(f"coordinateur ou objet inaccessible ({type(exc).__name__}) : nouvel essai dans {wait} s")
                stop.wait(wait)
        log("arrêt demandé")

    @staticmethod
    def backoff(failures):
        # Exponential with jitter, so a fleet does not reconnect in step after an outage.
        return int(min(BACKOFF_MAX, 10 * 2 ** min(failures - 1, 5)) * random.uniform(0.5, 1.0)) + 1


def alive():
    # Docker HEALTHCHECK reads this file's age; /tmp is the worker's only writable mount.
    try:
        ALIVE.touch()
    except OSError:
        pass


def healthy(max_age=900):
    try:
        return time.time() - ALIVE.stat().st_mtime < max_age
    except OSError:
        return False


def main():
    if sys.argv[1:] == ["--healthcheck"]:
        raise SystemExit(0 if healthy() else 1)
    if os.geteuid() == 0:
        raise SystemExit("Exécutez le worker sans privilèges root")
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    token = Path(os.environ["BEMESH_WORKER_TOKEN_FILE"]).read_text().strip()
    if not token:
        raise SystemExit("Fichier de jeton vide")
    Worker(os.environ["BEMESH_WORKER_ORIGIN"].rstrip("/"), token,
           os.environ.get("BEMESH_WORKER_RESOURCE", "cpu")).run(stop)


if __name__ == "__main__":
    main()
