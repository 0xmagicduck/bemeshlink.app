"""Unprivileged, outbound-only worker client."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
from threading import Event, Thread
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .. import __version__
from . import tasks
from .service import WORKER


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

    def request(self, operation, value):
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "User-Agent": f"BeMeshLink-worker/{__version__}",
        }
        request = Request(self.origin + WORKER + "/" + operation, tasks.encode(value), headers)
        with self.http.open(request, timeout=15) as result:
            return json.loads(result.read(16_384))

    def download(self, job):
        url = urlsplit(job["input_url"])
        if url.scheme != "https" and not (self.loopback and url.scheme == "http" and url.hostname == "127.0.0.1"):
            raise ValueError("URL de l’objet non sécurisée")
        with self.http.open(job["input_url"], timeout=15) as response:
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
        try:
            if job["category"] != tasks.CATEGORY or job["resource"] != self.resource:
                raise ValueError("Tâche incompatible")
            result = tasks.execute(self.download(job), self.resource)
        except Exception:
            if not (stop.is_set() or lost.is_set()):
                self.request("fail", lease)
            return True
        finally:
            done.set()
        if not (stop.is_set() or lost.is_set()):
            self.request("result", {**lease, "result": result})
        return True

    def run(self, stop):
        while not stop.is_set():
            try:
                ran = self.run_once(stop)
                stop.wait(1 if ran else 5)
            except HTTPError as exc:
                if exc.code == 401:
                    print("Jeton refusé. Arrêt du worker.", flush=True)
                    return
                if exc.code in (409, 422):
                    stop.wait(5)
                else:
                    stop.wait(20)
            except (URLError, OSError, ValueError):
                print("Coordinateur ou objet temporairement inaccessible.", flush=True)
                stop.wait(15)


def main():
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
