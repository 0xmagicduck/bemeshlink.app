"""One MakeHuman body, its face morphs and its garments, taken out of MPFB2 as plain arrays in glTF axes (metres, y up,
facing +z). Everything after this file (people_hair, people_skin, people_moves, people_glb) is geometry in numpy.

A part is a dict: pos (n, 3), tri (t, 3), uv (t, 3, 2) as its source image has it (origin at the bottom left), w (n, bones),
morph {name: (n, 3)}, image (path of the source texture)."""
import importlib
import os
import sys

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

# Face morphs of the scene, from the ARKit units of MakeHuman's "faceunits01" pack.
MORPHS = {
    "blink": {"eyeBlinkLeft": 1, "eyeBlinkRight": 1},
    "smile": {"mouthSmileLeft": .88, "mouthSmileRight": .78, "cheekSquintLeft": .7, "cheekSquintRight": .62, "eyeSquintLeft": .22, "eyeSquintRight": .18, "mouthDimpleLeft": .2, "mouthDimpleRight": .1},
    "brow": {"browInnerUp": .8, "browOuterUpLeft": .7, "browOuterUpRight": .55},
    "frown": {"browDownLeft": .8, "browDownRight": .8, "mouthFrownLeft": .3, "mouthFrownRight": .3, "browInnerUp": .15},
    "jaw": {"jawOpen": .8, "mouthLowerDownLeft": .15, "mouthLowerDownRight": .15},
    "look_l": {"eyeLookOutLeft": 1, "eyeLookInRight": 1},
    "look_r": {"eyeLookInLeft": 1, "eyeLookOutRight": 1},
    "look_u": {"eyeLookUpLeft": 1, "eyeLookUpRight": 1},
    "look_d": {"eyeLookDownLeft": 1, "eyeLookDownRight": 1},
}


def service(module, name):
    """MPFB's package name depends on how the extension was installed: find the module by the end of its name."""
    for m in list(sys.modules):
        if m.endswith("mpfb.services." + module):
            return getattr(importlib.import_module(m), name)
    raise ImportError(module)


def gl(co):
    co = np.asarray(co, np.float64).reshape(-1, 3)
    return np.stack([co[:, 0], co[:, 2], -co[:, 1]], 1)


def arrays(ob, bones, rest):
    me = ob.data
    me.calc_loop_triangles()
    n, t = len(me.vertices), len(me.loop_triangles)
    M = np.array(ob.matrix_world)

    def world(read):
        a = np.empty(n * 3, np.float32)
        read("co", a)
        return gl(a.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3])
    keys = {k.name: world(k.data.foreach_get) for k in me.shape_keys.key_blocks} if me.shape_keys else {}
    base = next(iter(keys.values())) if keys else world(me.vertices.foreach_get)
    units = {k.split(".")[0]: v - base for k, v in list(keys.items())[1:]}
    pos = base + sum((units[k] * v for k, v in rest.items() if k in units), np.zeros_like(base))
    tri = np.empty(t * 3, np.int32)
    loops = np.empty(t * 3, np.int32)
    me.loop_triangles.foreach_get("vertices", tri)
    me.loop_triangles.foreach_get("loops", loops)
    uv = np.zeros(len(me.loops) * 2, np.float32)
    if me.uv_layers:
        me.uv_layers[0].data.foreach_get("uv", uv)
    w = np.zeros((n, len(bones)))
    groups = {g.index: g.name for g in ob.vertex_groups}
    marks = {g: np.zeros(n) for g in ("body", "lips", "ears", "scalp", "fingernails", "helper-l-eye", "helper-r-eye") if g in ob.vertex_groups}
    for v in me.vertices:
        for g in v.groups:
            name = groups[g.group]
            if name in bones:
                w[v.index, bones[name]] = g.weight
            elif name in marks:
                marks[name][v.index] = g.weight
    w /= np.maximum(w.sum(1, keepdims=True), 1e-9)
    images = {l.from_node.image.filepath_from_user() for m in me.materials if m and m.node_tree for l in m.node_tree.links
              if l.from_node.type == "TEX_IMAGE" and l.from_node.image and l.to_socket.name == "Base Color"}
    return {"pos": pos, "tri": tri.reshape(-1, 3), "uv": uv.reshape(-1, 2)[loops].reshape(-1, 3, 2).astype(np.float64), "w": w, "marks": marks,
            "morph": {k: sum((units[u] * x for u, x in mix.items() if u in units), np.zeros_like(base)) for k, mix in MORPHS.items()} if units else {},
            "image": next(iter(images), "")}


