"""Textures of the people: every part of a material moves to one small atlas, at the scale a camera at 1.6 m needs, and what
the source image lacks (warmth, pores, roughness, knit, folds, hems, hair strands) is computed per texel.

Images are numpy arrays (height, width, channels), values as stored (sRGB for colours), row 0 at the BOTTOM like Blender's."""
import bpy
import numpy as np

import people_body as body

_loaded = {}


def load(path):
    if path not in _loaded:
        im = bpy.data.images.load(path)
        a = np.empty(im.size[0] * im.size[1] * im.channels, np.float32)
        im.pixels.foreach_get(a)
        _loaded[path] = a.reshape(im.size[1], im.size[0], im.channels)
        bpy.data.images.remove(im)
    return _loaded[path]


def save(path, a, quality):
    h, w, c = a.shape
    full = np.ones((h, w, 4), np.float32)
    full[..., :c] = np.clip(a, 0, 1)
    im = bpy.data.images.new("out", w, h, alpha=c == 4)
    im.alpha_mode = "CHANNEL_PACKED"
    im.pixels.foreach_set(full.ravel())
    im.file_format = "WEBP"
    im.filepath_raw = path
    im.save(filepath=path, quality=quality)
    bpy.data.images.remove(im)


def sample(im, u, v):
    h, w = im.shape[:2]
    x, y = np.clip(u, 0, 1) * w - .5, np.clip(v, 0, 1) * h - .5
    i, j = np.floor(x).astype(int), np.floor(y).astype(int)
    fx, fy = (x - i)[..., None], (y - j)[..., None]
    i0, i1, j0, j1 = np.clip(i, 0, w - 1), np.clip(i + 1, 0, w - 1), np.clip(j, 0, h - 1), np.clip(j + 1, 0, h - 1)
    return (im[j0, i0] * (1 - fx) + im[j0, i1] * fx) * (1 - fy) + (im[j1, i0] * (1 - fx) + im[j1, i1] * fx) * fy


