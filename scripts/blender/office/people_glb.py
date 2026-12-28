"""Writes a skinned person as a quantised GLB without images, deflated with zlib (the site's policy refuses WebAssembly, so no
meshopt and no Draco; three.js reads this file as it is once inflated).

Every bone rests without a turn, its axes along the world's: a rotation in a clip is the bone's turn from the A pose, seen
from its parent, and means the same on every person."""
import json
import struct
import zlib

import numpy as np

FPS = 30
BYTE, UBYTE, SHORT, USHORT, FLOAT = 5120, 5121, 5122, 5123, 5126


def tour(tri, n):
    """The triangles in the order of a walk over the mesh, fan after fan: the graphics card reuses its vertices, and close
    numbers deflate to half the size."""
    fans = [[] for _ in range(n)]
    for i, t in enumerate(tri.tolist()):
        for v in t:
            fans[v].append(i)
    done, out, trail, corners = [False] * len(tri), [], [], tri.tolist()
    for start in range(n):
        trail.append(start)
        while trail:
            for i in fans[trail.pop()]:
                if not done[i]:
                    done[i] = True
                    out.append(i)
                    trail += [v for v in corners[i] if any(not done[j] for j in fans[v])]
    return np.array(out)


def vertices(part):
    """One vertex per (position, texture coordinate): the buffers of a part. Coordinates sit on 4096 steps."""
    walk = tour(part["tri"], len(part["pos"]))
    tri, uv = part["tri"][walk], np.round(np.clip(part["uv"][walk], 0, 1) * 4096) / 4096
    key = np.stack([tri.ravel(), *(uv.reshape(-1, 2).T * 4096).astype(np.int64)], 1)
    _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    rank = np.argsort(np.argsort(first))                          # in the order of the triangles
    first = np.sort(first)
    at = tri.ravel()[first]
    return at, uv.reshape(-1, 2)[first], rank[inv.ravel()].reshape(-1, 3)