def human(p):
    """The rig and the raw parts of a preset."""
    Human, Asset, Target, Face = (service(m, k) for m, k in (("humanservice", "HumanService"), ("assetservice", "AssetService"), ("targetservice", "TargetService"), ("faceservice", "FaceService")))
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    body = Human.create_human(macro_detail_dict=p["macro"])
    Target.bulk_load_targets(body, [{"target": k, "value": v} for k, v in p["face"].items()])
    rig = Human.add_builtin_rig(body, "game_engine")
    found = {}
    for sub, name, kind in [("eyebrows", p["brows"], "Eyebrows"), ("eyelashes", p.get("lashes", "eyelashes01"), "Eyelashes"), ("teeth", "teeth_base", "Teeth"), ("tongue", "tongue01", "Tongue")] + [("clothes", c, "Clothes") for c in p["clothes"]]:
        path = Asset.find_asset_absolute_path(name + ".mhclo", asset_subdir=sub)
        before = set(bpy.data.objects)
        Human.add_mhclo_asset(path, body, asset_type=kind, material_type="GAMEENGINE", subdiv_levels=0)
        found[sub if sub != "clothes" else name] = next(o for o in bpy.data.objects if o not in before and o.type == "MESH")
    Target.bake_targets(body)               # the shape becomes the base; only the face units stay as keys
    Face.load_targets(body, load_microsoft_visemes=False, load_meta_visemes=False, load_arkit_faceunits=True)
    Face.interpolate_targets(body)
    bones = [b.name for b in rig.data.bones]
    index = {n: i for i, n in enumerate(bones)}
    M = rig.matrix_world
    out = {"bones": bones, "parent": [index[b.parent.name] if b.parent else -1 for b in rig.data.bones],
           "head": gl([M @ b.head_local for b in rig.data.bones]), "tail": gl([M @ b.tail_local for b in rig.data.bones]), "parts": {}}
    rest = p.get("rest", {})
    for name, ob in {"body": body, **found}.items():
        out["parts"][name] = arrays(ob, index, rest)
        for m in ob.modifiers:
            m.show_viewport = False
    out["parts"]["body"]["image"] = os.path.join(os.path.dirname(Asset.find_asset_absolute_path(p["skin"][0] + ".mhmat", asset_subdir="skins")), p["skin"][1])
    return out


# ------------------------------------------------------------------------------------------------------- mesh tools

def take(part, faces, **more):
    """The part with these triangles only, its unused vertices gone."""
    tri = part["tri"][faces]
    used, inv = np.unique(tri, return_inverse=True)
    out = {**part, **({"nrm": part["nrm"][used]} if "nrm" in part else {}), "tri": inv.reshape(-1, 3), "uv": part["uv"][faces], "pos": part["pos"][used], "w": part["w"][used], "morph": {k: v[used] for k, v in part["morph"].items()},
           "marks": {k: v[used] for k, v in part.get("marks", {}).items()}, "used": used, **more}
    return out


def clip(part, f, name="edge"):
    """Keep where f > 0 and cut the triangles that cross: a clean edge whatever the topology. f, in metres from the cut,
    stays with the vertices as a mark: the texture draws the band of the hem with it."""
    f = np.where(np.abs(f) < 1e-7, 1e-7, f)
    lists = {"pos": part["pos"], "w": part["w"], **{"m_" + k: v for k, v in part["morph"].items()}, **{"k_" + k: v[:, None] for k, v in part.get("marks", {}).items()}, "k_" + name: f[:, None]}
    grown = {k: [v] for k, v in lists.items()}
    count = len(f)
    cuts = {}
    tris, uvs = [], []

    def cut(a, b):
        nonlocal count
        key = (min(a, b), max(a, b))
        if key not in cuts:
            t = f[key[0]] / (f[key[0]] - f[key[1]])
            for k, v in lists.items():
                grown[k].append(v[key[0]][None] * (1 - t) + v[key[1]][None] * t)
            cuts[key] = count
            count += 1
        return cuts[key], f[a] / (f[a] - f[b])
    inside = (f[part["tri"]] > 0).sum(1)
    tris.append(part["tri"][inside == 3])
    uvs.append(part["uv"][inside == 3])
    for i in np.nonzero((inside == 1) | (inside == 2))[0]:
        t, u = part["tri"][i], part["uv"][i]
        poly = []
        for k in range(3):
            a, b = k, (k + 1) % 3
            if f[t[a]] > 0:
                poly.append((t[a], u[a]))
            if (f[t[a]] > 0) != (f[t[b]] > 0):
                j, x = cut(t[a], t[b])
                poly.append((j, u[a] * (1 - x) + u[b] * x))
        for k in range(1, len(poly) - 1):
            tris.append(np.array([[poly[0][0], poly[k][0], poly[k + 1][0]]]))
            uvs.append(np.array([[poly[0][1], poly[k][1], poly[k + 1][1]]]))
    g = {k: np.concatenate(v) for k, v in grown.items()}
    whole = {**part, "pos": g["pos"], "w": g["w"], "morph": {k: g["m_" + k] for k in part["morph"]}, "marks": {k[2:]: v[:, 0] for k, v in g.items() if k.startswith("k_")},
             "tri": np.concatenate(tris).astype(np.int64), "uv": np.concatenate(uvs)}
    return take(whole, np.arange(len(whole["tri"])))


