"""Compile the independent link posteriors of the physical model on the CPU."""
from __future__ import annotations

import numpy as np
from numba import get_num_threads, njit, prange, set_num_threads
from numba.extending import register_jitable

from . import radio
from .parallel import worker_count
from .radio import _heard_moments, _moments

# The scalar reference and the compiled kernel use the same likelihood and quadrature.
for function in (radio.Phi, radio.phi, radio.mills, radio._clip, radio._posterior,
                 _moments, _heard_moments):
    register_jitable(function)


@njit(parallel=True, cache=True)
def _evaluate(stats, censored, offsets, silent, m, tau, omega, c, rho, modes, warm, quad_max_n, out):
    n, sy, tr, failures = stats
    for i in prange(len(m)):
        if silent[i] and out[i, 4] >= 0.0:
            continue
        rc = censored[offsets[i]:offsets[i + 1]]
        if silent[i]:
            mean, var, Z = _moments(n[i], sy[i], rc, tr[i], failures[i], False,
                                    m[i], tau, omega, c, rho[i], m[i], tau * tau)
            out[i, 0], out[i, 1], out[i, 4] = mean, var, Z
        else:
            mean, var, mode, weight = _heard_moments(n[i], sy[i], rc, tr[i], failures[i],
                                                    m[i], tau, omega, c, rho[i],
                                                    modes[i] if warm else None, quad_max_n)
            out[i, 0], out[i, 1], out[i, 2], out[i, 3] = mean, var, mode, weight


class Posteriors:
    def __init__(self, rows, silent, workers):
        n, sy, rc, tr, failures = zip(*rows)
        self.stats = tuple(np.asarray(column) for column in (n, sy, tr, failures))
        self.censored = np.asarray([value for row in rc for value in row], dtype=np.float64)
        self.offsets = np.cumsum([0, *(len(row) for row in rc)], dtype=np.int64)
        self.silent = np.asarray(silent)
        self.threads = min(worker_count(workers), get_num_threads())

    def evaluate(self, m, tau, omega, c, rho, modes, warm, quad_max_n, solved):
        out = np.empty((len(m), 5))
        out[:, 2] = modes
        out[:, 3] = 1.0
        out[:, 4] = -1.0
        for i, result in enumerate(solved):
            if result is not None:
                out[i, 4], out[i, 0], out[i, 1] = result
        previous = get_num_threads()
        set_num_threads(self.threads)
        try:
            _evaluate(self.stats, self.censored, self.offsets, self.silent, np.asarray(m),
                      tau, omega, c, np.asarray(rho), np.asarray(modes), warm, quad_max_n, out)
        finally:
            set_num_threads(previous)
        return out.tolist()
