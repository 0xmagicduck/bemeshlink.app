"""The heavy parts of the analysis on a trusted worker of our own (compute/offload.py), instead of the
machine that runs the analysis: the learned layer's training, the planner and three long stages.

``fit`` pickles learn.fit's arguments (about 3 MB compressed: the radio model and its design, the
link history, the locations, the terrain and clutter grids, the street links) and reads back its
result as JSON, the form the store keeps it in. Nothing is unpickled on this side. It returns None
whenever no worker can do it: none is free, the call fails, or the worker runs another meshinsight
version. The caller then trains locally.

``run_job`` is the worker's side. ``plan`` does the same for the planner, with JSON both ways.

``stage`` sends three stages of the analysis itself (STAGES: the placement check, the radio model,
the wardriving check) by the same rules: pickle out, JSON back, and None whenever the site must
compute the stage itself. The placement check, repeater by repeater, is shared between every such
worker and the site."""
from __future__ import annotations

import json
import pickle
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor

from . import __version__


def _to_worker(what: str, setting: str) -> bool:
    """Whether ``setting`` ("worker") names the trusted workers; another name is reported and ignored."""
    names = [name.strip() for name in setting.split(",")]
    for name in names:
        if name != "worker":
            print(f"[{what}] unknown remote {name!r}", file=sys.stderr)
    return "worker" in names


def job(base: dict, links: list, locs: dict, geo, cfg: dict, device, pos_sd=None) -> bytes:
    """learn.fit's arguments, as the remote function reads them."""
    data = {"version": __version__, "args": (base, links, locs, geo, cfg), "kwargs": {"device": device, "pos_sd": pos_sd}}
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


def fit(base: dict, links: list, locs: dict, geo, cfg: dict, device, *, provider: str = "worker",
        pos_sd: dict | None = None) -> dict | None:
    """learn.fit on a trusted compute worker, or None (the caller then trains locally)."""
    if not _to_worker("learned", provider):
        return None
    from .compute import offload
    raw = offload.run("learned-fit-v1", job(base, links, locs, geo, cfg, device, pos_sd), resource="any",
                      needs={"memory_mb": 4096}, priority=10, runtime=1200)
    try:
        out = read_result(raw) if raw is not None else None
    except Exception as exc:      # a malformed result leaves the training to this machine
        print(f"[learned] worker result refused: {exc!r}", file=sys.stderr)
        return None
    if out is not None:
        out["remote"]["provider"] = "worker"
    return out


def plan_job(args: dict) -> bytes:
    """Only planner inputs cross the wire, without the per-link posteriors or raw samples."""
    from .planner import MODEL_FIELDS
    data = {**args, "model": {k: args["model"].get(k) for k in (*MODEL_FIELDS, "ok", "sigma_tx")},
            "adj": {k: sorted(v) for k, v in args["adj"].items()},
            "region_alive": sorted(args["region_alive"]),
            "terrain": {**args["terrain"].data, "mhz": args["terrain"].mhz} if args["terrain"] is not None else None,
            "population": ({**args["population"].meta(), "scale": 1.0, "points": args["population"].points}
                           if args["population"] is not None else None)}
    data.pop("workers", None)
    return zlib.compress(json.dumps({"version": __version__, "args": data}, separators=(",", ":")).encode())


def run_plan_job(payload: bytes) -> bytes:
    from . import accel, planner, population, terrain
    data = json.loads(zlib.decompress(payload))
    out = {"version": __version__}
    if data["version"] != __version__:
        out["error"] = f"version {data['version']} != {__version__}"
    else:
        args = data["args"]
        args["adj"] = {k: set(v) for k, v in args["adj"].items()}
        args["region_alive"] = set(args["region_alive"])
        args["terrain"] = terrain.Terrain(args["terrain"]) if args["terrain"] is not None else None
        args["population"] = population.Population(args["population"]) if args["population"] is not None else None
        backend = accel.backend()
        out["compute"] = backend.describe() if backend is not None else {"backend": "python"}
        out["result"] = planner.plan(**args)
    return zlib.compress(json.dumps(out, separators=(",", ":")).encode())


def plan(args: dict, provider: str = "worker") -> tuple[dict, dict] | None:
    """The planner on a trusted worker's GPU, or None: the caller then plans on the origin."""
    if not _to_worker("planner", provider):
        return None
    import time
    from .compute import offload
    started = time.monotonic()
    # before the coverage tiles (30), which come at the same time and share the card
    raw = offload.run("plan-sites-v1", plan_job(args), resource="gpu", needs=None, priority=35, runtime=300)
    if raw is None:
        return None
    try:
        return _worker_result(raw, started)
    except Exception as exc:
        print(f"[planner] worker result refused: {exc!r}", file=sys.stderr)
        return None


# The long stages of the analysis that a trusted worker can run, on its processor: a card's single
# precision would move the figures. (module, function)
STAGES = {"localization": ("placement", "locate_all"), "radio": ("radio", "fit"), "wardrive": ("wardrive", "check")}
# Measured in the worker's container on the national data: 1.7 GB to place the repeaters on four cores and 2.9 on
# eight, 0.2 for the radio, 1.5 to check 900 pings and 4.0 for the 4,000 it reads at most (wardrive.py: max_pings).
STAGE_NEEDS = {"memory_mb": 5120, "cores": 4}
# The longest took 440 s on the site's eight cores. Past this the site does it itself, and has the time to: replayed on 58
# analyses of production, none passes the 45 minutes of deploy/home/run.py, however slow the worker is.
STAGE_RUNTIME = 600


