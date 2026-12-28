"""The skin of a repeater's 3D model, painted by the site from the photos of its owner (scanprep.py).

A community worker only says where the surface lies (repeatermesh.py): each triangle of the published model is the site's
own, and each pixel comes from the owner's photos. Nobody can slip anything onto somebody else's repeater.

The surface is unfolded into flat pieces, and each piece takes its colours from the photos that face it best, after
their exposures were matched. Seconds of one processor; needs NumPy, SciPy and Numba.
"""
from __future__ import annotations

import numpy as np
from numba import njit
from scipy import ndimage as ndi, sparse
from scipy.sparse import csgraph
from scipy.spatial import cKDTree

from .repeatermesh import _bilinear, _neighbours, grid, normals

TEXTURE, PAD = 1024, 3
_SIDES = np.array([(x, y, z) for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1) if abs(x) + abs(y) + abs(z) in (1, 2)], float)
_SIDES /= np.linalg.norm(_SIDES, axis=1)[:, None]


def _charts(points, faces):
    """The surface in pieces that lie flat: each looks one of 18 ways, moved to the ways this object really has."""
    n, area = normals(points, faces)
    a, b = _neighbours(faces, len(points))
    ways = _SIDES.copy()
    for _ in range(10):
        way = np.argmax(n @ ways.T, 1)
        ways = np.stack([np.bincount(way, area * n[:, c], len(ways)) for c in range(3)], 1) + 1e-6 * area.mean() * _SIDES
        ways /= np.linalg.norm(ways, axis=1)[:, None]
    score = n @ ways.T
    way = np.argmax(score, 1)
    for _ in range(30):             # a triangle follows its neighbours unless it would lie too slanted
        vote = np.zeros_like(score)
        np.add.at(vote, (a, way[b]), 1.0)
        new = np.argmax(np.where(score > 0.5, score * 1.2 + 0.45 * vote, -1), 1)
        if (new == way).all():
            break
        way = new

    def pieces():
        same = way[a] == way[b]
        return csgraph.connected_components(sparse.coo_matrix((np.ones(same.sum()), (a[same], b[same])), (len(faces),) * 2), False)[1]

    for least in (4, 12, 24, 24, 24, 24):       # the smallest join the neighbour they touch most, when they can lie on it
        piece = pieces()
        small = np.bincount(piece)[piece] < least
        edge = small[a] & (piece[a] != piece[b])
        if not edge.any():
            break
        key, count = piece[a[edge]].astype(np.int64) * len(ways) + way[b[edge]], (piece.max() + 1) * len(ways)
        touch = np.bincount(key, minlength=count)
        fits = np.bincount(key, score[a[edge], way[b[edge]]] > -0.2, minlength=count)
        touch = (touch * (fits > 0.7 * touch)).reshape(-1, len(ways))
        way = np.where(small & (touch.max(1) > 0)[piece], touch.argmax(1)[piece], way)
    return pieces(), ways[way]


def unfold(points, faces, side):
    """Where each corner of each triangle lies in the picture, in pixels (faces, 3, 2), and the flat piece it belongs to."""
    piece, way = _charts(points, faces)
    count = piece.max() + 1
    up = np.where(np.abs(way[:, 2:]) > 0.9, [[0, 1.0, 0]], [[0, 0, 1.0]])
    x = np.cross(up, way)
    x /= np.linalg.norm(x, axis=1)[:, None]
    y, corner = np.cross(way, x), points[faces]
    uv = np.stack([(corner * x[:, None]).sum(2), (corner * y[:, None]).sum(2)], 2)

    def box(uv):
        lo, hi = np.full((count, 2), np.inf), np.full((count, 2), -np.inf)
        np.minimum.at(lo, piece, uv.min(1))
        np.maximum.at(hi, piece, uv.max(1))
        return lo, hi - lo

    best, turn = np.full(count, np.inf), np.zeros(count)
    for angle in np.linspace(0, np.pi / 2, 12, endpoint=False):         # turned into its smallest box
        c, s = np.cos(angle), np.sin(angle)
        area = np.prod(box(uv @ np.array([[c, s], [-s, c]]))[1], 1)
        less = area < best - 1e-12
        best[less], turn[less] = area[less], angle
    c, s = np.cos(turn)[piece][:, None], np.sin(turn)[piece][:, None]
    uv = np.stack([uv[..., 0] * c - uv[..., 1] * s, uv[..., 0] * s + uv[..., 1] * c], 2)
    lo, size = box(uv)
    uv -= lo[piece][:, None]
    tall = size[:, 1] > size[:, 0]
    flip = tall[piece]
    uv[flip] = np.stack([uv[flip][..., 1], size[piece][flip, 0][:, None] - uv[flip][..., 0]], 2)
    size[tall] = size[tall][:, ::-1]
    order = np.argsort(-size[:, 1])

    def shelves(scale):
        at, x, y, row = np.zeros((count, 2)), PAD, PAD, 0
        for i in order:
            w, h = np.ceil(size[i] * scale) + 1 + 2 * PAD
            if x + w > side:
                x, y, row = PAD, y + row, 0
            if x + w > side or y + h > side:
                return None
            at[i] = x + PAD, y + PAD
            x, row = x + w, max(row, h)
        return at

    small, large = 0.0, 4 * side / np.sqrt(normals(points, faces)[1].sum())
    for _ in range(24):
        middle = (small + large) / 2
        small, large = (small, middle) if shelves(middle) is None else (middle, large)
    if not small:
        raise ValueError("the surface does not fit in its picture")
    return uv * small + shelves(small)[piece][:, None], piece