class Glb:
    def __init__(self):
        self.bin = bytearray()
        self.doc = {"asset": {"version": "2.0", "generator": "scripts/blender/office"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [], "meshes": [], "materials": [], "skins": [],
                    "accessors": [], "bufferViews": [], "animations": [], "extensionsUsed": ["KHR_mesh_quantization"], "extensionsRequired": ["KHR_mesh_quantization"]}

    def add(self, a, kind, code, normal=False, target=None, bounds=False):
        a = np.ascontiguousarray(a)
        width = a.shape[1] * a.itemsize if a.ndim > 1 else a.itemsize
        stride = -(-width // 4) * 4 if target == 34962 else width
        while len(self.bin) % 4:
            self.bin.append(0)
        view = {"buffer": 0, "byteOffset": len(self.bin), "byteLength": stride * len(a)}
        if target:
            view["target"] = target
        if stride != width:
            view["byteStride"] = stride
            pad = np.zeros((len(a), stride), np.uint8)
            pad[:, :width] = a.view(np.uint8).reshape(len(a), width)
            a = pad
        self.bin += a.tobytes()
        self.doc["bufferViews"].append(view)
        acc = {"bufferView": len(self.doc["bufferViews"]) - 1, "componentType": code, "count": len(a), "type": kind}
        if normal:
            acc["normalized"] = True
        if bounds is not False:
            acc.update(bounds)
        self.doc["accessors"].append(acc)
        return len(self.doc["accessors"]) - 1

    def write(self, path):
        self.doc["buffers"] = [{"byteLength": len(self.bin)}]
        for k in [k for k, v in self.doc.items() if v == []]:
            del self.doc[k]
        text = json.dumps(self.doc, separators=(",", ":")).encode()
        text += b" " * (-len(text) % 4)
        data = bytes(self.bin) + bytes(-len(self.bin) % 4)
        blob = struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(data)) + struct.pack("<I4s", len(text), b"JSON") + text + struct.pack("<I4s", len(data), b"BIN\0") + data
        small = zlib.compress(blob, 9)
        with open(path, "wb") as f:
            f.write(small)
        return len(blob), len(small)


def person(path, who, rig, meshes, clips, extras):
    """rig: bones, parent, head. meshes: parts in draw order, each with name, material (dict) and nrm, and how coarse its
    places (bits) and its normals (shine, a step) may be, and what a morph changes in its normals (turned). clips: see people_moves."""
    g = Glb()
    nodes = g.doc["nodes"]
    bones, parent, head = rig["bones"], rig["parent"], rig["head"]
    base = 1 + len(meshes)
    nodes.append({"name": who, "children": list(range(1, base)) + [base + i for i, p in enumerate(parent) if p < 0], "extras": extras})
    pos = np.concatenate([m["pos"] for m in meshes])
    middle, half = (pos.max(0) + pos.min(0)) / 2, float((pos.max(0) - pos.min(0)).max() / 2 * 1.02)

    def snap(a, bits=13):
        """Positions on a grid of 2^bits steps over the cube: fine enough to see nothing, coarse enough to deflate."""
        step = 2 ** (15 - bits)
        return np.clip(np.round(a * 32767 / step) * step, -32767, 32767).astype(np.int16)
    for i, m in enumerate(meshes):
        lines = m.get("strands")                                # hair: lines of points, which person.js makes into ribbons
        at, uv, tri = (np.arange(len(m["pos"])), None, np.zeros((1, 3), int)) if lines else vertices(m)
        w = m["w"][at]
        top = np.argsort(-w, axis=1, kind="stable")[:, :4]
        ww = np.take_along_axis(w, top, 1)
        ww = ww / ww.sum(1, keepdims=True)
        q = np.floor(ww * 63 + .5) * 4
        q[:, 0] += 255 - q.sum(1)
        top = np.where(q > 0, top, 0)
        P = snap((m["pos"][at] - middle) / half, m.get("bits", 13))
        nrm = (np.round(m["nrm"][at] * 127 / m.get("shine", 1)) * m.get("shine", 1)).astype(np.int8)
        att = {"POSITION": g.add(P, "VEC3", SHORT, True, 34962, {"min": P.min(0).tolist(), "max": P.max(0).tolist()}), "NORMAL": g.add(nrm, "VEC3", BYTE, True, 34962),
               "JOINTS_0": g.add(top.astype(np.uint8), "VEC4", UBYTE, False, 34962), "WEIGHTS_0": g.add(q.astype(np.uint8), "VEC4", UBYTE, True, 34962)}
        if not lines:
            att["TEXCOORD_0"] = g.add(np.round(np.stack([uv[:, 0], 1 - uv[:, 1]], 1) * 65535).astype(np.uint16), "VEC2", USHORT, True, 34962)
        if "color" in m:
            att["COLOR_0"] = g.add(np.round(np.clip(m["color"][at], 0, 1) * 255).astype(np.uint8), "VEC4", UBYTE, True, 34962)
        prim = {"attributes": att, "indices": g.add(tri.ravel().astype(np.uint16 if len(at) < 65536 else np.uint32), "SCALAR", USHORT if len(at) < 65536 else 5125, False, 34963), "material": len(g.doc["materials"])}
        mesh = {"name": m["name"], "primitives": [prim]}
        if m.get("morph"):
            prim["targets"] = []
            for k, d in m["morph"].items():
                D = snap(d[at] / half, 14)
                prim["targets"].append({"POSITION": g.add(D, "VEC3", SHORT, True, 34962, {"min": D.min(0).tolist(), "max": D.max(0).tolist()})})
                if k in m.get("turned", ()):
                    turn = np.clip(m["turned"][k][at], -1, 1) * 127 / 2
                    prim["targets"][-1]["NORMAL"] = g.add((np.round(turn) * 2).astype(np.int8), "VEC3", BYTE, True, 34962)
            mesh["extras"] = {"targetNames": list(m["morph"])}
        if lines:
            mesh["extras"].update(strands=lines, wide=m["wide"] / half, locks=[[round(x, 4) for x in (u, v, 1 - a, 1 - b)] for u, v, a, b in m["locks"]])
        g.doc["materials"].append(m["material"])
        g.doc["meshes"].append(mesh)
        nodes.append({"name": m["name"], "mesh": i, "skin": 0})
        m["count"] = (len(at), sum(n * (k - 1) * 2 for n, k in lines) if lines else len(tri))
    for b, (name, p) in enumerate(zip(bones, parent)):
        node = {"name": name, "translation": [round(float(x), 5) for x in (head[b] - (head[p] if p >= 0 else 0))]}
        node.update(rig.get("node", {}).get(name, {}))
        kids = [base + i for i, q in enumerate(parent) if q == b]
        if kids:
            node["children"] = kids
        nodes.append(node)
    inverse = np.zeros((len(bones), 16), np.float32)
    inverse[:, [0, 5, 10]] = half
    inverse[:, 12:15] = middle - head
    inverse[:, 15] = 1
    g.doc["skins"].append({"joints": [base + i for i in range(len(bones))], "inverseBindMatrices": g.add(inverse, "MAT4", FLOAT), "skeleton": base})
    for c in clips:
        g.doc["animations"].append(clip(g, c, bones, base))
    return g.write(path)


def clip(g, c, bones, base):
    """Tracks at 30 images per second, each thinned by the largest power of two that keeps it within its tolerance."""
    n = c["frames"]
    times, samplers, channels = {}, [], []

    def thin(v, tol, unit):
        for step in (32, 16, 8, 4, 2):
            if n % step:
                continue
            keys = v[::step]
            x = np.arange(n + 1) / step
            i = np.minimum(x.astype(int), len(keys) - 2)
            back = keys[i] * (1 - (x - i))[:, None] + keys[i + 1] * (x - i)[:, None]
            if unit:
                back /= np.linalg.norm(back, axis=1, keepdims=True)
            if np.abs(back - v).max() < tol:
                return step
        return 1

    def track(bone, path, v, tol):
        if np.abs(v - v[0]).max() < tol * .3:
            v, step = v[:1], 0
        else:
            step = thin(v, tol, path == "rotation")
            v = v[::step]
        if step not in times:
            t = np.arange(len(v)) * max(step, 1) / FPS if step else np.zeros(1)
            times[step] = g.add(t.astype(np.float32), "SCALAR", FLOAT, False, None, {"min": [0], "max": [float(np.float32(t[-1]))]})
        out = g.add(np.round(v * 32767).astype(np.int16), "VEC4", SHORT, True) if path == "rotation" else g.add(v.astype(np.float32), "VEC3", FLOAT)
        samplers.append({"input": times[step], "output": out})
        channels.append({"sampler": len(samplers) - 1, "target": {"node": base + bones.index(bone), "path": path}})
    for bone, q in c["turn"].items():
        q = q / np.linalg.norm(q, axis=1, keepdims=True)
        flip = np.cumprod(np.concatenate([[1], np.where((q[1:] * q[:-1]).sum(1) < 0, -1, 1)]))
        track(bone, "rotation", q * flip[:, None] * (1 if q[0, 3] >= 0 else -1), .003 if bone.split("_")[0] in ("index", "middle", "ring", "pinky", "thumb") else .0008)
    for path in ("move", "size"):
        for bone, v in c.get(path, {}).items():
            track(bone, {"move": "translation", "size": "scale"}[path], v, .0006)
    return {"name": c["name"], "samplers": samplers, "channels": channels, "extras": c["extras"]}
