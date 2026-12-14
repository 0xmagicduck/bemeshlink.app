"""Coverage on arrays: every (map cell, repeater) link at once, on the GPU when there is one.

coverage.Reach walks the cells one by one in Python: for each cell, each repeater within reach,
the terrain profile (up to 160 elevation samples), the learned layer's feature row (40 clutter
samples along the path, then every tree) and the radio model at each quadrature node. This
module computes the same numbers for whole blocks of cells (accel.backend(): CuPy on an NVIDIA
GPU, NumPy otherwise), so a map can be much finer and its terrain profiles longer:

* the terrain loss of each link is one CUDA thread on the GPU (the profile walked in registers,
  compiled without FMA contraction so that it rounds as Terrain.loss does); on the CPU, blocks
  of links x samples;
* the learned layer's trees are evaluated level by level for every link and every tree at once;
* the best link per 45-degree sector and quadrature node is a scatter-max, the product over the
  sectors and the Gauss-Hermite sum follow coverage.Reach.probability term for term.

Results match the Python path to rounding (the tests compare both); the Python path stays the
reference and the fallback when NumPy is missing.
"""
from __future__ import annotations

import math

from . import clutter as CL
from .learn import CLAMP_DB, NEAR_KM, PATH_SAMPLES, PATH_STEP_KM, SECTORS, STREET_GATE_M
from .planner import P_FLOOR
from .terrain import EARTH_M, MAX_LOSS_DB, REPEATER_HEIGHT_M

SQRT2 = math.sqrt(2.0)