@njit(cache=True, nogil=True, fastmath=True)
def _draw(at, faces, w, h, depth, owner, share):
    """Triangles into a picture, the nearest in front: 1/depth, which triangle, and where in it (perspective kept)."""
    for t in range(len(faces)):
        a, b, c = at[faces[t, 0]], at[faces[t, 1]], at[faces[t, 2]]
        if a[2] < 1e-4 or b[2] < 1e-4 or c[2] < 1e-4:
            continue
        area = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(area) < 1e-12:
            continue
        x0, x1 = max(0, int(np.ceil(min(a[0], b[0], c[0])))), min(w - 1, int(np.floor(max(a[0], b[0], c[0]))))
        y0, y1 = max(0, int(np.ceil(min(a[1], b[1], c[1])))), min(h - 1, int(np.floor(max(a[1], b[1], c[1]))))
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                u = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (y - c[1])) / area
                v = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (y - c[1])) / area
                if u < -1e-6 or v < -1e-6 or u + v > 1 + 1e-6:
                    continue
                u, v, q = u / a[2], v / b[2], (1 - u - v) / c[2]
                d = u + v + q
                if d > depth[y, x]:
                    depth[y, x], owner[y, x] = d, t
                    share[y, x, 0], share[y, x, 1] = u / d, v / d


def draw(at, faces, w, h):
    depth, owner, share = np.zeros((h, w), np.float32), np.full((h, w), -1, np.int32), np.zeros((h, w, 2), np.float32)
    _draw(at.astype(np.float32), faces, w, h, depth, owner, share)
    return depth, owner, share