def raster(uv, w, h):
    """The triangle under each texel (-1: none) and its barycentric weights; triangles are handled by the size of their box."""
    p = uv * [w, h] - .5
    lo, hi = np.floor(p.min(1)).astype(int), np.ceil(p.max(1)).astype(int)
    span = (hi - lo).max(1) + 1
    who, bary = np.full((h, w), -1), np.zeros((h, w, 3), np.float32)
    a, b, c = p[:, 0], p[:, 1], p[:, 2]
    area = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
    size = 2
    while True:
        pick = np.nonzero((span <= size) & (span > (size // 2 if size > 2 else 0)) & (np.abs(area) > 1e-9))[0]
        for part in np.array_split(pick, max(1, len(pick) * size * size // 2000000)):
            if not len(part):
                continue
            g = np.arange(size)
            x = lo[part, 0][:, None, None] + g[None, None, :]
            y = lo[part, 1][:, None, None] + g[None, :, None]
            A, B, C, S = (q[part][:, None, None] for q in (a, b, c, area))
            wb = ((x - A[..., 0]) * (C[..., 1] - A[..., 1]) - (C[..., 0] - A[..., 0]) * (y - A[..., 1])) / S
            wc = ((B[..., 0] - A[..., 0]) * (y - A[..., 1]) - (x - A[..., 0]) * (B[..., 1] - A[..., 1])) / S
            wa = 1 - wb - wc
            ok = (wa >= -.01) & (wb >= -.01) & (wc >= -.01) & (x >= 0) & (y >= 0) & (x < w) & (y < h)
            t, j, i = np.nonzero(ok)
            X, Y = x[t, 0, i], y[t, j, 0]
            who[Y, X] = part[t]
            bary[Y, X] = np.stack([wa[ok], wb[ok], wc[ok]], 1)
        if size > span.max():
            return who, bary
        size *= 2


def bleed(a, ok, steps=12):
    """Colours run past the edge of the islands, and the rest takes the mean: no seam once the image is reduced."""
    a, ok = a.copy(), ok.copy()
    mean = a[ok].mean(0)
    for _ in range(steps):
        total, count = np.zeros_like(a), np.zeros(ok.shape)
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (-1, -1), (1, -1), (-1, 1)):
            s = np.roll(ok, (dy, dx), (0, 1))
            total += np.roll(a, (dy, dx), (0, 1)) * s[..., None]
            count += s
        new = ~ok & (count > 0)
        a[new] = total[new] / count[new][:, None]
        ok |= new
    a[~ok] = mean
    return a


def noise(p, seed, octaves=1):
    """Smooth noise in space, mean 0, about -1 to 1. p: (..., 3) in units of the wavelength."""
    out, amp = 0, 1.0
    table = np.random.default_rng(seed).random(4096).astype(np.float32) * 2 - 1
    for o in range(octaves):
        q = p * 2 ** o + 17.3 * o
        i = np.floor(q).astype(np.int64)
        f = q - i
        f = f * f * (3 - 2 * f)
        s = 0
        for dx in (0, 1):
            for dy in (0, 1):
                for dz in (0, 1):
                    k = ((i[..., 0] + dx) * 73856093 ^ (i[..., 1] + dy) * 19349663 ^ (i[..., 2] + dz) * 83492791) & 4095
                    s = s + table[k] * (f[..., 0] if dx else 1 - f[..., 0]) * (f[..., 1] if dy else 1 - f[..., 1]) * (f[..., 2] if dz else 1 - f[..., 2])
        out = out + s * amp
        amp *= .5
    return out


def blur(a, r):
    """Three box blurs, close to a Gaussian of radius r texels."""
    r = max(1, int(r))
    a = a.astype(np.float64)
    for axis in (0, 1):
        for _ in range(3):
            c = np.cumsum(np.concatenate([np.repeat(np.take(a, [0], axis), r + 1, axis), a, np.repeat(np.take(a, [-1], axis), r, axis)], axis), axis)
            n = a.shape[axis]
            a = (np.take(c, np.arange(2 * r + 1, 2 * r + 1 + n), axis) - np.take(c, np.arange(n), axis)) / (2 * r + 1)
    return a


def slopes(height, per_texel):
    """A tangent space normal map (glTF: green up) from a height, both in the same unit."""
    dx = (np.roll(height, -1, 1) - np.roll(height, 1, 1)) / 2 / per_texel
    dy = (np.roll(height, -1, 0) - np.roll(height, 1, 0)) / 2 / per_texel
    n = np.stack([-dx, -dy, np.ones_like(dx)], -1)
    return n / np.linalg.norm(n, axis=-1, keepdims=True) * .5 + .5


def linear(c):
    c = np.asarray(c, np.float64)
    return np.where(c < .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4)


def srgb(c):
    c = np.clip(c, 0, 1)
    return np.where(c < .0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - .055)


def smooth(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def mix(a, b, t):
    return a * (1 - t[..., None]) + np.asarray(b) * t[..., None]


# ------------------------------------------------------------------------------------------------------------- atlas

def charts(part):
    """The number of the texture island of each triangle, and how many there are."""
    ids = np.unique(np.round(part["uv"].reshape(-1, 2) * 16384).astype(np.int64), axis=0, return_inverse=True)[1].reshape(-1, 3)
    k = body.islands(ids, ids.max() + 1)
    return k, k.max() + 1


def pack(sizes, width, height, gap=6):
    """Shelves, tallest first. Returns the corner of each box, or None when they do not fit."""
    order = sorted(range(len(sizes)), key=lambda i: -sizes[i][1])
    at, x, y, shelf = [None] * len(sizes), gap, gap, 0
    for i in order:
        w, h = sizes[i]
        if x + w + gap > width:
            x, y, shelf = gap, y + shelf + gap, 0
        if x + w + gap > width or y + h + gap > height:
            return None
        at[i] = (x, y)
        x, shelf = x + w + gap, max(shelf, h)
    return at


def spread(boxes, width, height):
    """The largest common scale at which the boxes (metres-like units) fit, and their places in texels."""
    lo, hi = 0.0, 1e6
    for _ in range(40):
        m = (lo + hi) / 2
        if pack([(w * m, h * m) for w, h in boxes], width, height):
            lo = m
        else:
            hi = m
    return lo, pack([(w * lo, h * lo) for w, h in boxes], width, height)


# -------------------------------------------------------------------------------------------------------------- skin

HEAD = ((.146, .33, .64, .8125), (0, .17, .83, 1)), ((.64, .80, .87, 1.0), (0, .20, .52, 1))     # MakeHuman's head island (v, then u) and its place: the face gets most of the texels


def lay_skin(parts, size):
    """Gives every part of the skin its place in the atlas (key 'at', like uv)."""
    boxes, jobs = [], []
    share = .665
    for name, part in parts.items():
        k, count = charts(part)
        part["at"] = np.zeros_like(part["uv"])
        for i in range(count):
            f = np.nonzero(k == i)[0]
            uv = part["uv"][f]
            if name == "body" and part["marks"]["lips"][part["tri"][f]].max() > .5:
                x = np.interp(uv[..., 1], *HEAD[0])
                y = 1 - np.interp(uv[..., 0], *HEAD[1])
                part["at"][f] = np.stack([.004 + x * .992, 1 - share + .004 + y * (share - .008)], -1)
                continue
            lo, hi = uv.reshape(-1, 2).min(0), uv.reshape(-1, 2).max(0)
            nails = name in ("body", "hands") and part["marks"]["fingernails"][part["tri"][f]].max() > .5
            scale = {"teeth": .16, "tongue": .1}.get(name, 1.0 if nails else .5)
            boxes.append(tuple((hi - lo) * scale))
            jobs.append((part, f, uv, lo, scale))
    m, corner = spread(boxes, size, int(size * (1 - share)))
    for (part, f, uv, lo, scale), c in zip(jobs, corner):
        part["at"][f] = ((uv - lo) * scale * m + c) / size
    return parts


def bake(part, values, w, h, at="at"):
    """Interpolates what sits on the vertices (n, k) or on the corners (t, 3, k) over the atlas."""
    who, b = raster(part[at], w, h)
    ok = who >= 0
    out = []
    for v in values:
        c = v[who[ok]] if v.ndim == 3 else v[part["tri"][who[ok]]]
        full = np.zeros((h, w, v.shape[-1]), np.float32)
        full[ok] = (c * b[ok][..., None]).sum(1)
        out.append(full)
    return ok, out


def landmarks(b):
    """Points of the face, metres."""
    p, m = b["pos"], b["marks"]
    lips = p[m["lips"] > .5]
    eye = {s: p[m[f"helper-{s}-eye"] > .5] for s in "lr"}
    head = p[(m["body"] > .5) & (p[:, 1] > lips[:, 1].min() - .06)]
    mid = head[np.abs(head[:, 0]) < .012]
    nose = mid[np.argmax(np.where(mid[:, 1] > lips[:, 1].max(), mid[:, 2], -9))]
    chin = mid[(mid[:, 1] < lips[:, 1].min()) & (mid[:, 2] > lips[:, 2].mean() - .03)]
    return {"lips": lips.mean(0), "wide": np.ptp(lips[:, 0]), "eye_l": (eye["l"].max(0) + eye["l"].min(0)) / 2, "eye_r": (eye["r"].max(0) + eye["r"].min(0)) / 2, "ball": np.ptp(eye["l"], 0).max() / 2,
            "nose": nose, "chin": chin[np.argmin(chin[:, 1])], "top": head[np.argmax(head[:, 1])], "ears": p[m["ears"] > .5].mean(0)}


def pressed(P, part):
    """What the image of a strip laid on the skin (the brows) shows at the points P: colour and opacity, 0 beyond 5 mm."""
    from mathutils import Vector
    lo, hi = part["pos"].min(0) - .004, part["pos"].max(0) + .004
    out = np.zeros((len(P), 4))
    bvh = body.tree(part)
    near = np.nonzero(((P > lo) & (P < hi)).all(1))[0]
    uv = np.zeros((len(near), 2))
    ok = np.zeros(len(near), bool)
    for i, k in enumerate(near):
        q, n, f, d = bvh.find_nearest(Vector(P[k]), .005)
        if f is None or abs((Vector(P[k]) - q).normalized().dot(n)) < .8 and d > .0008:
            continue
        a, b, c = part["pos"][part["tri"][f]]
        ab, ac, ap = b - a, c - a, np.array(q) - a
        x, y = np.linalg.solve(np.array([[ab @ ab, ab @ ac], [ab @ ac, ac @ ac]]) + np.eye(2) * 1e-14, [ab @ ap, ac @ ap])
        uv[i], ok[i] = np.array([1 - x - y, x, y]) @ part["uv"][f], True
    im = load(part["image"])
    out[near[ok]] = sum(sample(im, uv[ok, 0] + a, uv[ok, 1] + b) for a in (-.002, 0, .002) for b in (-.002, 0, .002)) / 9
    return out


def skin(parts, lm, look, hair, brows, size, opened):
    """Colour, normals and state of the skin (red: how open to the light, green: rough, blue: how thin over the blood).
    look: the preset's skin; hair(P, line) -> how much short hair colours a point, and its colour; opened: see people_open."""
    from people_open import free
    colour, state, height = np.zeros((size, size, 3), np.float32), np.zeros((size, size, 3), np.float32), np.zeros((size, size), np.float32)
    done, tone = np.zeros((size, size), bool), None
    for name, part in parts.items():
        im = load(part["image"])[..., :3]
        marks = np.stack([part["marks"].get(k, np.zeros(len(part["pos"]))) for k in ("lips", "ears", "line", "fingernails")], 1)
        fold = np.clip(np.linalg.norm(part["morph"].get("blink", 0 * part["pos"]), axis=1, keepdims=True) / .004, 0, 1)
        ok, (uv, P, N, M, fold) = bake(part, [part["uv"], part["pos"], body.normals(part["pos"], part["tri"]), marks, fold], size, size)
        uv, P, N, M, fold = uv[ok], P[ok], N[ok], M[ok], fold[ok][:, 0]
        O = np.maximum(np.clip(opened[ok] / free(N), 0, 1), .8 * fold)          # the lid hides in its fold: closed, it is skin like the rest
        c = sample(im, uv[:, 0], uv[:, 1])
        if name in ("teeth", "tongue"):
            c = np.clip(c, .3, 1) * [.93, .90, .84] if name == "teeth" else c * [.95, .72, .7]
            colour[ok] = srgb(linear(c))
            state[ok] = np.stack([np.maximum(O ** 1.5, .3), 0 * O + .3, 0 * O], 1)          # measured with the mouth closed
            done |= ok
            continue
        lips, ears, line, nails = M.T
        scalp = smooth(-.006, .004, line)
        x, y, z = (P - lm["lips"]).T
        cheek = sum(np.exp(-(((P - (lm["nose"] + [s * .042, -.004, -.03])) / [.026, .024, .04]) ** 2).sum(1)) for s in (-1, 1))
        nose = np.exp(-(((P - (lm["nose"] + [0, .002, -.006])) / [.017, .016, .02]) ** 2).sum(1))
        chin = np.exp(-(((P - lm["chin"] - [0, .012, 0]) / [.03, .02, .03]) ** 2).sum(1))
        brow = np.exp(-(((P - (lm["nose"] + [0, .075, -.03])) / [.05, .03, .05]) ** 2).sum(1))
        under = sum(np.exp(-(((P - (lm[e] + [0, -.016, .006])) / [.016, .008, .02]) ** 2).sum(1)) for e in ("eye_l", "eye_r"))
        lids = sum(np.exp(-(((P - (lm[e] + [0, .006, .008])) / [.018, .009, .02]) ** 2).sum(1)) for e in ("eye_l", "eye_r"))
        hand = smooth(.24, .30, np.abs(P[:, 0]))
        # The source: kept for its detail, moved to this person's own tone; its painted scalp replaced by plain skin.
        lin = linear(c)
        face = (np.abs(x) < .05) & (y > .02) & (y < .09) & (lips < .1) & (scalp < .1) & (z > -.06)
        tone = np.median(lin[face], 0) if face.any() else tone          # the hands take the tone of the face, which comes first
        shaved = smooth(.02, .5, scalp) if look.get("bare", True) else 0 * scalp
        lin = mix(lin, tone * (1 + .05 * noise(P / .03, 5, 2))[:, None], shaved)
        lin = mix(lin, tone * (1 + .05 * noise(P / .03, 5, 2))[:, None], .6 * fold)
        flat = np.zeros((size, size, 4))
        flat[ok] = np.concatenate([lin / tone * (1 - lips[:, None]), 1 - lips[:, None]], 1)
        flat = blur(flat, 26)
        low = flat[..., :3] / np.maximum(flat[..., 3:], 1e-3)          # the light painted in the photograph, mostly taken out
        lin = lin / tone / low[ok] ** .75
        lin = np.clip(lin, look.get("clean", 0), 9) ** look.get("detail", .8) * linear(look["tone"])
        lin = lin * (1 + .05 * noise(P / .035, 1, 3) + .03 * noise(P / .006, 2, 2))[:, None]
        warm = look.get("blood", 1) * (.75 * cheek + 1.0 * nose + .4 * chin + .7 * ears + .25 * lids + .35 * hand * (noise(P / .02, 8, 2) > .1)) * (1 + .5 * noise(P / .012, 9, 2))
        lin = lin * (1 + warm[:, None] * np.array([.16, -.13, -.13]))
        lin = lin * (1 - under[:, None] * look.get("tired", .12) * np.array([.7, 1.0, .8]))
        lin = mix(lin, linear(look["lips"]) * (1 + .12 * noise(P / [.0016, .02, .02], 3))[:, None], np.clip(lips * 1.2 - .1, 0, 1) * look.get("lipstick", .65))
        spots = look.get("freckles", 0)
        if spots:
            f = smooth(.52, .8, noise(P / .0033, 11) + .25 * noise(P / .015, 12)) * np.clip(cheek * 1.3 + nose + .5 * brow + .15, 0, 1)
            lin = lin * (1 - spots * f[:, None] * np.array([.22, .42, .5]))
        if look.get("age", 0):
            f = smooth(.62, .8, noise(P / .008, 13) + .2 * noise(P / .02, 14)) * np.clip(scalp + brow * .5 + hand + .2, 0, 1)
            lin = lin * (1 - look["age"] * f[:, None] * np.array([.18, .3, .36]))
        lin = mix(lin, lin * [1.12, .98, .95] + .03, nails * .5)
        b = pressed(P, brows)
        lin = mix(lin, linear(look["brow"]) * (.5 + 2.2 * b[:, :3].mean(1, keepdims=True)), np.clip(b[:, 3] * look.get("brow_weight", 1.0), 0, .94))
        stubble, ink = hair(P, line)
        lin = mix(lin, linear(ink) * (1 + .25 * noise(P / .0012, 21))[:, None], stubble)
        colour[ok] = srgb(lin)
        # Height, millimetres: the photograph's fine lines, then pores and the lines of the lips.
        g = np.zeros((size, size), np.float32)
        g[ok] = c.mean(1)
        fine = g - blur(np.where(ok, g, g[ok].mean()), 3)
        broad = blur(np.where(ok, g, g[ok].mean()), 1) - blur(np.where(ok, g, g[ok].mean()), 8)
        relief = np.zeros((size, size), np.float32)
        calm = 1 - .8 * np.clip(shaved + lips, 0, 1)
        relief[ok] = (np.clip(fine[ok], -.08, .08) * 3 + np.clip(broad[ok], -.1, .1) * 4.5 * look.get("lines", 1.2)) * calm + (.05 * noise(P / .0014, 31) + .06 * noise(P / .0030, 32) + .10 * noise(P / .011, 35)) * (1 - lips * .8) * look.get("pores", 1) \
            + lips * .18 * noise(P / [.0012, .012, .012], 33) + stubble * .25 * noise(P / .0014, 34) + b[:, 3] * .3
        height[ok] = relief[ok]
        r = .52 + .06 * noise(P / .01, 41, 2) + .07 * noise(P / .0032, 42) - .10 * nose - .07 * brow - .05 * chin - .16 * lips - .05 * lids + .05 * ears + .3 * stubble - .12 * nails + .04 * hand + look.get("dry", 0)
        state[ok] = np.stack([O, np.clip(r, .28, .8), np.clip(.9 * ears + .5 * nose + .5 * lids + .4 * lips + .25 * hand, 0, 1)], 1)
        done |= ok
    colour, state, height = bleed(colour, done), bleed(state, done), bleed(height[..., None], done)[..., 0]
    return colour, slopes(height, .45), state
