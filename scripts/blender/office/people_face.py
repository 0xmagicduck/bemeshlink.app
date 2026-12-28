"""Eyes and glasses, modelled here: MakeHuman's eye hides its iris behind a transparent shell, and its glasses are opaque."""
import numpy as np

from people_skin import linear, load, mix, noise, smooth, srgb

LIMBUS = 29.0                                                   # degrees from the axis to the rim of the iris: 11.8 mm on a 24 mm eye
RINGS = np.array([0, 5, 10, 14, 18, 22, 26, LIMBUS, 33, 40, 50, 62, 76, 92])
SECTORS = 22
TURN = {"look_l": (24, 0), "look_r": (-24, 0), "look_u": (0, 18), "look_d": (0, -20)}      # what the ARKit units do to the lids


def turned(p, yaw, pitch):
    a, b = np.radians(yaw), np.radians(-pitch)
    y, z = p[:, 1] * np.cos(b) - p[:, 2] * np.sin(b), p[:, 1] * np.sin(b) + p[:, 2] * np.cos(b)
    return np.stack([p[:, 0] * np.cos(a) + z * np.sin(a), y, -p[:, 0] * np.sin(a) + z * np.cos(a)], 1)


def tube(path, side, up, closed, wide, deep):
    """A flat tube along a path. side, up: the axes of its section at each point; the corners of the section are rounded."""
    n = len(path)
    ring = [(.5, .3), (.3, .5), (-.3, .5), (-.5, .3), (-.5, -.3), (-.3, -.5), (.3, -.5), (.5, -.3)]
    m = len(ring)
    pos = np.concatenate([path[i] + np.array([side[i] * x * wide[i] + up[i] * y * deep[i] for x, y in ring]) for i in range(n)])
    tri = []
    for i in range(n if closed else n - 1):
        j = (i + 1) % n
        for k in range(m):
            q = (k + 1) % m
            tri += [(i * m + k, j * m + k, j * m + q), (i * m + k, j * m + q, i * m + q)]
    if not closed:
        for k in range(1, m - 1):
            tri += [(0, k + 1, k), ((n - 1) * m, (n - 1) * m + k, (n - 1) * m + k + 1)]
    tri = np.array(tri)
    c = pos[tri]
    volume = (np.cross(c[:, 0], c[:, 1]) * c[:, 2]).sum() if closed else 1
    return pos, tri if volume > 0 else tri[:, ::-1]


def eyes(lm, look, nbones, head):
    """Both eyes, one texture square: the iris looks along +z, the look morphs turn the ball."""
    pos, tri, uv = [], [], []
    t = np.radians(RINGS)
    bulge = 1 + .05 * np.clip(1 - (RINGS / LIMBUS) ** 2, 0, 1)
    for i, e in enumerate(("eye_l", "eye_r")):
        a = np.linspace(0, 2 * np.pi, SECTORS, endpoint=False)
        ball = np.concatenate([[[0, 0, bulge[0]]]] + [np.stack([np.cos(a) * np.sin(x), np.sin(a) * np.sin(x), np.full(SECTORS, np.cos(x))], 1) * b for x, b in zip(t[1:], bulge[1:])])
        flat = np.concatenate([[[0, 0]]] + [np.stack([np.cos(a), np.sin(a)], 1) * x / RINGS[-1] for x in RINGS[1:]])
        f = [(0, 1 + k, 1 + (k + 1) % SECTORS) for k in range(SECTORS)]
        for r in range(len(RINGS) - 2):
            for k in range(SECTORS):
                p, q = 1 + r * SECTORS + k, 1 + r * SECTORS + (k + 1) % SECTORS
                f += [(p, p + SECTORS, q + SECTORS), (p, q + SECTORS, q)]
        f = np.array(f) + i * len(ball)
        pos.append(ball * lm["ball"])
        tri.append(f)
        uv.append(flat * .485 + .5)
    flat = np.concatenate(uv)
    tri = np.concatenate(tri)
    lean = look.get("squint", 0)
    centre = np.concatenate([np.repeat(lm[e][None], len(p), 0) for e, p in zip(("eye_l", "eye_r"), pos)])
    ball = np.concatenate(pos)
    ball = turned(ball, 0, -1.5)
    ball = np.concatenate([turned(ball[:len(pos[0])], -1.2 + lean, 0), turned(ball[len(pos[0]):], 1.2 + lean, 0)])        # both on something 1.5 m away
    w = np.zeros((len(ball), nbones))
    w[:, head] = 1
    morph = {k: (turned(ball, *TURN[k]) - ball) if k in TURN else np.zeros_like(ball) for k in ("blink", "smile", "frown", "jaw", "look_l", "look_r", "look_u", "look_d")}
    return {"pos": ball + centre, "tri": tri, "uv": flat[tri] * [.75, 1], "w": w, "morph": morph, "marks": {}}


