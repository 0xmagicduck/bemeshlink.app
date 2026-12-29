"""The site's side of a trusted-only job (the learned layer's training, the planner, a stage of the analysis): the payload
Modal would receive goes to the private compute Space, a trusted worker runs it (worker.py,
``run_private``) and uploads its result there. ``run`` returns the result's bytes, checked against
the digest the worker announced, or None whenever no trusted worker can take it in time: the
caller then tries the next provider (Modal, then this machine), as before."""
from __future__ import annotations

from hashlib import sha256
import io
from os import environ
import secrets
import sys
import time

from .store import MAX_PRIVATE, PRIVATE_PREFIX, private_kernel

CLAIM_WAIT = 60          # seconds without any taker before the job is given back to the next provider
POLL = 2.0


def log(message):
    print(f"[offload] {message}", file=sys.stderr, flush=True)


def _open():
    """(store, private Space) of the queue, or None: switched off or out of reach."""
    if environ.get("BEMESH_COMPUTE_ENABLED") != "1":
        return None
    try:
        from .service import spaces_from_env, store_from_env
        return store_from_env(), spaces_from_env()
    except Exception as exc:
        log(f"file de calcul indisponible : {type(exc).__name__}")
        return None


def takers(category, needs, resource):
    """How many trusted workers could each take one job of ``category`` now."""
    queue = _open()
    try:
        return queue[0].trusted_workers(private_kernel(category), needs, resource, free=True) if queue else 0
    except Exception as exc:
        log(f"{category} : {type(exc).__name__}: {exc}")
        return 0


def run(category, payload, *, resource, needs, priority, runtime, store=None, spaces=None,
        clock=time.monotonic, sleep=time.sleep, poll=POLL, job=None, wanted=lambda: True):
    """``job``: 64 random hex digits, from a caller that notes them down first to clean up after a crash.
    ``wanted()``: asked while waiting; the job ends as soon as nobody wants its result any more."""
    if store is None or spaces is None:
        queue = _open()
        if queue is None:
            return None
        store, spaces = queue
    kernel = private_kernel(category)
    key = result_key = None
    try:
        if len(payload) > MAX_PRIVATE:
            log(f"{category} : charge de {len(payload) >> 20} Mo, au-delà de la limite")
            return None
        if store.trusted_workers(kernel, needs, resource) == 0:
            log(f"{category} : aucun worker de confiance n’annonce {kernel}" + (f" avec {needs}" if needs else ""))
            return None
        start = waiting = clock()         # the upload counts: the caller's own timeout includes it
        digest = sha256(payload).hexdigest()
        job = job or secrets.token_hex(32)
        key = f"{PRIVATE_PREFIX}{job}.bin"
        spaces.put(key, payload)
        store.enqueue_private(job, category, kernel, resource, needs, priority, runtime, key, digest)
        result_key = None
        while True:
            state = store.private_state(job)
            status = state["status"] if state else "failed"
            if status == "validated":
                result_key = state["result_key"]
                break
            if status in ("failed", "quarantined"):
                log(f"{category} : tâche {job[:12]} {status} ({state and state['error']})")
                return None
            now = clock()
            if status == "running":
                waiting = now
            # A taker gets the whole runtime; a job back in the queue (lease lost) another CLAIM_WAIT.
            unclaimed = status == "queued" and now - waiting > CLAIM_WAIT
            if unclaimed or now - start > CLAIM_WAIT + runtime:
                store.close_private(job, "Non prise" if unclaimed else "Délai dépassé")
                log(f"{category} : {'aucun worker de confiance ne l’a prise' if unclaimed else 'délai dépassé'}")
                return None
            if not wanted():
                store.close_private(job, "Retirée")
                return None
            sleep(poll)
        sink = io.BytesIO()
        spaces.get_to(result_key, sink, MAX_PRIVATE)
        raw = sink.getvalue()
        if sha256(raw).hexdigest() != state["result_hash"]:
            log(f"{category} : résultat différent de l’empreinte annoncée, ignoré")
            return None
        return raw
    except BaseException as exc:          # the analysis never depends on the workers
        log(f"{category} : {type(exc).__name__}: {exc}")
        if key:
            try:
                store.close_private(job, "Erreur du site")
            except Exception:
                pass
        if not isinstance(exc, Exception):      # a deploy stops this process: nobody waits for the job any more
            raise
        return None
    finally:
        if key:                           # nothing private stays in the Space once read
            for name in filter(None, (key, result_key)):
                try:
                    spaces.delete(name)
                except Exception:
                    pass
