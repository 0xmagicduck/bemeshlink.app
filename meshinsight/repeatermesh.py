"""The shape of a repeater from its outlines: the kernel that community workers run (compute/mesh.py).

In: black and white outlines of the repeater, with where each camera stood (scanprep.py makes them): no picture ever
reaches a worker. Out: which cells of a fine grid are inside the repeater (run_job). Finding them is most of the work.

The shape is what every outline allows: a point belongs to the repeater when all the pictures but one or two see it
inside the cut-out. A thin antenna survives that, where a neural or a stereo method loses it. The site works the cells
near the surface out again, which is quick once it knows where to look, and refuses an answer that differs (shape). It
then smooths the surface without rounding its edges, reduces it to a few thousand triangles and paints it (scanpaint.py).

This file alone makes the kernel's identity (compute/mesh.py hashes it): it imports nothing from the project, and
needs NumPy, SciPy and Numba, which every worker's image carries.
"""
from __future__ import annotations

import json
import math
import struct
import zlib

import numpy as np
from numba import njit
from scipy import ndimage as ndi, sparse
from scipy.sparse import csgraph

IN, OUT = b"BMLCUT\x01\x00", b"BMLRAW\x01\x00"
MOST_VIEWS, MOST_SIDE, MOST_BYTES = 120, 2048, 1 << 29
CELLS, MOST_CELLS = 384, 24_000_000      # along the longest side of the repeater, and in all: a volunteer lends 2 GB
MISS = 0.04                 # share of the pictures that may be wrong about a point
TRIANGLES = 9000


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------- what travels
def pack(views, lo, hi, colour=True) -> bytes:
    """``views``: dicts of f, cx, cy (pixels), R, t (camera from world, x right, y down, z forward), mask (h, w) and
    rgb (h, w, 3). Only the pixels inside the cut-out are kept, and without ``colour`` none at all."""
    head, body = [], []
    for v in views:
        mask = np.asarray(v["mask"], bool)
        body.append(np.packbits(mask).tobytes())
        if colour:
            rgb = np.asarray(v["rgb"], np.uint8)[mask].astype(np.int16)
            body.append(np.diff(rgb, axis=0, prepend=np.zeros((1, 3), np.int16)).astype(np.uint8).T.tobytes())
        head.append({"w": mask.shape[1], "h": mask.shape[0], "n": int(mask.sum()) if colour else 0, **{k: float(v[k]) for k in ("f", "cx", "cy")},
                     "R": np.asarray(v["R"], float).ravel().tolist(), "t": np.asarray(v["t"], float).ravel().tolist()})
    text = json.dumps({"lo": list(map(float, lo)), "hi": list(map(float, hi)), "colour": colour, "views": head}).encode()
    return IN + zlib.compress(struct.pack("<I", len(text)) + text + b"".join(body), 6)


def unpack(data: bytes):
    if data[:len(IN)] != IN:
        raise ValueError("not a set of cut-outs")
    raw = _inflate(data[len(IN):])
    size = struct.unpack_from("<I", raw)[0]
    head, at, views = json.loads(raw[4:4 + size]), 4 + size, []
    if not 3 <= len(head["views"]) <= MOST_VIEWS:
        raise ValueError("too few or too many pictures")
    for v in head["views"]:
        w, h, n = v["w"], v["h"], v["n"]
        if not (0 < w <= MOST_SIDE and 0 < h <= MOST_SIDE and 0 <= n <= w * h):
            raise ValueError("a picture out of bounds")
        bits = (w * h + 7) // 8
        mask = np.unpackbits(np.frombuffer(raw, np.uint8, bits, at), count=w * h).reshape(h, w).astype(bool)
        colour = np.cumsum(np.frombuffer(raw, np.uint8, 3 * n, at + bits).reshape(3, n), axis=1, dtype=np.uint8).T
        at += bits + 3 * n
        rgb = np.zeros((h, w, 3), np.uint8) if head["colour"] else None
        if rgb is not None:
            rgb[mask] = colour
        views.append(View(v["f"], v["cx"], v["cy"], v["R"], v["t"], mask, rgb))
    return views, np.array(head["lo"], float), np.array(head["hi"], float)


