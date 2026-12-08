"""The learned layer's training on Modal (https://modal.com), serverless containers billed by
the second (CPUs or a GPU), instead of the machine that runs the analysis.

Every regional instance retrains its layer once a day, all within the same hour, and a new layer
version retrains them all at once: twelve analyses sharing one card made the learned stage 10 to
15 times slower than alone. Sent to Modal, each training runs in its own container (8 cores by
default, deploy/digitalocean/modal_learned.py) and the local machine keeps the maps.

``fit`` pickles learn.fit's arguments (about 3 MB compressed: the radio model and its design, the
link history, the locations, the terrain and clutter grids, the street links), calls the deployed
function ``APP.FUNCTION`` and reads back learn.fit's result as JSON, the form the store keeps it
in. Nothing is unpickled on this side. It returns None whenever the
remote training cannot be used: the ``modal`` package or its token is missing, the call fails, or
the deployed app runs another meshinsight version. The caller then trains locally, as before.

``run_job`` is the remote side, the body of the Modal function: it lives here so that tests run it
without Modal."""
from __future__ import annotations

import json
import os
import pickle
import sys
import zlib

from . import __version__

APP, FUNCTION = "brumesh-learned", "fit"


def job(base: dict, links: list, locs: dict, geo, cfg: dict, device) -> bytes:
    """learn.fit's arguments, as the remote function reads them."""
    data = {"version": __version__, "args": (base, links, locs, geo, cfg), "kwargs": {"device": device}}
    return zlib.compress(pickle.dumps(data, protocol=pickle.HIGHEST_PROTOCOL), 6)


def run_job(payload: bytes) -> bytes:
    """The remote side: learn.fit on the job, its result as compressed JSON. A job from another
    meshinsight version is refused: the pickled objects and the result follow the code."""
    from . import accel, learn
    data = pickle.loads(zlib.decompress(payload))
    if data.get("version") != __version__:
        out = {"version": __version__, "error": f"version {data.get('version')} != {__version__}"}
    else:
        B = accel.backend()
        out = {"version": __version__, "result": learn.fit(*data["args"], **data["kwargs"]),
               "compute": B.describe() if B is not None else {"backend": "python"}}
    return zlib.compress(json.dumps(out, separators=(",", ":")).encode("utf-8"), 6)


def read_result(raw: bytes) -> dict | None:
    """learn.fit's result, with ``remote.compute`` the engine it ran on, or None."""
    out = json.loads(zlib.decompress(raw))
    if out.get("version") != __version__ or not isinstance(out.get("result"), dict):
        print(f"[learned] remote training refused: {out.get('error') or 'version ' + str(out.get('version'))}",
              file=sys.stderr)
        return None
    return {**out["result"], "remote": {"compute": out.get("compute")}}


def fit(base: dict, links: list, locs: dict, geo, cfg: dict, device, *, provider: str = "modal",
        app: str | None = None) -> dict | None:
    """learn.fit run remotely, or None (the caller then trains locally)."""
    if provider != "modal":
        print(f"[learned] unknown remote {provider!r}: training locally", file=sys.stderr)
        return None
    try:
        import modal
    except ImportError:
        print("[learned] remote training needs the modal package (pip install .[remote])", file=sys.stderr)
        return None
    try:
        payload = job(base, links, locs, geo, cfg, device)
        raw = modal.Function.from_name(app or os.environ.get("BRUMESH_MODAL_APP", APP), FUNCTION).remote(payload)
        return read_result(raw)
    except Exception as exc:      # any failure of the remote side falls back to the local card
        print(f"[learned] remote training failed: {exc!r}", file=sys.stderr)
        return None
