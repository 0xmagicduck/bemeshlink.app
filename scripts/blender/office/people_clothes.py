"""What the people wear: MakeHuman garments cut, layered and lightened, then one atlas for the whole outfit. The colour keeps
only the light and the wear of the source image; the tint, the folds, the knit and the hems are ours."""
import os

import numpy as np
from mathutils import Vector

import people_body as body
from people_open import free
from people_skin import bake, blur, bleed, charts, linear, load, noise, sample, slopes, smooth, spread, srgb

FAR = .2


def unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9)


class Joints:
    def __init__(self, raw):
        self.i = {n: k for k, n in enumerate(raw["bones"])}
        self.head = raw["head"]

    def __call__(self, name):
        return self.head[self.i[name]]

    def share(self, q, *names):
        return q["w"][:, [self.i[n] for n in names]].sum(1)


def cut(kind, q, J):
    """How far inside the kept side of a cut each vertex is, metres."""
    p = q["pos"]
    x, y, z = np.abs(p[:, 0]), p[:, 1], p[:, 2]
    shoulder = J("upperarm_l")
    if kind == "rolled":                                        # sleeves up to a few centimetres under the elbow
        f = np.full(len(p), FAR)
        for s in "lr":
            a = J("lowerarm_" + s)
            f = np.where(J.share(q, "lowerarm_" + s, "hand_" + s) > .5, .078 - (p - a) @ unit(J("hand_" + s) - a), f)
        return f
    if kind == "sleeveless":
        return shoulder[0] + .006 + .035 * smooth(shoulder[1] - .06, shoulder[1] - .15, y) - .016 * smooth(shoulder[1] + .03, shoulder[1] - .05, y) - x
    if kind == "low":                                           # what a longer garment hides anyway
        return y.max() - .06 - y
    if kind == "middle":                                        # under an open jacket: its sides would come through a raised arm's pit
        return .115 - x
    if kind == "chest":                                         # a shirt under a vest, sleeves whole
        return np.where(J.share(q, *(b + s for b in ("upperarm_", "lowerarm_", "hand_") for s in "lr")) > .3, FAR, y - shoulder[1] + .24)
    if kind == "ankle":                                         # what the trousers hide of a boot
        return .15 - y
    _, neck, zn = J("neck_01")                                  # "vneck": a V in front, round behind, under the collar
    low = shoulder[1] - .175
    front = np.where(y > low, x - .104 * np.clip((y - low) / (neck - low), 0, 2) ** .9, np.hypot(x, low - y))
    behind = np.where(y > neck - .06, np.hypot(x, z - zn) - .084, FAR)
    return np.minimum(np.where(z > zn, front, behind), neck + .012 - y)


def turned(q, by=.007):
    """The edge left by a cut turns inwards: cloth has a thickness."""
    on = q["marks"]["edge"] < 1e-6
    e = np.concatenate([q["tri"][:, [0, 1]], q["tri"][:, [1, 2]], q["tri"][:, [2, 0]]])
    uv = np.concatenate([q["uv"][:, [0, 1]], q["uv"][:, [1, 2]], q["uv"][:, [2, 0]]])
    key, inv, count = np.unique(np.sort(e, 1), axis=0, return_inverse=True, return_counts=True)
    keep = (count[inv.ravel()] == 1) & on[e].all(1)
    e, uv = e[keep], uv[keep]
    ring, at = np.unique(e, return_inverse=True)
    at = at.reshape(-1, 2) + len(q["pos"])
    n = body.normals(q["pos"], q["tri"])
    more = {k: np.concatenate([v, v[ring]]) for k, v in (("w", q["w"]), *(("k_" + k, v) for k, v in q["marks"].items()))}
    return {**q, "pos": np.concatenate([q["pos"], q["pos"][ring] - n[ring] * by]), "w": more["w"], "marks": {k: more["k_" + k] for k in q["marks"]}, "morph": {},
            "tri": np.concatenate([q["tri"], np.stack([e[:, 1], e[:, 0], at[:, 0]], 1), np.stack([e[:, 1], at[:, 0], at[:, 1]], 1)]),
            "uv": np.concatenate([q["uv"], uv[:, [1, 0, 0]], uv[:, [1, 0, 1]]])}


