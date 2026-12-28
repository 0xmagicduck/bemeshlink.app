"""Merle, the male common blackbird (Turdus merula) of the support office, 25 cm from the beak to the tail, modelled, feathered,
rigged and animated here from nothing: no scan, no picture, no other file.

    blender --background --factory-startup --python scripts/blender/office/merle.py -- meshinsight/web/vendor

It writes, always the same:
    office-merle-1.bin          a GLB without images, quantised (KHR_mesh_quantization), deflated (zlib)
    office-merle-1.webp         colour
    office-merle-normal-1.webp  normals
    office-merle-orm-1.webp     openness (red), roughness (green), metal (blue: none)
A changed file takes the next number in its name (cached for a year).

Metres in the file, millimetres here; glTF axes: x to the bird's left, y up, z where it looks. The root is between the feet, on top
of the perch; the toes close around a bar of radius BAR that runs along x. Materials name their pictures in `extras.maps`, with the
names three.js gives them. The bird is modelled as it perches, so a bone that a clip leaves out rests there: every joint has a rest
rotation of zero, and a pose is a rotation from the perched bird. The wings are real ones: a bone for each long feather, which carries
its coverts, so that the same feathers fold like a fan and open in flight.

Clip extras: `loop`; `speed` (m/s over the ground) for fly; `leave` (s) for takeoff, when the feet leave the perch and the root may
move; `touch` (s) for land, when the root must have arrived; `travel` (m) and `air` ([from, to] in s) for hop, which stays in place. `flat` only
spreads the toes: play it along with perch, look or sing where the bird stands on something flat instead of a bar."""
import json
import math
import random
import struct
import sys
import zlib
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

SIZE = 1024                                     # of the pictures
BAR = 11.5
LIMIT_TRIANGLES, LIMIT_BYTES = 12_000, 350_000
X, Y, Z = np.eye(3)
luck = np.random.default_rng(42)
dice = random.Random(42)


# ---- small mathematics ----

def unit(v):
    v = np.asarray(v, float)
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9)


def curve(x, xs, ys):
    """A smooth line through the points (xs, ys); ys may have columns."""
    x, xs, ys = np.asarray(x, float), np.asarray(xs, float), np.asarray(ys, float)
    m = np.gradient(ys, xs, axis=0)
    k = np.clip(np.searchsorted(xs, x, "right") - 1, 0, len(xs) - 2)
    h = xs[k + 1] - xs[k]
    t = np.clip((x - xs[k]) / h, 0, 1)
    if ys.ndim > 1:
        t, h = t[..., None], h[..., None]
    return (1 + 2 * t) * (1 - t) ** 2 * ys[k] + t * (1 - t) ** 2 * h * m[k] + t * t * (3 - 2 * t) * ys[k + 1] + t * t * (t - 1) * h * m[k + 1]


def step(x, a, b):
    t = np.clip((np.asarray(x, float) - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def turn(axis, degrees):
    x, y, z = unit(axis)
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return np.array([[c + x * x * (1 - c), x * y * (1 - c) - z * s, x * z * (1 - c) + y * s],
                     [y * x * (1 - c) + z * s, c + y * y * (1 - c), y * z * (1 - c) - x * s],
                     [z * x * (1 - c) - y * s, z * y * (1 - c) + x * s, c + z * z * (1 - c)]])


def quaternion(r):
    """(x, y, z, w) of a rotation."""
    q = np.array([1 + r[0, 0] - r[1, 1] - r[2, 2], 1 - r[0, 0] + r[1, 1] - r[2, 2], 1 - r[0, 0] - r[1, 1] + r[2, 2], 1 + np.trace(r)])
    k = int(q.argmax())
    s = 0.5 / math.sqrt(q[k])
    if k == 3:
        return np.array([(r[2, 1] - r[1, 2]) * s, (r[0, 2] - r[2, 0]) * s, (r[1, 0] - r[0, 1]) * s, q[3] * s])
    i, j = (k + 1) % 3, (k + 2) % 3
    out = np.zeros(4)
    out[k], out[i], out[j], out[3] = q[k] * s, (r[i, k] + r[k, i]) * s, (r[j, k] + r[k, j]) * s, (r[j, i] - r[i, j]) * s
    return out


def share(r, t):
    """A part t of a rotation."""
    q = quaternion(r)
    q = -q if q[3] < 0 else q
    return turn(q[:3], 2 * t * math.degrees(math.atan2(np.linalg.norm(q[:3]), q[3]))) if np.linalg.norm(q[:3]) > 1e-9 else np.eye(3)


def frame(along, normal):
    along = unit(along)
    normal = unit(normal - np.dot(normal, along) * along)
    return np.stack([along, np.cross(normal, along), normal], axis=1)


# ---- the skeleton ----

BIND = {"root": (None, (0, 0, 0)), "body": ("root", (0, 68, 0)), "breath": ("body", (0, 62, 8)), "neck": ("body", (0, 104, 18)), "nape": ("neck", (0, 113, 25)),
        "head": ("nape", (0, 121, 33)), "jaw": ("head", (0, 111, 47)), "throat": ("head", (0, 104, 44)), "tail": ("body", (0, 36, -54)),
        "tail_l": ("tail", (0, 36, -55)), "tail_r": ("tail", (0, 36, -55))}
HIP, ANKLE, FOOT = (14, 52, 12), (15.5, 37, -12), (13, 3.2, 1)
for side, x in (("l", 1), ("r", -1)):
    at = lambda p: (p[0] * x, p[1], p[2])
    BIND |= {f"tib_{side}": ("body", at(HIP)), f"tar_{side}": (f"tib_{side}", at(ANKLE)), f"foot_{side}": (f"tar_{side}", at(FOOT)),
             f"toe_{side}": (f"foot_{side}", at((13, 0.9, 2.5))), f"tip_{side}": (f"toe_{side}", at((13, -2.3, 9.0))), f"hal_{side}": (f"foot_{side}", at((13, 0.9, -2)))}


def joint(name, parent, at):
    BIND[name] = (parent, tuple(float(v) for v in at))


# ---- the skin: pieces of (points, normals, picture corners in pixels, bones, triangles) ----

pieces = {"feather": [], "horn": []}


def put(material, points, uv, bones, tris, normals=None, mirror=False):
    """bones: a name, or {name: weight or weights}. Triangles turn their front to the side of the normals; without normals, their own order
    says it, and the surface is smoothed. A mirrored piece is drawn on the left and copied to the right."""
    points, uv, tris = np.asarray(points, float), np.asarray(uv, float), np.asarray(tris, int).reshape(-1, 3)
    faces = np.cross(points[tris[:, 1]] - points[tris[:, 0]], points[tris[:, 2]] - points[tris[:, 0]])
    if normals is not None:
        tris = np.where(((faces * np.asarray(normals)[tris].sum(1)).sum(1) < 0)[:, None], tris[:, ::-1], tris)
    else:
        normals = np.zeros_like(points)
        for k in range(3):
            np.add.at(normals, tris[:, k], faces)
    bones = {bones: 1.0} if isinstance(bones, str) else bones
    bones = {name: np.broadcast_to(np.asarray(w, float), len(points)) for name, w in bones.items()}
    pieces[material].append((points, unit(normals), uv, bones, tris))
    if mirror:
        pieces[material].append((points * (-1, 1, 1), unit(normals) * (-1, 1, 1), uv, {n[:-2] + "_r" if n.endswith("_l") else n: w for n, w in bones.items()}, tris[:, ::-1]))


def sheet(rows, columns, closed=False):
    """The triangles of a grid of points, row after row."""
    r, c = np.meshgrid(np.arange(rows - 1), np.arange(columns if closed else columns - 1), indexing="ij")
    a, b = (r * columns + c).ravel(), (r * columns + (c + 1) % columns).ravel()
    quads = np.stack([a, b, b + columns, a + columns], axis=1)
    return np.concatenate([quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]])


def grid_normals(p, wrap):
    """Of points (rows, columns, 3), with columns that close on themselves."""
    around = np.roll(p, -1, 1) - np.roll(p, 1, 1) if wrap else np.gradient(p, axis=1)
    return unit(np.cross(np.gradient(p, axis=0), around))


# ---- the pictures ----

# What is orange stays 64 pixels away from any feather: from afar the picture is read very small, and orange would leak into the black.
AREAS = {"body": (0, 0, 1024, 608), "quill": (0, 608, 768, 112), "steer": (0, 720, 768, 112), "covert": (0, 832, 256, 80), "down": (256, 832, 256, 80), "eye": (528, 848, 96, 96),
         "lid": (640, 848, 64, 64), "black": (0, 944, 64, 64), "toe": (768, 608, 256, 64), "upper": (848, 688, 176, 96), "lower": (848, 784, 176, 88), "mouth": (848, 872, 64, 48),
         "ring": (912, 872, 112, 48), "shank": (832, 960, 192, 64)}
colour, rough, openness, bumps = np.full((SIZE, SIZE, 3), 0.065), np.full((SIZE, SIZE), 0.6), np.ones((SIZE, SIZE)), np.zeros((SIZE, SIZE, 3))
bumps[..., 2] = 1


def spot(area, u, v, pad=2.0):
    """Pixels of a place in an area, u and v from 0 to 1."""
    x, y, w, h = AREAS[area]
    return np.stack(np.broadcast_arrays(x + pad + np.asarray(u) * (w - 2 * pad), y + pad + np.asarray(v) * (h - 2 * pad)), axis=-1)


def paint(area, ink, gloss, height, mm, shade=1.0, depth=1.0):
    """height in mm, mm = the size of a pixel (across, down); wrapped around for the body."""
    x, y, w, h = AREAS[area]
    if area == "body":
        across = (np.roll(height, -1, 1) - np.roll(height, 1, 1)) / 2
    else:
        across = np.gradient(height, axis=1)
    slope = np.stack([-across / mm[0], np.gradient(height, axis=0) / mm[1], np.full((h, w), 1 / depth)], axis=-1)
    colour[y:y + h, x:x + w], rough[y:y + h, x:x + w], openness[y:y + h, x:x + w], bumps[y:y + h, x:x + w] = ink, gloss, shade, unit(slope)


def plane(area):
    _, _, w, h = AREAS[area]
    return np.meshgrid((np.arange(w) + 0.5) / w, (np.arange(h) + 0.5) / h)


def grain(shape, *scales):
    """Soft noise, about -1 to 1, with blobs of so many pixels down and across; it closes on itself."""
    f = np.fft.rfft2(luck.standard_normal(shape))
    fy, fx = np.meshgrid(np.fft.fftfreq(shape[0]), np.fft.rfftfreq(shape[1]), indexing="ij")
    out = np.fft.irfft2(f * np.exp(-2 * ((fy * scales[0]) ** 2 + (fx * scales[-1]) ** 2)), shape)
    return out / out.std() / 2


def tint(low, high, t):
    return np.asarray(low) / 255 + (np.asarray(high) - np.asarray(low)) / 255 * np.clip(t, 0, 1)[..., None]


# ---- the body: rings from the beak to the tail, each hung between a point of the back and one of the belly ----

RINGS = np.array([              # back z, y; belly z, y; half width
    (57.5, 119.5, 57.5, 111.5, 3.6), (54.6, 123.4, 55.6, 109, 6.8), (50.4, 127.6, 53.4, 106, 9.6), (45, 131, 51, 103, 11.7), (38, 132.8, 48.6, 99.5, 12.9),
    (30, 131.6, 46.6, 95, 13.7), (22, 127.2, 45, 89, 15.4), (14, 119.8, 43.6, 81.5, 18.4), (6, 110, 41.4, 72.5, 22), (-2, 99.6, 37.6, 63, 25), (-10, 89.4, 32, 53.5, 26.6),
    (-18, 80.6, 24, 45.4, 26.6), (-26, 72.6, 14, 39, 25.4), (-34, 65.2, 2, 34.4, 23), (-42, 58.4, -11, 31, 19.2), (-49, 52.4, -25, 28.6, 14.8), (-56, 47, -39, 27.4, 11),
    (-63, 42.4, -52, 27, 8.4), (-70, 38.4, -66, 27.2, 6.4)])
LAST = len(RINGS) - 1
EYE = np.array([0, 118.4, 46.6])


def trunk(s, around):
    """Points of the body: s along the rings, around from 0 (belly) through a half (back) to 1; the left side first."""
    s, around = np.broadcast_arrays(np.asarray(s, float), np.asarray(around, float))
    r = curve(s, np.arange(LAST + 1), RINGS)
    back, belly, a = r[..., :2], r[..., 2:4], around * math.tau
    full = 0.18 * step(s, 6, 10) * (1 - step(s, 14, 17))                # the breast is wider low, like a boat
    wide = r[..., 4] * np.sin(a) * (1 + full * np.cos(a)) * (1 + 0.05 * np.sin(a) ** 2)
    zy = belly + (back - belly) * (0.5 - 0.5 * np.cos(a))[..., None]
    p = np.stack([wide, zy[..., 1], zy[..., 0]], axis=-1)
    away = np.linalg.norm((p - EYE)[..., 1:], axis=-1)                  # around the eye: a shallow orbit, a brow, a cheek
    sign = np.sign(p[..., 0]) * step(np.abs(p[..., 0]), 2, 6)
    p[..., 0] += sign * (-0.9 * np.exp(-(away / 6.5) ** 2) + 0.9 * np.exp(-(((p[..., 2] - 36) / 7) ** 2 + ((p[..., 1] - 111) / 7) ** 2)))
    return p


def body():
    fine = trunk(np.linspace(0, LAST, 400)[:, None], np.linspace(0, 1, 60, endpoint=False)[None])
    length = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(fine, axis=0), axis=-1).mean(1))])
    s = np.linspace(0, LAST, 400)
    v = np.cumsum(np.gradient(length) * (1 + 1.1 * (1 - step(s, 5, 9))))            # more of the picture for the head
    v = (v - v[0]) / (v[-1] - v[0])
    return (lambda t: np.interp(t, v, s)), (lambda t: np.interp(t, s, v))


