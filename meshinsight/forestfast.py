"""Compiled CPU walk of the learned layer's forest (optional: needs Numba, the ``radio-fast`` extra).

fastgrid.Trees._predict_arrays walks every tree of every row at once with NumPy gathers: with
the ~1,300 trees of the national layer it spends 97 % of a CPU coverage tile there (7 cells/s
on one core). This kernel is fastgrid._FOREST_SRC on the CPU: every tree in order from the base for
each row, plain FP64 additions in the same order, so its sums are ml.GBDT.predict's
bit for bit, like the GPU kernel's."""
from __future__ import annotations

import numpy as np
from numba import get_num_threads, njit, prange, set_num_threads

from .parallel import worker_count


BLOCK = 64     # rows walked together tree by tree: the tree stays in L1 (+14 % on one core)


def _walk(X, feat, thr, nl, left, right, val, base, out):
    n = X.shape[0]
    nt = feat.shape[0]
    for b in prange((n + BLOCK - 1) // BLOCK):
        a = b * BLOCK
        e = min(n, a + BLOCK)
        acc = np.full(e - a, base)
        for t in range(nt):           # trees in order for every row: Python's sum, bit for bit
            for i in range(a, e):
                k = 0
                f = feat[t, 0]
                while f >= 0:
                    v = X[i, f]
                    if v != v:
                        go_left = nl[t, k] != 0
                    else:
                        go_left = v <= thr[t, k]
                    k = left[t, k] if go_left else right[t, k]
                    f = feat[t, k]
                acc[i - a] += val[t, k]
        out[a:e] = acc


# Two compilations of the same walk. Numba's default "workqueue" threading layer aborts the
# process when two Python threads enter a parallel region at once, which a worker's slots do:
# a slot with one thread runs the serial one, which needs no threading layer at all. Only the
# parallel one is cached: Numba's cache is keyed on the function, not on its flags.
_serial = njit(nogil=True)(_walk)
_parallel = njit(parallel=True, cache=True, nogil=True)(_walk)


class Forest:
    """The forest in the kernel's layout: one row of ``width`` nodes per tree (feature -1 = leaf)."""

    def __init__(self, feat, thr, nl, left, right, val, base: float, workers: int | None = None):
        self.feat = np.ascontiguousarray(feat, dtype=np.int32)
        self.thr = np.ascontiguousarray(thr, dtype=np.float64)
        self.nl = np.ascontiguousarray(nl, dtype=np.uint8)
        self.left = np.ascontiguousarray(left, dtype=np.int32)
        self.right = np.ascontiguousarray(right, dtype=np.int32)
        self.val = np.ascontiguousarray(val, dtype=np.float64)
        self.base = float(base)
        self.threads = min(worker_count(workers), get_num_threads())

    def predict(self, X):
        X = np.ascontiguousarray(X, dtype=np.float64)
        out = np.empty(X.shape[0])
        args = (X, self.feat, self.thr, self.nl, self.left, self.right, self.val, self.base, out)
        if self.threads <= 1:
            _serial(*args)
            return out
        previous = get_num_threads()
        set_num_threads(self.threads)
        try:
            _parallel(*args)
        finally:
            set_num_threads(previous)
        return out