def mended(q):
    """Closes holes of three or four edges: MakeHuman's sweater lacks a face on the chest."""
    e = np.concatenate([q["tri"][:, [0, 1]], q["tri"][:, [1, 2]], q["tri"][:, [2, 0]]])
    uv = np.concatenate([q["uv"][:, [0, 1]], q["uv"][:, [1, 2]], q["uv"][:, [2, 0]]])
    _, inv, count = np.unique(np.sort(e, 1), axis=0, return_inverse=True, return_counts=True)
    after = {b: (a, t) for (a, b), (t, _) in zip(e[count[inv.ravel()] == 1].tolist(), uv[count[inv.ravel()] == 1])}       # against the way of the faces around
    tri, corners = [], []
    for start in list(after):
        ring, at, v = [], [], start
        while v in after and len(ring) < 5:
            v, t = after[v]
            ring.append(v)
            at.append(t)
            if v == start:
                break
        if v == start and len(ring) in (3, 4):
            for k in range(1, len(ring) - 1):
                tri.append([ring[0], ring[k], ring[k + 1]])
                corners.append([at[0], at[k], at[k + 1]])
            for k in ring:
                after.pop(k, None)
    return {**q, "tri": np.concatenate([q["tri"], tri]), "uv": np.concatenate([q["uv"], corners])} if tri else q


def ironed(uv):
    """Every point inside a texture island goes to the middle of its neighbours; the border stays."""
    flat = np.round(uv.reshape(-1, 2) * 16384).astype(np.int64)
    _, first, k = np.unique(flat, axis=0, return_index=True, return_inverse=True)
    k, at = k.reshape(-1, 3), uv.reshape(-1, 2)[first]
    e = np.sort(np.concatenate([k[:, [0, 1]], k[:, [1, 2]], k[:, [2, 0]]]), 1)
    e, count = np.unique(e, axis=0, return_counts=True)
    fixed = np.zeros(len(at), bool)
    fixed[e[count == 1].ravel()] = True
    total, n = np.zeros_like(at), np.zeros(len(at))
    for a, b in ((0, 1), (1, 0)):
        np.add.at(total, e[:, a], at[e[:, b]])
        np.add.at(n, e[:, a], 1)
    return np.where(fixed[:, None], at, total / np.maximum(n, 1)[:, None])[k]