def islands(tri, n):
    """The number of the loose part of each triangle, largest first."""
    label = np.arange(n)
    while True:
        low = label[tri].min(1)
        new = label.copy()
        np.minimum.at(new, tri.ravel(), np.repeat(low, 3))
        new = new[new]
        if (new == label).all():
            break
        label = new
    ids, inv, c = np.unique(label[tri[:, 0]], return_inverse=True, return_counts=True)
    order = np.argsort(np.argsort(-c, kind="stable"), kind="stable")
    return order[inv]


def normals(pos, tri):
    n = np.zeros_like(pos)
    c = np.cross(pos[tri[:, 1]] - pos[tri[:, 0]], pos[tri[:, 2]] - pos[tri[:, 0]])
    for k in range(3):
        np.add.at(n, tri[:, k], c)
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def tree(part):
    return BVHTree.FromPolygons(part["pos"].tolist(), part["tri"].tolist(), all_triangles=True)


def neighbours(part, v, how):
    """For each vertex, `how` ("mean" or "max") of a value over the vertices next to it."""
    e = np.concatenate([part["tri"][:, [0, 1]], part["tri"][:, [1, 2]], part["tri"][:, [2, 0]]])
    e = np.concatenate([e, e[:, ::-1]])
    if how == "max":
        out = v.copy()
        np.maximum.at(out, e[:, 0], v[e[:, 1]])
        return out
    out, count = np.zeros_like(v), np.zeros(len(v))
    np.add.at(out, e[:, 0], v[e[:, 1]])
    np.add.at(count, e[:, 0], 1)
    return out / np.maximum(count, 1).reshape(-1, *[1] * (v.ndim - 1))


def over(part, below, gap, reach=.09):
    """Push a garment out where it is not at least gap outside what it covers; the push is spread to the neighbours."""
    pos, n = part["pos"], normals(part["pos"], part["tri"])
    bvh = tree(below)
    push = np.zeros(len(pos))
    for i, (p, m) in enumerate(zip(pos, n)):                    # from inside, outwards: the first face seen from behind is the one to clear
        hit = bvh.ray_cast(Vector(p - m * .03), Vector(m), reach + .03)
        if hit[0] is not None and hit[1].dot(Vector(m)) > 0:
            push[i] = max(0, gap + hit[3] - .03)
    push = neighbours(part, push, "max")
    for _ in range(3):
        push = np.maximum(push, neighbours(part, push, "mean"))
    return {**part, "pos": pos + n * push[:, None]}


def covered(part, covers, reach=.06, keep=1, under=.006):
    """The triangles of a part that a garment hides, less a margin of `keep` rings: no skin through the cloth when it bends.
    What stands out of the garment by less than `under` counts as hidden too."""
    n = normals(part["pos"], part["tri"])
    trees = [tree(c) for c in covers]
    hid = np.zeros(len(part["pos"]), bool)
    for i, (p, m) in enumerate(zip(part["pos"], n)):
        hits = (t.ray_cast(Vector(p - m * under), Vector(m), reach) for t in trees)
        hid[i] = any(h[0] is not None and h[1].dot(Vector(m)) > 0 for h in hits)                 # from inside: a sleeve beside a vest is not under it
    for _ in range(keep):
        show = np.zeros(len(hid), bool)
        show[part["tri"][~(hid[part["tri"]].all(1))].ravel()] = True
        hid &= ~show
    return hid[part["tri"]].all(1)


def refine(part, mask, bulge=.7):
    """Splits the edges between marked vertices, the new points lifted to the curve the normals tell: a round silhouette."""
    tri, n = part["tri"], normals(part["pos"], part["tri"])
    lists = {"pos": part["pos"], "w": part["w"], **{"m_" + k: v for k, v in part["morph"].items()}, **{"k_" + k: v[:, None] for k, v in part["marks"].items()}}
    e = np.sort(np.stack([tri, np.roll(tri, -1, 1)], -1), -1)
    both = mask[e].all(-1)
    u, inv = np.unique(e[both], axis=0, return_inverse=True)
    mid = np.full(tri.shape, -1)
    mid[both] = inv.ravel() + len(n)
    a, b = u.T
    d = part["pos"][b] - part["pos"][a]
    lift = ((n[a] - n[b]) * d).sum(1)[:, None] * (n[a] + n[b]) * -.125 * bulge
    grown = {k: np.concatenate([v, (v[a] + v[b]) / 2 - (lift if k == "pos" else 0)]) for k, v in lists.items()}
    tris, uvs = [], []
    for t, m, q in zip(tri, mid, part["uv"]):
        ring, at = [], []
        for k in range(3):
            ring.append(t[k])
            at.append(q[k])
            if m[k] >= 0:
                ring.append(m[k])
                at.append((q[k] + q[(k + 1) % 3]) / 2)
        if len(ring) == 6:
            fan = [(0, 1, 5), (1, 2, 3), (3, 4, 5), (1, 3, 5)]
        else:
            s = next((i for i in range(len(ring)) if ring[i] >= len(n)), 0)
            fan = [(s, (s + i) % len(ring), (s + i + 1) % len(ring)) for i in range(1, len(ring) - 1)]
        tris += [[ring[i] for i in f] for f in fan]
        uvs += [[at[i] for i in f] for f in fan]
    return {**part, "pos": grown["pos"], "w": grown["w"], "morph": {k: grown["m_" + k] for k in part["morph"]}, "marks": {k: grown["k_" + k][:, 0] for k in part["marks"]}, "tri": np.array(tris), "uv": np.array(uvs)}