@njit(cache=True, nogil=True, fastmath=True)
def _look(p, n, k, R, t, eye, depth, inner, rgb, slack, weight, colour):
    """What one picture says of each place of the surface, and how much it is worth: seen from the front, from near,
    away from the edge of the cut-out, and nothing in between."""
    h, w = inner.shape
    for i in range(len(p)):
        q0 = R[0, 0] * p[i, 0] + R[0, 1] * p[i, 1] + R[0, 2] * p[i, 2] + t[0]
        q1 = R[1, 0] * p[i, 0] + R[1, 1] * p[i, 1] + R[1, 2] * p[i, 2] + t[1]
        z = R[2, 0] * p[i, 0] + R[2, 1] * p[i, 1] + R[2, 2] * p[i, 2] + t[2]
        weight[i] = 0
        if z < 1e-3:
            continue
        x, y = k[0] * q0 / z + k[1], k[0] * q1 / z + k[2]
        if not (0 <= x < w - 1 and 0 <= y < h - 1):
            continue
        e0, e1, e2 = eye[0] - p[i, 0], eye[1] - p[i, 1], eye[2] - p[i, 2]
        far = np.sqrt(e0 * e0 + e1 * e1 + e2 * e2)
        facing = (e0 * n[i, 0] + e1 * n[i, 1] + e2 * n[i, 2]) / far
        front = depth[int(np.rint(y)), int(np.rint(x))]
        if facing < 0.15 or front <= 0 or z > 1 / front + slack:
            continue
        x0, y0 = int(x), int(y)
        fx, fy = x - x0, y - y0
        a, b, c, d = (1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy
        weight[i] = facing**3 * min(1.0, _bilinear(inner, x, y) / 4) * k[0] / far / 1000
        for s in range(3):
            colour[i, s] = rgb[y0, x0, s] * a + rgb[y0, x0 + 1, s] * b + rgb[y0 + 1, x0, s] * c + rgb[y0 + 1, x0 + 1, s] * d


@njit(cache=True, nogil=True, fastmath=True)
def _blend(weight, colour, gain, mean, total, out, have):
    """The four best pictures of each place, less those that disagree with the others (a reflection, a bad edge)."""
    views = len(weight)
    for i in range(weight.shape[1]):
        if total[i] <= 0:
            continue
        w, best = np.zeros(4, np.float32), np.zeros(4, np.int64)
        for v in range(views):
            x = weight[v, i]
            if x <= 0:
                continue
            off = 0.0
            for s in range(3):
                off += (colour[v, i, s] * gain[v, s] - mean[i, s])**2
            x, u = x * np.exp(-off / 7200), v
            for r in range(4):
                if x > w[r]:
                    x, w[r] = w[r], x
                    u, best[r] = best[r], u
        s0 = 0.0
        for r in range(4):
            w[r] = w[r]**2 / max(w[0], 1e-20)
            s0 += w[r]
        if s0 > 0:
            have[i] = True
            for s in range(3):
                for r in range(4):
                    out[i, s] += w[r] / s0 * colour[best[r], i, s] * gain[best[r], s]


def paint(points, faces, uv, piece, side, views, step):
    """The texture, and the share of the surface that at least one picture saw."""
    corners = np.arange(3 * len(faces)).reshape(-1, 3)
    _, owner, share = draw(np.c_[uv.reshape(-1, 2), np.ones(3 * len(faces))], corners, side, side)
    ys, xs = np.nonzero(owner >= 0)
    face, u = owner[ys, xs], share[ys, xs]
    u = np.c_[u, 1 - u.sum(1)].astype(np.float32)
    p = (points[faces[face]] * u[..., None]).sum(1).astype(np.float32)
    flat, area = normals(points, faces)
    round_ = np.stack([np.bincount(faces.ravel(), np.repeat(flat[:, c] * area, 3), len(points)) for c in range(3)], 1)
    round_ /= np.maximum(np.linalg.norm(round_, axis=1), 1e-20)[:, None]
    n = 0.6 * flat[face] + 0.4 * (round_[faces[face]] * u[..., None]).sum(1)
    n = (n / np.maximum(np.linalg.norm(n, axis=1), 1e-20)[:, None]).astype(np.float32)
    weight, colour = np.zeros((len(views), len(p)), np.float32), np.zeros((len(views), len(p), 3), np.uint8)
    for i, view in enumerate(views):
        depth = draw(view.project(points), faces, view.mask.shape[1], view.mask.shape[0])[0]
        _look(p, n, view.k, view.R, view.t, view.eye, depth, ndi.distance_transform_edt(view.mask).astype(np.float32), view.rgb,
              np.float32(2 * step), weight[i], colour[i])
    # one picture for each flat piece, as far as it sees it: mixing several blurs what they do not show at quite the same place
    of = piece[face]
    whole = np.stack([np.bincount(of, w, piece.max() + 1) for w in weight])
    alone = (whole / np.maximum(whole.max(0), 1e-20)).astype(np.float32) ** 3
    total, gain = weight.sum(0), np.ones((len(views), 3), np.float32)
    some = np.nonzero(total > 0)[0][::7]                # exposures are matched on a seventh of the places
    if not len(some):
        raise ValueError("no picture sees the surface")
    w, c = weight[:, some], colour[:, some].astype(np.float32)
    for _ in range(5):
        mean = np.einsum("vi,vic,vc->ic", w, c, gain) / total[some][:, None]
        for i in range(len(views)):
            ok = (w[i] > 0.03) & (mean.min(1) > 8) & (c[i].max(1) < 250)
            if ok.sum() > 50:
                gain[i] = np.exp(np.median(np.log((mean[ok] + 1) / (c[i][ok] + 1)), 0))
        gain /= np.exp(np.log(gain).mean(0))            # none drifts away from the pictures as they were taken
    mean = np.zeros((len(p), 3), np.float32)
    for i in range(len(views)):
        mean += weight[i][:, None] * colour[i] * gain[i]
    mean /= np.maximum(total, 1e-9)[:, None]
    for i in range(len(views)):
        weight[i] *= alone[i][of] + 1e-3
    out, have = np.zeros((len(p), 3), np.float32), np.zeros(len(p), np.bool_)
    _blend(weight, colour, gain, mean, total, out, have)
    out *= min(1.0, 240 / max(1.0, float(np.quantile(out[have], 0.98))))       # matching exposures must not burn the bright side
    if not have.all():              # what no picture saw takes the colours around it, on the object
        near = cKDTree(p[have]).query(p[~have], k=min(6, int(have.sum())))[1].reshape(int((~have).sum()), -1)
        out[~have] = out[have][near].mean(1)
    picture, filled = np.zeros((side, side, 3), np.float32), np.zeros((side, side), bool)
    picture[ys, xs], filled[ys, xs] = out, True
    beside = ndi.distance_transform_edt(~filled, return_distances=False, return_indices=True)
    return np.clip(picture[tuple(beside)] + 0.5, 0, 255).astype(np.uint8), float(have.mean())


def skin(points, faces, views, lo, hi, side=TEXTURE):
    """(corners of each triangle in the picture, the picture) of a mesh, from these views and their box."""
    uv, piece = unfold(points, faces, side)
    return uv, paint(points, faces, uv, piece, side, views, grid(lo, hi)[1])[0]