def _inflate(data):
    engine = zlib.decompressobj()
    raw = engine.decompress(data, MOST_BYTES)
    if not engine.eof:
        raise ValueError("too large")
    return raw


class View:
    def __init__(self, f, cx, cy, R, t, mask, rgb):
        self.k = np.array([f, cx, cy], np.float32)
        self.R, self.t = np.array(R, np.float32).reshape(3, 3), np.array(t, np.float32).reshape(3)
        self.mask, self.rgb = mask, rgb
        self.eye = -self.R.T @ self.t

    def project(self, p):
        q = p @ self.R.T + self.t
        z = np.maximum(q[:, 2], 1e-6)
        return np.stack([self.k[0] * q[:, 0] / z + self.k[1], self.k[0] * q[:, 1] / z + self.k[2], q[:, 2]], 1).astype(np.float32)


# ------------------------------------------------------------------- the shape
# without fastmath: the site must find what another kind of processor found
@njit(cache=True, nogil=True)
def _bilinear(img, x, y):
    x0, y0 = int(np.floor(x)), int(np.floor(y))
    fx, fy = x - x0, y - y0
    return ((img[y0, x0] * (1 - fx) + img[y0, x0 + 1] * fx) * (1 - fy) + (img[y0 + 1, x0] * (1 - fx) + img[y0 + 1, x0 + 1] * fx) * fy)


@njit(cache=True, nogil=True)
def _carve(low, seen, todo, lo, step, field, k, R, t, grow):
    """One picture's word on every cell of ``todo``: how deep it is inside the outline, in metres; the few lowest are kept."""
    nx, ny, nz = todo.shape
    h, w = field.shape
    keep, at = low.shape[1], -1
    for i in range(nx):
        x = lo[0] + i * step
        for j in range(ny):
            y = lo[1] + j * step
            ax, ay, az = R[0, 0] * x + R[0, 1] * y + t[0], R[1, 0] * x + R[1, 1] * y + t[1], R[2, 0] * x + R[2, 1] * y + t[2]
            for n in range(nz):
                if not todo[i, j, n]:
                    continue
                at += 1
                z = lo[2] + n * step
                qz = az + R[2, 2] * z
                if qz < 1e-3:
                    continue
                u, v = k[0] * (ax + R[0, 2] * z) / qz + k[1], k[0] * (ay + R[1, 2] * z) / qz + k[2]
                if not (0 <= u < w - 1 and 0 <= v < h - 1):
                    continue
                seen[at] += 1
                d = (_bilinear(field, u, v) + grow) * qz / k[0]
                for s in range(keep):
                    if d < low[at, s]:
                        d, low[at, s] = low[at, s], d


def _signed(mask):
    return (ndi.distance_transform_edt(mask) - ndi.distance_transform_edt(~mask) + np.where(mask, -0.5, 0.5)).astype(np.float32)