_KERNEL_SRC = r"""
#define CUDART_NAN __longlong_as_double(0x7ff8000000000000ULL)
#define CUDART_INF __longlong_as_double(0x7ff0000000000000ULL)
#define CUDART_INF_F __int_as_float(0x7f800000)
__device__ __forceinline__ double elev(const double* __restrict__ z, int cols, int rows, double lat0, double lon0,
                                       double dy, double dx, double lat, double lon) {
    double x = (lon - lon0) / dx, y = (lat - lat0) / dy;
    if (!(x >= 0.0 && x <= cols - 1 && y >= 0.0 && y <= rows - 1)) return CUDART_NAN;
    int i = min((int)x, cols - 2), j = min((int)y, rows - 2);
    double a = x - i, b = y - j;
    long long k = (long long)j * cols + i;
    return (1.0 - b) * ((1.0 - a) * z[k] + a * z[k + 1]) + b * ((1.0 - a) * z[k + cols] + a * z[k + cols + 1]);
}

extern "C" __global__ void terrain_loss(const double* __restrict__ z, int cols, int rows,
        double lat0, double lon0, double dy, double dx,
        const double* __restrict__ alat, const double* __restrict__ alon,
        const double* __restrict__ blat, const double* __restrict__ blon, const double* __restrict__ dkm,
        double ha, double hb, double half_step_m, int max_n, double wl, double earth2, double sqrt2,
        double max_loss, double* __restrict__ out, long long n) {
    long long p = (long long)blockDim.x * blockIdx.x + threadIdx.x;
    if (p >= n) return;
    double la = alat[p], oa = alon[p], lb = blat[p], ob = blon[p];
    double za = elev(z, cols, rows, lat0, lon0, dy, dx, la, oa);
    double zb = elev(z, cols, rows, lat0, lon0, dy, dx, lb, ob);
    if (isnan(za) || isnan(zb)) { out[p] = CUDART_NAN; return; }
    double d_m = 1000.0 * dkm[p];
    if (d_m < 100.0) { out[p] = 0.0; return; }
    double c = ceil(d_m / half_step_m);
    int nn = c > max_n ? max_n : (int)c;
    if (nn < 2) nn = 2;
    double worst = -CUDART_INF;
    double ea = za + ha, eb = zb + hb;
    for (int i = 1; i < nn; ++i) {
        double t = (double)i / nn;
        double zz = elev(z, cols, rows, lat0, lon0, dy, dx, la + t * (lb - la), oa + t * (ob - oa));
        double span = d_m * d_m * t * (1.0 - t);
        double fresnel = sqrt(wl * span / d_m);
        double above = zz + span / earth2 - ((1.0 - t) * ea + t * eb);
        double v = sqrt2 * above / fresnel;
        if (v > worst) worst = v;
    }
    if (worst <= -0.78) { out[p] = 0.0; return; }
    double v = worst - 0.1;
    double loss = 6.9 + 20.0 * log10(hypot(v, 1.0) + v);
    out[p] = fmin(max_loss, fmax(0.0, loss));
}

// The same profile in single precision (Turing runs FP32 32 times faster than FP64): positions in
// grid index units (2 cm at worst over Belgium), elevations to the decimetre they are stored in,
// the clearance of each sample to ~1e-5 m; endpoints and the final loss stay in double.
__device__ __forceinline__ float elev32(const float* __restrict__ z, int cols, int rows, float x, float y) {
    int i = min(max((int)x, 0), cols - 2), j = min(max((int)y, 0), rows - 2);
    float a = x - i, b = y - j;
    long long k = (long long)j * cols + i;
    return (1.0f - b) * ((1.0f - a) * z[k] + a * z[k + 1]) + b * ((1.0f - a) * z[k + cols] + a * z[k + cols + 1]);
}

extern "C" __global__ void terrain_loss32(const double* __restrict__ zd, const float* __restrict__ z, int cols, int rows,
        double lat0, double lon0, double dy, double dx,
        const double* __restrict__ alat, const double* __restrict__ alon,
        const double* __restrict__ blat, const double* __restrict__ blon, const double* __restrict__ dkm,
        double ha, double hb, double half_step_m, int max_n, double wl, double earth2, double sqrt2,
        double max_loss, double* __restrict__ out, long long n) {
    long long p = (long long)blockDim.x * blockIdx.x + threadIdx.x;
    if (p >= n) return;
    double la = alat[p], oa = alon[p], lb = blat[p], ob = blon[p];
    double za = elev(zd, cols, rows, lat0, lon0, dy, dx, la, oa);
    double zb = elev(zd, cols, rows, lat0, lon0, dy, dx, lb, ob);
    if (isnan(za) || isnan(zb)) { out[p] = CUDART_NAN; return; }
    double d_m = 1000.0 * dkm[p];
    if (d_m < 100.0) { out[p] = 0.0; return; }
    double c = ceil(d_m / half_step_m);
    int nn = c > max_n ? max_n : (int)c;
    if (nn < 2) nn = 2;
    double xa = (oa - lon0) / dx, ya = (la - lat0) / dy, xb = (ob - lon0) / dx, yb = (lb - lat0) / dy;
    float fx = (float)xa, fy = (float)ya, fdx = (float)(xb - xa), fdy = (float)(yb - ya);
    float fd = (float)d_m, fwl = (float)wl, fe2 = (float)earth2, fea = (float)(za + ha), feb = (float)(zb + hb);
    float worst = -CUDART_INF_F;
    for (int i = 1; i < nn; ++i) {
        float t = (float)i / (float)nn;
        float zz = elev32(z, cols, rows, fx + t * fdx, fy + t * fdy);
        float span = fd * fd * t * (1.0f - t);
        float fresnel = sqrtf(fwl * span / fd);
        float above = zz + span / fe2 - ((1.0f - t) * fea + t * feb);
        worst = fmaxf(worst, 1.41421356f * above / fresnel);
    }
    double w = (double)worst;
    if (w <= -0.78) { out[p] = 0.0; return; }
    double v = w - 0.1;
    double loss = 6.9 + 20.0 * log10(hypot(v, 1.0) + v);
    out[p] = fmin(max_loss, fmax(0.0, loss));
}
"""
_FOREST_SRC = r"""
// ml.GBDT.predict for one row per thread: every tree in order from the base, each split as Python
// takes it (missing goes where nan_left says, else value <= threshold goes left). Plain FP64
// additions in the same order: the sum is Python's, bit for bit.
extern "C" __global__ void forest(const double* __restrict__ X, long long n, int nf,
                                  const int* __restrict__ feat, const double* __restrict__ thr,
                                  const unsigned char* __restrict__ nl, const int* __restrict__ left,
                                  const int* __restrict__ right, const double* __restrict__ val,
                                  int nt, int width, double base, double* __restrict__ out) {
    long long i = (long long)blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    const double* row = X + i * nf;
    double s = base;
    for (int t = 0; t < nt; t++) {
        const int o = t * width;
        int k = 0;
        int f = feat[o];
        while (f >= 0) {
            const double v = row[f];
            const bool go_left = isnan(v) ? (nl[o + k] != 0) : (v <= thr[o + k]);
            k = go_left ? left[o + k] : right[o + k];
            f = feat[o + k];
        }
        s += val[o + k];
    }
    out[i] = s;
}
"""
_KERNELS: dict = {}
SINGLE = True                  # the GPU walks profiles in FP32 (terrain_loss32); False: the FP64 twin


def _kernel(cp, name="terrain_loss"):
    k = _KERNELS.get(name)
    if k is None:
        # FP64 without FMA contraction rounds as Python does; the FP32 profile may contract
        opts = ("--fmad=false",) if name == "terrain_loss" else ()
        k = _KERNELS[name] = cp.RawKernel(_KERNEL_SRC, name, options=opts)
    return k