def outfit(raw, wear):
    """The garments of a preset, from the skin outwards: chosen pieces, cuts, each over the ones before, nothing hidden kept."""
    J, out = Joints(raw), []
    skin = raw["parts"]["body"]
    skin = body.take(skin, (skin["marks"]["body"][skin["tri"]] > .5).all(1))
    for g in wear:
        q = raw["parts"][g["of"]]
        q = {**q, "morph": {}, "marks": {}}
        if "pieces" in g:
            loose = body.islands(q["tri"], len(q["pos"]))
            q = body.take(q, np.isin(loose, g["pieces"]))
        if "u" in g:                                            # a band of the source image: shirt and jeans can share a mesh
            u = q["uv"][..., 0].mean(1)
            inside = (u > g["u"][0]) & (u < g["u"][1])
            q = body.take(q, inside != g.get("but", False))
        q = mended(q) if g.get("mend") else q
        for _ in range(g.get("iron", 0)):                       # evens out the way the source's image lies on the cloth
            q["uv"] = ironed(q["uv"])
        if "long" in g:                                         # a hem further down than the source's
            y, end = q["pos"][:, 1], q["pos"][:, 1].min()
            q["pos"] = q["pos"] - np.stack([0 * y, g["long"] * smooth(end + 2.2 * g["long"], end, y), 0 * y], 1)
        if "loose" in g:                                        # cloth spans the hollows of a body instead of following them; 0 only keeps it off the skin
            chest = smooth(J("spine_01")[1] + .02, J("spine_02")[1], q["pos"][:, 1]) * (np.abs(q["pos"][:, 0]) < J("upperarm_l")[0] - .01) if g["loose"] < 10 else np.ones(len(q["pos"]))
            for _ in range(g["loose"]):
                q["pos"] = q["pos"] + (body.neighbours(q, q["pos"], "mean") - q["pos"]) * .6 * chest[:, None]
            q = body.over(q, skin, .003)
        for k in g.get("on", range(len(out))) if g.get("gap", .004) else ():
            q = body.over(q, out[k], g.get("gap", .004))
        for kind in g.get("cuts", ()):
            q = body.clip(q, cut(kind, q, J))
            if kind == "rolled":
                q["pos"] = q["pos"] + body.normals(q["pos"], q["tri"]) * (.0045 * smooth(.056, .050, q["marks"]["edge"]))[:, None]
            q = turned(q)
            q["marks"] = {"hem": np.minimum(q["marks"].get("hem", FAR), q["marks"]["edge"])}
        q["marks"].setdefault("hem", np.full(len(q["pos"]), FAR))
        for _ in range(g.get("soft", 0)):                       # thick cloth bends over a wider stretch than the joint
            q["w"] = q["w"] + (body.neighbours(q, q["w"], "mean") - q["w"]) * .6
        out.append({**q, "wear": g})
    done = []
    for k, q in enumerate(out):
        others = [o for o in out[k + 1:] if o["wear"].get("hides", True)]
        if others:
            above, under = body.merge(others), np.unique(q["tri"][body.covered(q, others, .06, 0, .015)])
            q["pos"], q["w"], near = q["pos"].copy(), q["w"].copy(), body.tree(above)
            for i in under:                                     # moves with the other, a little further in: no corner of it comes through
                q["w"][i] = above["w"][above["tri"][near.find_nearest(Vector(q["pos"][i]))[2]]].mean(0)
            q["pos"][under] -= body.normals(q["pos"], q["tri"])[under] * .006
            q = body.take(q, ~body.covered(q, others, .06, 2, .015))
            piece = body.islands(q["tri"], len(q["pos"]))       # crumbs left between the two
            q = body.take(q, np.bincount(piece)[piece] > .04 * len(piece))
        g = q["wear"]
        if g.get("rough"):
            q = body.cluster(q, g["rough"])
            q["pos"] = q["pos"] + [0, 0, .0014]
        done.append({**body.lighten(q, g["count"]), "wear": g})
    return done


def ridge(p, seed):
    """Creases: sharp tops, wide valleys. 0 to 1."""
    return (1 - np.abs(np.clip(noise(p, seed, 2), -1, 1))) ** 2