def hull(views, lo, step, todo, cancelled=lambda: False):
    """How deep each cell of ``todo`` lies in the shape (metres, positive inside): the word of the pictures that see it, but
    for the ``MISS`` worst. A picture that does not see the cell says nothing; fewer than a fifth is not enough."""
    miss = max(1, round(MISS * len(views)))
    low, seen = np.full((int(todo.sum()), miss + 1), 1e3, np.float32), np.zeros(int(todo.sum()), np.uint8)
    for view in views:
        if cancelled():
            raise Cancelled
        _carve(low, seen, todo, lo.astype(np.float32), np.float32(step), _signed(view.mask), view.k, view.R, view.t, np.float32(0.5))
    depth = np.clip(low[:, miss], -4 * step, 4 * step)
    depth[seen < max(3, len(views) // 5)] = -step
    return depth


def _smoothed(field, step):
    """Without its crumbs, and closed at the edges of the grid."""
    field = ndi.gaussian_filter(field, 0.8)
    for axis in range(3):
        for end in (0, -1):
            field[tuple(end if a == axis else slice(None) for a in range(3))] = -step
    return field


def nets(field, lo, step):
    """Surface nets: one point in each cell that the surface crosses, two triangles across each edge that it cuts."""
    inside = field > 0
    corners = [(i, j, k) for i in (0, 1) for j in (0, 1) for k in (0, 1)]
    n = np.array(field.shape)
    count = np.zeros(n - 1, np.int8)
    for o in corners:
        count += inside[tuple(slice(a, m - 1 + a) for a, m in zip(o, n))]
    cells = np.argwhere((count > 0) & (count < 8))
    index = np.full(n - 1, -1, np.int64)
    index[tuple(cells.T)] = np.arange(len(cells))
    value = np.stack([field[tuple((cells + o).T)] for o in corners])
    total, crossings = np.zeros((len(cells), 3)), np.zeros(len(cells))
    for a in range(8):
        for b in range(a + 1, 8):
            d = np.subtract(corners[b], corners[a])
            if np.abs(d).sum() != 1:
                continue
            cut = (value[a] > 0) != (value[b] > 0)
            t = np.where(cut, value[a] / np.where(cut, value[a] - value[b], 1), 0)
            total += cut[:, None] * (np.array(corners[a]) + t[:, None] * d)
            crossings += cut
    points, faces = lo + (cells + total / np.maximum(crossings, 1)[:, None]) * step, []
    unit = np.eye(3, dtype=np.int64)
    for d in range(3):
        near = inside[tuple(slice(0, -1) if a == d else slice(1, -1) for a in range(3))]
        far = inside[tuple(slice(1, None) if a == d else slice(1, -1) for a in range(3))]
        edges = np.argwhere(near != far) + 1 - unit[d]
        if len(edges):
            a, b = unit[(d + 1) % 3], unit[(d + 2) % 3]
            quad = np.stack([index[tuple((edges - back).T)] for back in (a + b, b, 0 * a, a)], 1)
            outward = inside[tuple(edges.T)]
            quad[~outward] = quad[~outward][:, ::-1]
            faces += [quad[:, [0, 1, 2]], quad[:, [0, 2, 3]]]
    if not faces:
        raise ValueError("nothing in common between the outlines")
    faces = np.concatenate(faces)
    return points, faces[(faces >= 0).all(1)]


def _compact(points, faces):
    used = np.zeros(len(points), bool)
    used[faces] = True
    return points[used], (np.cumsum(used) - 1)[faces]


def _largest(points, faces, share):
    """Without the crumbs: a piece of its own must hold ``share`` of the triangles of the largest."""
    graph = sparse.coo_matrix((np.ones(2 * len(faces)), (faces[:, [0, 1]].ravel("F"), faces[:, [1, 2]].ravel("F"))), (len(points),) * 2)
    piece = csgraph.connected_components(graph, False)[1][faces[:, 0]]
    count = np.bincount(piece)
    return _compact(points, faces[count[piece] >= share * count.max()])


def normals(points, faces):
    n = np.cross(points[faces[:, 1]] - points[faces[:, 0]], points[faces[:, 2]] - points[faces[:, 0]])
    size = np.linalg.norm(n, axis=1)
    return n / np.maximum(size, 1e-20)[:, None], size / 2


def _neighbours(faces, count):
    """The pairs of triangles that share an edge, both ways."""
    edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), 1)
    key = edges[:, 0] * count + edges[:, 1]
    order = np.argsort(key, kind="stable")
    same = key[order][1:] == key[order][:-1]
    face = np.tile(np.arange(len(faces)), 3)[order]
    a, b = face[:-1][same], face[1:][same]
    return np.r_[a, b], np.r_[b, a]