def B_errstate(B):
    """NumPy's warnings off for padded and masked lanes (their values are discarded)."""
    import contextlib
    return B.np.errstate(all="ignore") if not B.gpu else contextlib.nullcontext()


# --------------------------------------------------------------------------- normal CDF
def _erfc_np(np, x):
    """erfc to ~1e-13 absolute: Taylor series of erf below 3, Lentz continued fraction above."""
    x = np.asarray(x, dtype=np.float64)
    ax = np.abs(x)
    small = ax < 3.0
    xs = np.where(small, x, 0.0)
    term = xs.copy()
    total = xs.copy()
    x2 = xs * xs
    for n in range(1, 60):
        term = term * (-x2) / n
        total = total + term / (2 * n + 1)
    erf_small = 2.0 / math.sqrt(math.pi) * total
    xl = np.where(small, 3.0, ax)
    # erfc(x) = exp(-x^2)/sqrt(pi) / (x + (1/2)/(x + 1/(x + (3/2)/(x + 2/(x + ...)))))
    f = xl.copy()
    for k in range(60, 0, -1):
        f = xl + (k / 2.0) / f
    erfc_large = np.exp(-xl * xl) / math.sqrt(math.pi) / f
    erfc_large = np.where(x < 0, 2.0 - erfc_large, erfc_large)
    return np.where(small, 1.0 - erf_small, erfc_large)


class _Math:
    """The few special functions the radio model needs, on the backend's arrays."""

    def __init__(self, B):
        self.B, self.xp = B, B.xp
        self._erfc = None
        if B.gpu:
            from cupyx.scipy.special import erfc
            self._erfc = erfc
        else:
            try:
                from scipy.special import erfc
                self._erfc = erfc
            except ImportError:
                pass

    def Phi(self, z):
        if self._erfc is not None:
            return 0.5 * self._erfc(-z / SQRT2)
        return 0.5 * _erfc_np(self.xp, -z / SQRT2)