def cluster(part, cell):
    """A rough reduction for what is hardly seen (teeth): the vertices of a small cube become one, unless only one goes with the jaw."""
    lower = np.linalg.norm(part["morph"].get("jaw", 0 * part["pos"]), axis=1, keepdims=True) > .001
    k = np.unique(np.concatenate([np.floor(part["pos"] / cell), lower], 1).astype(np.int64), axis=0, return_index=True, return_inverse=True)
    tri = k[1][k[2].ravel()[part["tri"]]]
    return take({**part, "tri": tri}, (tri[:, 0] != tri[:, 1]) & (tri[:, 1] != tri[:, 2]) & (tri[:, 0] != tri[:, 2]))


def lighten(part, count):
    """Fewer triangles by Blender's Decimate; weights and marks come from the nearest place of the full mesh."""
    if len(part["tri"]) <= count:
        return part
    me = bpy.data.meshes.new("m")
    me.from_pydata(part["pos"].tolist(), [], part["tri"].tolist())
    me.uv_layers.new(name="uv").data.foreach_set("uv", part["uv"].astype(np.float32).ravel())
    ob = bpy.data.objects.new("m", me)
    bpy.context.collection.objects.link(ob)
    mod = ob.modifiers.new("d", "DECIMATE")
    mod.ratio, mod.use_collapse_triangulate = count / len(part["tri"]), True
    e = ob.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    e.calc_loop_triangles()
    pos = np.array([v.co for v in e.vertices])
    tri = np.array([t.vertices for t in e.loop_triangles])
    loops = np.array([t.loops for t in e.loop_triangles])
    uv = np.empty(len(e.loops) * 2, np.float32)
    e.uv_layers[0].data.foreach_get("uv", uv)
    bvh = tree(part)
    full = {"w": part["w"], "nrm": part.get("nrm", normals(part["pos"], part["tri"])), **{"k_" + k: v[:, None] for k, v in part["marks"].items()}}
    new = {k: np.zeros((len(pos), v.shape[1])) for k, v in full.items()}
    for i, p in enumerate(pos):
        q, _, f, _ = bvh.find_nearest(Vector(p))
        t = part["tri"][f]
        a, b, c = part["pos"][t]
        ab, ac, ap = b - a, c - a, np.array(q) - a
        m = np.array([[ab @ ab, ab @ ac], [ab @ ac, ac @ ac]])
        x = np.linalg.solve(m + np.eye(2) * 1e-14, [ab @ ap, ac @ ap])
        b3 = np.clip([1 - x.sum(), *x], 0, 1)
        for k, v in full.items():
            new[k][i] = b3 @ v[t] / b3.sum()
    bpy.data.objects.remove(ob)
    return {**part, "pos": pos, "tri": tri, "uv": uv.reshape(-1, 2)[loops].reshape(-1, 3, 2).astype(np.float64), "w": new["w"], "nrm": new["nrm"], "morph": {}, "marks": {k[2:]: v[:, 0] for k, v in new.items() if k.startswith("k_")}}


def merge(parts, uv="uv"):
    """One mesh of several; the morphs a part lacks are still."""
    names = next((list(p["morph"]) for p in parts if p["morph"]), [])
    n = np.cumsum([0] + [len(p["pos"]) for p in parts])
    return {"pos": np.concatenate([p["pos"] for p in parts]), "w": np.concatenate([p["w"] for p in parts]), "uv": np.concatenate([p[uv] for p in parts]), "marks": {},
            "tri": np.concatenate([p["tri"] + a for p, a in zip(parts, n)]), "morph": {k: np.concatenate([p["morph"].get(k, np.zeros_like(p["pos"])) for p in parts]) for k in names},
            "nrm": np.concatenate([p["nrm"] if "nrm" in p else normals(p["pos"], p["tri"]) for p in parts])}