def smooth(points, faces, waves=6, rounds=12, sigma=0.35):
    """The steps of the grid go (Taubin: without shrinking), then faces turn to the average of those that look the same
    way: a box stays a box, with flat sides and sharp edges."""
    p, count = points.astype(np.float64), len(points)
    i, j = faces[:, [0, 1, 2, 1, 2, 0]].ravel("F"), faces[:, [1, 2, 0, 0, 1, 2]].ravel("F")
    ring = sparse.coo_matrix((np.ones(len(i)), (i, j)), (count, count)).tocsr()
    ring.data[:] = 1
    ring = sparse.diags(1 / np.maximum(np.asarray(ring.sum(1)).ravel(), 1)) @ ring
    for _ in range(waves):
        p += 0.5 * (ring @ p - p)
        p -= 0.52 * (ring @ p - p)
    a, b = _neighbours(faces, count)
    n, area = normals(p, faces)
    for _ in range(rounds):
        weight = np.exp(-((n[a] - n[b]) ** 2).sum(1) / (2 * sigma ** 2)) * area[b]
        n = n * area[:, None] + np.stack([np.bincount(a, weight * n[b, c], len(faces)) for c in range(3)], 1)
        n /= np.maximum(np.linalg.norm(n, axis=1), 1e-20)[:, None]
    shared = np.maximum(np.bincount(faces.ravel(), minlength=count), 1)[:, None]
    for _ in range(rounds):
        centre, move = p[faces].mean(1), np.zeros_like(p)
        for k in range(3):
            step = (n * (centre - p[faces[:, k]])).sum(1)[:, None] * n
            move += np.stack([np.bincount(faces[:, k], step[:, c], count) for c in range(3)], 1)
        p += move / shared
    return p


# ------------------------------------------------------------- fewer triangles
@njit(cache=True, nogil=True)
def _det(q, a, b, c, d, e, f, g, h, i):
    return q[a]*q[e]*q[i] + q[c]*q[d]*q[h] + q[b]*q[f]*q[g] - q[c]*q[e]*q[g] - q[a]*q[f]*q[h] - q[b]*q[d]*q[i]


@njit(cache=True, nogil=True)
def _error(q, x, y, z):
    return q[0]*x*x + 2*q[1]*x*y + 2*q[2]*x*z + 2*q[3]*x + q[4]*y*y + 2*q[5]*y*z + 2*q[6]*y + q[7]*z*z + 2*q[8]*z + q[9]


@njit(cache=True, nogil=True)
def _collapse(P, Q, a, b, out):
    """Where the edge a-b would best end up (``out``), and what it costs."""
    q = Q[a] + Q[b]
    det = _det(q, 0, 1, 2, 1, 4, 5, 2, 5, 7)
    mx, my, mz = (P[a, 0] + P[b, 0]) / 2, (P[a, 1] + P[b, 1]) / 2, (P[a, 2] + P[b, 2]) / 2
    long = (P[a, 0] - P[b, 0])**2 + (P[a, 1] - P[b, 1])**2 + (P[a, 2] - P[b, 2])**2
    best = 1e300
    if abs(det) > 1e-18:
        x = -_det(q, 1, 2, 3, 4, 5, 6, 5, 7, 8) / det
        y = _det(q, 0, 2, 3, 1, 5, 6, 2, 7, 8) / det
        z = -_det(q, 0, 1, 3, 1, 4, 6, 2, 5, 8) / det
        if (x - mx)**2 + (y - my)**2 + (z - mz)**2 < 4 * long:
            out[0], out[1], out[2] = x, y, z
            best = _error(q, x, y, z)
    if best == 1e300:
        for x, y, z in ((P[a, 0], P[a, 1], P[a, 2]), (P[b, 0], P[b, 1], P[b, 2]), (mx, my, mz)):
            e = _error(q, x, y, z)
            if e < best:
                best = e
                out[0], out[1], out[2] = x, y, z
    return abs(best) + 1e-7 * long      # on a flat side the short edges go first


@njit(cache=True, nogil=True)
def _plane(P, a, b, c, n):
    u, v = P[b] - P[a], P[c] - P[a]
    n[0], n[1], n[2] = u[1]*v[2] - u[2]*v[1], u[2]*v[0] - u[0]*v[2], u[0]*v[1] - u[1]*v[0]
    n /= np.sqrt((n**2).sum()) + 1e-300