def eye_image(look, size=256):
    """The left three quarters hold the eye, the right quarter the frame of the glasses."""
    out = np.zeros((size, size, 3), np.float32)
    src = load(look["iris_image"])[..., :3]
    v, u = np.mgrid[0:size, 0:size] / size + .5 / size
    x, y = (u / .75 - .5) / .485, (v - .5) / .485
    r, a = np.hypot(x, y) * RINGS[-1], np.arctan2(y, x)                # degrees from the axis
    k = r / LIMBUS
    pupil = look.get("pupil", .34)
    ring = np.where(k < pupil, k / pupil * .30, .30 + (k - pupil) / (1 - pupil) * .70)                  # their pupil is .30 of the iris
    h, w = src.shape[:2]
    from people_skin import sample
    iris = linear(sample(src, .3065 + np.cos(a) * ring * .108, 1 - .7135 + np.sin(a) * ring * .108))
    grey = iris.mean(-1, keepdims=True)
    iris = (grey + (iris - grey) * look.get("iris_colour", .55)) * look.get("iris_light", 1)
    iris = iris * (.55 + .75 * smooth(-.6, .9, -np.sin(a) * k))[..., None]                              # lit from above: the lower half glows
    iris = iris * (1 - .75 * smooth(.80, 1.0, k))[..., None]
    P = np.stack([x, y, 0 * x], -1)
    white = linear(np.array([.76, .715, .685])) * (1 + .05 * noise(P * 6, 2, 2))[..., None]
    white = white * (1 - np.clip(np.abs(x) - .30, 0, 1)[..., None] * np.array([.35, .75, .8]))
    vein = np.clip(1 - np.abs(noise(P * [5, 11, 1], 4, 2)) / .07, 0, 1) * smooth(.38, .75, np.abs(x)) * .22
    white = white * (1 - vein[..., None] * np.array([.1, .8, .8]))
    out = mix(iris, white, smooth(.96, 1.10, k))
    out = out * (1 - .5 * smooth(.02, .36, y) - .2 * smooth(.2, .5, -y))[..., None]                    # the shade of the lids
    out[k < pupil * .97] *= .15
    spark = np.exp(-(((x + .135) / .042) ** 2 + ((y - .115) / .055) ** 2) ** 2) + .35 * np.exp(-(((x - .12) / .05) ** 2 + ((y + .14) / .035) ** 2))
    out = out + np.clip(spark, 0, 1)[..., None] * look.get("spark", .12)                                # a window in the eye, whatever the light of the scene
    frame = linear(np.array(look.get("frame", (.1, .1, .1)))) * (1 + .5 * noise(np.stack([u * 18, v * 9, 0 * u], -1), 6, 3) * look.get("shell", 0))[..., None]
    out = np.where((u > .755)[..., None], frame, out)
    out = np.where(((u > .755) & (v > .95))[..., None], linear(np.array([.86, .84, .80])), out)              # pearls
    return srgb(out)


