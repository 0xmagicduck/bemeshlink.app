"""Unprivileged, outbound-only worker client.

One process runs several slots (threads), each with its own lease: a CPU worker runs one slot
per core (within its memory), a GPU worker two, so the network round trips of one slot overlap
the computation of another. Coverage tiles (compute/grid.py) need the array engine; their
inputs are content-addressed blobs kept in a disk cache, so a worker downloads the terrain once
and then only each map's model."""
from __future__ import annotations

from contextlib import contextmanager
from importlib.util import find_spec
import json
import os
from pathlib import Path
import platform
import random
import signal
import sys
from threading import Event, Lock, Semaphore, Thread
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .. import __version__
from . import grid, mesh, tasks
from .service import WORKER
from .store import MAX_PRIVATE, MAX_SLOTS, PHOTOS, PHOTOS_MB, private_kernel

USER_AGENT = f"BeMeshLink-worker/{__version__}"
ALIVE = Path(os.environ.get("BEMESH_WORKER_ALIVE_FILE", "/tmp/bemesh-worker.alive"))
# Written when the coordinator runs another tile kernel: the host's updater rebuilds the image.
UPDATE = Path(os.environ.get("BEMESH_WORKER_UPDATE_FILE", "/tmp/bemesh-worker.update"))
# Waits in seconds. A suspended or revoked token is retried slowly rather than exiting,
# so a container restart policy cannot turn it into a tight loop and a resume needs no action.
IDLE, BUSY, REFUSED, CLOSED, BACKOFF_MAX, RETRY = 5, 0, 600, 60, 300, 15
# Measured on the national map: 32 cells at a time run as fast as 256 (74 cells/s on one core)
# with an eighth of the working memory, so a CPU slot fits in 160 MB and a 1 GB Raspberry Pi
# runs several. Every cell is independent: the chunk never changes a value.
# Cells evaluated at once: on the national map (250 m terrain, 320-sample profiles) a slot peaks
# at ~290 MB with 4 cells and ~840 MB with 32, for 4 % of speed.
CHUNK = 4
SLOT_MB = 320                  # one CPU slot's array engine and working arrays
BASE_MB = 320                  # the process, Numba and the shared snapshot
MESH_MB = 1024                 # a repeater's 3D model, beside the tiles
CACHE_MB = 1024


def log(message):
    print(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), message, flush=True)


def retry_after(exc, default):
    try:
        return min(BACKOFF_MAX, max(1, int(exc.headers.get("Retry-After", default))))
    except (AttributeError, TypeError, ValueError):
        return default


def refused(exc):
    """The coordinator answered no, which asking again will not change (a 5xx is a site that restarts)."""
    return isinstance(exc, HTTPError) and exc.code < 500


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def memory_mb() -> int:
    """The memory this process may use: the container's cgroup limit, else the machine's."""
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            value = Path(path).read_text().strip()
        except OSError:
            continue
        if value.isdigit() and int(value) < 1 << 50:
            return int(value) >> 20
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) >> 10
    except (OSError, ValueError, IndexError):
        pass
    return 1024


def engine_for(resource):
    """The array backend for tiles (None without NumPy: QA tasks only)."""
    from .. import accel
    return accel.backend("gpu" if resource == "gpu" else "cpu")


def gpu_profile() -> dict:
    """The card the coordinator matches jobs against (name, memory, CUDA capability), {} without one:
    through CuPy, else torch (an image without CuPy)."""
    try:
        import cupy
        props = cupy.cuda.runtime.getDeviceProperties(0)
        name, memory, major, minor = props["name"], props["totalGlobalMem"], props["major"], props["minor"]
    except Exception:
        try:
            import torch
            if not torch.cuda.is_available():
                return {}
            props = torch.cuda.get_device_properties(0)
            name, memory, major, minor = props.name, props.total_memory, props.major, props.minor
        except Exception:
            return {}
    return {"gpu_name": (name.decode(errors="replace") if isinstance(name, bytes) else str(name))[:40],
            "gpu_memory_mb": int(memory) >> 20, "cuda": f"{major}.{minor}"[:8]}


# Jobs whose input and result are blobs: (module, function), called with the job's bytes; the worker's
# result is what they return. The first two, trusted-only, are the learned layer's training and the planner, and the third
# the long stages of the analysis, on this machine's code version; the photos go to a trusted machine equipped for them, the last one to every worker.
OFFLOAD = {"learned-fit-v1": ("remote", "run_job"), "plan-sites-v1": ("remote", "run_plan_job"),
           "analysis-stage-v1": ("remote", "run_stage_job"), PHOTOS: ("scans", "prepare_job"), mesh.CATEGORY: ("repeatermesh", "run_job")}