@njit(cache=True, nogil=True)
def _reduce(P, T, target, rounds):
    """Quadric edge collapses under a threshold that rises, after Garland and Heckbert (1997)."""
    points, left = len(P), len(T)
    Q, N, cost = np.zeros((points, 10)), np.zeros((left, 3)), np.zeros((left, 4))
    dead, dirty, p, normal = np.zeros(left, np.bool_), np.zeros(left, np.bool_), np.zeros(3), np.zeros(3)
    size = 0.0
    for d in range(3):
        size = max(size, P[:, d].max() - P[:, d].min())
    for t in range(left):
        _plane(P, T[t, 0], T[t, 1], T[t, 2], N[t])
        n = N[t]
        w = -(n * P[T[t, 0]]).sum()
        k = np.array([n[0]*n[0], n[0]*n[1], n[0]*n[2], n[0]*w, n[1]*n[1], n[1]*n[2], n[1]*w, n[2]*n[2], n[2]*w, w*w])
        for j in range(3):
            Q[T[t, j]] += k
    for t in range(left):
        for j in range(3):
            cost[t, j] = _collapse(P, Q, T[t, j], T[t, (j + 1) % 3], p)
        cost[t, 3] = min(cost[t, 0], cost[t, 1], cost[t, 2])
    first, count, fill, mark = np.zeros(points, np.int64), np.zeros(points, np.int64), np.zeros(points, np.int64), np.full(points, -1, np.int64)
    refs, top, stamp = np.zeros(1, np.int64), 0, 0
    for turn in range(rounds):
        if left <= target:
            break
        if turn % 5 == 0:           # forget the dead, list the triangles around each point again
            m = 0
            for t in range(len(T)):
                if not dead[t]:
                    if m != t:
                        T[m], N[m], cost[m] = T[t], N[t], cost[t]
                    m += 1
            T, N, cost, dead, dirty = T[:m], N[:m], cost[:m], np.zeros(m, np.bool_), np.zeros(m, np.bool_)
            count[:], fill[:], top = 0, 0, 0
            for t in range(m):
                for j in range(3):
                    count[T[t, j]] += 1
            for v in range(points):
                first[v] = top
                top += count[v]
            refs = np.zeros(top * 3 + 16, np.int64)
            for t in range(m):
                for j in range(3):
                    v = T[t, j]
                    refs[first[v] + fill[v]] = t
                    fill[v] += 1
        dirty[:] = False
        threshold = size * size * 1e-11 * (turn + 3.0)**7
        for t in range(len(T)):
            if cost[t, 3] > threshold or dead[t] or dirty[t]:
                continue
            for j in range(3):
                if cost[t, j] > threshold:
                    continue
                a, b = T[t, j], T[t, (j + 1) % 3]
                _collapse(P, Q, a, b, p)
                # two triangles on this edge, no more: the surface stays a surface
                stamp += 1
                common = 0
                for k in range(count[a]):
                    r = refs[first[a] + k]
                    if not dead[r]:
                        for d in range(3):
                            mark[T[r, d]] = stamp
                for k in range(count[b]):
                    r = refs[first[b] + k]
                    if not dead[r]:
                        for d in range(3):
                            v = T[r, d]
                            if v != a and v != b and mark[v] == stamp:
                                common += 1
                                mark[v] = -1
                good = common == 2
                for v, o in ((a, b), (b, a)):       # and none of the others turns over or becomes a needle
                    for k in range(count[v]):
                        r = refs[first[v] + k]
                        if not good:
                            break
                        if dead[r] or T[r, 0] == o or T[r, 1] == o or T[r, 2] == o:
                            continue
                        s = 0 if T[r, 0] == v else 1 if T[r, 1] == v else 2
                        e, f = P[T[r, (s + 1) % 3]] - p, P[T[r, (s + 2) % 3]] - p
                        le, lf = np.sqrt((e**2).sum()), np.sqrt((f**2).sum())
                        if le == 0 or lf == 0 or abs((e * f).sum()) > 0.9995 * le * lf:
                            good = False
                            break
                        normal[0], normal[1], normal[2] = e[1]*f[2] - e[2]*f[1], e[2]*f[0] - e[0]*f[2], e[0]*f[1] - e[1]*f[0]
                        good = (normal * N[r]).sum() >= 0.35 * np.sqrt((normal**2).sum())
                if not good:
                    continue
                P[a] = p
                Q[a] += Q[b]
                begin = top
                if top + count[a] + count[b] > len(refs):
                    refs = np.concatenate((refs, np.zeros(len(refs), np.int64)))
                for v, o in ((a, b), (b, a)):
                    for k in range(count[v]):
                        r = refs[first[v] + k]
                        if dead[r]:
                            continue
                        if T[r, 0] == o or T[r, 1] == o or T[r, 2] == o:
                            dead[r] = True
                            left -= 1
                            continue
                        for d in range(3):
                            if T[r, d] == v:
                                T[r, d] = a
                        dirty[r] = True
                        refs[top] = r
                        top += 1
                first[a], count[a], count[b] = begin, top - begin, 0
                for k in range(begin, top):
                    r = refs[k]
                    _plane(P, T[r, 0], T[r, 1], T[r, 2], N[r])
                    for d in range(3):
                        cost[r, d] = _collapse(P, Q, T[r, d], T[r, (d + 1) % 3], p)
                    cost[r, 3] = min(cost[r, 0], cost[r, 1], cost[r, 2])
                break
            if left <= target:
                break
    return P, T[~dead]