def folds(P, J, kind):
    """Height in millimetres of the folds a body gives to cloth that hangs on it."""
    h = np.zeros(len(P))
    if kind == "top":
        for s, k in (("l", 1), ("r", -1)):
            sh, el, wr = J("upperarm_" + s), J("lowerarm_" + s), J("hand_" + s)
            way, long = unit(wr - el), np.linalg.norm(wr - el)
            d = P - el
            t = d @ way
            on = smooth(.05, .0, np.abs(P @ [k, 0, 0] - sh[0] * k - .13) - .20) * (P[:, 0] * k > abs(sh[0]) - .01)
            round_ = np.arctan2(d[:, 2], (d - t[:, None] * way) @ unit(np.cross(way, [0, 0, 1.])))
            creases = ridge(np.stack([t / .030 + .5 * np.sin(round_ + 1), round_ * .9, 0 * t + k], 1), 51)
            h += on * creases * (4.6 * np.exp(-(t / .07) ** 2) * (.45 + .55 * smooth(-.4, .8, d[:, 2] / .04)) + 3.2 * np.exp(-((t - long + .045) / .045) ** 2) + .7)
            pit = P - (sh + [-.012 * k, -.085, 0])
            r = np.hypot(pit[:, 0], pit[:, 1])
            fan = np.arctan2(pit[:, 1], pit[:, 0] * k)
            h += 3.8 * np.exp(-(r / .105) ** 2) * smooth(.0, .03, r) * ridge(np.stack([fan * 2.4, r / .20, np.sign(P[:, 2]) * 3 + k], 1), 52)
        waist = J("spine_01")[1]
        body_ = np.abs(P[:, 0]) < J("upperarm_l")[0]
        h += body_ * (3.4 * np.exp(-((P[:, 1] - waist - .05) / .085) ** 2) * ridge(P / [.10, .036, .10], 53) + 1.0 * noise(P / [.045, .16, .045], 54))
    if kind == "legs":
        for s, k in (("l", 1), ("r", -1)):
            hip, knee = J("thigh_" + s), J("calf_" + s)
            on = P[:, 0] * k > 0
            y = P[:, 1]
            h += on * (3.6 * np.exp(-((y - knee[1]) / .075) ** 2) * ridge(np.stack([P[:, 0] / .09, y / .034 + P[:, 2] / .12, P[:, 2] / .09], 1), 55) + 3.4 * np.exp(-((y - .13) / .07) ** 2) * ridge(P / [.10, .030, .10], 56))
            c = P - [0, hip[1] - .07, 0]
            r = np.hypot(c[:, 0], c[:, 1])
            h += on * 3.8 * np.exp(-(r / .12) ** 2) * ridge(np.stack([np.arctan2(c[:, 1], c[:, 0] * k) * 2.6, r / .2, np.sign(P[:, 2]) * 3 + k], 1), 57)
    return h


CLOTH = {"knit": (.10, .0030, .16), "weave": (.07, .0016, .09), "denim": (.07, .0014, .16), "wool": (.09, .0022, .15), "leather": (.05, .0030, .08)}      # height of the thread (mm), its size (m), mottling


def lay_cloth(parts, size):
    """Gives every garment its place in the atlas (key 'at'), and the millimetres a texel covers there."""
    boxes, jobs = [], []
    for q in parts:
        k, count = charts(q)
        q["at"], q["mm"] = np.zeros_like(q["uv"]), np.zeros((len(q["tri"]), 3, 1))
        p, t = q["pos"][q["tri"]], q["uv"]
        real = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
        d1, d2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
        flat = np.abs(d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0])
        for i in range(count):
            f = np.nonzero(k == i)[0]
            uv = t[f].reshape(-1, 2)
            lo, hi = uv.min(0), uv.max(0)
            metres = np.sqrt(real[f].sum() / max(flat[f].sum(), 1e-9)) if flat[f].sum() > 1e-7 else .02
            scale = metres * q["wear"].get("fine", 1.0)
            boxes.append(tuple(np.maximum((hi - lo) * scale, .004)))
            jobs.append((q, f, lo, scale, q["wear"].get("fine", 1.0)))
    m, corner = spread(boxes, size, size)
    for (q, f, lo, scale, fine), c in zip(jobs, corner):
        q["at"][f] = ((q["uv"][f] - lo) * scale * m + c) / size
        q["mm"][f] = 1000 / (m * fine)