def mesh_ready() -> bool:
    """Whether the packages of repeatermesh.py work here: pip may have found no wheel for this machine."""
    try:
        import numba  # noqa: F401
        import scipy.ndimage  # noqa: F401
    except ImportError:
        return False
    return True


def photos_ready() -> bool:
    """Whether the owner of this machine equipped it for the photos of the scans (deploy/compute/photos.sh)."""
    return all(map(find_spec, ("pycolmap", "onnxruntime", "PIL"))) and Path(os.environ.get("MESHINSIGHT_SCAN_NETWORK", "")).is_file()


GPU_SLOTS = 4                  # leases in flight per GPU: one computes while the others talk to the coordinator


def default_slots(resource, cores, memory):
    if resource == "gpu":
        return GPU_SLOTS
    return max(1, min(cores, (memory - BASE_MB) // SLOT_MB, MAX_SLOTS))


class BlobCache:
    """Content-addressed inputs on disk (or in memory without a writable directory), LRU-bounded."""

    def __init__(self, root, limit_mb=CACHE_MB):
        self.root = Path(root) if root else None
        self.limit = limit_mb << 20
        self.lock = Lock()
        self.memory = {}
        if self.root is not None:
            try:
                self.root.mkdir(parents=True, exist_ok=True)
                probe = self.root / ".write"
                probe.touch()
                probe.unlink()
            except OSError:
                self.root = None

    def get(self, digest, url, download):
        path = self.root / f"{digest}.json.gz" if self.root else None
        with self.lock:
            if digest in self.memory:
                return self.memory[digest]
            if path is not None and path.exists():
                try:
                    value = grid.unpack(path.read_bytes(), digest)
                except (OSError, ValueError):
                    path.unlink(missing_ok=True)
                else:
                    path.touch()
                    return value
        raw = download(url)
        value = grid.unpack(raw, digest)        # checks the digest before anything is kept
        with self.lock:
            if path is not None:
                tmp = path.with_suffix(".part")
                tmp.write_bytes(raw)
                tmp.replace(path)
                self.trim()
            else:
                self.memory[digest] = value
        return value

    def trim(self):
        files = sorted(self.root.glob("*.json.gz"), key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in files)
        while files and total > self.limit:
            oldest = files.pop(0)
            total -= oldest.stat().st_size
            oldest.unlink(missing_ok=True)


class Worker:
    def __init__(self, origin, token, resource, *, loopback=False, slots=None, cache=None):
        url = urlsplit(origin)
        if (not url.hostname or url.username or url.password or url.path or url.query or url.fragment
                or (url.scheme != "https" and not (loopback and url.scheme == "http" and url.hostname == "127.0.0.1"))
                or resource not in ("cpu", "gpu")):
            raise ValueError("Hôte HTTPS ou type de worker invalide")
        self.origin, self.token, self.resource = origin, token, resource
        self.loopback = loopback
        self.http = build_opener(NoRedirect())
        self.done = 0
        self.points = 0
        self.lock = Lock()
        self.backend = engine_for(resource)
        from ..parallel import worker_count
        cores = worker_count()
        self.memory = memory_mb()
        self.slots = max(1, min(MAX_SLOTS, slots or default_slots(resource, cores, self.memory)))
        # Parallel CPU slots take one core each; a single slot spreads the compiled forest on all of
        # them. GPU slots take turns, so the one computing may use every core.
        self.threads = cores if resource == "gpu" or self.slots == 1 else 1
        self.caps = {"slots": self.slots, "version": __version__, "arch": platform.machine()[:40],
                     "cores": cores, "memory_mb": self.memory, "engine": self.engine_name(),
                     "kernels": {grid.CATEGORY: grid.KERNEL} if self.backend is not None else {}}
        if self.backend is not None:        # without NumPy training would take hours; the planner wants a GPU
            self.caps["kernels"]["analysis-stage-v1"] = private_kernel("analysis-stage-v1")
            from .. import learnfast
            if learnfast.available():       # XGBoost: the pure Python trees would outlast the job's hour
                self.caps["kernels"]["learned-fit-v1"] = private_kernel("learned-fit-v1")
            if resource == "gpu":
                self.caps["kernels"]["plan-sites-v1"] = private_kernel("plan-sites-v1")
        if mesh_ready():                    # on the processor, with a graphics card or not
            self.caps["kernels"][mesh.CATEGORY] = mesh.KERNEL
        if self.memory >= PHOTOS_MB and photos_ready():
            self.caps["kernels"][PHOTOS] = private_kernel(PHOTOS)
        if resource == "gpu":
            self.caps.update(gpu_profile())
        self.cache = BlobCache(cache if cache is not None else os.environ.get("BEMESH_WORKER_CACHE", "/cache"))
        self.snapshots = {}
        self.snapshot_lock = Lock()
        # A GPU computes one tile at a time anyway: its slots share one engine (one copy of the
        # map in video memory), and only the network round trips of the others overlap.
        self.gpu_lock = Lock()
        # Memory, counted in slots: a tile takes one, a 3D model as many as its size leaves no room for.
        # Without it, a model started beside a tile in every slot would have the container killed.
        self.room = Semaphore(self.slots)
        self.mesh_slots, self.photo_slots = self.slots_for(MESH_MB), self.slots_for(PHOTOS_MB)
        self.mesh_lock = Lock()
        self.held = 0                # MB of the blob jobs in progress: the claims announce what is left
        self.legacy = False          # a 2.47 coordinator refuses capabilities

    def slots_for(self, mb):
        """The slots of tiles that a job of ``mb`` leaves no memory for."""
        return min(self.slots, max(1, self.slots - (self.memory - BASE_MB - mb) // SLOT_MB))

    def engine_name(self):
        if self.backend is None:
            return "python"
        if self.backend.gpu:
            return "cupy"
        try:
            import numba  # noqa: F401
        except ImportError:
            return "numpy"
        return "numpy+numba"

    def request(self, operation, value, limit=65_536):
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
                   "User-Agent": USER_AGENT}
        request = Request(self.origin + WORKER + "/" + operation, tasks.encode(value), headers)
        with self.http.open(request, timeout=30) as result:
            return json.loads(result.read(limit))

    def fetch(self, url, limit):
        target = urlsplit(url)
        if target.scheme != "https" and not (self.loopback and target.scheme == "http" and target.hostname == "127.0.0.1"):
            raise ValueError("URL de l’objet non sécurisée")
        with self.http.open(Request(url, headers={"User-Agent": USER_AGENT}), timeout=60) as response:
            raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("Objet trop volumineux")
        return raw

    def upload(self, url, raw):
        target = urlsplit(url)
        if target.scheme != "https" and not (self.loopback and target.scheme == "http" and target.hostname == "127.0.0.1"):
            raise ValueError("URL de l’objet non sécurisée")
        request = Request(url, raw, {"User-Agent": USER_AGENT, "Content-Type": "application/octet-stream"}, method="PUT")
        with self.http.open(request, timeout=300) as response:
            response.read(1024)

    def insist(self, operation, value, seconds):
        """A request that a restart of the site must not lose: minutes of computing hang on it."""
        until = time.monotonic() + seconds
        while True:
            try:
                return self.request(operation, value)
            except (OSError, ValueError) as exc:
                if refused(exc) or time.monotonic() >= until:
                    raise
                time.sleep(RETRY)

    @contextmanager
    def mesh_room(self, cancelled, slots):
        """The memory of a job that is not a tile: waits for enough tiles to end, and keeps the next ones waiting."""
        taken = 0
        try:
            with self.mesh_lock:        # two waiting at once would each hold half
                while taken < slots:
                    if cancelled():
                        raise RuntimeError("bail perdu ou arrêt demandé")
                    taken += self.room.acquire(timeout=1)
            yield
        finally:
            if taken:
                self.room.release(taken)

    def run_blob(self, job, cancelled):
        """A job whose input and result are blobs: the input checked against the announced digest, the
        result uploaded. ``cancelled()`` ends a scan's early (lease lost, worker stopping); no result
        leaves after that, since nobody would come to delete it."""
        from hashlib import sha256
        from importlib import import_module
        raw = self.fetch(job["input_url"], MAX_PRIVATE)
        if sha256(raw).hexdigest() != job["input_hash"]:
            raise ValueError("Objet incomplet ou modifié")
        module, function = OFFLOAD[job["category"]]
        run = getattr(import_module(f"meshinsight.{module}"), function)
        needs = (job.get("needs") or {}).get("memory_mb", 0)
        with self.lock:
            self.held += needs
        try:
            if job.get("public") or job["category"] == PHOTOS:
                with self.mesh_room(cancelled, self.mesh_slots if job.get("public") else self.photo_slots):
                    out = run(raw, cancelled)
            else:
                # the planner declares no memory: it must not wait for a job that the site has given up on
                with self.mesh_room(cancelled, self.slots_for(needs) if needs else 0):
                    out = run(raw)
        finally:
            with self.lock:
                self.held -= needs
        if cancelled():
            raise RuntimeError("bail perdu ou arrêt demandé")
        if not 0 < len(out) <= MAX_PRIVATE:
            raise ValueError("Résultat hors limites")
        url = job.get("result_url") or self.insist(
            "upload", {"id": job["id"], "lease": job["lease"], "size": len(out)}, job["lease_seconds"])["url"]
        self.upload(url, out)
        return {"sha256": sha256(out).hexdigest(), "size": len(out)}

    def download(self, job):
        raw = self.fetch(job["input_url"], tasks.MAX_INPUT)
        if tasks.digest(raw) != job["input_hash"]:
            raise ValueError("Objet incomplet ou modifié")
        return json.loads(raw)

    def claim(self):
        if not self.legacy:
            try:
                return self.request("claim", {"capabilities": {**self.caps, "memory_mb": max(0, self.memory - self.held)}})
            except HTTPError as exc:
                if exc.code != 400:
                    raise
                self.legacy = True
                log("coordinateur antérieur à la 2.48 : tâches de contrôle seulement")
        return self.request("claim", {})

    def snapshot(self, job):
        """The map's inputs, loaded once and shared by the slots."""
        task = grid.check_spec(job["task"])
        key = task["snapshot"]
        with self.snapshot_lock:
            snap = self.snapshots.get(key)
            if snap is None:
                urls = job["blobs"]

                def fetch(digest):
                    if digest not in urls:
                        raise ValueError("Blob non annoncé")
                    return self.cache.get(digest, urls[digest], lambda url: self.fetch(url, grid.MAX_BLOB))

                started = time.monotonic()
                snap = grid.Snapshot(fetch(key), fetch)
                self.snapshots = {key: snap}          # one map at a time: the previous one is dropped
                log(f"carte {key[:12]} chargée en {time.monotonic() - started:.1f} s")
        return task, snap

    def execute(self, job, slot, cancelled=lambda: False):
        """(result, points, cells) of a job."""
        if job.get("private") or job.get("public"):
            if job["category"] not in OFFLOAD:
                raise ValueError("Tâche incompatible")
            return self.run_blob(job, cancelled), mesh.POINTS if job.get("public") else 1, 0
        if job["category"] == grid.CATEGORY:
            if self.backend is None:
                raise ValueError("Moteur de tableaux indisponible")
            task, snap = self.snapshot(job)
            if self.backend.gpu:
                with self.room, self.gpu_lock:
                    values = snap.compute(task["rows"], self.backend, 0, self.threads)
            else:
                with self.room:
                    values = snap.compute(task["rows"], self.backend, slot, self.threads, chunk=CHUNK)
            if len(values) != task["cells"]:
                raise ValueError("Découpage de la tuile différent")
            return grid.encode_values(values), grid.points(task["cells"]), task["cells"]
        if job["category"] != tasks.CATEGORY:
            raise ValueError("Tâche incompatible")
        return tasks.execute(self.download(job), self.resource), 1, 0

    def run_once(self, stop, slot=0):
        answer = self.claim()
        theirs = answer.get("kernels") or {}
        for category, mine in self.caps["kernels"].items():
            if theirs.get(category) and theirs[category] != mine:
                mark_update(theirs[category])
                break
        job = answer["job"]
        if not job:
            return False
        lease = {"id": job["id"], "lease": job["lease"]}
        done, lost = Event(), Event()

        def renew():
            until = time.monotonic() + job["lease_seconds"]
            while not done.wait(job["lease_seconds"] / 3):
                if stop.is_set():
                    break
                try:
                    self.request("heartbeat", lease)
                    until = time.monotonic() + job["lease_seconds"]
                except (OSError, ValueError) as exc:      # a site that restarts still knows the lease
                    if refused(exc) or time.monotonic() >= until:
                        lost.set()
                        break

        heartbeat = Thread(target=renew, daemon=True)
        heartbeat.start()
        started = time.monotonic()
        try:
            if job["resource"] != self.resource:
                raise ValueError("Tâche incompatible")
            result, points, cells = self.execute(job, slot, lambda: lost.is_set() or stop.is_set())
        except Exception as exc:
            log(f"[{slot}] tâche {job['id'][:12]} en échec : {type(exc).__name__}: {str(exc)[:120]}")
            if not (stop.is_set() or lost.is_set()):
                self.request("fail", lease)
            return True
        finally:
            done.set()
        if lost.is_set():
            log(f"[{slot}] tâche {job['id'][:12]} abandonnée : bail perdu")
        elif not stop.is_set():
            try:
                self.insist("result", {**lease, "result": result}, job["lease_seconds"] if job.get("public") or job.get("private") else 0)
            except HTTPError as exc:
                if exc.code != 409:
                    raise
                # The coordinator finished this tile itself meanwhile: only the time is lost.
                log(f"[{slot}] tuile {job['id'][:12]} déjà terminée par le coordinateur")
                return True
            elapsed = time.monotonic() - started
            with self.lock:
                self.done += 1
                self.points += points
                count, total = self.done, self.points
            rate = f", {cells / elapsed:.0f} cellules/s" if cells else ""
            log(f"[{slot}] tâche {job['id'][:12]} envoyée en {elapsed:.2f} s{rate}"
                f" ({count} depuis le démarrage, {total} points avant validation)")
        return True

    def run(self, stop):
        log(f"{USER_AGENT} ({self.resource}, {self.caps['engine']}, {self.caps['arch']}, {self.caps['cores']} cœurs,"
            f" {self.memory} Mo, {self.slots} slot(s)) vers {self.origin}")
        if self.backend is None:
            log("NumPy indisponible : seules les tâches de contrôle seront prises")
        threads = [Thread(target=self.loop, args=(stop, slot), daemon=True) for slot in range(self.slots)]
        for thread in threads:
            thread.start()
            stop.wait(0.5)                     # slots join gradually rather than in one burst
        while not stop.is_set():
            alive()
            stop.wait(30)
        for thread in threads:
            thread.join(timeout=15)
        log("arrêt demandé")

    def loop(self, stop, slot):
        failures = 0
        state = None
        while not stop.is_set():
            try:
                ran = self.run_once(stop, slot)
                failures = 0
                if state != "ok":
                    if slot == 0:
                        log("connecté au coordinateur")
                    state = "ok"
                # An idle slot waits with jitter, so a fleet does not poll in step.
                stop.wait(BUSY if ran else IDLE * random.uniform(0.8, 1.6))
            except HTTPError as exc:
                failures += 1
                if exc.code == 401:
                    if state != 401 and slot == 0:
                        log("jeton refusé (worker suspendu ou révoqué) : nouvel essai toutes les 10 min")
                    state = 401
                    stop.wait(REFUSED)
                elif exc.code == 403:
                    if state != 403 and slot == 0:
                        log("mode bénévole fermé par le propriétaire : en attente de réouverture")
                    state = 403
                    stop.wait(CLOSED)
                elif exc.code in (409, 422):
                    log(f"[{slot}] résultat refusé par le coordinateur (HTTP {exc.code})")
                    stop.wait(IDLE)
                else:
                    state = exc.code
                    wait = retry_after(exc, self.backoff(failures))
                    log(f"[{slot}] coordinateur indisponible (HTTP {exc.code}) : nouvel essai dans {wait} s")
                    stop.wait(wait)
            except (URLError, OSError, ValueError) as exc:
                failures += 1
                state = "network"
                wait = self.backoff(failures)
                log(f"[{slot}] coordinateur ou objet inaccessible ({type(exc).__name__}) : nouvel essai dans {wait} s")
                stop.wait(wait)

    @staticmethod
    def backoff(failures):
        # Exponential with jitter, so a fleet does not reconnect in step after an outage.
        return int(min(BACKOFF_MAX, 10 * 2 ** min(failures - 1, 5)) * random.uniform(0.5, 1.0)) + 1


def mark_update(kernel):
    try:
        if not UPDATE.exists():
            log(f"le coordinateur utilise le noyau {kernel[:32]}, pas celui d’ici : mise à jour demandée")
        UPDATE.write_text(kernel + "\n")
    except OSError:
        pass


def idle():
    """Like Folding@home, compute only with the CPU time nobody else wants (lowering is unprivileged)."""
    try:
        os.sched_setscheduler(0, os.SCHED_IDLE, os.sched_param(0))
    except (AttributeError, OSError):
        try:
            os.nice(19)
        except OSError:
            pass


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
    if sys.argv[1:] == ["--needs-update"]:
        raise SystemExit(0 if UPDATE.exists() else 1)
    if os.geteuid() == 0:
        raise SystemExit("Exécutez le worker sans privilèges root")
    idle()
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    token = Path(os.environ["BEMESH_WORKER_TOKEN_FILE"]).read_text().strip()
    if not token:
        raise SystemExit("Fichier de jeton vide")
    slots = int(os.environ.get("BEMESH_WORKER_SLOTS", "0") or 0) or None
    Worker(os.environ["BEMESH_WORKER_ORIGIN"].rstrip("/"), token,
           os.environ.get("BEMESH_WORKER_RESOURCE", "cpu"), slots=slots).run(stop)


if __name__ == "__main__":
    main()