def simplify(points, faces, target, rounds=100):
    return _compact(*_reduce(points.astype(np.float64).copy(), faces.astype(np.int64).copy(), target, rounds))


# --------------------------------------------------------------------- all of it
def grid(lo, hi):
    """(the corner of the grid, the side of a cell, how many along each axis), with two cells of room around the box."""
    step = max(float(np.max(hi - lo)) / CELLS, float(np.prod(hi - lo) / MOST_CELLS) ** (1 / 3))
    lo, hi = lo - 2 * step, hi + 2 * step
    return lo, step, tuple(int(np.ceil((b - a) / step)) + 1 for a, b in zip(lo, hi))


def run_job(payload: bytes, cancelled=lambda: False) -> bytes:
    """A worker's part: every cell of the grid, inside or not."""
    views, lo, hi = unpack(payload)
    lo, step, size = grid(lo, hi)
    field = hull(views, lo, step, np.ones(size, bool), cancelled).reshape(size)
    return OUT + zlib.compress(np.packbits(_smoothed(field, step) > 0).tobytes(), 6)


def shape(answer: bytes, views, lo, hi):
    """The site's part: (points, faces) from an answer that nobody has to trust. It only says where to look: each cell
    whose value the surface depends on is worked out here, and one that the answer has on the wrong side is the end of it
    (ValueError). A volunteer can therefore write nothing on the repeater of somebody else, nor hollow it. One cell in eight
    is looked at everywhere, for a part that the answer would not mention."""
    lo, step, size = grid(lo, hi)
    count, engine = math.prod(size), zlib.decompressobj()
    try:
        bits = engine.decompress(answer[len(OUT):], (count + 7) // 8 + 1)
    except zlib.error as exc:
        raise ValueError("not a shape") from exc
    if answer[:len(OUT)] != OUT or not engine.eof or len(bits) != (count + 7) // 8:
        raise ValueError("not a shape")
    inside = np.unpackbits(np.frombuffer(bits, np.uint8), count=count).reshape(size).astype(bool)
    edge, some = np.zeros(size, np.uint8), np.zeros(size, bool)
    some[::2, ::2, ::2] = True
    word = hull(views, lo, step, some)
    edge[some] = np.where(inside[some], word <= 0, word > -0.99 * step)     # a rod that passes between them is less than a cell away
    for axis in range(3):
        a, b = (tuple(part if d == axis else slice(None) for d in range(3)) for part in (slice(1, None), slice(-1)))
        cut = inside[a] != inside[b]
        edge[a] |= cut
        edge[b] |= cut
    near = ndi.maximum_filter(edge, 7) > 0          # the smoothing reads three cells around each
    field = np.where(inside, np.float32(4 * step), np.float32(-4 * step))
    field[near] = hull(views, lo, step, near)
    field = _smoothed(field, step)
    if (((field > 0) != inside) & (np.abs(field) > 1e-3 * step)).any():
        raise ValueError("not the shape of these outlines")
    points, faces = _largest(*nets(field, lo, step), 0.03)
    return simplify(smooth(points, faces), faces, TRIANGLES)