# --------------------------------------------------------------------------- grids
class Engine:
    """Terrain and clutter grids on the backend, and the per-link quantities read from them."""

    def __init__(self, B, terrain=None, clutter=None):
        self.B, self.xp = B, B.xp
        self.M = _Math(B)
        xp = self.xp
        self.terrain = terrain
        if terrain is not None:
            self.z = xp.asarray(terrain.values, dtype=xp.float64)
            self.z32 = self.z.astype(xp.float32) if B.gpu else None
        self.clutter = clutter
        if clutter is not None:
            np = B.np
            self.cl_h = xp.asarray(np.frombuffer(bytes(clutter.height), dtype=np.uint8))
            self.cl_c = xp.asarray(np.frombuffer(bytes(clutter.cover), dtype=np.uint8))

    # ------------------------------------------------------------------ terrain
    def _elev(self, lat, lon):
        xp, T = self.xp, self.terrain
        x, y = (lon - T.lon) / T.dx, (lat - T.lat) / T.dy
        ok = (x >= 0) & (x <= T.cols - 1) & (y >= 0) & (y <= T.rows - 1)
        xc, yc = xp.where(ok, x, 0.0), xp.where(ok, y, 0.0)
        i = xp.minimum(xc.astype(xp.int64), T.cols - 2)
        j = xp.minimum(yc.astype(xp.int64), T.rows - 2)
        a, b = xc - i, yc - j
        k = j * T.cols + i
        z = self.z
        v = (1 - b) * ((1 - a) * z[k] + a * z[k + 1]) + b * ((1 - a) * z[k + T.cols] + a * z[k + T.cols + 1])
        return xp.where(ok, v, xp.nan)

    def terrain_loss(self, alat, alon, blat, blon, dkm, ha: float, hb: float, max_n: int | None = None,
                     exact: bool = False):
        """Terrain.loss for every pair (a -> b); NaN where Terrain.loss returns None. ``exact``:
        the GPU walks the profile in FP64 (as Python rounds) instead of FP32."""
        xp, T = self.xp, self.terrain
        n = int(alat.shape[0])
        if T is None:
            return xp.full(n, xp.nan)
        max_n = int(max_n or getattr(T, "max_samples", 160))
        half = T.data["step_km"] * 500
        wl = 299.792458 / T.mhz
        if n == 0:
            return xp.zeros(0)
        if self.B.gpu:
            out = xp.empty(n, dtype=xp.float64)
            args = [xp.ascontiguousarray(v, dtype=xp.float64) for v in (alat, alon, blat, blon, dkm)]
            threads = 256
            single = SINGLE and not exact
            head = (self.z, self.z32) if single else (self.z,)
            _kernel(xp, "terrain_loss32" if single else "terrain_loss")(((n + threads - 1) // threads,), (threads,),
                        (*head, xp.int32(T.cols), xp.int32(T.rows), xp.float64(T.lat), xp.float64(T.lon),
                         xp.float64(T.dy), xp.float64(T.dx), *args, xp.float64(ha), xp.float64(hb),
                         xp.float64(half), xp.int32(max_n), xp.float64(wl), xp.float64(2 * EARTH_M),
                         xp.float64(SQRT2), xp.float64(MAX_LOSS_DB), out, xp.int64(n)))
            return out
        with B_errstate(self.B):
            return self._terrain_loss_cpu(alat, alon, blat, blon, dkm, ha, hb, max_n, half, wl, n)

    def _terrain_loss_cpu(self, alat, alon, blat, blon, dkm, ha, hb, max_n, half, wl, n):
        xp = self.xp
        out = xp.empty(n, dtype=xp.float64)
        za, zb = self._elev(alat, alon), self._elev(blat, blon)
        d_m = 1000 * dkm
        nn = xp.clip(xp.ceil(d_m / half), 2, max_n).astype(xp.int64)
        budget = 4_000_000
        order = xp.argsort(nn)          # similar profile lengths together: less padding
        sorted_nn = nn[order]
        p0 = 0
        while p0 < n:
            p1 = min(n, p0 + max(1, budget // int(sorted_nn[p0])))
            while p1 > p0 + 1 and (p1 - p0) * int(sorted_nn[p1 - 1]) > budget:
                p1 = p0 + (p1 - p0) // 2
            idx = order[p0:p1]
            s_max = int(nn[idx].max())
            k = xp.arange(1, s_max, dtype=xp.float64)[None, :]
            nk = nn[idx][:, None].astype(xp.float64)
            t = xp.where(k < nk, k / nk, 0.5)          # padding past a profile's end: any point inside
            la, oa, lb, ob = alat[idx][:, None], alon[idx][:, None], blat[idx][:, None], blon[idx][:, None]
            zz = self._elev(la + t * (lb - la), oa + t * (ob - oa))
            dm = d_m[idx][:, None]
            span = dm * dm * t * (1 - t)
            fresnel = xp.sqrt(wl * span / dm)
            above = zz + span / (2 * EARTH_M) - ((1 - t) * (za[idx][:, None] + ha) + t * (zb[idx][:, None] + hb))
            v = SQRT2 * above / fresnel
            v = xp.where(k < nk, v, -xp.inf)
            worst = v.max(axis=1)
            vv = worst - 0.1
            loss = xp.minimum(MAX_LOSS_DB, xp.maximum(0.0, 6.9 + 20 * xp.log10(xp.hypot(vv, 1.0) + vv)))
            out[idx] = xp.where(worst <= -0.78, 0.0, loss)
            p0 = p1
        out = xp.where(d_m < 100, 0.0, out)
        return xp.where(xp.isnan(za) | xp.isnan(zb), xp.nan, out)

    # ------------------------------------------------------------------ clutter
    def clutter_at(self, lat, lon):
        """(height m, cover share) of each point's cell, NaN without data (Clutter.at)."""
        xp, C = self.xp, self.clutter
        i = xp.rint((lon - C.lon) / C.dlon).astype(xp.int64)
        j = xp.rint((lat - C.lat) / C.dlat).astype(xp.int64)
        ok = (i >= 0) & (i < C.cols) & (j >= 0) & (j < C.rows)
        k = xp.where(ok, j * C.cols + i, 0)
        h, c = self.cl_h[k], self.cl_c[k]
        ok &= (h != CL.NODATA) & (c != CL.NODATA)
        return xp.where(ok, h * CL.HEIGHT_UNIT_M, xp.nan), xp.where(ok, c / 250, xp.nan)

    def street_loss(self, h, c, device_m: float):
        xp = self.xp
        above = h - device_m
        val = xp.minimum(1.0, c / CL.COVER_FULL) * xp.minimum(CL.MAX_LOSS_DB, xp.maximum(0.0, self.clutter.k_db + 20 * xp.log10(xp.where(above > 0, above, 1.0))))
        return xp.where((above <= 0) | (c <= 0), 0.0, val)

    def shift(self, lat, lon, device_m: float, ref_db: float):
        """Clutter.shift for every point: 0 without data."""
        xp = self.xp
        h, c = self.clutter_at(lat, lon)
        loss = self.street_loss(xp.nan_to_num(h), xp.nan_to_num(c), device_m)
        out = xp.clip(ref_db - loss, -CL.MAX_LOSS_DB_SHIFT, CL.MAX_GAIN_DB_SHIFT)
        return xp.where(xp.isnan(h), 0.0, out)

    def path(self, alat, alon, blat, blon, dkm):
        """learn.Geo.path for every pair: mean cover and height along the path, obstruction near
        each end; NaN where Geo.path returns None."""
        xp = self.xp
        n = int(alat.shape[0])
        nan = xp.full(n, xp.nan)
        if self.clutter is None or n == 0:
            return nan, nan, nan, nan
        nn = xp.clip(xp.ceil(dkm / PATH_STEP_KM), 4, PATH_SAMPLES).astype(xp.float64)
        cov = xp.zeros(n)
        hts = xp.zeros(n)
        cnt = xp.zeros(n)
        na = xp.zeros(n)
        ka = xp.zeros(n)
        nb = xp.zeros(n)
        kb = xp.zeros(n)
        for i in range(1, PATH_SAMPLES):
            t = i / nn
            use = i < nn
            h, c = self.clutter_at(alat + t * (blat - alat), alon + t * (blon - alon))
            ok = use & ~xp.isnan(h)
            h0, c0 = xp.where(ok, h, 0.0), xp.where(ok, c, 0.0)
            cov += c0
            hts += h0
            cnt += ok
            hc = h0 * c0
            near_a = ok & (t * dkm <= NEAR_KM)
            near_b = ok & ((1.0 - t) * dkm <= NEAR_KM)
            na += xp.where(near_a, hc, 0.0)
            ka += near_a
            nb += xp.where(near_b, hc, 0.0)
            kb += near_b
        some = cnt > 0
        safe = xp.where(some, cnt, 1.0)
        return (xp.where(some, cov / safe, xp.nan), xp.where(some, hts / safe, xp.nan),
                xp.where(some & (ka > 0), na / xp.where(ka > 0, ka, 1.0), xp.nan),
                xp.where(some & (kb > 0), nb / xp.where(kb > 0, kb, 1.0), xp.nan))


class Trees:
    """A GBDT payload (ml.GBDT.to_json) as padded arrays, evaluated for many rows at once."""

    def __init__(self, B, payload: dict):
        self.B, self.xp = B, B.xp
        np, xp = B.np, B.xp
        trees = payload["trees"]
        self.base = float(payload.get("base", 0.0))
        self.n = len(trees)
        width = max((len(t[0]) for t in trees), default=1)
        feat = np.full((max(1, self.n), width), -1, dtype=np.int64)
        thr = np.zeros((max(1, self.n), width))
        nl = np.zeros((max(1, self.n), width), dtype=bool)
        left = np.zeros((max(1, self.n), width), dtype=np.int64)
        right = np.zeros((max(1, self.n), width), dtype=np.int64)
        val = np.zeros((max(1, self.n), width))
        depth = 0
        for k, (f, th, n_l, lf, rt, v) in enumerate(trees):
            m = len(f)
            feat[k, :m], thr[k, :m], nl[k, :m] = f, th, n_l
            left[k, :m], right[k, :m], val[k, :m] = lf, rt, v
            depth = max(depth, _depth(f, lf, rt))
        self.depth = depth
        self.width = width
        if B.gpu:      # the forest kernel's own copies: 32-bit indices, bytes for the flags
            self.k_feat, self.k_left, self.k_right = (xp.asarray(a.astype(np.int32)) for a in (feat, left, right))
            self.k_nl = xp.asarray(nl.astype(np.uint8))
        self.compiled = None
        if not B.gpu:
            try:
                from .forestfast import Forest
            except ImportError:      # no Numba: the NumPy gathers below
                pass
            else:
                self.compiled = Forest(feat, thr, nl, left, right, val, self.base)
        self.feat, self.thr, self.nl = xp.asarray(feat), xp.asarray(thr), xp.asarray(nl)
        self.left, self.right, self.val = xp.asarray(left), xp.asarray(right), xp.asarray(val)
        self.rows_t = xp.arange(max(1, self.n))[None, :]

    def predict(self, X):
        """Sum of the trees for each row of X (rows x features, NaN = missing)."""
        xp = self.xp
        n = X.shape[0]
        if not self.n or n == 0:
            return xp.full(n, self.base)
        if self.B.gpu:
            return self._predict_kernel(X)
        if self.compiled is not None:
            return self.compiled.predict(X)
        return self._predict_arrays(X)

    def _predict_kernel(self, X):
        """One thread per row walks every tree (fastgrid._FOREST_SRC): on the GPU the gathers of
        _predict_arrays cost 1.7 s per million rows with 300 trees, which a regional coverage map
        with the learned layer multiplies by hundreds."""
        xp, np = self.xp, self.B.np
        if "forest" not in _KERNELS:
            _KERNELS["forest"] = xp.RawKernel(_FOREST_SRC, "forest", options=("--fmad=false",))
        X = xp.ascontiguousarray(X, dtype=xp.float64)
        n, nf = X.shape
        out = xp.empty(n, dtype=xp.float64)
        threads = 256
        _KERNELS["forest"](((n + threads - 1) // threads,), (threads,),
                           (X, np.int64(n), np.int32(nf), self.k_feat, self.thr, self.k_nl, self.k_left, self.k_right,
                            self.val, np.int32(self.n), np.int32(self.width), np.float64(self.base), out))
        return out

    def _predict_arrays(self, X):
        xp = self.xp
        n = X.shape[0]
        out = xp.empty(n)
        step = max(1, 4_000_000 // self.n)
        for a in range(0, n, step):
            Xa = X[a:a + step]
            m = Xa.shape[0]
            k = xp.zeros((m, self.n), dtype=xp.int64)
            rows = xp.arange(m)[:, None]
            for _ in range(self.depth):
                f = self.feat[self.rows_t, k]
                leaf = f < 0
                v = Xa[rows, xp.maximum(f, 0)]
                go_left = xp.where(xp.isnan(v), self.nl[self.rows_t, k], v <= self.thr[self.rows_t, k])
                nxt = xp.where(go_left, self.left[self.rows_t, k], self.right[self.rows_t, k])
                k = xp.where(leaf, k, nxt)
            out[a:a + m] = self.base + self.val[self.rows_t, k].sum(axis=1)
        return out


def _depth(feat, left, right) -> int:
    best, stack = 0, [(0, 0)]
    while stack:
        k, d = stack.pop()
        if feat[k] < 0:
            best = max(best, d)
        else:
            stack += [(left[k], d + 1), (right[k], d + 1)]
    return best


# --------------------------------------------------------------------------- reach on arrays
class ArrayReach:
    """coverage.Reach's numbers for many points at once. ``terrain`` overrides the Reach's own
    (a finer map grid); ``max_samples`` the profile length cap of the terrain loss."""

    def __init__(self, B, reach, terrain=None, max_samples: int | None = None):
        self.B, self.xp, self.R = B, B.xp, reach
        np, xp = B.np, B.xp
        self.T = terrain if terrain is not None else reach.terrain
        self.max_samples = max_samples
        self.E = Engine(B, self.T, reach.clutter)
        self.M = self.E.M
        nodes = reach.nodes
        self.pk = [n[0] for n in nodes]
        col = lambda k: xp.asarray(np.array([n[k] for n in nodes], dtype=np.float64).reshape(-1))
        self.nx, self.ny, self.nlat, self.nlon, self.ntx, self.nrx = (col(k) for k in range(1, 7))
        L = reach.learned
        self.trees = Trees(B, L.payload["trees"]) if L.applied else None
        if L.applied:
            te = np.full((max(1, len(nodes)), SECTORS), np.nan)
            for k, pk in enumerate(self.pk):
                v = L.te.get(pk)
                if v:
                    te[k] = [np.nan if x is None else x for x in v]
            self.te = xp.asarray(te)
        self.seff = None
        if L.applied and L.street_effects:
            self.seff = xp.asarray(np.array([L.street_effects.get(pk, 0.0) for pk in self.pk] or [0.0], dtype=np.float64))

    # ------------------------------------------------------------------ pieces
    def offsets(self, lat, lon, device: str):
        """Reach.offset for every point."""
        R, xp = self.R, self.xp
        dev, height, _ = R.table[device]
        ref = R.clutter_ref.get(device)
        if R.clutter is None or ref is None:
            return xp.full(lat.shape[0], float(dev))
        return dev + self.E.shift(lat, lon, height, ref)

    def range_km(self, eff, p: float = P_FLOOR, lo: float = 0.1, hi: float = 200.0):
        """radio.range_km for every effect (bisection in log-distance on the Student-t p_link)."""
        xp, m = self.xp, self.R.model

        def pl(d):
            x = xp.log10(xp.maximum(d, 0.3)) - m["xbar"]
            if m.get("block_a0") is None:
                po = 1.0
            else:
                zb = m["block_a0"] + m["block_a1"] * x
                po = 1.0 - xp.where(zb > -40, 1.0 / (1.0 + xp.exp(-xp.maximum(zb, -40.0))), 0.0)
            z = (m["mu"] + eff + 0.0 + m["beta"] * x - m["c"] - 0.0) / m["tau"]
            u = z / xp.sqrt(4.0 + z * z)
            return po * (0.5 + 0.75 * u * (1.0 - u * u / 3.0))

        n = eff.shape[0]
        a = xp.full(n, math.log10(lo))
        b = xp.full(n, math.log10(hi))
        for _ in range(40):
            mid = 0.5 * (a + b)
            ok = pl(10.0 ** mid) >= p
            a = xp.where(ok, mid, a)
            b = xp.where(ok, b, mid)
        r = 10.0 ** (0.5 * (a + b))
        r = xp.where(pl(xp.full(n, hi)) >= p, hi, r)
        return xp.where(pl(xp.full(n, lo)) < p, 0.0, r)

    def sector_of(self, dx, dy):
        xp = self.xp
        a = (xp.degrees(xp.arctan2(dx, dy)) + 360) % 360
        return (xp.floor((a + 180 / SECTORS) / (360 / SECTORS)).astype(xp.int64)) % SECTORS

    def learned_sector(self, nlat, nlon, lat, lon):
        """learn.sector(node, device)."""
        xp = self.xp
        dx = (lon - nlon) * 111.32 * xp.cos(xp.radians(nlat))
        dy = (lat - nlat) * 110.574
        deg = (xp.arctan2(dx, dy) * (180.0 / math.pi) + 360.0) % 360.0
        return xp.floor((deg + 22.5) / 45.0).astype(xp.int64) % SECTORS

    RESIDUAL_PAIRS = 500_000      # pairs per slice: clutter profiles take 40 samples a pair

    def residual(self, lat, lon, ni, d, h_dev: float, raw, shift: float):
        """Learned.device_residual for each pair (device at lat/lon, node index ni), in slices of
        RESIDUAL_PAIRS: a whole probability chunk (8 million pairs on the GPU) with its clutter
        profiles ran a 8 GB card out of memory on the Belgian map."""
        xp = self.xp
        n = lat.shape[0]
        k = self.RESIDUAL_PAIRS
        if n <= k:
            return self._residual(lat, lon, ni, d, h_dev, raw, shift)
        return xp.concatenate([self._residual(lat[a:a + k], lon[a:a + k], ni[a:a + k], d[a:a + k], h_dev, raw[a:a + k], shift)
                               for a in range(0, n, k)])

    def _residual(self, lat, lon, ni, d, h_dev: float, raw, shift: float):
        xp, E = self.xp, self.E
        nlat, nlon = self.nlat[ni], self.nlon[ni]
        n = lat.shape[0]
        s = self.learned_sector(nlat, nlon, lat, lon)
        te_tx = self.te[ni, s]
        if self.R.clutter is not None:
            ha, ca = E.clutter_at(nlat, nlon)
            hb, cb = E.clutter_at(lat, lon)
            cov, hts, near_a, near_b = E.path(nlat, nlon, lat, lon, d)
        else:
            ha = ca = hb = cb = cov = hts = near_a = near_b = xp.full(n, xp.nan)
        X = xp.stack([xp.log10(xp.maximum(d, 0.05)), raw, xp.full(n, float(h_dev)), self.ntx[ni], xp.zeros(n), te_tx,
                      xp.full(n, xp.nan), ha, ca, hb, cb, cov, hts, near_a, near_b], axis=1)
        out = self.trees.predict(X) + shift
        if self.seff is not None and h_dev <= STREET_GATE_M:       # the repeaters' street effects, gated like the street trees
            out = out + self.seff[ni]
        return xp.clip(out, -CLAMP_DB, CLAMP_DB)

    def link_loss(self, lat, lon, ni, d, height: float, exact: bool = False):
        """(loss after the learned residual, raw terrain loss) for each pair, as Reach.link_loss;
        ``exact``: the terrain profiles in FP64 on the GPU too (Engine.terrain_loss)."""
        xp = self.xp
        raw = self.E.terrain_loss(lat, lon, self.nlat[ni], self.nlon[ni], d, height, REPEATER_HEIGHT_M, self.max_samples,
                                  exact=exact)
        loss = xp.nan_to_num(raw, nan=0.0)
        if self.trees is not None:
            loss = loss - self.residual(lat, lon, ni, d, height, raw, self.R.learned.shift)
        return loss, raw

    # ------------------------------------------------------------------ probability
    def probability(self, lat, lon, device: str = "street", quad: int = 3, chunk: int | None = None):
        """Reach.probability(lat, lon, device, quad)[0] for every point (numpy array on the host)."""
        from .coverage import GH
        B, xp, R = self.B, self.xp, self.R
        np = B.np
        lat = xp.asarray(lat, dtype=xp.float64)
        lon = xp.asarray(lon, dtype=xp.float64)
        n = lat.shape[0]
        _, height, spread = R.table[device]
        sigma = math.hypot(R.sigma, spread)
        nodes_q = GH[quad] if sigma > 0 else GH[1]
        dev = self.offsets(lat, lon, device)
        cut = self.range_km(dev + nodes_q[-1][0] * sigma + R.max_eff)
        x, y = (lon - R.P.lon0) * R.P.kx, (lat - R.P.lat0) * R.P.ky
        m = R.model
        out = np.zeros(n)
        nn = len(self.pk)
        if nn == 0 or n == 0:
            return self._field(out, lat, lon, device)
        chunk = chunk or max(1, (8_000_000 if B.gpu else 1_000_000) // nn)
        for a in range(0, n, chunk):
            b = min(n, a + chunk)
            dx = self.nx[None, :] - x[a:b, None]
            dy = self.ny[None, :] - y[a:b, None]
            d = xp.hypot(dx, dy)
            ci, ni = xp.nonzero(d <= cut[a:b, None])
            top = xp.zeros((len(nodes_q), (b - a) * SECTORS))
            if ci.shape[0]:
                dd = d[ci, ni]
                plat, plon = lat[a:b][ci], lon[a:b][ci]
                loss, _ = self.link_loss(plat, plon, ni, dd, height)
                sec = self.sector_of(dx[ci, ni], dy[ci, ni])
                key = ci * SECTORS + sec
                xl = xp.log10(xp.maximum(dd, 0.3)) - m["xbar"]
                if m.get("block_a0") is None:
                    po = 1.0
                else:
                    zb = m["block_a0"] + m["block_a1"] * xl
                    po = 1.0 - xp.where(zb > -40, 1.0 / (1.0 + xp.exp(-xp.maximum(zb, -40.0))), 0.0)
                bx = m["beta"] * xl
                tx, rx = self.ntx[ni], self.nrx[ni]
                pdev = dev[a:b][ci]
                for k, (z, _) in enumerate(nodes_q):
                    e = pdev + z * sigma
                    z1 = (m["mu"] + e + rx + bx - m["c"] - loss) / m["tau"]
                    z2 = (m["mu"] + tx + e + bx - m["c"] - loss) / m["tau"]
                    p = po * self.M.Phi(xp.minimum(z1, z2))
                    _scatter_max(B, top[k], key, p)
            miss = (1.0 - top.reshape(len(nodes_q), b - a, SECTORS)).prod(axis=2)
            pc = sum(w * (1.0 - miss[k]) for k, (_, w) in enumerate(nodes_q))
            out[a:b] = B.asnumpy(xp.clip(pc, 0.0, 1.0))
        B.free()
        return self._field(out, lat, lon, device)

    def _field(self, out, lat, lon, device):
        R = self.R
        if R.field is None or device != "street":
            return out
        lat, lon = self.B.asnumpy(lat), self.B.asnumpy(lon)
        for k in range(out.shape[0]):
            out[k] = R.field.apply(float(out[k]), float(lat[k]), float(lon[k]))
        return out

    def centre_learned(self, radius_km: float, step_km: float = 2.0) -> float:
        """Reach.centre_learned on arrays: the mean learned residual of street links over the region."""
        from .coverage import GH
        import math as _m
        B, xp, R = self.B, self.xp, self.R
        if not R.learned.applied:
            return 0.0
        R.learned.shift = 0.0
        height = R.table["street"][1]
        cut = R._cut(R.table["street"][0], GH[5][-1][0], _m.hypot(R.sigma, R.table["street"][2]))
        k = int(radius_km // step_km)
        pts = [(i * step_km, j * step_km) for i in range(-k, k + 1) for j in range(-k, k + 1)
               if _m.hypot(i * step_km, j * step_km) <= radius_km]
        if not pts or not self.pk:
            R.learned.shift = 0.0
            return 0.0
        np = B.np
        x = xp.asarray(np.array([p[0] for p in pts]))
        y = xp.asarray(np.array([p[1] for p in pts]))
        lat, lon = R.P.lat0 + y / R.P.ky, R.P.lon0 + x / R.P.kx
        total, count = 0.0, 0
        nn = len(self.pk)
        chunk = max(1, (8_000_000 if B.gpu else 1_000_000) // nn)
        T = R.terrain
        for a in range(0, len(pts), chunk):
            b = min(len(pts), a + chunk)
            d = xp.hypot(self.nx[None, :] - x[a:b, None], self.ny[None, :] - y[a:b, None])
            ci, ni = xp.nonzero(d <= cut)
            if not ci.shape[0]:
                continue
            dd = d[ci, ni]
            plat, plon = lat[a:b][ci], lon[a:b][ci]
            if T is not None:
                eng = self.E if self.T is T else Engine(B, T, R.clutter)
                raw = eng.terrain_loss(plat, plon, self.nlat[ni], self.nlon[ni], dd, height, REPEATER_HEIGHT_M)
            else:
                raw = xp.full(dd.shape[0], xp.nan)
            res = self.residual(plat, plon, ni, dd, height, raw, 0.0)
            total += float(res.sum())
            count += int(res.shape[0])
        B.free()
        R.learned.shift = round(-total / count, 3) if count else 0.0
        return R.learned.shift


def _scatter_max(B, out, idx, val):
    B.xp.maximum.at(out, idx, val)
