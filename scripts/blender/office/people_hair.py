"""Hair and beards: strands grown from the skin in numpy. Each one is a line of points that carries a small painted lock; the
file keeps the lines, and person.js makes a ribbon of each.

The light on hair comes from its normals: they follow the round mass of the hair and of its clumps, not the ribbons, so the
ribbons melt into one volume. One texture holds the locks and the lashes."""
import numpy as np
from mathutils import Vector, kdtree

import people_body as body
from people_skin import linear, load, mix, noise, sample, smooth, srgb

LOCKS = [(i / 8 + .003, (i + 1) / 8 - .003, 0, 1) for i in range(6)] + [(.752 + i / 16, .748 + (i + 1) / 16, .02, .68) for i in range(4)]
DENSE, HALF, THIN, SHORT, WISP = (0, 1), (1, 2, 3), (3, 4), (6, 7, 8), (5, 9)     # where each lock is in the texture (u, u, tip, root): long ones, dense first and wispy last, then tufts of short hair


def unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9)


def knots(n):
    """Where the points of a strand are along it, 0 to 1: closer at the root, where the head is round."""
    return np.linspace(0, 1, n) ** (1.7 if n > 4 else 1.2)


def hairline(part):
    """How far inside the scalp each vertex is, metres (outside: negative). MakeHuman's scalp ends in steps from face to face."""
    m = part["marks"]["scalp"]
    for _ in range(5):
        m = .4 * m + .6 * body.neighbours(part, m, "mean")
    e = np.concatenate([part["tri"][:, [0, 1]], part["tri"][:, [1, 2]], part["tri"][:, [2, 0]]])
    a, b = m[e].T - .5
    e, a, b = e[a * b < 0], a[a * b < 0], b[a * b < 0]
    line = part["pos"][e[:, 0]] + (part["pos"][e[:, 1]] - part["pos"][e[:, 0]]) * (a / (a - b))[:, None]
    kd = kdtree.KDTree(len(line))
    for i, p in enumerate(line):
        kd.insert(p, i)
    kd.balance()
    return np.array([kd.find(p)[2] for p in part["pos"]]) * np.sign(m - .5)


