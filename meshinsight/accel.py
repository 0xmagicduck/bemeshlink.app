"""Optional array backend for the heavy grids: CuPy on an NVIDIA GPU, else NumPy, else nothing.

The core stays pure standard library: every caller keeps its Python path and asks ``backend()``
for arrays only when an extra is installed (``pip install numpy``, plus ``cupy-cuda12x`` for the
GPU). ``MESHINSIGHT_ACCEL`` chooses: ``auto`` (default: GPU, then CPU), ``gpu``, ``cpu`` or
``off`` (the pure Python paths, as on GitHub Pages).

``Backend.xp`` is the array module (cupy or numpy), ``Backend.gpu`` says which, ``asnumpy``
brings an array back to the host. A GPU that fails its first allocation falls back to NumPy.
"""
from __future__ import annotations

import os
import sys


class Backend:
    def __init__(self, xp, name: str, np_module):
        self.xp, self.name, self.np = xp, name, np_module
        self.gpu = name == "gpu"

    def asnumpy(self, a):
        return self.xp.asnumpy(a) if self.gpu else a

    def asarray(self, a, dtype=None):
        return self.xp.asarray(a, dtype=dtype)

    def free(self):
        """Hand cached GPU blocks back between big stages (other processes share the card)."""
        if self.gpu:
            try:
                self.xp.get_default_memory_pool().free_all_blocks()
            except Exception:       # pragma: no cover - driver specific
                pass

    def describe(self) -> dict:
        out = {"backend": self.name}
        if self.gpu:
            try:
                dev = self.xp.cuda.Device()
                props = self.xp.cuda.runtime.getDeviceProperties(dev.id)
                out["device"] = props["name"].decode() if isinstance(props["name"], bytes) else str(props["name"])
                out["memory_mb"] = round(props["totalGlobalMem"] / 2**20)
            except Exception:       # pragma: no cover
                pass
        return out


_CACHE: dict = {}


def backend(mode: str | None = None) -> Backend | None:
    """The array backend, or None for the pure Python paths. Probed once per process and mode."""
    mode = (mode or os.environ.get("MESHINSIGHT_ACCEL") or "auto").strip().lower()
    if mode in _CACHE:
        return _CACHE[mode]
    out = None
    if mode not in ("off", "none", "0", "python"):
        try:
            import numpy as np
        except ImportError:
            np = None
        if np is not None:
            if mode in ("auto", "gpu", "cuda"):
                try:
                    import cupy as cp
                    cp.zeros(1).sum().item()          # a driver, a device and a working runtime
                    out = Backend(cp, "gpu", np)
                except Exception as exc:              # no CUDA here: NumPy on the CPU
                    if mode != "auto":
                        print(f"[accel] GPU unavailable ({exc.__class__.__name__}): NumPy on the CPU", file=sys.stderr)
            if out is None:
                out = Backend(np, "cpu", np)
    _CACHE[mode] = out
    return out


class _NoLock:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FileLock:
    """One process at a time on the GPU (the regional instances run side by side): an flock on
    MESHINSIGHT_GPU_LOCK (default /tmp/meshinsight-gpu.lock), held for a whole map."""

    def __init__(self, path: str):
        self.path, self.fh = path, None

    def __enter__(self):
        import fcntl
        try:
            self.fh = open(self.path, "a+")
            fcntl.flock(self.fh, fcntl.LOCK_EX)
        except OSError:                  # no lock file there: go on unlocked
            self.fh = None
        return self

    def __exit__(self, *exc):
        if self.fh is not None:
            import fcntl
            fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()
            self.fh = None
        return False


def gpu_lock(B: Backend | None):
    """A context that serialises GPU work across processes; nothing on the CPU."""
    if B is None or not B.gpu or os.name != "posix":
        return _NoLock()
    return _FileLock(os.environ.get("MESHINSIGHT_GPU_LOCK") or "/tmp/meshinsight-gpu.lock")


def reset():
    """Forget the probed backend (tests switch modes)."""
    _CACHE.clear()
