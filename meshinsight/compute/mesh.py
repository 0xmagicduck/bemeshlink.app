"""The site's side of a repeater's 3D model (``repeater-mesh-v1``): the black and white outlines of a
claimed repeater go to the compute Space, any worker looks for the shape on its processor (repeatermesh.py), and
the site checks the answer, makes the model from it and compares it with photos before anybody else reads it (scanprep.py).

``enqueue`` returns at once: unlike compute/offload.py nothing waits here, a model may stay queued for
hours until a volunteer's machine is on. The caller keeps the job id and comes back with ``collect``."""
from __future__ import annotations

from hashlib import sha256
import io
from pathlib import Path

from .store import PRIVATE_PREFIX, private_result_key

CATEGORY = "repeater-mesh-v1"
# Its own hash, not the release: a job may wait through several releases, and only a change of the code
# that builds the model takes it away from the workers in place. Read, not imported: the site has no Numba.
KERNEL = f"{CATEGORY}@" + sha256(Path(__file__).resolve().parents[1].joinpath("repeatermesh.py").read_bytes()).hexdigest()[:24]
NEEDS = {"memory_mb": 1536}          # what the installer lends from four cores and 2.5 GB on; the kernel peaks at 0.9 GB (worker.py: MESH_MB)
PRIORITY = 5                         # after the map (30), the planner (20) and the training (10)
RUNTIME = 900                        # under a minute on one fast core
POINTS = 100                         # flat, so that nobody gains by being slow
MAX_INPUT, MAX_RESULT = 8 << 20, 2 << 20       # 0.3 and 0.1 MB at most in practice


def enqueue(store, spaces, job: str, payload: bytes) -> str:
    """``job``: 64 random hex digits, which say nothing of the repeater. The caller makes them, to note them down first."""
    if not 0 < len(payload) <= MAX_INPUT:
        raise ValueError("payload out of bounds")
    key = f"{PRIVATE_PREFIX}{job}.bin"
    spaces.put(key, payload)
    return store.enqueue_private(job, CATEGORY, KERNEL, "any", NEEDS, PRIORITY, RUNTIME, key,
                                 sha256(payload).hexdigest(), public=True, cost=POINTS)


def collect(store, spaces, job: str) -> tuple[str, bytes | None]:
    """(status, the submitted result): ``queued``, ``running``, ``submitted`` with its bytes, ``validated``
    once settled, or ``failed`` (two workers failed or were refused, or the lease was lost three times).
    A result that is not the announced one goes back to another worker."""
    state = store.private_state(job)
    if state is None:
        return "failed", None
    if state["status"] == "queued" and state["kernel"] != KERNEL:
        store.follow_kernel(CATEGORY, KERNEL)       # queued before an update of the code
    if state["status"] != "submitted":
        return state["status"], None
    sink = io.BytesIO()
    try:
        spaces.get_to(state["result_key"], sink, MAX_RESULT)
        raw = sink.getvalue()
    except Exception as exc:
        if getattr(exc, "status", None) not in (404, 413):
            raise                    # the storage is down: ask again later
        raw = b""
    if sha256(raw).hexdigest() != state["result_hash"]:
        return settle(store, spaces, job, False, "Résultat différent de l’empreinte annoncée"), None
    return "submitted", raw


def settle(store, spaces, job: str, ok: bool, reason: str | None = None) -> str:
    """The verdict of the site's own check, and the job's status after it. The objects go once nothing
    can need them again: publish an accepted model first."""
    before = store.private_state(job)
    store.settle_blob(job, ok, reason)
    after = store.private_state(job)
    status = after["status"] if after else "failed"
    if before and before["result_key"]:
        spaces.delete(before["result_key"])
    if status in ("validated", "failed"):
        spaces.delete(f"{PRIVATE_PREFIX}{job}.bin")
    return status


def drop(store, spaces, job: str, reason: str):
    """The owner took the scan back, or nobody could build it in time. Also what the last worker sent without the time to say so."""
    state = store.private_state(job)
    store.close_private(job, reason)
    for key in (f"{PRIVATE_PREFIX}{job}.bin", state and state["lease"] and private_result_key(job, state["lease"])):
        if key:
            spaces.delete(key)