ring_at, down_at = body()
ROWS, COLUMNS = 44, 32


def body_bones(p, s):
    """How the skin follows the neck: the head, then the nape, then the neck, over a few rings."""
    head, nape, neck = 1 - step(s, 5.2, 7.2), 1 - step(s, 6.4, 8.4), 1 - step(s, 7.4, 10.4)
    tail = step(s, 15.5, 17.6)
    jaw = 0.7 * np.exp(-(np.linalg.norm(p - (0, 106.5, 55.5), axis=-1) / 4.5) ** 2) * head
    throat = 0.75 * np.exp(-(np.linalg.norm((p - (0, 100, 47)) / (9, 8, 7), axis=-1)) ** 2) * (head - jaw)
    breath = np.exp(-(np.linalg.norm((p - (0, 56, 12)) / (40, 22, 30), axis=-1)) ** 2) * (1 - neck) * (1 - tail)
    return {"throat": throat, "jaw": jaw, "head": head - throat - jaw, "nape": nape * (1 - head), "neck": neck * (1 - nape), "breath": breath, "tail": tail, "body": np.clip((1 - neck) * (1 - tail) - breath, 0, 1)}


def make_body():
    down = np.linspace(0, 1, ROWS)
    around = np.linspace(0, 1, COLUMNS + 1)
    s = ring_at(down)[:, None] * np.ones_like(around)
    p = trunk(s, around[None])
    n = grid_normals(trunk(ring_at(down)[:, None], around[None, :-1]), True)
    n = np.concatenate([n, n[:, :1]], axis=1)
    uv = np.stack(np.broadcast_arrays(around[None] * SIZE, down[:, None] * (AREAS["body"][3] - 1) + 0.5), axis=-1)
    flat = p.reshape(-1, 3)
    put("feather", flat, uv.reshape(-1, 2), body_bones(flat, s.ravel()), sheet(ROWS, COLUMNS + 1), n.reshape(-1, 3))