def cloth(parts, raw, size, opened):
    """Colour and normals of the outfit. opened: the light around that reaches each texel."""
    J = Joints(raw)
    colour, normal, done = np.zeros((size, size, 3), np.float32), np.zeros((size, size, 2), np.float32), np.zeros((size, size), bool)
    for q in parts:
        g = q["wear"]
        ok, (uv, P, N, H, mm) = bake(q, [q["uv"], q["pos"], body.normals(q["pos"], q["tri"]), q["marks"]["hem"][:, None], q["mm"]], size, size)
        uv, P, N, H, mm = uv[ok], P[ok], N[ok], H[ok][:, 0], mm[ok][:, 0]
        O = np.clip(opened[ok] / free(N), 0, 1)
        im = load(q["image"])
        step = 1.0 / im.shape[0]
        c = sum(sample(im, uv[:, 0] + a * step, uv[:, 1] + b * step) for a in (-.7, .7) for b in (-.7, .7))[:, :3] / 4
        lin = linear(c) + .004
        if not g.get("hue"):                                    # only the light of the image; with "hue" its colours too, for jeans
            lin = np.repeat(lin @ [[.25], [.65], [.10]], 3, 1)
        ratio = (lin / np.median(lin, 0)) ** g.get("wear", .8)
        if g.get("wear") == 0:
            ratio = np.ones_like(ratio)
        kind = g["cloth"]
        thread, grain, mottle = CLOTH[kind]
        ratio = np.clip(ratio, g.get("deep", .25), 2.4) * (1 + mottle * (.5 * noise(P / .010, 61, 3) + .5 * noise(P / grain, 62) + .6 * noise(P / .055, 64)))[:, None]
        tint = linear(g["tint"])
        lin = tint * ratio + np.clip(ratio - 1, 0, 1) * g.get("fade", .02)
        band = smooth(.024, .021, H) if "cuts" in g else 0 * H
        shade = O ** 1.2 * (1 - .10 * band)
        ao = os.path.join(os.path.dirname(q["image"]), os.path.basename(q["image"]).replace("_diffuse", "_ao"))
        if ao != q["image"] and os.path.exists(ao):
            shade = shade * (.35 + .65 * sample(load(ao), uv[:, 0], uv[:, 1])[:, 0])
        height = np.zeros((size, size), np.float32)
        seam = smooth(.90, .55, blur(ok.astype(np.float32), 2)[ok])             # where two pieces of cloth meet: the edges of the source's pattern
        tall = thread * noise(P / grain, 63) + band * 1.1 - .7 * seam
        if g.get("rough"):                                      # buttons: too small for the light that was measured
            shade = .7 + .3 * shade
        if g.get("folds"):
            hang = folds(P, J, g["folds"]) * g.get("much", 1.0)
            tall = tall + hang
            shade = shade * (.80 + .065 * np.clip(hang, 0, 3))              # the valleys of the folds see less light
        if g.get("ribs"):                                       # ribs of our own where the source has none, round the body
            rib = np.cos(np.arctan2(P[:, 0], P[:, 2] - J("spine_02")[2]) * .17 / g["ribs"] * 2 * np.pi) * smooth(.75, .45, np.abs(N[:, 1]))
            tall, lin = tall + rib * .9, lin * (1 + .14 * rib)[:, None]
        elif kind == "knit":
            low = np.zeros((size, size), np.float32)
            low[ok] = ratio.mean(1)
            low[~ok] = 1
            tall = tall + np.clip(low[ok] / blur(low, 6)[ok], .4, 1.3) * 1.5
        lin = lin * (.25 + .75 * shade * (1 - .3 * seam))[:, None] * (1 + noise(P / .03, 65)[:, None] * [.025, 0, -.03])
        colour[ok] = srgb(lin)
        height[ok] = tall
        height[~ok] = height[ok].mean()
        s = slopes(bleed(height[..., None], ok, 3)[..., 0], 1)[ok] * 2 - 1
        xy = s[:, :2] / s[:, 2:] / mm[:, None]
        nm = g.get("normal")
        if nm:
            v = sample(load(os.path.join(os.path.dirname(q["image"]), nm)), uv[:, 0], uv[:, 1])[:, :3] * 2 - 1
            xy = xy + v[:, :2] / np.maximum(v[:, 2:], .3) * g.get("relief", 1.0)
        normal[ok] = np.clip(xy, -1.6, 1.6)
        done |= ok
    colour, normal = bleed(colour, done, 8), bleed(normal, done, 8)
    normal = np.concatenate([normal, np.ones((size, size, 1))], 2)
    return colour, normal / np.linalg.norm(normal, axis=-1, keepdims=True) * .5 + .5