def stage_job(name: str, args: tuple, kwargs: dict) -> bytes:
    """A stage's arguments. The worker sizes its own threads, and a wardriver's name stays here when the
    radio's prefix, by which wardrive.evaluate groups the pings, already tells them apart."""
    if name == "wardrive":
        args = ([{**s, "contributor": ""} if s.get("contact") else s for s in args[0]], *args[1:])
    data = {"version": __version__, "stage": name, "args": args, "kwargs": {k: v for k, v in kwargs.items() if k != "workers"}}
    return zlib.compress(pickle.dumps(data, protocol=pickle.HIGHEST_PROTOCOL), 6)


def run_stage_job(payload: bytes) -> bytes:
    """The worker's side: the stage's function on its arguments, the result as compressed JSON."""
    from importlib import import_module
    from . import accel
    data = pickle.loads(zlib.decompress(payload))
    out = {"version": __version__}
    if data.get("version") != __version__:
        out["error"] = f"version {data.get('version')} != {__version__}"
    else:
        module, function = STAGES[data["stage"]]
        result = getattr(import_module(f".{module}", __package__), function)(*data["args"], **data["kwargs"])
        backend = accel.backend()
        out["compute"] = backend.describe() if backend is not None else {"backend": "python"}
        out["result"] = _flat_fit(result) if data["stage"] == "radio" else result
    return zlib.compress(json.dumps(out, separators=(",", ":")).encode(), 6)


def _flat_fit(model: dict) -> dict:
    """radio.fit's model as JSON holds it: its design and its posteriors, keyed by link, as one row per link."""
    if "_state" not in model:
        return model
    state, eta = model["_state"], model["eta"]
    d = state["design"]
    links = [[t, r, x, loss, *eta[t, r], w, seen]
             for t, r, x, loss, w, seen in zip(d.tx, d.rx, d.xc, d.losses, state["w"], state["measured"])]
    return {**{k: v for k, v in model.items() if k not in ("_state", "eta")}, "links": links, "priors": [d.s2e, d.s2b]}


def _whole_fit(flat: dict) -> dict:
    from .radio import _Design
    if not flat["ok"]:
        return flat
    model = {k: v for k, v in flat.items() if k not in ("links", "priors")}
    tx, rx, xc, losses, eta, sd, blocked, w, seen = (list(column) for column in zip(*flat["links"]))
    model["eta"] = dict(zip(zip(tx, rx), zip(eta, sd, blocked)))
    model["_state"] = {"design": _Design(tx, rx, xc, losses, *flat["priors"]), "eta": eta, "w": w, "measured": seen}
    return model


def stage(name: str, args: tuple, kwargs: dict, meanwhile=None) -> tuple[dict, dict | None] | None:
    """(the stage's result, where it ran) from a trusted worker, or None: the caller then runs it itself.
    ``meanwhile()`` runs here while the worker computes; what it raises costs the caller nothing but its result."""
    if name == "localization":
        return _place(*args)
    payload = stage_job(name, args, kwargs)      # before meanwhile() can touch the arguments
    with ThreadPoolExecutor(max_workers=1) as pool:
        away = pool.submit(_ask, name, payload)
        if meanwhile is not None:
            try:
                meanwhile()
            except Exception as exc:
                print(f"[{name}] work beside this stage failed: {exc!r}", file=sys.stderr)
        return away.result()


def _place(model, targets: dict) -> tuple[dict, dict | None]:
    """placement.locate_all shared between this machine and every free trusted worker, a part each; this one also
    computes the parts that do not come back."""
    import time
    from .compute import offload
    from .placement import locate_all
    started = time.monotonic()
    keys = sorted(targets)
    away = min(offload.takers("analysis-stage-v1", STAGE_NEEDS, "cpu"), max(0, len(keys) - 1))
    if not away:
        return locate_all(model, targets), None
    # interleaved: neighbours in the list cost alike
    mine, *parts = ({pk: targets[pk] for pk in keys[i::away + 1]} for i in range(away + 1))
    payloads = [stage_job("localization", (model, part), {}) for part in parts]      # before the fits fill the model
    with ThreadPoolExecutor(max_workers=away) as pool:
        asked = [pool.submit(_ask, "localization", payload) for payload in payloads]
        found, lost = locate_all(model, mine), 0
        for part, answer in zip(parts, asked):
            got = answer.result()
            lost += got is None
            found.update(locate_all(model, part) if got is None else got[0])
    return ({pk: found[pk] for pk in keys if pk in found},
            {"provider": "worker", "seconds": round(time.monotonic() - started, 2), "parts": away + 1, "lost": lost})


def _ask(name: str, payload: bytes) -> tuple[dict, dict] | None:
    """One stage job on a trusted worker. In a thread of its own: it touches nothing of the analysis."""
    import time
    from .compute import offload
    started = time.monotonic()
    raw = offload.run("analysis-stage-v1", payload, resource="cpu", needs=STAGE_NEEDS, priority=25, runtime=STAGE_RUNTIME)
    if raw is None:
        return None
    try:
        result, compute = _worker_result(raw, started)
        return _whole_fit(result) if name == "radio" else result, compute
    except Exception as exc:
        print(f"[{name}] worker result refused: {exc!r}", file=sys.stderr)
        return None


def _worker_result(raw: bytes, started: float) -> tuple[dict, dict]:
    import time
    out = json.loads(zlib.decompress(raw))
    if out.get("version") != __version__ or not isinstance(out.get("result"), dict):
        raise RuntimeError(out.get("error") or "invalid response")
    return out["result"], {"provider": "worker", "seconds": round(time.monotonic() - started, 2), **out["compute"]}