def plumage():
    """The picture of the body: thousands of small feathers laid like tiles from the tail to the beak."""
    _, _, w, h = AREAS["body"]
    down, around = (np.arange(h) + 0.5) / h, (np.arange(w) + 0.5) / w
    s = ring_at(down)
    p = trunk(s[:, None], around[None])
    ex = np.linalg.norm(np.roll(p, -1, 1) - np.roll(p, 1, 1), axis=-1) / 2 + 1e-3
    ey = np.linalg.norm(np.gradient(p, axis=0), axis=-1) + 1e-3
    height, ink, gloss = np.zeros((h, w)), np.zeros((h, w)), np.full((h, w), 0.5)
    size = curve(s, [0, 1.5, 4, 7, 9, 12, 18], [1.7, 2.1, 3.0, 5.2, 8.0, 10.5, 12.0])            # width of a feather, mm
    row, number = float(h - 1), 0
    while row > 0:
        r = int(row)
        wide = size[r]
        long = 1.55 * wide
        count = max(6, round(ex[r].sum() / (0.62 * wide)))
        for k in range(count):
            c = int(((k + 0.5 * (number % 2) + dice.uniform(-0.18, 0.18)) / count % 1) * w)
            top = int(min(h - 1, max(0, r + dice.uniform(-0.2, 0.2) * wide / ey[r, c])))
            mx, my = ex[top, c], ey[top, c]
            reach, tall = int(min(w // 2 - 1, 0.62 * wide / mx + 3)), int(1.12 * long / my + 3)
            ys = np.arange(top, min(h, top + tall))
            xs = np.arange(c - reach, c + reach + 1)
            a = math.radians(dice.gauss(0, 7))
            x, y = (xs - c)[None] * mx, (ys - top)[:, None] * my
            x, y = x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)
            t = y / long
            barb = y - np.abs(x) * 1.15
            fray = np.sin(barb * 5.1 / max(wide / 6, 0.7) + dice.uniform(0, 6)) * 0.5 + np.sin(barb * 11.7 / max(wide / 6, 0.7) + dice.uniform(0, 6)) * 0.5
            half = wide / 2 * np.sqrt(np.clip(1 - np.clip((t - 0.42) / 0.58, 0, 1) ** 2.4, 0, 1)) * (1 + 0.05 * fray)
            mask = step(half - np.abs(x), 0, 0.09 * wide) * step(t, -0.02, 0.06)
            lift = (0.02 + 0.026 * wide * np.clip(t, 0, 1) - 0.035 * wide * (2 * x / wide) ** 2 * 0.5 + 0.0028 * wide * fray)
            at = np.ix_(ys, xs % w)
            tone = dice.uniform(-1, 1)
            height[at] += mask * (lift - height[at])
            ink[at] += mask * (0.35 * tone + 0.5 * step(t, 0.55, 1) + 0.12 * fray - ink[at])
            gloss[at] += mask * (0.45 + 0.05 * tone + 0.03 * fray - gloss[at])
        row -= 0.42 * long / ey[r].mean()
        number += 1
    soft = 1 - step(s, 1, 6)[:, None]                                    # on the head only their fibres show
    fibres = grain((h, w), 7, 1.1) + 0.7 * grain((h, w), 14, 2.4)
    height = height * (1 - 0.35 * soft) + fibres * (0.030 + 0.012 * soft)
    paint("body", tint((14, 14, 17), (27, 26, 28), 0.45 + 0.35 * ink + 0.12 * fibres), np.clip(gloss + 0.08 * soft + 0.05 * fibres, 0, 1), height, (ex, ey))
    return p


# ---- long feathers and coverts ----

def draw_feathers():
    for area, long, wide, pitch, ink, edge, gloss in (("quill", 100, 15, 1.05, (16, 15, 16), (38, 34, 31), 0.45), ("steer", 104, 16, 1.0, (15, 15, 17), (26, 24, 25), 0.54),
                                                      ("covert", 30, 11, 0.9, (16, 15, 18), (28, 26, 27), 0.43), ("down", 20, 10, 1.1, (16, 15, 18), (27, 26, 27), 0.45)):
        u, v = plane(area)
        x, y = u * long, (v * 2 - 1) * wide / 2
        off = np.abs(v * 2 - 1)
        shape = u.shape
        wander = grain(shape, 14, 40) * 0.9
        barb = x - np.abs(y) * (1.35 if area != "down" else 1.0) + wander
        ridge = np.sin(barb * math.tau / pitch)
        strength = np.clip(0.55 + 0.5 * grain(shape, 10, 26), 0.1, 1)
        height = 0.020 * ridge * strength + 0.05 * grain(shape, 16, 50)
        slit = np.zeros(shape)
        for _ in range({"quill": 9, "steer": 8, "covert": 3, "down": 6}[area]):                    # the vane parts here and there
            where, side = dice.uniform(0.25, 0.95) * long, dice.choice((-1, 1))
            slit += np.exp(-((barb - where) / 0.28) ** 2) * (np.sign(y) == side) * step(off, 0.35, 0.95) * dice.uniform(0.4, 1)
        height -= 0.10 * slit
        shaft = np.exp(-(y / (0.62 * (1 - 0.75 * u) * wide / 16 + 0.08)) ** 2)
        height += 0.34 * shaft * (1 - 0.7 * u) - 0.22 * step(off, 0.80, 1.0) ** 2 + 0.10 * (1 - off ** 2)
        rim = np.clip(step(off, 0.86, 1) + step(u, 0.95, 1), 0, 1)
        fade = 0.25 * ridge * strength + 0.8 * rim + 0.18 * grain(shape, 20, 90) - 0.5 * slit
        dark = {"quill": 0.9, "steer": 0.75}.get(area, 1) - {"covert": 0.2, "down": 0.12}.get(area, 0.4) * step(1 - u, 0.35, 1.0) - 0.25 * slit                                        # its foot lies under others
        paint(area, tint(ink, edge, 0.25 + fade) * (1 - 0.35 * shaft)[..., None], np.clip(gloss + 0.05 * grain(shape, 8, 30) - 0.10 * shaft + 0.08 * rim, 0, 1), height,
              (long / shape[1], wide / shape[0]), dark)


U = unit((0, -0.44, -0.90))             # along the folded wing, to its tip
D = unit(np.cross(U, X))                # across it, to the back
D = D if D[1] > 0 else -D
WRIST = np.array([0, 80.0, 33.0])


class Wing:
    """The surface the left wing lies on when it is folded: a = mm from the wrist to the tip, b = mm up the flank, along the surface."""
    A, C = np.arange(-24, 136, 1.0), np.arange(-30, 46, 1.0)

    def __init__(self):
        s = np.linspace(0, LAST, 90)
        p = trunk(s[:, None], np.linspace(0, 1, 64, endpoint=False)[None])
        tree = BVHTree.FromPolygons([Vector(q) for q in p.reshape(-1, 3)], sheet(90, 64, True).tolist())
        raw = np.zeros((len(self.A), len(self.C)))
        for i, a in enumerate(self.A):
            for j, c in enumerate(self.C):
                q = WRIST + a * U + c * D
                hit = tree.ray_cast(Vector((90, q[1], q[2])), Vector((-1, 0, 0)))[0]
                raw[i, j] = hit.x if hit else 0
        high = curve(self.A, [-24, 40, 70, 95, 135], [27, 26, 20, 13, 8.0])[:, None]                    # behind the body the wing goes on by itself
        middle = curve(self.A, [-24, 40, 80, 135], [6, 6, 5, 6])[:, None]
        rear = high * np.sqrt(np.clip(1 - ((self.C[None] - middle) / 26) ** 2, 0.01, 1)) * step(self.A, 45, 85)[:, None]
        x = np.maximum(raw + 1.0, rear)
        for _ in range(2):
            x = np.maximum(self.blur(x, 5), raw + 0.8)
        self.x = self.blur(x, 2) - 6 * (1 - step(self.A, -20, 8))[:, None]                               # its bend is tucked into the breast
        gap = np.hypot(1, np.diff(self.x, axis=1))
        zero = int(np.searchsorted(self.C, 0))
        run = np.concatenate([np.zeros((len(self.A), 1)), np.cumsum(gap, axis=1)], axis=1)
        self.b = run - run[:, zero:zero + 1]

    @staticmethod
    def blur(x, sigma):
        k = np.exp(-0.5 * (np.arange(-3 * sigma, 3 * sigma + 1) / sigma) ** 2)
        for axis in (0, 1):
            x = np.apply_along_axis(lambda line: np.convolve(np.pad(line, 3 * sigma, mode="edge"), k / k.sum(), "valid"), axis, x)
        return x

    def flat(self, a, b):
        a, b = np.broadcast_arrays(np.atleast_1d(np.asarray(a, float)), np.asarray(b, float))
        out = np.zeros(a.shape + (3,))
        for at in np.ndindex(a.shape):
            f = min(max(a[at] - self.A[0], 0), len(self.A) - 1.001)
            i, f = int(f), f % 1
            row_b, row_x = self.b[i] * (1 - f) + self.b[i + 1] * f, self.x[i] * (1 - f) + self.x[i + 1] * f
            c = np.interp(b[at], row_b, self.C)
            out[at] = WRIST + a[at] * U + c * D + np.interp(c, self.C, row_x) * X
        return out

    def __call__(self, a, b, h=0.0):
        """h: mm above the surface; the layers melt together towards the back and the breast."""
        h = np.asarray(h) * (1 - 0.85 * step(b, 22, 38)) * (0.25 + 0.75 * step(a, -16, 10))
        return self.flat(a, b) + h[..., None] * self.normal(a, b)

    def normal(self, a, b):
        a, b = np.asarray(a, float), np.asarray(b, float)
        return unit(np.cross(self.flat(a, b + 1) - self.flat(a, b - 1), self.flat(a + 1, b) - self.flat(a - 1, b))) * -1


def outline(rows, tip):
    """Along a feather: where its rows are, and how much of its width it has there. tip: how pointed it is, 0 to 1."""
    t = np.concatenate([np.linspace(0, 0.8, rows - 3), [0.9, 0.965, 1.0]])
    return t, np.minimum(1, 0.45 + 2.2 * t) * np.sqrt(np.clip(1 - np.clip((t - (0.80 - 0.4 * tip)) / (0.205 + 0.4 * tip), 0, 1) ** (2.6 - tip), 0.004, 1))


def feather(place, long, outer, inner, bones, area, rows=7, tip=0.2, rise=(0.0, 0.0), root=0.0, mirror=True, across=(-1, 0, 1)):
    """A long feather or a covert: place(t mm along, w mm across, height) gives its points; across < 0 is its outer, leading vane;
    root: how deep its foot goes under its neighbours."""
    t, width = outline(rows, tip)
    e = np.array(across, float)
    w = width[:, None] * np.where(e < 0, outer * e, inner * e)[None]
    h = (rise[0] + (rise[1] - rise[0]) * t)[:, None] - 0.35 * np.abs(e[None]) ** 2 + 0.12
    along = t[:, None] * long - 0.10 * np.abs(w) * (t[:, None] > 0.5)
    p = place(along, w, h)                                               # lit as if its foot were not bent under
    uv = spot(area, np.clip(t[:, None] * 0.985 + 0.005, 0, 1), 0.5 + 0.5 * e[None] * 0.97)
    n = unit(np.cross(np.gradient(p, axis=1), np.gradient(p, axis=0)))
    n *= np.sign((n * (place(along, w, h + 1) - p)).sum(-1, keepdims=True))
    if root:
        p = place(along, w, h - root * (1 - step(t, 0, 0.3))[:, None])
    put("feather", p.reshape(-1, 3), uv.reshape(-1, 2), bones, sheet(len(t), len(e)), n.reshape(-1, 3), mirror)


OPEN = {}               # bone -> (its frame folded, its frame open, in the flying bird), left wing
DIVE = 34.0             # how far the body tips forward from the perch to the air
SHOULDER = np.array([15.5, 95.0, 19.0])


def make_wings():
    wing = Wing()
    out, back, up = X, unit((0, -0.10, -1)), unit((0, 1, -0.10))
    level = turn(X, -DIVE)                                              # from the flying bird to the perched one

    def spread(name, parent, at, folded, normal, angle, lift=0.0):
        """angle: of the open bone in the plane of the wing, 0 outwards, 90 backwards."""
        joint(name, parent, at)
        a = math.radians(angle)
        OPEN[name] = frame(folded, normal), level @ frame(out * math.cos(a) + back * math.sin(a) + up * lift, up)

    wrist, elbow, tip = wing(1.0, 1.0, -2.0)[0], wing(35.0, 16.0, -3.5)[0], wing(22.0, -1.0, -1.5)[0]
    n = wing.normal(np.array([18.0]), np.array([8.0]))[0]
    spread("arm_l", "body", SHOULDER, elbow - SHOULDER, n, 22)
    spread("fore_l", "arm_l", elbow, wrist - elbow, n, -20)
    spread("hand_l", "fore_l", wrist, tip - wrist, n, 6)

    def lay(root, end):
        """Puts a feather on the folded wing: from root to end, both (a, b)."""
        root, end = np.array(root, float), np.array(end, float)
        way = (end - root) / np.linalg.norm(end - root)
        side = np.array([-way[1], way[0]])
        return lambda t, w, h: wing(root[0] + t * way[0] + w * side[0], root[1] + t * way[1] + w * side[1], h)

    def bone(name, parent, root, end, angle, lift):
        a, b = wing(root[0], root[1], -0.5)[0], wing(end[0], end[1], 0)[0]
        middle = [(root[0] + end[0]) / 2], [(root[1] + end[1]) / 2]
        spread(name, parent, a, b - a, wing.normal(np.array(middle[0]), np.array(middle[1]))[0], angle, lift)

    def covert(name, root, end, ahead, long, half, h, area="covert", rows=6, tip=0.35):
        root, end = np.array(root, float), np.array(end, float)
        way = (end - root) / np.linalg.norm(end - root)
        ahead = min(ahead, 0.35 * ahead + 0.8 * root[0])                 # the wing is narrower at the wrist
        feather(lay(root - way * ahead, end), long, half, half, name, area, rows, tip, (h - 0.3, h + 0.25), 2.5)

    lengths = 80, 82, 84, 87, 91, 96, 101, 103, 97
    for i, long in enumerate(lengths):                                  # primaries, from the wrist out
        name, root, end = f"p{i + 1}_l", (3 + 2.3 * i, -0.4 * i / 2), (3 + 2.3 * i + long, 14.5 - 1.35 * i)
        bone(name, "hand_l", root, end, (82, 76, 69, 62, 54, 46, 38, 31, 25)[i], -0.012 * i)
        h = 0.08 * (8 - i)
        feather(lay(root, end), long, 4.2 - 0.17 * i, 9.6, name, "quill", 8, 0.35 + 0.03 * i, (h, h))
        covert(name, root, end, 1.5, 24 - 0.8 * i, 3.6, 1.35 + h * 0.6, rows=5)
    for j in range(9):                                                  # six secondaries and three tertials, from the wrist to the elbow
        k = (j + 0.5) / 9
        root = 2 + 32 * k, 2.2 + 13.5 * k
        long = (75, 74, 73, 71, 68, 65, 57, 50, 40)[j]
        end = root[0] + long, (8.5, 10, 11.5, 13, 14.4, 15.6, 16.8, 18, 19)[j]
        name = f"s{j + 1}_l"
        bone(name, "fore_l", root, end, (86, 87, 88, 90, 91, 93, 95, 98, 101)[j], 0.012 * j)
        h = 0.72 + 0.08 * j
        feather(lay(root, end), long, 5.4, 9.4, name, "quill", 7, 0.1, (h, h))
        covert(name, root, end, 3, (29, 30, 31, 31, 31, 30, 29, 26, 22)[j], 5.6, 1.7 + 0.08 * j, rows=6, tip=0.2)
        covert(name, root, end, 9, 20, 5.0, 2.5 + 0.08 * j, "covert", 5, 0.2)
        covert(name, root, end, 14, 14, 4.6, 3.1 + 0.08 * j, "down", 5, 0.3)
        covert(name, root, end, 18, 12, 4.4, 3.5 + 0.08 * j, "down", 5, 0.3)
    for name in [f"s{j + 1}_l" for j in range(9)] + [f"p{i + 1}_l" for i in range(5)]:            # the lining, under the arm
        i = int(name[1]) - 1
        root, end = ((2 + 32 * (i + 0.5) / 9, 2.2 + 13.5 * (i + 0.5) / 9), (60, 9 + i)) if name[0] == "s" else ((3 + 2.3 * i, -0.4 * i / 2), (60, 10 - 1.35 * i))
        covert(name, root, end, 11, 36 if name[0] == "s" else 28, 5.5, -2.2, "down", 5, 0.4)
    for k, long in enumerate((22, 17, 12)):                             # the thumb
        feather(lay((0.5 - 0.6 * k, 1.0 - 0.9 * k), (30, 1.5 - 1.6 * k)), long, 2.6, 3.4, "hand_l", "quill", 6, 0.5, (2.2 + 0.25 * k, 2.4 + 0.25 * k))
    for k in range(4):                                                  # the shoulder feathers close the wing against the back
        root, end = ((0, 17), (8, 21.5), (16, 25), (26, 28.5))[k], ((46, 10), (54, 13), (62, 16), (72, 19))[k]
        name = f"c{k + 1}_l"
        bone(name, "arm_l", root, end, 96 + 3 * k, 0.0)
        feather(lay(root, end), 44 + 3 * k, 8.5, 8, name, "covert", 7, 0.25, (2.6 + 0.2 * k, 3.0 + 0.2 * k), 2.5)
        covert(name, root, end, 6, 28, 8, 3.4 + 0.2 * k, "down", 6, 0.35)
        covert(name, root, end, 15, 24, 8.5, 3.8 + 0.2 * k, "down", 6, 0.35)
    s, around = np.meshgrid(np.linspace(4, 14, 80), np.linspace(0.1, 0.48, 60), indexing="ij")
    net, net_n, net_uv = skin(s, around)
    for k in range(27):                                                 # the breast closes over its bend
        a, b = -9 + dice.uniform(-1.5, 1.5) + 2.5 * (k % 2), -4 + 1.1 * k
        half = np.array([2.4, 3.4, 2.6, 0]) * dice.uniform(0.9, 1.15)
        high = 0.5 + 0.4 * float(step(b, 0, 12))
        line = np.concatenate([wing(a, b, -2.5), wing(a + 5, b, 2.4 * high), wing(a + 11, b - 0.6, 5.2 * high), wing(a + 16, b - 1.2, 5.0 * high)])
        side = unit(np.cross(line[3] - line[0], wing.normal(np.array([a + 6.0]), np.array([float(b)]))[0]))
        p = np.concatenate([line[:3] - half[:3, None] * side, line[:3] + half[:3, None] * side, line[3:]])
        near = tuple(np.array([np.unravel_index(np.linalg.norm(net - q, axis=-1).argmin(), s.shape) for q in p]).T)
        if b < 4 and np.linalg.norm(net[near] - p, axis=-1)[0] > 3.5:
            continue                                                    # in front of the breast: nothing to grow on
        put("feather", p, net_uv[near], body_bones(p, s[near]), [(0, 1, 3), (1, 4, 3), (1, 2, 4), (2, 5, 4), (2, 6, 5)], net_n[near], True)
    # flesh: a flat sleeve along the arm, and the web of skin between shoulder, elbow and wrist
    joints = [("arm_l", SHOULDER), ("fore_l", elbow), ("hand_l", wrist), ("hand_l", tip)]
    rings, bones = [], {"body": [], "arm_l": [], "fore_l": [], "hand_l": []}
    for (name, a), (_, b), radius in zip(joints, joints[1:], (4.2, 3.4, 2.3)):
        f = frame(b - a, n)
        for t in (0.0, 0.5, 1.0):
            rings.append(a + (b - a) * t + radius * (np.cos(np.arange(6) / 6 * math.tau)[:, None] * f[:, 1] + 0.6 * np.sin(np.arange(6) / 6 * math.tau)[:, None] * f[:, 2]))
            for other in bones:
                bones[other] += [float(other == name)] * 6
    put("feather", np.concatenate(rings), np.tile(spot("black", 0.5, 0.5), (54, 1)), bones, sheet(9, 6, True), mirror=True)
    web = np.array([SHOULDER, elbow, wrist, SHOULDER * 0.4 + wrist * 0.6])
    put("feather", web, np.tile(spot("black", 0.5, 0.5), (4, 1)), {"arm_l": [1, 0.5, 0, 0.4], "fore_l": [0, 0.5, 1, 0.6]}, [(0, 1, 3), (1, 2, 3)], np.tile(n, (4, 1)), True)


TAIL = unit((0, math.sin(math.radians(-15)), -math.cos(math.radians(15))))


def make_tail():
    up = unit(np.cross(TAIL, X)) * (1 if np.cross(TAIL, X)[1] > 0 else -1)
    for i in range(6):                                                  # the middle pair lies on top
        fan, side = math.radians(0.4 + 0.62 * i), 0.7 + 0.5 * i
        way = TAIL * math.cos(fan) + X * math.sin(fan)
        across = np.cross(up, way) * (1 if np.dot(np.cross(up, way), X) < 0 else -1)          # inwards
        root = np.array(BIND["tail"][1]) + X * side + TAIL * 4

        def place(t, w, h, root=root, way=way, across=across):
            p = root + t[..., None] * way + w[..., None] * across + h[..., None] * up
            return p - (0.012 * p[..., :1] ** 2 + 0.00022 * t[..., None] ** 2) * up             # like a low roof, bent a little down

        feather(place, (104, 105, 105, 104, 102, 98)[i], 6.4 - 0.3 * i, 8.2, {"tail_l": (i + 0.4) / 6.4, "tail": 1 - (i + 0.4) / 6.4}, "steer", 8, 0.12, (1.6 - 0.24 * i, 1.6 - 0.24 * i))
        for low, long, rise in ((1, 40 - 2.5 * i, 2.3), (-1, 48 - 3 * i, -2.2)):                      # the coverts over and under its foot
            feather(lambda t, w, h, place=place: place(t - 12, w, h), long, 6, 7, {"tail": 1}, "down", 6, 0.4, (rise + 2.5 * low - 0.1 * i, rise - 0.12 * i * low))


def skin(s, around):
    """Places of the body: points, normals, corners in the picture."""
    s, around = np.broadcast_arrays(np.asarray(s, float), np.asarray(around, float))
    p = trunk(s, around)
    n = unit(np.cross(trunk(s, around + 0.004) - p, trunk(s + 0.05, around) - p) * -1)
    return p, n, np.stack([around * SIZE, down_at(s) * (AREAS["body"][3] - 1) + 0.5], axis=-1)


def make_down():
    """Loose feathers that break the smooth line of the body where it shows. They wear the picture of the skin below: only the outline changes."""
    for _ in range(330):
        s, around = dice.triangular(4.6, 17.0, 10), dice.uniform(0.05, 0.95)
        if 0.27 < around < 0.73 and 8.5 < s < 15.5 and dice.random() < 0.75:
            continue                                                    # under the wings and the shoulder feathers
        wide = float(np.interp(s, [4, 7, 9, 12, 18], [3.2, 5.2, 7.2, 9, 8.5]))
        along = 1.7 * wide / np.linalg.norm(trunk(s + 0.5, around) - trunk(s - 0.5, around))         # in rings
        across = wide / np.linalg.norm(np.diff(trunk(s, np.linspace(0, 1, 40)), axis=0), axis=1).sum()
        rings = np.clip(s + np.array([0, 0.55, 0.55, 0.55, 1.0]) * along, 0, LAST)
        p, n, uv = skin(rings, around + (np.array([0, -0.5, 0, 0.5, 0]) + dice.gauss(0, 0.13) * np.array([0, 0.5, 0.5, 0.5, 1])) * across)
        lift = np.array([-0.5, 0.05, 0.5, 0.05, 0.55]) * (0.7 + 0.05 * wide) * (0.45 if 0.3 < around < 0.7 else 1)
        put("feather", p + lift[:, None] * n, uv, body_bones(p, rings), [(0, 1, 2), (0, 2, 3), (2, 1, 4), (3, 2, 4)], n)


# ---- beak, eyes, legs ----

def tube(centres, radii, sides, up=Y, flat=1.0):
    """Rings around a line of points."""
    centres = np.asarray(centres, float)
    along = unit(np.gradient(centres, axis=0))
    side = unit(np.cross(along, up))
    high = np.cross(side, along)
    a = np.arange(sides + 1) / sides * math.tau
    r = np.asarray(radii, float)[:, None, None]
    return centres[:, None] + r * (np.cos(a)[None, :, None] * side[:, None] + flat * np.sin(a)[None, :, None] * high[:, None])


def tube_piece(rings, area, bones):
    rows, columns = rings.shape[:2]
    uv = spot(area, np.linspace(0, 1, rows)[:, None], np.linspace(0, 1, columns)[None])
    n = grid_normals(rings[:, :-1], True)
    n = np.concatenate([n, n[:, :1]], axis=1)
    n *= np.sign((n[rows // 2, 0] * (rings[rows // 2, 0] - rings[rows // 2, :-1].mean(0))).sum())
    put("horn", rings.reshape(-1, 3), uv.reshape(-1, 2), bones, sheet(rows, columns), n.reshape(-1, 3), True)


def make_beak():
    """Two halves, closed on a line that sinks a little towards the corner of the mouth."""
    t = np.array([-0.30, -0.12, 0.06, 0.2, 0.34, 0.48, 0.62, 0.76, 0.88, 0.96, 1.0])
    z = 56.5 + 25 * t
    line = 113.6 + 0.6 * np.clip(t, 0, 1) - 1.0 * np.clip(-t, 0, 1) * 3 - 1.2 * step(t, 0.72, 1.05)
    top = np.interp(t, [-0.3, 0, 0.3, 0.6, 0.85, 1], [4.7, 4.8, 4.3, 3.4, 2.0, 0.25])
    low = np.interp(t, [-0.3, 0, 0.3, 0.6, 0.85, 1], [3.4, 3.4, 2.9, 2.1, 1.05, 0.15])
    wide = np.interp(t, [-0.3, 0, 0.2, 0.5, 0.8, 1], [6.4, 4.5, 3.4, 2.3, 1.25, 0.2])
    arc = np.linspace(0, math.pi, 11)
    for name, bone, high, sign, reach in (("upper", "head", top, 1, 1.0), ("lower", "jaw", low, -1, 0.965)):
        at = 56.5 + (z - 56.5) * reach
        x = wide[:, None] * np.sign(np.cos(arc)) * np.abs(np.cos(arc)) ** 0.85 * (1.0 if sign > 0 else 0.93)
        y = line[:, None] + sign * high[:, None] * np.sin(arc) ** (0.9 if sign > 0 else 0.8) + (0.0 if sign > 0 else 0.08)
        p = np.stack([x, y, np.broadcast_to(at[:, None], x.shape)], axis=-1)
        n = grid_normals(p, False)
        n *= np.sign(n[4, 5, 1]) * sign
        put("horn", p.reshape(-1, 3), spot(name, np.clip(t, 0, 1)[:, None] * 0.98 + 0.01, arc[None] / math.pi).reshape(-1, 2), bone, sheet(len(t), len(arc)), n.reshape(-1, 3))
        inside = np.stack([p[:, 0], p[:, 5] * (0, 0, 1) + (line - sign * -0.9 * np.interp(t, [0, 1], [1, 0.1]))[:, None] * Y, p[:, -1]], axis=1)
        put("horn", inside.reshape(-1, 3), spot("mouth", np.clip(t, 0, 1)[:, None], np.linspace(0, 1, 3)[None]).reshape(-1, 2), bone, sheet(len(t), 3), np.tile(-sign * Y, (inside.size // 3, 1)))
    way = np.array([0.22, 0.12, 0.03, 0.03, 0.03, 0.03, 0.12, 0.22])     # the skin of the mouth, folded shut until the beak opens
    x = np.interp(way, t, wide) * (1, 1, 0.95, 0.4, -0.4, -0.95, -1, -1) * 0.9
    skin = np.tile(np.stack([x, np.interp(way, t, line), 56.5 + 25 * way], axis=1), (2, 1))
    half = np.repeat((1.0, 0.0), 8)
    inwards = unit(np.array([0, 113, 62]) - skin)
    for n in (inwards, -inwards):
        tris = sheet(2, 8)
        put("horn", skin + half[:, None] * 0.01 * Y, spot("mouth", 0.22 - 0.1 * half, 0.5), {"head": half, "jaw": 1 - half}, tris if n is inwards else tris[:, ::-1])
        pieces["horn"][-1] = (*pieces["horn"][-1][:1], n, *pieces["horn"][-1][2:])
    tongue = np.array([(x, 113.2 + 0.5 * math.sin(k * 0.9), 54 + 2.9 * k) for k in range(6) for x in (-1.7 + 0.3 * k, 0, 1.7 - 0.3 * k)])
    put("horn", tongue, spot("mouth", np.repeat(np.linspace(0.3, 0.5, 6), 3), 0.5), "jaw", sheet(6, 3), np.tile(Y, (18, 1)))


def make_bristles():
    """Small feathers that lie forward over the foot of the beak."""
    for k in range(26):
        around = (k + 0.5) / 26
        at, front = trunk(1.5 + 0.35 * (k % 2), around), trunk(0.0, around)
        ahead = np.array([front[0] * 1.06, front[1], 57.6 + 1.5 * (k % 2) + 0.9 * math.cos(2 * math.tau * around)])
        ahead[:2] = np.array([0, 114.2]) + unit(ahead[:2] - (0, 114.2)) * np.array([4.4, 4.9 if ahead[1] > 114.2 else 3.8])
        side = unit(np.cross(ahead - at, at - (0, 114, 48))) * 1.5
        n = unit(np.cross(side, ahead - at))
        n = n * np.sign(np.dot(n, at - (0, 114, 48)))
        middle = at * 0.45 + ahead * 0.55 + n * 0.35
        p = np.array([at - side - 0.7 * n, at + side - 0.7 * n, middle + side * 0.8, middle - side * 0.8, ahead])
        uv = np.stack([around * SIZE + np.array([-9, 9, 7, -7, 0]), np.array([44, 44, 26, 26, 8])], axis=1)
        put("feather", p, uv, "head" if 0.2 < around < 0.8 else {"jaw": 0.75, "head": 0.25}, [(0, 1, 2), (0, 2, 3), (3, 2, 4)], np.tile(n, (5, 1)))


def make_eyes():
    s = np.linspace(0, 8, 160)
    p = trunk(s[:, None], np.linspace(0.02, 0.48, 120)[None])
    k = np.unravel_index(np.linalg.norm((p - EYE)[..., 1:], axis=-1).argmin(), p.shape[:2])
    axis = unit(grid_normals(p, False)[k])
    axis = unit(axis * np.sign(axis[0]) + 0.10 * Z + 0.03 * Y)          # it looks a little forward
    ball = 4.35
    centre = p[k] - axis * 1.95
    fore = unit(Z - np.dot(Z, axis) * axis)
    top = np.cross(axis, fore) * np.sign(np.cross(axis, fore)[1])

    def cap(radius, angles, sides, up=axis, a=fore, b=top):
        round_ = np.arange(sides + 1) / sides * math.tau
        angles = np.asarray(angles, float)[:, None, None]
        return centre + radius * (np.cos(angles) * up + np.sin(angles) * (np.cos(round_)[None, :, None] * a + np.sin(round_)[None, :, None] * b))

    def shell(p, uv, bones, n=None):
        put("horn", p.reshape(-1, 3), uv.reshape(-1, 2), bones, sheet(*p.shape[:2]), (unit(p - centre) if n is None else n).reshape(-1, 3), True)

    look = cap(ball, np.radians([0.5, 14, 28, 42, 56, 70]), 18)
    flat = (look - centre) @ np.stack([fore, top], axis=1) / ball
    shell(look, spot("eye", 0.5 + 0.5 * flat[..., 0], 0.5 - 0.5 * flat[..., 1]), "head")
    sides, turns = 22, np.arange(6) / 5 * math.tau                       # the yellow ring of the male
    a = np.arange(sides + 1) / sides * math.tau
    spoke = np.cos(a)[:, None] * fore * 1.05 + np.sin(a)[:, None] * top * 0.98
    middle = centre + axis * ball * 0.60 + spoke * ball * 0.86
    ring = middle[:, None] + 0.64 * np.cos(turns)[None, :, None] * unit(spoke)[:, None] + 0.5 * np.sin(turns)[None, :, None] * axis
    shell(ring, spot("ring", (a / math.tau)[:, None], (turns / math.tau)[None]), "head", unit(ring - middle[:, None]))
    joint("lid_l", "head", centre)
    joint("lid_r", "head", centre * (-1, 1, 1))
    away = turn(fore, -118 if np.dot(turn(fore, 20) @ axis, top) > 0 else 118)            # shut in front of the eye, stowed under it
    lid = cap(ball + 0.22, np.radians([0.5, 14, 28, 42, 56]), 18)
    LID.append((fore, -118 if np.dot(turn(fore, 20) @ axis, top) > 0 else 118))
    shell((lid - centre) @ away.T + centre, np.broadcast_to(spot("lid", 0.5, 0.5), lid.shape[:2] + (2,)), "lid_l", unit(lid - centre) @ away.T)


LID = []


def make_legs():
    shank = np.array([ANKLE, FOOT], float)
    t = np.array([0, 0.17, 0.34, 0.5, 0.67, 0.83, 0.95, 1.03, 1.07])
    line = shank[0] + t[:, None] * (shank[1] - shank[0]) + np.sin(t * math.pi)[:, None] * (0, 0, -0.7)
    tube_piece(tube(line, [2.3, 1.75, 1.45, 1.35, 1.4, 1.6, 2.1, 2.3, 0.1], 8, Z, 1.25), "shank", {"tar_l": 1 - step(t, 0.86, 1).repeat(9), "foot_l": step(t, 0.86, 1).repeat(9)})
    around = BAR + 1.35
    for yaw, long, thick, x in ((-13, 20, 1.35, -1.6), (1, 25, 1.45, 0), (15, 20, 1.35, 1.6), (180, 16, 1.6, 0)):
        run = np.array([0, 0.16, 0.3, 0.44, 0.58, 0.70, 0.76, 0.86, 0.94, 1.0]) * long
        a = run / around
        curl = 0.55 * np.clip(run - 0.72 * long, 0, None)                # the claw turns in towards the wood
        radius = thick * np.array([1.05, 1.06, 0.93, 1.02, 0.88, 0.95, 0.64, 0.48, 0.28, 0.06])
        out = (around + (radius - 1.35) - curl * 0.08)
        front = math.cos(math.radians(yaw))
        z = np.sign(front) * out * np.sin(a)
        p = np.stack([FOOT[0] + x + run * math.sin(math.radians(yaw)) * 0.9 * (abs(front) < 0.999), -BAR + out * np.cos(a), z + 1.0 * np.exp(-run / 4)], axis=1)
        base, end = step(run / long, 0.04, 0.2).repeat(8), step(run / long, 0.36, 0.52).repeat(8)
        tube_piece(tube(p, radius, 7, Y), "toe", {"foot_l": 1 - base, "toe_l": base - end, "tip_l": end} if front > 0 else {"foot_l": 1 - base, "hal_l": base})
    knee, ankle = np.array(HIP) + (-2.2, 2, -5), np.array(ANKLE)            # the feathered thigh
    t = np.linspace(0, 1, 7)
    line = knee + t[:, None] * (ankle + (0, -3.5, 1.6) - knee)
    rings = tube(line, [7, 8, 8, 7, 5.4, 3.7, 2.1], 10, Z)
    rows, columns = rings.shape[:2]
    n = unit(rings - line[:, None])
    uv = np.stack(np.broadcast_arrays(90 + np.linspace(0, 130, columns)[None], 330 + np.linspace(0, 110, rows)[:, None]), axis=-1)
    put("feather", rings.reshape(-1, 3), uv.reshape(-1, 2), "tib_l", sheet(rows, columns), n.reshape(-1, 3), True)


def draw_horn():
    for area, high in (("upper", 9.5), ("lower", 7)):
        u, v = plane(area)
        shape = u.shape
        ridge = np.exp(-((v - 0.5) / 0.10) ** 2)
        ink = tint((212, 96, 5), (234, 130, 12), 0.55 + 0.35 * grain(shape, 14, 60) - 0.45 * np.exp(-(u / 0.13) ** 2) + 0.2 * u)
        ink = ink * (1 - 0.22 * np.exp(-((1 - u) / 0.09) ** 2) - 0.07 * ridge * (area == "upper"))[..., None]
        height = 0.02 * grain(shape, 3, 40) + 0.015 * grain(shape, 2, 3)
        shade = 1 - 0.35 * np.exp(-(np.minimum(v, 1 - v) / 0.035) ** 2) - 0.4 * np.exp(-(u / 0.05) ** 2)
        if area == "upper":                                             # nostrils: slits in a shallow groove
            for side in (0.27, 0.73):
                hole = np.exp(-(((u - 0.20) / 0.055) ** 2 + ((v - side - 0.12 * (u - 0.2)) / 0.035) ** 2) ** 2)
                groove = np.exp(-(((u - 0.20) / 0.13) ** 2 + ((v - side) / 0.09) ** 2))
                ink, shade, height = ink * (1 - 0.88 * hole)[..., None], shade * (1 - 0.8 * hole), height - 0.7 * hole - 0.35 * groove
        paint(area, ink, 0.36 + 0.08 * grain(shape, 5, 30), height, (25 / shape[1], high / shape[0]), np.clip(shade, 0, 1))
    u, v = plane("mouth")
    paint("mouth", tint((236, 128, 40), (140, 52, 22), 1.1 - 2.4 * u), 0.3, 0.0 * u, (1, 1), np.clip(0.35 + 1.2 * u, 0, 1))
    for area, long, girth in (("shank", 35, 9), ("toe", 22, 8)):
        u, v = plane(area)
        shape = u.shape
        scale = u * long / (3.1 if area == "shank" else 1.7) + 0.10 * np.cos(v * math.tau)
        seam = np.exp(-((scale % 1 - 0.5) / 0.10) ** 2)
        front = 0.35 + 0.65 * step(np.cos((v - 0.25) * math.tau), -0.3, 0.5)
        ink = tint((56, 40, 30), (92, 68, 50), 0.4 + 0.4 * grain(shape, 8, 12) - 0.6 * seam * front)
        gloss = np.full(shape, 0.5) + 0.1 * grain(shape, 6, 6)
        height = -0.07 * seam * front + 0.02 * grain(shape, 3, 3)
        if area == "toe":
            claw = step(u, 0.74, 0.79)
            ink, gloss, height = ink * (1 - claw)[..., None] + tint((34, 27, 23), (52, 42, 34), u) * claw[..., None], gloss * (1 - claw) + 0.32 * claw, height * (1 - claw)
        paint(area, ink, gloss, height, (long / shape[1], girth / shape[0]))
    u, v = plane("eye")
    r = np.hypot(u - 0.5, v - 0.5) * 2
    ink = tint((5, 4, 4), (70, 38, 20), step(r, 0.50, 0.57) * (0.9 + 0.25 * np.sin(np.arctan2(v - 0.5, u - 0.5) * 40))) * (1 - 0.75 * step(r, 0.74, 0.86))[..., None]
    paint("eye", ink, 0.05, 0.0 * u, (1, 1))
    u, v = plane("ring")
    paint("ring", tint((222, 112, 5), (240, 142, 12), 0.5 + 0.5 * grain(u.shape, 8, 5)), 0.45, 0.05 * grain(u.shape, 6, 4), (27 / 96, 4 / 64))
    u, v = plane("lid")
    paint("lid", tint((44, 41, 38), (58, 53, 48), 0.5 + 0.5 * grain(u.shape, 6, 6)), 0.6, 0.0 * u, (1, 1))
    u, v = plane("black")
    paint("black", tint((24, 23, 25), (30, 29, 30), 0.5 + 0.0 * u), 0.62, 0.0 * u, (1, 1), 0.7)


def shade_body():
    """How open each place of the body is, with the legs and the tail on it, but without the wings: they open."""
    points, tris, count = [], [], 0
    for material in pieces.values():
        for p, _, _, _, t in material:
            points.append(p)
            tris.append(t + count)
            count += len(p)
    tree = BVHTree.FromPolygons([Vector(p) for p in np.concatenate(points)], np.concatenate(tris).tolist())
    _, _, w, h = AREAS["body"]
    rows, columns, rays = 56, 64, 40
    down, around = (np.arange(rows) + 0.5) / rows, (np.arange(columns) + 0.5) / columns
    p = trunk(ring_at(down)[:, None], around[None])
    n = grid_normals(p, True)
    sun = [(math.sqrt(1 - z * z) * math.cos(a), math.sqrt(1 - z * z) * math.sin(a), z) for z, a in ((1 - (2 * k + 1) / rays, k * math.pi * (3 - math.sqrt(5))) for k in range(rays))]
    free = np.ones((rows, columns))
    for i, j in np.ndindex(rows, columns):
        start, normal = Vector(p[i, j] + n[i, j] * 1.6), Vector(n[i, j])
        free[i, j] = sum(tree.ray_cast(start, (normal * 1.001 + Vector(d)).normalized(), 60)[0] is None for d in sun) / rays
    fine = np.stack([np.interp((np.arange(w) + 0.5) / w, np.concatenate([around - 1, around, around + 1]), np.tile(line, 3)) for line in free])
    fine = np.stack([np.interp((np.arange(h) + 0.5) / h, down, line) for line in fine.T], axis=1)
    openness[:h] = np.clip(0.5 + 0.55 * fine, 0, 1)


# ---- movement: a pose is {bone: (rotation, shift, scale)}, from the perched bird ----

def rest(name):
    return np.array(BIND[name][1])


TUCKED = 10, 40, -21                     # the feet in flight, against the belly


def wing_pose(pose, side, open_=0.0, flap=0.0, wrist=None, bend=0.0, twist=0.0, sweep=0.0, spread=None):
    """open_: 0 folded, 1 open, for the arm; wrist: the same for the hand; spread: for the feathers; flap: degrees up; bend: of the hand, up."""
    wrist = open_ if wrist is None else wrist
    spread = min(open_, wrist) if spread is None else spread
    if max(open_, wrist, spread) <= 0 and not (flap or bend or twist):
        return
    level = turn(X, -DIVE)
    whole = {name: b @ a.T for name, (a, b) in OPEN.items()}
    for name in OPEN:
        parent = BIND[name][0]
        part = {"arm_l": open_, "fore_l": open_, "hand_l": wrist}.get(name, spread if name[0] != "c" else open_)
        local = share((whole[parent].T if parent in whole else np.eye(3)) @ whole[name], part)
        if name == "arm_l":
            local = turn(level @ Z, flap) @ turn(level @ Y, -sweep) @ turn(level @ X, twist) @ local
        elif name == "hand_l" and bend:
            axis = whole["fore_l"].T @ level @ Z
            local = turn(axis, bend) @ local
        if side == "r":
            m = np.diag((-1, 1, 1))
            local = m @ local @ m
        pose[name[:-2] + "_" + side] = local, np.zeros(3), None


def leg_pose(pose, side, body, foot, pitch, toes, hide):
    """Two bones reach for the foot, the ankle behind, or in the belly (hide: 1); toes: 0 closed on the bar, 1 flat, -1 a fist."""
    sign = 1 if side == "l" else -1
    r, shift = body
    m = np.array([sign, 1, 1])
    knee0, ankle0, foot0 = np.array(HIP) * m, np.array(ANKLE) * m, np.array(FOOT) * m
    knee = r @ (knee0 - rest("body")) + rest("body") + shift
    a, b = np.linalg.norm(ankle0 - knee0), np.linalg.norm(foot0 - ankle0)
    way = foot - knee
    far = np.clip(np.linalg.norm(way), abs(a - b) + 0.5, (a + b) * 0.995)
    way = unit(way)
    pole = r @ (np.array([0.05 * sign, -0.35, -1.0]) * (1 - hide) + np.array([-0.1 * sign, 1.0, -0.2]) * hide)
    pole = unit(pole - np.dot(pole, way) * way)
    along = (a * a + far * far - b * b) / (2 * far)
    ankle = knee + way * along + pole * math.sqrt(max(a * a - along * along, 0))
    end = knee + way * far
    side0 = unit(np.cross(ankle0 - knee0, foot0 - ankle0))
    side1 = unit(np.cross(ankle - knee, end - ankle))
    tib = frame(ankle - knee, side1) @ frame(ankle0 - knee0, side0).T
    tar = frame(end - ankle, side1) @ frame(foot0 - ankle0, side0).T
    sole = turn(X, pitch)
    pose[f"tib_{side}"] = r.T @ tib, np.zeros(3), None
    pose[f"tar_{side}"] = tib.T @ tar, np.zeros(3), None
    pose[f"foot_{side}"] = tar.T @ sole, np.zeros(3), None
    if toes:
        for name, angle in (("toe", -20), ("tip", -48), ("hal", 32)):
            pose[f"{name}_{side}"] = turn(X, angle * toes), np.zeros(3), None


def bird(rise=0.0, ahead=0.0, pitch=0.0, yaw=0.0, roll=0.0, look=(0, 0, 0), stretch=(0, 0), beak=0.0, throat=0.0, breath=0.0, tail=0.0, tail_side=0.0, fan=0.0, blink=0.0,
         tuck=0.0, reach=TUCKED, hide=None, toes=0.0, wings=None):
    """One pose. Degrees and mm. pitch: beak down. look: yaw (left), pitch (down), roll of the head in the room, not on the body: birds
    hold their head still while the body moves. tuck: feet from the perch (0) to under the belly, or to `reach` (1)."""
    pose = {}
    r, shift = turn(Y, yaw) @ turn(X, pitch) @ turn(Z, roll), np.array([0, rise, ahead], float)
    pose["body"] = r, shift, None
    aim = r.T @ turn(Y, look[0]) @ turn(X, look[1]) @ turn(Z, look[2])
    neck, nape = share(aim, 0.26), share(aim, 0.30)
    pose["neck"] = neck, np.array([0, stretch[0], stretch[1]], float), None
    pose["nape"] = nape, np.zeros(3), None
    pose["head"] = (neck @ nape).T @ aim, np.zeros(3), None
    if beak:
        pose["jaw"] = turn(X, beak), np.zeros(3), None
    if throat:
        pose["throat"] = np.eye(3), np.array([0, -1.0, 0.5]) * throat, None
    if breath:
        pose["breath"] = np.eye(3), np.zeros(3), 1 + np.array([0.022, 0.030, 0.026]) * breath
    pose["tail"] = turn(Y, tail_side) @ turn(X, tail), np.zeros(3), None
    if fan:
        lift = unit(np.cross(TAIL, X)) * (1 if np.cross(TAIL, X)[1] > 0 else -1)
        pose["tail_l"], pose["tail_r"] = (turn(lift, -fan), np.zeros(3), None), (turn(lift, fan), np.zeros(3), None)
    if blink:
        axis, angle = LID[0]
        for side, m in (("l", np.eye(3)), ("r", np.diag((-1, 1, 1)))):
            pose[f"lid_{side}"] = m @ turn(axis, -angle * blink) @ m, np.zeros(3), None
    for side, sign in (("l", 1), ("r", -1)):
        planted = np.array(FOOT) * (sign, 1, 1)
        held = np.array(reach, float) * (sign, 1, 1)
        held = r @ (held - rest("body")) + rest("body") + shift
        leg_pose(pose, side, (r, shift), planted * (1 - tuck) + held * tuck, pitch * tuck * 0.6, toes, tuck if hide is None else hide)
        if wings:
            wing_pose(pose, side, **wings)
    return pose


def held(t, keys, quick=0.075):
    """Stillness broken by jerks: keys are (time, values...); each one is reached in a blink and then kept."""
    out = np.array(keys[0][1:], float)
    for key in keys[1:]:
        out = out + (np.array(key[1:], float) - out) * step(t, key[0], key[0] + quick)
    return out


def bell(t, at, up, down):
    """Up in `up` seconds, back in `down`."""
    return float(step(t, at, at + up) * (1 - step(t, at + up, at + up + down)))


def clip_perch(t):
    look = held(t, [(0, 0, 0, 0), (0.85, 31, -3, 3), (1.75, 40, 5, 7), (2.9, -10, -3, -2), (3.55, -42, 1, -5), (4.75, -33, 12, -11), (5.7, 14, -5, 1), (6.9, 0, 0, 0)])
    lean = held(t, [(0, 0, 0), (0.88, 1.2, 2), (2.95, -0.6, -1), (3.6, -1.4, -3), (5.75, 0.8, 1), (6.95, 0, 0)], 0.16)
    flick = bell(t, 2.05, 0.07, 0.5) + 0.65 * bell(t, 5.05, 0.06, 0.16) + bell(t, 5.32, 0.07, 0.55)
    shrug = bell(t, 5.30, 0.05, 0.13)
    return bird(look=look, pitch=lean[0] - 0.9 * flick, yaw=lean[1], breath=0.5 - 0.5 * math.cos(math.tau * t), tail=13 * flick, tail_side=-0.8 * lean[1], fan=1.2 * flick, rise=-0.6 * flick,
                blink=max(bell(t, k, 0.05, 0.09) for k in (0.84, 2.88, 4.4, 6.88)), wings={"open_": 0.055 * shrug, "wrist": 0.0, "spread": 0.0, "flap": -2 * shrug} if shrug else None)


def clip_look(t):
    look = held(t, [(0, 0, 0, 0), (0.08, 52, -6, 5), (0.62, 66, 15, 22), (1.22, -38, -7, -4), (1.72, -58, 4, -8), (2.22, 0, 0, 0)], 0.08)
    lean = held(t, [(0, 0, 0), (0.12, 1.5, 5), (1.26, -1.5, -6), (2.26, 0, 0)], 0.14)
    return bird(look=look, pitch=lean[0], yaw=lean[1], tail=5 * bell(t, 1.24, 0.07, 0.4), breath=0.5 - 0.5 * math.cos(math.tau * t / 1.3), blink=max(bell(t, k, 0.05, 0.09) for k in (0.07, 1.21, 2.2)))


NOTES = [(0.10, 0.34, 0.75), (0.50, 0.22, 0.55), (0.78, 0.50, 1.0), (1.36, 0.16, 0.5), (1.56, 0.42, 0.85), (2.04, 0.12, 0.45), (2.18, 0.10, 0.6), (2.30, 0.10, 0.5), (2.42, 0.10, 0.65), (2.54, 0.12, 0.45)]


def clip_sing(t):
    beak = throat = 0.0
    for at, long, loud in NOTES:
        note = float(step(t, at, at + 0.05) * (1 - step(t, at + long - 0.06, at + long)))
        beak = max(beak, loud * note * (0.86 + 0.14 * math.sin(t * 41)))
        throat = max(throat, loud * note * (0.75 + 0.25 * math.sin(t * 74)))
    look = held(t, [(0, 6, -13, 0), (0.74, -4, -16, 0), (1.50, 8, -13, 2), (2.9, 24, -6, 4), (3.5, -20, -7, -3), (4.6, 6, -13, 0)], 0.09)
    return bird(look=look, pitch=-9, rise=2.0, stretch=(2.2 + 0.8 * throat, 1.4), beak=25 * beak, throat=2.4 * throat, breath=0.5 - 0.5 * math.cos(math.tau * t / 1.25) + 0.5 * throat,
                tail=4 - 3.5 * throat + 9 * bell(t, 3.52, 0.07, 0.4), blink=max(bell(t, k, 0.05, 0.09) for k in (2.88, 4.58)))


def clip_hop(t):
    low = bell(t, 0.0, 0.10, 0.06) * 9 + bell(t, 0.335, 0.05, 0.17) * 8
    air = np.clip((t - 0.14) / 0.20, 0, 1)
    high = 4 * air * (1 - air)
    feet = float(high ** 0.7)
    rise = 27 * high - low
    return bird(rise=rise, pitch=9 * bell(t, 0.0, 0.10, 0.10) - 5 * high + 8 * bell(t, 0.33, 0.05, 0.16), look=(0, 0, 0), stretch=(0.35 * low, 0.25 * low), tuck=feet, reach=(13, 14, 3), hide=0, toes=0.75 * feet,
                tail=12 * bell(t, 0.33, 0.06, 0.16) - 6 * high, wings={"open_": 0.10 * high, "wrist": 0.02 * high, "spread": 0.0, "flap": 3 * high} if high > 0.01 else None)


def beat(p, size=1.0, tight=1.0):
    """One stroke of the wings: 0 at the top, down until a half, back up with the hand folded in."""
    p = p % 1
    down = math.cos(math.tau * p)
    up = step(p, 0.5, 0.68) * (1 - step(p, 0.82, 1.0))
    return {"open_": 1 - 0.30 * up * tight, "wrist": 1 - 0.55 * up * tight, "spread": 1 - 0.42 * up * tight, "flap": 14 + 54 * down * size, "bend": 13 * math.sin(math.tau * p) * size - 20 * up * tight,
            "twist": 13 * math.sin(math.tau * p) * -size, "sweep": 10 * down * size - 8 * up}


FLY = {"pitch": DIVE + 2, "tuck": 1.0, "toes": -0.8, "stretch": (-4.5, 6.0)}
BEATS = 6


def clip_fly(t):
    """Six beats a second; the sixth is short and half closed, as a blackbird does."""
    p = t * BEATS
    size = 1 - 0.28 * bell(p, 4.6, 0.4, 1.0)
    wave = math.sin(math.tau * p)
    return bird(rise=2 + 3.0 * wave * -1, look=(2 * math.sin(math.tau * t), 3, 0), tail=-17 + 2.5 * wave, fan=3 + 1.5 * wave, wings=beat(p, size, 1.0 + 0.5 * (1 - size)), **{**FLY, "pitch": FLY["pitch"] + 1.5 * wave})


def clip_flat(t):
    """The toes alone, spread: played with the others where there is no bar to hold."""
    return {name: turned for name, turned in bird(toes=1.0).items() if name[:3] in ("toe", "tip", "hal")}


def mixed(a, b, t):
    """Between two sets of numbers for bird()."""
    return {k: (np.asarray(a.get(k, 0), float) * (1 - t) + np.asarray(b.get(k, 0), float) * t) if k != "wings" else {n: a[k][n] * (1 - t) + b[k][n] * t for n in a[k]} for k in a.keys() | b.keys()}


SHUT = {"open_": 0.0, "wrist": 0.0, "spread": 0.0, "flap": 0.0, "bend": 0.0, "twist": 0.0, "sweep": 0.0}


def in_flight(p):
    """What clip_fly shows at the start of its loop, with the wings anywhere in their beat."""
    return {**FLY, "rise": 2.0, "look": (0, 3, 0), "tail": -17, "fan": 3, "wings": beat(p)}


def clip_takeoff(t):
    crouch = step(t, 0, 0.11) * (1 - step(t, 0.12, 0.19))
    go, away = float(step(t, 0.10, 0.34)), float(step(t, 0.15, 0.36))
    fly = in_flight(max(0, t - 0.17) / 0.165)               # up with the crouch, two beats, then the loop
    here = {"rise": -9 * crouch, "ahead": 2 * crouch, "pitch": 14 * crouch, "look": (0, -4 * crouch, 0), "stretch": (3 * crouch, 2 * crouch), "tail": 10 * crouch, "fan": 2 * crouch, "tuck": 0, "toes": 0, "wings": SHUT}
    how = mixed(here, fly, go)
    how["tuck"], how["toes"] = away, 0.6 * bell(t, 0.13, 0.05, 0.1) - 0.8 * away
    lift = float(step(t, 0.03, 0.16))
    how["wings"] = {n: SHUT[n] * (1 - lift) + v * lift for n, v in fly["wings"].items()}
    return bird(**how)


def clip_land(t):
    brake, down, shut = float(step(t, 0.0, 0.18)), float(step(t, 0.30, 0.42)), float(step(t, 0.44, 0.66))
    fly = in_flight(min(t / 0.15, 2.72))                                     # the last beat ends in the fold
    rear = {"rise": 6, "ahead": -6, "pitch": -16, "look": (0, 4, 0), "stretch": (0, 3), "tail": -22, "fan": 9, "tuck": 1, "toes": 1, "wings": fly["wings"]}
    sit = {"rise": 0, "ahead": 0, "pitch": 0, "look": (0, 0, 0), "stretch": (0, 0), "tail": 0, "fan": 0, "tuck": 0, "toes": 0, "wings": fly["wings"]}
    how = mixed(mixed(fly, rear, brake), sit, down)
    give = bell(t, 0.40, 0.06, 0.24)
    how["rise"] -= 8 * give
    how["pitch"] += 12 * give
    how["tail"] += 16 * bell(t, 0.60, 0.08, 0.34)
    how["tuck"], how["toes"] = 1 - float(step(t, 0.28, 0.40)), -0.8 * (1 - brake) + brake * (1 - float(step(t, 0.36, 0.44)))
    legs = float(step(t, 0.04, 0.24))
    how["reach"], how["hide"] = np.array(TUCKED) * (1 - legs) + np.array((13, 9, 14)) * legs, 1 - legs
    how["wings"] = {n: v * (1 - shut) for n, v in fly["wings"].items()}
    how["wings"]["flap"] += 8 * bell(t, 0.42, 0.06, 0.2)
    return bird(**how)


CLIPS = {"perch": (clip_perch, 8.0, 30, {"loop": True}), "look": (clip_look, 2.5, 30, {"loop": False}), "sing": (clip_sing, 5.0, 40, {"loop": True}),
         "hop": (clip_hop, 0.56, 50, {"loop": False, "travel": 0.09, "air": [0.14, 0.34]}), "fly": (clip_fly, 1.0, 60, {"loop": True, "speed": 2.6}),
         "takeoff": (clip_takeoff, 0.5, 60, {"loop": False, "leave": 0.16}), "land": (clip_land, 1.0, 60, {"loop": False, "touch": 0.4}),
         "flat": (clip_flat, 0.5, 2, {"loop": True})}


def joined():
    """Checks that the clips follow each other: loops close, and the bird that lands or takes off is the one that perches and flies."""
    perched, flying = bird(), clip_fly(0)
    ends = [(make(0), make(long)) for make, long, _, extras in CLIPS.values() if extras["loop"]]
    ends += [(perched, clip_look(2.5)), (perched, clip_hop(0)), (perched, clip_hop(0.56)), (perched, clip_takeoff(0)), (clip_takeoff(0.5), flying), (flying, clip_land(0)), (clip_land(1), perched)]
    for a, b in ends:
        for name in a.keys() | b.keys():
            (r, m, _), (q, k, _) = a.get(name, (np.eye(3), np.zeros(3), 0)), b.get(name, (np.eye(3), np.zeros(3), 0))
            assert np.trace(r.T @ q) > 1 + 2 * math.cos(math.radians(2)) and np.abs(m - k).max() < 0.3, (name, r.T @ q, m - k)


# ---- the file ----

def thinned(times, values, far):
    """The keys a straight line between its neighbours cannot replace."""
    keep = [0, len(times) - 1]
    todo = [(0, len(times) - 1)]
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        t = ((times[a + 1:b] - times[a]) / (times[b] - times[a]))[:, None]
        off = np.abs(values[a + 1:b] - values[a] * (1 - t) - values[b] * t).max(1)
        k = int(off.argmax())
        if off[k] > far:
            keep.append(a + 1 + k)
            todo += [(a, a + 1 + k), (a + 1 + k, b)]
    return sorted(keep)


def written(path):
    names = list(BIND)
    number = {n: i for i, n in enumerate(names)}
    assert all(BIND[n][0] is None or number[BIND[n][0]] < i for n, i in number.items())
    blob, views, accessors = bytearray(), [], []

    def store(data, kind, component, normalized=False, target=None, bounds=False):
        while len(blob) % 4:
            blob.append(0)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": data.nbytes, **({"target": target} if target else {}), **({"byteStride": data.strides[0]} if target == 34962 else {})})
        blob.extend(data.tobytes())
        columns = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}[kind]
        accessors.append({"bufferView": len(views) - 1, "componentType": component, "count": len(data), "type": kind, **({"normalized": True} if normalized else {})})
        if bounds:
            part = data.reshape(len(data), -1)[:, :columns]
            accessors[-1] |= {"min": part.min(0).tolist(), "max": part.max(0).tolist()}
        return len(accessors) - 1

    def packed(values, limit, kind):
        return np.round(np.clip(values, -1, 1) * limit).astype(kind)

    everything = np.concatenate([p for material in pieces.values() for p, *_ in material])
    middle = (everything.max(0) + everything.min(0)) / 2
    half = float((everything.max(0) - everything.min(0)).max() / 2) * 1.0001
    primitives, triangles = [], 0
    for index, material in enumerate(pieces.values()):
        points, normals, uv = (np.concatenate([m[k] for m in material]) for k in range(3))
        weights = np.zeros((len(points), len(names)))
        tris, at = [], 0
        for p, _, _, bones, t in material:
            for name, w in bones.items():
                weights[at:at + len(p), number[name]] += w
            tris.append(t + at)
            at += len(p)
        tris = np.concatenate(tris)
        assert at < 65536
        order = np.argsort(-weights, axis=1)[:, :4]
        four = np.take_along_axis(weights, order, 1)
        four = np.round(four / four.sum(1, keepdims=True) * 255).astype(int)
        four[:, 0] += 255 - four.sum(1)
        order[four == 0] = 0
        pad = lambda a: np.concatenate([a, np.zeros((len(a), 1), a.dtype)], axis=1)
        primitives.append({"attributes": {"POSITION": store(pad(packed((points - middle) / half, 32767, np.int16)), "VEC3", 5122, True, 34962, True), "NORMAL": store(pad(packed(normals, 127, np.int8)), "VEC3", 5120, True, 34962),
                                          "TEXCOORD_0": store(np.round(np.clip(uv / SIZE, 0, 1) * 65535).astype(np.uint16), "VEC2", 5123, True, 34962),
                                          "JOINTS_0": store(order.astype(np.uint8), "VEC4", 5121, False, 34962), "WEIGHTS_0": store(four.astype(np.uint8), "VEC4", 5121, True, 34962)},
                           "indices": store(tris.astype(np.uint16).ravel(), "SCALAR", 5123, target=34963), "material": index})
        triangles += len(tris)
    inverse = np.zeros((len(names), 4, 4))
    for name, i in number.items():                                       # from the packed cube to the joint: positions are packed, so the scale is here
        inverse[i] = np.diag([half / 1000] * 3 + [1])
        inverse[i, :3, 3] = (middle - rest(name)) / 1000
    joints = [{"name": n, "translation": [round(v / 1000, 6) for v in (rest(n) - (rest(BIND[n][0]) if BIND[n][0] else 0)).tolist()] if BIND[n][0] else [0, 0, 0],
               **({"children": [number[c] + 2 for c in names if BIND[c][0] == n]} if any(BIND[c][0] == n for c in names) else {})} for n in names]
    skin = store(np.transpose(inverse, (0, 2, 1)).reshape(-1, 16).astype(np.float32), "MAT4", 5126)
    animations = []
    for title, (make, long, rate, extras) in CLIPS.items():
        times = np.linspace(0, long, round(long * rate) + 1)
        poses = [make(float(t)) for t in times]
        channels, samplers, clocks = [], [], {}

        def track(name, path, values, far, still):
            if np.abs(values - still).max() < far:
                return
            keep = thinned(times, values, far)
            clock = tuple(keep)
            if clock not in clocks:
                clocks[clock] = store(times[keep].astype(np.float32), "SCALAR", 5126, bounds=True)
            values = values[keep]
            out = store(packed(values, 32767, np.int16), "VEC4", 5122, True) if path == "rotation" else store(values.astype(np.float32), "VEC3", 5126)
            samplers.append({"input": clocks[clock], "output": out, "interpolation": "LINEAR"})
            channels.append({"sampler": len(samplers) - 1, "target": {"node": number[name] + 2, "path": path}})

        for name in names:
            still = np.eye(3), np.zeros(3), None
            of = [p.get(name, still) for p in poses]
            q = np.array([quaternion(r) for r, _, _ in of])
            for k in range(1, len(q)):
                if np.dot(q[k], q[k - 1]) < 0:
                    q[k] = -q[k]
            q = q if q[0, 3] >= 0 else -q
            track(name, "rotation", q, 0.0012, (0, 0, 0, 1))
            home = joints[number[name]]["translation"]
            track(name, "translation", np.array([np.array(home) + m / 1000 for _, m, _ in of]), 0.00006, home)
            track(name, "scale", np.array([np.ones(3) if s is None else s for _, _, s in of]), 0.0008, (1, 1, 1))
        animations.append({"name": title, "channels": channels, "samplers": samplers, "extras": extras})
    maps = {"map": "office-merle-1.webp", "normalMap": "office-merle-normal-1.webp", "aoMap": "office-merle-orm-1.webp", "roughnessMap": "office-merle-orm-1.webp"}
    gltf = {"asset": {"version": "2.0", "generator": "merle.py"}, "extensionsUsed": ["KHR_mesh_quantization", "KHR_materials_specular"], "extensionsRequired": ["KHR_mesh_quantization"],
            "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"name": "merle", "children": [1, 2]}, {"name": "merle.skin", "mesh": 0, "skin": 0}, *joints],
            "meshes": [{"primitives": primitives}], "skins": [{"joints": [i + 2 for i in range(len(names))], "skeleton": 2, "inverseBindMatrices": skin}],
            "materials": [{"name": "feather", "doubleSided": True, "pbrMetallicRoughness": {"metallicFactor": 0, "roughnessFactor": 1}, "extensions": {"KHR_materials_specular": {"specularFactor": 0.62}}, "extras": {"maps": maps}},
                          {"name": "horn", "pbrMetallicRoughness": {"metallicFactor": 0, "roughnessFactor": 1}, "extras": {"maps": maps}}],
            "animations": animations, "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": 0}]}
    while len(blob) % 4:
        blob.append(0)
    gltf["buffers"][0]["byteLength"] = len(blob)
    text = json.dumps(gltf, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    whole = struct.pack("<4sIIII", b"glTF", 2, 28 + len(text) + len(blob), len(text), 0x4E4F534A) + text + struct.pack("<II", len(blob), 0x004E4942) + blob
    path.write_bytes(zlib.compress(whole, 9))
    print(f"{triangles} triangles, {sum(len(p[0]) for m in pieces.values() for p in m)} corners, {len(names)} bones, {len(whole)} bytes, {path.stat().st_size} deflated")
    for a in animations:
        print("  ", a["name"], len(a["channels"]), "tracks", sum(accessors[s["output"]]["count"] for s in a["samplers"]), "keys")
    assert triangles <= LIMIT_TRIANGLES
    return path.stat().st_size


def picture(path, pixels, quality):
    size = len(pixels)
    image = bpy.data.images.new(path.stem, size, size, alpha=False)
    image.colorspace_settings.name = "Non-Color"
    flat = np.ones((size, size, 4), np.float32)
    flat[..., :3] = np.clip(pixels[::-1], 0, 1)
    image.pixels.foreach_set(flat.ravel())
    image.file_format = "WEBP"
    image.save(filepath=str(path), quality=quality)
    return path.stat().st_size


def main():
    folder = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
    plumage()
    draw_feathers()
    draw_horn()
    make_body()
    make_beak()
    make_bristles()
    make_eyes()
    make_legs()
    make_tail()
    shade_body()
    make_wings()
    for name in [n for n in BIND if n.endswith("_l") and n[:-2] + "_r" not in BIND]:
        parent, at = BIND[name]
        joint(name[:-2] + "_r", parent[:-2] + "_r" if parent.endswith("_l") else parent, np.array(at) * (-1, 1, 1))
    make_down()
    joined()
    sizes = [written(folder / "office-merle-1.bin"), picture(folder / "office-merle-1.webp", colour, 82), picture(folder / "office-merle-normal-1.webp", bumps * 0.5 + 0.5, 80),
             picture(folder / "office-merle-orm-1.webp", np.stack([openness, rough, 0 * rough], axis=-1).reshape(SIZE // 2, 2, SIZE // 2, 2, 3).mean((1, 3)), 84)]
    print("bytes", *sizes, sum(sizes))
    assert sum(sizes) <= LIMIT_BYTES


main()