def glasses(lm, g, ear, nbones, head):
    """Frame (in the material of the eyes) and lenses. g: wide, high, round (exponent of the outline), rim, bridge."""
    pos, tri, lens, ltri = [], [], [], []
    n = 30
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    k = 2 / g["round"]
    front = max(lm["eye_l"][2] + lm["ball"] + .0115, lm["nose"][2] - g.get("back", .021))
    count = lcount = 0

    def add(p, t):
        nonlocal count
        pos.append(p)
        tri.append(t + count)
        count += len(p)
    for s, e in ((1, "eye_l"), (-1, "eye_r")):
        x = np.sign(np.cos(a)) * np.abs(np.cos(a)) ** k * g["wide"] / 2
        y = np.sign(np.sin(a)) * np.abs(np.sin(a)) ** k * g["high"] / 2
        y = y + g.get("cat", 0) * np.clip(x / g["wide"] * 2, 0, 1) * np.clip(y / g["high"] * 2 + .3, 0, 1)
        x = x * (1 + .06 * y / g["high"] * 2)
        c = np.array([s * (abs(lm[e][0]) + g.get("apart", .001)), lm[e][1] - .0025, front])
        wrap = -np.clip(x / g["wide"] + .5, 0, 1) ** 2 * .0055
        path = c + np.stack([s * x, y, wrap + y * -.10], 1)
        d = np.roll(path, -1, 0) - np.roll(path, 1, 0)
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        out = np.cross(d, [0, 0, 1.])
        out /= np.linalg.norm(out, axis=1, keepdims=True)
        top = np.clip(y / g["high"] + .5, 0, 1)
        add(*tube(path, out, np.repeat([[0, 0, 1.]], n, 0), True, g["rim"] * (.75 + .6 * top), np.full(n, g.get("deep", .0032))))
        rings = [path.mean(0) + [0, 0, .0016], *(path.mean(0) + (path - path.mean(0)) * r + [0, 0, .0016 * (1 - r * r)] for r in (.55, .985))]
        lens.append(np.concatenate([rings[0][None], rings[1], rings[2]]))
        f = [(0, 1 + i, 1 + (i + 1) % n) for i in range(n)] + [q for i in range(n) for q in ((1 + i, 1 + n + i, 1 + n + (i + 1) % n), (1 + i, 1 + n + (i + 1) % n, 1 + (i + 1) % n))]
        f = np.array(f)
        ltri.append((f if s > 0 else f[:, ::-1]) + lcount)
        lcount += len(lens[-1])
        i = int(np.argmax(np.where(np.abs(y - g["high"] * .22) < g["high"] * .16, x, -9)))                  # the temple starts here
        hinge = path[i] + [s * g["rim"] * .5, 0, -.002]
        top = np.array([s * (abs(ear[0]) + .002), ear[1] + .012, ear[2] + .012])
        bend = [hinge, hinge + [s * .003, 0, -.010], hinge * .6 + top * .4 + [s * .004, 0, 0], top, top + [-s * .001, -.012, -.022], top + [-s * .003, -.030, -.032]]
        bend = np.array(bend)
        d = np.gradient(bend, axis=0)
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        up = np.repeat([[s * 1., 0, 0]], len(bend), 0)
        side = np.cross(up, d)
        side /= np.linalg.norm(side, axis=1, keepdims=True)
        add(*tube(bend, side, up, False, np.array([1.5, 1.3, 1, 1, .9, .5]) * g.get("arm", .004), np.full(len(bend), .0021)))
    inner = abs(lm["eye_l"][0]) + g.get("apart", .001) - g["wide"] / 2
    b = np.linspace(-1, 1, 7)
    path = np.stack([b * (inner + .0008), lm["eye_l"][1] - .0025 + g["high"] * g.get("bridge", .18) + .003 * (1 - b * b), front + .0015 * (1 - b * b)], 1)
    add(*tube(path, np.repeat([[0, 1., 0]], 7, 0), np.repeat([[0, 0, 1.]], 7, 0), False, np.full(7, g["rim"] * 1.15), np.full(7, .0028)))
    out = []
    for p, t in ((pos, tri), (lens, ltri)):
        p, t = np.concatenate(p), np.concatenate(t)
        w = np.zeros((len(p), nbones))
        w[:, head] = 1
        spot = np.stack([.80 + .16 * ((p[:, 0] * 9) % 1), .1 + .8 * ((p[:, 2] * 7 + p[:, 1] * 5) % 1)], 1) if t is not None else p
        out.append({"pos": p, "tri": t, "uv": spot[t], "w": w, "morph": {}, "marks": {}})
    return out


def studs(lobes, nbones, head, r=.0034):
    """A pearl on each ear lobe, in the material of the eyes."""
    a = np.linspace(-1.35, 1.35, 5)
    parts = []
    for c in lobes:
        s = np.sign(c[0])
        path = c + np.stack([s * (.0015 + r * (1 + np.sin(a))), 0 * a, 0 * a], 1)
        p, t = tube(path, np.repeat([[0, 1., 0]], 5, 0), np.repeat([[0, 0, 1.]], 5, 0), False, 2 * r * np.cos(a), 2 * r * np.cos(a))
        parts.append((p, t))
    p, t = np.concatenate([q[0] for q in parts]), np.concatenate([q[1] + i * len(parts[0][0]) for i, q in enumerate(parts)])
    w = np.zeros((len(p), nbones))
    w[:, head] = 1
    return {"pos": p, "tri": t, "uv": np.full((len(t), 3, 2), (.88, .975)), "w": w, "morph": {}, "marks": {}}