def seeds(part, want, count, rng):
    """Points on the skin where want(P, line) is high, with the normal and the triangle under them."""
    tri = part["tri"]
    mark = part["marks"]["line"][tri]
    p = part["pos"][tri]
    n = body.normals(part["pos"], tri)[tri]
    area = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
    k, b = np.repeat(np.arange(len(tri)), 12), rng.dirichlet([1, 1, 1], len(tri) * 12)
    area = area * (np.bincount(k, want((p[k] * b[..., None]).sum(1), (mark[k] * b).sum(1)) > .01, len(tri)) > 0)            # a parting is narrower than a triangle
    k = rng.choice(len(tri), count * 30, p=area / area.sum())
    b = rng.dirichlet([1, 1, 1], len(k))
    P, N = (p[k] * b[..., None]).sum(1), unit((n[k] * b[..., None]).sum(1))
    chance = want(P, (mark[k] * b).sum(1))
    ok = np.nonzero(rng.random(len(k)) < chance)[0]
    keep, gap = [], np.sqrt(area.sum() / 2 * chance.mean() / count / np.pi) * 1.1
    cell = {}
    for i in ok:                                                # none too close to another: even cover without clumps
        c = tuple((P[i] // gap).astype(int))
        if all(((P[i] - P[j]) ** 2).sum() > gap * gap for a in (-1, 0, 1) for e in (-1, 0, 1) for f in (-1, 0, 1) for j in cell.get((c[0] + a, c[1] + e, c[2] + f), ())):
            keep.append(i)
            cell.setdefault(c, []).append(i)
        if len(keep) == count:
            break
    return P[keep], N[keep], k[keep], b[keep]


def grow(P, N, aim, length, steps, bvh, lift, fall, axis, tip=None, close=False):
    """Strands (count, steps + 1, 3): each step turns towards aim(P, s) and falls, and stays `lift` outside the skin.
    close: on the skull it does not leave the skin much more than that."""
    path = np.zeros((len(P), steps + 1, 3))
    path[:, 0] = P - N * .001
    d = unit(aim(P, N, 0) + N * .35)
    out = np.zeros_like(path)
    out[:, 0] = N
    at = knots(steps + 1)
    for i in range(1, steps + 1):
        s = at[i]
        q = path[:, i - 1] + d * (length * (s - at[i - 1]))[:, None]
        m = np.zeros_like(q)
        for k in range(len(q)):
            c, nn, f, dist = bvh.find_nearest(Vector(q[k]))
            c, nn = np.array(c), np.array(nn)
            side = (q[k] - c) @ nn
            want = lift(s)[k]
            if side < want or (close and q[k][1] > axis[1] and dist > want * 1.6 + .002):
                q[k] = c + nn * min(max(side, want), want * 1.6 + .002)
            m[k] = nn
        path[:, i] = q
        away = unit((q - axis) * [1, .15, 1])
        out[:, i] = unit(m * .5 + away * .7)
        step = unit(q - path[:, i - 1])
        d = unit(step * .62 + aim(q, m, s) * .38 + np.array([0, -1., 0]) * fall(s)[:, None] + (tip(q, m, s) if tip else 0))
    for _ in range(2 if steps > 4 else 0):                      # few points per strand: no corner where it leaves the parting
        path[:, 1:-1] = path[:, 1:-1] * .5 + (path[:, :-2] + path[:, 2:]) * .25
    return path, out


def clumped(path, out, size, pull, rng, bulge=.6, apart=0):
    """Strands join the nearest guide on their way, and the light turns round each clump. apart: keeps the sides of a parting apart."""
    s = knots(path.shape[1])
    root = path[:, 0] + np.stack([apart * np.ones(len(path)), *np.zeros((2, len(path)))], 1)
    guides = []
    for i in rng.permutation(len(root)):
        if not guides or (((root[guides] - root[i]) ** 2).sum(1) > size * size).all():
            guides.append(i)
    near = np.array(guides)[((root[:, None] - root[guides][None]) ** 2).sum(-1).argmin(1)]
    much = (pull * rng.uniform(.5, 1.2, len(root)))[:, None] * smooth(.05, .9, s)[None]
    to = path[near] + (path[:, :1] - path[near][:, :1]) * .35
    path = path + (to - path) * np.clip(much, 0, 1)[..., None]
    side = (path - path[near]) / size
    return path, unit(out + side * bulge * smooth(0, .5, s)[None, :, None])


def wavy(path, root, much, long, seed):
    """Each strand leaves the others a little, as its neighbours do."""
    s = knots(path.shape[1])
    q = root[:, None] / .02 + s[None, :, None] * [0, long, 0]
    return path + np.stack([noise(q, seed + k) for k in range(3)], -1) * much * smooth(0, .4, s)[None, :, None]


def curls(path, out, radius, turns, phase):
    """Winds a strand: a loose helix, wider away from the root."""
    s = knots(path.shape[1])
    d = unit(np.gradient(path, axis=1))
    a = unit(np.cross(d, out))
    b = np.cross(d, a)
    w = phase[:, None] + s[None] * turns[:, None] * 2 * np.pi
    r = radius[:, None] * smooth(0, .15, s)[None]
    return path + a * (np.cos(w) * r)[..., None] + b * (np.sin(w) * r)[..., None], unit(out * .8 + a * np.cos(w)[..., None] + b * np.sin(w)[..., None])


def strands(path, out, width, column, tint, rng, **more):
    """A group of one number of points: what the file keeps of it. tint: -1 dark and grey to 1 pale and warm."""
    return {"path": path, "out": out, "width": np.broadcast_to(width, len(path)) * rng.uniform(.75, 1.2, len(path)), "column": rng.choice(column, len(path)), "tint": np.clip(tint + rng.normal(0, .15, len(path)), -1, 1), **more}


def ribbons(g):
    """The triangles of a group, two vertices per point, as person.js draws them: for the shade they give."""
    path, out = g["path"], g["out"]
    n, m = path.shape[:2]
    s = knots(m)
    side = unit(np.cross(out, unit(np.gradient(path, axis=1))))
    half = g["width"][:, None] / 2 * ((smooth(-.04, .16, s) if m > 4 else smooth(-.15, .12, s)) * (1 - .5 * smooth(.55, 1, s)))[None]
    pos = np.stack([path - side * half[..., None], path + side * half[..., None]], 2).reshape(-1, 3)
    i = (np.arange(n)[:, None] * m + np.arange(m - 1)[None]).ravel() * 2
    tri = np.concatenate([np.stack([i, i + 1, i + 3], 1), np.stack([i, i + 3, i + 2], 1)])
    c = np.cross(pos[tri[:, 1]] - pos[tri[:, 0]], pos[tri[:, 2]] - pos[tri[:, 0]])
    back = (c * np.repeat(out.reshape(-1, 3), 2, 0)[tri[:, 0]]).sum(1) < 0
    tri[back] = tri[back][:, ::-1]
    return {"pos": pos, "tri": tri}


# ------------------------------------------------------------------------------------------------------------ styles

def frame(lm):
    ear = lm["ears"]
    return {"mid": np.array([0, ear[1] + .045, ear[2] + .005]), "ear": np.array([abs(lm["ear"][0]), lm["ear"][1], lm["ear"][2]]), "top": lm["top"][1], "brow": lm["eye_l"][1] + .025, "chin": lm["chin"][1], "eye": lm["eye_l"][1]}


def layers(style, part, lm, clothes, nbones, bone, rng):
    """The strands of a style, meshes of its own if it has some, and how much short hair colours the skin at a point."""
    f = frame(lm)
    mid = f["mid"]
    worn = body.tree(body.merge([part, *clothes]))
    bare = body.tree(part)
    out, shells = [], []
    side = style.get("part", .022)
    kind = style["kind"]

    def comb(back, down, spread=1.0, rise=0):
        """Away from the parting in front, round the crown behind. rise: how much the hair over the forehead first goes up and back."""
        def aim(P, N, s):
            q = P - mid
            front = smooth(-.02, .06, q[:, 2])
            off = smooth(0, .03, np.abs(q[:, 0] - side))
            away = np.sign(q[:, 0] - side) * (.6 + .4 * off)
            v = np.stack([away * spread, np.full(len(P), -down), -back * front], 1)
            round_ = np.stack([q[:, 0] * 14, np.full(len(P), -1.0), q[:, 2] * 14 + .3], 1)
            v = mix(round_, v, front)
            if rise:
                v = v + rise * (front * off * smooth(.25, .0, np.full(len(P), s)))[:, None] * [0, .5, -1.0]
            v = v - N * (v * N).sum(1, keepdims=True)
            return unit(v)
        return aim

    def scalp(P, line):                                         # thinner towards its edge, which is not a line
        return smooth(-.003, .010, line + .003 * noise(P / .007, 71))

    def inner(P, line):                                         # loose ones do not hang over the forehead
        return scalp(P, line) * (1 - smooth(-.01, .04, P[:, 2] - mid[2]) * smooth(.06, .03, line))

    def paint(P, line):
        return .94 * smooth(-.006, .010, line + .0015 * noise(P / .002, 3) + .0025 * noise(P / .012, 4))
    if kind == "bob":
        for deep, count, w, lift0, col, want in ((.8, 60, .030, .002, DENSE, inner), (.9, 110, .028, .004, DENSE, inner), (.5, 380, .014, .006, HALF, scalp), (.05, 560, .0105, .008, HALF, scalp), (.1, 220, .0065, .007, HALF, lambda q, m: (m > 0) * (np.abs(q[:, 0] - side) < .0035) * (q[:, 2] > mid[2] - .05)),
                                                 (0, 170, .007, .0095, THIN, inner), (0, 50, .005, .012, WISP, inner)):
            P, N, _, _ = seeds(part, want, count, rng)
            end = style["end"] + f["chin"] + rng.normal(0, .005 + .006 * (w < .009), len(P)) + .018 * smooth(.02, -.07, P[:, 2] - mid[2]) + deep * .012
            length = np.full(len(P), .055) if deep == .8 else np.clip((P[:, 1] - end) * 1.02 + .55 * np.maximum(0, .075 - np.abs(P[:, 0] - side)) * smooth(mid[1], f["top"], P[:, 1]) + .01, .03, .40)
            path, o = grow(P, N, comb(style.get('back', .12), style.get('down', .15), 1, style.get('rise', .32)), length, 7, worn, lambda s: np.full(len(P), lift0 * smooth(0, .25, s) + (.006 if w > .009 else .002) * np.sin(np.pi * min(1, s * 1.1))), lambda s: np.full(len(P), .10 + 1.3 * s),
                           mid, lambda q, m, s: -unit((q - mid) * [1, 0, 1]) * (.30 * float(smooth(.35, .6, np.array(s))) + .9 * float(smooth(.8, 1, np.array(s)))), True)
            if deep < .8:
                path, o = clumped(path, o, .018, .32, rng, .5, np.sign(P[:, 0] - side))
                path = wavy(path, P, .0015 if w > .006 else .004, 1.5, 81)
            out.append(strands(path, o, w, col, .25 * noise(P / .02, 82), rng))
    if kind == "curls":                                         # ringlets in the round over a dark base
        for deep, count, w, lift0, steps, radius, col in ((.8, 80, .032, .003, 5, 0, DENSE), (.8, 90, .030, .008, 7, 0, DENSE), (.3, 380, .0125, .014, 9, .005, HALF), (0, 520, .0105, .020, 9, .007, HALF), (0, 90, .007, .022, 9, .009, WISP)):
            P, N, _, _ = seeds(part, inner if deep == .8 else scalp, count, rng)
            end = style["end"] + f["chin"] + rng.normal(0, .014, len(P)) + .03 * smooth(.02, -.07, P[:, 2] - mid[2]) + deep * .02
            length = (np.full(len(P), .08) if steps == 5 else np.clip((P[:, 1] - end) * .98 + .02, .06, .36)) * rng.uniform(.8, 1.04, len(P))
            puff = lift0 + rng.uniform(0, .008, len(P)) * (deep < .7)
            path, o = grow(P, N, comb(.15, .15, 1, .4), length, steps, worn, lambda s: puff * float(smooth(0, .22, np.array(s))) + .012 * np.sin(np.pi * min(1, s)) * (deep < .7), lambda s: np.full(len(P), .08 + .9 * s) * 7 / steps, mid, None, True)
            if radius:
                path, o = clumped(path, o, .022, .35, rng, .4, np.sign(P[:, 0] - side))
                path = wavy(path, P, .005, 2, 83)
                path, o = curls(path, o, radius * rng.uniform(.7, 1.25, len(P)), length * rng.uniform(5, 8, len(P)), rng.uniform(0, 6.28, len(P)))
            out.append(strands(path, o, w, col, .3 * noise(P / .02, 82), rng))
    if kind in ("short", "crown"):
        def density(q, line):
            r = scalp(q, line)
            if kind == "crown":                                 # bald on top: a ring from ear to ear, thinning upwards
                high = f["ear"][1] + .045 - .012 * smooth(.0, .06, q[:, 2] - mid[2]) + .004 * noise(q / .012, 72)
                return r * smooth(high + .020, high - .016, q[:, 1])
            gone = style.get("temples", 0) * smooth(.02, .05, np.abs(q[:, 0])) * smooth(.045, .085, q[:, 2] - mid[2] + .004 * noise(q / .01, 73))
            return r * (1 - np.clip(gone, 0, 1))
        for deep, count, w, lift0, col in ((.7, style["count"][0], .0075, .001, SHORT[:1]), (.25, style["count"][1], .0052, .003, SHORT), (0, style["count"][2], .0042, .005, SHORT[1:]), (0, style["count"][2] // 5, .004, .007, WISP)):
            P, N, _, _ = seeds(part, density, count, rng)
            up = smooth(f["ear"][1] + .03, f["top"] - .01, P[:, 1])
            length = (style["side"] + (style["top"] - style["side"]) * up) * rng.uniform(.75, 1.15, len(P)) * (.55 + .45 * density(P, np.full(len(P), .02)))
            stand = style.get("stand", .5)
            aim0 = comb(style.get("back", .9), .15, style.get("spread", .8))
            path, o = grow(P, N, lambda q, m, s: unit(aim0(q, m, s) + m * stand * (1 - s) * .9), length, style.get("steps", 3), bare, lambda s: lift0 * float(smooth(0, .5, np.array(s))) + up * style.get("puff", .004) * s, lambda s: .10 + .25 * s * (1 - up), mid)
            path, o = clumped(path, o, style.get("clump", .009), .55, rng, .8)
            out.append(strands(wavy(path, P, .0016, 1, 84), o, w, col, .35 * noise(P / .012, 82), rng))

        def paint(P, line):
            return density(P, line + .004) * style.get("paint", .75) * (1 + .12 * noise(P / .002, 74))
    elif kind == "coils":
        cap = body.take(part, (part["marks"]["line"][part["tri"]] > -.004).all(1))
        n = body.normals(part["pos"], part["tri"])[cap["used"]]
        q = cap["pos"] - mid
        edge = smooth(-.002, .022, cap["marks"]["line"])
        count = style.get("shells", 9)
        for i in range(1, count + 1):
            h = i / count
            p = cap["pos"] + unit(n * .6 + unit(q) * .4) * (style["thick"] * h * (.12 + .88 * edge))[:, None]
            a, r = np.arctan2(q[:, 0], q[:, 2]), np.arccos(np.clip(unit(q)[:, 1], -1, 1)) / 2.6
            uv = np.stack([.31 + .305 * r * np.sin(a), .5 + .49 * r * np.cos(a)], 1)
            shells.append({"pos": p, "tri": cap["tri"], "uv": uv[cap["tri"]], "w": cap["w"] * 0 + np.eye(nbones)[bone], "nrm": unit(unit(q) * .75 + n * .4), "high": np.full(len(p), h), "alpha": np.clip((1.3 - .8 * h) * (.35 + .65 * edge), 0, 1), "morph": {}, "marks": {}})
        for count, stand, w, wide in (style["count"][0], 1.0, .013, 1.0), (style["count"][1], 1.12, .010, 1.6):
            P, N, _, _ = seeds(part, scalp, count, rng)
            o = unit(N * .6 + unit(P - mid) * .4)
            lean = unit(o + rng.normal(0, .35 * wide, o.shape))
            long = style["thick"] * stand * rng.uniform(.75, 1.15, len(P)) * (.25 + .75 * smooth(0, .02, (P - lm["top"])[:, 2] * 0 + .02))
            path = P[:, None] + lean[:, None] * (np.array([0, .55, 1.0])[None] * long[:, None])[..., None]
            out.append(strands(path, np.repeat(unit(P - mid)[:, None] * .8 + N[:, None] * .3, 3, 1), w, SHORT, .3 * noise(P / .02, 82), rng))
    beard = style.get("beard")
    if beard:
        def jaw(P, line=None):
            q = P - lm["lips"]
            ang = np.degrees(np.arctan2(np.abs(P[:, 0]), P[:, 2] - mid[2] + .01))
            rough = .003 * noise(P / .006, 75) + .002 * noise(P / .0025, 76)
            line = lm["lips"][1] + beard.get("cheek", .004) + (f["ear"][1] - .008 - lm["lips"][1]) * smooth(30, 78, ang)
            low = lm["chin"][1] - .022 + (f["ear"][1] - .045 - lm["chin"][1]) * smooth(20, 85, ang)
            r = smooth(line + .006, line - .010, P[:, 1] + rough) * smooth(low - .012, low + .012, P[:, 1] + rough) * smooth(98, 84, ang)
            below = np.exp(-((q / [.016, .0060, .05]) ** 2).sum(1)) * (q[:, 1] < 0)          # the lips and the bare spot under them
            lips = smooth(lm["wide"] * .56, lm["wide"] * .48, np.abs(q[:, 0])) * smooth(-.0115, -.0085, q[:, 1]) * smooth(.010, .007, q[:, 1])
            r = r * (1 - np.clip(lips + .5 * below, 0, 1))
            nose = lm["nose"][1] - .011
            tache = smooth(lm["lips"][1] + .0055, lm["lips"][1] + .0085, P[:, 1] + .12 * np.clip(np.abs(q[:, 0]) - .014, 0, 1) + .4 * rough) * smooth(nose + .004, nose - .003, P[:, 1]) * smooth(lm["wide"] * .76, lm["wide"] * .58, np.abs(q[:, 0])) * (P[:, 2] > lm["lips"][2] - .03)
            return np.clip(np.maximum(r, tache), 0, 1)
        for count, w, lift0, col in ((int(beard["count"] * .45), .0062, .001, SHORT[:1]), (int(beard["count"] * .45), .0045, .004, SHORT[1:]), (int(beard["count"] * .10), .004, .006, WISP)):
            P, N, t, b = seeds(part, jaw, count, rng)
            keep = ((N[:, 1] > -.5) | (P[:, 1] < lm["lips"][1]))                              # none hangs from the nose itself
            P, N, t, b = P[keep], N[keep], t[keep], b[keep]
            q = P - lm["lips"]
            over = (q[:, 1] > .003) & (np.abs(q[:, 0]) < lm["wide"] * .8)
            low = smooth(.0, -.045, q[:, 1]) * smooth(.075, .03, np.abs(P[:, 0]))
            length = (beard["short"] + (beard["long"] - beard["short"]) * low) * rng.uniform(.7, 1.2, len(P)) * (.6 + .4 * jaw(P))
            length = np.where(over, np.minimum(length, beard.get("tache", .013)), length)
            aim = lambda p, m, s: unit(np.where(over[:, None], np.stack([np.sign(p[:, 0]) * (.5 + 25 * np.abs(p[:, 0])), np.full(len(p), -.75), np.full(len(p), .1)], 1), np.stack([p[:, 0] * (4 if s < .5 else -6), np.full(len(p), -1.0), np.full(len(p), .18)], 1)) + m * beard.get("stand", .3) * (1 - s))      # noqa: E731
            path, o = grow(P, N, aim, length, 2, bare, lambda s: np.full(len(P), .0006 + beard.get("lift", .003) * s * (lift0 / .004)), lambda s: np.full(len(P), .3), mid - [0, .05, 0])
            path, o = clumped(path, unit(o + N[:, None] * .8), .007, beard.get("pull", .5), rng, .35)
            out.append(strands(wavy(path, P, .0014, 1, 85), o, w, col, beard.get("tint", 0) + .35 * noise(P / .012, 86), rng, tri=t, bary=b))
        scalp_paint = paint

        def paint(P, line):
            return np.maximum(scalp_paint(P, line), jaw(P) * beard.get("paint", .7) * (1 + .12 * noise(P / .002, 74)))
    return out, shells, paint


def packed(groups, open_, part, nbones, bone, names, depth=1):
    """The lines as vertices: colour = light left there, tint, width (of the widest), lock. depth: how dark the depth of
    the hair is; light goes through white hair."""
    most = max(g["width"].max() for g in groups)
    pos, nrm, col, morph, table, at = [], [], [], {k: [] for k in names}, [], 0
    for g in groups:
        n, m = g["path"].shape[:2]
        order = np.lexsort(np.round(g["path"][:, 0] / .02).T)                                 # neighbours together: the file deflates better
        light = open_[at:at + n * m * 2].reshape(n, m, 2).mean(2)[order]
        at += n * m * 2
        pos.append(g["path"][order].reshape(-1, 3))
        nrm.append(unit(g["out"])[order].reshape(-1, 3))
        col.append(np.stack([light ** depth, *(np.repeat(v[order][:, None], m, 1) for v in (g["tint"] * .5 + .5, g["width"] / most, g["column"] / 15))], -1).reshape(-1, 4))
        table.append([n, m])
        for k in names:
            d = (part["morph"][k][part["tri"][g["tri"]]] * g["bary"][..., None]).sum(1)[order] if "tri" in g else np.zeros((n, 3))
            morph[k].append(np.repeat(d, m, 0))
    pos = np.concatenate(pos)
    w = np.zeros((len(pos), nbones))
    w[:, bone] = 1
    return {"pos": pos, "nrm": np.concatenate(nrm), "color": np.concatenate(col), "w": w, "morph": {k: np.concatenate(v) for k, v in morph.items()}, "strands": table, "wide": float(most), "locks": LOCKS}


# ----------------------------------------------------------------------------------------------------------- texture

def lock(rng, h, w, count, spread, ends, solid, short=False, coil=0, wave=0):
    """Tone and opacity of one lock, tip at the bottom: strands painted one over the other. coil: each strand winds by itself, texels; wave: all wind
    together, that many times."""
    y, x = np.arange(h) / h, np.arange(w) + .5
    tone, cover = np.zeros((h, w)), np.zeros((h, w))
    band = np.interp(x, np.linspace(0, w, 7), rng.uniform(-1, 1, 7)) * .26                                  # tresses within the lock
    for _ in range(count):
        at = np.clip(rng.normal(.5, spread) if spread else rng.uniform(.03, .97), .06, .94)
        bend = rng.normal(0, 1.2) * np.sin(y * rng.uniform(2, 6) + rng.uniform(0, 6)) + rng.normal(0, .05 * w) * (1 - y) ** 2
        if coil:
            bend = bend + coil * np.sin(y * rng.uniform(26, 40) + rng.uniform(0, 6)) * (.5 + .5 * smooth(1, .5, y))
        turn = 2 * np.pi * wave * (1 - y) ** 1.1 + rng.normal(0, .35)
        if wave:
            bend, at = bend + np.sin(turn) * w * rng.uniform(.17, .25) * smooth(1, .8, y), .5 + (at - .5) * .5
        line = ((at - .5) * (.8 if short else 1) + .5) * w + bend + (at - .5) * w * (.18 if short else -.2) * (1 - y) ** 2
        thick = rng.uniform(.35, 1.0) * (.55 + .45 * smooth(0, .4, y))
        tip = rng.beta(1.3, 2.2) * ends * 2
        a = np.clip(thick[:, None] + .5 - np.abs(x[None] - line[:, None]), 0, 1) * smooth(tip, tip + (.22 if short else .10), y)[:, None]
        if short:
            a = a * smooth(1, .88, y + rng.uniform(0, .10))[:, None]
        g = np.clip(rng.normal(.5, .20) + band[int(np.clip(at * w, 0, w - 1))] + (.32 * np.cos(turn) if wave else 0), 0, 1) * np.ones(h)
        tone, cover = tone * (1 - a) + g[:, None] * a, 1 - (1 - cover) * (1 - a)
    inside = smooth(0, .20, x / w) * smooth(1, .80, x / w) * smooth(ends * .8, ends * 2.0, y)[:, None]          # filled inside, so that a lock keeps its body when the image is reduced
    return np.where(cover > .02, tone * cover + .30 * (1 - cover), .30), np.maximum(cover, inside * solid)


def picture(style, lashes, size=512, seed=5):
    """Colour and opacity of the locks, of the lashes (top right) and, for a short afro, of its coils."""
    rng = np.random.default_rng(seed)
    dark, pale = linear(np.array(style["dark"])), linear(np.array(style["pale"]))
    out = np.zeros((size, size, 4), np.float32)
    coils = style["kind"] == "coils"
    if coils:
        v, u = np.mgrid[0:size, 0:size * 5 // 8] / size
        P = np.stack([u * 150, v * 94, 0 * u], -1)                  # as round on the head as in space: see the shells
        c = np.clip(.46 + .62 * noise(P, 7) + .34 * noise(P * 1.9, 8) + .2 * noise(P * .23, 9), 0, 1)
        out[:, :size * 5 // 8, :3] = srgb(dark + (pale - dark) * (c ** 1.3)[..., None])
        out[:, :size * 5 // 8, 3] = c
    for i, (u0, u1, v0, v1) in enumerate(LOCKS):
        a, b, c, d = (int(round(q * size)) for q in (u0, u1, v0, v1))
        short = i > 5
        if coils and not short:
            continue
        tone, cover = lock(rng, d - c, b - a, *([(13, .27, .30, 0), (9, .28, .34, 0), (6, .28, .38, 0), (3, .24, .42, 0)][i - 6] if short else [(150, 0, .10, .98), (120, 0, .16, .8), (70, .25, .24, .15), (46, .24, .32, 0), (24, .22, .4, 0), (7, .2, .5, 0)][i]), short, 2.6 if coils else 0, rng.uniform(7, 9) if style["kind"] == "curls" and not short else 0)
        y = np.arange(d - c) / (d - c)
        lin = (dark + (pale - dark) * tone[..., None]) * (1 - .4 * smooth(.6, 1, y) * style.get("roots", .5))[:, None, None]
        out[c:d, a:b, :3], out[c:d, a:b, 3] = srgb(lin), np.clip(cover * 1.1, 0, 1)
    im, flat = load(lashes["image"]), lashes["uv"].reshape(-1, 2)
    lo, hi = flat.min(0), flat.max(0)
    x0, x1, y0, y1 = .756, .996, .74, .99
    lashes["at"] = np.array([x0, y0]) + (lashes["uv"] - lo) / (hi - lo) * [x1 - x0, y1 - y0]
    j, i = np.mgrid[int(y0 * size) - 2:int(y1 * size) + 2, int(x0 * size) - 1:int(x1 * size) + 1]
    got = sum(sample(im, lo[0] + ((i + a) / size - x0) / (x1 - x0) * (hi[0] - lo[0]), lo[1] + ((j + b) / size - y0) / (y1 - y0) * (hi[1] - lo[1])) for a in (.17, .5, .83) for b in (.17, .5, .83)) / 9
    out[j, i, :3] = style.get("lash", (.09, .06, .05))
    out[j, i, 3] = np.clip(got[..., 3] * style.get("lashes", .8), 0, 1)
    out[..., 3] = np.round(out[..., 3] * 15) / 15                  # few steps of opacity: WebP keeps opacity without loss
    solid = out[..., 3:] > .12
    return np.concatenate([np.where(solid, out[..., :3], srgb(dark * .6 + pale * .4)), out[..., 3:]], -1)
